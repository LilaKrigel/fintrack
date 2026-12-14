"""Tests for fintrack.core.dates (work package S03)."""

from __future__ import annotations

import itertools
from datetime import date

import pytest

from fintrack.core.dates import (
    COMMON_DATE_FORMATS,
    DateError,
    Period,
    add_months,
    clamp_day,
    days_in_month,
    from_iso,
    israeli_billing_cycle,
    month_end,
    month_start,
    parse_date,
    to_iso,
)

# ---------------------------------------------------------------------------
# Parsing - the ambiguity that matters most
# ---------------------------------------------------------------------------


def test_the_same_text_is_two_different_dates() -> None:
    """The reason parse_date demands a format. Guessing here silently
    corrupts a year of data."""
    assert parse_date("03/04/2026", "%d/%m/%Y") == date(2026, 4, 3)
    assert parse_date("03/04/2026", "%m/%d/%Y") == date(2026, 3, 4)


def test_there_is_no_way_to_parse_without_a_format() -> None:
    """Enforced by the signature: `fmt` has no default."""
    with pytest.raises(TypeError):
        parse_date("03/04/2026")  # type: ignore[call-arg]


@pytest.mark.parametrize(
    ("text", "fmt", "expected"),
    [
        ("31/12/2026", "%d/%m/%Y", date(2026, 12, 31)),
        ("31.12.2026", "%d.%m.%Y", date(2026, 12, 31)),
        ("31-12-2026", "%d-%m-%Y", date(2026, 12, 31)),
        ("2026-12-31", "%Y-%m-%d", date(2026, 12, 31)),
        ("12/31/2026", "%m/%d/%Y", date(2026, 12, 31)),
        ("31/12/26", "%d/%m/%y", date(2026, 12, 31)),
        ("31/12/2026 14:30", "%d/%m/%Y %H:%M", date(2026, 12, 31)),
        ("  31/12/2026  ", "%d/%m/%Y", date(2026, 12, 31)),
    ],
)
def test_the_formats_statements_use(text: str, fmt: str, expected: date) -> None:
    assert parse_date(text, fmt) == expected


def test_bidi_marks_are_stripped() -> None:
    """Hebrew exports wrap dates in invisible direction marks."""
    assert parse_date("\u200f31/12/2026\u200e", "%d/%m/%Y") == date(2026, 12, 31)


def test_two_digit_years_follow_the_documented_rule() -> None:
    assert parse_date("01/01/69", "%d/%m/%y").year == 1969
    assert parse_date("01/01/68", "%d/%m/%y").year == 2068


@pytest.mark.parametrize(
    ("text", "fmt"),
    [
        ("", "%d/%m/%Y"),
        ("   ", "%d/%m/%Y"),
        ("not a date", "%d/%m/%Y"),
        ("32/12/2026", "%d/%m/%Y"),
        ("31/13/2026", "%d/%m/%Y"),
        ("29/02/2026", "%d/%m/%Y"),  # 2026 is not a leap year
        ("2026-12-31", "%d/%m/%Y"),  # right date, wrong format
    ],
)
def test_bad_dates_are_refused(text: str, fmt: str) -> None:
    with pytest.raises(DateError):
        parse_date(text, fmt)


def test_leap_years() -> None:
    assert parse_date("29/02/2024", "%d/%m/%Y") == date(2024, 2, 29)
    with pytest.raises(DateError):
        parse_date("29/02/2023", "%d/%m/%Y")


def test_iso_round_trip() -> None:
    assert from_iso(to_iso(date(2026, 12, 31))) == date(2026, 12, 31)
    assert to_iso(date(2026, 1, 5)) == "2026-01-05"


def test_every_offered_format_parses_its_own_example() -> None:
    """The wizard offers these to users. A format that cannot parse the very
    example shown beside it is a bug waiting to be picked."""
    for option in COMMON_DATE_FORMATS:
        assert option.description
        assert parse_date(option.example, option.fmt) == date(2026, 12, 31)


