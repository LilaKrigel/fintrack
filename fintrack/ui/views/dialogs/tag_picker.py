"""Choosing a tag, or writing one that does not exist yet.

docs/BUILD_PLAN.md S45: "the tag picker with creation". Three decisions
shape it.

**The picker does not create anything.** It returns the word; the caller
applies it, and `services/transactions.py` makes the tag on first use. A
dialog that wrote the tag as you typed would leave a tag behind every time
somebody opened it and changed their mind - and the tag table has no undo
of its own, as S44 recorded.

**It says how much of the selection already carries a tag.** Tagging forty
rows where thirty already have the word is not the same action as tagging
forty fresh ones, and a picker that hid the difference would make Undo the
only way to find out.

**It will not make a second tag that differs only in case.** `tag.name` is
`UNIQUE` in the schema but the comparison is case-sensitive, so `Trip` and
`trip` are two different tags that read as one. The picker offers the one
that exists instead of creating its twin, and says so. The real fix is a
case-insensitive constraint in the schema, which is S08's and S23's, not
this dialog's: anything writing tags another way can still make the pair.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Final, cast

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from fintrack.core.models import Tag
from fintrack.ui.i18n import tr
from fintrack.ui.theme import tokens

TITLE: Final = "Tag"
PROMPT: Final = "Find a tag, or type a new one"
NO_TAGS_YET: Final = "No tags yet. Type a word and create the first one."
NOTHING_MATCHES: Final = "No tag matches. Create it, or try another word."
APPLY: Final = "Apply"
REMOVE: Final = "Remove"
CANCEL: Final = "Cancel"

NAME_ROLE: Final = Qt.ItemDataRole.UserRole
"""The tag's own name, beside the decorated text the list shows."""


def create_label(name: str) -> str:
    return f'Create "{name}"'


def already_exists(typed: str, existing: str) -> str:
    return f'"{typed}" already exists as "{existing}", and that one will be used'


def normalise(typed: str) -> str:
    """What the person meant: no spaces around it, no hash in front of it.

    The interface writes `#trip`, so somebody typing it back is typing the
    tag they are looking at, not a different one.
    """
    return typed.strip().lstrip("#").strip()


def coverage_sentence(on: int, total: int) -> str:
    """How much of the selection already carries the tag."""
    if total <= 1:
        return "already on it" if on else ""
    if on == 0:
        return f"on none of {total}"
    if on == total:
        return f"on all {total}"
    return f"on {on} of {total}"


def highlighted(widget: QListWidget) -> QListWidgetItem | None:
    """The current row, or nothing when no row is current.

    PySide6 types `currentItem()` as non-optional, which is not true: a
    list that nobody has arrowed into has no current item, and that is most
    of a dialog's life. Without this cast, mypy calls every check for it
    unreachable and the dialog would be written as though a list always had
    a selection.
    """
    return cast("QListWidgetItem | None", widget.currentItem())


