"""Tests for recurring detection (work package S30).

The build plan asks for five: each cadence, date drift, a price rise, a
cancelled subscription, and a coincidental repeat that must not be
classified as recurring.

**The acceptance criterion gets its own section.** A bi-monthly
electricity bill must come out bi-monthly and not as a monthly one that
keeps being missed, and the test asserts both halves: the cadence is
bi-monthly *and* nothing is reported as missing. Counting in days would
pass the first and fail the second.

**Drift is tested where day arithmetic breaks.** A bill taken on the
31st lands on 28 February, which is 28 days and one month; the same
series then goes to 31 March, which is 31 days. Both are one step, and
neither is drift, because the day was clamped by the length of the
month rather than moved by anybody.

**The coincidental repeat is the test that protects the rest.** Three
supermarket trips a month apart keep a perfect rhythm, and only the
amounts say they are not a subscription. Both the rhythm passing and
the series being rejected are asserted, so the test cannot pass by the
rhythm check doing the work.
"""

from __future__ import annotations

from datetime import date

import pytest

from fintrack.core.goals import Cadence
from fintrack.core.models import Transaction
from fintrack.core.money import Money
from fintrack.core.recurring import (
    ACTIVE,
    DRIFT_DAYS,
    MIN_OCCURRENCES,
    NO_RHYTHM,
    OVERDUE,
    STOPPED,
    TOO_FEW,
    UNSTEADY,
    Level,
    RecurringError,
    Rise,
    cadence_of,
    charges_of,
    classify,
    day_drift,
    expected_dates,
    find_recurring,
    is_steady,
    levels_of,
    merchant_key,
    month_steps,
    same_price,
)

M = Money.parse

_COUNTER = {"n": 0}


def a_row(
    amount: str,
    on: date,
    *,
    shop: str = "NETFLIX",
    merchant: int | None = None,
    transfer: int | None = None,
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
        merchant_id=merchant,
        transfer_id=transfer,
    )


def a_series(
    amount: str,
    *,
    first: date = date(2026, 1, 10),
    cadence: Cadence = Cadence.MONTHLY,
    count: int = 4,
    shop: str = "NETFLIX",
) -> list[Transaction]:
    return [a_row(amount, when, shop=shop) for when in expected_dates(first, cadence, count)]


# ---------------------------------------------------------------------------
# Counting in months
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("earlier", "later", "steps"),
    [
        (date(2026, 1, 31), date(2026, 2, 28), 1),
        (date(2026, 1, 10), date(2026, 2, 10), 1),
        (date(2026, 1, 10), date(2026, 3, 10), 2),
        (date(2026, 11, 10), date(2027, 1, 10), 2),
        (date(2026, 1, 10), date(2027, 1, 10), 12),
    ],
)
def test_months_between_two_dates(earlier: date, later: date, steps: int) -> None:
    assert month_steps(earlier, later) == steps


@pytest.mark.parametrize(
    ("earlier", "later", "drift"),
    [
        # Clamped by February's length, not moved by anybody.
        (date(2026, 1, 31), date(2026, 2, 28), 0),
        (date(2026, 2, 28), date(2026, 3, 31), 3),
        (date(2026, 1, 10), date(2026, 2, 12), 2),
        (date(2026, 1, 10), date(2026, 2, 10), 0),
        (date(2026, 1, 10), date(2026, 2, 3), 7),
    ],
)
def test_how_far_the_day_of_the_month_moved(earlier: date, later: date, drift: int) -> None:
    assert day_drift(earlier, later) == drift


def test_a_cadence_is_named_by_its_length() -> None:
    assert cadence_of(1) is Cadence.MONTHLY
    assert cadence_of(2) is Cadence.BIMONTHLY
    assert cadence_of(12) is Cadence.ANNUAL
    assert cadence_of(5) is None


