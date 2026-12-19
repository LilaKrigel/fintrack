"""Where this ends up, if nothing changes - and if one thing does.

A projection thirty years out is not a prediction and should never be
shown as one. The return is a guess, the salary is a guess, and the
only honest output is a band: what happens if the market does better
than assumed, what happens if it does worse, and the line between
them. **Every result here is a range**, and the single-figure
convenience that a screen will eventually want is a property of the
range rather than a second calculation that could differ from it.

**The null case has to reproduce the current trajectory exactly.**
Every lever defaults to doing nothing, and a simulation with no levers
pulled is the same arithmetic with the same inputs - not a special
case, just zeros flowing through. That is the acceptance criterion and
it is what makes every other answer readable: a lever is worth what it
changes.

**A lump sum comes from somewhere.** Paying 100,000 off the mortgage
takes 100,000 out of the invested pot, so net worth does not move on
the day - what moves is every month after it, because the payment is
smaller. A simulator that let a lump appear from nowhere would make
early repayment look like free money.

**The spending and the saving are one number seen twice.** You cannot
save more without either earning more or spending less, so there is no
"save more" lever that does not take from something. What there *is*
is a lever for how much of the surplus is invested rather than left in
the current account, which is a real choice with a real effect.

**Everything is nominal unless inflation is set.** A thirty-year
figure in today's shekels and one in 2056 shekels are very different
numbers, and the assumption is a parameter rather than a silent zero
so that a caller has to decide.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, localcontext
from typing import Final

from fintrack.core.dates import add_months
from fintrack.core.loans import (
    Mortgage,
    Payment,
    Strategy,
    payment_in,
    repay_early,
    schedule,
)
from fintrack.core.money import Money

PRECISION: Final = 40
MONTHS_IN_YEAR: Final = 12
MAX_YEARS: Final = 30
"""The plan's upper bound, and far enough out that the band is wider
than the line is long."""

MIN_YEARS: Final = 1

WORSE: Final = "worse"
EXPECTED: Final = "expected"
BETTER: Final = "better"


class SimulationError(ValueError):
    """A simulation that cannot be run as asked."""


# ---------------------------------------------------------------------------
# What is assumed, and what is changed
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Assumptions:
    """The guesses, stated rather than buried."""

    annual_return: Decimal = Decimal("0.05")
    spread: Decimal = Decimal("0.02")
    """How far either side of the return the band runs. The band is
    the output; the middle line is only its centre."""

    inflation: Decimal = Decimal(0)
    """Applied to spending each year. Zero by default, which makes the
    projection nominal - a caller has to decide, because a figure in
    today's shekels and one in 2056 shekels are different numbers."""

    salary_growth: Decimal = Decimal(0)

    def __post_init__(self) -> None:
        if self.spread < 0:
            raise SimulationError("a spread cannot be negative")

    @property
    def worst(self) -> Decimal:
        return self.annual_return - self.spread

    @property
    def best(self) -> Decimal:
        return self.annual_return + self.spread


@dataclass(frozen=True, slots=True)
class Levers:
    """The five things a person can ask "what if" about."""

    cut_spending: Money = field(default_factory=Money.zero)
    """Less out each month, as a positive amount."""

    salary_change: Money = field(default_factory=Money.zero)
    """Signed: a raise is positive and a cut is negative."""

    invest_share: Decimal = Decimal(1)
    """How much of the surplus is invested rather than left in the
    current account earning nothing. The "save more" lever, and the
    only honest one: you cannot save more without earning more or
    spending less."""

    return_change: Decimal = Decimal(0)
    """Added to the assumed return, for "what if I moved to a cheaper
    tracker"."""

    mortgage_lump: Money = field(default_factory=Money.zero)
    mortgage_after: int = 1
    """Which payment the lump lands after."""

    mortgage_strategy: Strategy = Strategy.SHORTEN_TERM

    def __post_init__(self) -> None:
        if self.cut_spending.is_negative:
            raise SimulationError("cutting spending by a negative amount is spending more")
        if not 0 <= self.invest_share <= 1:
            raise SimulationError("a share of the surplus is between nothing and all of it")
        if self.mortgage_lump.is_negative:
            raise SimulationError("a lump sum cannot be negative")

    @property
    def is_nothing(self) -> bool:
        """Whether this is the null case - every lever left alone."""
        return (
            self.cut_spending.is_zero
            and self.salary_change.is_zero
            and self.invest_share == 1
            and self.return_change == 0
            and self.mortgage_lump.is_zero
        )


