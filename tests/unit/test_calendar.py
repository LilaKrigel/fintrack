"""Tests for the financial calendar (work package S32).

The build plan asks for four: consistency with S31, a negative day
flagged, several items on one day, and month boundaries.

**The acceptance criterion is an identity, so it is tested as one.**
The last day's closing balance equals `Forecast.closing` - not "equals
17,650.10", which would pass even if both had drifted together, but
equals the other object's figure, over several different months
including empty ones and ones that end under water.

**A day that dips and recovers has still dipped.** Rent and a salary
on the same date close well in the black with the balance underwater
in the middle, and the overdraft fee is charged on the dip. So
`is_negative` reads the lowest point, and the test asserts the closing
balance is positive on the same day - otherwise it would pass on a day
that was simply negative throughout.

**Every day exists, including the empty ones**, which is what makes a
grid possible and what a person scrolls looking for the first day in
red. `None` in the grid means "outside the window", never "nothing
happened".
"""

from __future__ import annotations

from datetime import date, timedelta
from itertools import pairwise

import pytest

from fintrack.core.calendar import (
    DAYS_IN_WEEK,
    MAX_DAYS,
    SUNDAY,
    Calendar,
    CalendarError,
    Day,
    days_between,
    from_forecast,
    group_by_day,
    running_balance,
    summary,
    weekday_names,
)
from fintrack.core.forecast import Expected, Forecast, Kind, build, income, scheduled
from fintrack.core.money import Money

M = Money.parse

TODAY = date(2026, 3, 1)
MONTH_END = date(2026, 3, 31)


def an_item(
    amount: str, when: date, *, label: str = "thing", kind: Kind = Kind.SCHEDULED
) -> Expected:
    return Expected(when, M(amount), label, kind)


def a_march(opening: str = "8400") -> Forecast:
    """The same month S31's worked scenario uses."""
    return build(
        opening=M(opening),
        today=TODAY,
        until=MONTH_END,
        parts=[
            scheduled(
                [
                    an_item("-5500", date(2026, 3, 2), label="Rent"),
                    an_item("-3200", date(2026, 3, 10), label="Card", kind=Kind.CARD_DEBIT),
                    an_item("-49.90", date(2026, 3, 12), label="Netflix"),
                ]
            ),
            income([(date(2026, 3, 28), M("18000"), "Salary")]),
        ],
    )


# ---------------------------------------------------------------------------
# Consistency with S31
# ---------------------------------------------------------------------------


def test_the_last_day_is_the_forecast() -> None:
    """The acceptance criterion, as an identity rather than a literal:
    comparing both to 17,650.10 would pass even if the two had drifted
    together."""
    forecast = a_march()
    laid_out = from_forecast(forecast)
    assert laid_out.closing == forecast.closing


@pytest.mark.parametrize("opening", ["8400", "0", "-2000", "1000000", "7.77"])
def test_the_last_day_is_the_forecast_whatever_the_balance(opening: str) -> None:
    forecast = a_march(opening)
    assert from_forecast(forecast).closing == forecast.closing


def test_an_empty_month_is_its_opening_balance() -> None:
    forecast = Forecast(opening=M("8400"), today=TODAY, until=MONTH_END)
    laid_out = from_forecast(forecast)

    assert laid_out.closing == forecast.closing == M("8400")
    assert len(laid_out.days) == 31
    assert laid_out.busy == ()


def test_each_day_opens_where_the_last_one_closed() -> None:
    """The property that makes the identity above hold by construction."""
    days = from_forecast(a_march()).days
    for earlier, later in pairwise(days):
        assert later.opening == earlier.closing


def test_the_lowest_point_agrees_with_the_forecast() -> None:
    forecast = a_march()
    assert from_forecast(forecast).lowest == forecast.lowest


def test_the_running_balance_ends_where_the_forecast_does() -> None:
    forecast = a_march()
    series = running_balance(from_forecast(forecast))
    assert len(series) == 31
    assert series[-1] == (MONTH_END, forecast.closing)
    assert series[0] == (TODAY, M("8400"))
    assert series[1] == (date(2026, 3, 2), M("2900")), "the day the rent went"


# ---------------------------------------------------------------------------
# A day
# ---------------------------------------------------------------------------