def test_expected_dates_step_by_the_cadence() -> None:
    assert expected_dates(date(2026, 1, 31), Cadence.MONTHLY, 3) == [
        date(2026, 1, 31),
        date(2026, 2, 28),
        date(2026, 3, 31),
    ]


def test_a_series_has_at_least_one_occurrence() -> None:
    with pytest.raises(RecurringError, match="at least one"):
        expected_dates(date(2026, 1, 1), Cadence.MONTHLY, 0)


# ---------------------------------------------------------------------------
# Each cadence
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "cadence",
    [
        Cadence.MONTHLY,
        Cadence.BIMONTHLY,
        Cadence.QUARTERLY,
        Cadence.SEMIANNUAL,
        Cadence.ANNUAL,
    ],
)
def test_every_cadence_is_recognised(cadence: Cadence) -> None:
    dates = expected_dates(date(2026, 1, 10), cadence, 4)
    assert classify(dates) is cadence


@pytest.mark.parametrize(
    "cadence",
    [Cadence.MONTHLY, Cadence.BIMONTHLY, Cadence.QUARTERLY, Cadence.ANNUAL],
)
def test_every_cadence_comes_out_of_a_full_sweep(cadence: Cadence) -> None:
    rows = a_series("-49.90", cadence=cadence, count=4)
    found = find_recurring(rows)
    assert len(found.series) == 1
    assert found.series[0].cadence is cadence


# ---------------------------------------------------------------------------
# The acceptance criterion
# ---------------------------------------------------------------------------


def test_a_bimonthly_bill_is_bimonthly_and_not_a_missed_monthly_one() -> None:
    """The mistake this package must not make. Counting in days would
    give gaps near 61, which a monthly detector reads as a monthly bill
    missing every other month."""
    rows = a_series("-312", first=date(2026, 1, 15), cadence=Cadence.BIMONTHLY, count=5)
    series = find_recurring(rows).series[0]

    assert series.cadence is Cadence.BIMONTHLY
    assert series.missed() == [], "nothing is missing from a bi-monthly bill"
    assert len(series.occurrences) == 5
    assert series.last_seen == date(2026, 9, 15)


def test_the_same_bill_read_as_monthly_would_have_missed_four() -> None:
    """The control for the claim above: were it classified monthly, the
    gaps really would look like four missing months."""
    rows = a_series("-312", first=date(2026, 1, 15), cadence=Cadence.BIMONTHLY, count=5)
    dates = [row.purchase_date for row in rows]
    assert classify(dates) is not Cadence.MONTHLY
    assert month_steps(dates[0], dates[-1]) == 8


# ---------------------------------------------------------------------------
# Drift
# ---------------------------------------------------------------------------


def test_a_direct_debit_that_wanders_a_few_days_is_still_monthly() -> None:
    rows = [
        a_row("-49.90", date(2026, 1, 10)),
        a_row("-49.90", date(2026, 2, 12)),
        a_row("-49.90", date(2026, 3, 9)),
        a_row("-49.90", date(2026, 4, 11)),
    ]
    assert find_recurring(rows).series[0].cadence is Cadence.MONTHLY


def test_a_bill_on_the_31st_survives_february() -> None:
    """28 days then 31 days, and both are one month. Day arithmetic
    makes every February evidence of irregularity."""
    rows = [
        a_row("-220", date(2026, 1, 31)),
        a_row("-220", date(2026, 2, 28)),
        a_row("-220", date(2026, 3, 31)),
        a_row("-220", date(2026, 4, 30)),
    ]
    series = find_recurring(rows).series[0]
    assert series.cadence is Cadence.MONTHLY
    assert series.missed() == []


def test_drift_beyond_the_tolerance_is_not_a_rhythm() -> None:
    rows = [
        a_row("-49.90", date(2026, 1, 10)),
        a_row("-49.90", date(2026, 2, 22)),
        a_row("-49.90", date(2026, 3, 9)),
    ]
    found = find_recurring(rows)
    assert not found.series
    assert found.rejected[0].reason == NO_RHYTHM


