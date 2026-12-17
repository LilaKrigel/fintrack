"""Who is unlocked, for how long, and what happens when they are not.

There is exactly one object in the application that holds a live data key,
and this is it. Everything else asks the session for repositories and gets
them only while it is unlocked.

Three things here are more than bookkeeping.

**It knows nothing about Qt.** docs/DESIGN.md section 2 puts `session.py` in
`services/` and says the layering is what "would make a phone app possible
later" - a session that owned a `QTimer` would make the lock policy a
property of this window toolkit. So the policy is arithmetic over an
injected clock, and whoever has an event loop is responsible for asking it.
`IdlePolicy.is_expired` can then be checked at every second around the
deadline instead of by waiting.

**Locking drops the key, and the test for that reads the object rather than
trusting this sentence.** `lock` closes the database and clears every
reference the session holds; `tests/ui/test_unlock.py` then walks the
session's own attributes looking for the key bytes and fails if it finds
them.

**A failed unlock is one sentence, always the same one.** The reason lives
here rather than in the view, because the rule is about what the program is
allowed to know out loud and not about how a label is worded: a wrong
passphrase, a path that is not a database, and a path that is not there at
all must be indistinguishable from the keyboard. `Session.unlock` therefore
raises one exception type with one message, and the exception it came from
is attached but never shown.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Final

from fintrack.storage.crypto import KdfParams
from fintrack.storage.db import Database
from fintrack.storage.repositories import Repositories

Clock = Callable[[], datetime]

DEFAULT_IDLE_MINUTES: Final = 10
"""How long the application sits unattended before it locks itself.

docs/DESIGN.md names the setting and not the number. Ten minutes is long
enough to read a report and make a cup of tea, short enough that a laptop
left open in an office is not a ledger on display. The Settings screen
(S49) is where a user changes it.
"""

NEVER: Final = 0
"""An allowed timeout, and the only way to turn auto-lock off. It is a
number the user has to choose rather than a checkbox that quietly defaults
to off."""


class LockReason(StrEnum):
    """Why the session is locked, in words a status bar can show."""

    NEVER_UNLOCKED = "not unlocked yet"
    USER = "you locked it"
    IDLE = "it was left unattended"
    SCREEN_LOCKED = "the screen was locked"
    SLEEPING = "the computer went to sleep"
    SHUTDOWN = "FinTrack is closing"

    @property
    def was_automatic(self) -> bool:
        return self in {LockReason.IDLE, LockReason.SCREEN_LOCKED, LockReason.SLEEPING}


class SessionError(Exception):
    """Something about the session, said out loud."""


class LockedError(SessionError):
    """Asked for the database while it was locked."""


class UnlockFailedError(SessionError):
    """The database did not open.

    One type and one message for every cause. `cause` carries the real
    exception for a log that never reaches the screen - what the user is
    told must not depend on whether the file existed, whether it was a
    FinTrack database, or whether the passphrase was close.
    """

    def __init__(self, cause: BaseException | None = None) -> None:
        super().__init__(UNLOCK_FAILED)
        self.cause = cause


UNLOCK_FAILED: Final = "That did not open the database. Check the passphrase and try again."
"""The only thing a failed unlock ever says.

