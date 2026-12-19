"""Tests for budget caps (work package S27).

The build plan asks for four: cap arithmetic, splits counted correctly,
transfers excluded, and the pace projection at several points in a
month.

**The acceptance criterion is "totals match the transaction list
exactly"**, so the test for it does not recompute the figure the way
the code does. It adds the list up by hand into a literal and asserts
the figure equals that - and `CapRow.adds_up` checks the same property
from the other direction, over the rows the screen would show when a
person clicks the number.

**Splits are the case where double counting hides.** A 900 trip split
600 and 300 must put 600 against one cap and 300 against another: not
900 against the parent's category, and not 900 *as well as* the parts.
The test asserts all three, because only the third catches a walk that
counts the parent and then the splits.

**Pace is asserted at five points in a month**, including the first
day, a point where the projection crosses the cap, and the last day -
where "at this rate" and "what actually happened" have to be the same
number, which is the property that stops the projection drifting.
"""

from __future__ import annotations

from datetime import date

import pytest

from fintrack.core.budget import (
    NOT_STARTED,
    ON_TRACK,
    OVERRUN,
    UNCATEGORISED,
    WARNING_AT,
    WILL_OVERRUN,
    CapRow,
    Pace,
    cap_rows,
    caps_in,
    counts_toward_a_cap,
    elapsed_days,
    month_of,
    portions,
    rows_behind,
    spend_by_category,
    spent_on,
    summarise,
    uncapped_spend,
    window_of,
)
from fintrack.core.dates import Period
from fintrack.core.models import Budget, BudgetPeriod, Split, Transaction
from fintrack.core.money import Money

M = Money.parse

GROCERIES = 1
HOUSEHOLD = 2
TRANSPORT = 3
SALARY = 4
NAMES = {
    GROCERIES: "Groceries",
    HOUSEHOLD: "Household",
    TRANSPORT: "Transport",
    SALARY: "Salary",
}

MARCH = Period.of_month(2026, 3)
YEAR = Period.of_year(2026)

_COUNTER = {"n": 0}


def a_row(
    amount: str,
    *,
    on: date = date(2026, 3, 10),
    category: int | None = GROCERIES,
    splits: tuple[Split, ...] = (),
    transfer: int | None = None,
    shop: str = "SHUFERSAL",
) -> Transaction:
    _COUNTER["n"] += 1
    return Transaction(
        account_id=1,
        purchase_date=on,
        charge_date=on,
        amount=M(amount),
        merchant_raw=shop,
        identity_hash=f"h{_COUNTER['n']}".ljust(16, "0"),
        id=_COUNTER["n"],
        category_id=category,
        splits=splits,
        transfer_id=transfer,
    )


def a_cap(
    category: int,
    amount: str,
    *,
    period: BudgetPeriod = BudgetPeriod.MONTH,
    start: date | None = None,
) -> Budget:
    default = date(2026, 3, 1) if period is BudgetPeriod.MONTH else date(2026, 1, 1)
    return Budget(
        category_id=category,
        period=period,
        period_start=start or default,
        amount=M(amount),
    )


def only(rows: list[CapRow]) -> CapRow:
    assert len(rows) == 1, f"expected one row, got {len(rows)}"
    return rows[0]


# ---------------------------------------------------------------------------
# What a cap covers
# ---------------------------------------------------------------------------


def test_a_monthly_cap_covers_its_month() -> None:
    assert window_of(a_cap(GROCERIES, "2000")) == MARCH


def test_a_monthly_cap_set_mid_month_still_covers_the_whole_month() -> None:
    """The column holds a date because a row has to. A budget for the
    7th of March to the 6th of April is not a thing this application has."""
    assert window_of(a_cap(GROCERIES, "2000", start=date(2026, 3, 17))) == MARCH


def test_an_annual_cap_covers_its_year() -> None:
    cap = a_cap(GROCERIES, "9000", period=BudgetPeriod.YEAR)
    assert window_of(cap) == YEAR


def test_a_monthly_cap_is_not_found_by_asking_for_the_year() -> None:
    assert caps_in([a_cap(GROCERIES, "2000")], YEAR) == {}