def test_drift_exactly_at_the_tolerance_is_allowed() -> None:
    rows = [
        a_row("-49.90", date(2026, 1, 10)),
        a_row("-49.90", date(2026, 2, 10 + DRIFT_DAYS)),
        a_row("-49.90", date(2026, 3, 10 + DRIFT_DAYS)),
    ]
    assert find_recurring(rows).series


def test_two_dates_keep_no_rhythm_however_neat_they_look() -> None:
    """Asserted on `classify` itself: the sweep has its own count check
    and would hide a missing one here."""
    assert classify([date(2026, 1, 10), date(2026, 2, 10)]) is None


def test_dates_are_put_in_order_before_being_read() -> None:
    """A caller is not obliged to hand them over sorted, and a rhythm
    read backwards is no rhythm at all."""
    shuffled = [date(2026, 3, 10), date(2026, 1, 10), date(2026, 2, 10)]
    assert classify(shuffled) is Cadence.MONTHLY


def test_one_odd_gap_and_it_is_not_a_series() -> None:
    """A charge that is sometimes monthly and sometimes not is a shop
    you visit, and forecasting it would be making things up."""
    rows = [
        a_row("-49.90", date(2026, 1, 10)),
        a_row("-49.90", date(2026, 2, 10)),
        a_row("-49.90", date(2026, 5, 10)),
    ]
    assert classify([row.purchase_date for row in rows]) is None


# ---------------------------------------------------------------------------
# Amounts
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("left", "right", "same"),
    [
        ("-100", "-100", True),
        ("-100", "-109", True),
        # A tenth of the *larger*, so 111 against 100 is 9.9% and 112
        # is 10.7%. Measuring against the smaller would move this line.
        ("-100", "-111", True),
        ("-100", "-112", False),
        # Exactly a tenth of the larger, which is the line itself.
        ("-99", "-110", True),
        ("-98.90", "-110", False),
        ("-100", "-91", True),
        ("-100", "-89", False),
        ("0", "0", True),
    ],
)
def test_when_two_charges_are_the_same_price(left: str, right: str, same: bool) -> None:
    assert same_price(M(left), M(right)) is same


def test_prices_group_into_levels() -> None:
    found = levels_of(
        [
            (date(2026, 1, 10), M("-29.90")),
            (date(2026, 2, 10), M("-29.90")),
            (date(2026, 3, 10), M("-34.90")),
            (date(2026, 4, 10), M("-34.90")),
        ]
    )
    assert [level.amount for level in found] == [M("-29.90"), M("-34.90")]
    assert [level.count for level in found] == [2, 2]
    assert found[1].since == date(2026, 3, 10)


def test_a_slow_creep_inside_the_tolerance_stays_one_level() -> None:
    found = levels_of(
        [
            (date(2026, 1, 10), M("-100")),
            (date(2026, 2, 10), M("-105")),
            (date(2026, 3, 10), M("-109")),
        ]
    )
    assert len(found) == 1


def test_a_creep_is_measured_from_the_charge_that_opened_the_level() -> None:
    """100, 109, 118. Each is within a tenth of the one before it, and
    118 is not within a tenth of the 100 the level opened at - which is
    the difference between a level and a ratchet."""
    found = levels_of(
        [
            (date(2026, 1, 10), M("-100")),
            (date(2026, 2, 10), M("-109")),
            (date(2026, 3, 10), M("-118")),
        ]
    )
    assert [level.amount for level in found] == [M("-100"), M("-118")]


@pytest.mark.parametrize(
    ("levels", "occurrences", "steady"),
    [(1, 3, True), (2, 3, True), (3, 3, False), (2, 4, True), (3, 4, False), (0, 0, False)],
)
def test_when_a_price_counts_as_a_price(levels: int, occurrences: int, steady: bool) -> None:
    made = [Level(M("-10"), date(2026, 1, 1), date(2026, 1, 1)) for _ in range(levels)]
    assert is_steady(made, occurrences) is steady