def test_a_day_with_nothing_on_it() -> None:
    day = from_forecast(a_march()).day(date(2026, 3, 5))
    assert not day.has_items
    assert day.movement == M("0")
    assert day.opening == day.closing == M("2900")
    assert not day.is_negative
    assert day.sentence.endswith("-  ₪2,900.00")


def test_a_day_with_one_item() -> None:
    day = from_forecast(a_march()).day(date(2026, 3, 2))
    assert day.has_items
    assert day.opening == M("8400")
    assert day.movement == M("-5500")
    assert day.closing == M("2900")
    assert not day.is_payday
    assert "1 item" in day.sentence
    assert "1 items" not in day.sentence


def test_a_day_that_is_not_in_the_calendar() -> None:
    with pytest.raises(CalendarError, match="not in this calendar"):
        from_forecast(a_march()).day(date(2026, 4, 1))


def test_only_the_busy_days_when_a_list_is_wanted() -> None:
    busy = from_forecast(a_march()).busy
    assert [day.when.day for day in busy] == [2, 10, 12, 28]


# ---------------------------------------------------------------------------
# Several items on one day
# ---------------------------------------------------------------------------


def a_crowded_day() -> Forecast:
    return build(
        opening=M("6000"),
        today=TODAY,
        until=MONTH_END,
        parts=[
            scheduled(
                [
                    an_item("-5500", date(2026, 3, 10), label="Rent"),
                    an_item("-900", date(2026, 3, 10), label="Car"),
                    an_item("-250", date(2026, 3, 10), label="Phone"),
                ]
            ),
            income([(date(2026, 3, 10), M("18000"), "Salary")]),
        ],
    )


def test_four_things_on_one_day() -> None:
    day = from_forecast(a_crowded_day()).day(date(2026, 3, 10))

    assert len(day.items) == 4
    assert day.outgoing == M("-6650")
    assert day.incoming == M("18000")
    assert day.movement == M("11350")
    assert day.closing == M("17350")
    assert day.is_payday
    assert "4 items" in day.sentence


def test_a_day_that_dips_and_recovers_has_still_dipped() -> None:
    """The overdraft fee is charged on the dip, not on the close - so
    the test asserts the day ends in the black and is still flagged."""
    day = from_forecast(a_crowded_day()).day(date(2026, 3, 10))

    assert day.closing == M("17350"), "it ends well"
    assert day.lowest == M("-650"), "and it was 650 under on the way"
    assert day.is_negative


def test_the_worst_day_is_the_one_that_dips_lowest() -> None:
    """Not the one that ends lowest. The 10th closes at 17,350 - the
    highest close of the month - and is still the day it went under."""
    laid_out = from_forecast(a_crowded_day())
    assert laid_out.lowest == (date(2026, 3, 10), M("-650"))
    assert laid_out.day(date(2026, 3, 10)).closing == M("17350")
    assert laid_out.day(date(2026, 3, 1)).closing == M("6000")


def test_the_crowded_month_still_agrees_with_its_forecast() -> None:
    forecast = a_crowded_day()
    assert from_forecast(forecast).closing == forecast.closing


def test_items_on_one_day_keep_the_forecasts_order() -> None:
    """Money out before money in, which is what makes the dip visible."""
    day = from_forecast(a_crowded_day()).day(date(2026, 3, 10))
    assert [item.label for item in day.items][-1] == "Salary"
    assert all(item.is_outgoing for item in day.items[:3])


def test_items_are_grouped_by_their_date() -> None:
    grouped = group_by_day(
        [
            an_item("-100", date(2026, 3, 10), label="a"),
            an_item("-200", date(2026, 3, 12), label="b"),
            an_item("-300", date(2026, 3, 10), label="c"),
        ]
    )
    assert sorted(grouped) == [date(2026, 3, 10), date(2026, 3, 12)]
    assert len(grouped[date(2026, 3, 10)]) == 2


def test_grouping_puts_a_day_in_order_whatever_order_it_arrived_in() -> None:
    """Money out first, which is what makes a dip visible. A caller is
    not obliged to hand the items over sorted."""
    grouped = group_by_day(
        [
            an_item("5000", date(2026, 3, 10), label="Salary"),
            an_item("-900", date(2026, 3, 10), label="Car"),
        ]
    )
    assert [item.label for item in grouped[date(2026, 3, 10)]] == ["Car", "Salary"]


# ---------------------------------------------------------------------------
# Negative days
# ---------------------------------------------------------------------------


