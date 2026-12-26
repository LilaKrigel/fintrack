"""Tests for fintrack.storage.repositories (work package S07)."""

from __future__ import annotations

import time
from collections.abc import Iterator
from datetime import date, datetime
from pathlib import Path

import pytest

from fintrack.core.dates import Period
from fintrack.core.models import (
    Account,
    AccountKind,
    BalanceAssertion,
    Budget,
    BudgetPeriod,
    Category,
    CategoryKind,
    CategorySource,
    ImportBatch,
    Merchant,
    Profile,
    Rule,
    RuleField,
    RuleMatch,
    Split,
    Tag,
    Transaction,
    TransactionStatus,
)
from fintrack.core.money import Money
from fintrack.storage.crypto import KdfParams
from fintrack.storage.db import Database
from fintrack.storage.repositories import (
    Repositories,
    RepositoryError,
    SortBy,
    TransactionFilter,
)

FAST = KdfParams(time_cost=1, memory_cost=8, parallelism=1)


@pytest.fixture
def repos(tmp_path: Path) -> Iterator[Repositories]:
    db, _ = Database.create(tmp_path / "T.fintrack", "pass", params=FAST)
    yield Repositories(db)
    db.close()


@pytest.fixture
def account(repos: Repositories) -> Account:
    return repos.accounts.add(
        Account(
            name="Current",
            kind=AccountKind.CHECKING,
            institution="Leumi",
            opening_date=date(2026, 1, 1),
            opening_balance=Money.parse("1000.00"),
        )
    )


def make_txn(account_id: int, **overrides: object) -> Transaction:
    base: dict[str, object] = {
        "account_id": account_id,
        "purchase_date": date(2026, 11, 20),
        "charge_date": date(2026, 12, 10),
        "amount": Money.parse("-31.25"),
        "merchant_raw": "SUPER-PHARM 042 REHOVOT",
        "identity_hash": "h1",
        "created_at": datetime(2026, 12, 14, 10, 0),
    }
    base.update(overrides)
    return Transaction(**base)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Round trips - every model, out and back unchanged
# ---------------------------------------------------------------------------


def test_account_round_trip(repos: Repositories) -> None:
    saved = repos.accounts.add(
        Account(
            name="Visa",
            kind=AccountKind.CARD,
            institution="Isracard",
            opening_date=date(2026, 1, 1),
            opening_balance=Money.parse("-2500.00"),
            charge_day=10,
        )
    )
    loaded = repos.accounts.get(saved.id or 0)
    assert loaded == saved
    assert loaded.opening_balance == Money.parse("-2500.00")
    assert loaded.kind is AccountKind.CARD
    assert loaded.charge_day == 10


def test_transaction_round_trip(repos: Repositories, account: Account) -> None:
    saved = repos.transactions.add(
        make_txn(
            account.id or 0,
            note="a note",
            original_amount=Money.parse("8.50"),
            original_currency="USD",
            category_source=CategorySource.RULE,
            confidence=90,
            status=TransactionStatus.PENDING,
        )
    )
    loaded = repos.transactions.get(saved.id or 0)
    assert loaded.amount == Money.parse("-31.25")
    assert loaded.purchase_date == date(2026, 11, 20)
    assert loaded.charge_date == date(2026, 12, 10)
    assert loaded.original_amount == Money.parse("8.50")
    assert loaded.original_currency == "USD"
    assert loaded.category_source is CategorySource.RULE
    assert loaded.confidence == 90
    assert loaded.status is TransactionStatus.PENDING
    assert loaded.is_foreign_currency


def test_both_dates_survive_the_round_trip(repos: Repositories, account: Account) -> None:
    """The invariant Israeli users depend on."""
    saved = repos.transactions.add(make_txn(account.id or 0))
    loaded = repos.transactions.get(saved.id or 0)
    assert loaded.dates_differ()
    assert loaded.purchase_date.month == 11
    assert loaded.charge_date.month == 12


def test_splits_round_trip_and_still_sum(repos: Repositories, account: Account) -> None:
    amount = Money.parse("-100.01")
    splits = tuple(Split(amount=p) for p in amount.split_evenly(3))
    saved = repos.transactions.add(make_txn(account.id or 0, amount=amount, splits=splits))
    loaded = repos.transactions.get(saved.id or 0)
    assert len(loaded.splits) == 3
    assert sum((s.amount for s in loaded.splits), Money.zero()) == amount


