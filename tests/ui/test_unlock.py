"""Tests for the unlock screen and the session (work package S42).

The build plan asks for four: a correct and a wrong passphrase, a UI thread
that stays responsive during derivation, auto-lock timing, and locking
clearing the key. They are all here, and three of them are tested in a way
worth describing.

**The key is looked for, not assumed gone.** `test_locking_clears_the_key`
walks the session's own object graph after `lock()` and fails if the data
key's bytes are reachable from it. A test that asserted `session.database is
None` would pass on an implementation that kept the key in a second
attribute.

**Responsiveness is proved while the work is in flight.** A session that
blocks on an event the test holds is unlocked on a worker thread; while it
is definitely inside derivation, the main thread's timer is counted. A test
that merely waited for the worker to finish would pass on a `QThread` that
secretly ran on the UI thread.

**Auto-lock is arithmetic plus one real timer.** The clock is injected, so
the deadline is checked at the second either side of it rather than by
waiting a minute; and then a real `QTimer` is run once, to prove that
something is actually asking.

The neutral message gets the attention it deserves. Every way an unlock can
fail - wrong passphrase, a folder that is not a database, a path that is not
there, a damaged keyring - has to produce the *same string*, and the test
collects them and compares the set.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt, QTimer
from PySide6.QtGui import QKeyEvent, QMouseEvent, QPaintEvent, QPixmap
from PySide6.QtWidgets import QApplication, QWidget

from fintrack.services.session import (
    DEFAULT_IDLE_MINUTES,
    NEVER,
    UNLOCK_FAILED,
    IdlePolicy,
    LockedError,
    LockReason,
    Session,
    UnlockFailedError,
)
from fintrack.storage.crypto import KdfParams
from fintrack.storage.db import Database
from fintrack.ui.theme import ThemeManager, tokens
from fintrack.ui.views.unlock import (
    NOT_A_DATABASE,
    PATH_KEY,
    PBT_APMSUSPEND,
    RESTORE_UNAVAILABLE,
    WATCHED_EVENTS,
    WM_POWERBROADCAST,
    WM_WTSSESSION_CHANGE,
    WRITE_IT_DOWN,
    WTS_SESSION_LOCK,
    AutoLock,
    CreateWorker,
    Mode,
    NoMemory,
    SettingsPath,
    SystemLockWatcher,
    UnlockView,
    UnlockWorker,
    reason_for_windows_message,
)

FAST = KdfParams(time_cost=1, memory_cost=8, parallelism=1)
PASSPHRASE = "correct horse battery staple"
WRONG = "incorrect horse battery staple"
NOON = datetime(2026, 12, 17, 12, 0, 0)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


class FakeClock:
    """A clock the test moves by hand."""

    def __init__(self, start: datetime = NOON) -> None:
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs: float) -> datetime:
        self.now += timedelta(**kwargs)
        return self.now


@pytest.fixture
def database_path(tmp_path: Path) -> Path:
    path = tmp_path / "T.fintrack"
    database, _ = Database.create(path, PASSPHRASE, params=FAST)
    database.close()
    return path


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def session(clock: FakeClock) -> Iterator[Session]:
    live = Session(clock=clock)
    try:
        yield live
    finally:
        live.lock(LockReason.SHUTDOWN)


@pytest.fixture
def ui(qapp: QApplication) -> Iterator[QApplication]:
    sheet, palette, font = qapp.styleSheet(), qapp.palette(), qapp.font()
    direction = qapp.layoutDirection()
    ThemeManager(qapp)
    try:
        yield qapp
    finally:
        qapp.setStyleSheet(sheet)
        qapp.setPalette(palette)
        qapp.setFont(font)
        qapp.setLayoutDirection(direction)


def mouse_move() -> QMouseEvent:
    return QMouseEvent(
        QEvent.Type.MouseMove,
        QPointF(1, 1),
        QPointF(1, 1),
        Qt.MouseButton.NoButton,
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )


def reaches(start: object, needle: bytes | str, depth: int = 4) -> bool:
    """Whether `needle` is reachable from `start` within `depth` hops.

    Walks attributes, mappings and sequences. Used to ask the session
    whether it is still holding a key, rather than taking its word.
    """
    seen: set[int] = set()

    def walk(value: object, left: int) -> bool:
        if left < 0 or id(value) in seen:
            return False
        seen.add(id(value))
        if isinstance(value, bytes | bytearray | str) and value == needle:
            return True
        if isinstance(value, bytes | bytearray | str | int | float | type(None)):
            return False
        if isinstance(value, dict):
            return any(walk(item, left - 1) for item in (*value.keys(), *value.values()))
        if isinstance(value, list | tuple | set | frozenset):
            return any(walk(item, left - 1) for item in value)
        contents = getattr(value, "__dict__", None)
        if contents is not None:
            return any(walk(item, left - 1) for item in contents.values())
        slots = getattr(type(value), "__slots__", ())
        return any(
            walk(getattr(value, name, None), left - 1) for name in slots if isinstance(name, str)
        )

    return walk(start, depth)


# ---------------------------------------------------------------------------
# The idle policy, as arithmetic
# ---------------------------------------------------------------------------


def test_the_default_timeout_is_a_number_somebody_chose() -> None:
    assert IdlePolicy().minutes == DEFAULT_IDLE_MINUTES
    assert IdlePolicy().enabled


def test_it_has_not_expired_a_second_before_the_deadline() -> None:
    policy = IdlePolicy(1)
    assert not policy.is_expired(NOON, NOON + timedelta(seconds=59))


def test_it_has_expired_at_the_deadline_exactly() -> None:
    """Inclusive: the deadline is the first moment the session has been idle
    for the whole timeout, and a timer firing on the tick should not have to
    wait another whole second for a `>`."""
    policy = IdlePolicy(1)
    assert policy.is_expired(NOON, NOON + timedelta(seconds=60))


def test_never_means_never() -> None:
    policy = IdlePolicy(NEVER)
    assert not policy.enabled
    assert policy.deadline(NOON) is None
    assert not policy.is_expired(NOON, NOON + timedelta(days=365))
    assert policy.remaining(NOON, NOON) is None


def test_the_shortest_timeout_anybody_can_ask_for_is_a_minute() -> None:
    """The unit is minutes, so a timeout short enough to fire while
    somebody was reading is not expressible rather than rejected."""
    assert IdlePolicy(1).timeout == timedelta(minutes=1)


def test_a_negative_timeout_is_refused() -> None:
    with pytest.raises(ValueError, match="cannot be"):
        IdlePolicy(-1)


def test_time_left_never_goes_negative() -> None:
    """A session three hours past its deadline has none left, not minus
    three hours - a countdown is the only thing that reads this."""
    policy = IdlePolicy(1)
    assert policy.remaining(NOON, NOON + timedelta(hours=3)) == timedelta(0)


def test_time_left_counts_down() -> None:
    policy = IdlePolicy(10)
    assert policy.remaining(NOON, NOON + timedelta(minutes=4)) == timedelta(minutes=6)


def test_automatic_locks_are_told_apart_from_deliberate_ones() -> None:
    """The status bar says something different for "you locked it" than for
    "it locked itself", and the difference has to be in the reason."""
    assert LockReason.IDLE.was_automatic
    assert LockReason.SCREEN_LOCKED.was_automatic
    assert LockReason.SLEEPING.was_automatic
    assert not LockReason.USER.was_automatic
    assert not LockReason.NEVER_UNLOCKED.was_automatic


# ---------------------------------------------------------------------------
# The session
# ---------------------------------------------------------------------------


def test_a_new_session_is_locked_and_says_why(session: Session) -> None:
    assert session.is_locked
    assert session.locked_because is LockReason.NEVER_UNLOCKED
    assert session.path is None


def test_the_right_passphrase_opens_it(session: Session, database_path: Path) -> None:
    session.unlock(database_path, PASSPHRASE)

    assert not session.is_locked
    assert session.locked_because is None
    assert session.path == database_path
    assert session.repositories.accounts.list_all() == []


def test_the_wrong_passphrase_does_not(session: Session, database_path: Path) -> None:
    with pytest.raises(UnlockFailedError):
        session.unlock(database_path, WRONG)

    assert session.is_locked


def test_asking_a_locked_session_for_the_database_is_an_error(session: Session) -> None:
    with pytest.raises(LockedError):
        _ = session.database
    with pytest.raises(LockedError):
        _ = session.repositories


def test_every_way_of_failing_says_exactly_the_same_thing(
    session: Session, database_path: Path, tmp_path: Path
) -> None:
    """The whole point. A wrong passphrase, a folder that is not a database,
    a path that is not there and a keyring that has been deleted must be
    indistinguishable from the keyboard."""
    not_a_database = tmp_path / "ordinary"
    not_a_database.mkdir()
    gutted = tmp_path / "G.fintrack"
    database, _ = Database.create(gutted, PASSPHRASE, params=FAST)
    database.close()
    (gutted / "keyring.json").unlink()

    said: set[str] = set()
    for path, passphrase in (
        (database_path, WRONG),
        (not_a_database, PASSPHRASE),
        (tmp_path / "nothing-here.fintrack", PASSPHRASE),
        (gutted, PASSPHRASE),
    ):
        with pytest.raises(UnlockFailedError) as caught:
            session.unlock(path, passphrase)
        said.add(str(caught.value))

    assert said == {UNLOCK_FAILED}


def test_the_message_names_no_file_and_counts_no_attempts() -> None:
    lowered = UNLOCK_FAILED.lower()
    for leak in ("exist", "found", "attempt", "remaining", "wrong passphrase", "file"):
        assert leak not in lowered


def test_the_real_cause_is_carried_but_not_shown(session: Session, database_path: Path) -> None:
    """For a log that never reaches the screen."""
    with pytest.raises(UnlockFailedError) as caught:
        session.unlock(database_path, WRONG)

    assert caught.value.cause is not None
    assert str(caught.value) == UNLOCK_FAILED


def test_locking_clears_the_key_from_the_session(session: Session, database_path: Path) -> None:
    """Looked for, not assumed. A test asserting `database is None` would
    pass on an implementation that kept the key in a second attribute."""
    session.unlock(database_path, PASSPHRASE)
    key = bytes.fromhex(session.database.data_key_hex)
    assert reaches(session, key), "the test cannot find the key it is about to look for"

    session.lock()

    assert session.is_locked
    assert not reaches(session, key)


def test_the_session_never_holds_the_passphrase(session: Session, database_path: Path) -> None:
    session.unlock(database_path, PASSPHRASE)

    assert not reaches(session, PASSPHRASE)


def test_the_path_survives_a_lock(session: Session, database_path: Path) -> None:
    """The unlock screen offers the file you were last in, and the path is
    not a secret - it is already on the disk the user is looking at."""
    session.unlock(database_path, PASSPHRASE)
    session.lock()

    assert session.path == database_path


def test_locking_forgets_when_you_were_last_here(session: Session, database_path: Path) -> None:
    """The invariant `should_lock` and `remaining` lean on, now that
    neither of them checks `is_locked` for itself."""
    session.unlock(database_path, PASSPHRASE)
    session.touch()
    assert session.last_activity is not None

    session.lock()

    assert session.last_activity is None
    assert not session.should_lock()
    assert session.remaining() is None


def test_locking_twice_is_not_an_error(session: Session, database_path: Path) -> None:
    """An idle timer and a machine going to sleep cannot know which of them
    got there first."""
    session.unlock(database_path, PASSPHRASE)
    session.lock(LockReason.IDLE)
    session.lock(LockReason.SLEEPING)

    assert session.is_locked


def test_locking_says_why(session: Session, database_path: Path) -> None:
    session.unlock(database_path, PASSPHRASE)

    assert session.lock(LockReason.SLEEPING) is LockReason.SLEEPING
    assert session.locked_because is LockReason.SLEEPING


def test_opening_a_second_database_closes_the_first(
    session: Session, database_path: Path, tmp_path: Path
) -> None:
    """Two live keys in the process is one more than anybody asked for."""
    second = tmp_path / "S.fintrack"
    other, _ = Database.create(second, PASSPHRASE, params=FAST)
    other.close()
    session.unlock(database_path, PASSPHRASE)
    first = session.database
    first_key = bytes.fromhex(first.data_key_hex)

    session.unlock(second, PASSPHRASE)

    assert session.path == second
    assert not reaches(session, first_key)
    assert first.is_closed, "the first database's connections were left open"


def test_creating_a_database_unlocks_it_and_hands_back_the_recovery_key(
    session: Session, tmp_path: Path
) -> None:
    recovery = session.create(tmp_path / "N.fintrack", PASSPHRASE, params=FAST)

    assert recovery
    assert not session.is_locked
    assert session.repositories.accounts.list_all() == []


def test_the_recovery_key_opens_it(session: Session, tmp_path: Path) -> None:
    path = tmp_path / "N.fintrack"
    recovery = session.create(path, PASSPHRASE, params=FAST)
    assert recovery is not None
    session.lock()

    session.unlock_with_recovery_key(path, recovery)

    assert not session.is_locked


def test_a_failed_create_leaves_the_session_locked(session: Session, database_path: Path) -> None:
    with pytest.raises(UnlockFailedError):
        session.create(database_path, PASSPHRASE, params=FAST)

    assert session.is_locked


def test_the_session_does_not_print_its_path(session: Session, database_path: Path) -> None:
    """A repr lands in logs and tracebacks, where a path is a fact about
    somebody's disk that nothing here needs to publish."""
    session.unlock(database_path, PASSPHRASE)

    assert str(database_path) not in repr(session)
    assert "unlocked" in repr(session)


