"""Tests for sinking funds and goals (work package S29).

The build plan asks for four: each cadence, a mid-cycle start, a goal
already met, and a goal unreachable by its date.

**The acceptance criterion is the required contribution**, so the
figures are worked out on paper and written as literals. 2,400 a year
is 200 a month; 2,400 a year with only five months left is 480. The
second of those is the mid-cycle case and it needs no special code -
there are simply fewer months - which is the property worth having a
test for.

**Rounding up is asserted on a figure that does not divide.** 1,000
over three months is 333.34, not 333.33: saving the lower figure leaves
you an agora short on the day, and short is short. The test adds the
three contributions up and asserts they reach the target.

**"Unreachable" is only meaningful against a stated ceiling.** Any
target is reachable if you will find the money, so a goal with no
`most_per_month` is never unreachable, and the test says so beside the
one that is.
"""

from __future__ import annotations

from datetime import date

import pytest

from fintrack.core.goals import (
    AHEAD,
    BEHIND,
    DUE_NOW,
    MET,
    ON_TRACK,
    UNREACHABLE,
    Cadence,
    Goal,
    GoalError,
    SinkingFund,
    behind,
    commitments,
    due_before,
    months_left,
    per_month,
    total_monthly,
)
from fintrack.core.money import Money

M = Money.parse

TODAY = date(2026, 1, 1)


def a_fund(
    target: str = "2400",
    *,
    due: date = date(2026, 12, 31),
    cadence: Cadence = Cadence.ANNUAL,
    saved: str = "0",
    name: str = "Car test",
) -> SinkingFund:
    return SinkingFund(name=name, target=M(target), due=due, cadence=cadence, saved=M(saved))


def a_goal(
    target: str = "12000",
    *,
    by: date = date(2026, 12, 31),
    saved: str = "0",
    started: date | None = None,
    most: str | None = None,
    name: str = "New laptop",
) -> Goal:
    return Goal(
        name=name,
        target=M(target),
        by=by,
        saved=M(saved),
        started=started,
        most_per_month=M(most) if most is not None else None,
    )


# ---------------------------------------------------------------------------
# Counting the months
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("today", "due", "expected"),
    [
        # A bill due on the 1st: this month is no use, the money is
        # wanted before the month is out.
        (date(2026, 3, 10), date(2026, 6, 1), 3),
        # A bill due on the last day of its month: that month counts.
        (date(2026, 3, 10), date(2026, 6, 30), 4),
        (date(2026, 3, 10), date(2026, 3, 31), 1),
        (date(2026, 3, 10), date(2026, 3, 15), 0),
        (date(2026, 3, 10), date(2026, 4, 5), 1),
        (date(2026, 1, 1), date(2026, 12, 31), 12),
        # A date already past has no months left; it has a problem.
        (date(2026, 3, 10), date(2026, 1, 5), 0),
        (date(2026, 3, 10), date(2027, 3, 10), 12),
    ],
)
def test_how_many_months_there_are_to_save_in(today: date, due: date, expected: int) -> None:
    assert months_left(today, due) == expected


def test_the_month_count_crosses_a_year_without_noticing() -> None:
    assert months_left(date(2026, 11, 1), date(2027, 2, 1)) == 3


# ---------------------------------------------------------------------------
# Rounding
# ---------------------------------------------------------------------------


def test_a_contribution_rounds_up() -> None:
    """333.33 three times is 999.99, and being an agora short on the day
    the bill arrives is being short."""
    assert per_month(M("1000"), 3) == M("333.34")


def test_the_contributions_add_up_to_at_least_the_target() -> None:
    share = per_month(M("1000"), 3)
    assert share * 3 >= M("1000")


def test_a_contribution_that_divides_exactly_is_not_rounded_up() -> None:
    assert per_month(M("1200"), 3) == M("400")


def test_nothing_left_to_save_needs_no_contribution() -> None:
    assert per_month(M("0"), 3) == M("0")
    assert per_month(M("-50"), 3) == M("0")


