"""Caps: what a category was allowed, what it has had, and where it is going.

A cap is the simplest kind of budget - 2,000 a month for groceries -
and the hard part is not the subtraction. It is making the number on
the screen agree, to the agora, with the list of transactions a person
gets when they click on it. Every disagreement between those two is a
bug report that is very hard to answer.

**So the spend is built from the rows and nothing else.** There is no
cached total and no second path: `spend_by_category` walks the
transactions, and the same walk produces both the figure and the rows
behind it. The acceptance test adds the list up by hand and asserts the
two agree.

**Splits are counted in their own categories.** A 900 supermarket trip
split 600 groceries and 300 household is 600 against one cap and 300
against another - never 900 against the parent row's category, and
never 900 twice. The split is the detail and the parent is the
container, so when a row has splits the parent amount is not counted at
all.

**Transfers do not count.** Moving 5,000 to savings is not spending,
and a budget that said otherwise would show a month of ordinary
transfers as a catastrophic overrun. S24 marks them; this module skips
anything marked.

**Pace is arithmetic, not prophecy.** "At this rate" means exactly
this: what has been spent, divided by how much of the period has gone,
times the whole period. It says so in those words, because a projection
dressed up as a prediction is how a budget screen loses a person's
trust the first time it is wrong.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Final

from fintrack.core.dates import Period, month_start
from fintrack.core.models import Budget, BudgetPeriod, Transaction
from fintrack.core.money import Money

WARNING_AT: Final = 80
"""Percent of a cap at which a person wants telling, from the plan's
alert thresholds. Reported here; S33 decides what to do about it."""

UNCATEGORISED: Final = "Uncategorised"

ON_TRACK: Final = "on track"
WILL_OVERRUN: Final = "will overrun"
OVERRUN: Final = "over"
NOT_STARTED: Final = "not started"


# ---------------------------------------------------------------------------
# What a cap covers
# ---------------------------------------------------------------------------


def window_of(budget: Budget) -> Period:
    """The span a cap applies to, from the day it starts.

    A monthly cap starting on any day of March is March's cap: the
    column holds a date because a row has to, and a budget for "the 7th
    of March to the 6th of April" is not a thing this application has.
    """
    start = budget.period_start
    if budget.period is BudgetPeriod.MONTH:
        return Period.of_month(start.year, start.month)
    return Period.of_year(start.year)


def caps_in(budgets: Iterable[Budget], period: Period) -> dict[int, Budget]:
    """The caps that are exactly this period's.

    Where a category has two caps whose windows both land on this period
    - somebody set one on the 1st and changed their mind on the 15th -
    the later start wins, because that is the decision they made second.

    A cap is matched by its window rather than by containment, so asking
    for March gets March's monthly caps and asking for 2026 gets the
    annual ones. An annual cap seen from inside March is a question this
    package does not answer - the plan gives rollover and envelopes to
    S28 and the pro-rata view goes with them.
    """
    found: dict[int, Budget] = {}
    for budget in sorted(budgets, key=lambda item: item.period_start):
        if window_of(budget) == period:
            found[budget.category_id] = budget
    return found


# ---------------------------------------------------------------------------
# What was spent
# ---------------------------------------------------------------------------


def counts_toward_a_cap(transaction: Transaction) -> bool:
    """Whether this row is spending at all.

    A transfer is movement between your own pockets. S24 marks both
    legs, and a budget that counted them would read a month of ordinary
    saving as a disaster.
    """
    return transaction.transfer_id is None


def portions(transaction: Transaction) -> Iterator[tuple[int | None, Money]]:
    """What this row contributes, to which category.

    A split row contributes its parts and not its total: the split is
    the detail and the parent is only the container. Counting both is
    the classic way to show a person twice what they spent.
    """
    if transaction.splits:
        for split in transaction.splits:
            yield split.category_id, split.amount
    else:
        yield transaction.category_id, transaction.amount


def spend_by_category(
    transactions: Iterable[Transaction], period: Period
) -> dict[int | None, Money]:
    """Signed totals per category over the period, transfers left out.

    The purchase date decides, because a cap is about when the money was
    committed rather than when the card issuer took it.
    """
    found: dict[int | None, Money] = {}
    for row in transactions:
        if not counts_toward_a_cap(row) or row.purchase_date not in period:
            continue
        for category_id, amount in portions(row):
            found[category_id] = found.get(category_id, Money.zero()) + amount
    return found


def spent_on(category_id: int | None, transactions: Iterable[Transaction], period: Period) -> Money:
    """What one category had, as a positive magnitude.

    A cap is a positive number and so is the spend against it; the signs
    cancel out at exactly one place and this is it. Not clamped at zero:
    a category that got back more than it spent has a negative spend,
    which is strange to read and true, and clamping it would make the
    figure disagree with the rows behind it.
    """
    return -spend_by_category(transactions, period).get(category_id, Money.zero())


def rows_behind(
    category_id: int | None, transactions: Iterable[Transaction], period: Period
) -> list[Transaction]:
    """The transactions a figure was added up from.

    The same test as `spend_by_category` applies, so a person clicking a
    number gets the rows it came from and not a similar-looking list.
    """
    return [
        row
        for row in transactions
        if counts_toward_a_cap(row)
        and row.purchase_date in period
        and any(found == category_id for found, _ in portions(row))
    ]


# ---------------------------------------------------------------------------
# Pace
# ---------------------------------------------------------------------------


def elapsed_days(period: Period, today: date) -> int:
    """How much of the period has gone, counting today as spent.

    Inclusive, because on the first of the month one day has gone, not
    none - and dividing by none is the other way this function could
    have been written.
    """
    if today < period.start:
        return 0
    if today >= period.end:
        return period.days
    return (today - period.start).days + 1


@dataclass(frozen=True, slots=True)
class Pace:
    """Where a category ends up if the rest of the period looks like this.

    Arithmetic, not prophecy: `projected` is the spend so far scaled up
    by how much of the period is left, and nothing here knows that rent
    goes out on the first or that the holidays are expensive.
    """

    allowed: Money
    spent: Money
    elapsed: int
    days: int

    @property
    def has_started(self) -> bool:
        return self.elapsed > 0

    @property
    def projected(self) -> Money:
        if not self.has_started:
            return Money.zero()
        return Money.from_agorot(self.spent.agorot * self.days // self.elapsed)

    @property
    def will_overrun(self) -> bool:
        # No `has_started` guard: a period that has not started projects
        # to zero, which is over nothing, so the check was
        # indistinguishable from no check.
        return self.projected > self.allowed

    @property
    def overrun_by(self) -> Money:
        over = self.projected - self.allowed
        return over if over.is_positive else Money.zero()

    @property
    def state(self) -> str:
        if not self.has_started:
            return NOT_STARTED
        if self.spent > self.allowed:
            return OVERRUN
        return WILL_OVERRUN if self.will_overrun else ON_TRACK

    @property
    def sentence(self) -> str:
        if not self.has_started:
            return "this period has not started"
        if self.spent > self.allowed:
            return f"{(self.spent - self.allowed).format()} over already"
        if self.will_overrun:
            return f"at this rate, {self.overrun_by.format()} over by the end"
        return f"at this rate, {(self.allowed - self.projected).format()} to spare"


# ---------------------------------------------------------------------------
# A row on the screen
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CapRow:
    """One category against its cap, with the rows behind the figure."""

    category_id: int
    name: str
    allowed: Money
    spent: Money
    period: Period
    today: date | None = None
    transactions: tuple[Transaction, ...] = ()

    @property
    def remaining(self) -> Money:
        """What is left. Negative means over."""
        return self.allowed - self.spent

    @property
    def is_over(self) -> bool:
        return self.remaining.is_negative

    @property
    def used_percent(self) -> int:
        """Rounded down, so 99.9 % of a cap never reads as a round hundred."""
        if self.allowed.is_zero:
            return 0
        return self.spent.agorot * 100 // self.allowed.agorot

    @property
    def needs_warning(self) -> bool:
        return self.used_percent >= WARNING_AT

    @property
    def pace(self) -> Pace:
        day = self.today if self.today is not None else self.period.end
        return Pace(self.allowed, self.spent, elapsed_days(self.period, day), self.period.days)

    def adds_up(self) -> bool:
        """Whether the figure equals the rows behind it.

        The acceptance criterion of this package, available to a caller
        as well as to a test: a screen that can check itself can refuse
        to show a number it cannot justify.
        """
        total = Money.zero()
        for row in self.transactions:
            for category_id, amount in portions(row):
                if category_id == self.category_id:
                    total = total + amount
        return self.spent == -total


def cap_rows(
    budgets: Iterable[Budget],
    transactions: Sequence[Transaction],
    period: Period,
    *,
    names: Mapping[int, str] | None = None,
    today: date | None = None,
) -> list[CapRow]:
    """One row per cap, tightest first.

    Ordered by what is left rather than by name, because a budget screen
    is read to find the category that is about to be a problem and that
    row would otherwise be somewhere in the middle of an alphabet.
    """
    labels = names or {}
    caps = caps_in(budgets, period)
    rows = [
        CapRow(
            category_id=category_id,
            name=labels.get(category_id, UNCATEGORISED),
            allowed=budget.amount,
            spent=spent_on(category_id, transactions, period),
            period=period,
            today=today,
            transactions=tuple(rows_behind(category_id, transactions, period)),
        )
        for category_id, budget in caps.items()
    ]
    return sorted(rows, key=lambda row: (row.remaining.agorot, row.name))


def uncapped_spend(
    budgets: Iterable[Budget],
    transactions: Iterable[Transaction],
    period: Period,
) -> dict[int | None, Money]:
    """What went on categories with no cap at all.

    Reported rather than hidden: a month where most of the money went
    somewhere unbudgeted is a month whose budget screen is lying by
    omission, and this is how a caller can say so.
    """
    caps = caps_in(budgets, period)
    return {
        category_id: amount
        for category_id, amount in spend_by_category(transactions, period).items()
        if category_id not in caps
    }


@dataclass(frozen=True, slots=True)
class Summary:
    """The period as one line, and whether that line can be trusted."""

    allowed: Money = field(default_factory=Money.zero)
    spent: Money = field(default_factory=Money.zero)
    uncapped: Money = field(default_factory=Money.zero)

    @property
    def remaining(self) -> Money:
        return self.allowed - self.spent

    @property
    def covers_everything(self) -> bool:
        """Whether every shekel spent fell under some cap."""
        return self.uncapped.is_zero


def summarise(
    budgets: Iterable[Budget],
    transactions: Sequence[Transaction],
    period: Period,
) -> Summary:
    budget_list = list(budgets)
    rows = cap_rows(budget_list, transactions, period)
    outside = uncapped_spend(budget_list, transactions, period)
    # Only the money that went out. A positive total in an uncapped
    # category is income arriving, not spending nobody budgeted for.
    spent_outside = sum(
        (-amount for amount in outside.values() if amount.is_negative), Money.zero()
    )
    return Summary(
        allowed=sum((row.allowed for row in rows), Money.zero()),
        spent=sum((row.spent for row in rows), Money.zero()),
        uncapped=spent_outside,
    )


def month_of(value: date) -> Period:
    """The monthly period a date falls in, which is what a cap is for."""
    start = month_start(value)
    return Period.of_month(start.year, start.month)


__all__ = [
    "NOT_STARTED",
    "ON_TRACK",
    "OVERRUN",
    "UNCATEGORISED",
    "WARNING_AT",
    "WILL_OVERRUN",
    "CapRow",
    "Pace",
    "Summary",
    "cap_rows",
    "caps_in",
    "counts_toward_a_cap",
    "elapsed_days",
    "month_of",
    "portions",
    "rows_behind",
    "spend_by_category",
    "spent_on",
    "summarise",
    "uncapped_spend",
    "window_of",
]
