"""The first caller of the rules engine and the categoriser.

Both were built with every acceptance criterion met and the same line in
the build plan under each: "nothing calls this yet". A finished engine
with no caller is not a feature, and these tests are about the join -
that a ledger can be given categories at all, that a row reaches the one
it belongs in, and that nothing a person decided is overwritten on the
way.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest

from fintrack.core.models import (
    Account,
    AccountKind,
    Category,
    CategoryKind,
    CategorySource,
    Rule,
    RuleField,
    RuleMatch,
    Transaction,
)
from fintrack.core.money import Money
from fintrack.core.starter import (
    EATING_OUT,
    GIFTS,
    GROCERIES,
    HEALTH,
    SAVINGS,
    STARTER_RULES,
    TELECOM,
    TRANSFER,
    build_rules,
    default_categories,
)
from fintrack.services.categorise_service import (
    categorise_unfiled,
    categoriser_for,
    seed_starter_data,
)
from fintrack.storage.crypto import KdfParams
from fintrack.storage.db import Database
from fintrack.storage.repositories import Repositories, TransactionFilter

FAST = KdfParams(time_cost=1, memory_cost=8, parallelism=1)


@pytest.fixture
def repos(tmp_path: Path) -> Iterator[Repositories]:
    database, _ = Database.create(tmp_path / "C.fintrack", "pass", params=FAST)
    yield Repositories(database)
    database.close()


@pytest.fixture
def bank(repos: Repositories) -> Account:
    """A current account, which is the only place the banking vocabulary
    - card debits, securities, cash machines - ever appears."""
    return repos.accounts.add(
        Account(name="Current", kind=AccountKind.CHECKING, opening_date=date(2026, 1, 1))
    )


@pytest.fixture
def card(repos: Repositories) -> Account:
    return repos.accounts.add(
        Account(
            name="Visa",
            kind=AccountKind.CARD,
            opening_date=date(2026, 1, 1),
            charge_day=2,
        )
    )


_COUNTER = {"n": 0}


def a_row(
    repos: Repositories,
    account: Account,
    merchant: str,
    amount: str = "-100.00",
    *,
    category_id: int | None = None,
    source: CategorySource | None = None,
) -> Transaction:
    _COUNTER["n"] += 1
    assert account.id is not None
    when = date(2026, 12, 1 + _COUNTER["n"] % 27)
    return repos.transactions.add(
        Transaction(
            account_id=account.id,
            purchase_date=when,
            charge_date=when,
            amount=Money.parse(amount),
            merchant_raw=merchant,
            identity_hash=f"row{_COUNTER['n']:05d}".ljust(16, "x"),
            category_id=category_id,
            category_source=source,
        )
    )


def named(repos: Repositories) -> dict[str, str]:
    """Every row's merchant against the name of its category."""
    names = {category.id: category.name for category in repos.categories.list_all()}
    return {
        row.merchant_raw: names.get(row.category_id, "")
        for row in repos.transactions.page(None, limit=200)
    }


# ---------------------------------------------------------------------------
# The starter set itself
# ---------------------------------------------------------------------------


def test_a_new_ledger_can_be_given_categories_at_all() -> None:
    """The gap this closes: there were none, and nothing could make one.

    A fresh database has an empty `category` table and no screen in the
    application creates a category, so the picker opened on an empty
    list and every row stayed uncategorised for good.
    """
    categories = default_categories()
    assert len(categories) > 10
    assert {category.kind for category in categories} == {
        CategoryKind.EXPENSE,
        CategoryKind.INCOME,
        CategoryKind.TRANSFER,
    }
    assert len({category.name for category in categories}) == len(categories)
    assert [category.display_order for category in categories] == list(range(len(categories)))


def test_no_starter_pattern_is_swallowed_by_an_earlier_one() -> None:
    """**The ordering hazard, asserted rather than hoped for.**

    Matching is `contains` and first match wins, so if an earlier
    pattern appears inside a later one, the later rule can never fire:
    every merchant that would match it matches the earlier rule first.
    A bare `סופר` would have taken `סופר פארם` - a pharmacy filed as a
    supermarket, which nobody would notice until a year of spending was
    in the wrong column.
    """
    patterns = [rule.pattern for rule in STARTER_RULES]
    assert len(set(patterns)) == len(patterns), "the same pattern twice"

    swallowed = [
        (earlier, later)
        for index, earlier in enumerate(patterns)
        for later in patterns[index + 1 :]
        if earlier in later
    ]
    assert swallowed == [], f"these later rules can never fire: {swallowed}"


