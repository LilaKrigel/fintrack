"""Tests for envelopes and rollover (work package S28).

The build plan asks for four: assignment arithmetic, a negative
envelope, a twelve-month rollover chain, and editing month 3 then
verifying months 4 to 12.

**The first acceptance criterion is an invariant, so it is tested as
one.** `assigned + unassigned == income` is asserted over a parametrised
set of awkward assignments - none, too much, exactly right, a negative
income month - rather than on one example, because the way it fails in
practice is a case nobody thought of.

**The second is a cascade, and the test for it is a diff.** Twelve
months are computed, month 3 is changed, the twelve are computed again,
and the two chains are compared month by month: months 1 and 2 must be
identical and 4 to 12 must every one of them have moved. Asserting only
that month 12 changed would pass on a chain that recomputed nothing but
the ends.

**A deficit carries as readily as a surplus.** Overspending groceries in
March means March took the money from somewhere, and starting April as
though it had not is how an envelope system turns into a wish list.
"""

from __future__ import annotations

from datetime import date

import pytest

from fintrack.core.dates import Period
from fintrack.core.envelopes import (
    BALANCED,
    EMPTY,
    FUNDED,
    OVER_ASSIGNED,
    OVERSPENT,
    TO_ASSIGN,
    UNCATEGORISED,
    Envelope,
    EnvelopeError,
    MonthView,
    available_over_time,
    chain,
    income_in,
    month_view,
    months_from,
    view_of,
)
from fintrack.core.models import Budget, BudgetPeriod, Split, Transaction
from fintrack.core.money import Money

M = Money.parse

GROCERIES = 1
HOLIDAY = 2
BUS = 3
SALARY = 4
NAMES = {GROCERIES: "Groceries", HOLIDAY: "Holiday fund", BUS: "Bus pass", SALARY: "Salary"}

JANUARY = Period.of_month(2026, 1)
FEBRUARY = Period.of_month(2026, 2)
MARCH = Period.of_month(2026, 3)

_COUNTER = {"n": 0}


def a_row(
    amount: str,
    *,
    on: date,
    category: int | None = GROCERIES,
    transfer: int | None = None,
    splits: tuple[Split, ...] = (),
) -> Transaction:
    _COUNTER["n"] += 1
    return Transaction(
        account_id=1,
        purchase_date=on,
        charge_date=on,
        amount=M(amount),
        merchant_raw="SHUFERSAL",
        identity_hash=f"h{_COUNTER['n']}".ljust(16, "0"),
        id=_COUNTER["n"],
        category_id=category,
        transfer_id=transfer,
        splits=splits,
    )


def a_cap(category: int, amount: str, month: Period, *, rollover: bool = False) -> Budget:
    return Budget(
        category_id=category,
        period=BudgetPeriod.MONTH,
        period_start=month.start,
        amount=M(amount),
        rollover=rollover,
    )


def wages(amount: str, month: Period) -> Transaction:
    return a_row(amount, on=month.start, category=SALARY)


# ---------------------------------------------------------------------------
# Assignment arithmetic
# ---------------------------------------------------------------------------


def test_income_is_divided_into_envelopes() -> None:
    rows = [wages("18000", MARCH), a_row("-1200", on=date(2026, 3, 5))]
    caps = [a_cap(GROCERIES, "2000", MARCH), a_cap(HOLIDAY, "16000", MARCH)]
    view = month_view(caps, rows, MARCH, names=NAMES)

    assert view.income == M("18000")
    assert view.assigned == M("18000")
    assert view.unassigned == M("0")
    assert view.is_balanced
    assert view.state == BALANCED
    assert view.sentence == "Every shekel is assigned."


def test_money_not_yet_given_a_job() -> None:
    rows = [wages("18000", MARCH)]
    view = month_view([a_cap(GROCERIES, "2000", MARCH)], rows, MARCH, names=NAMES)

    assert view.unassigned == M("16000")
    assert view.state == TO_ASSIGN
    assert "16,000.00 still to assign" in view.sentence


def test_assigning_more_than_came_in() -> None:
    rows = [wages("5000", MARCH)]
    view = month_view([a_cap(GROCERIES, "8000", MARCH)], rows, MARCH, names=NAMES)

    assert view.unassigned == M("-3000")
    assert view.state == OVER_ASSIGNED
    assert "3,000.00 more is assigned than came in" in view.sentence


