"""Sinking funds and savings goals: money set aside for a known date.

A sinking fund is for a bill you know is coming and that does not come
monthly - the car test, the annual insurance, the arnona instalment. A
savings goal is for something you have chosen rather than something the
world is sending you. The arithmetic is nearly the same and the
question is not: a fund asks "how much a month do I have to put aside",
a goal asks "am I going to make it".

**Rounding goes up, always.** Dividing 1,000 by three and saving 333.33
a month leaves you an agora short on the day the bill arrives, and
being an agora short is being short. `per_month` rounds up, so the
final contribution is the small one.

**Counting the months is the whole of the hard part**, and it is
counted one way everywhere: a month counts if it *ends* on or before
the day the money is needed. A bill due on the 1st of June can be saved
for in March, April and May - June is no use, the money is wanted
before the month is out. A bill due on the 30th of June can be saved
for in June as well. That rule is what makes a fund started mid-cycle
work without a special case: there are simply fewer months left, so
each one is bigger.

**A fund that has run out of months says so rather than dividing by
nothing.** The remaining amount is wanted now, and the state says
`DUE_NOW`, because an interface that showed "∞ per month" or quietly
showed the full amount as though it were a monthly figure would be
lying in a way that costs real money.

**"Unreachable" means something specific.** A goal can carry the most
you are willing to put aside each month, and it is unreachable when the
sum it needs is more than that. Without that number there is no honest
way to call a goal impossible - any target is reachable if you are
prepared to find the money.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum
from typing import Final

from fintrack.core.dates import add_months, month_end
from fintrack.core.money import Money


class Cadence(StrEnum):
    """How often the bill a fund is for comes round."""

    MONTHLY = "monthly"
    BIMONTHLY = "bimonthly"
    QUARTERLY = "quarterly"
    SEMIANNUAL = "semiannual"
    ANNUAL = "annual"

    @property
    def months(self) -> int:
        return CADENCE_MONTHS[self]


CADENCE_MONTHS: Final[dict[Cadence, int]] = {
    Cadence.MONTHLY: 1,
    Cadence.BIMONTHLY: 2,
    Cadence.QUARTERLY: 3,
    Cadence.SEMIANNUAL: 6,
    Cadence.ANNUAL: 12,
}

ON_TRACK: Final = "on track"
AHEAD: Final = "ahead"
BEHIND: Final = "behind"
MET: Final = "met"
DUE_NOW: Final = "due now"
UNREACHABLE: Final = "unreachable"


class GoalError(ValueError):
    """A fund or goal that cannot be read as given."""


# ---------------------------------------------------------------------------
# Counting the months
# ---------------------------------------------------------------------------


def months_left(today: date, due: date) -> int:
    """How many whole months there are to save in before `due`.

    A month counts if it ends on or before the day the money is wanted.
    So a bill due on 1 June can be saved for in March, April and May,
    and one due on 30 June in June too - the difference being whether
    the month is over before the bill arrives.

    Never negative: a date in the past has no months left, it has a
    problem.
    """
    whole = (due.year - today.year) * 12 + (due.month - today.month)
    if due == month_end(due):
        whole += 1
    return max(0, whole)


def per_month(remaining: Money, months: int) -> Money:
    """What to put aside each month, rounded up.

    Rounded up because the alternative leaves you short on the day, and
    an agora short is short. The last contribution is the small one.
    """
    if months < 0:
        raise GoalError("a number of months cannot be negative")
    if months == 0:
        return remaining
    if not remaining.is_positive:
        return Money.zero()
    return Money.from_agorot(-(-remaining.agorot // months))


# ---------------------------------------------------------------------------
# A sinking fund
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SinkingFund:
    """Money put by each month for a bill that does not come monthly."""

    name: str
    target: Money
    """What the bill will be."""

    due: date
    """When the next one lands."""

    cadence: Cadence = Cadence.ANNUAL
    saved: Money = field(default_factory=Money.zero)
    category_id: int | None = None

    def __post_init__(self) -> None:
        if not self.target.is_positive:
            raise GoalError(f"{self.name}: a sinking fund needs something to save for")
        if self.saved.is_negative:
            raise GoalError(f"{self.name}: a fund cannot hold less than nothing")

    @property
    def remaining(self) -> Money:
        left = self.target - self.saved
        return left if left.is_positive else Money.zero()

    @property
    def is_funded(self) -> bool:
        return not self.remaining.is_positive

    def months_left(self, today: date) -> int:
        return months_left(today, self.due)

    def contribution(self, today: date) -> Money:
        """This month's share of what is still to find."""
        return per_month(self.remaining, self.months_left(today))

    def state(self, today: date) -> str:
        if self.is_funded:
            return MET
        return DUE_NOW if self.months_left(today) == 0 else ON_TRACK

    def next_due(self, after: date) -> date:
        """When this bill comes round again.

        Rolls forward by whole cadences from the stated due date, so a
        fund set up years ago still names the next real date rather than
        one in the past.
        """
        when = self.due
        steps = 0
        while when <= after:
            steps += 1
            if steps > MAX_ROLLS:
                raise GoalError(f"{self.name}: cannot find a due date after {after}")
            when = add_months(self.due, self.cadence.months * steps)
        return when

    def renewed(self, after: date) -> SinkingFund:
        """The same fund pointed at its next occurrence, emptied.

        What a sinking fund does the day the bill is paid: the money
        goes, the date moves on, and the saving starts again. Keeping
        the leftover would make the next cycle quietly cheaper than it
        is, which is how a fund drifts out of true.
        """
        return SinkingFund(
            name=self.name,
            target=self.target,
            due=self.next_due(after),
            cadence=self.cadence,
            saved=Money.zero(),
            category_id=self.category_id,
        )

    def sentence(self, today: date) -> str:
        if self.is_funded:
            return f"{self.name} is fully funded"
        months = self.months_left(today)
        if months == 0:
            return f"{self.name}: {self.remaining.format()} wanted now"
        return f"{self.name}: {self.contribution(today).format()} a month for {months} months"


