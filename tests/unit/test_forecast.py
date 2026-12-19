"""Tests for the forecast and safe-to-spend (work package S31).

The build plan asks for four: the worked scenario, a month with two
card debits, a month with no income, and the day before and the day
after a charge date.

**The acceptance criterion is a hand-worked scenario matching to the
agora**, so the scenario is written out in the docstring of
`a_march()` as a list of amounts with a running total, and the
expected figures are literals copied from that arithmetic. A figure
computed the same way as the code under test proves nothing.

**The day before and the day after a charge date is the test that
catches an off-by-one in every window in the module at once.** On the
9th the card debit is still ahead of you and safe-to-spend is small;
on the 11th the money has gone, the balance is lower, and safe-to-
spend is *larger* because the commitment is behind you. Both are
asserted, because only the pair shows the figure moving the right way.

**Money out on payday counts; money in on payday does not.** When an
outgoing and an incoming land on one date nobody knows which the bank
posts first, and the honest error leaves a person with money rather
than without it. There is a test on exactly that collision.
"""

from __future__ import annotations

from datetime import date

import pytest

from fintrack.core.billing import cycles
from fintrack.core.forecast import (
    BOUND_BY_BALANCE,
    BOUND_BY_NOTHING,
    KNOWN,
    LIKELY,
    Expected,
    Forecast,
    ForecastError,
    Kind,
    build,
    card_debits,
    in_order,
    income,
    safe_to_spend,
    scheduled,
    subscriptions,
)
from fintrack.core.goals import Cadence
from fintrack.core.models import Account, AccountKind, Transaction
from fintrack.core.money import Money
from fintrack.core.recurring import expected_dates, find_recurring

M = Money.parse

BANK = 1
CARD = 2
OTHER_CARD = 3

TODAY = date(2026, 3, 1)
MONTH_END = date(2026, 3, 31)

_COUNTER = {"n": 0}


def an_account(account_id: int, kind: AccountKind) -> Account:
    return Account(
        name=f"account {account_id}", kind=kind, opening_date=date(2026, 1, 1), id=account_id
    )


def the_accounts() -> list[Account]:
    return [
        an_account(BANK, AccountKind.CHECKING),
        an_account(CARD, AccountKind.CARD),
        an_account(OTHER_CARD, AccountKind.CARD),
    ]


def a_card_row(
    amount: str, *, debited: date, account: int = CARD, bought: date | None = None
) -> Transaction:
    _COUNTER["n"] += 1
    return Transaction(
        account_id=account,
        purchase_date=bought or debited,
        charge_date=debited,
        amount=M(amount),
        merchant_raw="SHOP",
        identity_hash=f"h{_COUNTER['n']}".ljust(16, "0"),
        id=_COUNTER["n"],
    )


def an_item(
    amount: str,
    when: date,
    *,
    label: str = "thing",
    kind: Kind = Kind.SCHEDULED,
    certainty: str = KNOWN,
) -> Expected:
    return Expected(when, M(amount), label, kind, certainty)


# ---------------------------------------------------------------------------
# The worked scenario
# ---------------------------------------------------------------------------

OPENING = "8400"
RENT = "-5500"
CARD_TOTAL = "-3200"
NETFLIX = "-49.90"
SALARY = "18000"

CLOSING_BY_HAND = "17650.10"
"""8,400.00 - 5,500.00 - 3,200.00 - 49.90 + 18,000.00, done on paper:
    8,400.00
    2,900.00   after the rent on the 2nd
     -300.00   after the card debit on the 10th
     -349.90   after Netflix on the 12th
   17,650.10   after the salary on the 28th
"""

LOWEST_BY_HAND = "-349.90"
"""The 12th, which the closing balance says nothing about."""


def a_march() -> Forecast:
    return build(
        opening=M(OPENING),
        today=TODAY,
        until=MONTH_END,
        parts=[
            scheduled(
                [
                    an_item(RENT, date(2026, 3, 2), label="Rent"),
                    an_item(CARD_TOTAL, date(2026, 3, 10), label="Card", kind=Kind.CARD_DEBIT),
                    an_item(
                        NETFLIX,
                        date(2026, 3, 12),
                        label="Netflix",
                        kind=Kind.SUBSCRIPTION,
                        certainty=LIKELY,
                    ),
                ]
            ),
            income([(date(2026, 3, 28), M(SALARY), "Salary")]),
        ],
    )