def test_an_annual_cap_is_not_found_by_asking_for_a_month() -> None:
    assert caps_in([a_cap(GROCERIES, "9000", period=BudgetPeriod.YEAR)], MARCH) == {}


def test_a_cap_changed_mid_month_keeps_the_later_decision() -> None:
    first = a_cap(GROCERIES, "2000", start=date(2026, 3, 1))
    second = a_cap(GROCERIES, "2500", start=date(2026, 3, 15))
    assert caps_in([second, first], MARCH)[GROCERIES].amount == M("2500")


def test_month_of_names_the_period_a_day_falls_in() -> None:
    assert month_of(date(2026, 3, 17)) == MARCH


# ---------------------------------------------------------------------------
# Cap arithmetic
# ---------------------------------------------------------------------------


def test_what_is_left_of_a_cap() -> None:
    rows = [a_row("-600"), a_row("-250")]
    row = only(cap_rows([a_cap(GROCERIES, "2000")], rows, MARCH, names=NAMES))

    assert row.name == "Groceries"
    assert row.allowed == M("2000")
    assert row.spent == M("850")
    assert row.remaining == M("1150")
    assert not row.is_over
    assert row.used_percent == 42


def test_a_cap_that_has_been_passed() -> None:
    rows = [a_row("-2400")]
    row = only(cap_rows([a_cap(GROCERIES, "2000")], rows, MARCH, names=NAMES))

    assert row.is_over
    assert row.remaining == M("-400")
    assert row.used_percent == 120


def test_used_percent_rounds_down() -> None:
    """99.9 per cent of a cap must not read as a round hundred."""
    rows = [a_row("-1999")]
    row = only(cap_rows([a_cap(GROCERIES, "2000")], rows, MARCH))
    assert row.used_percent == 99


def test_a_cap_of_nothing_does_not_divide_by_zero() -> None:
    row = only(cap_rows([a_cap(GROCERIES, "0")], [a_row("-100")], MARCH))
    assert row.used_percent == 0
    assert row.is_over


def test_a_cap_warns_before_it_is_passed() -> None:
    rows = [a_row(f"-{WARNING_AT * 20}")]
    row = only(cap_rows([a_cap(GROCERIES, "2000")], rows, MARCH))
    assert row.used_percent == WARNING_AT
    assert row.needs_warning
    assert not row.is_over


def test_a_category_below_the_warning_does_not_warn() -> None:
    rows = [a_row("-1599")]
    assert not only(cap_rows([a_cap(GROCERIES, "2000")], rows, MARCH)).needs_warning


def test_a_category_with_no_name_says_so_rather_than_inventing_one() -> None:
    row = only(cap_rows([a_cap(GROCERIES, "2000")], [a_row("-100")], MARCH))
    assert row.name == UNCATEGORISED


def test_rows_outside_the_period_do_not_count() -> None:
    rows = [a_row("-600", on=date(2026, 2, 28)), a_row("-250", on=date(2026, 3, 1))]
    assert only(cap_rows([a_cap(GROCERIES, "2000")], rows, MARCH)).spent == M("250")


def test_the_purchase_date_decides_not_the_charge_date() -> None:
    """A card buys in March and debits in April. The cap is about when
    the money was committed."""
    bought_in_march = Transaction(
        account_id=1,
        purchase_date=date(2026, 3, 20),
        charge_date=date(2026, 4, 10),
        amount=M("-600"),
        merchant_raw="SHUFERSAL",
        identity_hash="card000000000000",
        category_id=GROCERIES,
    )
    assert spent_on(GROCERIES, [bought_in_march], MARCH) == M("600")
    assert spent_on(GROCERIES, [bought_in_march], Period.of_month(2026, 4)) == M("0")


def test_a_category_that_got_back_more_than_it_spent() -> None:
    """Strange to read and true. Clamping it at zero would make the
    figure disagree with the rows behind it, which is worse."""
    rows = [a_row("-100"), a_row("400")]
    row = only(cap_rows([a_cap(GROCERIES, "2000")], rows, MARCH))
    assert row.spent == M("-300")
    assert row.remaining == M("2300")
    assert row.adds_up()


