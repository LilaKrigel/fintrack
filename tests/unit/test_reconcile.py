"""Tests for fintrack.core.reconcile (work package S18).

The four cases the build plan asks for are marked as such. The rest are the
edges found while building it, and one of them is the test that matters most
and is not about this module at all: `computed` here has to be the same number
`AccountRepository.balance()` returns, or a reconciliation result is comparing
the statement against something nothing else in the application believes.

Every ledger below is built so its arithmetic can be read off the page: an
opening balance of 1,000 and charges that are round numbers, so a gap of 250
is visibly 250 and not the residue of a fixture.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest

from fintrack.core.identity import identity_hash
from fintrack.core.models import (
    Account,
    AccountKind,
    BalanceAssertion,
    BalanceSource,
    Transaction,
)
from fintrack.core.money import Money
from fintrack.core.reconcile import (
    MINIMUM_QUIET_DAYS,
    CauseKind,
    ReconcileError,
    quiet_stretch,
    reconcile,
    reconcile_series,
)
from fintrack.storage.crypto import KdfParams
from fintrack.storage.db import Database
from fintrack.storage.repositories import Repositories, TransactionFilter

ACCOUNT_ID = 3
OPENING = "1000.00"


def account(
    opening: str = OPENING,
    *,
    opened: date = date(2026, 1, 1),
    account_id: int | None = ACCOUNT_ID,
) -> Account:
    return Account(
        id=account_id,
        name="Current",
        kind=AccountKind.CHECKING,
        opening_date=opened,
        opening_balance=Money.parse(opening),
    )


def txn(
    day: date,
    amount: str,
    merchant: str = "Super",
    *,
    txn_id: int | None = None,
    account_id: int = ACCOUNT_ID,
    purchase: date | None = None,
) -> Transaction:
    """One transaction as the ledger holds it."""
    bought = purchase or day
    money = Money.parse(amount)
    return Transaction(
        id=txn_id,
        account_id=account_id,
        purchase_date=bought,
        charge_date=day,
        amount=money,
        merchant_raw=merchant,
        identity_hash=identity_hash(
            purchase_date=bought,
            amount=money,
            merchant_raw=merchant,
            account_ref=str(account_id),
        ),
    )


def says(balance: str, on: date, *, account_id: int = ACCOUNT_ID) -> BalanceAssertion:
    """What a statement said the balance was."""
    return BalanceAssertion(
        account_id=account_id,
        as_of=on,
        balance=Money.parse(balance),
        source=BalanceSource.STATEMENT,
    )


# A month of a current account: 1,000 opening, three charges, 700 left.
JANUARY = [
    txn(date(2026, 1, 5), "-100.00", "Super"),
    txn(date(2026, 1, 12), "-50.00", "Cafe", txn_id=2),
    txn(date(2026, 1, 26), "-150.00", "Pharmacy", txn_id=3),
]


def kinds(result: object) -> list[CauseKind]:
    return [cause.kind for cause in result.causes]  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# The arithmetic, and the contract with storage
# ---------------------------------------------------------------------------


def test_a_ledger_that_agrees_with_the_statement_is_clean() -> None:
    """**The build plan's clean case.**"""
    result = reconcile(
        account=account(),
        transactions=JANUARY,
        assertion=says("700.00", date(2026, 1, 31)),
    )
    assert result.is_clean
    assert result.gap == Money.zero()
    assert result.computed == Money.parse("700.00")
    assert result.expected == Money.parse("700.00")
    assert result.counted == 3
    assert result.causes == ()


def test_the_balance_is_summed_over_charge_dates_not_purchase_dates() -> None:
    """A card purchase on 20 November debited on 10 December is not in the
    November balance, and summing the other way would open a gap on every
    card statement ever imported."""
    late = txn(date(2026, 2, 10), "-300.00", "Sofa", purchase=date(2026, 1, 20))
    result = reconcile(
        account=account(),
        transactions=[*JANUARY, late],
        assertion=says("700.00", date(2026, 1, 31)),
    )
    assert result.is_clean
    assert result.counted == 3