# ---------------------------------------------------------------------------
# Auto-lock
# ---------------------------------------------------------------------------


def test_activity_is_noted_on_unlock(
    session: Session, database_path: Path, clock: FakeClock
) -> None:
    session.unlock(database_path, PASSPHRASE)

    assert session.last_activity == clock.now


def test_it_does_not_lock_before_the_timeout(database_path: Path, clock: FakeClock) -> None:
    session = Session(policy=IdlePolicy(1), clock=clock)
    session.unlock(database_path, PASSPHRASE)

    clock.advance(seconds=59)

    assert session.lock_if_idle() is None
    assert not session.is_locked


def test_it_locks_at_the_timeout(database_path: Path, clock: FakeClock) -> None:
    session = Session(policy=IdlePolicy(1), clock=clock)
    session.unlock(database_path, PASSPHRASE)

    clock.advance(seconds=60)

    assert session.lock_if_idle() is LockReason.IDLE
    assert session.is_locked
    assert session.locked_because is LockReason.IDLE


def test_using_it_puts_the_clock_back(database_path: Path, clock: FakeClock) -> None:
    session = Session(policy=IdlePolicy(1), clock=clock)
    session.unlock(database_path, PASSPHRASE)

    clock.advance(seconds=59)
    session.touch()
    clock.advance(seconds=59)

    assert session.lock_if_idle() is None