def test_the_tightest_row_comes_first() -> None:
    rows = [a_row("-1900", category=GROCERIES), a_row("-100", category=TRANSPORT)]
    caps = [a_cap(GROCERIES, "2000"), a_cap(TRANSPORT, "2000")]
    assert [row.category_id for row in cap_rows(caps, rows, MARCH)] == [GROCERIES, TRANSPORT]


# ---------------------------------------------------------------------------
# The acceptance criterion
# ---------------------------------------------------------------------------

BY_HAND = "1870"
"""620 + 250 + 1000, added up on paper. A figure computed the same way
as the code under test proves nothing."""


def a_month() -> list[Transaction]:
    return [
        a_row("-620", on=date(2026, 3, 2)),
        a_row("-250", on=date(2026, 3, 9)),
        a_row(
            "-1400",
            on=date(2026, 3, 14),
            splits=(
                Split(amount=M("-1000"), category_id=GROCERIES),
                Split(amount=M("-400"), category_id=HOUSEHOLD),
            ),
        ),
        a_row("-5000", on=date(2026, 3, 20), category=None, transfer=4),
        a_row("18000", on=date(2026, 3, 1), category=SALARY),
    ]


def test_the_figure_equals_the_transaction_list() -> None:
    rows = a_month()
    row = only(cap_rows([a_cap(GROCERIES, "2000")], rows, MARCH, names=NAMES))

    assert row.spent == M(BY_HAND)
    assert row.adds_up()
    assert len(row.transactions) == 3


def test_the_rows_behind_a_figure_are_the_rows_it_came_from() -> None:
    rows = a_month()
    behind = rows_behind(GROCERIES, rows, MARCH)
    assert [row.purchase_date.day for row in behind] == [2, 9, 14]


def test_a_row_that_adds_up_wrong_says_so() -> None:
    """The control for `adds_up`: hand it a figure that does not match."""
    rows = a_month()
    honest = only(cap_rows([a_cap(GROCERIES, "2000")], rows, MARCH))
    lying = CapRow(
        category_id=GROCERIES,
        name="Groceries",
        allowed=M("2000"),
        spent=M("1871"),
        period=MARCH,
        transactions=honest.transactions,
    )
    assert honest.adds_up()
    assert not lying.adds_up()


def test_every_shekel_lands_somewhere() -> None:
    """The whole-ledger version: the category totals add back up to the
    list, transfers aside."""
    rows = a_month()
    totals = spend_by_category(rows, MARCH)
    counted = sum(totals.values(), Money.zero())
    expected = sum(
        (row.amount for row in rows if counts_toward_a_cap(row)),
        Money.zero(),
    )
    assert counted == expected


# ---------------------------------------------------------------------------
# Splits
# ---------------------------------------------------------------------------


def a_split_trip() -> Transaction:
    return a_row(
        "-900",
        splits=(
            Split(amount=M("-600"), category_id=GROCERIES),
            Split(amount=M("-300"), category_id=HOUSEHOLD),
        ),
    )


def test_a_split_lands_in_its_own_categories() -> None:
    totals = spend_by_category([a_split_trip()], MARCH)
    assert totals[GROCERIES] == M("-600")
    assert totals[HOUSEHOLD] == M("-300")


def test_the_parent_of_a_split_is_not_counted_as_well() -> None:
    """The failure a careless walk makes: 900 against groceries from the
    parent row, and 600 and 300 again from the parts."""
    totals = spend_by_category([a_split_trip()], MARCH)
    assert sum(totals.values(), Money.zero()) == M("-900")
    assert totals[GROCERIES] != M("-1500")


def test_the_parents_own_category_gets_nothing() -> None:
    trip = a_row(
        "-900",
        category=TRANSPORT,
        splits=(
            Split(amount=M("-600"), category_id=GROCERIES),
            Split(amount=M("-300"), category_id=HOUSEHOLD),
        ),
    )
    assert TRANSPORT not in spend_by_category([trip], MARCH)


def test_an_unsplit_row_contributes_its_own_amount() -> None:
    assert list(portions(a_row("-900"))) == [(GROCERIES, M("-900"))]