def a_thin_month() -> Forecast:
    return build(
        opening=M("1000"),
        today=TODAY,
        until=MONTH_END,
        parts=[
            scheduled(
                [
                    an_item("-800", date(2026, 3, 5), label="Phone"),
                    an_item("-900", date(2026, 3, 9), label="Car"),
                    an_item("-400", date(2026, 3, 20), label="Vet"),
                ]
            ),
            income([(date(2026, 3, 28), M("5000"), "Salary")]),
        ],
    )


def test_the_day_it_goes_wrong_is_reported() -> None:
    laid_out = from_forecast(a_thin_month())
    first = laid_out.first_negative

    assert laid_out.goes_negative
    assert first is not None
    assert first.when == date(2026, 3, 9)
    assert first.closing == M("-700")


def test_every_day_it_stays_wrong_is_reported() -> None:
    """From the 9th to the 28th. Payday is the 28th and it still counts:
    the morning of the 28th was spent overdrawn, and a day is flagged by
    its lowest point, which includes the balance it opened at."""
    laid_out = from_forecast(a_thin_month())
    bad = laid_out.negative_days

    assert bad[0].when == date(2026, 3, 9)
    assert bad[-1].when == date(2026, 3, 28)
    assert len(bad) == 20

    payday = laid_out.day(date(2026, 3, 28))
    assert payday.opening == M("-1100")
    assert payday.closing == M("3900"), "it ends in the black and is still flagged"
    assert not laid_out.day(date(2026, 3, 29)).is_negative


def test_a_month_that_never_goes_under_flags_nothing() -> None:
    laid_out = from_forecast(a_march())
    assert laid_out.day(date(2026, 3, 2)).is_negative is False
    assert from_forecast(a_march("20000")).negative_days == ()
    assert from_forecast(a_march("20000")).first_negative is None


def test_a_balance_of_exactly_nothing_is_not_negative() -> None:
    forecast = build(
        opening=M("1000"),
        today=TODAY,
        until=MONTH_END,
        parts=[scheduled([an_item("-1000", date(2026, 3, 10))])],
    )
    laid_out = from_forecast(forecast)
    assert laid_out.day(date(2026, 3, 10)).closing == M("0")
    assert not laid_out.goes_negative


def test_the_worst_day_of_the_month() -> None:
    when, lowest = from_forecast(a_thin_month()).lowest
    assert when == date(2026, 3, 20)
    assert lowest == M("-1100")


# ---------------------------------------------------------------------------
# Month boundaries
# ---------------------------------------------------------------------------


def test_a_window_that_crosses_a_month() -> None:
    forecast = build(
        opening=M("5000"),
        today=date(2026, 3, 20),
        until=date(2026, 4, 10),
        parts=[
            scheduled(
                [
                    an_item("-900", date(2026, 3, 31), label="Last of March"),
                    an_item("-400", date(2026, 4, 1), label="First of April"),
                ]
            )
        ],
    )
    laid_out = from_forecast(forecast)

    assert len(laid_out.days) == 22
    assert laid_out.start == date(2026, 3, 20)
    assert laid_out.end == date(2026, 4, 10)
    assert laid_out.day(date(2026, 3, 31)).closing == M("4100")
    assert laid_out.day(date(2026, 4, 1)).closing == M("3700")
    assert laid_out.closing == forecast.closing


def test_a_window_that_crosses_a_year() -> None:
    forecast = build(
        opening=M("5000"),
        today=date(2026, 12, 28),
        until=date(2027, 1, 3),
        parts=[scheduled([an_item("-400", date(2027, 1, 1), label="New year")])],
    )
    laid_out = from_forecast(forecast)
    assert len(laid_out.days) == 7
    assert laid_out.day(date(2027, 1, 1)).closing == M("4600")


def test_february_is_twenty_eight_days_long() -> None:
    forecast = Forecast(opening=M("1000"), today=date(2026, 2, 1), until=date(2026, 2, 28))
    assert len(from_forecast(forecast).days) == 28


def test_a_window_of_one_day() -> None:
    forecast = build(
        opening=M("1000"),
        today=TODAY,
        until=TODAY,
        parts=[scheduled([an_item("-400", TODAY)])],
    )
    laid_out = from_forecast(forecast)
    assert len(laid_out.days) == 1
    assert laid_out.closing == M("600")
    assert laid_out.start == laid_out.end == TODAY


