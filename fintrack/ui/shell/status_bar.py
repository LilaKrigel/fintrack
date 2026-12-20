"""The line along the bottom: which file, how fresh, and whether it is locked.

Three facts, and the third is the one that earns the space. This application
holds somebody's entire financial history behind a passphrase, and whether
that passphrase is currently required is not something they should have to
infer from which screen they can see. The lock says it in a glyph *and* in a
word, because docs/DESIGN.md section 10 does not allow a state to be carried
by a symbol alone any more than by a colour.

"Last import" is here rather than on the Accounts screen because a stale
ledger is the quiet failure of this application: every number stays
internally consistent while being three weeks out of date, and nothing but
this line says so.
"""

from __future__ import annotations

from datetime import date
from typing import Final

from PySide6.QtWidgets import QLabel, QStatusBar, QWidget

from fintrack.core.dates import to_iso
from fintrack.ui.i18n import tr
from fintrack.ui.theme import tokens

LOCKED_GLYPH: Final = chr(0x1F512)
UNLOCKED_GLYPH: Final = chr(0x1F513)
SEPARATOR: Final = chr(0x00B7)
"""MIDDLE DOT, between the three facts."""

NO_DATABASE: Final = "No database open"
NEVER_IMPORTED: Final = "Nothing imported yet"


class StatusBar(QStatusBar):
    """Account, last import, lock state."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setSizeGripEnabled(False)
        self.setFixedHeight(tokens.STATUS_BAR_HEIGHT)

        self._account = QLabel()
        self._last_import = QLabel()
        self._lock = QLabel()
        for label in (self._account, self._last_import, self._lock):
            label.setProperty("role", "caption")

        self.addWidget(self._account)
        self.addWidget(self._dot())
        self.addWidget(self._last_import)
        self.addPermanentWidget(self._lock)

        self.set_database(None)
        self.set_last_import(None)
        self.set_locked(locked=True)

    def _dot(self) -> QLabel:
        label = QLabel(f" {SEPARATOR} ")
        label.setProperty("role", "caption")
        return label

    # -- the three facts ---------------------------------------------------

    def set_database(self, name: str | None) -> None:
        """The open file, by name only.

        Never the full path: a status bar is the most screenshotted part of
        any application, and `C:/Users/<their name>/...` is a line about the
        person rather than about their money.
        """
        self._account.setText(name or tr(NO_DATABASE))
        self._account.setAccessibleName(self._account.text())

    def set_last_import(self, when: date | None) -> None:
        text = f"Last import {to_iso(when)}" if when else tr(NEVER_IMPORTED)
        self._last_import.setText(text)
        self._last_import.setAccessibleName(text)

    def set_locked(self, *, locked: bool) -> None:
        glyph = LOCKED_GLYPH if locked else UNLOCKED_GLYPH
        word = "Locked" if locked else "Unlocked"
        self._lock.setText(f"{glyph} {word}")
        self._lock.setAccessibleName(word)
        self._lock.setProperty("state", None if locked else "good")
        style = self._lock.style()
        style.unpolish(self._lock)
        style.polish(self._lock)

    # -- reading it back ---------------------------------------------------

    @property
    def is_locked(self) -> bool:
        return self._lock.text().startswith(LOCKED_GLYPH)

    def summary(self) -> str:
        """The whole line as one string, which is what a test reads."""
        return (
            f"{self._account.text()} {SEPARATOR} "
            f"{self._last_import.text()} {SEPARATOR} {self._lock.text()}"
        )


__all__ = [
    "LOCKED_GLYPH",
    "NEVER_IMPORTED",
    "NO_DATABASE",
    "SEPARATOR",
    "UNLOCKED_GLYPH",
    "StatusBar",
]