def test_a_split_with_no_category_is_still_counted() -> None:
    trip = a_row(
        "-900",
        splits=(
            Split(amount=M("-600"), category_id=GROCERIES),
            Split(amount=M("-300"), category_id=None),
        ),
    )
    totals = spend_by_category([trip], MARCH)
    assert totals[None] == M("-300")


def test_a_split_counts_against_its_cap() -> None:
    caps = [a_cap(GROCERIES, "2000"), a_cap(HOUSEHOLD, "500")]
    rows = cap_rows(caps, [a_split_trip()], MARCH, names=NAMES)
    by_id = {row.category_id: row for row in rows}
    assert by_id[GROCERIES].spent == M("600")
    assert by_id[HOUSEHOLD].spent == M("300")
    assert all(row.adds_up() for row in rows)


# ---------------------------------------------------------------------------
# Transfers
# ---------------------------------------------------------------------------


def test_a_transfer_does_not_count_against_a_cap() -> None:
    rows = [a_row("-600"), a_row("-5000", transfer=4)]
    assert only(cap_rows([a_cap(GROCERIES, "2000")], rows, MARCH)).spent == M("600")


def test_without_the_exclusion_an_ordinary_month_looks_like_a_disaster() -> None:
    """The control. 5,000 moved to savings would read as an overrun."""
    rows = [a_row("-600"), a_row("-5000")]
    assert only(cap_rows([a_cap(GROCERIES, "2000")], rows, MARCH)).is_over


def test_both_legs_of_a_transfer_are_skipped() -> None:
    rows = [a_row("-5000", transfer=4), a_row("5000", transfer=4)]
    assert spend_by_category(rows, MARCH) == {}
    assert not counts_toward_a_cap(rows[0])


# ---------------------------------------------------------------------------
# Pace
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("day", "elapsed"),
    [(1, 1), (10, 10), (31, 31), (1, 1)],
)
def test_how_much_of_the_month_has_gone(day: int, elapsed: int) -> None:
    assert elapsed_days(MARCH, date(2026, 3, day)) == elapsed


def test_the_first_day_counts_as_a_day() -> None:
    """Not zero: on the first of the month one day has gone, and the
    other reading divides by nothing."""
    assert elapsed_days(MARCH, MARCH.start) == 1


def test_a_period_that_has_not_started_has_no_days() -> None:
    assert elapsed_days(MARCH, date(2026, 2, 1)) == 0
    assert elapsed_days(MARCH, date(2026, 2, 28)) == 0


def test_a_period_already_over_is_all_elapsed() -> None:
    assert elapsed_days(MARCH, date(2026, 5, 1)) == MARCH.days


@pytest.mark.parametrize(
    ("day", "spent", "projected", "state"),
    [
        # 1,000 on the 10th of a 31-day month is 3,100 by the end.
        (10, "-1000", "3100", WILL_OVERRUN),
        # The same 1,000 on the 20th is 1,550 - comfortably inside.
        (20, "-1000", "1550", ON_TRACK),
        # On the first day, 100 projects to 3,100.
        (1, "-100", "3100", WILL_OVERRUN),
        # On the last day the projection is simply what happened.
        (31, "-1800", "1800", ON_TRACK),
        (31, "-2400", "2400", OVERRUN),
    ],
)
def test_pace_at_several_points_in_a_month(
    day: int, spent: str, projected: str, state: str
) -> None:
    rows = [a_row(spent, on=date(2026, 3, 1))]
    row = only(cap_rows([a_cap(GROCERIES, "2000")], rows, MARCH, today=date(2026, 3, day)))
    assert row.pace.projected == M(projected)
    assert row.pace.state == state


def test_on_the_last_day_the_projection_is_what_happened() -> None:
    """The property that stops a projection drifting: at the end, "at
    this rate" and "what actually happened" are the same number."""
    rows = [a_row("-1837.44", on=date(2026, 3, 2))]
    row = only(cap_rows([a_cap(GROCERIES, "2000")], rows, MARCH, today=MARCH.end))
    assert row.pace.projected == row.spent


def test_a_period_that_has_not_started_is_not_projected() -> None:
    rows = [a_row("-1000")]
    row = only(cap_rows([a_cap(GROCERIES, "2000")], rows, MARCH, today=date(2026, 2, 1)))
    assert not row.pace.has_started
    assert row.pace.projected == M("0")
    assert not row.pace.will_overrun
    assert row.pace.state == NOT_STARTED
    assert "not started" in row.pace.sentence