def test_category_round_trip(repos: Repositories) -> None:
    parent = repos.categories.add(Category(name="Home", kind=CategoryKind.EXPENSE))
    child = repos.categories.add(
        Category(name="Electricity", kind=CategoryKind.EXPENSE, parent_id=parent.id)
    )
    assert repos.categories.get(child.id or 0) == child
    assert repos.categories.children_of(parent.id) == [child]
    assert repos.categories.children_of(None) == [parent]


def test_merchant_round_trip_and_aliases(repos: Repositories) -> None:
    merchant = repos.merchants.add(
        Merchant(display_name="Super-Pharm", normalized_key="superpharm")
    )
    assert repos.merchants.find_by_key("superpharm") == merchant
    assert repos.merchants.find_by_key("nope") is None

    repos.merchants.add_alias(merchant.id or 0, "SUPER-PHARM 042 REHOVOT")
    repos.merchants.add_alias(merchant.id or 0, "סופר פארם רחובות")
    assert repos.merchants.find_by_alias("סופר פארם רחובות") == merchant
    repos.merchants.add_alias(merchant.id or 0, "SUPER-PHARM 042 REHOVOT")  # no duplicate


def test_tag_round_trip_and_attachment(repos: Repositories, account: Account) -> None:
    tag = repos.tags.add(Tag(name="vacation"))
    txn = repos.transactions.add(make_txn(account.id or 0))
    repos.tags.attach(txn.id or 0, tag.id or 0)
    assert repos.transactions.get(txn.id or 0).tags == frozenset({"vacation"})
    repos.tags.detach(txn.id or 0, tag.id or 0)
    assert repos.transactions.get(txn.id or 0).tags == frozenset()


def test_rule_round_trip(repos: Repositories) -> None:
    category = repos.categories.add(Category(name="Pharmacy", kind=CategoryKind.EXPENSE))
    rule = repos.rules.add(
        Rule(
            field=RuleField.MERCHANT,
            match=RuleMatch.CONTAINS,
            pattern="PHARM",
            set_category_id=category.id,
            amount_min=Money.parse("-500.00"),
            amount_max=Money.parse("-1.00"),
            priority=5,
        )
    )
    loaded = repos.rules.get(rule.id or 0)
    assert loaded.pattern == "PHARM"
    assert loaded.amount_min == Money.parse("-500.00")
    assert loaded.match is RuleMatch.CONTAINS


def test_budget_round_trip(repos: Repositories) -> None:
    category = repos.categories.add(Category(name="Food", kind=CategoryKind.EXPENSE))
    repos.budgets.add(
        Budget(
            category_id=category.id or 0,
            period=BudgetPeriod.MONTH,
            period_start=date(2026, 12, 1),
            amount=Money.parse("2000.00"),
            rollover=True,
        )
    )
    budgets = repos.budgets.for_period(BudgetPeriod.MONTH, date(2026, 12, 1))
    assert len(budgets) == 1
    assert budgets[0].amount == Money.parse("2000.00")
    assert budgets[0].rollover


def test_profile_and_import_round_trip(repos: Repositories) -> None:
    repos.profiles.add(Profile(name="Me"))
    assert [p.name for p in repos.profiles.list_all()] == ["Me"]

    batch = repos.imports.add(
        ImportBatch(
            file_name="leumi.xlsx", file_hash="abc", imported_at=datetime(2026, 12, 14, 9, 0)
        )
    )
    assert not repos.imports.has_file_hash("abc")
    repos.imports.mark_committed(batch.id or 0, 412)
    assert repos.imports.get(batch.id or 0).row_count == 412
    assert repos.imports.has_file_hash("abc")


def test_missing_rows_raise_clearly(repos: Repositories) -> None:
    for call in (
        lambda: repos.accounts.get(999),
        lambda: repos.transactions.get(999),
        lambda: repos.categories.get(999),
        lambda: repos.rules.get(999),
    ):
        with pytest.raises(RepositoryError, match="no "):
            call()
    assert repos.accounts.find(999) is None


# ---------------------------------------------------------------------------
# Balances
# ---------------------------------------------------------------------------


def test_balance_is_opening_plus_everything_since(repos: Repositories, account: Account) -> None:
    repos.transactions.add(make_txn(account.id or 0, amount=Money.parse("-100.00")))
    repos.transactions.add(
        make_txn(account.id or 0, amount=Money.parse("-50.00"), identity_hash="h2")
    )
    repos.transactions.add(
        make_txn(account.id or 0, amount=Money.parse("2000.00"), identity_hash="h3")
    )
    assert repos.accounts.balance(account.id or 0) == Money.parse("2850.00")