# ---------------------------------------------------------------------------
# A price rise
# ---------------------------------------------------------------------------


def a_risen_subscription() -> list[Transaction]:
    return [
        a_row("-29.90", date(2026, 1, 10)),
        a_row("-29.90", date(2026, 2, 10)),
        a_row("-34.90", date(2026, 3, 10)),
        a_row("-34.90", date(2026, 4, 10)),
    ]


def test_a_price_rise_is_reported() -> None:
    series = find_recurring(a_risen_subscription()).series[0]
    assert len(series.rises) == 1

    rise = series.rises[0]
    assert rise.was == M("-29.90")
    assert rise.now == M("-34.90")
    assert rise.by == M("5")
    assert rise.when == date(2026, 3, 10)
    assert "16% more" in rise.sentence


def test_each_rise_is_measured_from_the_price_before_it() -> None:
    """Not from the first price ever charged: 34.90 to 39.90 is the
    rise somebody was told about, and 29.90 to 39.90 is a different
    sentence about a different month."""
    rows = [
        a_row("-29.90", date(2026, 1, 10)),
        a_row("-29.90", date(2026, 2, 10)),
        a_row("-34.90", date(2026, 3, 10)),
        a_row("-34.90", date(2026, 4, 10)),
        a_row("-39.90", date(2026, 5, 10)),
        a_row("-39.90", date(2026, 6, 10)),
    ]
    rises = find_recurring(rows).series[0].rises
    assert [rise.was for rise in rises] == [M("-29.90"), M("-34.90")]
    assert [rise.now for rise in rises] == [M("-34.90"), M("-39.90")]


def test_a_price_that_never_moved_has_no_rises() -> None:
    assert find_recurring(a_series("-49.90")).series[0].rises == []


def test_a_price_falling_is_not_a_rise() -> None:
    rows = [
        a_row("-34.90", date(2026, 1, 10)),
        a_row("-34.90", date(2026, 2, 10)),
        a_row("-29.90", date(2026, 3, 10)),
        a_row("-29.90", date(2026, 4, 10)),
    ]
    assert find_recurring(rows).series[0].rises == []


def test_a_rise_percentage_rounds_down() -> None:
    """49.6 per cent must not read as a round fifty."""
    assert Rise(date(2026, 1, 1), M("-100"), M("-149.60")).percent == 49


def test_the_current_amount_is_the_latest_one() -> None:
    series = find_recurring(a_risen_subscription()).series[0]
    assert series.amount == M("-34.90")
    assert series.history == (M("-29.90"), M("-29.90"), M("-34.90"), M("-34.90"))


# ---------------------------------------------------------------------------
# A cancelled subscription
# ---------------------------------------------------------------------------


def test_a_subscription_still_running() -> None:
    rows = a_series("-49.90", first=date(2026, 1, 10), count=4)
    series = find_recurring(rows).series[0]
    assert series.state(date(2026, 4, 20)) == ACTIVE
    assert series.next_expected(date(2026, 4, 20)) == date(2026, 5, 10)


def test_a_subscription_one_cadence_late_is_overdue_not_gone() -> None:
    rows = a_series("-49.90", first=date(2026, 1, 10), count=4)
    series = find_recurring(rows).series[0]
    assert series.state(date(2026, 5, 20)) == OVERDUE


def test_a_subscription_two_cadences_late_has_stopped() -> None:
    rows = a_series("-49.90", first=date(2026, 1, 10), count=4)
    series = find_recurring(rows).series[0]
    assert series.state(date(2026, 7, 1)) == STOPPED
    assert "stopped after 2026-04-10" in series.sentence(date(2026, 7, 1))


def test_an_annual_subscription_is_not_cancelled_after_two_months() -> None:
    """The window is cadences, not months: an annual bill is quiet for
    eleven of them and has not gone anywhere."""
    rows = a_series("-600", first=date(2024, 3, 10), cadence=Cadence.ANNUAL, count=3)
    series = find_recurring(rows).series[0]
    assert series.state(date(2026, 8, 1)) == ACTIVE


