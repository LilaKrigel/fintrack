"""The screen in front of everything, and the three ways back behind it.

docs/DESIGN.md section 8: a centred card on an otherwise empty plane, the
remembered path, a passphrase field, **Unlock**, and three secondary links.
What the picture does not show is the whole of the work, which is about
time and about silence.

**Time.** Argon2id with the shipped cost takes a second or two by design -
that is the point of it - and a second of frozen window looks broken. So
the derivation happens on a `QThread` and the card shows an *indeterminate*
indicator. Indeterminate because Argon2id reports no progress and a bar
creeping to 100% would be an animation pretending to be a measurement.

**Silence.** A failed unlock says one sentence, the same one every time,
whatever went wrong - wrong passphrase, path that is not a database, path
that is not there. The reason lives in `services.session` so that it is a
property of the program rather than the wording of a label, and the tests
assert that every failure produces a byte-identical string. A path that is
not a database is caught when it is *chosen*, where saying so costs
nothing, instead of at the passphrase prompt where it would be an oracle.

**Locking is in this module too**, because everything about the boundary
belongs in one place: the idle timer, the activity filter that feeds it,
and the Windows hook for the screen locking or the machine sleeping. The
part that can be checked anywhere - which window message means which
`LockReason` - is a pure function. The part that cannot, whether Windows
actually delivers those messages, is behind `is_watching`, so the interface
can say that screen-lock locking is on rather than assume it.

Known seams, recorded rather than papered over:

* Nothing constructs this view yet. Wiring it into the shell means changing
  `ui/shell/main_window.py` and `main.py`, which belong to S41.
* *Restore from backup* needs `storage/backup.py`, which is S50. The link
  is here, disabled, saying so - rather than absent, which would read as a
  feature nobody thought of.
"""

from __future__ import annotations

import ctypes
import sys
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Final, Protocol