It mentions no file, no attempt count and no distinction between a wrong
passphrase and a missing database, because each of those is a fact an
attacker at the keyboard would otherwise be handed for free.
"""


# ---------------------------------------------------------------------------
# When to lock
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class IdlePolicy:
    """How long unattended is too long. A value, so it can be compared.

    The unit is minutes, and that is the floor: a timeout short enough to
    fire while somebody was reading is not expressible rather than
    rejected. A guard against it used to sit below and no integer could
    ever trip it.
    """

    minutes: int = DEFAULT_IDLE_MINUTES

    def __post_init__(self) -> None:
        if self.minutes < 0:
            raise ValueError(f"an idle timeout cannot be {self.minutes} minutes")

    @property
    def enabled(self) -> bool:
        return self.minutes > NEVER

    @property
    def timeout(self) -> timedelta:
        return timedelta(minutes=self.minutes)

    def deadline(self, last_activity: datetime) -> datetime | None:
        """When this session locks itself, or nothing if it never does."""
        return last_activity + self.timeout if self.enabled else None

    def is_expired(self, last_activity: datetime, now: datetime) -> bool:
        """At the deadline exactly, it has expired.

        Inclusive because the deadline is the first moment the session has
        been idle for the whole timeout, and a timer that fires on the tick
        should not have to wait another whole second for a `>`.
        """
        due = self.deadline(last_activity)
        return due is not None and now >= due

    def remaining(self, last_activity: datetime, now: datetime) -> timedelta | None:
        """How long is left, never negative, or nothing if it never locks."""
        due = self.deadline(last_activity)
        if due is None:
            return None
        return max(due - now, timedelta(0))


# ---------------------------------------------------------------------------
# The session
# ---------------------------------------------------------------------------


class Session:
    """The one object that holds an open database."""

    def __init__(
        self,
        *,
        policy: IdlePolicy | None = None,
        clock: Clock | None = None,
    ) -> None:
        self.policy = policy if policy is not None else IdlePolicy()
        self._clock: Clock = clock if clock is not None else datetime.now
        self._database: Database | None = None
        self._repositories: Repositories | None = None
        self._path: Path | None = None
        self._last_activity: datetime | None = None
        self._reason: LockReason | None = LockReason.NEVER_UNLOCKED

    # -- what state it is in ----------------------------------------------

    @property
    def is_locked(self) -> bool:
        return self._database is None

    @property
    def path(self) -> Path | None:
        """The database this session is on, whether or not it is open.

        Kept through a lock on purpose: the unlock screen offers the file
        you were last in, and the path is not a secret - it is already on
        the disk the user is looking at.
        """
        return self._path

    @property
    def locked_because(self) -> LockReason | None:
        return self._reason

    @property
    def database(self) -> Database:
        if self._database is None:
            raise LockedError("the database is locked")
        return self._database

    @property
    def repositories(self) -> Repositories:
        if self._repositories is None:
            raise LockedError("the database is locked")
        return self._repositories

    @property
    def last_activity(self) -> datetime | None:
        return self._last_activity

    # -- getting in --------------------------------------------------------

    def unlock(self, path: Path | str, passphrase: str) -> None:
        """Open a database. Slow - the caller runs this off the UI thread."""
        self._adopt(path, lambda: Database.open(path, passphrase))

    def unlock_with_recovery_key(self, path: Path | str, recovery_key: str) -> None:
        self._adopt(path, lambda: Database.open_with_recovery_key(path, recovery_key))

    def create(
        self,
        path: Path | str,
        passphrase: str,
        *,
        params: KdfParams | None = None,
        with_recovery_key: bool = True,
    ) -> str | None:
        """Make a new database and be unlocked on it.

        Returns the recovery key, which exists in readable form at this
        moment and never again. A caller that drops it has thrown away the
        user's only way back in without the passphrase.
        """
        recovery: list[str | None] = []

        def make() -> Database:
            database, key = Database.create(
                path, passphrase, params=params, with_recovery_key=with_recovery_key
            )
            recovery.append(key)
            return database

        self._adopt(path, make)
        return recovery[0] if recovery else None

    def _adopt(self, path: Path | str, open_it: Callable[[], Database]) -> None:
        """Take ownership of a database, or say nothing about why not.

        Any existing session is locked first. Opening a second database
        while the first is still open would leave two live keys in the
        process for no reason anybody asked for.
        """
        if not self.is_locked:
            self.lock(LockReason.USER)
        try:
            database = open_it()
        except Exception as error:
            # Deliberately broad, and deliberately silent about which. See
            # UNLOCK_FAILED: the point is that every cause looks the same.
            raise UnlockFailedError(error) from error
        self._database = database
        self._repositories = Repositories(database)
        self._path = Path(path)
        self._reason = None
        self.touch()

    # -- getting out -------------------------------------------------------

    def lock(self, reason: LockReason = LockReason.USER) -> LockReason:
        """Close the database and let go of everything that could reopen it.

        Safe to call on an already locked session, because the two callers
        that matter - an idle timer and the computer going to sleep - cannot
        know whether the other got there first.
        """
        database = self._database
        self._database = None
        self._repositories = None
        self._last_activity = None
        self._reason = reason
        if database is not None:
            database.close()
        return reason

    # -- being used --------------------------------------------------------

    def touch(self, now: datetime | None = None) -> None:
        """Note that somebody is here. Ignored while locked."""
        if self.is_locked:
            return
        self._last_activity = now if now is not None else self._clock()

    def should_lock(self, now: datetime | None = None) -> bool:
        """Whether this session is past its deadline.

        No `is_locked` check, although both of these read as if they want
        one. `lock` clears the activity stamp, so a locked session has no
        `_last_activity` and the test below already answers for it - the
        extra guard was a condition no mutation could make fail. The
        invariant it leans on has a test of its own.
        """
        if self._last_activity is None:
            return False
        return self.policy.is_expired(self._last_activity, now or self._clock())

    def remaining(self, now: datetime | None = None) -> timedelta | None:
        """How long before this session locks itself, if it will."""
        if self._last_activity is None:
            return None
        return self.policy.remaining(self._last_activity, now or self._clock())

    def lock_if_idle(self, now: datetime | None = None) -> LockReason | None:
        """The whole of auto-lock, for a timer to call on every tick."""
        if not self.should_lock(now):
            return None
        return self.lock(LockReason.IDLE)

    def __repr__(self) -> str:
        """Never the path and never anything derived from the passphrase."""
        return f"<Session {'locked' if self.is_locked else 'unlocked'}>"


__all__ = [
    "DEFAULT_IDLE_MINUTES",
    "NEVER",
    "UNLOCK_FAILED",
    "Clock",
    "IdlePolicy",
    "LockReason",
    "LockedError",
    "Session",
    "SessionError",
    "UnlockFailedError",
]
