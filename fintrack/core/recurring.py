"""Charges that come round again: subscriptions, utilities, standing orders.

A household has thirty of these and remembers about eight. Finding them
is worth doing for its own sake - the forgotten gym membership is a
cliché because it is true - and the forecast in S31 cannot be written
without them.

**The rhythm is counted in months, not in days.** A bill paid on the
31st of January and the 28th of February is 28 days apart and one month
apart, and only one of those two numbers is the truth about it. Day
arithmetic turns every February into evidence of irregularity, and
worse, it makes a bi-monthly bill look like a monthly one that keeps
being missed - which is exactly the mistake the plan names as the thing
this package must not make.

**Three occurrences, not two.** Two charges from one shop a month apart
is a coincidence that happens to every household several times a month;
calling it a subscription and then forecasting it would fill the
calendar with ghosts.

**The amount has to be steady, but it is allowed to change.** A rhythm
alone would classify three supermarket trips on the 3rd, the 1st and
the 6th as a monthly subscription. So the amounts are grouped into
levels - runs that agree within a tenth - and a series is accepted when
it has no more levels than half its occurrences. A subscription that
went up once has two levels and passes; a shop charging a different
amount every time has as many levels as visits and does not.

**A missed occurrence is reported, never interpolated.** If the
electricity bill did not arrive in March, March is listed as missing
and nothing is invented to fill it. The forecast can decide what to do
about that; this module's job is to say what it saw.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date
from itertools import pairwise
from typing import Final

from fintrack.core.dates import add_months, days_in_month
from fintrack.core.goals import CADENCE_MONTHS, Cadence
from fintrack.core.merchants import display_of, key_of
from fintrack.core.models import Transaction
from fintrack.core.money import Money

MIN_OCCURRENCES: Final = 3
"""Two charges a month apart is a coincidence, not a subscription."""

DRIFT_DAYS: Final = 5
"""How far the day of the month may wander. A direct debit taken on the
10th lands on the 12th when the 10th is a Saturday, and a utility reads
the meter when it gets round to it."""

TOLERANCE_PARTS: Final = 10
"""Two amounts are the same price when they are within one part in this
many of each other - a tenth. Wide enough for a utility bill that
depends on the weather, narrow enough that a supermarket does not look
like a subscription."""

ACTIVE: Final = "active"
OVERDUE: Final = "overdue"
STOPPED: Final = "stopped"

STOPPED_AFTER: Final = 2
"""Cadences without a charge before a series is called stopped. One
missed month is a late bill; two is a cancellation."""


class RecurringError(ValueError):
    """A series that cannot be read as given."""


# ---------------------------------------------------------------------------
# Rhythm
# ---------------------------------------------------------------------------


def month_steps(earlier: date, later: date) -> int:
    """Whole months between two dates, ignoring the day.

    The unit this module thinks in. 31 January to 28 February is one
    step, which is the truth about a monthly bill and is not what 28
    days would tell you.
    """
    return (later.year - earlier.year) * 12 + (later.month - earlier.month)


def day_drift(earlier: date, later: date) -> int:
    """How far the day of the month moved, allowing for short months.

    A bill due on the 31st that lands on 28 February has not drifted; it
    has run out of month. So the earlier day is clamped to the later
    month's length before the two are compared.
    """
    clamped = min(earlier.day, days_in_month(later.year, later.month))
    return abs(clamped - later.day)


def cadence_of(months: int) -> Cadence | None:
    for cadence, length in CADENCE_MONTHS.items():
        if length == months:
            return cadence
    return None


def classify(dates: Sequence[date], *, drift: int = DRIFT_DAYS) -> Cadence | None:
    """The rhythm these dates keep, or `None` if they keep none.

    Every consecutive pair has to agree: one odd gap and the series is
    not a series. That is strict on purpose - a charge that is sometimes
    monthly and sometimes not is a shop you visit, and forecasting it
    would be making things up.
    """
    if len(dates) < MIN_OCCURRENCES:
        return None
    ordered = sorted(dates)
    steps = {month_steps(a, b) for a, b in pairwise(ordered)}
    if len(steps) != 1:
        return None
    # No early return for a gap that is not a cadence: `cadence` is
    # already `None` in that case and the function returns it below,
    # so the check was indistinguishable from no check.
    cadence = cadence_of(steps.pop())
    if any(day_drift(a, b) > drift for a, b in pairwise(ordered)):
        return None
    return cadence


def expected_dates(first: date, cadence: Cadence, count: int) -> list[date]:
    """Where the charges should land, counting from the first one."""
    if count < 1:
        raise RecurringError("a series has at least one occurrence")
    return [add_months(first, cadence.months * step) for step in range(count)]


# ---------------------------------------------------------------------------
# Amounts
# ---------------------------------------------------------------------------


def same_price(left: Money, right: Money, *, parts: int = TOLERANCE_PARTS) -> bool:
    """Whether two charges are the same price to within a tenth."""
    larger = max(abs(left).agorot, abs(right).agorot)
    if larger == 0:
        return True
    return abs(abs(left).agorot - abs(right).agorot) * parts <= larger


@dataclass(frozen=True, slots=True)
class Level:
    """A run of occurrences at one price."""

    amount: Money
    since: date
    until: date
    count: int = 1


def levels_of(
    occurrences: Sequence[tuple[date, Money]], *, parts: int = TOLERANCE_PARTS
) -> list[Level]:
    """The prices this series has been at, oldest first.

    A level ends when a charge differs from the one that opened it by
    more than the tolerance, so a slow creep inside the tolerance stays
    one level and a step change starts a new one.
    """
    found: list[Level] = []
    for when, amount in occurrences:
        if found and same_price(found[-1].amount, amount, parts=parts):
            last = found[-1]
            found[-1] = Level(last.amount, last.since, when, last.count + 1)
        else:
            found.append(Level(amount, when, when, 1))
    return found


def is_steady(levels: Sequence[Level], occurrences: int) -> bool:
    """Whether the price looks like a price rather than a shopping bill.

    No more levels than half the occurrences, rounded up. A
    subscription that went up once has two levels out of five and
    passes; a supermarket charging a different amount every visit has
    as many levels as visits and does not.
    """
    if occurrences < 1:
        return False
    return len(levels) <= -(-occurrences // 2)


# ---------------------------------------------------------------------------
# A series
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Rise:
    """A price going up, which is the thing people want told about."""

    when: date
    was: Money
    now: Money

    @property
    def by(self) -> Money:
        return abs(self.now) - abs(self.was)

    @property
    def percent(self) -> int:
        """Rounded down, so a 49.6 % rise never reads as a round fifty."""
        before = abs(self.was).agorot
        if before == 0:
            return 0
        return self.by.agorot * 100 // before

    @property
    def sentence(self) -> str:
        return (
            f"{abs(self.was).format()} to {abs(self.now).format()} "
            f"({self.percent}% more) on {self.when.isoformat()}"
        )


@dataclass(frozen=True, slots=True)
class Series:
    """One repeating charge, as much as can be said about it."""

    key: str
    display: str
    cadence: Cadence
    occurrences: tuple[Transaction, ...]
    levels: tuple[Level, ...] = ()

    @property
    def dates(self) -> tuple[date, ...]:
        return tuple(row.purchase_date for row in self.occurrences)

    @property
    def first_seen(self) -> date:
        return self.dates[0]

    @property
    def last_seen(self) -> date:
        return self.dates[-1]

    @property
    def amount(self) -> Money:
        """What it costs now, which is what the last charge was."""
        return self.occurrences[-1].amount

    @property
    def history(self) -> tuple[Money, ...]:
        return tuple(row.amount for row in self.occurrences)

    @property
    def monthly_equivalent(self) -> Money:
        """What this costs a month, for comparing an annual plan with a
        monthly one. Rounded up, for the same reason a sinking fund is."""
        agorot = abs(self.amount).agorot
        months = self.cadence.months
        return Money.from_agorot(-(-agorot // months))

    def next_expected(self, after: date) -> date:
        """When the next charge is due, from the last one seen.

        Rolls forward past dates that have already gone by, so a series
        that missed a month still names a date in the future rather than
        one in the past.
        """
        when = self.last_seen
        steps = 0
        while when <= after:
            steps += 1
            if steps > MAX_STEPS:
                raise RecurringError(f"{self.display}: cannot find a date after {after}")
            when = add_months(self.last_seen, self.cadence.months * steps)
        return when

    def missed(self, *, drift: int = DRIFT_DAYS) -> list[date]:
        """Dates where a charge was due and none arrived.

        Reported, never interpolated. If the electricity bill did not
        come in March then March is missing, and inventing a figure for
        it would put a number in the forecast that nobody ever paid.
        """
        span = month_steps(self.first_seen, self.last_seen) // self.cadence.months
        seen = set(self.dates)
        absent: list[date] = []
        for due in expected_dates(self.first_seen, self.cadence, span + 1):
            if not any(
                when.year == due.year and when.month == due.month and day_drift(due, when) <= drift
                for when in seen
            ):
                absent.append(due)
        return absent

    @property
    def rises(self) -> list[Rise]:
        return [
            Rise(later.since, earlier.amount, later.amount)
            for earlier, later in pairwise(self.levels)
            if abs(later.amount) > abs(earlier.amount)
        ]

    def state(self, today: date) -> str:
        """Whether this is still running, late, or finished.

        One missed cadence is a late bill. Two is a cancellation, and
        saying so is how the forecast stops carrying a gym membership
        somebody left last spring.
        """
        due = add_months(self.last_seen, self.cadence.months)
        if today <= due:
            return ACTIVE
        gone = add_months(self.last_seen, self.cadence.months * STOPPED_AFTER)
        return OVERDUE if today <= gone else STOPPED

    def sentence(self, today: date) -> str:
        state = self.state(today)
        if state == STOPPED:
            return f"{self.display}: stopped after {self.last_seen.isoformat()}"
        return (
            f"{self.display}: {abs(self.amount).format()} {self.cadence.value}, "
            f"next {self.next_expected(today).isoformat()}"
        )


MAX_STEPS: Final = 1200
"""A limit rather than a `while True`: a bug in the cadence table should
raise rather than hang."""


# ---------------------------------------------------------------------------
# Finding them
# ---------------------------------------------------------------------------


def merchant_key(transaction: Transaction) -> str:
    """How two charges are judged to be from the same provider.

    The merchant id when the row has been resolved and the normalised
    text when it has not, the same rule `core.refunds` uses - so a
    subscription is found before anybody has run the merchant screen.
    """
    if transaction.merchant_id is not None:
        return f"#{transaction.merchant_id}"
    return key_of(transaction.merchant_raw)


def charges_of(transactions: Iterable[Transaction]) -> dict[str, list[Transaction]]:
    """Outgoing rows grouped by provider, oldest first within a group.

    Transfers are left out: a standing order between your own accounts
    keeps a perfect rhythm and is not a charge.
    """
    grouped: dict[str, list[Transaction]] = {}
    for row in transactions:
        if not row.amount.is_negative or row.transfer_id is not None:
            continue
        grouped.setdefault(merchant_key(row), []).append(row)
    return {
        key: sorted(rows, key=lambda row: (row.purchase_date, row.identity_hash))
        for key, rows in grouped.items()
    }


@dataclass(frozen=True, slots=True)
class Rejected:
    """A group that looked promising and was not, with the reason.

    Kept because "why is my Netflix not showing up" is a question this
    module will be asked, and a detector that can only say yes is very
    hard to argue with.
    """

    key: str
    display: str
    count: int
    reason: str
    occurrences: tuple[Transaction, ...] = field(default_factory=tuple)


TOO_FEW: Final = "fewer than three charges"
NO_RHYTHM: Final = "no steady rhythm"
UNSTEADY: Final = "the amount changes every time"


@dataclass(frozen=True, slots=True)
class Found:
    """What a sweep turned up, and what it turned down."""

    series: tuple[Series, ...] = ()
    rejected: tuple[Rejected, ...] = ()

    def by_key(self, key: str) -> Series:
        for item in self.series:
            if item.key == key:
                return item
        raise RecurringError(f"no series for {key!r}")

    def monthly_total(self) -> Money:
        return sum((item.monthly_equivalent for item in self.series), Money.zero())


def find_recurring(
    transactions: Iterable[Transaction],
    *,
    minimum: int = MIN_OCCURRENCES,
    drift: int = DRIFT_DAYS,
    parts: int = TOLERANCE_PARTS,
) -> Found:
    """Every repeating charge in the ledger, biggest monthly cost first."""
    series: list[Series] = []
    rejected: list[Rejected] = []

    for key, rows in sorted(charges_of(transactions).items()):
        display = display_of(rows[0].merchant_raw)
        if len(rows) < minimum:
            rejected.append(Rejected(key, display, len(rows), TOO_FEW, tuple(rows)))
            continue
        cadence = classify([row.purchase_date for row in rows], drift=drift)
        if cadence is None:
            rejected.append(Rejected(key, display, len(rows), NO_RHYTHM, tuple(rows)))
            continue
        levels = levels_of([(row.purchase_date, row.amount) for row in rows], parts=parts)
        if not is_steady(levels, len(rows)):
            rejected.append(Rejected(key, display, len(rows), UNSTEADY, tuple(rows)))
            continue
        series.append(Series(key, display, cadence, tuple(rows), tuple(levels)))

    series.sort(key=lambda item: (-item.monthly_equivalent.agorot, item.display))
    return Found(tuple(series), tuple(rejected))


__all__ = [
    "ACTIVE",
    "DRIFT_DAYS",
    "MAX_STEPS",
    "MIN_OCCURRENCES",
    "NO_RHYTHM",
    "OVERDUE",
    "STOPPED",
    "STOPPED_AFTER",
    "TOLERANCE_PARTS",
    "TOO_FEW",
    "UNSTEADY",
    "Cadence",
    "Found",
    "Level",
    "RecurringError",
    "Rejected",
    "Rise",
    "Series",
    "cadence_of",
    "charges_of",
    "classify",
    "day_drift",
    "expected_dates",
    "find_recurring",
    "is_steady",
    "levels_of",
    "merchant_key",
    "month_steps",
    "same_price",
]
