"""Tests for billing cycles and card payments (work package S25).

The build plan asks for four: a full cycle with its payment, a payment
that does not match its cycle, a cycle crossing a year boundary, and
the double-counting regression asserted explicitly.

**The regression test is the one that matters**, and it is written so
that it cannot pass by accident. The month's real spending is worked
out by hand as a literal, the card purchases and the paying debit are
both put in the ledger, and the assertion is that the total equals the
hand-worked figure rather than twice it. Beside it is the control: the
same ledger without the settlement, where the total *is* doubled. A
test that only checked the first half would still pass if this module
removed every row it touched.

**A debit that does not match its cycle is reported, not corrected.**
The test asserts the difference and the direction, because "roughly
settled" is not a thing a ledger can say.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from fintrack.core.billing import (
    OVER,
    PAYMENT_WINDOW,
    SETTLED,
    SHORT,
    UNCLEAR,
    UNPAID,
    BillingError,
    Cycle,
    Settlement,
    assigned,
    could_pay,
    cycle_debited_on,
    cycles,
    cycles_for,
    discrepancies,
    index_accounts,
    is_card,
    settle,
    settle_all,
    without_card_payments,
)
from fintrack.core.models import Account, AccountKind, Transaction
from fintrack.core.money import Money

M = Money.parse

BANK = 1
CARD = 2
OTHER_CARD = 3

_COUNTER = {"n": 0}


def an_account(account_id: int, kind: AccountKind) -> Account:
    return Account(
        name=f"account {account_id}",
        kind=kind,
        opening_date=date(2026, 1, 1),
        id=account_id,
        charge_day=10 if kind is AccountKind.CARD else None,
    )


def the_accounts() -> list[Account]:
    return [
        an_account(BANK, AccountKind.CHECKING),
        an_account(CARD, AccountKind.CARD),
        an_account(OTHER_CARD, AccountKind.CARD),
    ]


def a_row(
    amount: str,
    *,
    account: int = CARD,
    bought: date = date(2026, 2, 20),
    debited: date = date(2026, 3, 10),
    text: str = "SHOP",
    transfer: int | None = None,
) -> Transaction:
    _COUNTER["n"] += 1
    return Transaction(
        account_id=account,
        purchase_date=bought,
        charge_date=debited,
        amount=M(amount),
        merchant_raw=text,
        identity_hash=f"h{_COUNTER['n']}".ljust(16, "0"),
        id=_COUNTER["n"],
        transfer_id=transfer,
    )


def a_bank_debit(amount: str, *, on: date = date(2026, 3, 10)) -> Transaction:
    return a_row(f"-{amount}", account=BANK, bought=on, debited=on, text="CARD PAYMENT")


def a_cycle_of(*amounts: str, debited: date = date(2026, 3, 10)) -> list[Transaction]:
    return [
        a_row(amount, bought=debited - timedelta(days=offset + 1), debited=debited)
        for offset, amount in enumerate(amounts)
    ]


def only(found: list[Cycle]) -> Cycle:
    assert len(found) == 1, f"expected one cycle, got {len(found)}"
    return found[0]


# ---------------------------------------------------------------------------
# Where a cycle begins and ends
# ---------------------------------------------------------------------------


def test_a_cycle_runs_back_a_month_from_the_debit() -> None:
    period = cycle_debited_on(date(2026, 3, 10))
    assert period.start == date(2026, 2, 11)
    assert period.end == date(2026, 3, 10)
    assert period.charge_date == date(2026, 3, 10)


def test_a_cycle_crosses_a_year_boundary() -> None:
    """A card debited on 2 January bills most of December."""
    period = cycle_debited_on(date(2027, 1, 2))
    assert period.start == date(2026, 12, 3)
    assert period.end == date(2027, 1, 2)
    assert period.contains(date(2026, 12, 25))
    assert not period.contains(date(2026, 12, 2))


def test_a_cycle_debited_on_the_31st_opens_after_a_short_february() -> None:
    period = cycle_debited_on(date(2026, 3, 31))
    assert period.start == date(2026, 3, 1)
    assert period.end == date(2026, 3, 31)


def test_the_gap_between_closing_and_debiting_moves_the_whole_window() -> None:
    period = cycle_debited_on(date(2026, 3, 10), cutoff_days=5)
    assert period.end == date(2026, 3, 5)
    assert period.start == date(2026, 2, 6)
    assert period.charge_date == date(2026, 3, 10)


def test_a_negative_cutoff_is_refused() -> None:
    with pytest.raises(BillingError, match="cutoff_days"):
        cycle_debited_on(date(2026, 3, 10), cutoff_days=-1)


# ---------------------------------------------------------------------------
# Grouping
# ---------------------------------------------------------------------------


def test_rows_debited_on_one_day_are_one_cycle() -> None:
    rows = a_cycle_of("-1200", "-340", "-89")
    cycle = only(cycles(rows, the_accounts()))

    assert cycle.account_id == CARD
    assert cycle.charge_date == date(2026, 3, 10)
    assert cycle.total == M("-1629")
    assert cycle.due == M("1629")
    assert len(cycle.charges) == 3
    assert not cycle.refunds


def test_two_debit_days_are_two_cycles() -> None:
    rows = [
        *a_cycle_of("-1200", debited=date(2026, 2, 10)),
        *a_cycle_of("-340", "-89", debited=date(2026, 3, 10)),
    ]
    february, march = cycles(rows, the_accounts())
    assert february.charge_date == date(2026, 2, 10)
    assert february.due == M("1200")
    assert march.due == M("429")


def test_cycles_come_back_oldest_first() -> None:
    """Asserted on `cycles_for`, which is where the ordering is decided;
    `cycles` sorts again afterwards and would hide a reversal here."""
    rows = [
        *a_cycle_of("-300", debited=date(2026, 4, 10)),
        *a_cycle_of("-100", debited=date(2026, 2, 10)),
        *a_cycle_of("-200", debited=date(2026, 3, 10)),
    ]
    assert [cycle.due for cycle in cycles_for(CARD, rows)] == [M("100"), M("200"), M("300")]


def test_two_cards_keep_their_own_cycles() -> None:
    rows = [
        *a_cycle_of("-1200"),
        a_row("-500", account=OTHER_CARD),
    ]
    mine, theirs = sorted(cycles(rows, the_accounts()), key=lambda cycle: cycle.account_id)
    assert mine.due == M("1200")
    assert theirs.due == M("500")


def test_bank_rows_are_not_part_of_any_cycle() -> None:
    rows = [*a_cycle_of("-1200"), a_bank_debit("1200")]
    assert len(cycles(rows, the_accounts())) == 1
    assert only(cycles(rows, the_accounts())).due == M("1200")


def test_a_refund_reduces_the_cycle() -> None:
    rows = [*a_cycle_of("-1200", "-400"), a_row("400", text="RETURNED COAT")]
    cycle = only(cycles(rows, the_accounts()))
    assert cycle.due == M("1200")
    assert len(cycle.refunds) == 1


def test_a_row_already_linked_as_a_transfer_is_not_on_the_statement() -> None:
    """The card side of the payment, where the statement shows both."""
    rows = [*a_cycle_of("-1200"), a_row("1200", transfer=7, text="PAYMENT RECEIVED")]
    cycle = only(cycles(rows, the_accounts()))
    assert cycle.due == M("1200")
    assert len(cycle.transactions) == 1


def test_an_account_that_is_not_a_card_has_no_cycles() -> None:
    assert not is_card(index_accounts(the_accounts()), BANK)
    assert cycles([a_bank_debit("1200")], the_accounts()) == []


def test_cycles_for_ignores_other_accounts() -> None:
    rows = [*a_cycle_of("-1200"), a_row("-500", account=OTHER_CARD)]
    assert only(cycles_for(CARD, rows)).due == M("1200")


# ---------------------------------------------------------------------------
# A full cycle with its payment
# ---------------------------------------------------------------------------


def test_a_full_cycle_and_its_payment() -> None:
    rows = [*a_cycle_of("-1200", "-340", "-89"), a_bank_debit("1629")]
    cycle = only(cycles(rows, the_accounts()))
    settlement = settle(cycle, rows, the_accounts())

    assert settlement.is_paid
    assert settlement.balances
    assert settlement.paid == M("1629")
    assert settlement.discrepancy == M("0")
    assert settlement.reason == SETTLED


def test_a_debit_a_few_days_late_still_pays_the_cycle() -> None:
    """A charge day that falls on a Saturday is taken on the Sunday."""
    rows = [
        *a_cycle_of("-1629"),
        a_bank_debit("1629", on=date(2026, 3, 10) + timedelta(days=PAYMENT_WINDOW)),
    ]
    assert settle(only(cycles(rows, the_accounts())), rows, the_accounts()).balances


def test_a_debit_a_few_days_early_still_pays_the_cycle() -> None:
    """The window is symmetric on purpose. The charge date on a card row
    is whatever the import template read, and a template that writes the
    nominal billing day while the bank took the money on the Thursday
    before would otherwise leave every cycle unpaid."""
    rows = [
        *a_cycle_of("-1629"),
        a_bank_debit("1629", on=date(2026, 3, 10) - timedelta(days=PAYMENT_WINDOW)),
    ]
    assert settle(only(cycles(rows, the_accounts())), rows, the_accounts()).balances


def test_a_debit_outside_the_window_does_not_pay_the_cycle() -> None:
    rows = [
        *a_cycle_of("-1629"),
        a_bank_debit("1629", on=date(2026, 3, 10) + timedelta(days=PAYMENT_WINDOW + 1)),
    ]
    settlement = settle(only(cycles(rows, the_accounts())), rows, the_accounts())
    assert not settlement.is_paid
    assert settlement.reason == UNPAID


def test_a_credit_is_not_a_payment() -> None:
    rows = [*a_cycle_of("-1629"), a_row("1629", account=BANK, text="REFUND")]
    assert not settle(only(cycles(rows, the_accounts())), rows, the_accounts()).is_paid


def test_a_card_does_not_pay_another_card() -> None:
    rows = [*a_cycle_of("-1629"), a_row("-1629", account=OTHER_CARD, text="SOMETHING")]
    cycle = next(c for c in cycles(rows, the_accounts()) if c.account_id == CARD)
    assert not settle(cycle, rows, the_accounts()).is_paid


def test_an_exact_debit_wins_over_a_near_miss() -> None:
    """The bank taking exactly what the statement says is not a coincidence."""
    exact = a_bank_debit("1629")
    nearly = a_bank_debit("1630")
    rows = [*a_cycle_of("-1629"), nearly, exact]
    settlement = settle(only(cycles(rows, the_accounts())), rows, the_accounts())
    assert settlement.payment is exact
    assert settlement.balances


def test_two_debits_and_no_exact_match_is_a_question_for_a_person() -> None:
    rows = [*a_cycle_of("-1629"), a_bank_debit("1500"), a_bank_debit("1700")]
    settlement = settle(only(cycles(rows, the_accounts())), rows, the_accounts())
    assert not settlement.is_paid
    assert settlement.reason == UNCLEAR
    assert len(settlement.candidates) == 2


def test_two_identical_debits_are_also_a_question() -> None:
    """Paying the same bill twice is a thing that happens, and guessing
    which row is the payment would hide the second one."""
    rows = [*a_cycle_of("-1629"), a_bank_debit("1629"), a_bank_debit("1629")]
    settlement = settle(only(cycles(rows, the_accounts())), rows, the_accounts())
    assert not settlement.is_paid
    assert settlement.reason == UNCLEAR


def test_one_debit_pays_only_one_cycle() -> None:
    """Two cards billed on the same day, one debit. It settles one of them."""
    rows = [
        *a_cycle_of("-1629"),
        a_row("-1629", account=OTHER_CARD, debited=date(2026, 3, 10)),
        a_bank_debit("1629"),
    ]
    found = cycles(rows, the_accounts())
    settlements = settle_all(found, rows, the_accounts())
    assert sum(1 for item in settlements if item.is_paid) == 1
    assert sum(1 for item in settlements if not item.is_paid) == 1


# ---------------------------------------------------------------------------
# A payment that does not match its cycle
# ---------------------------------------------------------------------------


def test_a_short_debit_is_reported_not_adjusted() -> None:
    """Almost always a row missing from the import, which is the point."""
    rows = [*a_cycle_of("-1200", "-429"), a_bank_debit("1500")]
    cycle = only(cycles(rows, the_accounts()))
    settlement = settle(cycle, rows, the_accounts())

    assert settlement.is_paid
    assert not settlement.balances
    assert settlement.discrepancy == M("129")
    assert settlement.reason == SHORT
    assert cycle.due == M("1629"), "the cycle total is left alone"


def test_a_debit_larger_than_the_cycle_is_reported_the_other_way() -> None:
    rows = [*a_cycle_of("-1629"), a_bank_debit("1700")]
    settlement = settle(only(cycles(rows, the_accounts())), rows, the_accounts())
    assert settlement.discrepancy == M("-71")
    assert settlement.reason == OVER


def test_a_discrepancy_says_what_it_found() -> None:
    rows = [*a_cycle_of("-1629"), a_bank_debit("1500")]
    settlements = settle_all(cycles(rows, the_accounts()), rows, the_accounts())
    found = discrepancies(settlements)

    assert len(found) == 1
    assert found[0].expected == M("1629")
    assert found[0].actual == M("1500")
    assert "short" in found[0].sentence
    assert "2026-03-10" in found[0].sentence
    assert found[0].difference == M("129")


def test_a_debit_larger_than_its_cycle_says_over_rather_than_short() -> None:
    rows = [*a_cycle_of("-1629"), a_bank_debit("1700")]
    found = discrepancies(settle_all(cycles(rows, the_accounts()), rows, the_accounts()))
    assert "over" in found[0].sentence
    assert "short" not in found[0].sentence


def test_an_unpaid_cycle_says_so() -> None:
    rows = a_cycle_of("-1629")
    found = discrepancies(settle_all(cycles(rows, the_accounts()), rows, the_accounts()))
    assert len(found) == 1
    assert found[0].reason == UNPAID
    assert UNPAID in found[0].sentence
    assert "1,629" in found[0].sentence, "a person needs to know how much is unaccounted for"
    assert found[0].difference == M("0"), (
        "an unpaid cycle is missing data, not a cycle whose debit was short"
    )


def test_a_settled_cycle_is_not_a_discrepancy() -> None:
    rows = [*a_cycle_of("-1629"), a_bank_debit("1629")]
    settlements = settle_all(cycles(rows, the_accounts()), rows, the_accounts())
    assert discrepancies(settlements) == []


def test_a_settlement_becomes_a_record() -> None:
    rows = [*a_cycle_of("-1629"), a_bank_debit("1629")]
    cycle = only(cycles(rows, the_accounts()))
    settlement = settle(cycle, rows, the_accounts())
    record = settlement.as_record()

    assert record.account_id == CARD
    assert record.cycle_start == date(2026, 2, 11)
    assert record.cycle_end == date(2026, 3, 10)
    assert record.charge_date == date(2026, 3, 10)
    assert record.total == M("-1629")
    assert settlement.payment is not None
    assert record.paid_by_txn_id == settlement.payment.id


def test_an_unpaid_cycle_records_no_payment() -> None:
    rows = a_cycle_of("-1629")
    assert Settlement(only(cycles(rows, the_accounts()))).as_record().paid_by_txn_id is None


# ---------------------------------------------------------------------------
# The double-counting regression
# ---------------------------------------------------------------------------

GROCERIES = "-2400"
PETROL = "-640"
COFFEE = "-360"
CARD_TOTAL = "3400"
RENT = "-5500"
BY_HAND = "-8900"
"""Groceries, petrol, coffee and the rent. Worked out on paper, because
a figure computed the same way as the code under test proves nothing."""


def a_month() -> list[Transaction]:
    """Three card purchases, the debit that pays for them, and the rent."""
    return [
        *a_cycle_of(GROCERIES, PETROL, COFFEE),
        a_bank_debit(CARD_TOTAL),
        a_row(RENT, account=BANK, bought=date(2026, 3, 1), debited=date(2026, 3, 1), text="RENT"),
    ]


def spending(rows: list[Transaction]) -> Money:
    return sum((row.amount for row in rows if row.amount.is_negative), Money.zero())


def test_card_purchases_and_their_debit_count_as_spending_exactly_once() -> None:
    rows = a_month()
    settlements = settle_all(cycles(rows, the_accounts()), rows, the_accounts())
    counted = without_card_payments(rows, settlements)

    assert spending(counted) == M(BY_HAND)
    assert len(counted) == len(rows) - 1


def test_without_the_settlement_the_month_is_counted_twice() -> None:
    """The control. Without it the test above passes on an empty filter."""
    rows = a_month()
    assert spending(rows) == M(BY_HAND) + M(f"-{CARD_TOTAL}")
    assert spending(rows) != M(BY_HAND)


def test_an_unmatched_debit_is_not_quietly_removed() -> None:
    """A debit nobody could link to a cycle is still real money."""
    rows = a_month()
    strays = [row for row in rows if row.account_id == BANK]
    settlements = settle_all(cycles(strays, the_accounts()), strays, the_accounts())
    assert without_card_payments(rows, settlements) == rows


def test_a_short_debit_is_still_removed_from_spending() -> None:
    """The cycle did not balance, but the debit is still a payment, and
    counting it as spending on top of the purchases is the larger error."""
    rows = [*a_cycle_of("-1629"), a_bank_debit("1500")]
    settlements = settle_all(cycles(rows, the_accounts()), rows, the_accounts())
    assert spending(without_card_payments(rows, settlements)) == M("-1629")


# ---------------------------------------------------------------------------
# Marking the rows
# ---------------------------------------------------------------------------


def test_every_row_on_a_statement_carries_its_cycle() -> None:
    rows = [*a_cycle_of("-1200", "-429"), a_bank_debit("1629")]
    marked = assigned(rows, cycles(rows, the_accounts()), first_id=5)
    card_ids = {row.billing_cycle_id for row in marked if row.account_id == CARD}
    assert card_ids == {5}
    assert all(row.billing_cycle_id is None for row in marked if row.account_id == BANK)


def test_two_cycles_get_two_ids() -> None:
    rows = [
        *a_cycle_of("-1200", debited=date(2026, 2, 10)),
        *a_cycle_of("-429", debited=date(2026, 3, 10)),
    ]
    marked = assigned(rows, cycles(rows, the_accounts()), first_id=1)
    assert {row.billing_cycle_id for row in marked} == {1, 2}


def test_a_row_outside_every_cycle_is_untouched() -> None:
    debit = a_bank_debit("1629")
    rows = [*a_cycle_of("-1629"), debit]
    assert assigned(rows, cycles(rows, the_accounts()))[-1] is debit


# ---------------------------------------------------------------------------
# The requirement, directly
# ---------------------------------------------------------------------------


def test_could_pay_refuses_the_card_it_would_be_paying() -> None:
    index = index_accounts(the_accounts())
    cycle = only(cycles(a_cycle_of("-1629"), the_accounts()))
    on_the_card = a_row("-1629", account=CARD)
    assert not could_pay(cycle, on_the_card, index)


def test_an_empty_cycle_is_not_reported_as_a_discrepancy() -> None:
    empty = Cycle(CARD, cycle_debited_on(date(2026, 3, 10)))
    assert empty.is_empty
    assert empty.total == M("0")
    assert discrepancies([Settlement(empty)]) == []