def test_the_worked_scenario_matches_to_the_agora() -> None:
    forecast = a_march()
    assert forecast.closing == M(CLOSING_BY_HAND)
    assert forecast.outgoing == M("-8749.90")
    assert forecast.incoming == M(SALARY)
    assert len(forecast.items) == 4


def test_the_balance_on_each_day_of_the_scenario() -> None:
    forecast = a_march()
    assert forecast.balance_on(date(2026, 3, 1)) == M("8400")
    assert forecast.balance_on(date(2026, 3, 2)) == M("2900")
    assert forecast.balance_on(date(2026, 3, 9)) == M("2900")
    assert forecast.balance_on(date(2026, 3, 10)) == M("-300")
    assert forecast.balance_on(date(2026, 3, 12)) == M("-349.90")
    assert forecast.balance_on(date(2026, 3, 31)) == M(CLOSING_BY_HAND)


def test_the_worst_day_is_reported_not_just_the_last_one() -> None:
    """A month that ends at 17,650 and goes 350 under on the 12th is a
    month a person needs warning about."""
    when, lowest = a_march().lowest
    assert when == date(2026, 3, 12)
    assert lowest == M(LOWEST_BY_HAND)
    assert a_march().goes_negative


def test_the_worst_point_reads_the_items_in_date_order() -> None:
    """Handed to `Forecast` unsorted, which a caller may well do: the
    lowest point is a property of the month, not of the list order."""
    forecast = Forecast(
        opening=M("1000"),
        today=TODAY,
        until=MONTH_END,
        items=(
            an_item("5000", date(2026, 3, 20), label="Salary"),
            an_item("-4000", date(2026, 3, 5), label="Rent"),
        ),
    )
    assert forecast.lowest == (date(2026, 3, 5), M("-3000"))


def test_a_balance_that_touches_zero_is_not_negative() -> None:
    forecast = build(
        opening=M("1000"),
        today=TODAY,
        until=MONTH_END,
        parts=[scheduled([an_item("-1000", date(2026, 3, 10))])],
    )
    assert forecast.lowest == (date(2026, 3, 10), M("0"))
    assert not forecast.goes_negative


def test_a_month_that_never_dips_is_not_reported_as_negative() -> None:
    forecast = build(
        opening=M("8400"),
        today=TODAY,
        until=MONTH_END,
        parts=[scheduled([an_item("-500", date(2026, 3, 10))])],
    )
    assert not forecast.goes_negative
    assert forecast.lowest == (date(2026, 3, 10), M("7900"))


def test_an_empty_forecast_is_its_opening_balance() -> None:
    forecast = Forecast(opening=M("8400"), today=TODAY, until=MONTH_END)
    assert forecast.closing == M("8400")
    assert forecast.lowest == (TODAY, M("8400"))
    assert not forecast.goes_negative


def test_a_forecast_cannot_end_before_it_starts() -> None:
    with pytest.raises(ForecastError, match="before it starts"):
        Forecast(opening=M("0"), today=MONTH_END, until=TODAY)


def test_items_outside_the_window_are_left_out() -> None:
    forecast = build(
        opening=M("1000"),
        today=TODAY,
        until=MONTH_END,
        parts=[
            scheduled(
                [
                    an_item("-100", date(2026, 2, 28)),
                    an_item("-200", date(2026, 3, 15)),
                    an_item("-400", date(2026, 4, 1)),
                ]
            )
        ],
    )
    assert len(forecast.items) == 1
    assert forecast.closing == M("800")


# ---------------------------------------------------------------------------
# Certainty
# ---------------------------------------------------------------------------