def test_a_session_set_to_never_does_not_lock_itself(database_path: Path, clock: FakeClock) -> None:
    session = Session(policy=IdlePolicy(NEVER), clock=clock)
    session.unlock(database_path, PASSPHRASE)

    clock.advance(days=30)

    assert session.lock_if_idle() is None
    assert not session.is_locked


def test_a_locked_session_does_not_lock_again(session: Session) -> None:
    assert not session.should_lock()
    assert session.remaining() is None


def test_touching_a_locked_session_does_nothing(session: Session) -> None:
    session.touch()

    assert session.last_activity is None


def test_the_timer_asks_the_session(
    ui: QApplication, database_path: Path, clock: FakeClock
) -> None:
    session = Session(policy=IdlePolicy(1), clock=clock)
    session.unlock(database_path, PASSPHRASE)
    auto = AutoLock(session)
    seen: list[object] = []
    auto.locked.connect(seen.append)

    assert auto.check() is None
    clock.advance(seconds=60)

    assert auto.check() is LockReason.IDLE
    assert seen == [LockReason.IDLE]


def test_a_real_timer_is_actually_running(
    qtbot: Any, ui: QApplication, database_path: Path, clock: FakeClock
) -> None:
    """The arithmetic is checked above. This one proves something is asking."""
    session = Session(policy=IdlePolicy(1), clock=clock)
    session.unlock(database_path, PASSPHRASE)
    auto = AutoLock(session, interval_ms=5)
    auto.start()
    assert auto.is_running

    with qtbot.waitSignal(auto.locked, timeout=5000):
        clock.advance(seconds=61)

    auto.stop()
    assert session.is_locked


