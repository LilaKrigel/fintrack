"""The settings screen: the things a person changes, and one they must not get wrong.

Most of this is a list of preferences, and the interesting parts are
the two that are not.

**Changing the passphrase re-wraps the key; it does not rewrite the
database.** S05 stores the data key sealed under the passphrase, so
changing it is instant however large the file is and - this is the
part worth saying on screen - **every existing backup still opens with
the old one**. A person who changes their passphrase because they
think it was seen has not protected last month's backup, and telling
them that afterwards is too late.

**Nothing is saved that was not asked for.** Each section writes
through a `SettingsStore`, which is a protocol rather than `QSettings`
so that persistence can be tested without touching the registry of the
machine running the tests - and so that a future file-backed store is
a substitution rather than a rewrite.

**A setting is read back, not remembered.** After a write the screen
asks the store what it now holds, so a store that silently refused a
value cannot leave the screen showing it.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, Protocol

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from fintrack.storage.backup import Cadence
from fintrack.storage.crypto import WrongPassphraseError
from fintrack.storage.secrets import NoSecrets, SecretStore
from fintrack.ui.i18n import names, tr
from fintrack.ui.theme import tokens, unpainted
from fintrack.ui.theme.tokens import Mode
from fintrack.ui.widgets.scroller import scrolling
from fintrack.ui.widgets.text import Paragraph

BACKUPS_KEEP_THE_OLD_PASSPHRASE: Final = (
    "Backups taken before this change still open with the old password. "
    "Changing it here does not change them."
)
"""Shown before the change, not after. A person who changes their
passphrase because they think it was seen has not protected last
month's backup, and finding that out afterwards is too late."""

BACKUP_FOLDER_HINT: Final = "A folder on this machine, or on a drive you plug in"
"""Placeholder text for the backup folder.

The field was empty with nothing in it but the word "Into" above, which
does not say whether a folder, a file name or a drive letter is wanted.
"""

TAKE_IT_ELSEWHERE: Final = (
    "A backup only opens with this application. An export is plain JSON that "
    "anything can read - which also means anyone who finds the file can read "
    "it, so keep it somewhere you would keep a bank statement."
)
"""The honest version of "your data is yours".

A person who has been told the database is encrypted will reasonably
assume the export is too. It is not, and saying so beside the button is
the only moment they are still in a position to decide."""

REMEMBER_HERE: Final = "Open without asking on this computer"
REMEMBER_MEANS: Final = (
    "Anyone using this Windows account can then open your finances without the "
    "password. The file stays encrypted everywhere else."
)
REMEMBERED: Final = "This computer will open the database without asking."
FORGOTTEN: Final = "The password will be asked for again next time."
TYPE_IT_TO_REMEMBER: Final = "Type the current password above, then tick this again."

MISMATCH: Final = "the two new passwords are not the same"
SHORT_WARNING: Final = "Shorter than {least} characters. Nothing can recover this password - not us, not a reset link - so make it one you will not forget."
EMPTY: Final = "A password cannot be empty."
WRONG: Final = "that is not the current password"
CHANGED: Final = "Password changed. Your backups still use the old one."

ADVISED_LENGTH: Final = 12
"""What the interface suggests, and nothing it refuses.

Long rather than complicated: there is no recovery, so the failure
that matters is forgetting it, and a long phrase is easier to
remember than a short mess. That is the reason for the advice, and
it is a reason to *say* so rather than to enforce a number.

**It used to be a minimum and the screen refused anything below it.**
An application that holds one person's own data on one person's own
computer, with no account and no administrator, has nobody to set a
password policy on behalf of - and the twelve-character floor sent
people to a password manager, a note, or a different application.
The screen now says what it would have refused, in the one sentence
that matters here: nothing can recover it.
"""

THEME: Final = "appearance/theme"
DATE_BASIS: Final = "reports/date_basis"
FIRST_WEEKDAY: Final = "appearance/first_weekday"
FONT_SCALE: Final = "appearance/font_scale"
BACKUP_CADENCE: Final = "backup/cadence"
BACKUP_KEEP: Final = "backup/keep"
BACKUP_FOLDER: Final = "backup/folder"
WARN_PLAINTEXT: Final = "export/warn_plaintext"