FAST = KdfParams(time_cost=1, memory_cost=8, parallelism=1)


def test_a_charge_on_the_statement_date_itself_is_inside_it() -> None:
    """A statement dated the 31st includes the 31st. Off by one here is off
    by one transaction on every statement ever reconciled."""
    on_the_day = [*JANUARY, txn(date(2026, 1, 31), "-200.00", "Rent")]
    result = reconcile(
        account=account(),
        transactions=on_the_day,
        assertion=says("500.00", date(2026, 1, 31)),
    )
    assert result.counted == 4
    assert result.is_clean


@pytest.fixture
def repos(tmp_path: Path) -> Iterator[Repositories]:
    db, _ = Database.create(tmp_path / "Reconcile.fintrack", "pass", params=FAST)
    yield Repositories(db)
    db.close()


def test_the_computed_balance_is_the_one_storage_computes(repos: Repositories) -> None:
    """The contract that makes a reconciliation result mean anything.

    If `core` and `storage` added up an account differently, every gap this
    module reported would be an argument between two parts of the same
    application rather than a fact about the bank.
    """
    saved = repos.accounts.add(account(account_id=None))
    assert saved.id is not None
    for row in JANUARY:
        repos.transactions.add(
            txn(
                row.charge_date, str(row.amount.to_decimal()), row.merchant_raw, account_id=saved.id
            )
        )

    read_back = repos.transactions.page(TransactionFilter(account_ids=(saved.id,)))
    assert len(read_back) == 3

    from_storage = repos.accounts.balance(saved.id, as_of=date(2026, 1, 31))
    from_core = reconcile(
        account=saved,
        transactions=read_back,
        assertion=says("700.00", date(2026, 1, 31), account_id=saved.id),
    ).computed
    assert from_core == from_storage == Money.parse("700.00")


# ---------------------------------------------------------------------------
# A missing transaction
# ---------------------------------------------------------------------------


def test_a_removed_transaction_leaves_a_gap_exactly_its_own_size() -> None:
    """**The build plan's acceptance case.** The pharmacy row is deleted, and
    the gap reads -150.00 - the row itself, not its mirror image, so the
    number on screen is the one to go looking for."""
    without_pharmacy = JANUARY[:2]
    result = reconcile(
        account=account(),
        transactions=without_pharmacy,
        assertion=says("700.00", date(2026, 1, 31)),
    )
    assert not result.is_clean
    assert result.gap == Money.parse("-150.00")
    assert result.computed == Money.parse("850.00")


def test_the_gap_names_the_range_it_has_to_be_in() -> None:
    """**The second half of the acceptance case.** Two statements either side
    of the missing row, and the window between them is named."""
    without_pharmacy = [*JANUARY[:2], txn(date(2026, 2, 8), "-40.00", "Bus")]
    results = reconcile_series(
        account=account(),
        transactions=without_pharmacy,
        assertions=[
            says("850.00", date(2026, 1, 15)),
            says("660.00", date(2026, 2, 28)),
        ],
    )
    first, second = results
    assert first.is_clean
    assert not second.is_clean
    assert second.window_gap == Money.parse("-150.00")

    missing = next(c for c in second.causes if c.kind is CauseKind.MISSING_RANGE)
    assert missing.start == date(2026, 1, 16)
    assert missing.end == date(2026, 2, 28)
    assert missing.amount == Money.parse("-150.00")


def test_the_range_points_at_the_stretch_with_nothing_in_it() -> None:
    """The window can be two months wide, and the user has to start reading
    somewhere."""
    results = reconcile_series(
        account=account(),
        transactions=[
            txn(date(2026, 1, 5), "-100.00"),
            txn(date(2026, 1, 6), "-100.00"),
            txn(date(2026, 1, 30), "-100.00"),
        ],
        assertions=[says("600.00", date(2026, 1, 31))],
    )
    missing = next(c for c in results[0].causes if c.kind is CauseKind.MISSING_RANGE)
    assert "7" in missing.explanation and "29" in missing.explanation