def test_the_offered_formats_are_distinct() -> None:
    formats = [o.fmt for o in COMMON_DATE_FORMATS]
    assert len(set(formats)) == len(formats)


# ---------------------------------------------------------------------------
# Month arithmetic
# ---------------------------------------------------------------------------


def test_days_in_month() -> None:
    assert days_in_month(2026, 2) == 28
    assert days_in_month(2024, 2) == 29
    assert days_in_month(2026, 12) == 31


def test_clamp_day_handles_short_months() -> None:
    assert clamp_day(2026, 2, 31) == date(2026, 2, 28)
    assert clamp_day(2024, 2, 31) == date(2024, 2, 29)
    assert clamp_day(2026, 4, 31) == date(2026, 4, 30)
    assert clamp_day(2026, 1, 15) == date(2026, 1, 15)


def test_add_months_clamps_rather_than_overflowing() -> None:
    assert add_months(date(2026, 1, 31), 1) == date(2026, 2, 28)
    assert add_months(date(2026, 1, 31), 12) == date(2027, 1, 31)
    assert add_months(date(2026, 3, 15), -3) == date(2025, 12, 15)
    assert add_months(date(2026, 12, 1), 1) == date(2027, 1, 1)


def test_month_edges() -> None:
    assert month_start(date(2026, 5, 17)) == date(2026, 5, 1)
    assert month_end(date(2026, 5, 17)) == date(2026, 5, 31)
    assert month_end(date(2026, 2, 1)) == date(2026, 2, 28)


# ---------------------------------------------------------------------------
# Billing cycles
# ---------------------------------------------------------------------------


def test_the_motivating_case() -> None:
    """Bought on 20 November, debited on 10 December - a different month."""
    cycle = israeli_billing_cycle(date(2026, 11, 20), charge_day=10)
    assert cycle.charge_date == date(2026, 12, 10)
    assert cycle.start == date(2026, 11, 11)
    assert cycle.end == date(2026, 12, 10)
    assert cycle.contains(date(2026, 11, 20))


def test_a_purchase_just_inside_the_previous_cycle() -> None:
    cycle = israeli_billing_cycle(date(2026, 11, 5), charge_day=10)
    assert cycle.charge_date == date(2026, 11, 10)
    assert cycle.start == date(2026, 10, 11)


def test_a_purchase_on_the_charge_day_itself() -> None:
    cycle = israeli_billing_cycle(date(2026, 12, 10), charge_day=10)
    assert cycle.charge_date == date(2026, 12, 10)
    assert cycle.contains(date(2026, 12, 10))


def test_a_cutoff_pushes_a_late_purchase_to_the_next_cycle() -> None:
    """Issuers close the cycle a few days before they take the money."""
    cycle = israeli_billing_cycle(date(2026, 12, 9), charge_day=10, cutoff_days=2)
    assert cycle.charge_date == date(2027, 1, 10)
    assert cycle.end == date(2027, 1, 8)


def test_cycles_cross_the_year_boundary() -> None:
    cycle = israeli_billing_cycle(date(2026, 12, 20), charge_day=10)
    assert cycle.charge_date == date(2027, 1, 10)
    assert cycle.start == date(2026, 12, 11)


def test_a_charge_day_later_than_the_month_is_clamped() -> None:
    """Charge day 31 in February must not raise."""
    cycle = israeli_billing_cycle(date(2026, 2, 1), charge_day=31)
    assert cycle.charge_date == date(2026, 2, 28)


@pytest.mark.parametrize("charge_day", [2, 10, 15])
def test_consecutive_cycles_meet_without_gap_or_overlap(charge_day: int) -> None:
    """Every day of the year belongs to exactly one cycle. A gap would lose a
    transaction; an overlap would count it twice."""
    seen: dict[date, date] = {}
    for day in Period.of_year(2026).iter_days():
        cycle = israeli_billing_cycle(day, charge_day=charge_day)
        assert cycle.contains(day), f"{day} is not inside its own cycle"
        seen[day] = cycle.charge_date
    # Charge dates only ever move forward as purchase dates do.
    days = sorted(seen)
    assert all(seen[a] <= seen[b] for a, b in itertools.pairwise(days))