def test_an_annual_subscription_falls_quiet_for_a_year_then_stops() -> None:
    """The window is cadences: an annual bill fifteen months late is
    late, and one two years late has gone."""
    rows = a_series("-600", first=date(2024, 3, 10), cadence=Cadence.ANNUAL, count=3)
    series = find_recurring(rows).series[0]
    assert series.last_seen == date(2026, 3, 10)
    assert series.state(date(2027, 6, 1)) == OVERDUE
    assert series.state(date(2028, 6, 1)) == STOPPED


def test_the_next_date_of_an_annual_series_is_a_year_on() -> None:
    rows = a_series("-600", first=date(2024, 3, 10), cadence=Cadence.ANNUAL, count=3)
    series = find_recurring(rows).series[0]
    assert series.next_expected(date(2026, 5, 1)) == date(2027, 3, 10)


def test_the_next_date_is_always_in_the_future() -> None:
    """A series that missed a month still names a date to come rather
    than one already gone."""
    rows = a_series("-49.90", first=date(2026, 1, 10), count=3)
    series = find_recurring(rows).series[0]
    assert series.next_expected(date(2026, 9, 1)) == date(2026, 9, 10)
    assert series.next_expected(date(2026, 9, 10)) == date(2026, 10, 10)


# ---------------------------------------------------------------------------
# A coincidental repeat
# ---------------------------------------------------------------------------


def test_two_charges_a_month_apart_are_a_coincidence() -> None:
    rows = [a_row("-49.90", date(2026, 1, 10)), a_row("-49.90", date(2026, 2, 10))]
    found = find_recurring(rows)
    assert not found.series
    assert found.rejected[0].reason == TOO_FEW
    assert found.rejected[0].count == 2
    assert MIN_OCCURRENCES == 3


def test_three_supermarket_trips_a_month_apart_are_not_a_subscription() -> None:
    """The rhythm is perfect and the amounts are the only thing that
    says otherwise, so both halves are asserted - the test must not
    pass by the rhythm check doing the work."""
    rows = [
        a_row("-620", date(2026, 1, 3), shop="SHUFERSAL"),
        a_row("-1240", date(2026, 2, 1), shop="SHUFERSAL"),
        a_row("-310", date(2026, 3, 6), shop="SHUFERSAL"),
    ]
    assert classify([row.purchase_date for row in rows]) is Cadence.MONTHLY

    found = find_recurring(rows)
    assert not found.series
    assert found.rejected[0].reason == UNSTEADY


def test_a_rejection_says_what_it_rejected() -> None:
    """ "Why is my Netflix not showing up" is a question this module
    will be asked, and a detector that can only say yes is hard to
    argue with."""
    rows = [a_row("-49.90", date(2026, 1, 10))]
    rejected = find_recurring(rows).rejected[0]
    assert rejected.display == "Netflix"
    assert len(rejected.occurrences) == 1


def test_a_standing_order_between_your_own_accounts_is_not_a_charge() -> None:
    """It keeps a perfect rhythm and is not money leaving the household."""
    rows = [
        a_row("-5000", when, transfer=7)
        for when in expected_dates(date(2026, 1, 1), Cadence.MONTHLY, 4)
    ]
    assert find_recurring(rows).series == ()


def test_income_is_not_a_recurring_charge() -> None:
    rows = [
        a_row("18000", when, shop="EMPLOYER")
        for when in expected_dates(date(2026, 1, 1), Cadence.MONTHLY, 4)
    ]
    assert find_recurring(rows).series == ()


# ---------------------------------------------------------------------------
# Missed occurrences
# ---------------------------------------------------------------------------