def test_a_gap_already_there_is_not_reported_again_every_month() -> None:
    """One missing row in January must not become a complaint about February,
    March and every statement after them."""
    results = reconcile_series(
        account=account(),
        transactions=[*JANUARY[:2], txn(date(2026, 2, 8), "-40.00", "Bus")],
        assertions=[
            says("700.00", date(2026, 1, 31)),
            says("660.00", date(2026, 2, 28)),
        ],
    )
    january, february = results
    assert not january.is_clean
    assert not january.is_inherited  # January is where it went wrong
    assert january.causes

    assert not february.is_clean
    assert february.is_inherited
    assert february.window_is_clean
    assert february.causes == ()


# ---------------------------------------------------------------------------
# A duplicate
# ---------------------------------------------------------------------------


def test_a_duplicated_row_is_named_with_the_rows_behind_it() -> None:
    """**The build plan's duplicate case.** The cafe charge is stored twice,
    so the ledger is 50 too low and the statement reads 50 higher."""
    twice = [*JANUARY, txn(date(2026, 1, 12), "-50.00", "Cafe", txn_id=9)]
    result = reconcile(
        account=account(),
        transactions=twice,
        assertion=says("700.00", date(2026, 1, 31)),
    )
    assert result.gap == Money.parse("50.00")

    duplicate = result.causes[0]
    assert duplicate.kind is CauseKind.SUSPECTED_DUPLICATE
    assert duplicate.accounts_for_gap
    assert duplicate.transaction_ids == (2, 9)
    assert duplicate.amount == Money.parse("-50.00")
    assert "Cafe" in duplicate.explanation


def test_a_repeated_row_that_does_not_match_the_gap_is_not_blamed() -> None:
    """Two genuine coffees on one morning are a repeated row too. Pointing at
    every one of them would make the whole feature ignored within a week."""
    two_coffees = [
        *JANUARY,
        txn(date(2026, 1, 12), "-50.00", "Cafe", txn_id=9),
        txn(date(2026, 1, 20), "-300.00", "Sofa"),
    ]
    result = reconcile(
        account=account(),
        transactions=two_coffees,
        assertion=says("200.00", date(2026, 1, 31)),
    )
    assert result.computed == Money.parse("350.00")
    assert result.gap == Money.parse("-150.00")  # a row is missing, not repeated
    assert CauseKind.SUSPECTED_DUPLICATE not in kinds(result)


def test_the_same_row_stored_three_times_is_still_found() -> None:
    three = [
        *JANUARY,
        txn(date(2026, 1, 12), "-50.00", "Cafe", txn_id=9),
        txn(date(2026, 1, 12), "-50.00", "Cafe", txn_id=10),
    ]
    result = reconcile(
        account=account(),
        transactions=three,
        assertion=says("700.00", date(2026, 1, 31)),
    )
    duplicate = result.causes[0]
    assert duplicate.kind is CauseKind.SUSPECTED_DUPLICATE
    assert duplicate.amount == Money.parse("-100.00")
    assert duplicate.transaction_ids == (2, 9, 10)


# ---------------------------------------------------------------------------
# A wrong opening balance
# ---------------------------------------------------------------------------


def test_a_wrong_opening_balance_is_told_apart_from_a_missing_row() -> None:
    """**The build plan's opening-balance case.**

    Every month's charges are right; the figure typed in before any of them
    was 500 too low. The window gaps are what separate the two: only the first
    one is broken, and a clean run after it leaves the error nowhere else to
    be.
    """
    results = reconcile_series(
        account=account("500.00"),
        transactions=[*JANUARY, txn(date(2026, 2, 8), "-40.00", "Bus")],
        assertions=[
            says("700.00", date(2026, 1, 31)),
            says("660.00", date(2026, 2, 28)),
        ],
    )
    january, february = results
    assert january.gap == february.gap == Money.parse("500.00")
    assert not january.window_is_clean
    assert february.window_is_clean

    opening = january.causes[0]
    assert opening.kind is CauseKind.OPENING_BALANCE
    assert opening.accounts_for_gap
    assert opening.amount == Money.parse("500.00")