@pytest.mark.parametrize(
    ("income", "assignments"),
    [
        ("18000", ()),
        ("18000", ("2000",)),
        ("18000", ("2000", "16000")),
        ("18000", ("9000", "9000", "9000")),
        ("0", ("2000",)),
        ("4321.07", ("1234.56", "2086.51")),
    ],
)
def test_assigned_plus_unassigned_is_always_income(
    income: str, assignments: tuple[str, ...]
) -> None:
    """The invariant, over a set of awkward months rather than one."""
    rows = [wages(income, MARCH)] if income != "0" else []
    caps = [
        a_cap(category, amount, MARCH)
        for category, amount in zip((GROCERIES, HOLIDAY, BUS), assignments, strict=False)
    ]
    view = month_view(caps, rows, MARCH, names=NAMES)
    assert view.assigned + view.unassigned == view.income


def test_the_invariant_survives_an_edit() -> None:
    rows = [wages("18000", MARCH)]
    view = month_view([a_cap(GROCERIES, "2000", MARCH)], rows, MARCH, names=NAMES)
    changed = view.with_assignment(GROCERIES, M("5000"))

    assert changed.assigned == M("5000")
    assert changed.assigned + changed.unassigned == changed.income
    assert view.assigned == M("2000"), "the original is left alone"


def test_an_envelope_cannot_be_assigned_a_negative_amount() -> None:
    view = month_view([a_cap(GROCERIES, "2000", MARCH)], [], MARCH)
    with pytest.raises(EnvelopeError, match="negative"):
        view.with_assignment(GROCERIES, M("-100"))


def test_a_category_with_no_envelope_cannot_be_assigned() -> None:
    view = month_view([a_cap(GROCERIES, "2000", MARCH)], [], MARCH)
    with pytest.raises(EnvelopeError, match="no envelope"):
        view.with_assignment(HOLIDAY, M("100"))
    with pytest.raises(EnvelopeError, match="no envelope"):
        view.envelope(HOLIDAY)


def test_a_transfer_is_not_income_to_assign() -> None:
    """5,000 arriving from your own savings is not 5,000 to give a job to."""
    rows = [wages("18000", MARCH), a_row("5000", on=date(2026, 3, 4), transfer=7)]
    assert income_in(rows, MARCH) == M("18000")


def test_income_from_another_month_does_not_count() -> None:
    rows = [wages("18000", FEBRUARY), wages("1000", MARCH)]
    assert income_in(rows, MARCH) == M("1000")


# ---------------------------------------------------------------------------
# One envelope
# ---------------------------------------------------------------------------


def test_what_is_in_an_envelope() -> None:
    envelope = Envelope(GROCERIES, "Groceries", assigned=M("2000"), spent=M("1200"))
    assert envelope.available == M("800")
    assert envelope.state == FUNDED
    assert "800.00 left" in envelope.sentence
    assert not envelope.is_overspent


def test_an_envelope_spent_exactly_to_the_last_agora() -> None:
    envelope = Envelope(GROCERIES, "Groceries", assigned=M("2000"), spent=M("2000"))
    assert envelope.available == M("0")
    assert envelope.state == EMPTY
    assert not envelope.is_overspent


def test_a_negative_envelope() -> None:
    envelope = Envelope(GROCERIES, "Groceries", assigned=M("2000"), spent=M("2400"))
    assert envelope.available == M("-400")
    assert envelope.is_overspent
    assert envelope.state == OVERSPENT
    assert envelope.sentence.endswith("400.00 overspent")
    assert "-" not in envelope.sentence, "an overspend is said in words, not with a sign"


def test_what_was_carried_in_counts_towards_what_is_available() -> None:
    envelope = Envelope(
        GROCERIES, "Groceries", assigned=M("2000"), carried_in=M("300"), spent=M("2100")
    )
    assert envelope.available == M("200")


def test_an_envelope_that_does_not_roll_over_hands_on_nothing() -> None:
    """The money is not lost: next month's income assigns it again."""
    envelope = Envelope(BUS, "Bus pass", assigned=M("300"), spent=M("250"), rollover=False)
    assert envelope.available == M("50")
    assert envelope.carries_out == M("0")


def test_an_envelope_that_rolls_over_hands_on_what_is_left() -> None:
    envelope = Envelope(HOLIDAY, "Holiday fund", assigned=M("800"), rollover=True)
    assert envelope.carries_out == M("800")


def test_spending_in_a_category_with_no_envelope_shows_as_overspent() -> None:
    """Zero-based: money left an envelope that had nothing in it, and a
    screen that omitted the category would be hiding exactly that."""
    rows = [wages("18000", MARCH), a_row("-400", on=date(2026, 3, 5), category=BUS)]
    view = month_view([a_cap(GROCERIES, "2000", MARCH)], rows, MARCH, names=NAMES)

    assert view.envelope(BUS).assigned == M("0")
    assert view.envelope(BUS).available == M("-400")
    assert [envelope.category_id for envelope in view.overspent] == [BUS]


def test_an_envelope_with_no_name_says_so_rather_than_inventing_one() -> None:
    view = month_view([a_cap(GROCERIES, "2000", MARCH)], [], MARCH)
    assert view.envelope(GROCERIES).name == UNCATEGORISED


