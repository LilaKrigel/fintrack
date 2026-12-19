"""What the balance will be, and what is actually free to spend.

The number at the top of a bank app is not the number that matters. It
does not know that the card is debited on the 10th, that the standing
order goes on the 2nd, or that payday is three weeks away. Safe-to-
spend is the figure that does: what is left after everything already
committed between now and the next time money arrives.

**Everything is an `Expected`, whatever it came from.** A card debit, a
subscription, a salary and a one-off a person typed in are the same
shape here, with a label and a kind so that an interface can say where
each came from. One shape means one running total and one place for
the arithmetic to be wrong, which is the only way a hand-worked
scenario in a test is worth anything.

**The forecast does not invent income.** S30 detects repeating
*charges*; a salary is a positive row and recognising one needs the
income categories, which belong further up. So expected income is
passed in. A forecast that guessed at a salary and was wrong would be
wrong in the direction that costs money, and "there is no income this
month" is a real and common answer - it is one of the cases the plan
asks to be tested.

**Money going out on payday counts against payday.** When an outgoing
and an incoming land on the same date there is no knowing which the
bank posts first, so the outgoing is counted and the incoming is not.
Safe-to-spend is the number a person acts on, and the honest error is
the one that leaves them with money rather than without it.

**Nothing here is a prediction.** Every figure is a sum of things that
have already been decided: balances that exist, purchases already made
whose debit has not landed, and charges with a history. Where a figure
is less certain than that it says so, and `Forecast.certain` is the
same arithmetic over only the parts nobody is guessing about.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from enum import StrEnum
from typing import Final

from fintrack.core.billing import cycles as card_cycles
from fintrack.core.models import Account, Transaction
from fintrack.core.money import Money
from fintrack.core.recurring import STOPPED, Found, Series


class Kind(StrEnum):
    """Where an expected item came from, so a person can tell."""

    INCOME = "income"
    CARD_DEBIT = "card debit"
    SUBSCRIPTION = "subscription"
    STANDING_ORDER = "standing order"
    SCHEDULED = "scheduled"


KNOWN: Final = "known"
"""An amount already determined: a card debit for purchases that have
been made, or a date and figure somebody typed in."""

LIKELY: Final = "likely"
"""An amount with a history behind it but no commitment: next month's
subscription at last month's price."""

BOUND_BY_BALANCE: Final = "balance"
BOUND_BY_NOTHING: Final = "nothing committed"


class ForecastError(ValueError):
    """A forecast that cannot be built as asked."""


# ---------------------------------------------------------------------------
# One expected movement
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Expected:
    """Money that will move on a day, from wherever it was worked out."""

    when: date
    amount: Money
    """Signed, as everywhere: negative is money leaving."""

    label: str
    kind: Kind = Kind.SCHEDULED
    certainty: str = KNOWN
    account_id: int | None = None

    @property
    def is_outgoing(self) -> bool:
        return self.amount.is_negative

    @property
    def is_incoming(self) -> bool:
        return self.amount.is_positive

    @property
    def sentence(self) -> str:
        return f"{self.when.isoformat()}  {self.label}  {self.amount.format()}"


def _ordering(item: Expected) -> tuple[date, int, str]:
    """Oldest first; on one day, money out before money in.

    The same conservative rule as safe-to-spend, and for the same
    reason: when the order within a day is unknown, assume the worse
    one, because a running balance that dips and recovers has still
    dipped.
    """
    return (item.when, 0 if item.is_outgoing else 1, item.label)


def in_order(items: Iterable[Expected]) -> list[Expected]:
    return sorted(items, key=_ordering)


# ---------------------------------------------------------------------------
# Building the items
# ---------------------------------------------------------------------------