def test_a_rule_whose_category_is_gone_is_skipped_not_fatal() -> None:
    """Somebody may delete a category they do not want. Refusing to
    write any rules because one target is missing would be a worse
    answer than writing the rest."""
    everything = {category.name: index + 1 for index, category in enumerate(default_categories())}
    complete = build_rules(everything)

    without_health = {name: id_ for name, id_ in everything.items() if name != HEALTH}
    partial = build_rules(without_health)

    assert 0 < len(partial) < len(complete)
    assert all(rule.set_category_id != everything[HEALTH] for rule in partial)


def test_starter_rules_are_tried_in_the_order_they_are_written() -> None:
    """Priority descends with position, because the engine tries the
    highest priority first and the list is written most-specific-first."""
    rules = build_rules(
        {category.name: index + 1 for index, category in enumerate(default_categories())}
    )
    priorities = [rule.priority for rule in rules]
    assert priorities == sorted(priorities, reverse=True)
    assert len(set(priorities)) == len(priorities), "two rules with one priority"


# ---------------------------------------------------------------------------
# Seeding
# ---------------------------------------------------------------------------


def test_seeding_fills_an_empty_ledger(repos: Repositories) -> None:
    assert repos.categories.list_all() == []

    result = seed_starter_data(repos)

    assert result.did_anything
    assert result.categories_added == len(default_categories())
    assert result.rules_added == len(STARTER_RULES)
    assert len(repos.categories.list_all()) == len(default_categories())


def test_seeding_twice_adds_nothing_the_second_time(repos: Repositories) -> None:
    """It runs whenever a ledger is opened with no categories in it, so
    being asked twice is the normal case and not an error."""
    first = seed_starter_data(repos)
    second = seed_starter_data(repos)

    assert first.did_anything
    assert not second.did_anything
    assert len(repos.categories.list_all()) == first.categories_added
    assert len(repos.rules.list_all()) == first.rules_added


def test_a_ledger_with_categories_and_no_rules_is_still_given_rules(
    repos: Repositories,
) -> None:
    """The bug a user reported, as a test.

    Their transactions screen read `Uncategorised` down every row and
    pressing Categorise changed nothing. The cause was this function's
    first gate: it refused to seed if a single category existed, and
    their ledger had one they had made by hand. Categories without
    rules is a ledger that can never match anything, and the gate meant
    it could never be given any.
    """
    repos.categories.add(Category(name="חופשות", kind=CategoryKind.EXPENSE, display_order=0))

    result = seed_starter_data(repos)

    assert result.rules_added == len(STARTER_RULES)
    assert repos.rules.list_all(), "a ledger with no rules matches nothing"


def test_a_category_already_there_is_used_rather_than_duplicated(
    repos: Repositories,
) -> None:
    """Seeding into a ledger that already uses one of these names must
    join it, not make a second category with the same name - two
    `מזון וסופרמרקט` rows would split the user's own history in half."""
    mine = repos.categories.add(
        Category(name=GROCERIES, kind=CategoryKind.EXPENSE, display_order=0)
    )

    seed_starter_data(repos)

    groceries = [c for c in repos.categories.list_all() if c.name == GROCERIES]
    assert len(groceries) == 1
    assert groceries[0].id == mine.id


def test_a_shop_no_chain_list_could_know_is_caught_by_its_kind(
    repos: Repositories, card: Account
) -> None:
    """The generic words at the foot of the rule list are the layer that
    reaches a local business, and they are the reason the list is worth
    more than the chains in it.

    `שוק הירקות של אבי` is nobody's national brand. It is a grocer,
    and it says so in its name, which is how a shipped rule set can
    place a shop it has never heard of.
    """
    seed_starter_data(repos)
    a_row(repos, card, "שוק הירקות של אבי")

    categorise_unfiled(repos)

    assert named(repos)["שוק הירקות של אבי"] == GROCERIES