def test_a_split_lands_in_its_own_envelope() -> None:
    rows = [
        wages("18000", MARCH),
        a_row(
            "-900",
            on=date(2026, 3, 5),
            splits=(
                Split(amount=M("-600"), category_id=GROCERIES),
                Split(amount=M("-300"), category_id=BUS),
            ),
        ),
    ]
    caps = [a_cap(GROCERIES, "2000", MARCH), a_cap(BUS, "300", MARCH)]
    view = month_view(caps, rows, MARCH, names=NAMES)

    assert view.envelope(GROCERIES).spent == M("600")
    assert view.envelope(BUS).spent == M("300")


# ---------------------------------------------------------------------------
# Rollover between two months
# ---------------------------------------------------------------------------


def two_months(*, rollover: bool) -> list[MonthView]:
    caps = [
        a_cap(HOLIDAY, "1000", JANUARY, rollover=rollover),
        a_cap(HOLIDAY, "1000", FEBRUARY, rollover=rollover),
    ]
    rows = [
        wages("5000", JANUARY),
        wages("5000", FEBRUARY),
        a_row("-200", on=date(2026, 1, 20), category=HOLIDAY),
    ]
    return chain(caps, rows, [JANUARY, FEBRUARY], names=NAMES)


def test_a_surplus_carries_into_the_next_month() -> None:
    january, february = two_months(rollover=True)
    assert january.envelope(HOLIDAY).available == M("800")
    assert february.envelope(HOLIDAY).carried_in == M("800")
    assert february.envelope(HOLIDAY).available == M("1800")


def test_without_the_flag_nothing_carries() -> None:
    """The control, and the real behaviour for a bus pass: last month's
    leftover goes back into the pot rather than into the envelope."""
    january, february = two_months(rollover=False)
    assert january.envelope(HOLIDAY).available == M("800")
    assert february.envelope(HOLIDAY).carried_in == M("0")
    assert february.envelope(HOLIDAY).available == M("1000")


def test_a_deficit_carries_too() -> None:
    """Overspending in January means January took the money from
    somewhere, and starting February as though it had not is how an
    envelope system turns into a wish list."""
    caps = [
        a_cap(GROCERIES, "2000", JANUARY, rollover=True),
        a_cap(GROCERIES, "2000", FEBRUARY, rollover=True),
    ]
    rows = [wages("5000", JANUARY), a_row("-2400", on=date(2026, 1, 20))]
    january, february = chain(caps, rows, [JANUARY, FEBRUARY], names=NAMES)

    assert january.envelope(GROCERIES).available == M("-400")
    assert february.envelope(GROCERIES).carried_in == M("-400")
    assert february.envelope(GROCERIES).available == M("1600")


def test_an_envelope_only_carried_in_still_exists() -> None:
    """February has no cap for the holiday fund, and 800 is still in it."""
    caps = [a_cap(HOLIDAY, "1000", JANUARY, rollover=True)]
    rows = [wages("5000", JANUARY), a_row("-200", on=date(2026, 1, 20), category=HOLIDAY)]
    _, february = chain(caps, rows, [JANUARY, FEBRUARY], names=NAMES)

    assert february.envelope(HOLIDAY).assigned == M("0")
    assert february.envelope(HOLIDAY).available == M("800")


def test_a_month_with_no_envelope_for_a_category_has_nothing_in_it() -> None:
    """A bus pass budgeted in January and forgotten in February. The
    envelope is simply not there, and nothing is a truer answer than
    whatever was in it last month."""
    caps = [a_cap(BUS, "300", JANUARY)]
    rows = [wages("5000", JANUARY), wages("5000", FEBRUARY)]
    views = chain(caps, rows, [JANUARY, FEBRUARY], names=NAMES)

    assert available_over_time(views, BUS) == [M("300"), M("0")]
    with pytest.raises(EnvelopeError, match="no envelope"):
        views[1].envelope(BUS)


def test_a_month_view_can_be_found_by_its_period() -> None:
    views = chain([], [], [JANUARY, FEBRUARY])
    assert view_of(views, FEBRUARY).period == FEBRUARY
    with pytest.raises(EnvelopeError, match="not in this chain"):
        view_of(views, MARCH)


# ---------------------------------------------------------------------------
# A twelve-month chain
# ---------------------------------------------------------------------------


def a_year() -> list[Period]:
    return months_from(date(2026, 1, 1), 12)


def a_years_caps(*, holiday: str = "500") -> list[Budget]:
    return [
        cap
        for month in a_year()
        for cap in (
            a_cap(HOLIDAY, holiday, month, rollover=True),
            a_cap(GROCERIES, "2000", month, rollover=False),
        )
    ]


def a_years_rows() -> list[Transaction]:
    return [wages("18000", month) for month in a_year()]