@dataclass(frozen=True, slots=True)
class Position:
    """Where the household is today, which is where every run starts."""

    today: date
    invested: Money = field(default_factory=Money.zero)
    """The part of net worth that earns the return."""

    cash: Money = field(default_factory=Money.zero)
    monthly_income: Money = field(default_factory=Money.zero)
    monthly_spending: Money = field(default_factory=Money.zero)
    """A positive amount: what goes out, not a signed ledger figure."""

    mortgage: Mortgage | None = None

    def __post_init__(self) -> None:
        if self.monthly_spending.is_negative:
            raise SimulationError("spending is a positive amount")

    @property
    def net_worth(self) -> Money:
        return self.invested + self.cash - self.debt

    @property
    def debt(self) -> Money:
        if self.mortgage is None:
            return Money.zero()
        return self.mortgage.principal


# ---------------------------------------------------------------------------
# The mortgage, with and without the lump
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Debt:
    """A mortgage flattened into one payment and one balance per month."""

    payments: tuple[Money, ...] = ()
    balances: tuple[Money, ...] = ()

    def payment(self, month: int) -> Money:
        return self.payments[month] if month < len(self.payments) else Money.zero()

    def balance(self, month: int) -> Money:
        if not self.balances:
            return Money.zero()
        return self.balances[month] if month < len(self.balances) else Money.zero()


def schedules_for(mortgage: Mortgage | None, levers: Levers) -> dict[str, list[Payment]]:
    """Every track's schedule, with a lump sum applied if one was asked for.

    The lump goes on the dearest track, because that is where a shekel
    buys the most interest back - and because "spread it across the
    tracks" would need a rule nobody could check. A caller who wants
    it elsewhere repays that track itself.

    The post-lump schedule comes straight from S36 rather than being
    rebuilt from a shortened `Track`: the payments before the lump, the
    smaller balance after it and the earlier end date are all already
    in it, and reconstructing them here would be a second answer to a
    question that already has one.
    """
    if mortgage is None or not mortgage.tracks:
        return {}
    if levers.mortgage_lump.is_zero:
        return {track.name: schedule(track) for track in mortgage.tracks}

    dearest = max(mortgage.tracks, key=lambda track: (track.annual_rate, track.name))
    found = repay_early(
        dearest,
        levers.mortgage_lump,
        at_payment=levers.mortgage_after,
        strategy=levers.mortgage_strategy,
    )
    return {
        track.name: (list(found.after) if track is dearest else schedule(track))
        for track in mortgage.tracks
    }


def flatten(schedules: Mapping[str, Sequence[Payment]], *, from_month: date, months: int) -> Debt:
    """One payment and one balance per month, over the whole window.

    `balances[n]` is what is owed at the *start* of month n, so month
    zero is the principal and nothing has been paid yet. Flattened
    once rather than asked per month, because a mortgage is several
    tracks and summing them inside the loop is how a thirty-year
    projection becomes slow enough that nobody moves the slider.
    """
    if not schedules:
        return Debt()
    payments: list[Money] = []
    balances: list[Money] = []
    for offset in range(months):
        when = add_months(from_month, offset)
        due = Money.zero()
        left = Money.zero()
        for rows in schedules.values():
            if not rows:
                continue
            item = payment_in(rows, when)
            if item is not None:
                due = due + item.amount
                left = left + item.opening
            elif when < rows[0].due:
                left = left + rows[0].opening
        payments.append(due)
        balances.append(left)
    return Debt(tuple(payments), tuple(balances))