def test_seeding_does_not_resurrect_a_category_somebody_deleted(
    repos: Repositories,
) -> None:
    """A delete is a decision, and seeding must not overrule it.

    This failed when written: the first `seed_starter_data` matched on
    names and added back whatever was missing, and a deleted category
    is missing. Seeding now asks only whether the ledger has any
    categories at all, which is the question it actually meant.
    """
    seed_starter_data(repos)
    unwanted = next(c for c in repos.categories.list_all() if c.name == GROCERIES)
    assert unwanted.id is not None
    repos.categories.delete(unwanted.id)

    seed_starter_data(repos)

    assert GROCERIES not in {c.name for c in repos.categories.list_all()}


def test_seeding_leaves_an_edited_rule_set_alone(repos: Repositories) -> None:
    """Rules exist to point at the categories seeded with them, so once
    a ledger has a taxonomy the starter set stays out of it - including
    when the user has thinned the rules down to the ones they want."""
    seed_starter_data(repos)
    mine = repos.rules.list_all()[0]
    assert mine.id is not None
    repos.rules.delete(mine.id)
    before = len(repos.rules.list_all())

    added = seed_starter_data(repos).rules_added

    assert added == 0
    assert len(repos.rules.list_all()) == before


# ---------------------------------------------------------------------------
# Filing what is already there
# ---------------------------------------------------------------------------


def test_a_row_reaches_the_category_its_merchant_means(repos: Repositories, card: Account) -> None:
    """The join, end to end, on the Hebrew a statement actually carries."""
    seed_starter_data(repos)
    a_row(repos, card, "שופרסל דיל רחובות", "-335.38")
    a_row(repos, card, "ארומה סניף ראשון", "-69.00")
    a_row(repos, card, "טלזר 019 שירותי תקשורת", "-25.90")

    result = categorise_unfiled(repos)

    assert result.filed == 3
    assert named(repos) == {
        "שופרסל דיל רחובות": GROCERIES,
        "ארומה סניף ראשון": EATING_OUT,
        "טלזר 019 שירותי תקשורת": TELECOM,
    }


def test_a_pharmacy_is_not_filed_as_a_supermarket(repos: Repositories, card: Account) -> None:
    """The ordering hazard again, as a row rather than as a list.

    `test_no_starter_pattern_is_swallowed_by_an_earlier_one` is the
    general claim; this is the instance that made the rule necessary,
    and it would survive a reordering that the general test is written
    the wrong way round to catch.
    """
    seed_starter_data(repos)
    a_row(repos, card, "סופר פארם הרצל רחובות", "-55.90")

    categorise_unfiled(repos)

    assert named(repos) == {"סופר פארם הרצל רחובות": HEALTH}


def test_a_merchant_nothing_recognises_is_left_alone(repos: Repositories, card: Account) -> None:
    """**Not a failure.** Below the threshold the categoriser abstains.
    An uncategorised row is a job somebody can see; a wrongly
    categorised row is a wrong number in a report nobody looks for."""
    seed_starter_data(repos)
    a_row(repos, card, "עסק שאיש לא מכיר", "-64.20")

    result = categorise_unfiled(repos)

    assert result.considered == 1
    assert result.filed == 0
    assert result.left_alone == 1
    assert named(repos) == {"עסק שאיש לא מכיר": ""}


def test_a_row_the_user_filed_is_never_refiled(repos: Repositories, card: Account) -> None:
    """**The one thing this pass must not do.**

    A row somebody put somewhere by hand is the ground truth the
    learning layer is built from. A tidy-up that quietly moved it would
    destroy the only signal in the system known to be right - and would
    do it to the rows the user cared enough to touch.
    """
    seed_starter_data(repos)
    wrong_on_purpose = next(c for c in repos.categories.list_all() if c.name == EATING_OUT)
    assert wrong_on_purpose.id is not None
    a_row(
        repos,
        card,
        "שופרסל דיל רחובות",
        category_id=wrong_on_purpose.id,
        source=CategorySource.USER,
    )

    result = categorise_unfiled(repos)

    assert result.considered == 0
    assert named(repos) == {"שופרסל דיל רחובות": EATING_OUT}


def test_an_automatic_decision_says_it_was_automatic(repos: Repositories, card: Account) -> None:
    """docs/DESIGN.md section 1: every automatic decision is visible.
    A later reader has to be able to tell a guess from a choice."""
    seed_starter_data(repos)
    a_row(repos, card, "שופרסל דיל רחובות")

    categorise_unfiled(repos)

    row = repos.transactions.page(None, limit=5)[0]
    assert row.category_source == CategorySource.RULE
    assert row.category_source != CategorySource.USER
    assert row.confidence == 100