@contextmanager
def watching(app: QApplication, auto: AutoLock) -> Iterator[None]:
    """Install the activity filter the way the application does.

    On the application, not on a widget. The difference is not cosmetic:
    under the offscreen platform a `MouseMove` sent to a widget never
    reaches a filter installed on that widget, so a test written that way
    passes for key presses and quietly proves nothing about the mouse.
    """
    auto.watch(app)
    try:
        yield
    finally:
        app.removeEventFilter(auto)


def unlocked_with(clock: FakeClock, database_path: Path, minutes: int = 1) -> Session:
    session = Session(policy=IdlePolicy(minutes), clock=clock)
    session.unlock(database_path, PASSPHRASE)
    return session


def test_a_keystroke_counts_as_being_there(
    ui: QApplication, database_path: Path, clock: FakeClock
) -> None:
    session = unlocked_with(clock, database_path)
    auto = AutoLock(session)
    widget = QWidget()
    clock.advance(seconds=59)

    with watching(ui, auto):
        ui.sendEvent(
            widget,
            QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_A, Qt.KeyboardModifier.NoModifier, "a"),
        )

    assert session.last_activity == clock.now
    assert auto.check() is None
    session.lock()


def test_moving_the_mouse_counts(ui: QApplication, database_path: Path, clock: FakeClock) -> None:
    """Reading a long report with a hand on the mouse is still being there."""
    session = unlocked_with(clock, database_path)
    auto = AutoLock(session)
    widget = QWidget()
    clock.advance(seconds=30)

    with watching(ui, auto):
        ui.sendEvent(widget, mouse_move())

    assert session.last_activity == clock.now
    session.lock()