def test_twelve_months_of_a_holiday_fund_add_up() -> None:
    views = chain(a_years_caps(), a_years_rows(), a_year(), names=NAMES)
    assert len(views) == 12
    assert available_over_time(views, HOLIDAY) == [M(str(500 * n)) for n in range(1, 13)]


def test_a_chain_needs_at_least_one_month() -> None:
    with pytest.raises(EnvelopeError, match="at least one month"):
        months_from(date(2026, 1, 1), 0)


def test_a_chain_crosses_a_year_boundary() -> None:
    periods = months_from(date(2026, 11, 1), 4)
    assert [period.start for period in periods] == [
        date(2026, 11, 1),
        date(2026, 12, 1),
        date(2027, 1, 1),
        date(2027, 2, 1),
    ]


def test_a_category_that_does_not_roll_over_never_accumulates() -> None:
    views = chain(a_years_caps(), a_years_rows(), a_year(), names=NAMES)
    assert available_over_time(views, GROCERIES) == [M("2000")] * 12


# ---------------------------------------------------------------------------
# Editing month 3
# ---------------------------------------------------------------------------


def test_changing_month_three_cascades_through_every_later_month() -> None:
    """The second acceptance criterion, tested as a diff rather than on
    one month at the end: a chain that recomputed only its ends would
    pass that and fail this."""
    periods = a_year()
    rows = a_years_rows()
    before = chain(a_years_caps(), rows, periods, names=NAMES)

    march_spend = a_row("-300", on=date(2026, 3, 14), category=HOLIDAY)
    after = chain(a_years_caps(), [*rows, march_spend], periods, names=NAMES)

    was = available_over_time(before, HOLIDAY)
    now = available_over_time(after, HOLIDAY)

    assert was[:2] == now[:2], "the months before the edit are untouched"
    assert now[2] == was[2] - M("300")
    for index in range(3, 12):
        assert now[index] == was[index] - M("300"), f"month {index + 1} did not follow"


def test_changing_a_past_assignment_cascades_too() -> None:
    periods = a_year()
    rows = a_years_rows()
    before = chain(a_years_caps(), rows, periods, names=NAMES)

    generous = [
        cap
        if not (cap.category_id == HOLIDAY and cap.period_start.month == 3)
        else a_cap(HOLIDAY, "900", periods[2], rollover=True)
        for cap in a_years_caps()
    ]
    after = chain(generous, rows, periods, names=NAMES)

    was = available_over_time(before, HOLIDAY)
    now = available_over_time(after, HOLIDAY)
    assert was[:2] == now[:2]
    assert all(now[index] == was[index] + M("400") for index in range(2, 12))


def test_the_chain_keeps_nothing_between_calls() -> None:
    """Belt and braces for the cascade: the same inputs twice give the
    same answer, and a different input gives a different one without
    anything being invalidated in between."""
    periods = a_year()
    first = available_over_time(chain(a_years_caps(), a_years_rows(), periods), HOLIDAY)
    second = available_over_time(chain(a_years_caps(), a_years_rows(), periods), HOLIDAY)
    third = available_over_time(
        chain(a_years_caps(holiday="600"), a_years_rows(), periods), HOLIDAY
    )

    assert first == second
    assert third[-1] == M("7200")
    assert first[-1] == M("6000")


def test_a_deficit_cascades_as_far_as_a_surplus() -> None:
    periods = months_from(date(2026, 1, 1), 6)
    caps = [a_cap(GROCERIES, "2000", month, rollover=True) for month in periods]
    rows = [wages("18000", month) for month in periods]
    overspent = a_row("-5000", on=date(2026, 2, 10))

    before = available_over_time(chain(caps, rows, periods), GROCERIES)
    after = available_over_time(chain(caps, [*rows, overspent], periods), GROCERIES)

    assert before == [M(str(2000 * n)) for n in range(1, 7)]
    assert after[0] == M("2000")
    assert after[1] == M("-1000")
    assert after[5] == before[5] - M("5000")


# ---------------------------------------------------------------------------
# Odds and ends
# ---------------------------------------------------------------------------


def test_an_empty_month_is_balanced_at_nothing() -> None:
    view = MonthView(MARCH)
    assert view.income == M("0")
    assert view.assigned == M("0")
    assert view.unassigned == M("0")
    assert view.is_balanced
    assert view.envelopes == ()
    assert view.carried_out() == {}


def test_only_the_categories_that_carry_something_are_handed_on() -> None:
    caps = [a_cap(HOLIDAY, "500", JANUARY, rollover=True), a_cap(BUS, "300", JANUARY)]
    rows = [wages("5000", JANUARY)]
    january = month_view(caps, rows, JANUARY, names=NAMES)
    assert january.carried_out() == {HOLIDAY: M("500")}
