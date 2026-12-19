"""Zero-based envelopes: every shekel has a job, and leftovers carry forward.

A cap says "2,000 for groceries" and stops there. An envelope says the
same thing about money that actually arrived: the income is divided up,
and whatever has not been given a job is sitting there unassigned,
which is a number a person is meant to drive to zero.

**`assigned + unassigned == income` is true by construction**, because
`unassigned` is a subtraction and not a second figure somebody keeps in
step. That is the whole reason this is the shape it is: the alternative,
where both are stored and a save updates one of them, is a bug waiting
for a slow afternoon.

**A month is a function of its past, and nothing is cached.** What
carries into March is what was left in February, and what was left in
February depends on January. So a chain of months is computed forwards
from the first, every time. Editing March therefore changes April and
everything after it with no invalidation step to forget - the
recalculation that the plan asks for is the absence of a cache rather
than a feature beside one.

**A deficit carries forward as readily as a surplus.** Overspending
groceries in March means March took the money from somewhere, and
starting April as though it had not is how an envelope system quietly
turns into a wish list. A negative envelope is a real state with a name
and a sentence, not an error.

**Carrying forward is per category and opt-in.** The flag lives on the
budget that produced the surplus, because whether last month's leftover
belongs to this month is a decision about that category - a holiday
fund yes, a monthly bus pass no.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Final

from fintrack.core.budget import caps_in, counts_toward_a_cap, spend_by_category
from fintrack.core.dates import Period, add_months, month_start
from fintrack.core.models import Budget, Transaction
from fintrack.core.money import Money

UNCATEGORISED: Final = "Uncategorised"

FUNDED: Final = "funded"
EMPTY: Final = "empty"
OVERSPENT: Final = "overspent"

BALANCED: Final = "balanced"
TO_ASSIGN: Final = "to assign"
OVER_ASSIGNED: Final = "over-assigned"


class EnvelopeError(ValueError):
    """An assignment that cannot be made as asked."""


# ---------------------------------------------------------------------------
# One envelope
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Envelope:
    """One category's envelope for one period."""

    category_id: int
    name: str
    assigned: Money = field(default_factory=Money.zero)
    carried_in: Money = field(default_factory=Money.zero)
    spent: Money = field(default_factory=Money.zero)
    """A positive magnitude, as in `core.budget`."""

    rollover: bool = False

    @property
    def available(self) -> Money:
        """What is in the envelope now. Negative means it was overspent."""
        return self.carried_in + self.assigned - self.spent

    @property
    def carries_out(self) -> Money:
        """What this envelope hands to the next period.

        Nothing at all when the category does not roll over: the money
        goes back into the pot to be assigned again rather than
        vanishing, which is what the next period's income does with it.
        """
        return self.available if self.rollover else Money.zero()

    @property
    def is_overspent(self) -> bool:
        return self.available.is_negative

    @property
    def state(self) -> str:
        if self.is_overspent:
            return OVERSPENT
        return EMPTY if self.available.is_zero else FUNDED

    @property
    def sentence(self) -> str:
        if self.is_overspent:
            return f"{abs(self.available).format()} overspent"
        return f"{self.available.format()} left"


# ---------------------------------------------------------------------------
# One month
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class MonthView:
    """A period's income, its envelopes, and what is still unassigned."""

    period: Period
    income: Money = field(default_factory=Money.zero)
    envelopes: tuple[Envelope, ...] = ()

    @property
    def assigned(self) -> Money:
        return sum((envelope.assigned for envelope in self.envelopes), Money.zero())

    @property
    def unassigned(self) -> Money:
        """Income that has not been given a job.

        A subtraction rather than a stored figure, so the zero-based
        invariant cannot drift out of step with the envelopes.
        """
        return self.income - self.assigned

    @property
    def is_balanced(self) -> bool:
        return self.unassigned.is_zero

    @property
    def state(self) -> str:
        if self.is_balanced:
            return BALANCED
        return OVER_ASSIGNED if self.unassigned.is_negative else TO_ASSIGN

    @property
    def sentence(self) -> str:
        if self.is_balanced:
            return "Every shekel is assigned."
        amount = abs(self.unassigned).format()
        if self.unassigned.is_negative:
            return f"{amount} more is assigned than came in."
        return f"{amount} still to assign."

    @property
    def overspent(self) -> tuple[Envelope, ...]:
        return tuple(envelope for envelope in self.envelopes if envelope.is_overspent)

    def envelope(self, category_id: int) -> Envelope:
        for envelope in self.envelopes:
            if envelope.category_id == category_id:
                return envelope
        raise EnvelopeError(f"there is no envelope for category {category_id}")

    def with_assignment(self, category_id: int, amount: Money) -> MonthView:
        """The same month with one envelope assigned a different amount.

        Returns a new view rather than editing this one, so that a
        screen can show what a change would do before it is saved - and
        so that the invariant above holds of the result as much as of
        the original.
        """
        if amount.is_negative:
            raise EnvelopeError("an envelope cannot be assigned a negative amount")
        found = False
        envelopes: list[Envelope] = []
        for envelope in self.envelopes:
            if envelope.category_id == category_id:
                envelopes.append(replace(envelope, assigned=amount))
                found = True
            else:
                envelopes.append(envelope)
        if not found:
            raise EnvelopeError(f"there is no envelope for category {category_id}")
        return replace(self, envelopes=tuple(envelopes))

    def carried_out(self) -> dict[int, Money]:
        """What each category hands to the next period."""
        return {
            envelope.category_id: envelope.carries_out
            for envelope in self.envelopes
            if not envelope.carries_out.is_zero
        }