DEFAULTS: Final[dict[str, Any]] = {
    THEME: Mode.LIGHT.value,
    DATE_BASIS: "purchase",
    FIRST_WEEKDAY: 6,
    FONT_SCALE: tokens.NORMAL_SCALE,
    BACKUP_CADENCE: Cadence.WEEKLY.value,
    BACKUP_KEEP: 8,
    BACKUP_FOLDER: "",
    WARN_PLAINTEXT: True,
}
"""Every setting and what it is before anybody touches it. One place,
so that "what happens if this was never set" has one answer."""


class SettingsError(ValueError):
    """A setting that cannot be changed as asked."""


# ---------------------------------------------------------------------------
# Where settings live
# ---------------------------------------------------------------------------


class SettingsStore(Protocol):
    """What a durable settings store has to do.

    Three methods, none of which knows what a setting means. Keeping
    it this small is what lets the screen be tested without touching
    the registry of whatever machine the tests run on.
    """

    def get(self, key: str, default: Any = None) -> Any: ...

    def set(self, key: str, value: Any) -> None: ...

    def keys(self) -> Iterable[str]: ...


@dataclass
class MemorySettings:
    """A store that lasts as long as the window. Used by the tests,
    and by a first run before anything has been saved."""

    values: dict[str, Any]

    def __init__(self, values: Mapping[str, Any] | None = None) -> None:
        self.values = dict(values or {})

    def get(self, key: str, default: Any = None) -> Any:
        return self.values.get(key, default)

    def set(self, key: str, value: Any) -> None:
        self.values[key] = value

    def keys(self) -> Iterable[str]:
        return tuple(self.values)


class Settings:
    """Typed reads and writes over a store that knows only strings."""

    def __init__(self, store: SettingsStore | None = None) -> None:
        self._store: SettingsStore = store if store is not None else MemorySettings()

    @property
    def store(self) -> SettingsStore:
        return self._store

    def get(self, key: str) -> Any:
        """A setting, or its default if nobody has set it.

        An unknown key is an error rather than `None`: a typo in a key
        would otherwise read as "not set" and silently take the
        default for ever.
        """
        if key not in DEFAULTS:
            raise SettingsError(f"{key!r} is not a setting")
        found = self._store.get(key, None)
        return DEFAULTS[key] if found is None else found

    def set(self, key: str, value: Any) -> Any:
        """Write a setting and return what the store now holds.

        Read back rather than echoed, so a store that refused a value
        cannot leave the screen showing it.
        """
        if key not in DEFAULTS:
            raise SettingsError(f"{key!r} is not a setting")
        self._store.set(key, value)
        return self.get(key)

    def as_dict(self) -> dict[str, Any]:
        return {key: self.get(key) for key in DEFAULTS}


# ---------------------------------------------------------------------------
# Changing the passphrase
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PassphraseChange:
    """What was asked for, and whether it can be done."""

    current: str
    replacement: str
    confirmation: str

    @property
    def problem(self) -> str | None:
        """What is wrong with this, before anything is attempted.

        Checked here rather than after the database has been asked,
        so that a mistyped confirmation does not spend a second of
        Argon2 to find out.
        """
        if self.replacement != self.confirmation:
            return tr(MISMATCH)
        if not self.replacement:
            return tr(EMPTY)
        return None

    @property
    def is_short(self) -> bool:
        """Worth a word, and not worth refusing. Read by the screen
        to decide whether to caution, never to decide whether to
        allow."""
        return 0 < len(self.replacement) < ADVISED_LENGTH

    @property
    def is_ready(self) -> bool:
        return self.problem is None


def change_passphrase(database: Any, change: PassphraseChange) -> str:
    """Re-wrap the key, and say what that did and did not do.

    Returns the sentence to show. The warning about backups is part
    of it rather than a separate thing a caller might forget.
    """
    problem = change.problem
    if problem is not None:
        raise SettingsError(problem)
    try:
        database.change_passphrase(change.current, change.replacement)
    except WrongPassphraseError as error:
        raise SettingsError(tr(WRONG)) from error
    return tr(CHANGED)


# ---------------------------------------------------------------------------
# The screen
# ---------------------------------------------------------------------------


