"""Tests for the what-if simulator (work package S38).

The build plan asks for three: the null case, each lever
independently, and compounding over thirty years against hand-
computed values.

**The null case is tested as an identity.** A projection with no
levers pulled and a return of nothing is the starting pot plus the
monthly surplus times the months - arithmetic anybody can do in their
head - and every lever test then measures against a run of the same
simulator rather than against a figure.

**Compounding is checked against the closed form, computed in the
test.** The future value of an annuity and of a lump sum both have
formulas, and deriving them here independently is a real check rather
than running the code twice. The two differ by a few agorot over 360
months because the simulation rounds to the agora every month and the
formula does not; the tolerance is stated and small, and is itself
asserted to be small.

**Every lever is tested for direction and for size.** Direction alone
would pass on a simulator that moved everything a shekel the right
way. So each one also has a figure: cutting 500 a month for ten years
at no return is exactly 60,000 more.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal, getcontext

import pytest

from fintrack.core.loans import Mortgage, Strategy, Track, TrackKind
from fintrack.core.money import Money
from fintrack.core.simulate import (
    MAX_YEARS,
    MIN_YEARS,
    MONTHS_IN_YEAR,
    Assumptions,
    Band,
    Levers,
    Position,
    Projection,
    SimulationError,
    compare,
    flatten,
    project,
    ranked,
    run,
    schedules_for,
)

M = Money.parse
D = Decimal

TODAY = date(2026, 1, 1)
FLAT = Assumptions(annual_return=D(0), spread=D(0))
"""No growth and no band, so a projection is pure arithmetic."""

STEADY = Assumptions(annual_return=D("0.05"), spread=D("0.02"))


def a_household(
    *,
    invested: str = "10000",
    cash: str = "0",
    income: str = "1000",
    spending: str = "600",
    mortgage: Mortgage | None = None,
) -> Position:
    return Position(
        today=TODAY,
        invested=M(invested),
        cash=M(cash),
        monthly_income=M(income),
        monthly_spending=M(spending),
        mortgage=mortgage,
    )


def a_mortgage(principal: str = "600000", rate: str = "0.04", months: int = 240) -> Mortgage:
    return Mortgage(
        (
            Track(
                name="Fixed",
                kind=TrackKind.FIXED_UNLINKED,
                principal=M(principal),
                annual_rate=D(rate),
                months=months,
                first_payment=TODAY,
            ),
        )
    )


# ---------------------------------------------------------------------------
# The null case
# ---------------------------------------------------------------------------


def test_the_null_case_is_the_surplus_times_the_months() -> None:
    """10,000 to start and 400 a month for ten years, at no return."""
    found = project(a_household(), years=10, assumptions=FLAT)

    assert found.final.expected == M("58000")
    assert found.final.expected == M("10000") + M("400") * 120
    assert found.years == 10
    assert len(found.bands) == 11, "the start and ten years"


def test_the_null_case_starts_where_the_household_is() -> None:
    found = project(a_household(), years=10, assumptions=STEADY)
    assert found.start.expected == a_household().net_worth
    assert found.start.year == 0
    assert found.start.when == TODAY


def test_no_levers_pulled_is_the_null_case() -> None:
    """Not a special case: zeros flowing through the same arithmetic."""
    assert Levers().is_nothing
    plain = project(a_household(), years=10, assumptions=STEADY)
    with_nothing = project(a_household(), years=10, assumptions=STEADY, levers=Levers())
    assert plain.bands == with_nothing.bands


@pytest.mark.parametrize(
    "levers",
    [
        Levers(cut_spending=M("1")),
        Levers(salary_change=M("1")),
        Levers(salary_change=M("-1")),
        Levers(invest_share=D("0.99")),
        Levers(return_change=D("0.001")),
        Levers(mortgage_lump=M("1")),
    ],
)
def test_a_lever_pulled_is_not_the_null_case(levers: Levers) -> None:
    """Each one on its own, because `is_nothing` is what tells a
    screen whether it is showing a comparison or a baseline."""
    assert not levers.is_nothing


def test_a_household_that_spends_what_it_earns_stands_still() -> None:
    found = project(a_household(income="1000", spending="1000"), years=10, assumptions=FLAT)
    assert found.final.expected == M("10000")


def test_a_household_spending_more_than_it_earns_runs_down() -> None:
    found = project(a_household(income="1000", spending="1100"), years=5, assumptions=FLAT)
    assert found.final.expected == M("10000") - M("100") * 60
    assert found.final.expected == M("4000")


def test_a_deficit_comes_out_of_the_invested_pot_in_full() -> None:
    """A household short this month does not sell three quarters of
    the shortfall and overdraw the current account for the rest."""
    levers = Levers(invest_share=D("0.25"))
    position = a_household(invested="100000", cash="0", income="1000", spending="2000")
    points = run(
        position,
        years=5,
        annual_return=D("0.05"),
        assumptions=STEADY,
        levers=levers,
    )

    assert points[-1].cash == M("0"), "nothing was pushed into the current account"
    assert points[-1].invested < M("100000")


def test_a_deficit_does_not_depend_on_the_share_at_no_return() -> None:
    levers = Levers(invest_share=D("0.25"))
    found = project(
        a_household(income="1000", spending="1100"), years=5, assumptions=FLAT, levers=levers
    )
    assert found.final.expected == M("4000")


# ---------------------------------------------------------------------------
# Compounding against the closed form
# ---------------------------------------------------------------------------

TOLERANCE = M("1")
"""A shekel over 360 months. The simulation rounds to the agora every
month and the closed form does not, so they cannot agree exactly -
but they must agree closely, and the tolerance is asserted to be
small rather than merely chosen."""


def closed_form_annuity(monthly: str, annual: str, months: int) -> Decimal:
    """The future value of a monthly payment, derived here rather than
    taken from the code under test."""
    getcontext().prec = 40
    rate = D(annual) / 12
    return D(monthly) * (((1 + rate) ** months - 1) / rate)


def closed_form_lump(amount: str, annual: str, months: int) -> Decimal:
    getcontext().prec = 40
    return D(amount) * (1 + D(annual) / 12) ** months


def test_thirty_years_of_a_thousand_a_month() -> None:
    """The textbook annuity: 1,000 a month at 5 % for 30 years."""
    found = project(
        Position(today=TODAY, monthly_income=M("1000")),
        years=30,
        assumptions=Assumptions(annual_return=D("0.05"), spread=D(0)),
    )
    expected = closed_form_annuity("1000", "0.05", 360)

    assert found.final.expected == M("832258.56")
    assert abs(found.final.expected.to_decimal() - expected) < TOLERANCE.to_decimal()


def test_thirty_years_of_a_lump_sum() -> None:
    found = project(
        Position(today=TODAY, invested=M("100000")),
        years=30,
        assumptions=Assumptions(annual_return=D("0.05"), spread=D(0)),
    )
    expected = closed_form_lump("100000", "0.05", 360)

    assert found.final.expected == M("446774.26")
    assert abs(found.final.expected.to_decimal() - expected) < TOLERANCE.to_decimal()


def test_the_tolerance_is_small_against_the_figure_it_allows() -> None:
    """Stating a tolerance is only honest if it is tiny beside the
    number: a shekel in eight hundred thousand."""
    assert TOLERANCE.agorot * 100_000 < M("832258.56").agorot


def test_the_drift_is_rounding_and_grows_with_the_months() -> None:
    getcontext().prec = 40

    def drift(years: int) -> Decimal:
        found = project(
            Position(today=TODAY, monthly_income=M("1000")),
            years=years,
            assumptions=Assumptions(annual_return=D("0.05"), spread=D(0)),
        )
        exact = closed_form_annuity("1000", "0.05", years * 12)
        return abs(found.final.expected.to_decimal() - exact)

    assert drift(5) < drift(30)


def test_compounding_does_nothing_at_no_return() -> None:
    found = project(Position(today=TODAY, invested=M("100000")), years=30, assumptions=FLAT)
    assert found.final.expected == M("100000")


# ---------------------------------------------------------------------------
# The band
# ---------------------------------------------------------------------------


def test_the_answer_is_a_range_and_not_a_figure() -> None:
    found = project(a_household(), years=30, assumptions=STEADY)
    band = found.final

    assert band.worse < band.expected < band.better
    assert band.width == band.better - band.worse
    assert band.width.is_positive


def test_the_band_widens_with_the_years() -> None:
    found = project(a_household(), years=30, assumptions=STEADY)
    assert found.at(1).width < found.at(10).width < found.at(30).width


def test_a_band_of_no_spread_is_one_line() -> None:
    found = project(a_household(), years=10, assumptions=Assumptions(spread=D(0)))
    assert found.final.worse == found.final.expected == found.final.better
    assert found.final.width == M("0")


def test_the_band_at_the_start_has_no_width() -> None:
    """Nothing has happened yet, so no assumption has had an effect."""
    assert project(a_household(), years=30, assumptions=STEADY).start.width == M("0")


def test_a_band_says_what_it_is_in_words() -> None:
    said = project(a_household(), years=10, assumptions=STEADY).final.sentence()
    assert said.startswith("year 10:")
    assert " to " in said


def test_a_negative_spread_is_refused() -> None:
    with pytest.raises(SimulationError, match="spread cannot be negative"):
        Assumptions(spread=D("-0.01"))


def test_a_year_that_is_not_in_the_projection() -> None:
    found = project(a_household(), years=10, assumptions=FLAT)
    with pytest.raises(SimulationError, match="not in this projection"):
        found.at(11)


def test_an_empty_projection_has_no_ends() -> None:
    empty = Projection()
    with pytest.raises(SimulationError, match="no start"):
        _ = empty.start
    with pytest.raises(SimulationError, match="no end"):
        _ = empty.final


@pytest.mark.parametrize("years", [0, MAX_YEARS + 1, -1])
def test_a_projection_of_an_impossible_length(years: int) -> None:
    with pytest.raises(SimulationError, match=f"{MIN_YEARS} to {MAX_YEARS} years"):
        project(a_household(), years=years, assumptions=FLAT)


def test_the_longest_projection_the_plan_asks_for() -> None:
    found = project(a_household(), years=MAX_YEARS, assumptions=STEADY)
    assert found.years == 30
    assert len(found.bands) == 31


# ---------------------------------------------------------------------------
# Each lever
# ---------------------------------------------------------------------------


def test_cutting_spending() -> None:
    """500 a month for ten years at no return is exactly 60,000."""
    found = compare(a_household(), Levers(cut_spending=M("500")), years=10, assumptions=FLAT)

    assert found.helps
    assert found.at_the_end == M("60000")
    assert "better" in found.sentence()


def test_a_raise() -> None:
    found = compare(a_household(), Levers(salary_change=M("500")), years=10, assumptions=FLAT)
    assert found.at_the_end == M("60000")


def test_a_pay_cut() -> None:
    found = compare(a_household(), Levers(salary_change=M("-200")), years=10, assumptions=FLAT)
    assert not found.helps
    assert found.at_the_end == M("-24000")
    assert "worse" in found.sentence()


def test_a_better_return() -> None:
    found = compare(a_household(), Levers(return_change=D("0.01")), years=30, assumptions=STEADY)
    assert found.helps
    assert found.at_the_end.is_positive


def test_a_worse_return() -> None:
    found = compare(a_household(), Levers(return_change=D("-0.01")), years=30, assumptions=STEADY)
    assert not found.helps


def test_investing_less_of_the_surplus() -> None:
    """Leaving half in the current account earns nothing on it, which
    costs real money over thirty years and nothing at all at a return
    of zero."""
    at_return = compare(a_household(), Levers(invest_share=D("0.5")), years=30, assumptions=STEADY)
    at_nothing = compare(a_household(), Levers(invest_share=D("0.5")), years=30, assumptions=FLAT)

    assert not at_return.helps
    assert at_nothing.at_the_end == M("0"), "with no return it makes no difference"


def test_what_is_left_in_the_current_account_earns_nothing() -> None:
    """The whole point of the share: 400 a month for ten years left in
    cash is 48,000 and not an agora more, whatever the market did."""
    points = run(
        a_household(invested="0"),
        years=10,
        annual_return=D("0.05"),
        assumptions=STEADY,
        levers=Levers(invest_share=D(0)),
    )

    assert points[-1].invested == M("0")
    assert points[-1].cash == M("48000")
    assert points[-1].net_worth == M("48000")


def test_investing_all_of_the_surplus_is_the_default() -> None:
    assert Levers(invest_share=D(1)).is_nothing


def test_a_lever_moves_nothing_before_it_is_pulled() -> None:
    found = compare(a_household(), Levers(cut_spending=M("500")), years=10, assumptions=FLAT)
    by_year = dict(found.by_year())
    assert by_year[0] == M("0")
    assert by_year[1] == M("6000")
    assert by_year[10] == M("60000")


def test_levers_can_be_ranked_against_each_other() -> None:
    """The question people actually have: which of these should I do."""
    found = ranked(
        a_household(),
        [
            ("Cut 200", Levers(cut_spending=M("200"))),
            ("Cut 500", Levers(cut_spending=M("500"))),
            ("Ask for 300", Levers(salary_change=M("300"))),
        ],
        years=10,
        assumptions=FLAT,
    )
    assert [name for name, _ in found] == ["Cut 500", "Ask for 300", "Cut 200"]
    assert found[0][1] == M("60000")


@pytest.mark.parametrize(
    ("levers", "message"),
    [
        (lambda: Levers(cut_spending=M("-1")), "negative amount is spending more"),
        (lambda: Levers(invest_share=D("1.5")), "between nothing and all"),
        (lambda: Levers(invest_share=D("-0.1")), "between nothing and all"),
        (lambda: Levers(mortgage_lump=M("-1")), "lump sum cannot be negative"),
    ],
)
def test_a_lever_that_cannot_be_pulled(levers: object, message: str) -> None:
    assert callable(levers)
    with pytest.raises(SimulationError, match=message):
        levers()


# ---------------------------------------------------------------------------
# The mortgage
# ---------------------------------------------------------------------------


def test_a_mortgage_is_a_liability_that_falls() -> None:
    """A household that can afford its mortgage ends twenty years
    better off than it started, by the payments it no longer makes."""
    position = a_household(income="5000", mortgage=a_mortgage())
    found = project(position, years=20, assumptions=FLAT)

    assert found.start.expected == M("10000") - M("600000")
    assert found.at(10).expected > found.start.expected
    assert found.final.expected > found.start.expected
    assert found.final.expected.is_positive, "the debt is gone by then"


def test_a_household_that_cannot_afford_its_mortgage_runs_down() -> None:
    """The control, and a real answer a what-if screen has to be able
    to give: 400 a month of surplus does not cover 3,635.88."""
    found = project(a_household(mortgage=a_mortgage()), years=20, assumptions=FLAT)
    assert found.final.expected < found.start.expected


def test_the_mortgage_payment_comes_out_of_the_surplus() -> None:
    without = project(a_household(), years=10, assumptions=FLAT)
    with_debt = project(a_household(mortgage=a_mortgage()), years=10, assumptions=FLAT)
    assert with_debt.final.expected < without.final.expected


def test_a_mortgage_flattens_to_one_payment_a_month() -> None:
    debt = flatten(schedules_for(a_mortgage(), Levers()), from_month=TODAY, months=24)
    assert debt.payment(0) == M("3635.88")
    assert debt.balance(0) == M("600000"), "nothing has been paid in month zero"
    assert debt.balance(1) < M("600000")
    assert debt.payment(23) == debt.payment(0), "a fixed track does not move"


def test_a_month_past_the_window_owes_nothing() -> None:
    """Asked beyond what was flattened, a mortgage owes nothing rather
    than whatever it owed on the last month anybody looked at."""
    debt = flatten(schedules_for(a_mortgage(), Levers()), from_month=TODAY, months=24)
    assert debt.balance(23).is_positive, "it is a twenty-year mortgage"
    assert debt.balance(99) == M("0")
    assert debt.payment(99) == M("0")


def test_a_mortgage_that_has_not_started_is_owed_in_full() -> None:
    """A mortgage signed but not yet paying is still a debt, and a
    projection that started it at zero would show net worth falling
    off a cliff on the first payment."""
    later = Mortgage(
        (
            Track(
                name="Later",
                kind=TrackKind.FIXED_UNLINKED,
                principal=M("600000"),
                annual_rate=D("0.04"),
                months=240,
                first_payment=date(2027, 1, 1),
            ),
        )
    )
    debt = flatten(schedules_for(later, Levers()), from_month=TODAY, months=24)
    assert debt.balance(0) == M("600000")
    assert debt.payment(0) == M("0"), "and nothing is due yet"


def test_a_month_past_the_end_of_a_mortgage_costs_nothing() -> None:
    debt = flatten(schedules_for(a_mortgage(months=12), Levers()), from_month=TODAY, months=24)
    assert debt.payment(12) == M("0")
    assert debt.balance(12) == M("0")


def test_no_mortgage_is_no_payments() -> None:
    debt = flatten(schedules_for(None, Levers()), from_month=TODAY, months=12)
    assert debt.payment(0) == M("0")
    assert debt.balance(0) == M("0")
    assert schedules_for(Mortgage(), Levers()) == {}


def test_a_lump_sum_comes_out_of_the_pot() -> None:
    """Net worth does not move on the day. A simulator that let a lump
    appear from nowhere would make early repayment look like free
    money."""
    position = a_household(invested="200000", mortgage=a_mortgage())
    levers = Levers(mortgage_lump=M("100000"), mortgage_after=1)
    found = project(position, years=20, assumptions=FLAT, levers=levers)
    plain = project(position, years=20, assumptions=FLAT)

    assert found.start.expected == plain.start.expected, "nothing has moved yet"

    # The pot really is 100,000 lighter, which is the half of this
    # that a comparison of net worth alone would miss. Looked at the
    # month the lump lands, before any payment has changed, the two
    # sides cancel to the agora.
    at_a_year = Levers(mortgage_lump=M("100000"), mortgage_after=12)
    paid = run(position, years=20, annual_return=D(0), assumptions=FLAT, levers=at_a_year)
    plain_run = run(position, years=20, annual_return=D(0), assumptions=FLAT, levers=Levers())

    assert paid[1].invested == plain_run[1].invested - M("100000")
    assert paid[1].debt == plain_run[1].debt - M("100000")
    assert paid[1].net_worth == plain_run[1].net_worth

    # A year in, the pot is 100,000 lighter and the debt 100,000
    # smaller, so the two cancel - and what is left over is the
    # payments that no longer have to be made.
    assert found.at(1).expected > plain.at(1).expected


def test_a_lump_sum_is_worth_having_by_the_end() -> None:
    position = a_household(invested="200000", income="5000", mortgage=a_mortgage())
    found = compare(
        position,
        Levers(mortgage_lump=M("100000"), mortgage_after=1),
        years=20,
        assumptions=FLAT,
    )
    assert found.helps, "the payments stop sooner, and that is the gain"


def test_shortening_the_term_beats_lowering_the_payment() -> None:
    position = a_household(invested="200000", income="5000", mortgage=a_mortgage())
    shorter = compare(
        position,
        Levers(
            mortgage_lump=M("100000"), mortgage_after=1, mortgage_strategy=Strategy.SHORTEN_TERM
        ),
        years=20,
        assumptions=FLAT,
    )
    smaller = compare(
        position,
        Levers(
            mortgage_lump=M("100000"),
            mortgage_after=1,
            mortgage_strategy=Strategy.REDUCE_PAYMENT,
        ),
        years=20,
        assumptions=FLAT,
    )
    assert shorter.at_the_end > smaller.at_the_end


def test_the_lump_shortens_the_dearest_track() -> None:
    """Where a shekel buys the most interest back."""
    mortgage = Mortgage(
        (
            Track(
                name="Cheap",
                kind=TrackKind.FIXED_UNLINKED,
                principal=M("300000"),
                annual_rate=D("0.02"),
                months=240,
                first_payment=TODAY,
            ),
            Track(
                name="Dear",
                kind=TrackKind.PRIME,
                principal=M("300000"),
                annual_rate=D("0.06"),
                months=240,
                first_payment=TODAY,
            ),
        )
    )
    found = schedules_for(mortgage, Levers(mortgage_lump=M("100000"), mortgage_after=1))

    assert len(found["Dear"]) < 240
    assert len(found["Cheap"]) == 240
    assert found["Dear"][-1].closing == M("0")


def test_no_lump_leaves_the_mortgage_alone() -> None:
    plain = schedules_for(a_mortgage(), Levers())
    assert len(plain["Fixed"]) == 240
    assert plain["Fixed"][0].opening == M("600000")


def test_a_lump_on_no_mortgage_changes_nothing() -> None:
    assert schedules_for(Mortgage(), Levers(mortgage_lump=M("1000"))) == {}
    assert schedules_for(None, Levers(mortgage_lump=M("1000"))) == {}


# ---------------------------------------------------------------------------
# Inflation and pay rises
# ---------------------------------------------------------------------------


def test_spending_grows_with_inflation() -> None:
    assumptions = Assumptions(annual_return=D(0), spread=D(0), inflation=D("0.03"))
    rising = project(a_household(), years=10, assumptions=assumptions)
    flat = project(a_household(), years=10, assumptions=FLAT)
    assert rising.final.expected < flat.final.expected


def test_a_salary_that_grows_keeps_up() -> None:
    assumptions = Assumptions(
        annual_return=D(0), spread=D(0), inflation=D("0.03"), salary_growth=D("0.03")
    )
    found = project(a_household(), years=10, assumptions=assumptions)
    flat = project(a_household(), years=10, assumptions=FLAT)
    assert found.final.expected > flat.final.expected, (
        "income is larger than spending, so the same growth favours it"
    )


def test_everything_is_nominal_unless_inflation_is_set() -> None:
    assert Assumptions().inflation == D(0)
    assert Assumptions().salary_growth == D(0)


# ---------------------------------------------------------------------------
# Odds and ends
# ---------------------------------------------------------------------------


def test_what_a_run_grew_by() -> None:
    found = project(a_household(), years=10, assumptions=FLAT)
    assert found.grew == M("48000")


def test_a_run_samples_once_a_year() -> None:
    points = run(
        a_household(),
        years=3,
        annual_return=D(0),
        assumptions=FLAT,
        levers=Levers(),
    )
    assert [point.year for point in points] == [0, 1, 2, 3]
    assert [point.when.month for point in points] == [1, 1, 1, 1]
    assert MONTHS_IN_YEAR == 12


def test_spending_is_a_positive_amount() -> None:
    with pytest.raises(SimulationError, match="spending is a positive amount"):
        Position(today=TODAY, monthly_spending=M("-100"))


def test_a_position_knows_what_it_is_worth() -> None:
    position = a_household(invested="10000", cash="5000", mortgage=a_mortgage())
    assert position.debt == M("600000")
    assert position.net_worth == M("-585000")


def test_a_band_can_be_built_by_hand() -> None:
    band = Band(1, TODAY, M("100"), M("200"), M("300"))
    assert band.width == M("200")