# ---------------------------------------------------------------------------
# Days between
# ---------------------------------------------------------------------------


def test_the_days_of_a_span_are_every_one_of_them() -> None:
    days = days_between(date(2026, 3, 1), date(2026, 3, 5))
    assert days == [date(2026, 3, day) for day in range(1, 6)]


def test_a_span_cannot_end_before_it_starts() -> None:
    with pytest.raises(CalendarError, match="before it starts"):
        days_between(date(2026, 3, 5), date(2026, 3, 1))


def test_a_span_longer_than_the_module_is_meant_for_is_refused() -> None:
    """A limit rather than an unbounded loop: a bad `until` should
    raise rather than exhaust the machine."""
    with pytest.raises(CalendarError, match="more calendar"):
        days_between(date(2026, 1, 1), date(2026, 1, 1) + timedelta(days=MAX_DAYS))


# ---------------------------------------------------------------------------
# The grid
# ---------------------------------------------------------------------------


def test_march_lays_out_as_five_weeks() -> None:
    """1 March 2026 is a Sunday, so the first row starts full."""
    weeks = from_forecast(a_march()).weeks()
    assert len(weeks) == 5
    assert all(len(week) == DAYS_IN_WEEK for week in weeks)
    first = weeks[0][0]
    assert first is not None
    assert first.when == date(2026, 3, 1)


def test_a_month_starting_mid_week_is_padded_at_the_front() -> None:
    """1 April 2026 is a Wednesday, which is the fourth column of a
    week beginning on Sunday."""
    forecast = Forecast(opening=M("0"), today=date(2026, 4, 1), until=date(2026, 4, 30))
    weeks = from_forecast(forecast).weeks()
    assert weeks[0][:3] == (None, None, None)
    first = weeks[0][3]
    assert first is not None
    assert first.when == date(2026, 4, 1)


def test_the_last_row_is_padded_at_the_back() -> None:
    weeks = from_forecast(a_march()).weeks()
    assert weeks[-1][-1] is None
    assert sum(1 for week in weeks for cell in week if cell is not None) == 31


def test_padding_is_not_the_same_as_an_empty_day() -> None:
    """A grid has to tell "outside the month" from "nothing happened",
    and an empty `Day` already means the second."""
    forecast = Forecast(opening=M("0"), today=date(2026, 4, 1), until=date(2026, 4, 30))
    weeks = from_forecast(forecast).weeks()
    assert weeks[0][0] is None
    inside = weeks[0][3]
    assert isinstance(inside, Day)
    assert not inside.has_items


def test_a_week_can_start_on_a_monday_instead() -> None:
    weeks = from_forecast(a_march()).weeks(first_weekday=0)
    assert weeks[0][:6] == (None,) * 6
    first = weeks[0][6]
    assert first is not None
    assert first.when == date(2026, 3, 1)


def test_an_empty_calendar_has_no_grid() -> None:
    assert Calendar().weeks() == []


def test_the_column_headings_match_the_grid() -> None:
    assert weekday_names()[0] == "Sunday"
    assert weekday_names()[-1] == "Saturday"
    assert weekday_names(first_weekday=0)[0] == "Monday"
    assert len(weekday_names()) == DAYS_IN_WEEK
    assert SUNDAY == 6


@pytest.mark.parametrize("bad", [-1, 7, 99])
def test_a_week_cannot_start_on_a_day_that_is_not_one(bad: int) -> None:
    with pytest.raises(CalendarError, match="not a weekday"):
        weekday_names(first_weekday=bad)
    with pytest.raises(CalendarError, match="not a weekday"):
        from_forecast(a_march()).weeks(first_weekday=bad)


# ---------------------------------------------------------------------------
# Odds and ends
# ---------------------------------------------------------------------------


def test_an_empty_calendar_has_no_days_to_name() -> None:
    empty = Calendar()
    assert empty.closing == M("0")
    with pytest.raises(CalendarError, match="no first day"):
        _ = empty.start
    with pytest.raises(CalendarError, match="no last day"):
        _ = empty.end
    with pytest.raises(CalendarError, match="no lowest point"):
        _ = empty.lowest


def test_what_went_out_and_what_came_in_over_a_span() -> None:
    out, incoming = summary(from_forecast(a_march()).days)
    assert out == M("-8749.90")
    assert incoming == M("18000")