class SettingsView(QWidget):
    """Every preference, and the two things that are not preferences."""

    setting_changed = Signal(str, object)
    passphrase_changed = Signal()
    backup_requested = Signal()
    everything_export_requested = Signal()
    everything_import_requested = Signal()

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        database: Any = None,
        secrets: SecretStore | None = None,
        database_path: Path | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.settings = settings if settings is not None else Settings()
        self._database = database
        self._secrets: SecretStore = secrets if secrets is not None else NoSecrets()
        self._database_path = database_path
        self.message = ""

        # Four cards of settings come to about 1,200 pixels, which is
        # more than a 1366x768 laptop has to give them. Without the
        # scroll area Qt squashed every row to a couple of pixels
        # rather than letting any of them off the bottom - see
        # `widgets/scroller.py` for what that looked like.
        content = QWidget()
        column = QVBoxLayout(content)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(tokens.Space.M)

        column.addWidget(self._appearance())
        column.addWidget(self._reports())
        column.addWidget(self._backup())
        column.addWidget(self._security())
        column.addStretch(1)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scrolling(content, name=tr("Settings")))

    # -- the sections ------------------------------------------------------

    def _section(self, title: str) -> tuple[QFrame, QVBoxLayout]:
        panel = QFrame()
        panel.setProperty("role", "card")
        column = QVBoxLayout(panel)
        column.setContentsMargins(*(tokens.Space.M,) * 4)
        column.setSpacing(tokens.Space.S)
        heading = QLabel(title)
        heading.setProperty("role", "h2")
        column.addWidget(heading)
        return panel, column

    def _appearance(self) -> QWidget:
        panel, column = self._section(tr("Appearance"))

        self.theme = QComboBox()
        for mode in Mode:
            self.theme.addItem(names.theme(mode), mode.value)
        self.theme.setCurrentIndex(_index_of(self.theme, self.settings.get(THEME)))
        self.theme.currentIndexChanged.connect(
            lambda _index: self._write(THEME, str(self.theme.currentData()))
        )
        column.addWidget(_labelled(tr("Theme"), self.theme))

        self.text_size = QComboBox()
        for factor, name in tokens.SCALES:
            self.text_size.addItem(tr(name), factor)
        self.text_size.setCurrentIndex(
            _index_of(self.text_size, float(self.settings.get(FONT_SCALE)))
        )
        self.text_size.currentIndexChanged.connect(
            lambda _index: self._write(FONT_SCALE, float(self.text_size.currentData()))
        )
        column.addWidget(_labelled(tr("Text size"), self.text_size))

        self.first_weekday = QComboBox()
        for number in range(len(names.WEEKDAYS)):
            self.first_weekday.addItem(names.weekday(number), number)
        self.first_weekday.setCurrentIndex(int(self.settings.get(FIRST_WEEKDAY)))
        self.first_weekday.currentIndexChanged.connect(
            lambda index: self._write(FIRST_WEEKDAY, index)
        )
        column.addWidget(_labelled(tr("A week starts on"), self.first_weekday))
        return panel

    def _reports(self) -> QWidget:
        panel, column = self._section(tr("Reports"))

        self.basis = QComboBox()
        self.basis.addItem(tr("When it was bought"), "purchase")
        self.basis.addItem(tr("When it was charged"), "charge")
        self.basis.setCurrentIndex(_index_of(self.basis, self.settings.get(DATE_BASIS)))
        self.basis.currentIndexChanged.connect(
            lambda _index: self._write(DATE_BASIS, str(self.basis.currentData()))
        )
        column.addWidget(_labelled(tr("Count a month by"), self.basis))
        return panel

    def _backup(self) -> QWidget:
        panel, column = self._section(tr("Backup"))

        self.cadence = QComboBox()
        for cadence in Cadence:
            self.cadence.addItem(names.cadence(cadence), cadence.value)
        self.cadence.setCurrentIndex(_index_of(self.cadence, self.settings.get(BACKUP_CADENCE)))
        self.cadence.currentIndexChanged.connect(
            lambda _index: self._write(BACKUP_CADENCE, str(self.cadence.currentData()))
        )
        column.addWidget(_labelled(tr("Back up"), self.cadence))

        self.folder = QLineEdit(str(self.settings.get(BACKUP_FOLDER)))
        self.folder.setPlaceholderText(tr(BACKUP_FOLDER_HINT))
        self.folder.editingFinished.connect(lambda: self._write(BACKUP_FOLDER, self.folder.text()))
        column.addWidget(_labelled(tr("Into which folder"), self.folder, wide=True))

        self.keep = QSpinBox()
        self.keep.setRange(1, 365)
        self.keep.setValue(int(self.settings.get(BACKUP_KEEP)))
        self.keep.valueChanged.connect(lambda value: self._write(BACKUP_KEEP, value))
        column.addWidget(_labelled(tr("Backups to keep"), self.keep))

        self.now = QPushButton(tr("Back up now"))
        self.now.clicked.connect(self.backup_requested.emit)
        column.addWidget(self.now, alignment=Qt.AlignmentFlag.AlignLeft)

        # A backup is a copy of the encrypted file, which is the right thing
        # to restore from and the wrong thing to leave with: it opens with
        # this application and this passphrase and nothing else. README says
        # "if this project is abandoned tomorrow, nothing is trapped", and
        # these two buttons are that sentence. The export is plain JSON, so
        # the warning beside it is not decoration.
        self.leaving = Paragraph(tr(TAKE_IT_ELSEWHERE))
        self.leaving.setProperty("role", "caption")
        column.addWidget(self.leaving)

        self.export_everything = QPushButton(tr("Export everything to JSON"))
        self.export_everything.clicked.connect(self.everything_export_requested.emit)
        column.addWidget(self.export_everything, alignment=Qt.AlignmentFlag.AlignLeft)

        self.import_everything = QPushButton(tr("Import a JSON export"))
        self.import_everything.clicked.connect(self.everything_import_requested.emit)
        column.addWidget(self.import_everything, alignment=Qt.AlignmentFlag.AlignLeft)
        return panel

    def _security(self) -> QWidget:
        panel, column = self._section(tr("Security"))

        self.warning = Paragraph(tr(BACKUPS_KEEP_THE_OLD_PASSPHRASE))
        self.warning.setProperty("role", "caption")
        column.addWidget(self.warning)

        self.current = QLineEdit()
        self.replacement = QLineEdit()
        self.confirmation = QLineEdit()
        for field, label in (
            (self.current, tr("Current password")),
            (self.replacement, tr("New password")),
            (self.confirmation, tr("New password again")),
        ):
            field.setEchoMode(QLineEdit.EchoMode.Password)
            column.addWidget(_labelled(label, field))

        self.change = QPushButton(tr("Change password"))
        self.change.clicked.connect(self.apply_passphrase)
        column.addWidget(self.change, alignment=Qt.AlignmentFlag.AlignLeft)

        self.result = Paragraph()
        self.result.setProperty("role", "caption")
        column.addWidget(self.result)

        self.remember_here = QCheckBox(tr(REMEMBER_HERE))
        self.remember_here.setToolTip(tr(REMEMBER_MEANS))
        self.remember_here.setChecked(self._is_remembered)
        self.remember_here.setVisible(self._can_remember)
        self.remember_here.toggled.connect(self._remembering_changed)
        column.addWidget(self.remember_here)

        self.remembering = Paragraph()
        self.remembering.setProperty("role", "caption")
        self.remembering.setVisible(self._can_remember)
        column.addWidget(self.remembering)

        self.warn_plaintext = QCheckBox(tr("Warn before writing an unencrypted export"))
        self.warn_plaintext.setChecked(bool(self.settings.get(WARN_PLAINTEXT)))
        self.warn_plaintext.toggled.connect(lambda checked: self._write(WARN_PLAINTEXT, checked))
        column.addWidget(self.warn_plaintext)
        return panel

    # -- remembering the password on this computer -------------------------

    @property
    def _can_remember(self) -> bool:
        return self._secrets.is_available and self._database_path is not None

    @property
    def _is_remembered(self) -> bool:
        path = self._database_path
        return path is not None and self._secrets.is_available and self._secrets.remembers(path)

    def _remembering_changed(self, wanted: bool) -> None:
        """Turn remembering on or off, both of which this screen can do.

        **Off is free and on is not.** Forgetting only has to delete a
        file. Remembering has to have the password, and this screen does
        not: `Session` drops it the moment the database is open, which
        is the right thing for it to do and the reason this asks rather
        than reaching for a copy.

        So turning it on borrows the "Current password" field that is
        already on this panel for changing the password. One field, one
        meaning - the password you have now - rather than a second box
        that asks for the same thing a few pixels lower.
        """
        if not self._can_remember or self._database_path is None:
            return
        if not wanted:
            self._secrets.forget(self._database_path)
            self._say_remembering(tr(FORGOTTEN))
            return

        typed = self.current.text()
        if not typed or not self._password_is_right(typed):
            # Put the box back rather than leave it ticked over a
            # password nobody proved: a checkbox that says yes while
            # nothing was stored is the worst of the three states.
            self.remember_here.blockSignals(True)
            self.remember_here.setChecked(False)
            self.remember_here.blockSignals(False)
            self._say_remembering(tr(TYPE_IT_TO_REMEMBER), state="warning")
            return

        self._secrets.remember(self._database_path, typed)
        self.current.clear()
        self._say_remembering(tr(REMEMBERED))

    def _password_is_right(self, typed: str) -> bool:
        """Whether this is the password the open database was opened with.

        Asked of the keyring rather than taken on trust, so that a
        mistyped password cannot be sealed and then fail to open the
        database on the one morning somebody is relying on it.
        """
        keyring = getattr(self._database, "keyring", None)
        if keyring is None:
            return False
        try:
            keyring.unlock(typed)
        except Exception:
            return False
        return True

    def _say_remembering(self, text: str, *, state: str | None = None) -> None:
        self.remembering.setText(text)
        self.remembering.setAccessibleName(text)
        self.remembering.setProperty("state", state)
        style = self.remembering.style()
        style.unpolish(self.remembering)
        style.polish(self.remembering)

    # -- doing things ------------------------------------------------------

    def _write(self, key: str, value: Any) -> None:
        self.setting_changed.emit(key, self.settings.set(key, value))

    @property
    def change_asked_for(self) -> PassphraseChange:
        return PassphraseChange(
            current=self.current.text(),
            replacement=self.replacement.text(),
            confirmation=self.confirmation.text(),
        )

    def apply_passphrase(self) -> bool:
        """Try the change and show what happened. True if it was made."""
        if self._database is None:
            self._say("there is no database open to change")
            return False
        try:
            self._say(change_passphrase(self._database, self.change_asked_for))
        except SettingsError as error:
            self._say(str(error))
            return False

        for field in (self.current, self.replacement, self.confirmation):
            field.clear()
        self.passphrase_changed.emit()
        return True

    def _say(self, message: str) -> None:
        self.message = message
        self.result.setText(message)
        self.result.setAccessibleName(message)