from PySide6.QtCore import (
    QAbstractNativeEventFilter,
    QByteArray,
    QCoreApplication,
    QEvent,
    QObject,
    QSettings,
    Qt,
    QThread,
    QTimer,
    Signal,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from fintrack.services.session import (
    UNLOCK_FAILED,
    LockReason,
    Session,
)
from fintrack.storage.crypto import KdfParams
from fintrack.storage.db import is_fintrack_database
from fintrack.storage.secrets import NoSecrets, SecretStore
from fintrack.ui.i18n import tr
from fintrack.ui.theme import tokens

PATH_KEY: Final = "database/path"

CARD_WIDTH: Final = 420
"""The card is a fixed width rather than a fraction of the window. A
passphrase field that grows to 1900 pixels on a wide monitor is a field
nobody can find the end of."""

TICK_MS: Final = 1000
"""How often the idle timer looks at the clock. A second, so that a
timeout of one minute is accurate to within a second, and cheap enough
that it is never worth stopping."""

LOCK_GLYPH: Final = chr(0x1F512)


class Mode(StrEnum):
    """What the card is asking for."""

    UNLOCK = "unlock"
    CREATE = "create"
    SHOW_RECOVERY = "show recovery key"


# ---------------------------------------------------------------------------
# Remembering which file
# ---------------------------------------------------------------------------


class PathStore(Protocol):
    """Somewhere to keep which database was last open."""

    def read(self) -> str | None: ...

    def write(self, value: str) -> None: ...


class NoMemory:
    """Remembers nothing. The default, so that building this view writes
    nothing anywhere on the machine unless somebody asked for it."""

    def read(self) -> str | None:
        return None

    def write(self, value: str) -> None:
        return None


class SettingsPath:
    """The last database's path in a `QSettings` file.

    Only the path. This file sits outside everything the passphrase
    protects, so nothing derived from the passphrase is allowed near it -
    not the key, not a hash of it, not a hint.
    """

    def __init__(self, settings: QSettings) -> None:
        self._settings = settings

    def read(self) -> str | None:
        value = self._settings.value(PATH_KEY)
        return value if isinstance(value, str) and value else None

    def write(self, value: str) -> None:
        self._settings.setValue(PATH_KEY, value)
        self._settings.sync()


# ---------------------------------------------------------------------------
# The computer going away
# ---------------------------------------------------------------------------

WM_POWERBROADCAST: Final = 0x0218
PBT_APMSUSPEND: Final = 0x0004
WM_WTSSESSION_CHANGE: Final = 0x02B1
WTS_SESSION_LOCK: Final = 0x7
NOTIFY_FOR_THIS_SESSION: Final = 0


def reason_for_windows_message(message: int, wparam: int) -> LockReason | None:
    """Which window message means the session should lock, if any.

    Pure, and tested on every platform, because it is the half of the
    native hook that can be. The other half - whether Windows delivers
    these messages to this window at all - is what `is_watching` is for.
    """
    if message == WM_POWERBROADCAST and wparam == PBT_APMSUSPEND:
        return LockReason.SLEEPING
    if message == WM_WTSSESSION_CHANGE and wparam == WTS_SESSION_LOCK:
        return LockReason.SCREEN_LOCKED
    return None


def _wtsapi() -> Any | None:
    """Windows' `wtsapi32`, or nothing when there is no such thing.

    Reached through `getattr` rather than `ctypes.windll.wtsapi32`, because
    `windll` exists only on Windows and mypy checks this project on Linux:
    the direct attribute needs a `type: ignore` there and reports that same
    ignore as unused here. One `getattr` is cheaper than a comment that is
    wrong on half the machines that read it.
    """
    windll = getattr(ctypes, "windll", None)
    return None if windll is None else getattr(windll, "wtsapi32", None)


class _MSG(ctypes.Structure):
    """The Win32 `MSG` that Qt hands a native event filter as an address."""

    _fields_ = (
        ("hwnd", ctypes.c_void_p),
        ("message", ctypes.c_uint),
        ("wParam", ctypes.c_size_t),
        ("lParam", ctypes.c_ssize_t),
        ("time", ctypes.c_uint),
        ("pt_x", ctypes.c_long),
        ("pt_y", ctypes.c_long),
    )


class _NativeFilter(QAbstractNativeEventFilter):
    """Turns a Win32 message into a `LockReason` and hands it on.

    Kept separate from the watcher rather than mixed into it: a class that
    is both a `QObject` and a native event filter is two lifetimes in one
    object, and Qt deletes them on different schedules.
    """

    def __init__(self, report: Callable[[LockReason], None]) -> None:
        super().__init__()
        self._report = report

    def nativeEventFilter(
        self, event_type: QByteArray | bytes | bytearray | memoryview[int], message: int
    ) -> object:
        # Qt calls this one `eventType`. PySide6 dispatches positionally, so
        # the name is ours to choose, and renaming it is cheaper than
        # widening a lint rule in pyproject.toml for one argument.
        del event_type
        try:
            msg = _MSG.from_address(int(message))
            reason = reason_for_windows_message(msg.message, int(msg.wParam))
        except (TypeError, ValueError):  # pragma: no cover - a message we cannot read
            return False, 0
        if reason is not None:
            self._report(reason)
        # Never consume the message: the operating system is telling the
        # whole application, and swallowing it would stop Qt noticing too.
        return False, 0


class SystemLockWatcher(QObject):
    """Locks the session when the screen locks or the machine sleeps.

    `is_watching` is the honest part. Screen-lock notifications have to be
    asked for, the asking can fail, and an interface that said "locks when
    you lock your screen" without checking would be claiming a protection
    the user does not have.
    """

    system_locked = Signal(object)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._filter: _NativeFilter | None = None
        self._application: QCoreApplication | None = None
        self._hwnd: int | None = None
        self._registered = False

    @property
    def is_watching(self) -> bool:
        """Whether sleep *and* screen lock will actually be noticed."""
        return self._filter is not None and self._registered

    @property
    def is_supported(self) -> bool:
        return sys.platform == "win32"

    def install(self, application: QCoreApplication, window: QWidget) -> bool:
        """Start watching. Returns whether it worked, and never raises.

        A machine that will not register for session notifications is a
        machine the user still has to be able to use.
        """
        api = _wtsapi()
        if not self.is_supported or api is None:
            return False
        try:
            hwnd = int(window.winId())
            self._filter = _NativeFilter(self.system_locked.emit)
            application.installNativeEventFilter(self._filter)
            self._application = application
            self._hwnd = hwnd
            self._registered = bool(
                api.WTSRegisterSessionNotification(ctypes.c_void_p(hwnd), NOTIFY_FOR_THIS_SESSION)
            )
        except (AttributeError, OSError, TypeError, ValueError):  # pragma: no cover
            self._registered = False
        return self.is_watching

    def remove(self) -> None:  # pragma: no cover - teardown on a real window
        api = _wtsapi()
        if api is not None and self._hwnd is not None and self._registered:
            with _ignoring_os_errors():
                api.WTSUnRegisterSessionNotification(ctypes.c_void_p(self._hwnd))
        if self._filter is not None and self._application is not None:
            with _ignoring_os_errors():
                self._application.removeNativeEventFilter(self._filter)
        self._filter = None
        self._application = None
        self._registered = False


class _ignoring_os_errors:  # noqa: N801 - a context manager, named like one
    """`contextlib.suppress` by another name, kept local so that what is
    being ignored during teardown is visible at the call site."""

    def __enter__(self) -> None:
        return None

    def __exit__(self, kind: object, value: object, traceback: object) -> bool:
        return isinstance(value, AttributeError | OSError | TypeError)


# ---------------------------------------------------------------------------
# Being left alone
# ---------------------------------------------------------------------------

WATCHED_EVENTS: Final = frozenset(
    {
        QEvent.Type.KeyPress,
        QEvent.Type.MouseButtonPress,
        QEvent.Type.MouseMove,
        QEvent.Type.Wheel,
        QEvent.Type.TouchBegin,
    }
)
"""What counts as somebody being there.

Deliberately not `Paint` or `Timer`: a window that redraws itself is not a
person, and counting those would mean the application never locked. Mouse
*movement* counts because reading a long report with a hand on the mouse
is still being there.
"""


class AutoLock(QObject):
    """Locks the session when nobody has touched it for long enough.

    The policy is `services.session.IdlePolicy` and the arithmetic is
    there; this is only the timer and the ear. Keeping them apart is what
    lets the timeout be tested at the second either side of the deadline
    instead of by waiting ten minutes.
    """

    locked = Signal(object)

    def __init__(
        self,
        session: Session,
        *,
        interval_ms: int = TICK_MS,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._session = session
        self._timer = QTimer(self)
        self._timer.setInterval(interval_ms)
        self._timer.timeout.connect(self.check)

    def start(self) -> None:
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()

    @property
    def is_running(self) -> bool:
        return self._timer.isActive()

    def check(self) -> LockReason | None:
        """One tick. Public because a test should not have to wait for one."""
        reason = self._session.lock_if_idle()
        if reason is not None:
            self.locked.emit(reason)
        return reason

    def lock_now(self, reason: LockReason) -> None:
        """Lock for a reason that is not the clock - sleep, or a screen
        lock, or the user asking."""
        if self._session.is_locked:
            return
        self.locked.emit(self._session.lock(reason))

    def watch(self, application: QObject) -> None:
        """Hear every click and keystroke in the application."""
        application.installEventFilter(self)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() in WATCHED_EVENTS:
            self._session.touch()
        return super().eventFilter(watched, event)


# ---------------------------------------------------------------------------
# Off the UI thread
# ---------------------------------------------------------------------------


class UnlockWorker(QThread):
    """Argon2id, where it cannot freeze the window.

    No cancel. Key derivation is a tight loop inside a C library with no
    way in, and a Cancel button that did nothing until the work finished
    would be worse than none.
    """

    unlocked = Signal()
    failed = Signal(object)

    def __init__(
        self,
        session: Session,
        path: Path,
        passphrase: str,
        *,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._session = session
        self._path = path
        self._passphrase = passphrase

    def run(self) -> None:
        try:
            self._session.unlock(self._path, self._passphrase)
        except Exception as error:
            self.failed.emit(error)
        else:
            self.unlocked.emit()
        finally:
            # The thread object outlives `run`, and a worker still holding
            # the passphrase is a copy of it sitting in memory for as long
            # as the window keeps a reference to this object.
            self._passphrase = ""


class CreateWorker(QThread):
    """Making a database, which derives a key and migrates a schema."""

    created = Signal(object)
    failed = Signal(object)

    def __init__(
        self,
        session: Session,
        path: Path,
        passphrase: str,
        *,
        params: KdfParams | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._session = session
        self._path = path
        self._passphrase = passphrase
        self._params = params

    def run(self) -> None:
        try:
            recovery = self._session.create(self._path, self._passphrase, params=self._params)
        except Exception as error:
            self.failed.emit(error)
        else:
            self.created.emit(recovery)
        finally:
            self._passphrase = ""


# ---------------------------------------------------------------------------
# The screen
# ---------------------------------------------------------------------------

NO_RECOVERY_WARNING: Final = (
    "There is no way to recover this password. Lose it and the data is gone - "
    "not by policy, but because nobody, including us, holds a copy of the key."
)

NO_DATABASE_CHOSEN: Final = "No database chosen yet."

REMEMBERED_NO_LONGER_WORKS: Final = (
    "The remembered password no longer opens this database. Please type it."
)

REMEMBER: Final = "Open without asking on this computer"
REMEMBER_MEANS: Final = (
    "Anyone using this Windows account can then open your finances without the "
    "password. The file stays encrypted everywhere else - on a backup drive, on "
    "another computer, in anybody else's hands."
)

NOT_A_DATABASE: Final = "That folder is not a FinTrack database."

RESTORE_UNAVAILABLE: Final = "Restoring from a backup is not built yet."

WRITE_IT_DOWN: Final = (
    "Write this down and keep it somewhere safe. It opens the database without "
    "the password, and it will not be shown again."
)


@dataclass(frozen=True, slots=True)
class Attempt:
    """What the view is about to try. A value, so a test can read it."""

    mode: Mode
    path: Path
    passphrase: str

    @property
    def is_ready(self) -> bool:
        return bool(self.passphrase) and bool(str(self.path))


class UnlockView(QWidget):
    """A centred card on an otherwise empty plane."""

    unlocked = Signal()
    failed = Signal(str)

    def __init__(
        self,
        session: Session,
        *,
        store: PathStore | None = None,
        secrets: SecretStore | None = None,
        ask_to_open: Callable[[], str | None] | None = None,
        ask_where_to_create: Callable[[], str | None] | None = None,
        restore: Callable[[], Path | None] | None = None,
        create_params: KdfParams | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.session = session
        self._store = store if store is not None else NoMemory()
        self._secrets: SecretStore = secrets if secrets is not None else NoSecrets()
        self._to_remember: str | None = None
        self._ask_to_open = ask_to_open if ask_to_open is not None else self._browse_open
        self._ask_where = (
            ask_where_to_create if ask_where_to_create is not None else self._browse_create
        )
        self._restore = restore
        self._create_params = create_params
        self._worker: QThread | None = None
        self._mode = Mode.UNLOCK
        self._path: Path | None = None

        self.setObjectName("UnlockPlane")

        plane = QVBoxLayout(self)
        plane.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.card = QFrame()
        self.card.setProperty("role", "card")
        self.card.setFixedWidth(CARD_WIDTH)
        column = QVBoxLayout(self.card)
        column.setSpacing(tokens.Space.M)

        self.heading = QLabel()
        self.heading.setProperty("role", "h2")
        column.addWidget(self.heading)

        self.path_label = QLabel()
        self.path_label.setProperty("role", "caption")
        self.path_label.setWordWrap(True)
        column.addWidget(self.path_label)

        self.passphrase = QLineEdit()
        self.passphrase.setEchoMode(QLineEdit.EchoMode.Password)
        self.passphrase.setPlaceholderText(tr("Password"))
        self.passphrase.setAccessibleName(tr("password"))
        self.passphrase.textChanged.connect(self._refresh)
        self.passphrase.returnPressed.connect(self.submit)
        column.addWidget(self.passphrase)

        self.confirm = QLineEdit()
        self.confirm.setEchoMode(QLineEdit.EchoMode.Password)
        self.confirm.setPlaceholderText(tr("Password again"))
        self.confirm.setAccessibleName(tr("password again"))
        self.confirm.textChanged.connect(self._refresh)
        self.confirm.returnPressed.connect(self.submit)
        column.addWidget(self.confirm)

        self.warning = QLabel(tr(NO_RECOVERY_WARNING))
        self.warning.setProperty("role", "caption")
        self.warning.setProperty("state", "warning")
        self.warning.setWordWrap(True)
        column.addWidget(self.warning)

        self.remember = QCheckBox(tr(REMEMBER))
        self.remember.setToolTip(tr(REMEMBER_MEANS))
        self.remember.setVisible(self._secrets.is_available)
        column.addWidget(self.remember)

        self.remember_means = QLabel(tr(REMEMBER_MEANS))
        self.remember_means.setProperty("role", "caption")
        self.remember_means.setWordWrap(True)
        self.remember_means.setVisible(False)
        self.remember.toggled.connect(self.remember_means.setVisible)
        column.addWidget(self.remember_means)

        self.recovery_key = QLabel()
        self.recovery_key.setProperty("role", "money")
        self.recovery_key.setWordWrap(True)
        self.recovery_key.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        column.addWidget(self.recovery_key)

        self.submit_button = QPushButton()
        self.submit_button.setProperty("variant", "primary")
        self.submit_button.setDefault(True)
        self.submit_button.clicked.connect(self.submit)
        column.addWidget(self.submit_button)

        self.progress = QProgressBar()
        self.progress.setAccessibleName(tr("working"))
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.hide()
        column.addWidget(self.progress)

        self.message = QLabel()
        self.message.setProperty("role", "caption")
        self.message.setWordWrap(True)
        column.addWidget(self.message)

        links = QHBoxLayout()
        links.setSpacing(tokens.Space.M)
        self.open_other = self._link("Open a different file", self.choose_database)
        self.create_new = self._link("Create a new database", self.start_creating)
        self.restore_backup = self._link("Restore from backup", self.start_restoring)
        self.restore_backup.setEnabled(restore is not None)
        if restore is None:
            self.restore_backup.setToolTip(tr(RESTORE_UNAVAILABLE))
        for link in (self.open_other, self.create_new, self.restore_backup):
            links.addWidget(link)
        links.addStretch(1)
        column.addLayout(links)

        plane.addWidget(self.card)

        remembered = self._store.read()
        if remembered:
            self._path = Path(remembered)
        elif session.path is not None:
            self._path = session.path
        self._set_mode(Mode.UNLOCK)

    def _link(self, text: str, slot: Callable[[], None]) -> QPushButton:
        button = QPushButton(text)
        button.setProperty("variant", "quiet")
        button.setFlat(True)
        button.clicked.connect(slot)
        return button

    # -- what it is asking for --------------------------------------------

    @property
    def mode(self) -> Mode:
        return self._mode

    @property
    def path(self) -> Path | None:
        return self._path

    def set_path(self, path: Path | str | None) -> None:
        self._path = Path(path) if path is not None else None
        self._refresh()

    def _set_mode(self, mode: Mode) -> None:
        self._mode = mode
        creating = mode is Mode.CREATE
        showing = mode is Mode.SHOW_RECOVERY

        self.heading.setText(
            tr(
                {
                    Mode.UNLOCK: f"{LOCK_GLYPH} Unlock FinTrack",
                    Mode.CREATE: "Create a new database",
                    Mode.SHOW_RECOVERY: "Your recovery key",
                }[mode]
            )
        )
        self.submit_button.setText(
            tr(
                {
                    Mode.UNLOCK: "Unlock",
                    Mode.CREATE: "Create",
                    Mode.SHOW_RECOVERY: "I have written it down",
                }[mode]
            )
        )
        for widget in (self.passphrase, self.confirm, self.warning):
            widget.setVisible(not showing)
        self.remember.setVisible(self._secrets.is_available and not showing)
        self.remember_means.setVisible(
            self._secrets.is_available and not showing and self.remember.isChecked()
        )
        self.confirm.setVisible(creating)
        self.warning.setVisible(creating)
        self.path_label.setVisible(not showing)
        self.recovery_key.setVisible(showing)
        self.message.setText("")
        self._refresh()

    def _refresh(self) -> None:
        if self._mode is Mode.SHOW_RECOVERY:
            self.submit_button.setEnabled(True)
            return
        self.path_label.setText(str(self._path) if self._path else tr(NO_DATABASE_CHOSEN))
        self.submit_button.setEnabled(self._can_submit())

    def _can_submit(self) -> bool:
        if self._path is None or not self.passphrase.text():
            return False
        if self._mode is Mode.CREATE:
            return self.passphrase.text() == self.confirm.text()
        return True

    def attempt(self) -> Attempt | None:
        """What pressing the button would try. `None` when it would not."""
        if not self._can_submit() or self._path is None:
            return None
        return Attempt(mode=self._mode, path=self._path, passphrase=self.passphrase.text())

    # -- the links ---------------------------------------------------------

    def choose_database(self) -> None:
        """Pick an existing database, and say at once if it is not one.

        Here rather than at the passphrase prompt. Telling somebody that
        the folder they just picked is not a FinTrack database costs
        nothing - they chose it a second ago and can see it. Telling them
        the same thing *after* they typed a passphrase would answer a
        question about the file in a place where every answer has to be
        the same.
        """
        chosen = self._ask_to_open()
        if not chosen:
            return
        if not is_fintrack_database(chosen):
            self._say(tr(NOT_A_DATABASE), state="warning")
            return
        self.set_path(chosen)
        self._set_mode(Mode.UNLOCK)

    def start_creating(self) -> None:
        chosen = self._ask_where()
        if not chosen:
            return
        self.set_path(chosen)
        self.passphrase.clear()
        self.confirm.clear()
        self._set_mode(Mode.CREATE)

    def start_restoring(self) -> None:
        if self._restore is None:
            self._say(tr(RESTORE_UNAVAILABLE), state="warning")
            return
        restored = self._restore()
        if restored is None:
            return
        self.set_path(restored)
        self._set_mode(Mode.UNLOCK)

    # -- going in ----------------------------------------------------------

    def try_remembered(self) -> bool:
        """Open without asking, if the password was left here before.

        Returns whether an attempt was started, so a caller can tell
        "opening by itself" from "waiting for somebody to type".

        **Only ever called when the application starts.** After a lock -
        by hand, by the idle timer, by the computer sleeping - this is
        not called again, because a lock that undid itself a moment
        later would be a lock that does nothing. Remembering the
        password is about not typing it every morning; it is not about
        leaving the database open while you are away from the desk.
        """
        if self._path is None:
            return False
        remembered = self._secrets.recall(self._path)
        if not remembered:
            return False
        self._working(True)
        # Ticked and held, so that the success path re-seals rather than
        # forgetting: `_remember` reads an unticked box as "take it off
        # this computer", which is exactly wrong here.
        self.remember.setChecked(True)
        self._to_remember = remembered
        worker = UnlockWorker(self.session, self._path, remembered, parent=self)
        worker.unlocked.connect(self._on_unlocked)
        worker.failed.connect(self._on_remembered_failed)
        self._worker = worker
        worker.start()
        return True

    def _on_remembered_failed(self, error: Exception) -> None:
        """The remembered password does not open this database any more.

        It was changed from another copy of the application, or the file
        at this path is a different database now. Either way the blob is
        useless, so it goes rather than being retried every start, and
        the screen asks for a password like any other morning.
        """
        del error
        self._to_remember = None
        if self._path is not None:
            self._secrets.forget(self._path)
        self.remember.setChecked(False)
        self._working(False)
        self._say(tr(REMEMBERED_NO_LONGER_WORKS), state="warning")
        self.passphrase.setFocus()

    def submit(self) -> None:
        if self._mode is Mode.SHOW_RECOVERY:
            self.recovery_key.setText("")
            self.unlocked.emit()
            return

        plan = self.attempt()
        if plan is None:
            return
        self._working(True)
        worker = (
            CreateWorker(
                self.session, plan.path, plan.passphrase, params=self._create_params, parent=self
            )
            if plan.mode is Mode.CREATE
            else UnlockWorker(self.session, plan.path, plan.passphrase, parent=self)
        )
        if isinstance(worker, CreateWorker):
            worker.created.connect(self._on_created)
        else:
            worker.unlocked.connect(self._on_unlocked)
        worker.failed.connect(self._on_failed)
        self._worker = worker
        # Held a moment longer than the fields are, and only when the box
        # is ticked: sealing it has to happen after the database says the
        # password was right, or a typo would be remembered as the truth.
        self._to_remember = plan.passphrase if self.remember.isChecked() else None
        self._forget_passphrase()
        worker.start()

    def _on_unlocked(self) -> None:
        self._working(False)
        self._remember()
        self.unlocked.emit()

    def _on_created(self, recovery: object) -> None:
        self._working(False)
        self._remember()
        if isinstance(recovery, str) and recovery:
            self.recovery_key.setText(recovery)
            self._set_mode(Mode.SHOW_RECOVERY)
            self._say(tr(WRITE_IT_DOWN), state="warning")
            return
        self.unlocked.emit()

    def _on_failed(self, error: Exception) -> None:
        """One sentence, whatever happened.

        `UnlockFailedError` already carries it; anything else that reaches
        here gets the same words rather than its own, because a failure
        this screen did not anticipate must not be the one that describes
        the file.
        """
        del error
        self._working(False)
        self._say(UNLOCK_FAILED, state="critical")
        self.passphrase.setFocus()
        self.failed.emit(UNLOCK_FAILED)

    def _working(self, busy: bool) -> None:
        self.progress.setVisible(busy)
        self.submit_button.setEnabled(not busy and self._can_submit())
        for widget in (self.passphrase, self.confirm, self.open_other, self.create_new):
            widget.setEnabled(not busy)
        if busy:
            self._say("")

    def _say(self, text: str, *, state: str | None = None) -> None:
        self.message.setText(text)
        self.message.setAccessibleName(text)
        self.message.setProperty("state", state)
        style = self.message.style()
        style.unpolish(self.message)
        style.polish(self.message)

    def _remember(self) -> None:
        """Write down the path, and the password if it was asked for.

        Order matters only in one direction: an unticked box *forgets*,
        so that clearing the checkbox and unlocking is how somebody
        takes the password back off this computer. Leaving the old blob
        in place would make the box a thing that could be turned on and
        never off.
        """
        if self._path is None:
            return
        self._store.write(str(self._path))
        if self._to_remember is not None:
            self._secrets.remember(self._path, self._to_remember)
        else:
            self._secrets.forget(self._path)
        self._to_remember = None

    def _forget_passphrase(self) -> None:
        """Clear the fields the moment the worker has what it needs.

        Python strings cannot be overwritten in place, so this is not
        erasure - it is not leaving a passphrase on screen and in a widget
        for as long as the window is open, which is the part that is in
        this view's gift.
        """
        self.passphrase.clear()
        self.confirm.clear()

    # -- the native dialogs ------------------------------------------------

    def _browse_open(self) -> str | None:  # pragma: no cover - a native dialog
        chosen = QFileDialog.getExistingDirectory(self, "Open a FinTrack database")
        return chosen or None

    def _browse_create(self) -> str | None:  # pragma: no cover - a native dialog
        chosen, _ = QFileDialog.getSaveFileName(
            self, "Create a FinTrack database", "finances.fintrack"
        )
        return chosen or None


__all__ = [
    "CARD_WIDTH",
    "NOT_A_DATABASE",
    "NO_DATABASE_CHOSEN",
    "NO_RECOVERY_WARNING",
    "PATH_KEY",
    "RESTORE_UNAVAILABLE",
    "TICK_MS",
    "WATCHED_EVENTS",
    "WRITE_IT_DOWN",
    "Attempt",
    "AutoLock",
    "CreateWorker",
    "Mode",
    "NoMemory",
    "PathStore",
    "SettingsPath",
    "SystemLockWatcher",
    "UnlockView",
    "UnlockWorker",
    "reason_for_windows_message",
]
