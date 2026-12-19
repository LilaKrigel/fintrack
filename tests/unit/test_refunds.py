"""Tests for refund matching (work package S26).

The build plan asks for four: an exact refund, a partial one, a refund
months later, and a genuine income payment from a merchant that must
not be mistaken for one.

**The acceptance criterion is the returned coat**, and it has two
halves that fail in opposite directions. Without netting, the clothing
category still shows the 400 that was spent; without keeping the credit
out of income, the month gains 400 of income it never had. So the test
asserts both, and a control beside it shows the same ledger getting
both wrong when the refunds are not matched.

**The fourth test is the one that protects the other three.** A matcher
keen enough to explain every credit will happily explain a salary, and
the money then vanishes out of the income total into some category it
has nothing to do with - a quieter and worse failure than a refund left
unmatched. Three separate guards are tested: no earlier charge from
that shop, a credit already filed as income, and a credit from a
different account.

**Nothing is deleted.** `net_total` is asserted equal to the raw sum of
every amount, because netting moves money between categories and must
never create or destroy any - including for a credit only partly
explained, which is where an off-by-one in the arithmetic would hide.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta

import pytest

from fintrack.core.models import CategoryKind, Transaction
from fintrack.core.money import Money
from fintrack.core.refunds import (
    AGE_PENALTY_PER_MONTH,
    FULL,
    PARTIAL,
    WINDOW_DAYS,
    Matching,
    RefundError,
    age_in_days,
    could_refund,
    find_refunds,
    income_after,
    is_income,
    linked,
    merchant_key,
    net_by_category,
    net_total,
    score,
)

M = Money.parse

CARD = 1
BANK = 2
CLOTHING = 10
GROCERIES = 11
SALARY = 12
KINDS = {
    CLOTHING: CategoryKind.EXPENSE,
    GROCERIES: CategoryKind.EXPENSE,
    SALARY: CategoryKind.INCOME,
}

_COUNTER = {"n": 0}


def a_row(
    amount: str,
    *,
    shop: str = "CASTRO",
    on: date = date(2026, 3, 1),
    account: int = CARD,
    category: int | None = CLOTHING,
    merchant: int | None = None,
    transfer: int | None = None,
) -> Transaction:
    _COUNTER["n"] += 1
    return Transaction(
        account_id=account,
        purchase_date=on,
        charge_date=on,
        amount=M(amount),
        merchant_raw=shop,
        identity_hash=f"h{_COUNTER['n']}".ljust(16, "0"),
        id=_COUNTER["n"],
        category_id=category,
        merchant_id=merchant,
        transfer_id=transfer,
    )


def raw_total(rows: list[Transaction]) -> Money:
    return sum((row.amount for row in rows), Money.zero())


# ---------------------------------------------------------------------------
# The coat
# ---------------------------------------------------------------------------

COAT = "-400"
RETURNED = "400"


def a_month() -> list[Transaction]:
    """A coat bought and sent back, with the rest of the month around it."""
    return [
        a_row(COAT, shop="CASTRO", on=date(2026, 3, 4)),
        a_row("-820", shop="SHUFERSAL", on=date(2026, 3, 6), category=GROCERIES),
        a_row(RETURNED, shop="CASTRO", on=date(2026, 3, 18), category=None),
    ]


def test_a_returned_coat_leaves_the_clothing_total_alone() -> None:
    rows = a_month()
    matching = find_refunds(rows, kinds=KINDS)
    lines = net_by_category(rows, matching)

    assert lines[CLOTHING].net == M("0"), "the coat cost nothing in the end"
    assert lines[GROCERIES].net == M("-820")
    assert income_after(rows, matching) == M("0"), "a refund is not income"


def test_without_matching_the_month_is_wrong_in_both_directions() -> None:
    """The control. Without it the test above passes on an empty matcher."""
    rows = a_month()
    nothing = Matching()
    lines = net_by_category(rows, nothing)

    assert lines[CLOTHING].net == M("-400"), "unmatched, the coat still shows as spent"
    assert income_after(rows, nothing) == M("400"), "unmatched, the credit is income"


def test_both_rows_are_still_there_afterwards() -> None:
    rows = a_month()
    matching = find_refunds(rows, kinds=KINDS)
    assert len(linked(rows, matching)) == len(rows)
    assert len(rows) == 3


def test_the_credit_points_at_the_charge_it_undoes() -> None:
    rows = a_month()
    marked = linked(rows, find_refunds(rows, kinds=KINDS))
    assert marked[2].refund_of_txn_id == rows[0].id
    assert marked[0] is rows[0], "a charge is not rewritten"
    assert marked[1] is rows[1], "a row with nothing to do with it is not rewritten"


# ---------------------------------------------------------------------------
# Exact, partial, and later
# ---------------------------------------------------------------------------


def test_an_exact_refund() -> None:
    rows = [a_row("-400", on=date(2026, 3, 4)), a_row("400", on=date(2026, 3, 18))]
    matching = find_refunds(rows, kinds=KINDS)

    assert len(matching.refunds) == 1
    refund = matching.refunds[0]
    assert refund.is_full
    assert not refund.is_partial
    assert refund.amount == M("400")
    assert refund.confidence == FULL
    assert refund.category_id == CLOTHING
    assert "refund of" in refund.sentence


def test_a_partial_refund() -> None:
    """One jumper out of three sent back."""
    rows = [a_row("-600", on=date(2026, 3, 4)), a_row("200", on=date(2026, 3, 18))]
    matching = find_refunds(rows, kinds=KINDS)

    refund = matching.refunds[0]
    assert refund.is_partial
    assert refund.amount == M("200")
    assert refund.confidence == PARTIAL
    assert "partial refund of" in refund.sentence
    assert net_by_category(rows, matching)[CLOTHING].net == M("-400")


def test_two_partial_refunds_draw_the_same_charge_down() -> None:
    """Not three refunds of one charge: the charge runs out."""
    rows = [
        a_row("-600", on=date(2026, 3, 4)),
        a_row("200", on=date(2026, 3, 10)),
        a_row("200", on=date(2026, 3, 12)),
        a_row("200", on=date(2026, 3, 14)),
    ]
    matching = find_refunds(rows, kinds=KINDS)
    assert matching.total == M("600")
    assert net_by_category(rows, matching)[CLOTHING].net == M("0")


def test_a_fourth_credit_against_an_exhausted_charge_is_income() -> None:
    rows = [
        a_row("-400", on=date(2026, 3, 4)),
        a_row("400", on=date(2026, 3, 10)),
        a_row("400", on=date(2026, 3, 12)),
    ]
    matching = find_refunds(rows, kinds=KINDS)
    assert matching.total == M("400")
    assert len(matching.income) == 1
    assert income_after(rows, matching) == M("400")
    assert matching.refunds[0].credit is rows[1], "the earlier credit is the refund"
    assert matching.income[0] is rows[2]


def test_a_credit_larger_than_its_charge_is_part_refund_and_part_income() -> None:
    """300 back against a 200 charge is 200 explained and 100 that is not,
    and rounding that either way loses a hundred shekels."""
    rows = [a_row("-200", on=date(2026, 3, 4)), a_row("300", on=date(2026, 3, 18))]
    matching = find_refunds(rows, kinds=KINDS)

    assert matching.total == M("200")
    assert income_after(rows, matching) == M("100")
    assert net_total(rows, matching) == raw_total(rows)


def test_a_refund_months_later_is_still_a_refund() -> None:
    """A warranty return or a cancelled course lands long after the day
    the law gives for changing your mind."""
    bought = date(2026, 1, 4)
    rows = [a_row("-400", on=bought), a_row("400", on=bought + timedelta(days=120))]
    matching = find_refunds(rows, kinds=KINDS)

    assert len(matching.refunds) == 1
    assert matching.refunds[0].age_days == 120
    assert matching.refunds[0].confidence == FULL - AGE_PENALTY_PER_MONTH * 4


def test_a_credit_beyond_the_window_is_income() -> None:
    bought = date(2026, 1, 4)
    rows = [a_row("-400", on=bought), a_row("400", on=bought + timedelta(days=WINDOW_DAYS + 1))]
    matching = find_refunds(rows, kinds=KINDS)
    assert not matching.refunds
    assert income_after(rows, matching) == M("400")


def test_a_credit_before_its_charge_is_not_its_refund() -> None:
    """Time runs one way. A credit that arrived first is something else."""
    rows = [a_row("400", on=date(2026, 3, 1)), a_row("-400", on=date(2026, 3, 18))]
    assert not find_refunds(rows, kinds=KINDS).refunds


def test_an_exact_reversal_is_preferred_over_an_older_near_miss() -> None:
    older = a_row("-900", on=date(2026, 1, 4))
    exact = a_row("-400", on=date(2026, 2, 4))
    rows = [older, exact, a_row("400", on=date(2026, 3, 1))]
    matching = find_refunds(rows, kinds=KINDS)

    assert len(matching.refunds) == 1, "the credit stops once it is used up"
    assert matching.refunds[0].charge is exact
    assert matching.refunds[0].is_full


def test_where_nothing_reverses_exactly_the_oldest_charge_is_drawn_down() -> None:
    older = a_row("-900", on=date(2026, 1, 4))
    newer = a_row("-900", on=date(2026, 2, 4))
    rows = [older, newer, a_row("400", on=date(2026, 3, 1))]
    assert find_refunds(rows, kinds=KINDS).refunds[0].charge is older


# ---------------------------------------------------------------------------
# What must not be mistaken for a refund
# ---------------------------------------------------------------------------


def test_a_salary_is_not_a_refund_even_from_a_shop_you_buy_from() -> None:
    """Working at the supermarket you shop at is not unusual, and a
    matcher keen enough to explain every credit will take the salary."""
    rows = [
        a_row("-820", shop="SHUFERSAL", on=date(2026, 3, 2), category=GROCERIES),
        a_row("9000", shop="SHUFERSAL", on=date(2026, 3, 28), category=SALARY),
    ]
    matching = find_refunds(rows, kinds=KINDS)

    assert not matching.refunds
    assert income_after(rows, matching) == M("9000")
    assert net_by_category(rows, matching)[GROCERIES].net == M("-820")


def test_a_small_payment_filed_as_income_is_left_alone() -> None:
    """The guard is the filing, not the size: the amounts here match
    exactly, which is precisely when a matcher is most tempted."""
    rows = [
        a_row("-820", shop="SHUFERSAL", on=date(2026, 3, 2), category=GROCERIES),
        a_row("820", shop="SHUFERSAL", on=date(2026, 3, 28), category=SALARY),
    ]
    assert not find_refunds(rows, kinds=KINDS).refunds
    assert is_income(rows[1], KINDS)


def test_a_credit_with_no_charge_behind_it_is_income() -> None:
    rows = [
        a_row("-820", shop="SHUFERSAL", on=date(2026, 3, 2), category=GROCERIES),
        a_row("400", shop="MISRAD HAPNIM", on=date(2026, 3, 28), category=None),
    ]
    matching = find_refunds(rows, kinds=KINDS)
    assert not matching.refunds
    assert income_after(rows, matching) == M("400")


def test_a_credit_on_another_account_is_not_a_refund() -> None:
    """A refund goes back to the card it was paid with. A credit to the
    bank from the same shop is a different arrangement."""
    rows = [
        a_row("-400", account=CARD, on=date(2026, 3, 4)),
        a_row("400", account=BANK, on=date(2026, 3, 18)),
    ]
    assert not find_refunds(rows, kinds=KINDS).refunds


def test_a_credit_from_a_different_shop_is_not_a_refund() -> None:
    rows = [
        a_row("-400", shop="CASTRO", on=date(2026, 3, 4)),
        a_row("400", shop="ZARA", on=date(2026, 3, 18)),
    ]
    assert not find_refunds(rows, kinds=KINDS).refunds


def test_a_row_already_linked_as_a_transfer_is_not_a_refund() -> None:
    rows = [
        a_row("-400", on=date(2026, 3, 4)),
        a_row("400", on=date(2026, 3, 18), transfer=9),
    ]
    assert not find_refunds(rows, kinds=KINDS).refunds


def test_without_the_category_kinds_a_salary_is_only_as_safe_as_its_amount() -> None:
    """Stated rather than hidden: the income guard needs the category
    table, and a caller that does not pass one gets the other guards
    only. The shop here has an earlier charge, so this one gets through."""
    rows = [
        a_row("-9000", shop="SHUFERSAL", on=date(2026, 3, 2), category=GROCERIES),
        a_row("9000", shop="SHUFERSAL", on=date(2026, 3, 28), category=SALARY),
    ]
    assert find_refunds(rows).refunds
    assert not find_refunds(rows, kinds=KINDS).refunds


# ---------------------------------------------------------------------------
# Identifying the shop
# ---------------------------------------------------------------------------


def test_two_spellings_of_one_shop_are_one_shop() -> None:
    rows = [
        a_row("-400", shop="CASTRO  TEL AVIV 4471", on=date(2026, 3, 4)),
        a_row("400", shop="castro tel aviv 4471", on=date(2026, 3, 18)),
    ]
    assert find_refunds(rows, kinds=KINDS).refunds


def test_a_resolved_merchant_beats_the_text() -> None:
    """Once a person has said these two rows are the same shop, the text
    stops mattering - which is the point of resolving them."""
    rows = [
        a_row("-400", shop="CASTRO", merchant=7, on=date(2026, 3, 4)),
        a_row("400", shop="C.A.S.T.R.O LTD", merchant=7, on=date(2026, 3, 18)),
    ]
    assert find_refunds(rows, kinds=KINDS).refunds
    assert merchant_key(rows[0]) == merchant_key(rows[1])


def test_two_different_resolved_merchants_are_two_shops() -> None:
    rows = [
        a_row("-400", shop="CASTRO", merchant=7, on=date(2026, 3, 4)),
        a_row("400", shop="CASTRO", merchant=8, on=date(2026, 3, 18)),
    ]
    assert not find_refunds(rows, kinds=KINDS).refunds


# ---------------------------------------------------------------------------
# Nothing is created or destroyed
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "amounts",
    [
        ("-400", "400"),
        ("-600", "200"),
        ("-200", "300"),
        ("-600", "200", "200", "200", "200"),
        ("-400", "-820", "400", "100"),
    ],
)
def test_netting_moves_money_without_losing_any(amounts: tuple[str, ...]) -> None:
    rows = [
        a_row(amount, on=date(2026, 3, 1) + timedelta(days=offset))
        for offset, amount in enumerate(amounts)
    ]
    matching = find_refunds(rows, kinds=KINDS)
    assert net_total(rows, matching) == raw_total(rows)


def test_a_category_line_separates_what_was_spent_from_what_came_back() -> None:
    rows = [a_row("-600", on=date(2026, 3, 4)), a_row("200", on=date(2026, 3, 18))]
    line = net_by_category(rows, find_refunds(rows, kinds=KINDS))[CLOTHING]
    assert line.spent == M("-600")
    assert line.refunded == M("200")
    assert line.net == M("-400")


def test_a_refund_lands_on_the_charges_category_not_the_credits() -> None:
    """A shop does not know what you filed its charge under."""
    rows = [
        a_row("-400", category=CLOTHING, on=date(2026, 3, 4)),
        a_row("400", category=None, on=date(2026, 3, 18)),
    ]
    lines = net_by_category(rows, find_refunds(rows, kinds=KINDS))
    assert lines[CLOTHING].net == M("0")
    assert lines[None].net == M("0")


# ---------------------------------------------------------------------------
# Odds and ends
# ---------------------------------------------------------------------------


def test_a_caller_can_ask_for_only_the_certain_refunds() -> None:
    bought = date(2026, 1, 4)
    rows = [a_row("-600", on=bought), a_row("200", on=bought + timedelta(days=120))]
    assert find_refunds(rows, kinds=KINDS).refunds
    assert not find_refunds(rows, kinds=KINDS, floor=95).refunds


def test_age_is_counted_from_the_purchase() -> None:
    charge = a_row("-400", on=date(2026, 1, 4))
    credit = a_row("400", on=date(2026, 3, 5))
    assert age_in_days(credit, charge) == 60
    assert could_refund(credit, charge)


def test_age_ignores_the_day_the_card_was_debited() -> None:
    """Both rows land on one card statement, five weeks after the first
    of them was bought. The purchase dates are what a refund is about."""
    charge = replace(a_row("-400", on=date(2026, 1, 4)), charge_date=date(2026, 2, 10))
    credit = replace(a_row("400", on=date(2026, 1, 20)), charge_date=date(2026, 2, 10))
    assert age_in_days(credit, charge) == 16
    assert find_refunds([charge, credit], kinds=KINDS).refunds[0].age_days == 16


def test_two_debits_are_not_a_refund() -> None:
    earlier = a_row("-400", on=date(2026, 3, 4))
    later = a_row("-400", on=date(2026, 3, 18))
    assert not could_refund(later, earlier)
    assert not could_refund(earlier, later)


def test_a_credit_on_the_last_day_of_the_window_is_still_a_refund() -> None:
    bought = date(2026, 1, 4)
    rows = [a_row("-400", on=bought), a_row("400", on=bought + timedelta(days=WINDOW_DAYS))]
    assert find_refunds(rows, kinds=KINDS).refunds


def test_scoring_a_pair_directly() -> None:
    charge = a_row("-400", on=date(2026, 1, 4))
    credit = a_row("400", on=date(2026, 1, 4))
    assert score(credit, charge, M("400")).confidence == FULL
    assert score(credit, charge, M("150")).confidence == PARTIAL


def test_an_unsaved_charge_cannot_be_pointed_at() -> None:
    rows = a_month()
    matching = find_refunds(rows, kinds=KINDS)
    unsaved = [
        Transaction(
            account_id=row.account_id,
            purchase_date=row.purchase_date,
            charge_date=row.charge_date,
            amount=row.amount,
            merchant_raw=row.merchant_raw,
            identity_hash=row.identity_hash,
            category_id=row.category_id,
        )
        for row in rows
    ]
    with pytest.raises(RefundError, match="saved"):
        linked(unsaved, find_refunds(unsaved, kinds=KINDS))
    assert matching.refunds, "the saved version does match, so the guard is the difference"


def test_matching_groups_its_refunds_by_credit() -> None:
    rows = [
        a_row("-200", on=date(2026, 3, 1)),
        a_row("-200", on=date(2026, 3, 2)),
        a_row("400", on=date(2026, 3, 18)),
    ]
    matching = find_refunds(rows, kinds=KINDS)
    grouped = matching.by_credit
    assert len(grouped) == 1
    assert len(grouped[rows[2].identity_hash]) == 2
    assert matching.total == M("400")

    marked = linked(rows, matching)
    assert marked[2].refund_of_txn_id == rows[0].id, (
        "the column holds one charge, and it is the first one drawn down"
    )