@pytest.mark.parametrize("charge_day", [0, 32, -1])
def test_an_impossible_charge_day_is_refused(charge_day: int) -> None:
    with pytest.raises(ValueError, match="charge_day"):
        israeli_billing_cycle(date(2026, 1, 1), charge_day=charge_day)


def test_a_negative_cutoff_is_refused() -> None:
    with pytest.raises(ValueError, match="cutoff"):
        israeli_billing_cycle(date(2026, 1, 1), charge_day=10, cutoff_days=-1)


# ---------------------------------------------------------------------------
# Periods
# ---------------------------------------------------------------------------


def test_month_period() -> None:
    period = Period.of_month(2026, 2)
    assert (period.start, period.end) == (date(2026, 2, 1), date(2026, 2, 28))
    assert period.days == 28
    assert str(period) == "February 2026"


def test_quarter_period() -> None:
    period = Period.of_quarter(2026, 4)
    assert (period.start, period.end) == (date(2026, 10, 1), date(2026, 12, 31))
    assert str(period) == "Q4 2026"


def test_year_period() -> None:
    period = Period.of_year(2026)
    assert (period.start, period.end) == (date(2026, 1, 1), date(2026, 12, 31))
    assert period.days == 365


def test_a_backwards_period_is_refused() -> None:
    with pytest.raises(ValueError, match="cannot end"):
        Period(date(2026, 12, 31), date(2026, 1, 1))


def test_containment_includes_both_ends() -> None:
    period = Period.of_month(2026, 2)
    assert period.contains(date(2026, 2, 1))
    assert period.contains(date(2026, 2, 28))
    assert not period.contains(date(2026, 3, 1))
    assert date(2026, 2, 15) in period


def test_containing_builds_the_right_period() -> None:
    assert Period.containing(date(2026, 5, 17)) == Period.of_month(2026, 5)
    assert Period.containing(date(2026, 5, 17), "quarter") == Period.of_quarter(2026, 2)
    assert Period.containing(date(2026, 5, 17), "year") == Period.of_year(2026)


def test_iter_months() -> None:
    months = list(Period.of_quarter(2026, 1).iter_months())
    assert months == [date(2026, 1, 1), date(2026, 2, 1), date(2026, 3, 1)]
    assert len(list(Period.of_year(2026).iter_months())) == 12


def test_iter_months_crosses_the_year_boundary() -> None:
    period = Period(date(2026, 11, 15), date(2027, 2, 3))
    assert list(period.iter_months()) == [
        date(2026, 11, 1),
        date(2026, 12, 1),
        date(2027, 1, 1),
        date(2027, 2, 1),
    ]


def test_last_months() -> None:
    period = Period.last_months(3, ending=date(2026, 3, 15))
    assert (period.start, period.end) == (date(2026, 1, 1), date(2026, 3, 31))
    assert len(list(period.iter_months())) == 3


def test_previous_period() -> None:
    assert Period.of_month(2026, 1).previous() == Period.of_month(2025, 12)
    assert Period.of_quarter(2026, 1).previous() == Period.of_quarter(2025, 4)
    assert Period.of_year(2026).previous() == Period.of_year(2025)


def test_same_period_last_year() -> None:
    assert Period.of_month(2026, 11).same_period_last_year() == Period.of_month(2025, 11)
    assert Period.of_quarter(2026, 3).same_period_last_year() == Period.of_quarter(2025, 3)


def test_iter_days_covers_the_period_exactly() -> None:
    period = Period.of_month(2026, 2)
    days = list(period.iter_days())
    assert len(days) == period.days == 28
    assert days[0] == period.start
    assert days[-1] == period.end