# ---------------------------------------------------------------------------
# Income
# ---------------------------------------------------------------------------


def income_in(transactions: Iterable[Transaction], period: Period) -> Money:
    """What came in, which is what there is to assign.

    Transfers are left out for the same reason `core.budget` leaves them
    out of spending: 5,000 arriving from your own savings account is not
    5,000 you can give a job to twice.
    """
    return sum(
        (
            row.amount
            for row in transactions
            if counts_toward_a_cap(row) and row.amount.is_positive and row.purchase_date in period
        ),
        Money.zero(),
    )


# ---------------------------------------------------------------------------
# The chain
# ---------------------------------------------------------------------------


def months_from(first: date, count: int) -> list[Period]:
    """`count` consecutive monthly periods starting with the one `first` is in."""
    if count < 1:
        raise EnvelopeError("a chain needs at least one month")
    start = month_start(first)
    starts = [add_months(start, offset) for offset in range(count)]
    return [Period.of_month(step.year, step.month) for step in starts]


def month_view(
    budgets: Sequence[Budget],
    transactions: Sequence[Transaction],
    period: Period,
    *,
    carried_in: Mapping[int, Money] | None = None,
    names: Mapping[int, str] | None = None,
) -> MonthView:
    """One month on its own, given what the month before handed it."""
    labels = names or {}
    incoming = carried_in or {}
    caps = caps_in(budgets, period)
    spend = spend_by_category(transactions, period)

    # A category that was spent in gets an envelope even with nothing
    # assigned to it, and so shows as overspent. That is the point of
    # zero-based budgeting: money left an envelope that had none in it,
    # and a screen that simply omitted the category would be hiding it.
    spent_in = {
        category_id
        for category_id, amount in spend.items()
        if category_id is not None and amount.is_negative
    }
    categories = sorted(set(caps) | set(incoming) | spent_in)

    envelopes = tuple(
        Envelope(
            category_id=category_id,
            name=labels.get(category_id, UNCATEGORISED),
            assigned=caps[category_id].amount if category_id in caps else Money.zero(),
            carried_in=incoming.get(category_id, Money.zero()),
            spent=-spend.get(category_id, Money.zero()),
            rollover=category_id in caps and caps[category_id].rollover,
        )
        for category_id in categories
    )
    return MonthView(period, income_in(transactions, period), envelopes)


def chain(
    budgets: Sequence[Budget],
    transactions: Sequence[Transaction],
    periods: Sequence[Period],
    *,
    names: Mapping[int, str] | None = None,
) -> list[MonthView]:
    """Every month in order, each one carrying forward from the last.

    Computed forwards from the first period every time, with nothing
    kept between calls. That is what makes editing a past month cascade:
    there is no stored figure anywhere that could still be holding the
    old answer, and no invalidation step to forget to run.
    """
    views: list[MonthView] = []
    carried: dict[int, Money] = {}
    for period in periods:
        view = month_view(budgets, transactions, period, carried_in=carried, names=names)
        views.append(view)
        carried = view.carried_out()
    return views


def view_of(views: Sequence[MonthView], period: Period) -> MonthView:
    for view in views:
        if view.period == period:
            return view
    raise EnvelopeError(f"{period} is not in this chain")


def available_over_time(views: Sequence[MonthView], category_id: int) -> list[Money]:
    """One category's envelope across the chain, for a sparkline or a test."""
    return [
        next(
            (
                envelope.available
                for envelope in view.envelopes
                if envelope.category_id == category_id
            ),
            Money.zero(),
        )
        for view in views
    ]


__all__ = [
    "BALANCED",
    "EMPTY",
    "FUNDED",
    "OVERSPENT",
    "OVER_ASSIGNED",
    "TO_ASSIGN",
    "UNCATEGORISED",
    "Envelope",
    "EnvelopeError",
    "MonthView",
    "available_over_time",
    "chain",
    "income_in",
    "month_view",
    "months_from",
    "view_of",
]