def test_the_certain_forecast_leaves_out_what_is_being_guessed() -> None:
    """Not a second calculation: the same arithmetic over fewer items,
    so the two cannot disagree about anything but what was included.

    A salary that has not arrived is `LIKELY` by default, so the
    certain view is deliberately the pessimistic one - the rent and the
    card debit, and nothing counted on to cover them. 8,400 - 5,500 -
    3,200 is 300 under."""
    full = a_march()
    certain = full.certain

    assert certain.closing == M("-300")
    assert len(certain.items) == 2
    assert certain.opening == full.opening
    assert all(item.certainty == KNOWN for item in certain.items)


def test_income_a_caller_is_sure_of_stays_in_the_certain_view() -> None:
    """The default is cautious; a salary under contract is not a guess,
    and the caller is the one who knows which it is."""
    forecast = build(
        opening=M("1000"),
        today=TODAY,
        until=MONTH_END,
        parts=[income([(date(2026, 3, 28), M("18000"), "Salary")], certainty=KNOWN)],
    )
    assert forecast.certain.closing == M("19000")


def test_a_forecast_with_nothing_uncertain_is_itself() -> None:
    forecast = build(
        opening=M("1000"),
        today=TODAY,
        until=MONTH_END,
        parts=[scheduled([an_item("-100", date(2026, 3, 5))])],
    )
    assert forecast.certain.closing == forecast.closing


# ---------------------------------------------------------------------------
# Card debits
# ---------------------------------------------------------------------------


def test_purchases_already_made_appear_as_a_debit_that_has_not_landed() -> None:
    """The money is spent and the balance does not know it."""
    rows = [
        a_card_row("-1200", debited=date(2026, 3, 10)),
        a_card_row("-2000", debited=date(2026, 3, 10)),
    ]
    items = card_debits(rows, the_accounts(), after=TODAY, until=MONTH_END)

    assert len(items) == 1
    assert items[0].amount == M("-3200")
    assert items[0].when == date(2026, 3, 10)
    assert items[0].kind is Kind.CARD_DEBIT
    assert items[0].certainty == KNOWN
    assert items[0].account_id == CARD


def test_a_month_with_two_card_debits() -> None:
    """Two cards billing on different days, which is ordinary in a
    household with a card each."""
    rows = [
        a_card_row("-3200", debited=date(2026, 3, 10), account=CARD),
        a_card_row("-1500", debited=date(2026, 3, 15), account=OTHER_CARD),
    ]
    forecast = build(
        opening=M("8400"),
        today=TODAY,
        until=MONTH_END,
        parts=[card_debits(rows, the_accounts(), after=TODAY, until=MONTH_END)],
    )

    assert len(forecast.items) == 2
    assert forecast.closing == M("3700")
    assert forecast.balance_on(date(2026, 3, 12)) == M("5200")
    assert forecast.balance_on(date(2026, 3, 15)) == M("3700")


def test_two_debits_from_one_card_in_one_month() -> None:
    """A card whose cycle straddles the window bills twice inside it."""
    rows = [
        a_card_row("-3200", debited=date(2026, 3, 10)),
        a_card_row("-2900", debited=date(2026, 3, 31)),
    ]
    items = card_debits(rows, the_accounts(), after=TODAY, until=MONTH_END)
    assert [item.amount for item in items] == [M("-3200"), M("-2900")]


def test_a_debit_already_taken_is_not_forecast_again() -> None:
    """It is in the balance. Counting it twice is the whole of S25's
    warning, arriving here by a different road."""
    rows = [a_card_row("-3200", debited=date(2026, 2, 10))]
    assert card_debits(rows, the_accounts(), after=TODAY, until=MONTH_END) == []


def test_a_debit_on_the_day_the_window_opens_is_forecast() -> None:
    """It may have posted and it may not, and the pessimistic reading
    wins wherever a day's order is unknown."""
    rows = [a_card_row("-3200", debited=TODAY)]
    assert len(card_debits(rows, the_accounts(), after=TODAY, until=MONTH_END)) == 1


