"""Things worth telling somebody, and nothing else.

An alerts system has exactly one failure mode that matters. It is not
missing an alert - a missed warning costs what the problem costs. It is
crying wolf: a screen with eleven orange badges on it is a screen
nobody reads, and after a fortnight of that the real warning arrives in
a place the person has stopped looking.

**So every kind has a near-miss it must stay quiet about**, and the
tests are written in pairs for that reason. 79 % of a budget is not an
alert. A second charge from the same shop for a different amount is not
a duplicate. A charge that is large for the ledger but ordinary for
that merchant is not unusual. Each of those is one condition away from
a real alert and each has to be silent.

**Every alert carries a cause**, which is a stable string naming the
thing that is wrong rather than the moment it was noticed. Two sweeps
over the same ledger produce the same cause for the same problem, which
is what makes "do not show me this again" possible at all and what
stops the same overspent category arriving twice because it was found
by two different rules.

**An alert says what to do.** A severity and a sentence without an
action is a worry, not a warning. Where there is nothing to do but look,
the action says so.

**Nothing here reads or writes anything.** Dismissals and snoozes live
in `services/alert_service.py`, because remembering is a question about
storage and deciding is a question about arithmetic, and the day they
share a function is the day neither can be tested on its own.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from enum import StrEnum
from typing import Final

from fintrack.core.budget import CapRow
from fintrack.core.dates import add_months
from fintrack.core.forecast import Forecast, SafeToSpend
from fintrack.core.models import Transaction
from fintrack.core.money import Money
from fintrack.core.reconcile import Reconciliation
from fintrack.core.recurring import OVERDUE, Found, Series


class Kind(StrEnum):
    """What sort of thing went wrong. One per rule, no catch-all."""

    BUDGET_WARNING = "budget_warning"
    BUDGET_EXCEEDED = "budget_exceeded"
    PROJECTED_OVERRUN = "projected_overrun"
    DUPLICATE_CHARGE = "duplicate_charge"
    PRICE_RISE = "price_rise"
    UNUSUAL_AMOUNT = "unusual_amount"
    MISSING_PAYMENT = "missing_payment"
    RECONCILIATION_GAP = "reconciliation_gap"
    UNPARSED_ROWS = "unparsed_rows"
    PROJECTED_NEGATIVE = "projected_negative"


class Severity(StrEnum):
    """How loudly to say it. Four, because three is not enough to
    separate "look at this when you can" from "today"."""

    INFORMATION = "information"
    WARNING = "warning"
    SERIOUS = "serious"
    CRITICAL = "critical"

    @property
    def rank(self) -> int:
        return SEVERITY_ORDER.index(self)


SEVERITY_ORDER: Final = (
    Severity.INFORMATION,
    Severity.WARNING,
    Severity.SERIOUS,
    Severity.CRITICAL,
)

WARNING_PERCENT: Final = 80
"""Where a budget starts being worth mentioning."""

DUPLICATE_DAYS: Final = 3
"""How close two identical charges have to be. Buying the same thing
from the same shop for the same amount twice in three days is nearly
always one purchase imported twice; a month apart it is a habit."""

UNUSUAL_MULTIPLE: Final = 3
"""How many times a merchant's usual charge counts as unusual. Judged
against that merchant's own history, never against the ledger: 900 at
the supermarket is a Friday and 900 at the newsagent is a mistake."""

UNUSUAL_MINIMUM: Final = Money.from_agorot(10000)
"""₪100. Below this, three times usual is three coffees."""

UNUSUAL_HISTORY: Final = 3
"""Charges needed before a merchant has a usual amount at all."""

LOOK: Final = "Have a look"


class AlertError(ValueError):
    """An alert that cannot be built as asked."""


# ---------------------------------------------------------------------------
# One alert
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Alert:
    """Something worth saying, with enough to act on it."""

    kind: Kind
    severity: Severity
    cause: str
    """A stable name for the problem, not for the moment it was found.

    Two sweeps over the same ledger give the same cause for the same
    problem. Dismissals are remembered against this, so it must not
    contain a date the sweep happened on or a figure that drifts.
    """

    title: str
    explanation: str
    action: str = LOOK
    amount: Money | None = None
    when: date | None = None
    transaction_ids: tuple[int, ...] = ()
    account_id: int | None = None
    category_id: int | None = None

    @property
    def sentence(self) -> str:
        money = f" ({self.amount.format()})" if self.amount is not None else ""
        return f"{self.title}{money}: {self.explanation}"


def by_severity(alerts: Iterable[Alert]) -> list[Alert]:
    """Loudest first, then by cause so two runs agree."""
    return sorted(alerts, key=lambda alert: (-alert.severity.rank, alert.cause))


def deduplicated(alerts: Iterable[Alert]) -> list[Alert]:
    """One alert per cause, keeping the loudest.

    Two rules can notice the same thing - a category both over its cap
    and projected to overrun - and a person should be told once, by the
    one that matters more.
    """
    best: dict[str, Alert] = {}
    for alert in alerts:
        seen = best.get(alert.cause)
        if seen is None or alert.severity.rank > seen.severity.rank:
            best[alert.cause] = alert
    return by_severity(best.values())


# ---------------------------------------------------------------------------
# Budgets
# ---------------------------------------------------------------------------


def budget_alerts(rows: Iterable[CapRow]) -> list[Alert]:
    """A cap nearing, a cap passed, or a cap that will be passed.

    Three separate kinds rather than one with a level, because the
    actions differ: at 80 % you slow down, past 100 % you decide what to
    move, and a projected overrun with money still in the envelope is a
    question about the rest of the month.
    """
    found: list[Alert] = []
    for row in rows:
        if row.allowed.is_zero:
            continue
        cause = f"budget:{row.period.start.isoformat()}:{row.category_id}"
        if row.is_over:
            found.append(
                Alert(
                    kind=Kind.BUDGET_EXCEEDED,
                    severity=Severity.SERIOUS,
                    cause=cause,
                    title=f"{row.name} is over budget",
                    explanation=(
                        f"{abs(row.remaining).format()} more than the "
                        f"{row.allowed.format()} set for {row.period}"
                    ),
                    action="Move money to this category or cut back",
                    amount=abs(row.remaining),
                    category_id=row.category_id,
                )
            )
        elif row.used_percent >= WARNING_PERCENT:
            found.append(
                Alert(
                    kind=Kind.BUDGET_WARNING,
                    severity=Severity.WARNING,
                    cause=cause,
                    title=f"{row.name} is at {row.used_percent}%",
                    explanation=f"{row.remaining.format()} left of {row.allowed.format()}",
                    action="Keep an eye on this one",
                    amount=row.remaining,
                    category_id=row.category_id,
                )
            )
        elif row.pace.will_overrun:
            found.append(
                Alert(
                    kind=Kind.PROJECTED_OVERRUN,
                    severity=Severity.INFORMATION,
                    cause=f"pace:{row.period.start.isoformat()}:{row.category_id}",
                    title=f"{row.name} is on course to overrun",
                    explanation=row.pace.sentence,
                    action="Slow down or raise the cap",
                    amount=row.pace.overrun_by,
                    category_id=row.category_id,
                )
            )
    return found


# ---------------------------------------------------------------------------
# Duplicate charges
# ---------------------------------------------------------------------------


def duplicate_alerts(
    transactions: Sequence[Transaction], *, within: int = DUPLICATE_DAYS
) -> list[Alert]:
    """The same amount from the same shop twice in a few days.

    Nearly always one purchase imported twice, or a till that charged
    twice. A month apart it is a habit, which is why the window is
    short and is the thing the near-miss test moves.
    """
    found: list[Alert] = []
    rows = [row for row in transactions if row.amount.is_negative]
    for index, earlier in enumerate(rows):
        for later in rows[index + 1 :]:
            if earlier.merchant_raw != later.merchant_raw:
                continue
            if earlier.amount != later.amount:
                continue
            apart = abs((later.purchase_date - earlier.purchase_date).days)
            if apart > within:
                continue
            found.append(
                Alert(
                    kind=Kind.DUPLICATE_CHARGE,
                    severity=Severity.WARNING,
                    cause=f"duplicate:{_pair(earlier, later)}",
                    title=f"{earlier.merchant_raw} charged twice",
                    explanation=_twice(earlier, later),
                    action="Check the receipt, then delete one if it is a duplicate",
                    amount=abs(earlier.amount),
                    when=later.purchase_date,
                    transaction_ids=_ids(earlier, later),
                )
            )
    return found


def _twice(earlier: Transaction, later: Transaction) -> str:
    """How the pair reads, which depends on whether it is one day or two.

    Built as a sentence rather than a template with two dates in it. A
    till that charges twice charges twice on the same day, and the
    template said "on 2026-03-01 and again on 2026-03-01" - which is
    true, reads as a mistake in the program, and is the commonest case
    of the two.
    """
    amount = abs(earlier.amount).format()
    first = earlier.purchase_date.isoformat()
    if earlier.purchase_date == later.purchase_date:
        return f"{amount} twice on {first}"
    return f"{amount} on {first} and again on {later.purchase_date.isoformat()}"


def _pair(earlier: Transaction, later: Transaction) -> str:
    return ":".join(sorted((earlier.identity_hash, later.identity_hash)))


def _ids(*rows: Transaction) -> tuple[int, ...]:
    return tuple(row.id for row in rows if row.id is not None)


# ---------------------------------------------------------------------------
# Subscriptions
# ---------------------------------------------------------------------------


def price_rise_alerts(found: Found) -> list[Alert]:
    """A subscription that went up, once per rise.

    Only the latest rise of each series: a service that has gone up
    three times over four years is one conversation, not three, and the
    old ones are history rather than news.

    There is no "too small to mention" threshold here, and there was
    one until a test showed it could never fire. S30 only splits a
    price into two levels when the charges differ by more than a tenth,
    so every rise that reaches this function is already more than a
    tenth - a second threshold below that would be a dial nothing could
    turn.
    """
    alerts: list[Alert] = []
    for series in found.series:
        if not series.rises:
            continue
        rise = series.rises[-1]
        alerts.append(
            Alert(
                kind=Kind.PRICE_RISE,
                severity=Severity.INFORMATION,
                cause=f"rise:{series.key}:{rise.when.isoformat()}",
                title=f"{series.display} went up",
                explanation=rise.sentence,
                action="Decide whether it is still worth it",
                amount=rise.by,
                when=rise.when,
            )
        )
    return alerts


def missing_payment_alerts(found: Found, *, today: date) -> list[Alert]:
    """A charge with a history that has not arrived.

    An overdue series, not a stopped one: once it has been quiet for
    two cadences it is cancelled rather than late, and telling somebody
    their gym membership is overdue six months after they left it is
    the kind of noise that gets an alerts screen ignored.
    """
    alerts: list[Alert] = []
    for series in found.series:
        if series.state(today) != OVERDUE:
            continue
        due = _first_missed(series)
        alerts.append(
            Alert(
                kind=Kind.MISSING_PAYMENT,
                severity=Severity.WARNING,
                cause=f"missing:{series.key}:{due.isoformat()}",
                title=f"{series.display} has not come out",
                explanation=(
                    f"{abs(series.amount).format()} was expected on "
                    f"{due.isoformat()} and has not arrived"
                ),
                action="Check the account, or mark the subscription cancelled",
                amount=abs(series.amount),
                when=due,
            )
        )
    return alerts


def _first_missed(series: Series) -> date:
    """The date this series was due and nothing came.

    One cadence after the last charge, and no search is needed: a
    series is only `OVERDUE` between one cadence and two, so that date
    is both the first one missed and the only one.
    """
    return add_months(series.last_seen, series.cadence.months)


# ---------------------------------------------------------------------------
# Unusual amounts
# ---------------------------------------------------------------------------


def usual_amount(charges: Sequence[Money]) -> Money:
    """What this merchant normally costs: the middle charge, not the mean.

    A median, because one 3,000 purchase drags a mean up far enough to
    hide the next one - and hiding the next one is the entire failure
    this rule exists to prevent.
    """
    if not charges:
        raise AlertError("a merchant with no charges has no usual amount")
    ordered = sorted(abs(amount).agorot for amount in charges)
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return Money.from_agorot(ordered[middle])
    return Money.from_agorot((ordered[middle - 1] + ordered[middle]) // 2)


def unusual_alerts(
    transactions: Sequence[Transaction],
    *,
    multiple: int = UNUSUAL_MULTIPLE,
    minimum: Money = UNUSUAL_MINIMUM,
    history: int = UNUSUAL_HISTORY,
) -> list[Alert]:
    """A charge far larger than that merchant's own usual one.

    Against the merchant's history and never against the ledger: 900 at
    the supermarket is a Friday and 900 at the newsagent is a mistake,
    and a rule that only knew the ledger could not tell those apart.
    """
    grouped: dict[str, list[Transaction]] = {}
    for row in transactions:
        if row.amount.is_negative:
            grouped.setdefault(row.merchant_raw, []).append(row)

    alerts: list[Alert] = []
    for name, rows in sorted(grouped.items()):
        if len(rows) <= history:
            continue
        for row in rows:
            others = [other.amount for other in rows if other is not row]
            usual = usual_amount(others)
            if abs(row.amount) < minimum:
                continue
            if abs(row.amount).agorot < usual.agorot * multiple:
                continue
            alerts.append(
                Alert(
                    kind=Kind.UNUSUAL_AMOUNT,
                    severity=Severity.WARNING,
                    cause=f"unusual:{row.identity_hash}",
                    title=f"{name} charged more than usual",
                    explanation=(
                        f"{abs(row.amount).format()} against a usual "
                        f"{usual.format()} over {len(others)} other charges"
                    ),
                    action="Check it is right",
                    amount=abs(row.amount),
                    when=row.purchase_date,
                    transaction_ids=_ids(row),
                )
            )
    return alerts


# ---------------------------------------------------------------------------
# Reconciliation and imports
# ---------------------------------------------------------------------------


def reconciliation_alerts(results: Iterable[Reconciliation]) -> list[Alert]:
    """A statement that does not match the ledger.

    Only the window that broke. S18 already distinguishes a gap that
    started here from one inherited from an earlier statement, and
    reporting both would tell somebody about one missing row in March
    every month for the rest of the year.
    """
    alerts: list[Alert] = []
    for result in results:
        if result.is_clean or result.is_inherited:
            continue
        alerts.append(
            Alert(
                kind=Kind.RECONCILIATION_GAP,
                severity=Severity.SERIOUS,
                cause=f"gap:{result.account_id}:{result.as_of.isoformat()}",
                title="A statement does not match",
                explanation=(
                    f"{result.window_gap.format()} unaccounted for by "
                    f"{result.as_of.isoformat()}"
                    + (f"; {result.causes[0].explanation}" if result.causes else "")
                ),
                action="Reconcile the account",
                amount=result.window_gap,
                when=result.as_of,
                account_id=result.account_id,
            )
        )
    return alerts


def unparsed_alerts(batches: Mapping[str, int]) -> list[Alert]:
    """Rows an import could not read, by file.

    Serious rather than a warning: a row that was not read is money the
    ledger does not know about, and every total on every screen is
    quietly wrong until somebody looks.
    """
    return [
        Alert(
            kind=Kind.UNPARSED_ROWS,
            severity=Severity.SERIOUS,
            cause=f"unparsed:{name}",
            title=f"{count} row{'s' if count != 1 else ''} could not be read",
            explanation=f"in {name}",
            action="Open the import and map the missing columns",
        )
        for name, count in sorted(batches.items())
        if count > 0
    ]


# ---------------------------------------------------------------------------
# The forecast
# ---------------------------------------------------------------------------


def forecast_alerts(forecast: Forecast, safe: SafeToSpend) -> list[Alert]:
    """The balance going under, and the commitments not fitting in it."""
    alerts: list[Alert] = []
    if forecast.goes_negative:
        when, lowest = forecast.lowest
        alerts.append(
            Alert(
                kind=Kind.PROJECTED_NEGATIVE,
                severity=Severity.CRITICAL,
                cause=f"negative:{forecast.today.isoformat()}:{when.isoformat()}",
                title="The balance is projected to go under",
                explanation=f"{lowest.format()} on {when.isoformat()}",
                action="Move money across, or put something off",
                amount=lowest,
                when=when,
            )
        )
    if safe.is_short:
        alerts.append(
            Alert(
                kind=Kind.PROJECTED_NEGATIVE,
                severity=Severity.SERIOUS,
                cause=f"short:{forecast.today.isoformat()}",
                title="More is committed than there is",
                explanation=safe.sentence,
                action="Move money across, or put something off",
                amount=safe.shortfall,
                when=safe.horizon,
            )
        )
    return alerts


# ---------------------------------------------------------------------------
# All of it
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Sweep:
    """Everything a sweep was given. Any of it may be left out."""

    caps: Sequence[CapRow] = ()
    transactions: Sequence[Transaction] = ()
    recurring: Found | None = None
    reconciliations: Sequence[Reconciliation] = ()
    unparsed: Mapping[str, int] = field(default_factory=dict)
    forecast: Forecast | None = None
    safe: SafeToSpend | None = None


def sweep(source: Sweep, *, today: date) -> list[Alert]:
    """Every rule, over whatever was supplied, loudest first.

    Deduplicated by cause: two rules can notice the same thing and a
    person should be told once, by the one that matters more.
    """
    alerts: list[Alert] = []
    alerts.extend(budget_alerts(source.caps))
    alerts.extend(duplicate_alerts(source.transactions))
    alerts.extend(unusual_alerts(source.transactions))
    if source.recurring is not None:
        alerts.extend(price_rise_alerts(source.recurring))
        alerts.extend(missing_payment_alerts(source.recurring, today=today))
    alerts.extend(reconciliation_alerts(source.reconciliations))
    alerts.extend(unparsed_alerts(source.unparsed))
    if source.forecast is not None and source.safe is not None:
        alerts.extend(forecast_alerts(source.forecast, source.safe))
    return deduplicated(alerts)


def snooze_until(today: date, *, days: int = 7) -> date:
    """When a snoozed alert comes back.

    A week by default, which is long enough to stop an alert being a
    nag and short enough that nothing important is lost in it. It takes
    no alert: nothing about which alert it is changes the answer, and a
    parameter the body never reads is a lie about what the function
    depends on.
    """
    if days < 1:
        raise AlertError("a snooze lasts at least a day")
    return today + timedelta(days=days)


__all__ = [
    "DUPLICATE_DAYS",
    "LOOK",
    "SEVERITY_ORDER",
    "UNUSUAL_HISTORY",
    "UNUSUAL_MINIMUM",
    "UNUSUAL_MULTIPLE",
    "WARNING_PERCENT",
    "Alert",
    "AlertError",
    "Kind",
    "Severity",
    "Sweep",
    "budget_alerts",
    "by_severity",
    "deduplicated",
    "duplicate_alerts",
    "forecast_alerts",
    "missing_payment_alerts",
    "price_rise_alerts",
    "reconciliation_alerts",
    "snooze_until",
    "sweep",
    "unparsed_alerts",
    "unusual_alerts",
    "usual_amount",
]