def test_a_pace_that_will_overrun_says_by_how_much() -> None:
    pace = Pace(allowed=M("2000"), spent=M("1000"), elapsed=10, days=31)
    assert pace.overrun_by == M("1100")
    assert "1,100.00 over by the end" in pace.sentence


def test_a_projection_exactly_on_the_cap_is_not_an_overrun() -> None:
    """Spending the cap and not a shekel more is the budget working."""
    pace = Pace(allowed=M("2000"), spent=M("1000"), elapsed=10, days=20)
    assert pace.projected == M("2000")
    assert not pace.will_overrun
    assert pace.state == ON_TRACK
    assert pace.overrun_by == M("0")


def test_a_pace_on_track_says_what_is_to_spare() -> None:
    pace = Pace(allowed=M("2000"), spent=M("1000"), elapsed=20, days=31)
    assert pace.overrun_by == M("0")
    assert "450.00 to spare" in pace.sentence


def test_a_cap_already_passed_does_not_talk_about_rates() -> None:
    pace = Pace(allowed=M("2000"), spent=M("2400"), elapsed=10, days=31)
    assert pace.state == OVERRUN
    assert pace.sentence.endswith("400.00 over already")


def test_with_no_day_given_the_period_is_assumed_over() -> None:
    rows = [a_row("-1000")]
    row = only(cap_rows([a_cap(GROCERIES, "2000")], rows, MARCH))
    assert row.pace.elapsed == MARCH.days
    assert row.pace.projected == M("1000")


# ---------------------------------------------------------------------------
# What is not capped
# ---------------------------------------------------------------------------


def test_spending_outside_every_cap_is_reported() -> None:
    rows = [a_row("-600", category=GROCERIES), a_row("-400", category=TRANSPORT)]
    outside = uncapped_spend([a_cap(GROCERIES, "2000")], rows, MARCH)
    assert outside == {TRANSPORT: M("-400")}


def test_a_summary_says_whether_the_screen_covers_everything() -> None:
    rows = [a_row("-600", category=GROCERIES), a_row("-400", category=TRANSPORT)]
    loose = summarise([a_cap(GROCERIES, "2000")], rows, MARCH)
    assert loose.spent == M("600")
    assert loose.uncapped == M("400")
    assert not loose.covers_everything

    tight = summarise([a_cap(GROCERIES, "2000"), a_cap(TRANSPORT, "900")], rows, MARCH)
    assert tight.allowed == M("2900")
    assert tight.spent == M("1000")
    assert tight.covers_everything
    assert tight.remaining == M("1900")


def test_income_in_an_uncapped_category_is_not_uncapped_spending() -> None:
    rows = [a_row("-600", category=GROCERIES), a_row("18000", category=SALARY)]
    summary = summarise([a_cap(GROCERIES, "2000")], rows, MARCH)
    assert summary.uncapped == M("0")
    assert summary.covers_everything


# ---------------------------------------------------------------------------
# Annual caps
# ---------------------------------------------------------------------------


def test_an_annual_cap_adds_up_the_whole_year() -> None:
    rows = [
        a_row("-3000", on=date(2026, 2, 1)),
        a_row("-2000", on=date(2026, 8, 1)),
        a_row("-1000", on=date(2025, 12, 31)),
    ]
    caps = [a_cap(GROCERIES, "9000", period=BudgetPeriod.YEAR)]
    row = only(cap_rows(caps, rows, YEAR, names=NAMES))

    assert row.spent == M("5000")
    assert row.remaining == M("4000")
    assert row.adds_up()


def test_an_annual_pace_projects_over_the_year() -> None:
    rows = [a_row("-3000", on=date(2026, 2, 1))]
    caps = [a_cap(GROCERIES, "9000", period=BudgetPeriod.YEAR)]
    row = only(cap_rows(caps, rows, YEAR, names=NAMES, today=date(2026, 3, 31)))

    assert row.pace.elapsed == 90
    assert row.pace.projected == M("12166.66")
    assert row.pace.will_overrun