def card_debits(
    transactions: Sequence[Transaction],
    accounts: Sequence[Account],
    *,
    after: date,
    until: date,
    cutoff_days: int = 0,
) -> list[Expected]:
    """Purchases already made whose debit has not landed yet.

    The money is spent and the balance does not know it. These are
    `KNOWN`: nothing is being guessed, the statement has already said
    what the total is.

    A debit dated on the first day of the window is counted. It may
    have posted already and it may not, and this module's rule
    throughout is that where the day's order is unknown the pessimistic
    reading wins.

    `cutoff_days` is the gap between a cycle closing and the money
    leaving. It changes which purchases are on the statement, not when
    the debit lands, so the item is always dated by the charge date.
    """
    return [
        Expected(
            when=cycle.charge_date,
            amount=cycle.total,
            label=f"Card debit, {cycle.start.isoformat()} to {cycle.end.isoformat()}",
            kind=Kind.CARD_DEBIT,
            certainty=KNOWN,
            account_id=cycle.account_id,
        )
        for cycle in card_cycles(transactions, accounts, cutoff_days=cutoff_days)
        if after <= cycle.charge_date <= until and not cycle.is_empty
    ]


def subscriptions(
    found: Found, *, after: date, until: date, today: date | None = None
) -> list[Expected]:
    """The next charge of every series still running, inside the window.

    A series that has stopped is left out - carrying a gym membership
    somebody cancelled last spring is the commonest way a forecast goes
    quietly wrong. A series merely overdue is kept, because a late bill
    is still a bill.
    """
    when_asked = today if today is not None else after
    items: list[Expected] = []
    for series in found.series:
        if series.state(when_asked) == STOPPED:
            continue
        for due in _due_dates(series, after=after, until=until):
            items.append(
                Expected(
                    when=due,
                    amount=series.amount,
                    label=series.display,
                    kind=Kind.SUBSCRIPTION,
                    certainty=LIKELY,
                )
            )
    return items


def _due_dates(series: Series, *, after: date, until: date) -> list[date]:
    """Every date this series is due inside the window.

    A weekly-feeling monthly window holds one; a month-long window can
    hold two monthly charges when the window straddles the day.
    """
    found: list[date] = []
    cursor = after
    while True:
        due = series.next_expected(cursor)
        if due > until:
            return found
        found.append(due)
        cursor = due


def scheduled(items: Iterable[Expected]) -> list[Expected]:
    """Pass-through for the things a person typed in themselves.

    Here so that a caller assembles a forecast from named builders
    rather than from a list it had to know the shape of.
    """
    return list(items)


def income(
    amounts: Iterable[tuple[date, Money, str]],
    *,
    certainty: str = LIKELY,
) -> list[Expected]:
    """Money arriving, which the caller has to supply.

    S30 detects repeating charges, not salaries, and a forecast that
    guessed at income would be wrong in the direction that costs money.
    """
    return [
        Expected(when, amount, label, Kind.INCOME, certainty) for when, amount, label in amounts
    ]


# ---------------------------------------------------------------------------
# The forecast
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Forecast:
    """An opening balance and everything expected to happen to it."""

    opening: Money
    today: date
    until: date
    items: tuple[Expected, ...] = ()

    def __post_init__(self) -> None:
        if self.until < self.today:
            raise ForecastError("a forecast cannot end before it starts")

    @property
    def ordered(self) -> tuple[Expected, ...]:
        return tuple(in_order(self.items))

    @property
    def outgoing(self) -> Money:
        return sum((item.amount for item in self.items if item.is_outgoing), Money.zero())

    @property
    def incoming(self) -> Money:
        return sum((item.amount for item in self.items if item.is_incoming), Money.zero())

    @property
    def closing(self) -> Money:
        """The balance at the end of the window.

        One sum over one list, which is what lets S32's calendar assert
        that its last running balance is this number.
        """
        return self.opening + sum((item.amount for item in self.items), Money.zero())

    @property
    def certain(self) -> Forecast:
        """The same forecast with the guessed-at parts taken out.

        Not a second calculation: the same arithmetic over fewer items,
        so the two can never disagree about anything except what was
        included.
        """
        return replace(self, items=tuple(item for item in self.items if item.certainty == KNOWN))

    def on(self, day: date) -> list[Expected]:
        return [item for item in self.ordered if item.when == day]

    def between(self, start: date, end: date) -> list[Expected]:
        """Items from `start` up to and including `end`."""
        return [item for item in self.ordered if start <= item.when <= end]

    def balance_on(self, day: date) -> Money:
        """The balance at the end of a day, everything up to it included."""
        return self.opening + sum(
            (item.amount for item in self.items if item.when <= day), Money.zero()
        )

    @property
    def lowest(self) -> tuple[date, Money]:
        """The worst point of the window, which is what overdraws you.

        A forecast that only reported the closing balance would be
        cheerful about a month that ends well and goes three thousand
        under on the 12th.
        """
        worst_day, worst = self.today, self.opening
        running = self.opening
        for item in self.ordered:
            running = running + item.amount
            if running < worst:
                worst_day, worst = item.when, running
        return worst_day, worst

    @property
    def goes_negative(self) -> bool:
        return self.lowest[1].is_negative