def test_a_redraw_does_not(ui: QApplication, database_path: Path, clock: FakeClock) -> None:
    """A window that repaints itself is not a person. Counting paints would
    mean the application never locked at all."""
    session = unlocked_with(clock, database_path)
    auto = AutoLock(session)
    widget = QWidget()
    started = session.last_activity
    clock.advance(seconds=30)

    with watching(ui, auto):
        ui.sendEvent(widget, QPaintEvent(widget.rect()))

    assert session.last_activity == started
    session.lock()


def test_nothing_is_heard_until_the_filter_is_installed(
    ui: QApplication, database_path: Path, clock: FakeClock
) -> None:
    """The control for the three above: without `watch`, the same event
    changes nothing, so those tests are measuring the filter and not some
    other thing that happens to touch the session."""
    session = unlocked_with(clock, database_path)
    AutoLock(session)
    widget = QWidget()
    started = session.last_activity
    clock.advance(seconds=30)

    ui.sendEvent(widget, mouse_move())

    assert session.last_activity == started
    session.lock()


def test_what_counts_as_presence_is_a_short_list() -> None:
    assert QEvent.Type.KeyPress in WATCHED_EVENTS
    assert QEvent.Type.MouseMove in WATCHED_EVENTS
    assert QEvent.Type.Paint not in WATCHED_EVENTS
    assert QEvent.Type.Timer not in WATCHED_EVENTS


def test_locking_for_another_reason_goes_through_the_same_door(
    ui: QApplication, database_path: Path, clock: FakeClock
) -> None:
    session = Session(clock=clock)
    session.unlock(database_path, PASSPHRASE)
    auto = AutoLock(session)
    seen: list[object] = []
    auto.locked.connect(seen.append)

    auto.lock_now(LockReason.SLEEPING)

    assert session.is_locked
    assert seen == [LockReason.SLEEPING]


def test_locking_an_already_locked_session_says_nothing(ui: QApplication, session: Session) -> None:
    auto = AutoLock(session)
    seen: list[object] = []
    auto.locked.connect(seen.append)

    auto.lock_now(LockReason.SLEEPING)

    assert seen == []


# ---------------------------------------------------------------------------
# The computer going away
# ---------------------------------------------------------------------------


def test_sleep_locks_it() -> None:
    assert reason_for_windows_message(WM_POWERBROADCAST, PBT_APMSUSPEND) is LockReason.SLEEPING


def test_the_screen_locking_locks_it() -> None:
    assert (
        reason_for_windows_message(WM_WTSSESSION_CHANGE, WTS_SESSION_LOCK)
        is LockReason.SCREEN_LOCKED
    )


def test_resuming_from_sleep_does_not_lock_it() -> None:
    """PBT_APMRESUMEAUTOMATIC. Locking on the way back would lock a session
    that had just been unlocked by hand."""
    assert reason_for_windows_message(WM_POWERBROADCAST, 0x0012) is None


def test_the_screen_unlocking_does_not_lock_it() -> None:
    """WTS_SESSION_UNLOCK."""
    assert reason_for_windows_message(WM_WTSSESSION_CHANGE, 0x8) is None