def test_balance_as_of_a_date(repos: Repositories, account: Account) -> None:
    repos.transactions.add(
        make_txn(account.id or 0, charge_date=date(2026, 6, 1), amount=Money.parse("-100.00"))
    )
    repos.transactions.add(
        make_txn(
            account.id or 0,
            charge_date=date(2026, 12, 1),
            amount=Money.parse("-200.00"),
            identity_hash="h2",
        )
    )
    assert repos.accounts.balance(account.id or 0, as_of=date(2026, 7, 1)) == Money.parse("900.00")


def test_balance_assertions_round_trip(repos: Repositories, account: Account) -> None:
    repos.accounts.add_assertion(
        BalanceAssertion(
            account_id=account.id or 0, as_of=date(2026, 12, 1), balance=Money.parse("1234.00")
        )
    )
    assertions = repos.accounts.assertions(account.id or 0)
    assert len(assertions) == 1
    assert assertions[0].balance == Money.parse("1234.00")


# ---------------------------------------------------------------------------
# Filtering, sorting, paging
# ---------------------------------------------------------------------------


@pytest.fixture
def populated(repos: Repositories, account: Account) -> Repositories:
    food = repos.categories.add(Category(name="Food", kind=CategoryKind.EXPENSE))
    for i in range(10):
        repos.transactions.add(
            make_txn(
                account.id or 0,
                identity_hash=f"h{i}",
                amount=Money.from_agorot(-100 * (i + 1)),
                charge_date=date(2026, 12, i + 1),
                purchase_date=date(2026, 11, i + 1),
                merchant_raw=f"SHOP {i}",
                category_id=food.id if i % 2 == 0 else None,
            )
        )
    return repos


def test_paging_covers_everything_exactly_once(populated: Repositories) -> None:
    seen: list[int] = []
    for offset in range(0, 10, 3):
        seen.extend(t.id or 0 for t in populated.transactions.page(limit=3, offset=offset))
    assert sorted(seen) == sorted(t.id or 0 for t in populated.transactions.page(limit=100))
    assert len(seen) == 10
    assert len(set(seen)) == 10


def test_paging_past_the_end_is_empty(populated: Repositories) -> None:
    assert populated.transactions.page(limit=10, offset=100) == []


def test_sorting(populated: Repositories) -> None:
    by_amount = populated.transactions.page(sort_by=SortBy.AMOUNT, descending=False, limit=100)
    assert by_amount[0].amount < by_amount[-1].amount

    by_date = populated.transactions.page(sort_by=SortBy.DATE, descending=True, limit=100)
    assert by_date[0].charge_date > by_date[-1].charge_date

    by_merchant = populated.transactions.page(sort_by=SortBy.MERCHANT, descending=False, limit=100)
    assert by_merchant[0].merchant_raw == "SHOP 0"


def test_filter_by_category(populated: Repositories) -> None:
    food = populated.categories.list_all()[0]
    found = populated.transactions.page(TransactionFilter(category_ids=(food.id or 0,)), limit=100)
    assert len(found) == 5


def test_an_empty_selection_selects_nothing_rather_than_everything(
    populated: Repositories,
) -> None:
    """**The worst kind of filter bug: one that shows too much.**

    `None` means "do not restrict by this" and `()` means "restrict to
    nothing", and `if self.account_ids:` could not tell them apart, so a
    caller that worked out which accounts it wanted and found none got
    every row in the database.

    `figures.cash_account_ids` returns an empty tuple for somebody whose
    only account is a credit card, and three screens passed it straight
    through. The calendar drew every card purchase as cash leaving a
    current account that does not exist, under a running balance that
    said zero, and the Overview listed the same rows under "coming up".
    Nothing on any of those screens said a filter had been ignored.
    """
    everything = populated.transactions.page(limit=100)
    assert len(everything) == 10

    for empty in (
        TransactionFilter(account_ids=()),
        TransactionFilter(category_ids=()),
        TransactionFilter(merchant_ids=()),
        TransactionFilter(tag_ids=()),
    ):
        assert populated.transactions.page(empty, limit=100) == [], empty
        assert populated.transactions.count(empty) == 0, empty