# ---------------------------------------------------------------------------
# Safe to spend
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SafeToSpend:
    """What is free to spend before the next money arrives."""

    balance: Money
    committed: Money
    """Signed and negative: everything going out before then."""

    next_income: date | None = None
    horizon: date = field(default_factory=lambda: date.min)
    items: tuple[Expected, ...] = ()

    @property
    def amount(self) -> Money:
        """Never below zero: there is no such thing as negative room."""
        left = self.balance + self.committed
        return left if left.is_positive else Money.zero()

    @property
    def shortfall(self) -> Money:
        """How far past the end of the money the commitments go.

        Positive means the committed outgoings do not fit in the
        balance, which is the thing a person most needs told and the
        thing `amount` alone cannot say.
        """
        left = self.balance + self.committed
        return -left if left.is_negative else Money.zero()

    @property
    def is_short(self) -> bool:
        return self.shortfall.is_positive

    @property
    def bound_by(self) -> str:
        return BOUND_BY_NOTHING if self.committed.is_zero else BOUND_BY_BALANCE

    @property
    def sentence(self) -> str:
        until = (
            f"until {self.next_income.isoformat()}"
            if self.next_income is not None
            else f"to {self.horizon.isoformat()}"
        )
        if self.is_short:
            return f"{self.shortfall.format()} short {until}"
        return f"{self.amount.format()} free {until}"


def safe_to_spend(forecast: Forecast) -> SafeToSpend:
    """What is left after everything committed before the next income.

    The horizon is the next day money arrives, or the end of the window
    when none does - "safe to spend until payday" and "safe to spend
    for the rest of the month" being the same question asked of
    different months.

    Outgoings *on* the horizon day are counted and the income that day
    is not. There is no knowing which the bank posts first, and the
    honest error is the one that leaves a person with money rather than
    without it.
    """
    arrivals = [item.when for item in forecast.ordered if item.is_incoming]
    next_income = arrivals[0] if arrivals else None
    horizon = next_income if next_income is not None else forecast.until

    committed = tuple(
        item
        for item in forecast.ordered
        if item.is_outgoing and forecast.today <= item.when <= horizon
    )
    return SafeToSpend(
        balance=forecast.opening,
        committed=sum((item.amount for item in committed), Money.zero()),
        next_income=next_income,
        horizon=horizon,
        items=committed,
    )


def build(
    *,
    opening: Money,
    today: date,
    until: date,
    parts: Iterable[Iterable[Expected]] = (),
) -> Forecast:
    """Assemble a forecast from the builders above.

    Takes lists of items rather than the raw material each builder
    needs, so that a caller can leave out a source it has no data for
    without this function growing a parameter for every one of them.
    """
    items = [item for part in parts for item in part if today <= item.when <= until]
    return Forecast(opening=opening, today=today, until=until, items=tuple(in_order(items)))


__all__ = [
    "BOUND_BY_BALANCE",
    "BOUND_BY_NOTHING",
    "KNOWN",
    "LIKELY",
    "Expected",
    "Forecast",
    "ForecastError",
    "Kind",
    "SafeToSpend",
    "build",
    "card_debits",
    "in_order",
    "income",
    "safe_to_spend",
    "scheduled",
    "subscriptions",
]