def test_with_no_months_left_the_whole_amount_is_wanted() -> None:
    """Rather than dividing by nothing, or showing the full sum as
    though it were a monthly figure."""
    assert per_month(M("1000"), 0) == M("1000")


def test_a_negative_number_of_months_is_refused() -> None:
    with pytest.raises(GoalError, match="cannot be negative"):
        per_month(M("1000"), -1)


# ---------------------------------------------------------------------------
# Each cadence
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("cadence", "months"),
    [
        (Cadence.MONTHLY, 1),
        (Cadence.BIMONTHLY, 2),
        (Cadence.QUARTERLY, 3),
        (Cadence.SEMIANNUAL, 6),
        (Cadence.ANNUAL, 12),
    ],
)
def test_how_long_a_cadence_is(cadence: Cadence, months: int) -> None:
    assert cadence.months == months


@pytest.mark.parametrize(
    ("cadence", "due", "expected"),
    [
        # 2,400 a year from 1 January: twelve months, 200 each.
        (Cadence.ANNUAL, date(2026, 12, 31), "200"),
        # The same 2,400 every six months: six months to find it.
        (Cadence.SEMIANNUAL, date(2026, 6, 30), "400"),
        (Cadence.QUARTERLY, date(2026, 3, 31), "800"),
        (Cadence.BIMONTHLY, date(2026, 2, 28), "1200"),
        (Cadence.MONTHLY, date(2026, 1, 31), "2400"),
    ],
)
def test_the_contribution_for_each_cadence(cadence: Cadence, due: date, expected: str) -> None:
    fund = a_fund("2400", due=due, cadence=cadence)
    assert fund.contribution(TODAY) == M(expected)


def test_a_cadence_rolls_the_due_date_forward() -> None:
    fund = a_fund(due=date(2026, 3, 31), cadence=Cadence.QUARTERLY)
    assert fund.next_due(date(2026, 4, 1)) == date(2026, 6, 30)
    assert fund.next_due(date(2026, 7, 1)) == date(2026, 9, 30)


def test_a_due_date_years_in_the_past_still_names_a_future_one() -> None:
    fund = a_fund(due=date(2020, 5, 31), cadence=Cadence.ANNUAL)
    assert fund.next_due(date(2026, 1, 1)) == date(2026, 5, 31)


def test_the_next_date_is_strictly_after_the_day_given() -> None:
    fund = a_fund(due=date(2026, 3, 31), cadence=Cadence.QUARTERLY)
    assert fund.next_due(date(2026, 3, 31)) == date(2026, 6, 30)


def test_a_paid_fund_starts_again_empty() -> None:
    """Keeping the leftover would make the next cycle quietly cheaper
    than it is, which is how a fund drifts out of true."""
    fund = a_fund("2400", due=date(2026, 3, 31), cadence=Cadence.QUARTERLY, saved="2450")
    renewed = fund.renewed(date(2026, 4, 1))

    assert renewed.due == date(2026, 6, 30)
    assert renewed.saved == M("0")
    assert renewed.target == M("2400")
    assert fund.saved == M("2450"), "the original is left alone"


# ---------------------------------------------------------------------------
# A fund started mid-cycle
# ---------------------------------------------------------------------------


def test_a_fund_started_mid_cycle_asks_for_more_each_month() -> None:
    """The acceptance criterion. 2,400 a year started in August has
    five months to find it, not twelve - and that needs no special
    case, there are simply fewer months."""
    fund = a_fund("2400", due=date(2026, 12, 31), cadence=Cadence.ANNUAL)
    assert fund.contribution(date(2026, 1, 1)) == M("200")
    assert fund.contribution(date(2026, 8, 1)) == M("480")


def test_a_fund_started_in_its_last_month() -> None:
    fund = a_fund("2400", due=date(2026, 12, 31))
    assert fund.contribution(date(2026, 12, 1)) == M("2400")
    assert fund.state(date(2026, 12, 1)) == ON_TRACK