def test_an_ordinary_message_is_left_alone() -> None:
    assert reason_for_windows_message(0x0001, 0) is None


def test_a_watcher_that_could_not_register_says_so(ui: QApplication) -> None:
    """An interface that claimed to lock on screen lock without checking
    would be promising a protection the user does not have."""
    watcher = SystemLockWatcher()

    assert not watcher.is_watching


# ---------------------------------------------------------------------------
# The screen
# ---------------------------------------------------------------------------


def make_view(session: Session, database_path: Path | None = None, **kwargs: Any) -> UnlockView:
    view = UnlockView(session, create_params=FAST, **kwargs)
    if database_path is not None:
        view.set_path(database_path)
    return view


def test_the_card_starts_asking_for_a_passphrase(
    ui: QApplication, session: Session, database_path: Path
) -> None:
    view = make_view(session, database_path)

    assert view.mode is Mode.UNLOCK
    assert str(database_path) in view.path_label.text()
    assert not view.confirm.isVisibleTo(view)


def test_the_card_really_is_a_card(ui: QApplication, session: Session, database_path: Path) -> None:
    """Sampled as a pixel, not asserted as a property.

    `role="card"` only paints on a `QFrame`: a plain `QWidget` carrying the
    same property renders the page colour, because the stylesheet selector
    names QFrame and because an unstyled QWidget does not draw a background
    from a stylesheet at all. Four widgets elsewhere in `ui/` set that
    property on a `QWidget` and have never had a surface under them - see
    docs/BUILD_PLAN.md. This is the test that would have said so.
    """
    view = make_view(session, database_path)
    view.resize(900, 600)
    view.show()
    ui.processEvents()

    picture = QPixmap(view.card.size())
    view.card.render(picture)
    middle = picture.toImage().pixelColor(view.card.width() // 2, 4).name()

    assert middle == str(tokens.LIGHT.surface)
    assert middle != str(tokens.LIGHT.page)


def test_the_passphrase_is_never_on_screen(
    ui: QApplication, session: Session, database_path: Path
) -> None:
    view = make_view(session, database_path)

    assert view.passphrase.echoMode() is view.passphrase.EchoMode.Password
    assert view.confirm.echoMode() is view.confirm.EchoMode.Password


def test_unlock_is_refused_until_there_is_something_to_try(
    ui: QApplication, session: Session, database_path: Path
) -> None:
    view = make_view(session, database_path)
    assert not view.submit_button.isEnabled()
    assert view.attempt() is None

    view.passphrase.setText(PASSPHRASE)

    assert view.submit_button.isEnabled()
    assert view.attempt() is not None


def test_the_right_passphrase_gets_in(
    qtbot: Any, ui: QApplication, session: Session, database_path: Path
) -> None:
    view = make_view(session, database_path)
    view.passphrase.setText(PASSPHRASE)

    with qtbot.waitSignal(view.unlocked, timeout=20000):
        view.submit()

    assert not session.is_locked


def test_the_wrong_passphrase_says_one_plain_sentence(
    qtbot: Any, ui: QApplication, session: Session, database_path: Path
) -> None:
    view = make_view(session, database_path)
    view.passphrase.setText(WRONG)

    with qtbot.waitSignal(view.failed, timeout=20000) as caught:
        view.submit()

    assert caught.args[0] == UNLOCK_FAILED
    assert view.message.text() == UNLOCK_FAILED
    assert session.is_locked


def test_a_missing_database_says_the_very_same_sentence(
    qtbot: Any, ui: QApplication, session: Session, tmp_path: Path
) -> None:
    view = make_view(session, tmp_path / "not-here.fintrack")
    view.passphrase.setText(PASSPHRASE)

    with qtbot.waitSignal(view.failed, timeout=20000):
        view.submit()

    assert view.message.text() == UNLOCK_FAILED


def test_a_failed_attempt_clears_the_box(
    qtbot: Any, ui: QApplication, session: Session, database_path: Path
) -> None:
    """A wrong passphrase left in the field is a wrong passphrase on the
    screen of an unattended machine."""
    view = make_view(session, database_path)
    view.passphrase.setText(WRONG)

    with qtbot.waitSignal(view.failed, timeout=20000):
        view.submit()

    assert view.passphrase.text() == ""
    assert not view.submit_button.isEnabled()


def test_the_window_is_busy_while_it_works(
    qtbot: Any, ui: QApplication, session: Session, database_path: Path
) -> None:
    view = make_view(session, database_path)
    view.passphrase.setText(PASSPHRASE)
    assert not view.progress.isVisibleTo(view)

    with qtbot.waitSignal(view.unlocked, timeout=20000):
        view.submit()

    assert view.progress.minimum() == 0
    assert view.progress.maximum() == 0, "Argon2id reports no progress; the bar must not pretend"


def test_the_path_is_remembered(
    qtbot: Any, ui: QApplication, session: Session, database_path: Path
) -> None:
    class Remembering:
        def __init__(self) -> None:
            self.value: str | None = None

        def read(self) -> str | None:
            return self.value

        def write(self, value: str) -> None:
            self.value = value

    store = Remembering()
    view = make_view(session, database_path, store=store)
    view.passphrase.setText(PASSPHRASE)

    with qtbot.waitSignal(view.unlocked, timeout=20000):
        view.submit()

    assert store.value == str(database_path)


def test_nothing_is_written_to_the_machine_by_default(
    ui: QApplication, session: Session, database_path: Path
) -> None:
    """Building a view must not touch a settings file somebody did not ask
    for."""
    store = NoMemory()
    store.write("anything")

    assert store.read() is None


def test_the_remembered_path_holds_only_a_path(ui: QApplication) -> None:
    """This file sits outside everything the passphrase protects."""
    from PySide6.QtCore import QSettings

    settings = QSettings("FinTrackTest", "S42")
    settings.clear()
    store = SettingsPath(settings)
    store.write("/somewhere/T.fintrack")

    assert store.read() == "/somewhere/T.fintrack"
    assert settings.allKeys() == [PATH_KEY]
    settings.clear()


def test_a_folder_that_is_not_a_database_is_refused_when_it_is_chosen(
    ui: QApplication, session: Session, tmp_path: Path
) -> None:
    """Here, not at the passphrase prompt. Saying so a second after
    somebody picked a folder costs nothing; saying it after they typed a
    passphrase would answer a question that has to have one answer."""
    ordinary = tmp_path / "ordinary"
    ordinary.mkdir()
    view = make_view(session, ask_to_open=lambda: str(ordinary))

    view.choose_database()

    assert view.message.text() == NOT_A_DATABASE
    assert view.path is None


def test_choosing_a_real_database_sets_the_path(
    ui: QApplication, session: Session, database_path: Path
) -> None:
    view = make_view(session, ask_to_open=lambda: str(database_path))

    view.choose_database()

    assert view.path == database_path
    assert view.mode is Mode.UNLOCK


def test_cancelling_the_file_dialog_changes_nothing(
    ui: QApplication, session: Session, database_path: Path
) -> None:
    view = make_view(session, database_path, ask_to_open=lambda: None)

    view.choose_database()

    assert view.path == database_path


# ---------------------------------------------------------------------------
# Making a new one
# ---------------------------------------------------------------------------


def test_creating_asks_twice_and_warns_once(
    ui: QApplication, session: Session, tmp_path: Path
) -> None:
    view = make_view(session, ask_where_to_create=lambda: str(tmp_path / "N.fintrack"))

    view.start_creating()

    assert view.mode is Mode.CREATE
    assert view.confirm.isVisibleTo(view)
    assert view.warning.isVisibleTo(view)
    assert "no way to recover" in view.warning.text()


def test_two_different_passphrases_cannot_be_submitted(
    ui: QApplication, session: Session, tmp_path: Path
) -> None:
    view = make_view(session, ask_where_to_create=lambda: str(tmp_path / "N.fintrack"))
    view.start_creating()

    view.passphrase.setText(PASSPHRASE)
    view.confirm.setText(WRONG)

    assert not view.submit_button.isEnabled()

    view.confirm.setText(PASSPHRASE)

    assert view.submit_button.isEnabled()


def test_creating_shows_the_recovery_key_once(
    qtbot: Any, ui: QApplication, session: Session, tmp_path: Path
) -> None:
    view = make_view(session, ask_where_to_create=lambda: str(tmp_path / "N.fintrack"))
    view.start_creating()
    view.passphrase.setText(PASSPHRASE)
    view.confirm.setText(PASSPHRASE)

    view.submit()
    qtbot.waitUntil(lambda: view.mode is Mode.SHOW_RECOVERY, timeout=60000)
    assert view.recovery_key.text()
    assert WRITE_IT_DOWN in view.message.text()

    with qtbot.waitSignal(view.unlocked, timeout=5000):
        view.submit()

    assert view.recovery_key.text() == ""
    assert not session.is_locked


def test_the_warning_is_honest_about_why(ui: QApplication, session: Session) -> None:
    """Not "for your security" - because nobody holds a copy of the key."""
    view = make_view(session)

    assert "nobody, including us" in view.warning.text()


# ---------------------------------------------------------------------------
# Restore from backup
# ---------------------------------------------------------------------------


def test_restore_says_it_is_not_built_yet(ui: QApplication, session: Session) -> None:
    """Present and disabled, rather than absent. A missing link reads as a
    feature nobody thought of."""
    view = make_view(session)

    assert not view.restore_backup.isEnabled()
    assert view.restore_backup.toolTip() == RESTORE_UNAVAILABLE

    view.start_restoring()

    assert view.message.text() == RESTORE_UNAVAILABLE


def test_restore_uses_what_it_is_given(
    ui: QApplication, session: Session, database_path: Path
) -> None:
    view = make_view(session, restore=lambda: database_path)

    assert view.restore_backup.isEnabled()
    view.start_restoring()

    assert view.path == database_path
    assert view.mode is Mode.UNLOCK


# ---------------------------------------------------------------------------
# The UI thread
# ---------------------------------------------------------------------------


class BlockingSession(Session):
    """A session that stops inside `unlock` until the test lets it go."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.entered = threading.Event()
        self.gate = threading.Event()
        self.thread_id: int | None = None

    def unlock(self, path: Path | str, passphrase: str) -> None:
        self.thread_id = threading.get_ident()
        self.entered.set()
        self.gate.wait(20)
        super().unlock(path, passphrase)


def test_the_window_does_not_freeze_while_the_key_is_derived(
    qtbot: Any, ui: QApplication, database_path: Path
) -> None:
    """Counted while the work is definitely in flight. A test that only
    waited for the worker to finish would pass on a `QThread` that secretly
    ran on the UI thread."""
    session = BlockingSession()
    worker = UnlockWorker(session, database_path, PASSPHRASE)
    ticks: list[int] = []
    heartbeat = QTimer()
    heartbeat.setInterval(1)
    heartbeat.timeout.connect(lambda: ticks.append(1))

    with qtbot.waitSignal(worker.unlocked, timeout=30000):
        worker.start()
        assert session.entered.wait(10)
        heartbeat.start()
        qtbot.waitUntil(lambda: len(ticks) >= 3, timeout=5000)
        heartbeat.stop()
        session.gate.set()

    assert session.thread_id is not None
    assert session.thread_id != threading.get_ident()
    session.lock()


def test_the_worker_lets_go_of_the_passphrase(
    qtbot: Any, ui: QApplication, session: Session, database_path: Path
) -> None:
    """The thread object outlives `run`, and a worker still holding the
    passphrase is a copy of it in memory for as long as the window keeps a
    reference."""
    worker = UnlockWorker(session, database_path, PASSPHRASE)

    with qtbot.waitSignal(worker.unlocked, timeout=20000):
        worker.start()

    assert not reaches(worker, PASSPHRASE, depth=2)


def test_a_worker_that_fails_also_lets_go(
    qtbot: Any, ui: QApplication, session: Session, database_path: Path
) -> None:
    worker = UnlockWorker(session, database_path, WRONG)

    with qtbot.waitSignal(worker.failed, timeout=20000):
        worker.start()

    assert not reaches(worker, WRONG, depth=2)


def test_the_create_worker_also_lets_go(
    qtbot: Any, ui: QApplication, session: Session, tmp_path: Path
) -> None:
    worker = CreateWorker(session, tmp_path / "N.fintrack", PASSPHRASE, params=FAST)

    with qtbot.waitSignal(worker.created, timeout=60000):
        worker.start()

    assert not reaches(worker, PASSPHRASE, depth=2)


def test_the_worker_cannot_be_cancelled() -> None:
    """Key derivation is a tight loop inside a C library with no way in. A
    Cancel that did nothing until the work finished would be worse than
    none."""
    assert not hasattr(UnlockWorker, "cancel")