def test_a_pass_is_undoable_in_batches_not_row_by_row(repos: Repositories, card: Account) -> None:
    """A thousand rows going to four categories should be four things to
    undo, not a thousand."""
    seed_starter_data(repos)
    for _ in range(4):
        a_row(repos, card, "שופרסל דיל רחובות")
    for _ in range(3):
        a_row(repos, card, "ארומה סניף ראשון")

    result = categorise_unfiled(repos)

    assert result.filed == 7
    assert len(result.batch_ids) == 2
    assert len(set(result.batch_ids)) == 2


def test_the_merchant_layer_learns_from_what_the_user_filed(
    repos: Repositories, card: Account
) -> None:
    """The second layer is a fact about this database, not something
    that ships with the program - so a merchant no rule mentions still
    goes where the user has been putting it.

    The merchant here is deliberately one no starter pattern matches,
    and the category deliberately one no rule would choose for it. A
    name like `מכולת השכונה` would have proved nothing: the rules
    already send `מכולת` to groceries, so the assertion would have held
    with the memory empty and the learning layer never reached.

    The assertion under it earns its keep. The first merchant chosen
    here was a florist, and widening the starter set later added
    `פרחים` - which would have turned this into a test of the rules
    wearing a learning test's name, silently, had the guard not
    failed the moment the rule landed.
    """
    seed_starter_data(repos)
    invented = "סטודיו לקרמיקה של נועה"
    assert all(rule.pattern not in invented for rule in STARTER_RULES), (
        "pick a merchant the rules do not already know"
    )

    chosen = next(c for c in repos.categories.list_all() if c.name == GIFTS)
    assert chosen.id is not None
    for _ in range(4):
        a_row(repos, card, invented, category_id=chosen.id, source=CategorySource.USER)

    unfiled = a_row(repos, card, invented)
    assert unfiled.category_id is None

    categoriser = categoriser_for(repos)
    assert categoriser.memory.size > 0

    categorise_unfiled(repos)

    after = repos.transactions.get(unfiled.id or 0)
    assert after.category_id == chosen.id


def test_filing_nothing_is_not_an_error(repos: Repositories) -> None:
    """The control: an empty ledger, and a pass over it that reports
    honestly rather than raising or claiming work it did not do."""
    seed_starter_data(repos)

    result = categorise_unfiled(repos)

    assert result.considered == 0
    assert result.filed == 0
    assert result.batch_ids == ()


def test_a_ledger_seeded_by_an_older_version_is_topped_up(repos: Repositories) -> None:
    """The bug the user met: new rules never reached an existing database.

    Seeding asked one question - has this ledger got rules - and a
    ledger seeded when the shipped list held sixty-five of them
    answered yes forever. The list grew to two hundred and the two
    hundred went to nobody who already had the program. The user
    imported a real bank statement and watched the card debits, the
    securities purchases and the tax refunds come back
    `Uncategorised`, every one of them something the shipped set knew.

    Simulated here by seeding a short list by hand, which is what an
    older version would have left behind.
    """
    categories = {c.name: c.id for c in default_categories()}
    for category in default_categories():
        stored = repos.categories.add(category)
        categories[category.name] = stored.id
    for rule in build_rules(categories)[:20]:
        repos.rules.add(rule)
    before = {rule.pattern for rule in repos.rules.list_all()}
    assert len(before) == 20

    added = seed_starter_data(repos).rules_added

    after = {rule.pattern for rule in repos.rules.list_all()}
    assert added == len(STARTER_RULES) - 20
    assert after == {starter.pattern for starter in STARTER_RULES}
    assert before < after


def test_a_top_up_does_not_put_back_a_rule_the_user_deleted(repos: Repositories) -> None:
    """The property the one-shot gate protected, kept without it.

    Absent from the rule table means two different things - never
    offered, or thrown away - and nothing in the rules themselves tells
    them apart, so what has been offered is written down. Putting back
    what somebody deleted would be the program arguing with them, and
    is a worse failure than withholding something new.
    """
    seed_starter_data(repos)
    unwanted = next(r for r in repos.rules.list_all() if r.pattern == STARTER_RULES[0].pattern)
    assert unwanted.id is not None
    repos.rules.delete(unwanted.id)

    added = seed_starter_data(repos).rules_added

    assert added == 0
    assert STARTER_RULES[0].pattern not in {r.pattern for r in repos.rules.list_all()}