def test_not_asking_at_all_still_means_everything(populated: Repositories) -> None:
    """The control. `None` is the default on all four and has to keep
    meaning "every row" - a fix that made the two the same in the other
    direction would be just as wrong and far more obvious."""
    unrestricted = TransactionFilter(
        account_ids=None, category_ids=None, merchant_ids=None, tag_ids=None
    )
    assert len(populated.transactions.page(unrestricted, limit=100)) == 10


def test_filter_uncategorised(populated: Repositories) -> None:
    found = populated.transactions.page(TransactionFilter(only_uncategorised=True), limit=100)
    assert len(found) == 5
    assert all(t.category_id is None for t in found)


def test_filter_by_amount_range(populated: Repositories) -> None:
    found = populated.transactions.page(
        TransactionFilter(amount_min=Money.from_agorot(-500), amount_max=Money.from_agorot(-300)),
        limit=100,
    )
    assert {t.amount.agorot for t in found} == {-500, -400, -300}


def test_charge_date_and_purchase_date_give_different_answers(
    populated: Repositories,
) -> None:
    """The reason date_basis is a filter at all."""
    november = Period.of_month(2026, 11)
    by_purchase = populated.transactions.count(
        TransactionFilter(period=november, date_basis="purchase")
    )
    by_charge = populated.transactions.count(
        TransactionFilter(period=november, date_basis="charge")
    )
    assert by_purchase == 10
    assert by_charge == 0


def test_search_finds_by_merchant(populated: Repositories) -> None:
    found = populated.transactions.page(TransactionFilter(search="SHOP"), limit=100)
    assert len(found) == 10
    assert populated.transactions.page(TransactionFilter(search="nothing"), limit=100) == []


def test_search_survives_punctuation(repos: Repositories, account: Account) -> None:
    """A merchant name with quotes must not be read as search syntax."""
    repos.transactions.add(make_txn(account.id or 0, merchant_raw='SUPER "PHARM" 042'))
    assert len(repos.transactions.page(TransactionFilter(search='"PHARM"'), limit=10)) == 1
    assert repos.transactions.page(TransactionFilter(search="   "), limit=10) == []


def test_excluding_transfers(repos: Repositories, account: Account) -> None:
    """The filter that keeps money moved between accounts out of spending."""
    other = repos.accounts.add(
        Account(name="Savings", kind=AccountKind.SAVINGS, opening_date=date(2026, 1, 1))
    )
    repos.transactions.add(make_txn(account.id or 0, amount=Money.parse("-50.00")))
    out_leg = repos.transactions.add(
        make_txn(account.id or 0, amount=Money.parse("-5000.00"), identity_hash="t1")
    )
    in_leg = repos.transactions.add(
        make_txn(other.id or 0, amount=Money.parse("5000.00"), identity_hash="t2")
    )
    cursor = repos.connection.execute(
        "INSERT INTO transfer (out_txn_id, in_txn_id, confidence, confirmed) VALUES (?,?,?,1)",
        (out_leg.id, in_leg.id, 100),
    )
    transfer_id = cursor.lastrowid
    repos.connection.execute(
        "UPDATE txn SET transfer_id = ? WHERE id IN (?, ?)",
        (transfer_id, out_leg.id, in_leg.id),
    )

    assert repos.transactions.total(TransactionFilter()) == Money.parse("-50.00")
    assert repos.transactions.total(TransactionFilter(include_transfers=False)) == Money.parse(
        "-50.00"
    )
    assert repos.transactions.count(TransactionFilter(include_transfers=False)) == 1


def test_totals_by_category(populated: Repositories) -> None:
    totals = populated.transactions.totals_by_category()
    by_id = {t.category_id: t for t in totals}
    food = populated.categories.list_all()[0]
    assert by_id[food.id].count == 5
    assert by_id[None].count == 5
    assert sum(t.total.agorot for t in totals) == populated.transactions.total().agorot


def test_total_of_nothing_is_zero(repos: Repositories) -> None:
    assert repos.transactions.total() == Money.zero()
    assert repos.transactions.count() == 0


# ---------------------------------------------------------------------------
# Bulk operations and deduplication support
# ---------------------------------------------------------------------------


def test_bulk_categorise(populated: Repositories) -> None:
    ids = [t.id or 0 for t in populated.transactions.page(limit=100)][:4]
    other = populated.categories.add(Category(name="Other", kind=CategoryKind.EXPENSE))
    changed = populated.transactions.set_category(ids, other.id, CategorySource.USER)
    assert changed == 4
    for tid in ids:
        loaded = populated.transactions.get(tid)
        assert loaded.category_id == other.id
        assert loaded.category_source is CategorySource.USER