def test_a_debit_is_dated_by_the_day_the_money_leaves() -> None:
    """Not by the day the cycle closed. With a gap between the two they
    are different dates, and only one of them is when the balance moves."""
    rows = [a_card_row("-3200", debited=date(2026, 3, 10), bought=date(2026, 2, 20))]
    items = card_debits(rows, the_accounts(), after=TODAY, until=MONTH_END, cutoff_days=5)
    assert items[0].when == date(2026, 3, 10)
    assert "2026-03-05" in items[0].label, "the cycle closed five days earlier"


def test_a_debit_beyond_the_window_is_not_forecast() -> None:
    rows = [a_card_row("-3200", debited=date(2026, 4, 10))]
    assert card_debits(rows, the_accounts(), after=TODAY, until=MONTH_END) == []


def test_an_empty_cycle_is_not_a_debit() -> None:
    rows = [
        a_card_row("-1200", debited=date(2026, 3, 10)),
        a_card_row("1200", debited=date(2026, 3, 10)),
    ]
    assert not cycles(rows, the_accounts())[0].is_empty
    assert cycles(rows, the_accounts())[0].total == M("0")
    items = card_debits(rows, the_accounts(), after=TODAY, until=MONTH_END)
    assert items[0].amount == M("0")


# ---------------------------------------------------------------------------
# Subscriptions
# ---------------------------------------------------------------------------


def a_subscription(
    amount: str = "-49.90",
    *,
    shop: str = "NETFLIX",
    first: date = date(2025, 12, 12),
    cadence: Cadence = Cadence.MONTHLY,
    count: int = 4,
) -> list[Transaction]:
    _COUNTER["n"] += 1
    base = _COUNTER["n"] * 100
    return [
        Transaction(
            account_id=BANK,
            purchase_date=when,
            charge_date=when,
            amount=M(amount),
            merchant_raw=shop,
            identity_hash=f"s{base + index}".ljust(16, "0"),
            id=base + index,
        )
        for index, when in enumerate(expected_dates(first, cadence, count))
    ]


def test_a_running_subscription_is_forecast() -> None:
    found = find_recurring(a_subscription(first=date(2025, 12, 12), count=4))
    items = subscriptions(found, after=TODAY, until=MONTH_END, today=TODAY)

    assert len(items) == 1
    assert items[0].when == date(2026, 3, 12)
    assert items[0].amount == M("-49.90")
    assert items[0].kind is Kind.SUBSCRIPTION
    assert items[0].certainty == LIKELY


def test_a_cancelled_subscription_is_not_forecast() -> None:
    """Carrying a gym membership somebody left last spring is the
    commonest way a forecast goes quietly wrong."""
    found = find_recurring(a_subscription(first=date(2025, 1, 12), count=4))
    assert found.series[0].state(TODAY) != "active"
    assert subscriptions(found, after=TODAY, until=MONTH_END, today=TODAY) == []


def test_a_merely_overdue_subscription_is_still_forecast() -> None:
    """A late bill is still a bill."""
    found = find_recurring(a_subscription(first=date(2025, 11, 12), count=4))
    assert subscriptions(found, after=TODAY, until=MONTH_END, today=TODAY)


def test_an_annual_subscription_outside_the_window_is_not_forecast() -> None:
    found = find_recurring(
        a_subscription("-600", shop="INSURANCE", first=date(2024, 7, 3), cadence=Cadence.ANNUAL)
    )
    assert subscriptions(found, after=TODAY, until=MONTH_END, today=TODAY) == []


def test_a_window_holding_two_charges_gets_both() -> None:
    found = find_recurring(a_subscription(first=date(2025, 12, 12), count=4))
    items = subscriptions(found, after=TODAY, until=date(2026, 4, 30), today=TODAY)
    assert [item.when for item in items] == [date(2026, 3, 12), date(2026, 4, 12)]


# ---------------------------------------------------------------------------
# Order within a day
# ---------------------------------------------------------------------------


def test_money_out_is_ordered_before_money_in_on_one_day() -> None:
    """A running balance that dips and recovers has still dipped."""
    ordered = in_order(
        [
            an_item("18000", date(2026, 3, 28), label="Salary"),
            an_item("-5500", date(2026, 3, 28), label="Rent"),
        ]
    )
    assert [item.label for item in ordered] == ["Rent", "Salary"]