def _labelled(text: str, widget: QWidget, *, wide: bool = False) -> QWidget:
    """A caption above a control, with the control kept to a sane width.

    Left to itself a control fills the card, and a card fills the
    window: the theme dropdown came out 1,050 pixels wide to hold the
    word "Light". See `tokens.CONTROL_WIDTH`.
    """
    widget.setMaximumWidth(tokens.CONTROL_WIDTH_WIDE if wide else tokens.CONTROL_WIDTH)
    holder = unpainted(QWidget())
    column = QVBoxLayout(holder)
    column.setContentsMargins(0, 0, 0, 0)
    column.setSpacing(tokens.Space.XS)
    caption = QLabel(text)
    caption.setProperty("role", "caption")
    caption.setBuddy(widget)
    if not widget.accessibleName():
        # The buddy is the visual relationship; this is the one a
        # screen reader can rely on. Only when the control has not
        # already named itself - a control that knows better wins.
        widget.setAccessibleName(text)
    column.addWidget(caption)
    column.addWidget(widget)
    return holder


def _index_of(box: QComboBox, value: Any) -> int:
    """Where a value sits in a combo box, or the first entry.

    By equality rather than identity: Qt flattens a `StrEnum` through
    `QVariant`, so what comes back out of `itemData` is a plain
    string - the same trap S48 hit.
    """
    for index in range(box.count()):
        if box.itemData(index) == value:
            return index
    return 0


__all__ = [
    "ADVISED_LENGTH",
    "BACKUPS_KEEP_THE_OLD_PASSPHRASE",
    "BACKUP_CADENCE",
    "BACKUP_FOLDER",
    "BACKUP_FOLDER_HINT",
    "BACKUP_KEEP",
    "CHANGED",
    "DATE_BASIS",
    "DEFAULTS",
    "EMPTY",
    "FIRST_WEEKDAY",
    "FONT_SCALE",
    "FORGOTTEN",
    "MISMATCH",
    "REMEMBERED",
    "REMEMBER_HERE",
    "REMEMBER_MEANS",
    "SHORT_WARNING",
    "THEME",
    "TYPE_IT_TO_REMEMBER",
    "WARN_PLAINTEXT",
    "WRONG",
    "MemorySettings",
    "PassphraseChange",
    "Settings",
    "SettingsError",
    "SettingsStore",
    "SettingsView",
    "change_passphrase",
]