def test_a_fund_whose_months_have_run_out_says_the_money_is_wanted_now() -> None:
    fund = a_fund("2400", due=date(2026, 12, 15))
    assert fund.months_left(date(2026, 12, 1)) == 0
    assert fund.contribution(date(2026, 12, 1)) == M("2400")
    assert fund.state(date(2026, 12, 1)) == DUE_NOW
    assert "2,400.00 wanted now" in fund.sentence(date(2026, 12, 1))


def test_what_is_already_saved_reduces_the_contribution() -> None:
    fund = a_fund("2400", due=date(2026, 12, 31), saved="1200")
    assert fund.remaining == M("1200")
    assert fund.contribution(TODAY) == M("100")


def test_a_fully_funded_fund_asks_for_nothing() -> None:
    fund = a_fund("2400", saved="2400")
    assert fund.is_funded
    assert fund.remaining == M("0")
    assert fund.contribution(TODAY) == M("0")
    assert fund.state(TODAY) == MET
    assert "fully funded" in fund.sentence(TODAY)


def test_a_fund_holding_more_than_its_target_is_still_just_funded() -> None:
    fund = a_fund("2400", saved="3000")
    assert fund.remaining == M("0")
    assert fund.contribution(TODAY) == M("0")


def test_a_fund_needs_something_to_save_for() -> None:
    with pytest.raises(GoalError, match="something to save for"):
        a_fund("0")


def test_a_fund_cannot_hold_less_than_nothing() -> None:
    with pytest.raises(GoalError, match="less than nothing"):
        a_fund("2400", saved="-10")


def test_a_fund_says_what_it_wants_in_words() -> None:
    fund = a_fund("2400", due=date(2026, 12, 31))
    assert fund.sentence(TODAY).endswith("200.00 a month for 12 months")


# ---------------------------------------------------------------------------
# Several funds
# ---------------------------------------------------------------------------


def some_funds() -> list[SinkingFund]:
    return [
        a_fund("2400", due=date(2026, 12, 31), name="Car test"),
        a_fund("1200", due=date(2026, 6, 30), cadence=Cadence.SEMIANNUAL, name="Arnona"),
        a_fund("600", due=date(2026, 3, 31), cadence=Cadence.QUARTERLY, name="Insurance"),
    ]


def test_what_every_fund_wants_this_month() -> None:
    """200 + 200 + 200, added up on paper."""
    assert total_monthly(some_funds(), TODAY) == M("600")


def test_the_funds_due_soonest() -> None:
    soon = due_before(some_funds(), date(2026, 6, 30))
    assert [fund.name for fund in soon] == ["Insurance", "Arnona"]


def test_funds_and_goals_are_one_commitment_to_a_budget() -> None:
    goals = [a_goal("12000", by=date(2026, 12, 31))]
    assert commitments(some_funds(), goals, TODAY) == M("1600")


# ---------------------------------------------------------------------------
# Goals
# ---------------------------------------------------------------------------


def test_a_goal_says_what_it_needs_each_month() -> None:
    goal = a_goal("12000", by=date(2026, 12, 31))
    assert goal.contribution(TODAY) == M("1000")
    assert goal.state(TODAY) == ON_TRACK


def test_a_goal_already_met() -> None:
    goal = a_goal("12000", by=date(2026, 12, 31), saved="12000")
    assert goal.is_met
    assert goal.remaining == M("0")
    assert goal.contribution(TODAY) == M("0")
    assert goal.state(TODAY) == MET
    assert goal.sentence(TODAY) == "New laptop is met"


def test_a_goal_overshot_is_still_met() -> None:
    assert a_goal("12000", saved="15000").is_met


def test_a_goal_unreachable_by_its_date() -> None:
    """1,000 a month needed, 400 a month possible."""
    goal = a_goal("12000", by=date(2026, 12, 31), most="400")
    assert not goal.is_reachable(TODAY)
    assert goal.state(TODAY) == UNREACHABLE
    assert "more than planned" in goal.sentence(TODAY)


def test_a_goal_with_no_ceiling_is_never_unreachable() -> None:
    """Any target is reachable if you are prepared to find the money,
    so without a stated ceiling the question has not been asked."""
    goal = a_goal("1200000", by=date(2026, 12, 31))
    assert goal.is_reachable(TODAY)
    assert goal.state(TODAY) != UNREACHABLE