def test_a_missing_month_is_reported_not_invented() -> None:
    rows = [
        a_row("-220", date(2026, 1, 10)),
        a_row("-220", date(2026, 2, 10)),
        a_row("-220", date(2026, 4, 10)),
        a_row("-220", date(2026, 5, 10)),
    ]
    found = find_recurring(rows)
    assert not found.series, "a gap breaks the rhythm, so nothing is claimed"
    assert found.rejected[0].reason == NO_RHYTHM


def test_a_series_with_no_gaps_has_nothing_missing() -> None:
    assert find_recurring(a_series("-49.90", count=5)).series[0].missed() == []


def test_a_missed_date_inside_a_drifting_series_is_still_matched() -> None:
    rows = [
        a_row("-220", date(2026, 1, 10)),
        a_row("-220", date(2026, 2, 13)),
        a_row("-220", date(2026, 3, 8)),
    ]
    assert find_recurring(rows).series[0].missed() == []


# ---------------------------------------------------------------------------
# Grouping and reporting
# ---------------------------------------------------------------------------


def test_two_spellings_of_one_provider_are_one_series() -> None:
    rows = [
        a_row("-49.90", date(2026, 1, 10), shop="NETFLIX.COM  1234"),
        a_row("-49.90", date(2026, 2, 10), shop="netflix.com 1234"),
        a_row("-49.90", date(2026, 3, 10), shop="NETFLIX.COM 1234"),
    ]
    assert len(find_recurring(rows).series) == 1


def test_a_resolved_merchant_beats_the_text() -> None:
    rows = [
        a_row("-49.90", date(2026, 1, 10), shop="NETFLIX", merchant=7),
        a_row("-49.90", date(2026, 2, 10), shop="NFLX DIGITAL", merchant=7),
        a_row("-49.90", date(2026, 3, 10), shop="N.E.T.F.L.I.X", merchant=7),
    ]
    assert len(find_recurring(rows).series) == 1
    assert merchant_key(rows[0]) == "#7"


def test_charges_are_grouped_oldest_first() -> None:
    rows = [
        a_row("-10", date(2026, 3, 1)),
        a_row("-10", date(2026, 1, 1)),
        a_row("-10", date(2026, 2, 1)),
    ]
    grouped = charges_of(rows)
    dates = [row.purchase_date for row in next(iter(grouped.values()))]
    assert dates == sorted(dates)


@pytest.mark.parametrize(
    ("cadence", "monthly"),
    [
        (Cadence.MONTHLY, "600"),
        (Cadence.BIMONTHLY, "300"),
        (Cadence.QUARTERLY, "200"),
        (Cadence.ANNUAL, "50"),
    ],
)
def test_what_a_series_costs_a_month(cadence: Cadence, monthly: str) -> None:
    series = find_recurring(a_series("-600", cadence=cadence)).series[0]
    assert series.monthly_equivalent == M(monthly)


def test_a_monthly_equivalent_rounds_up() -> None:
    series = find_recurring(a_series("-100", cadence=Cadence.QUARTERLY)).series[0]
    assert series.monthly_equivalent == M("33.34")


def test_the_dearest_series_comes_first() -> None:
    rows = [
        *a_series("-49.90", shop="NETFLIX"),
        *a_series("-220", shop="BEZEQ"),
        *a_series("-15", shop="SPOTIFY"),
    ]
    found = find_recurring(rows)
    assert [item.display for item in found.series] == ["Bezeq", "Netflix", "Spotify"]
    assert found.monthly_total() == M("284.90")


def test_a_series_can_be_looked_up_by_its_key() -> None:
    found = find_recurring(a_series("-49.90"))
    assert found.by_key(found.series[0].key).display == "Netflix"
    with pytest.raises(RecurringError, match="no series"):
        found.by_key("nothing")


def test_a_series_says_what_it_is_in_words() -> None:
    series = find_recurring(a_series("-49.90", first=date(2026, 1, 10), count=4)).series[0]
    said = series.sentence(date(2026, 4, 20))
    assert "49.90" in said
    assert "monthly" in said
    assert "2026-05-10" in said