# ---------------------------------------------------------------------------
# One run
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Point:
    """One year of one run."""

    year: int
    when: date
    invested: Money
    cash: Money
    debt: Money

    @property
    def net_worth(self) -> Money:
        return self.invested + self.cash - self.debt


def run(
    position: Position,
    *,
    years: int,
    annual_return: Decimal,
    assumptions: Assumptions,
    levers: Levers,
) -> list[Point]:
    """One path, month by month, sampled once a year.

    Explicitly a loop rather than a closed form, because the closed
    form cannot carry a mortgage whose payment changes, a lump sum
    taken out of the pot, or spending that grows at a different rate
    from income.
    """
    if not MIN_YEARS <= years <= MAX_YEARS:
        raise SimulationError(f"a projection runs for {MIN_YEARS} to {MAX_YEARS} years")

    months = years * MONTHS_IN_YEAR
    debt = flatten(
        schedules_for(position.mortgage, levers),
        from_month=position.today,
        months=months + 1,
    )

    invested = position.invested
    cash = position.cash
    income = position.monthly_income + levers.salary_change
    spending = position.monthly_spending - levers.cut_spending

    points = [Point(0, position.today, invested, cash, debt.balance(0))]
    monthly = _monthly(annual_return)

    for month in range(1, months + 1):
        # The lump leaves the pot in the month it is paid, which is why
        # early repayment is not free money: net worth is unchanged on
        # the day - the debt falls by the same amount - and better
        # every month after it, because the payment is smaller.
        if month == levers.mortgage_after:
            invested = invested - levers.mortgage_lump

        invested = invested + _growth(invested, monthly)
        surplus = income - spending - debt.payment(month - 1)
        share = _share(surplus, levers.invest_share)
        invested = invested + share
        cash = cash + (surplus - share)

        if month % MONTHS_IN_YEAR == 0:
            income = income + _grown(income, assumptions.salary_growth)
            spending = spending + _grown(spending, assumptions.inflation)
            points.append(
                Point(
                    month // MONTHS_IN_YEAR,
                    add_months(position.today, month),
                    invested,
                    cash,
                    debt.balance(month),
                )
            )
    return points


def _monthly(annual: Decimal) -> Decimal:
    return annual / Decimal(MONTHS_IN_YEAR)


def _growth(amount: Money, rate: Decimal) -> Money:
    if rate == 0 or amount.is_zero:
        return Money.zero()
    with localcontext() as context:
        context.prec = PRECISION
        return Money.from_decimal(amount.to_decimal() * rate)


def _grown(amount: Money, rate: Decimal) -> Money:
    return _growth(amount, rate)


def _share(amount: Money, fraction: Decimal) -> Money:
    """How much of a surplus is invested.

    A deficit is taken out of the invested pot in full rather than
    shared, because a household short this month does not sell three
    quarters of the shortfall.
    """
    # No short-circuit for a share of nothing: the arithmetic below
    # multiplies by zero and gives the same answer, so the check was
    # indistinguishable from no check.
    if amount.is_negative or fraction == 1:
        return amount
    with localcontext() as context:
        context.prec = PRECISION
        return Money.from_decimal(amount.to_decimal() * fraction)


# ---------------------------------------------------------------------------
# The band
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Band:
    """One year, three ways. The output of this module is never one figure."""

    year: int
    when: date
    worse: Money
    expected: Money
    better: Money

    @property
    def width(self) -> Money:
        return self.better - self.worse

    def sentence(self) -> str:
        return (
            f"year {self.year}: {self.expected.format()} "
            f"({self.worse.format()} to {self.better.format()})"
        )