class TagPicker(QDialog):
    """Pick a tag to apply, or to take off, or write a new one."""

    applied = Signal(str)
    removed = Signal(str)

    def __init__(
        self,
        tags: Sequence[Tag],
        *,
        applied_to: Mapping[str, int] | None = None,
        selection_size: int = 1,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._names = [tag.name for tag in tags]
        self._counts = dict(applied_to or {})
        self.selection_size = selection_size

        self.setWindowTitle(tr(TITLE))
        self.setModal(True)
        self.setAccessibleName(tr(TITLE))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(tokens.Space.M, tokens.Space.M, tokens.Space.M, tokens.Space.M)
        layout.setSpacing(tokens.Space.S)

        self.search = QLineEdit()
        self.search.setPlaceholderText(tr(PROMPT))
        self.search.setAccessibleName(tr(PROMPT))
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _: self._refresh())
        self.search.returnPressed.connect(self.apply_chosen)
        layout.addWidget(self.search)

        self.list = QListWidget()
        self.list.setAccessibleName(tr("tags"))
        self.list.currentItemChanged.connect(lambda *_: self._refresh_buttons())
        self.list.itemActivated.connect(lambda _: self.apply_chosen())
        layout.addWidget(self.list, 1)

        self.hint = QLabel()
        self.hint.setProperty("role", "caption")
        self.hint.setAccessibleName(tr("about this tag"))
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)

        buttons = QHBoxLayout()
        buttons.setSpacing(tokens.Space.S)
        self.remove_button = QPushButton(tr(REMOVE))
        self.remove_button.clicked.connect(self.remove_chosen)
        buttons.addWidget(self.remove_button)
        buttons.addStretch(1)

        self.cancel_button = QPushButton(tr(CANCEL))
        self.cancel_button.clicked.connect(self.reject)
        buttons.addWidget(self.cancel_button)

        self.apply_button = QPushButton(tr(APPLY))
        self.apply_button.setProperty("variant", "primary")
        self.apply_button.setDefault(True)
        self.apply_button.clicked.connect(self.apply_chosen)
        buttons.addWidget(self.apply_button)
        layout.addLayout(buttons)

        self._refresh()

    # -- what is in it -----------------------------------------------------

    @property
    def names(self) -> list[str]:
        return list(self._names)

    def typed(self) -> str:
        return normalise(self.search.text())

    def visible_names(self) -> list[str]:
        """What the list is showing. The list is rebuilt rather than hidden
        row by row, so what it holds is what can be seen."""
        return [str(self.list.item(row).data(NAME_ROLE)) for row in range(self.list.count())]

    def coverage(self, name: str) -> tuple[int, int]:
        return self._counts.get(name, 0), self.selection_size

    def existing_match(self, name: str) -> str | None:
        """The tag this name already is, ignoring case. See the docstring."""
        folded = name.casefold()
        return next((known for known in self._names if known.casefold() == folded), None)

    @property
    def is_new(self) -> bool:
        typed = self.typed()
        return bool(typed) and self.existing_match(typed) is None

    def chosen(self) -> str | None:
        """The tag this dialog would act on.

        A highlighted row wins, because it is the thing being looked at. A
        typed word that is an existing tag resolves to that tag, whatever
        its case. Anything else typed is a new tag.
        """
        current = highlighted(self.list)
        if current is not None:
            return str(current.data(NAME_ROLE))
        typed = self.typed()
        if not typed:
            return None
        return self.existing_match(typed) or typed

    # -- acting ------------------------------------------------------------

    def apply_chosen(self) -> str | None:
        name = self.chosen()
        if name is None:
            return None
        self.applied.emit(name)
        self.accept()
        return name

    def remove_chosen(self) -> str | None:
        """Only a tag that is actually on something can come off it."""
        name = self.chosen()
        if name is None or not self._counts.get(name, 0):
            return None
        self.removed.emit(name)
        self.accept()
        return name

    # -- keeping the screen honest ----------------------------------------

    def _refresh(self) -> None:
        self._rebuild_list()
        self._refresh_buttons()

    def _rebuild_list(self) -> None:
        wanted = self.typed().casefold()
        selected = highlighted(self.list)
        keep = None if selected is None else str(selected.data(NAME_ROLE))
        self.list.clear()
        for name in self._names:
            if wanted and wanted not in name.casefold():
                continue
            on, total = self.coverage(name)
            where = coverage_sentence(on, total)
            item = QListWidgetItem(f"#{name}" + (f"  {where}" if where else ""))
            item.setData(NAME_ROLE, name)
            self.list.addItem(item)
            if name == keep:
                self.list.setCurrentItem(item)

    def _refresh_buttons(self) -> None:
        typed = self.typed()
        name = self.chosen()
        self.apply_button.setText(create_label(typed) if self.is_new else tr(APPLY))
        self.apply_button.setEnabled(name is not None)
        self.remove_button.setEnabled(bool(name and self._counts.get(name, 0)))
        self.hint.setText(self._hint(typed, name))

    def _hint(self, typed: str, name: str | None) -> str:
        if not self._names and not typed:
            return tr(NO_TAGS_YET)
        if typed and self.list.count() == 0 and self.is_new:
            return tr(NOTHING_MATCHES)
        if typed and name is not None and name != typed:
            return already_exists(typed, name)
        if name is not None:
            on, total = self.coverage(name)
            return coverage_sentence(on, total)
        return ""


__all__ = [
    "APPLY",
    "CANCEL",
    "NAME_ROLE",
    "NOTHING_MATCHES",
    "NO_TAGS_YET",
    "PROMPT",
    "REMOVE",
    "TITLE",
    "TagPicker",
    "already_exists",
    "coverage_sentence",
    "create_label",
    "normalise",
]