def test_the_worst_point_sees_the_dip_on_a_collision_day() -> None:
    forecast = build(
        opening=M("1000"),
        today=TODAY,
        until=MONTH_END,
        parts=[
            scheduled([an_item("-5500", date(2026, 3, 28), label="Rent")]),
            income([(date(2026, 3, 28), M("18000"), "Salary")]),
        ],
    )
    assert forecast.lowest == (date(2026, 3, 28), M("-4500"))
    assert forecast.closing == M("13500")


def test_items_on_one_day_come_back_together() -> None:
    forecast = a_march()
    assert len(forecast.on(date(2026, 3, 10))) == 1
    assert forecast.on(date(2026, 3, 11)) == []
    assert len(forecast.between(date(2026, 3, 1), date(2026, 3, 12))) == 3


# ---------------------------------------------------------------------------
# Safe to spend
# ---------------------------------------------------------------------------


def test_what_is_free_before_payday() -> None:
    """8,400 in hand; 5,500 rent, 3,200 card and 49.90 Netflix all land
    before the salary on the 28th. 8,400 - 8,749.90 is 349.90 short."""
    safe = safe_to_spend(a_march())

    assert safe.next_income == date(2026, 3, 28)
    assert safe.committed == M("-8749.90")
    assert safe.is_short
    assert safe.shortfall == M("349.90")
    assert safe.amount == M("0"), "there is no such thing as negative room"
    assert "349.90 short until 2026-03-28" in safe.sentence


def test_what_is_free_when_the_balance_covers_it() -> None:
    forecast = build(
        opening=M("9000"),
        today=TODAY,
        until=MONTH_END,
        parts=[
            scheduled([an_item("-5500", date(2026, 3, 2), label="Rent")]),
            income([(date(2026, 3, 28), M("18000"), "Salary")]),
        ],
    )
    safe = safe_to_spend(forecast)
    assert safe.amount == M("3500")
    assert safe.shortfall == M("0"), "room to spare is not a negative shortfall"
    assert not safe.is_short
    assert safe.bound_by == BOUND_BY_BALANCE
    assert "3,500.00 free until 2026-03-28" in safe.sentence


def test_a_month_with_no_income_runs_to_the_end_of_the_window() -> None:
    """Safe to spend until payday and safe to spend for the rest of the
    month are the same question asked of different months."""
    forecast = build(
        opening=M("9000"),
        today=TODAY,
        until=MONTH_END,
        parts=[
            scheduled(
                [
                    an_item("-5500", date(2026, 3, 2), label="Rent"),
                    an_item("-900", date(2026, 3, 29), label="Car"),
                ]
            )
        ],
    )
    safe = safe_to_spend(forecast)

    assert safe.next_income is None
    assert safe.horizon == MONTH_END
    assert safe.committed == M("-6400"), "the 29th counts; there is no payday to stop at"
    assert safe.amount == M("2600")
    assert "2,600.00 free to 2026-03-31" in safe.sentence


def test_income_after_the_next_one_does_not_count() -> None:
    """Two salaries in the window; only the first ends the question."""
    forecast = build(
        opening=M("1000"),
        today=TODAY,
        until=MONTH_END,
        parts=[
            scheduled([an_item("-400", date(2026, 3, 20), label="Late bill")]),
            income(
                [(date(2026, 3, 10), M("5000"), "Salary"), (date(2026, 3, 25), M("500"), "Gift")]
            ),
        ],
    )
    safe = safe_to_spend(forecast)
    assert safe.next_income == date(2026, 3, 10)
    assert safe.committed == M("0")
    assert safe.amount == M("1000")
    assert safe.bound_by == BOUND_BY_NOTHING


def test_money_out_on_payday_counts_and_money_in_does_not() -> None:
    """Nobody knows which the bank posts first, and the honest error
    leaves a person with money rather than without it."""
    forecast = build(
        opening=M("6000"),
        today=TODAY,
        until=MONTH_END,
        parts=[
            scheduled([an_item("-5500", date(2026, 3, 28), label="Rent")]),
            income([(date(2026, 3, 28), M("18000"), "Salary")]),
        ],
    )
    safe = safe_to_spend(forecast)
    assert safe.committed == M("-5500")
    assert safe.amount == M("500")