def test_the_opening_balance_stops_accounting_for_the_gap_once_a_later_window_breaks() -> None:
    """Two broken windows means something went wrong twice, and then the
    opening balance cannot be the whole story however tempting it looks.

    This is the difference between a candidate and an answer, and it is the
    only thing separating "your opening balance is wrong by 500" from "your
    opening balance is one of the things that might be wrong".
    """
    results = reconcile_series(
        account=account("500.00"),
        transactions=[*JANUARY, txn(date(2026, 2, 8), "-40.00", "Bus")],
        assertions=[
            says("700.00", date(2026, 1, 31)),
            says("700.00", date(2026, 2, 28)),
        ],
    )
    january, february = results
    assert not january.window_is_clean
    assert not february.window_is_clean

    opening = next(c for c in january.causes if c.kind is CauseKind.OPENING_BALANCE)
    assert not opening.accounts_for_gap
    assert "the first window does not balance" in opening.explanation


def test_a_later_broken_window_is_not_blamed_on_the_opening_balance() -> None:
    """A later window starts from a statement the bank itself agreed with, so
    the opening balance is out of reach."""
    results = reconcile_series(
        account=account(),
        transactions=[*JANUARY, txn(date(2026, 2, 8), "-40.00", "Bus")],
        assertions=[
            says("700.00", date(2026, 1, 31)),
            says("500.00", date(2026, 2, 28)),
        ],
    )
    assert CauseKind.OPENING_BALANCE not in kinds(results[1])
    assert CauseKind.MISSING_RANGE in kinds(results[1])


def test_the_opening_balance_is_only_a_candidate_when_a_row_could_be_missing_too() -> None:
    """With one statement and nothing else to go on, both explanations are
    live and the result says so instead of picking one."""
    result = reconcile(
        account=account("500.00"),
        transactions=JANUARY,
        assertion=says("700.00", date(2026, 1, 31)),
    )
    assert kinds(result) == [CauseKind.OPENING_BALANCE, CauseKind.MISSING_RANGE]
    opening = result.causes[0]
    assert opening.accounts_for_gap  # nothing later contradicts it


def test_an_account_with_no_transactions_can_only_be_its_opening_balance() -> None:
    result = reconcile(
        account=account("500.00"),
        transactions=[],
        assertion=says("700.00", date(2026, 1, 31)),
    )
    assert result.counted == 0
    opening = result.causes[0]
    assert opening.kind is CauseKind.OPENING_BALANCE
    assert "no transactions in this window" in opening.explanation


# ---------------------------------------------------------------------------
# Rows nobody could read
# ---------------------------------------------------------------------------


def test_rows_the_import_could_not_read_are_offered_as_a_cause() -> None:
    result = reconcile(
        account=account(),
        transactions=JANUARY[:2],
        assertion=says("700.00", date(2026, 1, 31)),
        unread_rows=2,
    )
    unread = next(c for c in result.causes if c.kind is CauseKind.UNREAD_ROW)
    assert not unread.accounts_for_gap  # their amounts are unknown by definition
    assert "2 rows" in unread.explanation


def test_unread_rows_are_not_mentioned_when_everything_balances() -> None:
    result = reconcile(
        account=account(),
        transactions=JANUARY,
        assertion=says("700.00", date(2026, 1, 31)),
        unread_rows=3,
    )
    assert result.is_clean
    assert result.causes == ()


# ---------------------------------------------------------------------------
# Ordering the causes
# ---------------------------------------------------------------------------


def test_the_cause_with_rows_behind_it_is_offered_first() -> None:
    """A concrete pair of rows beats a range to go and read."""
    twice = [*JANUARY, txn(date(2026, 1, 12), "-50.00", "Cafe", txn_id=9)]
    result = reconcile(
        account=account(),
        transactions=twice,
        assertion=says("700.00", date(2026, 1, 31)),
        unread_rows=1,
    )
    assert kinds(result)[0] is CauseKind.SUSPECTED_DUPLICATE
    assert kinds(result)[-1] is CauseKind.UNREAD_ROW