@dataclass(frozen=True, slots=True)
class Projection:
    """A whole run, as a band per year."""

    bands: tuple[Band, ...] = ()
    assumptions: Assumptions = field(default_factory=Assumptions)
    levers: Levers = field(default_factory=Levers)

    @property
    def start(self) -> Band:
        if not self.bands:
            raise SimulationError("an empty projection has no start")
        return self.bands[0]

    @property
    def final(self) -> Band:
        if not self.bands:
            raise SimulationError("an empty projection has no end")
        return self.bands[-1]

    @property
    def years(self) -> int:
        return self.final.year

    def at(self, year: int) -> Band:
        for band in self.bands:
            if band.year == year:
                return band
        raise SimulationError(f"year {year} is not in this projection")

    @property
    def grew(self) -> Money:
        """What the expected line added over the whole run."""
        return self.final.expected - self.start.expected


def project(
    position: Position,
    *,
    years: int = MAX_YEARS,
    assumptions: Assumptions | None = None,
    levers: Levers | None = None,
) -> Projection:
    """Three runs - worse, expected, better - as one band per year."""
    guesses = assumptions if assumptions is not None else Assumptions()
    pulled = levers if levers is not None else Levers()

    paths = {
        name: run(
            position,
            years=years,
            annual_return=rate + pulled.return_change,
            assumptions=guesses,
            levers=pulled,
        )
        for name, rate in (
            (WORSE, guesses.worst),
            (EXPECTED, guesses.annual_return),
            (BETTER, guesses.best),
        )
    }
    bands = tuple(
        Band(
            year=middle.year,
            when=middle.when,
            worse=low.net_worth,
            expected=middle.net_worth,
            better=high.net_worth,
        )
        for low, middle, high in zip(paths[WORSE], paths[EXPECTED], paths[BETTER], strict=True)
    )
    return Projection(bands, guesses, pulled)


# ---------------------------------------------------------------------------
# Comparing two futures
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Difference:
    """What pulling a lever is worth, against leaving it alone."""

    without: Projection
    with_lever: Projection

    @property
    def at_the_end(self) -> Money:
        return self.with_lever.final.expected - self.without.final.expected

    @property
    def helps(self) -> bool:
        return self.at_the_end.is_positive

    def by_year(self) -> list[tuple[int, Money]]:
        return [
            (later.year, later.expected - earlier.expected)
            for earlier, later in zip(self.without.bands, self.with_lever.bands, strict=True)
        ]

    def sentence(self) -> str:
        amount = abs(self.at_the_end).format()
        direction = "better" if self.helps else "worse"
        return f"{amount} {direction} after {self.with_lever.years} years"


def compare(
    position: Position,
    levers: Levers,
    *,
    years: int = MAX_YEARS,
    assumptions: Assumptions | None = None,
) -> Difference:
    """One lever against doing nothing, over the same assumptions.

    Two whole runs rather than a run and a formula, so the comparison
    cannot drift from the projection a person is looking at.
    """
    guesses = assumptions if assumptions is not None else Assumptions()
    return Difference(
        project(position, years=years, assumptions=guesses),
        project(position, years=years, assumptions=guesses, levers=levers),
    )


def ranked(
    position: Position,
    options: Sequence[tuple[str, Levers]],
    *,
    years: int = MAX_YEARS,
    assumptions: Assumptions | None = None,
) -> list[tuple[str, Money]]:
    """Several levers side by side, best first.

    The question people actually have - "which of these should I do" -
    rather than "what would this one do", which is the question an
    interface makes easy to ask one at a time.
    """
    found = [
        (name, compare(position, levers, years=years, assumptions=assumptions).at_the_end)
        for name, levers in options
    ]
    return sorted(found, key=lambda pair: (-pair[1].agorot, pair[0]))


__all__ = [
    "BETTER",
    "EXPECTED",
    "MAX_YEARS",
    "MIN_YEARS",
    "MONTHS_IN_YEAR",
    "PRECISION",
    "WORSE",
    "Assumptions",
    "Band",
    "Debt",
    "Difference",
    "Levers",
    "Point",
    "Position",
    "Projection",
    "SimulationError",
    "compare",
    "flatten",
    "project",
    "ranked",
    "run",
]