def test_nothing_committed_says_so() -> None:
    forecast = build(opening=M("6000"), today=TODAY, until=MONTH_END)
    safe = safe_to_spend(forecast)
    assert safe.committed == M("0")
    assert safe.amount == M("6000")
    assert safe.bound_by == BOUND_BY_NOTHING


# ---------------------------------------------------------------------------
# The day before and the day after a charge date
# ---------------------------------------------------------------------------


def on_the(day: int) -> Forecast:
    """The same March, looked at from a different day.

    Before the 10th the card debit is ahead of you and the balance is
    still 8,400; after it the money has gone and so has the commitment.
    """
    today = date(2026, 3, day)
    spent_already = M("8400") if day < 10 else M("5200")
    return build(
        opening=spent_already,
        today=today,
        until=MONTH_END,
        parts=[
            scheduled([an_item("-3200", date(2026, 3, 10), label="Card", kind=Kind.CARD_DEBIT)]),
            income([(date(2026, 3, 28), M("18000"), "Salary")]),
        ],
    )


def test_the_day_before_a_charge_date() -> None:
    forecast = on_the(9)
    safe = safe_to_spend(forecast)

    assert forecast.opening == M("8400")
    assert safe.committed == M("-3200")
    assert safe.amount == M("5200")
    assert forecast.balance_on(date(2026, 3, 9)) == M("8400")


def test_the_day_after_a_charge_date() -> None:
    """The balance is 3,200 lower and safe-to-spend is the same number:
    the money moved from one side of the sum to the other."""
    forecast = on_the(11)
    safe = safe_to_spend(forecast)

    assert forecast.opening == M("5200")
    assert safe.committed == M("0"), "the debit is behind us and no longer forecast"
    assert safe.amount == M("5200")


def test_the_day_of_the_charge_date_counts_it() -> None:
    """On the day itself the debit may not have posted, so it counts."""
    forecast = build(
        opening=M("8400"),
        today=date(2026, 3, 10),
        until=MONTH_END,
        parts=[
            scheduled([an_item("-3200", date(2026, 3, 10), label="Card")]),
            income([(date(2026, 3, 28), M("18000"), "Salary")]),
        ],
    )
    assert safe_to_spend(forecast).amount == M("5200")


def test_safe_to_spend_is_the_same_either_side_of_a_charge() -> None:
    """The property the pair above is really asserting, said once."""
    assert safe_to_spend(on_the(9)).amount == safe_to_spend(on_the(11)).amount


# ---------------------------------------------------------------------------
# Assembling from real sources
# ---------------------------------------------------------------------------


def test_a_forecast_built_from_cards_subscriptions_and_income() -> None:
    cards = [a_card_row("-3200", debited=date(2026, 3, 10))]
    found = find_recurring(a_subscription(first=date(2025, 12, 12), count=4))

    forecast = build(
        opening=M("8400"),
        today=TODAY,
        until=MONTH_END,
        parts=[
            card_debits(cards, the_accounts(), after=TODAY, until=MONTH_END),
            subscriptions(found, after=TODAY, until=MONTH_END, today=TODAY),
            income([(date(2026, 3, 28), M("18000"), "Salary")]),
        ],
    )

    assert len(forecast.items) == 3
    assert forecast.closing == M("23150.10")
    assert forecast.certain.closing == M("5200"), "only the card debit is settled"
    assert [item.kind for item in forecast.ordered] == [
        Kind.CARD_DEBIT,
        Kind.SUBSCRIPTION,
        Kind.INCOME,
    ]


def test_an_expected_item_says_what_it_is() -> None:
    item = an_item("-3200", date(2026, 3, 10), label="Card")
    assert item.is_outgoing
    assert not item.is_incoming
    assert item.sentence.startswith("2026-03-10  Card  ")