# ---------------------------------------------------------------------------
# The quiet stretch
# ---------------------------------------------------------------------------


def test_the_quiet_stretch_is_the_longest_run_of_empty_days() -> None:
    found = quiet_stretch(
        [date(2026, 1, 5), date(2026, 1, 6), date(2026, 1, 30)],
        date(2026, 1, 1),
        date(2026, 1, 31),
    )
    assert found == (date(2026, 1, 7), date(2026, 1, 29))


def test_an_empty_range_is_quiet_from_end_to_end() -> None:
    assert quiet_stretch([], date(2026, 1, 1), date(2026, 1, 31)) == (
        date(2026, 1, 1),
        date(2026, 1, 31),
    )


def test_a_single_empty_day_is_not_worth_pointing_at() -> None:
    assert MINIMUM_QUIET_DAYS == 2
    busy = [date(2026, 1, d) for d in (1, 3, 4, 5)]
    assert quiet_stretch(busy, date(2026, 1, 1), date(2026, 1, 5)) is None


def test_dates_outside_the_range_do_not_break_the_stretch() -> None:
    found = quiet_stretch(
        [date(2025, 12, 20), date(2026, 1, 15), date(2026, 3, 1)],
        date(2026, 1, 1),
        date(2026, 1, 31),
    )
    assert found == (date(2026, 1, 16), date(2026, 1, 31))


def test_a_range_cannot_end_before_it_starts() -> None:
    with pytest.raises(ReconcileError, match="cannot end"):
        quiet_stretch([], date(2026, 1, 31), date(2026, 1, 1))


# ---------------------------------------------------------------------------
# Inputs that cannot describe one account
# ---------------------------------------------------------------------------


def test_an_unsaved_account_cannot_be_reconciled() -> None:
    with pytest.raises(ReconcileError, match="must be saved"):
        reconcile(
            account=account(account_id=None),
            transactions=JANUARY,
            assertion=says("700.00", date(2026, 1, 31)),
        )


def test_there_has_to_be_something_to_reconcile_against() -> None:
    with pytest.raises(ReconcileError, match="nothing to reconcile"):
        reconcile_series(account=account(), transactions=JANUARY, assertions=[])


def test_another_accounts_statement_cannot_reconcile_this_one() -> None:
    with pytest.raises(ReconcileError, match="cannot reconcile"):
        reconcile(
            account=account(),
            transactions=JANUARY,
            assertion=says("700.00", date(2026, 1, 31), account_id=ACCOUNT_ID + 1),
        )


def test_two_statements_contradicting_each_other_on_one_day_are_refused() -> None:
    with pytest.raises(ReconcileError, match="two different balances"):
        reconcile_series(
            account=account(),
            transactions=JANUARY,
            assertions=[
                says("700.00", date(2026, 1, 31)),
                says("650.00", date(2026, 1, 31)),
            ],
        )


def test_the_same_statement_twice_is_not_a_contradiction() -> None:
    results = reconcile_series(
        account=account(),
        transactions=JANUARY,
        assertions=[says("700.00", date(2026, 1, 31))] * 2,
    )
    assert len(results) == 1
    assert results[0].is_clean


def test_another_accounts_transactions_are_not_counted() -> None:
    result = reconcile(
        account=account(),
        transactions=[*JANUARY, txn(date(2026, 1, 9), "-999.00", "Other", account_id=99)],
        assertion=says("700.00", date(2026, 1, 31)),
    )
    assert result.is_clean
    assert result.counted == 3


def test_statements_are_checked_oldest_first_however_they_arrive() -> None:
    results = reconcile_series(
        account=account(),
        transactions=JANUARY,
        assertions=[
            says("700.00", date(2026, 1, 31)),
            says("850.00", date(2026, 1, 15)),
        ],
    )
    assert [r.as_of for r in results] == [date(2026, 1, 15), date(2026, 1, 31)]
    assert [r.since for r in results] == [None, date(2026, 1, 15)]
    assert all(r.is_clean for r in results)
