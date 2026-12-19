"""Remembering which alerts a person has already dealt with.

`core/alerts.py` decides what is wrong. This decides what to show,
which is a different question: an alert that is right and has been
dismissed is not something to put on the screen again, and an alerts
screen that forgets is worse than no alerts screen at all - it trains
people to ignore it, and then the one that matters arrives somewhere
nobody is looking.

**Dismissal is keyed on the cause, not on the alert.** Alerts are
rebuilt from the ledger every sweep, so the object a person dismissed
no longer exists by the time they look again. The cause does: it names
the problem rather than the moment it was found, which is why
`core/alerts.py` is careful not to put a sweep date or a drifting
figure in one.

**A dismissal is per occurrence, not per kind.** Dismissing "the
supermarket charged twice on the 3rd" must not silence the next
duplicate. That is the cause string doing its work, and the test for
it dismisses one duplicate and checks the other still shows.

**A snooze is a dismissal with a date on it**, and the two are one
record rather than two mechanisms. The difference is whether `until`
is set, which keeps "show me this again on Monday" from being a second
code path that can disagree with the first about what is hidden.

**Storage is a protocol, and the only implementation here keeps it in
memory.** `transaction` and `account` have tables; alert state does
not, so a dismissal currently lasts as long as the window is open. The
protocol is what a durable store will have to satisfy, and the gap is
recorded against S03 and S07 in docs/BUILD_PLAN.md rather than papered
over with a half-table here.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Final, Protocol

from fintrack.core.alerts import Alert, Severity, Sweep, by_severity, snooze_until
from fintrack.core.alerts import sweep as run_sweep

SNOOZE_DAYS: Final = 7


class AlertServiceError(ValueError):
    """A dismissal that cannot be recorded as asked."""


@dataclass(frozen=True, slots=True)
class Dismissal:
    """One alert a person has dealt with, and whether it comes back."""

    cause: str
    on: date
    until: date | None = None
    """`None` for good. A date means a snooze, and the alert returns
    on it."""

    note: str | None = None

    def hides(self, cause: str, today: date) -> bool:
        if cause != self.cause:
            return False
        return self.until is None or today < self.until

    @property
    def is_snooze(self) -> bool:
        return self.until is not None


class DismissalStore(Protocol):
    """What a durable store will have to do.

    Deliberately small: three methods, none of which knows what an
    alert is. Everything above this line works in causes.
    """

    def all(self) -> Sequence[Dismissal]: ...

    def add(self, dismissal: Dismissal) -> None: ...

    def remove(self, cause: str) -> bool: ...


@dataclass
class MemoryStore:
    """The only store there is yet. Lasts as long as the window.

    A dictionary rather than a list so that dismissing the same cause
    twice is one record - a person clicking twice is not two decisions,
    and two records would make `remove` a question about which.
    """

    records: dict[str, Dismissal] = field(default_factory=dict)

    def all(self) -> Sequence[Dismissal]:
        return tuple(self.records.values())

    def add(self, dismissal: Dismissal) -> None:
        self.records[dismissal.cause] = dismissal

    def remove(self, cause: str) -> bool:
        return self.records.pop(cause, None) is not None


# ---------------------------------------------------------------------------
# The service
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Shown:
    """What a sweep came to, after what the person has already said."""

    alerts: tuple[Alert, ...] = ()
    hidden: tuple[Alert, ...] = ()

    @property
    def count(self) -> int:
        return len(self.alerts)

    def of_severity(self, severity: Severity) -> tuple[Alert, ...]:
        return tuple(alert for alert in self.alerts if alert.severity is severity)

    @property
    def loudest(self) -> Severity | None:
        """What the badge on the screen should say, or nothing at all."""
        if not self.alerts:
            return None
        return max((alert.severity for alert in self.alerts), key=lambda item: item.rank)


class AlertService:
    """Runs a sweep and takes off what the person has dealt with."""

    def __init__(self, store: DismissalStore | None = None) -> None:
        self._store: DismissalStore = store if store is not None else MemoryStore()

    @property
    def store(self) -> DismissalStore:
        return self._store

    # -- deciding ---------------------------------------------------------

    def current(self, source: Sweep, *, today: date) -> Shown:
        """Sweep, then hide what has been dismissed or snoozed."""
        return self.filter(run_sweep(source, today=today), today=today)

    def filter(self, alerts: Iterable[Alert], *, today: date) -> Shown:
        """Split a list of alerts into shown and hidden.

        Separate from `current` so that a caller holding alerts from
        somewhere else - a test, or a sweep it ran itself - gets the
        same rule rather than a second one that might drift from it.
        """
        dismissals = list(self._store.all())
        shown: list[Alert] = []
        hidden: list[Alert] = []
        for alert in alerts:
            bucket = hidden if any(item.hides(alert.cause, today) for item in dismissals) else shown
            bucket.append(alert)
        return Shown(tuple(by_severity(shown)), tuple(by_severity(hidden)))

    # -- remembering ------------------------------------------------------

    def dismiss(self, alert: Alert, *, today: date, note: str | None = None) -> Dismissal:
        """Hide this problem for good."""
        record = Dismissal(cause=alert.cause, on=today, note=note)
        self._store.add(record)
        return record

    def snooze(self, alert: Alert, *, today: date, days: int = SNOOZE_DAYS) -> Dismissal:
        """Hide this problem until a date.

        The same record as a dismissal with `until` filled in, so there
        is one answer to "is this hidden" rather than two that can
        disagree.
        """
        record = Dismissal(cause=alert.cause, on=today, until=snooze_until(today, days=days))
        self._store.add(record)
        return record

    def restore(self, alert: Alert) -> bool:
        """Undo a dismissal. Returns whether there was one."""
        return self._store.remove(alert.cause)

    def restore_cause(self, cause: str) -> bool:
        return self._store.remove(cause)

    def is_hidden(self, alert: Alert, *, today: date) -> bool:
        return any(item.hides(alert.cause, today) for item in self._store.all())

    def dismissals(self) -> list[Dismissal]:
        """Everything the person has dealt with, newest first."""
        return sorted(self._store.all(), key=lambda item: (item.on, item.cause), reverse=True)

    def expired(self, *, today: date) -> list[Dismissal]:
        """Snoozes whose date has come round.

        Not removed automatically: a stale record hides nothing, and
        tidying is a job for whatever owns the table when there is one.
        """
        return [
            item for item in self._store.all() if item.until is not None and today >= item.until
        ]

    def extend(self, dismissal: Dismissal, *, days: int) -> Dismissal:
        """Push a snooze further out, keeping the day it was first made."""
        if dismissal.until is None:
            raise AlertServiceError("a dismissal for good has nothing to extend")
        if days < 1:
            raise AlertServiceError("a snooze lasts at least a day")
        record = replace(dismissal, until=snooze_until(dismissal.until, days=days))
        self._store.add(record)
        return record


__all__ = [
    "SNOOZE_DAYS",
    "AlertService",
    "AlertServiceError",
    "Dismissal",
    "DismissalStore",
    "MemoryStore",
    "Shown",
]