def test_add_many_and_delete_by_import(repos: Repositories, account: Account) -> None:
    batch = repos.imports.add(
        ImportBatch(file_name="f.csv", file_hash="x", imported_at=datetime(2026, 1, 1))
    )
    written = repos.transactions.add_many(
        make_txn(account.id or 0, identity_hash=f"b{i}", import_id=batch.id) for i in range(50)
    )
    assert written == 50
    assert repos.transactions.count() == 50

    removed = repos.transactions.delete_by_import(batch.id or 0)
    assert removed == 50
    assert repos.transactions.count() == 0


def test_add_many_of_nothing(repos: Repositories) -> None:
    assert repos.transactions.add_many([]) == 0


def test_exists_and_occurrence_index(repos: Repositories, account: Account) -> None:
    """What deduplication asks the database."""
    repos.transactions.add(make_txn(account.id or 0, identity_hash="dup", occurrence_index=0))
    assert repos.transactions.exists(account.id or 0, "dup", 0)
    assert not repos.transactions.exists(account.id or 0, "dup", 1)
    assert repos.transactions.max_occurrence_index(account.id or 0, "dup") == 0
    assert repos.transactions.max_occurrence_index(account.id or 0, "never") is None


def test_a_unit_of_work_is_all_or_nothing(repos: Repositories, account: Account) -> None:
    """Import commit depends on this: a file lands whole or not at all."""
    with pytest.raises(RuntimeError), repos.transaction():
        repos.transactions.add(make_txn(account.id or 0, identity_hash="u1"))
        repos.transactions.add(make_txn(account.id or 0, identity_hash="u2"))
        raise RuntimeError("something went wrong half way")
    assert repos.transactions.count() == 0

    with repos.transaction():
        repos.transactions.add(make_txn(account.id or 0, identity_hash="u3"))
    assert repos.transactions.count() == 1


def test_updating_a_transaction(repos: Repositories, account: Account) -> None:
    saved = repos.transactions.add(make_txn(account.id or 0))
    changed = saved.with_category(None, CategorySource.USER)
    object.__setattr__(changed, "note", "edited")
    repos.transactions.update(changed)
    assert repos.transactions.get(saved.id or 0).note == "edited"


def test_updating_without_an_id_is_refused(repos: Repositories, account: Account) -> None:
    with pytest.raises(RepositoryError, match="no id"):
        repos.transactions.update(make_txn(account.id or 0))


# ---------------------------------------------------------------------------
# Performance - the acceptance criterion
# ---------------------------------------------------------------------------


@pytest.mark.performance
def test_a_page_of_a_hundred_thousand_rows_is_fast(repos: Repositories, account: Account) -> None:
    """DESIGN.md section 5: a page in under 50 ms, a filter in under 200 ms.

    This is what forces paging in SQL rather than filtering a fetched list in
    Python, and it has to be proved at the real size, not at ten rows.
    """
    account_id = account.id or 0
    category = repos.categories.add(Category(name="Food", kind=CategoryKind.EXPENSE))

    with repos.transaction():
        repos.transactions.add_many(
            make_txn(
                account_id,
                identity_hash=f"perf{i}",
                amount=Money.from_agorot(-(i % 50_000) - 1),
                charge_date=date(2026, 1 + (i % 12), 1 + (i % 28)),
                merchant_raw=f"MERCHANT {i % 997}",
                category_id=category.id if i % 3 == 0 else None,
            )
            for i in range(100_000)
        )
    repos.connection.execute("ANALYZE")
    assert repos.transactions.count() == 100_000

    def timed(label: str, call: object, budget_ms: float) -> None:
        start = time.perf_counter()
        call()  # type: ignore[operator]
        elapsed = (time.perf_counter() - start) * 1000
        print(f"  {label}: {elapsed:.1f} ms (budget {budget_ms} ms)")
        assert elapsed < budget_ms, f"{label} took {elapsed:.1f} ms, budget is {budget_ms} ms"

    timed("first page", lambda: repos.transactions.page(limit=100), 50)
    timed("deep page", lambda: repos.transactions.page(limit=100, offset=99_000), 150)
    timed(
        "filtered page",
        lambda: repos.transactions.page(
            TransactionFilter(period=Period.of_month(2026, 6)), limit=100
        ),
        200,
    )
    timed(
        "search",
        lambda: repos.transactions.page(TransactionFilter(search="MERCHANT 42"), limit=100),
        200,
    )
    timed("totals by category", repos.transactions.totals_by_category, 500)
    timed("account balance", lambda: repos.accounts.balance(account_id), 200)