def test_a_met_goal_is_reachable_whatever_the_ceiling() -> None:
    assert a_goal("12000", saved="12000", most="1").is_reachable(TODAY)


def test_a_goal_just_within_its_ceiling() -> None:
    goal = a_goal("12000", by=date(2026, 12, 31), most="1000")
    assert goal.is_reachable(TODAY)


def test_a_goal_whose_date_has_arrived() -> None:
    goal = a_goal("12000", by=date(2026, 12, 15), saved="11000")
    assert goal.state(date(2026, 12, 1)) == DUE_NOW
    assert "1,000.00 short on the day" in goal.sentence(date(2026, 12, 1))


def test_a_goal_cannot_finish_before_it_starts() -> None:
    with pytest.raises(GoalError, match="before it starts"):
        Goal(name="x", target=M("100"), by=date(2026, 1, 1), started=date(2026, 2, 1))


def test_a_goal_needs_something_to_aim_at() -> None:
    with pytest.raises(GoalError, match="something to aim at"):
        a_goal("0")


# ---------------------------------------------------------------------------
# Ahead and behind
# ---------------------------------------------------------------------------

STARTED = date(2026, 1, 1)
BY = date(2027, 1, 1)
"""Twelve months, 12,000, so 1,000 a month on the straight line."""


@pytest.mark.parametrize(
    ("today", "expected"),
    [
        (date(2026, 1, 1), "0"),
        (date(2026, 2, 1), "1000"),
        (date(2026, 7, 1), "6000"),
        (date(2027, 1, 1), "12000"),
        (date(2027, 6, 1), "12000"),
        (date(2025, 12, 1), "0"),
    ],
)
def test_where_a_straight_line_would_have_you(today: date, expected: str) -> None:
    goal = a_goal("12000", by=BY, started=STARTED)
    assert goal.expected_by(today) == M(expected)


def test_a_goal_ahead_of_its_plan() -> None:
    goal = a_goal("12000", by=BY, started=STARTED, saved="7000")
    assert goal.state(date(2026, 7, 1)) == AHEAD
    assert "1,000.00 ahead" in goal.sentence(date(2026, 7, 1))


def test_a_goal_behind_its_plan() -> None:
    goal = a_goal("12000", by=BY, started=STARTED, saved="4000")
    assert goal.state(date(2026, 7, 1)) == BEHIND
    said = goal.sentence(date(2026, 7, 1))
    assert said.endswith("2,000.00 behind")
    assert "-" not in said, "behind is said in a word, not with a sign"


def test_a_goal_exactly_on_its_plan() -> None:
    goal = a_goal("12000", by=BY, started=STARTED, saved="6000")
    assert goal.state(date(2026, 7, 1)) == ON_TRACK


def test_without_a_start_date_a_goal_cannot_be_ahead_or_behind() -> None:
    """There is no straight line to compare against, so the goal reports
    what it needs and says nothing it cannot know."""
    goal = a_goal("12000", by=BY, saved="4000")
    assert goal.expected_by(date(2026, 7, 1)) == M("0")
    assert goal.state(date(2026, 7, 1)) == ON_TRACK


def test_a_goal_starting_and_finishing_in_one_month() -> None:
    goal = Goal(name="Deposit", target=M("500"), by=date(2026, 1, 31), started=date(2026, 1, 1))
    assert goal.expected_by(date(2026, 1, 20)) == M("500")


def test_the_goals_that_need_attention_come_first() -> None:
    goals = [
        a_goal("12000", by=BY, started=STARTED, saved="4000", name="Laptop"),
        a_goal("30000", by=BY, started=STARTED, saved="1000", name="Car"),
        a_goal("500", by=BY, started=STARTED, saved="500", name="Shoes"),
        a_goal("8000", by=BY, started=STARTED, saved="7000", name="Holiday"),
    ]
    assert [goal.name for goal in behind(goals, date(2026, 7, 1))] == ["Car", "Laptop"]