def test_a_top_up_restamps_the_order_of_the_rules_already_there(repos: Repositories) -> None:
    """Priority is position, and two versions number on two scales.

    `build_rules` numbers from the length of the list, so a rule
    written when the list held twenty entries sits near priority 200
    and the same rule in a list of two hundred sits near 2000. Left
    alone, almost every rule added by a top-up would outrank almost
    every rule already there whatever the list declares, and
    `סופר פארם` - deliberately first in the whole set - would lose to
    the generic `מרקט` at the foot of it.
    """
    categories = {}
    for category in default_categories():
        categories[category.name] = repos.categories.add(category).id
    for rule in build_rules(categories)[:20]:
        repos.rules.add(rule)

    seed_starter_data(repos)

    shipped = build_rules(categories)
    want = {rule.pattern: rule.priority for rule in shipped}
    assert all(rule.priority == want[rule.pattern] for rule in repos.rules.list_all())
    order = [rule.pattern for rule in repos.rules.list_all()]
    assert order == [rule.pattern for rule in shipped]


def test_a_rule_the_user_wrote_keeps_its_place_through_a_top_up(repos: Repositories) -> None:
    """The control for the re-stamping: only the shipped set is moved."""
    seed_starter_data(repos)
    kitchen = next(c for c in repos.categories.list_all() if c.name == GROCERIES)
    mine = repos.rules.add(
        Rule(
            field=RuleField.MERCHANT,
            match=RuleMatch.CONTAINS,
            pattern="the shop on my corner",
            priority=999_999,
            set_category_id=kitchen.id,
        )
    )

    seed_starter_data(repos)

    assert next(r for r in repos.rules.list_all() if r.id == mine.id).priority == 999_999


def test_a_securities_purchase_is_saving_and_not_spending(
    repos: Repositories, bank: Account
) -> None:
    """`513932 נע-קניה`, minus three and a half thousand shekels.

    A bank writes a securities purchase exactly as it writes a payment,
    and the ledger read the minus sign and filed it under spending - so
    a household that put money aside was reported as a household that
    got rid of it. `נע` is the bank's abbreviation for `ניירות ערך`.
    The money has not gone anywhere; it has changed shape.
    """
    seed_starter_data(repos)
    a_row(repos, bank, "513932 נע-קניה", "-3499.39")
    a_row(repos, bank, "513932 נע-מכירה", "1000.00")

    categorise_unfiled(repos)

    assert named(repos)["513932 נע-קניה"] == SAVINGS
    assert named(repos)["513932 נע-מכירה"] == SAVINGS
    saving = next(c for c in repos.categories.list_all() if c.name == SAVINGS)
    assert saving.kind is CategoryKind.TRANSFER


def test_saving_is_kept_out_of_what_was_spent(repos: Repositories, bank: Account) -> None:
    """Which is the point of filing it under a transfer-kind category.

    A category whose kind is `transfer` is excluded by
    `include_transfers=False`, which is what every spending figure in
    the application passes. Without that the previous test would be a
    label with no consequence.
    """
    seed_starter_data(repos)
    a_row(repos, bank, "513932 נע-קניה", "-3499.39")
    a_row(repos, bank, "שופרסל דיל", "-220.00")

    categorise_unfiled(repos)

    spent = repos.transactions.total(TransactionFilter(include_transfers=False))
    assert spent == Money.parse("-220.00")


def test_the_monthly_card_debit_is_not_spending_either(repos: Repositories, bank: Account) -> None:
    """The row that made a ledger count its credit card twice.

    On a current account `1234 - כרטיסי אשראי` is the money leaving for
    the card, and the card's own statement itemises what that money
    paid for. Both are real rows. Counted as spending, both, the month
    costs twice what it cost.
    """
    seed_starter_data(repos)
    a_row(repos, bank, "1234 - כרטיסי אשראי", "-4210.00")
    a_row(repos, bank, '5672 - ישראכרט בע"מ', "-16546.23")

    categorise_unfiled(repos)

    assert named(repos)["1234 - כרטיסי אשראי"] == TRANSFER
    assert named(repos)['5672 - ישראכרט בע"מ'] == TRANSFER
    assert repos.transactions.total(TransactionFilter(include_transfers=False)) == Money.zero()