def test_a_row_filed_as_a_transfer_is_not_spending(repos: Repositories, account: Account) -> None:
    """The other half of `include_transfers=False`, and the half that was missing.

    `transfer_id` is set only when the matcher has paired two rows, and
    a household that imports a bank statement and a card statement has
    only one side of its biggest transfer: the bank writes the monthly
    card debit, the card file holds the purchases that debit paid for,
    and nothing pairs them. Filing the debit under a category of kind
    `transfer` is the one way a person can say "this is not spending",
    and until this clause existed saying it changed no figure at all.
    """
    moving = repos.categories.add(Category(name="Between accounts", kind=CategoryKind.TRANSFER))
    shopping = repos.categories.add(Category(name="Shopping", kind=CategoryKind.EXPENSE))
    repos.transactions.add(
        make_txn(account.id or 0, amount=Money.parse("-300.00"), category_id=shopping.id)
    )
    repos.transactions.add(
        make_txn(
            account.id or 0,
            amount=Money.parse("-4210.00"),
            identity_hash="carddebit",
            category_id=moving.id,
        )
    )

    everything = repos.transactions.total(TransactionFilter())
    spending = repos.transactions.total(TransactionFilter(include_transfers=False))

    assert everything == Money.parse("-4510.00")
    assert spending == Money.parse("-300.00")
    assert repos.transactions.count(TransactionFilter(include_transfers=False)) == 1


def test_a_bank_and_a_card_do_not_count_the_same_month_twice(
    repos: Repositories, account: Account
) -> None:
    """The bug as the user met it, end to end.

    Two files are imported for one December: the bank statement, on
    which the card debit appears as a single row of ₪4,210, and the card
    statement, which itemises the ₪4,210 of purchases that debit
    settles. Both are true rows and both belong in the ledger. Added
    together they say the household spent eight thousand four hundred in a
    month it spent four thousand two hundred, and that is what every
    spending figure read.
    """
    card = repos.accounts.add(
        Account(name="Visa", kind=AccountKind.CARD, opening_date=date(2026, 1, 1))
    )
    moving = repos.categories.add(Category(name="Between accounts", kind=CategoryKind.TRANSFER))
    repos.transactions.add(
        make_txn(
            account.id or 0,
            amount=Money.parse("-4210.00"),
            merchant_raw="1234 - כרטיסי אשראי",
            identity_hash="bankdebit",
            category_id=moving.id,
        )
    )
    for n, each in enumerate(("-2105.00", "-2105.00")):
        repos.transactions.add(
            make_txn(card.id or 0, amount=Money.parse(each), identity_hash=f"purchase{n}")
        )

    assert repos.transactions.total(TransactionFilter()) == Money.parse("-8420.00")
    assert repos.transactions.total(TransactionFilter(include_transfers=False)) == Money.parse(
        "-4210.00"
    )


def test_an_uncategorised_row_is_still_spending(repos: Repositories, account: Account) -> None:
    """The control.

    Excluding transfer-kind categories must not quietly exclude rows
    that have no category at all - `category_id IS NULL` is not a
    transfer, and reading it as one would hide every row the
    categoriser could not place from every total in the application.
    """
    repos.transactions.add(make_txn(account.id or 0, amount=Money.parse("-80.00")))

    assert repos.transactions.total(TransactionFilter(include_transfers=False)) == Money.parse(
        "-80.00"
    )


def test_an_expense_category_is_not_mistaken_for_a_transfer(
    repos: Repositories, account: Account
) -> None:
    """The second control: it is the kind that decides, not having a category."""
    spent = repos.categories.add(Category(name="Groceries", kind=CategoryKind.EXPENSE))
    earned = repos.categories.add(Category(name="Salary", kind=CategoryKind.INCOME))
    repos.transactions.add(
        make_txn(account.id or 0, amount=Money.parse("-40.00"), category_id=spent.id)
    )
    repos.transactions.add(
        make_txn(
            account.id or 0,
            amount=Money.parse("90.00"),
            identity_hash="wages",
            category_id=earned.id,
        )
    )

    assert repos.transactions.count(TransactionFilter(include_transfers=False)) == 2