MAX_ROLLS: Final = 1200
"""A hundred years of monthly cadences. A limit rather than a `while
True`, because a bug in the cadence table should raise rather than
hang."""


def total_monthly(funds: Iterable[SinkingFund], today: date) -> Money:
    """What every fund together wants this month.

    The figure a budget screen needs: the sinking funds are a line in
    the month's spending like any other, and one that is easy to leave
    out until the bills arrive together.
    """
    return sum((fund.contribution(today) for fund in funds), Money.zero())


def due_before(funds: Iterable[SinkingFund], when: date) -> list[SinkingFund]:
    """The funds whose bills land on or before a date, soonest first."""
    return sorted(
        (fund for fund in funds if fund.due <= when), key=lambda fund: (fund.due, fund.name)
    )


# ---------------------------------------------------------------------------
# A savings goal
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Goal:
    """Something you have decided to save for, by a date you have chosen."""

    name: str
    target: Money
    by: date
    saved: Money = field(default_factory=Money.zero)
    started: date | None = None
    """When saving began. Without it there is no straight line to be
    ahead or behind of, and the goal can only report what it needs."""

    most_per_month: Money | None = None
    """The most you are willing to put aside. Without it no target is
    unreachable - any sum is reachable if you will find the money."""

    def __post_init__(self) -> None:
        if not self.target.is_positive:
            raise GoalError(f"{self.name}: a goal needs something to aim at")
        if self.started is not None and self.started > self.by:
            raise GoalError(f"{self.name}: a goal cannot finish before it starts")

    @property
    def remaining(self) -> Money:
        left = self.target - self.saved
        return left if left.is_positive else Money.zero()

    @property
    def is_met(self) -> bool:
        return self.saved >= self.target

    def months_left(self, today: date) -> int:
        return months_left(today, self.by)

    def contribution(self, today: date) -> Money:
        return per_month(self.remaining, self.months_left(today))

    def is_reachable(self, today: date) -> bool:
        """Whether the goal can be made at the rate you are prepared to save.

        True when no ceiling has been set, because then the question has
        not been asked. A met goal is reachable whatever the ceiling.
        """
        # No `is_met` short-cut: a met goal needs nothing a month, and
        # nothing is within any ceiling, so the check was
        # indistinguishable from no check.
        if self.most_per_month is None:
            return True
        return self.contribution(today) <= self.most_per_month

    def expected_by(self, today: date) -> Money:
        """Where a straight line from the start would have you by now.

        Measured in months rather than days, because that is how the
        money goes in. Before the start it is nothing; at or past the
        date it is the whole target.
        """
        if self.started is None:
            return Money.zero()
        if today <= self.started:
            return Money.zero()
        total = _months_between(self.started, self.by)
        if total <= 0:
            return self.target
        gone = min(total, _months_between(self.started, today))
        return Money.from_agorot(self.target.agorot * gone // total)

    def state(self, today: date) -> str:
        if self.is_met:
            return MET
        if not self.is_reachable(today):
            return UNREACHABLE
        if self.months_left(today) == 0:
            return DUE_NOW
        if self.started is None:
            return ON_TRACK
        expected = self.expected_by(today)
        if self.saved > expected:
            return AHEAD
        return BEHIND if self.saved < expected else ON_TRACK

    def sentence(self, today: date) -> str:
        state = self.state(today)
        if state == MET:
            return f"{self.name} is met"
        if state == UNREACHABLE:
            return (
                f"{self.name} needs {self.contribution(today).format()} a month, more than planned"
            )
        if state == DUE_NOW:
            return f"{self.name}: {self.remaining.format()} short on the day"
        if state == ON_TRACK:
            return f"{self.name}: {self.contribution(today).format()} a month"
        drift = abs(self.saved - self.expected_by(today))
        return f"{self.name}: {drift.format()} {state}"


def _months_between(start: date, end: date) -> int:
    return (end.year - start.year) * 12 + (end.month - start.month)


def behind(goals: Iterable[Goal], today: date) -> list[Goal]:
    """The goals that need attention, furthest behind first."""
    wanting = [goal for goal in goals if goal.state(today) in {BEHIND, UNREACHABLE, DUE_NOW}]
    return sorted(wanting, key=lambda goal: (-goal.remaining.agorot, goal.name))


def commitments(funds: Sequence[SinkingFund], goals: Sequence[Goal], today: date) -> Money:
    """Everything this month has promised to savings.

    Funds and goals together, because to a budget they are the same
    thing: money that has to come out before anything else is spent.
    """
    return total_monthly(funds, today) + sum(
        (goal.contribution(today) for goal in goals), Money.zero()
    )


__all__ = [
    "AHEAD",
    "BEHIND",
    "CADENCE_MONTHS",
    "DUE_NOW",
    "MAX_ROLLS",
    "MET",
    "ON_TRACK",
    "UNREACHABLE",
    "Cadence",
    "Goal",
    "GoalError",
    "SinkingFund",
    "behind",
    "commitments",
    "due_before",
    "months_left",
    "per_month",
    "total_monthly",
]
