"""Dividing one transaction across categories, with the remainder in sight.

docs/BUILD_PLAN.md S45: "the split editor with live remainder", and "a split
cannot be saved unbalanced". That guarantee is made twice on purpose. The
Save button is disabled while anything is unplaced, which is what a person
meets; `save()` raises `SplitError` whatever the button looks like, which is
what a caller meets. A guarantee that lived only in an enabled state would
be one `setEnabled(True)` away from gone.

**The arithmetic is not in here.** It is in `core/splits.py`, which has no
Qt in it; docs/DESIGN.md section 2 says `ui/` holds no business logic, and
"the parts must sum to the parent" is the business. It was written beside
this file first, because `core` had nowhere to put it until S22, and moved
there unchanged.

**Nothing is written from this dialog.** It emits the splits it built and
the caller stores them, the same shape S44's screen uses: a dialog that
wrote on its way out would make Cancel a lie about work already done.

**Removing the split is its own button, not an empty save.** S22's wording
is that deleting a split restores the whole, and a transaction with no
parts is a different thing from a transaction whose parts come to nothing -
the second is a mistake and is refused.
"""

from __future__ import annotations

from collections.abc import Sequence
from enum import StrEnum
from typing import Final

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from fintrack.core.models import Category, Split, Transaction
from fintrack.core.money import Money
from fintrack.core.splits import (
    NOTHING_TO_DIVIDE,
    WHOLE,
    Balance,
    Part,
    SplitError,
    absorb_remainder,
    balance_of,
    even_parts,
    percentage_parts,
    preview_amounts,
    signed_like,
    to_splits,
    validated,
)
from fintrack.ui.i18n import tr
from fintrack.ui.models.transaction_model import UNCATEGORISED
from fintrack.ui.theme import tokens
from fintrack.ui.widgets import MoneyField, MoneyLabel

NO_CATEGORY: Final = -1
"""The combo box's stand-in for "no category". `None` in item data comes
back from Qt as an invalid QVariant, and `-1` is never a row id."""

TITLE: Final = "Split a transaction"
ADD_PART: Final = "Add a part"
DIVIDE_EVENLY: Final = "Divide equally"
REST_HERE: Final = "Put the rest here"
REMOVE_PART: Final = "Remove this part"
REMOVE_SPLIT: Final = "Remove the split"
SAVE: Final = "Save the split"
CANCEL: Final = "Cancel"

TOO_MUCH: Final = "that is more than the whole"
NOT_AN_AMOUNT: Final = "one of the amounts is not a number"

MINIMUM_PARTS: Final = 2
"""Below this it is not a split. `splitting.validated` says the same thing
to any caller; this is only what the dialog seeds itself with."""


class Mode(StrEnum):
    """How the parts are typed. Stored as `.value` in the combo box, because
    Qt flattens a StrEnum through QVariant and `currentData() is Mode.AMOUNT`
    would then be false for every mode."""

    AMOUNT = "by amount"
    PERCENT = "by percentage"


class _PartRow(QFrame):
    """One part: a category, an amount or a percentage, and a note."""

    changed = Signal()
    remove_requested = Signal(object)

    def __init__(
        self,
        categories: Sequence[Category],
        *,
        mode: Mode,
        currency: str = "ILS",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setProperty("role", "card")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(tokens.Space.S, tokens.Space.XS, tokens.Space.S, tokens.Space.XS)
        layout.setSpacing(tokens.Space.S)

        self.category = QComboBox()
        self.category.setAccessibleName(tr("category for this part"))
        self.category.addItem(tr(UNCATEGORISED), NO_CATEGORY)
        for category in categories:
            if category.id is not None:
                self.category.addItem(category.name, category.id)
        self.category.currentIndexChanged.connect(lambda _: self.changed.emit())
        layout.addWidget(self.category, 2)

        self.amount = MoneyField(currency=currency)
        self.amount.setAccessibleName(tr("amount of this part"))
        self.amount.value_changed.connect(lambda _: self.changed.emit())
        # Text that will not parse changes no value, so `value_changed` does
        # not fire - and without these two the editor would still be showing
        # the last balance that worked, with Save enabled over an unreadable
        # field. A test found exactly that. `textEdited` is connected after
        # the field's own reader, so by the time this runs the field has
        # already decided whether it understood what was typed.
        self.amount.textChanged.connect(lambda _: self.changed.emit())
        self.amount.textEdited.connect(lambda _: self.changed.emit())
        layout.addWidget(self.amount, 1)

        self.percent = QSpinBox()
        self.percent.setRange(0, WHOLE)
        self.percent.setSuffix("%")
        self.percent.setAccessibleName(tr("percentage of this part"))
        self.percent.valueChanged.connect(lambda _: self.changed.emit())
        layout.addWidget(self.percent, 1)

        self.preview = MoneyLabel(currency=currency, show_direction=False)
        self.preview.setAccessibleName(tr("what this percentage comes to"))
        layout.addWidget(self.preview, 1)

        self.note = QLineEdit()
        self.note.setPlaceholderText(tr("Note"))
        self.note.setAccessibleName(tr("note on this part"))
        layout.addWidget(self.note, 2)

        self.rest = QPushButton(tr(REST_HERE))
        self.rest.setProperty("variant", "quiet")
        self.rest.setAccessibleName(tr(REST_HERE))
        layout.addWidget(self.rest)

        self.remove = QPushButton(tr(REMOVE_PART))
        self.remove.setProperty("variant", "quiet")
        self.remove.setAccessibleName(tr(REMOVE_PART))
        self.remove.clicked.connect(lambda: self.remove_requested.emit(self))
        layout.addWidget(self.remove)

        self.set_mode(mode)

    # -- what the row holds ------------------------------------------------

    def category_id(self) -> int | None:
        chosen = self.category.currentData()
        return None if chosen == NO_CATEGORY else int(chosen)

    def set_category_id(self, category_id: int | None) -> None:
        wanted = NO_CATEGORY if category_id is None else category_id
        index = self.category.findData(wanted)
        self.category.setCurrentIndex(max(index, 0))

    def typed_amount(self) -> Money | None:
        return self.amount.value()

    def set_amount(self, amount: Money | None) -> None:
        self.amount.set_value(amount)

    def note_text(self) -> str | None:
        return self.note.text().strip() or None

    def set_mode(self, mode: Mode) -> None:
        by_amount = mode is Mode.AMOUNT
        self.amount.setVisible(by_amount)
        self.rest.setVisible(by_amount)
        self.percent.setVisible(not by_amount)
        self.preview.setVisible(not by_amount)


class SplitEditor(QDialog):
    """The split editor. Live remainder, and no way to save an unbalanced one."""

    saved = Signal(object)
    """The splits, as a tuple. The caller stores them."""

    cleared = Signal()
    """The split is to go entirely and the transaction becomes whole again."""

    def __init__(
        self,
        transaction: Transaction,
        categories: Sequence[Category],
        *,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        if transaction.amount.is_zero:
            raise SplitError(transaction_cannot_be_divided(transaction))

        self._transaction = transaction
        self._categories = list(categories)
        self.rows: list[_PartRow] = []

        self.setWindowTitle(tr(TITLE))
        self.setModal(True)
        self.setAccessibleName(tr(TITLE))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(tokens.Space.M, tokens.Space.M, tokens.Space.M, tokens.Space.M)
        layout.setSpacing(tokens.Space.SM)

        layout.addWidget(self._header())
        layout.addWidget(self._mode_row())
        layout.addWidget(self._rows_area(), 1)
        layout.addWidget(self._footer())

        self._seed()
        self._refresh()

    # -- building ----------------------------------------------------------

    def _header(self) -> QWidget:
        card = QFrame()
        card.setProperty("role", "card")
        row = QHBoxLayout(card)
        row.setContentsMargins(tokens.Space.SM, tokens.Space.S, tokens.Space.SM, tokens.Space.S)

        name = QLabel(self._transaction.merchant_raw)
        name.setProperty("role", "h2")
        row.addWidget(name)
        row.addStretch(1)

        self.total = MoneyLabel(self._transaction.amount, currency=self._transaction.currency)
        row.addWidget(self.total)
        return card

    def _mode_row(self) -> QWidget:
        holder = QWidget()
        row = QHBoxLayout(holder)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(tokens.Space.S)

        self.mode_combo = QComboBox()
        self.mode_combo.setAccessibleName(tr("how the parts are typed"))
        for mode in Mode:
            self.mode_combo.addItem(str(mode.value), mode.value)
        self.mode_combo.currentIndexChanged.connect(lambda _: self._mode_changed())
        row.addWidget(self.mode_combo)

        self.add_button = QPushButton(tr(ADD_PART))
        self.add_button.clicked.connect(lambda: self.add_part())
        row.addWidget(self.add_button)

        self.evenly_button = QPushButton(tr(DIVIDE_EVENLY))
        self.evenly_button.clicked.connect(self.divide_evenly)
        row.addWidget(self.evenly_button)

        row.addStretch(1)
        return holder

    def _rows_area(self) -> QWidget:
        self._rows_holder = QWidget()
        self._rows_layout = QVBoxLayout(self._rows_holder)
        self._rows_layout.setContentsMargins(0, 0, 0, 0)
        self._rows_layout.setSpacing(tokens.Space.XS)
        self._rows_layout.addStretch(1)

        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setWidget(self._rows_holder)
        area.setFrameShape(QFrame.Shape.NoFrame)
        return area

    def _footer(self) -> QWidget:
        card = QFrame()
        card.setProperty("role", "card")
        row = QHBoxLayout(card)
        row.setContentsMargins(tokens.Space.SM, tokens.Space.S, tokens.Space.SM, tokens.Space.S)
        row.setSpacing(tokens.Space.S)

        self.remainder = MoneyLabel(currency=self._transaction.currency)
        self.remainder.setAccessibleName(tr("what is still unplaced"))
        row.addWidget(self.remainder)

        self.summary = QLabel()
        self.summary.setProperty("role", "body")
        self.summary.setAccessibleName(tr("how the split stands"))
        row.addWidget(self.summary)
        row.addStretch(1)

        self.clear_button = QPushButton(tr(REMOVE_SPLIT))
        self.clear_button.setProperty("variant", "danger")
        self.clear_button.clicked.connect(self.clear_split)
        self.clear_button.setVisible(bool(self._transaction.splits))
        row.addWidget(self.clear_button)

        self.cancel_button = QPushButton(tr(CANCEL))
        self.cancel_button.clicked.connect(self.reject)
        row.addWidget(self.cancel_button)

        self.save_button = QPushButton(tr(SAVE))
        self.save_button.setProperty("variant", "primary")
        self.save_button.setDefault(True)
        self.save_button.clicked.connect(self._save_clicked)
        row.addWidget(self.save_button)
        return card

    def _seed(self) -> None:
        """Existing parts if there are any, two empty ones if there are not."""
        if self._transaction.splits:
            for split in self._transaction.splits:
                row = self.add_part()
                row.set_category_id(split.category_id)
                row.set_amount(split.amount)
                row.note.setText(split.note or "")
            return
        for index in range(MINIMUM_PARTS):
            row = self.add_part()
            if index == 0:
                row.set_category_id(self._transaction.category_id)

    # -- the rows ----------------------------------------------------------

    def add_part(self) -> _PartRow:
        row = _PartRow(self._categories, mode=self.mode, currency=self._transaction.currency)
        row.changed.connect(self._refresh)
        row.remove_requested.connect(self.remove_part)
        row.rest.clicked.connect(lambda: self.give_remainder_to(self.rows.index(row)))
        self._rows_layout.insertWidget(self._rows_layout.count() - 1, row)
        self.rows.append(row)
        self._refresh()
        return row

    def remove_part(self, row: _PartRow) -> None:
        if row not in self.rows:
            return
        self.rows.remove(row)
        row.setParent(None)
        row.deleteLater()
        self._refresh()

    def divide_evenly(self) -> None:
        """Equal parts that sum back exactly, whatever the amount divides into."""
        if not self.rows:
            return
        self.mode = Mode.AMOUNT
        for row, part in zip(
            self.rows, even_parts(self.total_amount, self.categories()), strict=True
        ):
            row.set_amount(part.amount)
        self._refresh()

    def give_remainder_to(self, index: int) -> None:
        """S22's rebalancing: whatever is unplaced goes to one part.

        Amount mode only. In percentage mode the remainder is a percentage,
        and the button that calls this is not on screen - but the method is
        public, so it says no rather than dividing by a stale number.
        """
        if self.mode is Mode.PERCENT:
            return
        parts = absorb_remainder(self.total_amount, self.parts(), index)
        for row, part in zip(self.rows, parts, strict=True):
            row.set_amount(part.amount)
        self._refresh()

    # -- what it holds -----------------------------------------------------

    @property
    def total_amount(self) -> Money:
        return self._transaction.amount

    @property
    def mode(self) -> Mode:
        return Mode(self.mode_combo.currentData())

    @mode.setter
    def mode(self, mode: Mode) -> None:
        index = self.mode_combo.findData(mode.value)
        if index >= 0:
            self.mode_combo.setCurrentIndex(index)

    def categories(self) -> list[int | None]:
        return [row.category_id() for row in self.rows]

    def percentages(self) -> list[int]:
        return [row.percent.value() for row in self.rows]

    def parts(self) -> list[Part]:
        """The parts as they stand - one per row, with the transaction's sign.

        One per row even when a row is empty, which keeps the rows and the
        parts the same list in two places and makes an untouched row a part
        of nothing: `validated` refuses that by name rather than quietly
        saving a split with a row missing from it.

        In percentage mode the parts exist only once the percentages come to
        a hundred: below that there is no answer to "how much is this row",
        only a preview, and returning a rounded guess as a part is how an
        editor saves something the user never saw.
        """
        if self.mode is Mode.PERCENT:
            if sum(self.percentages()) != WHOLE:
                return []
            parts = percentage_parts(self.total_amount, self.percentages(), self.categories())
            return [
                Part(amount=part.amount, category_id=part.category_id, note=row.note_text())
                for part, row in zip(parts, self.rows, strict=True)
            ]
        return [
            Part(
                amount=self._amount_of(row),
                category_id=row.category_id(),
                note=row.note_text(),
            )
            for row in self.rows
        ]

    def _amount_of(self, row: _PartRow) -> Money:
        typed = row.typed_amount()
        return Money.zero() if typed is None else signed_like(self.total_amount, typed)

    def balance(self) -> Balance:
        return balance_of(self.total_amount, self.parts(), currency=self._transaction.currency)

    def splits(self) -> tuple[Split, ...]:
        return tuple(to_splits(self._transaction.id, validated(self.total_amount, self.parts())))

    @property
    def can_save(self) -> bool:
        try:
            validated(self.total_amount, self.parts())
        except SplitError:
            return False
        return self._all_amounts_read()

    # -- saving ------------------------------------------------------------

    def save(self) -> tuple[Split, ...]:
        """The splits, or `SplitError`. This is the guarantee, not the button."""
        splits = self.splits()
        self.saved.emit(splits)
        self.accept()
        return splits

    def clear_split(self) -> None:
        self.cleared.emit()
        self.accept()

    def _save_clicked(self) -> None:
        if self.can_save:
            self.save()

    # -- keeping the screen honest ----------------------------------------

    def _mode_changed(self) -> None:
        for row in self.rows:
            row.set_mode(self.mode)
        self._refresh()

    def _refresh(self) -> None:
        """The live remainder, after every keystroke that could move it."""
        if self.mode is Mode.PERCENT:
            self._refresh_percent()
        else:
            self._refresh_amount()
        self.save_button.setEnabled(self.can_save)

    def _refresh_amount(self) -> None:
        balance = self.balance()
        self.remainder.set_amount(balance.remainder)
        unreadable = "" if self._all_amounts_read() else f" - {tr(NOT_AN_AMOUNT)}"
        self.summary.setText(f"{balance.sentence()}{unreadable}")
        self.summary.setAccessibleName(f"{balance.state.value}: {balance.sentence()}")
        for row in self.rows:
            row.preview.set_amount(None)

    def _refresh_percent(self) -> None:
        given = sum(self.percentages())
        previews = preview_amounts(self.total_amount, self.percentages())
        if previews is None:
            self.remainder.set_amount(None)
            self.summary.setText(tr(TOO_MUCH))
            self.summary.setAccessibleName(tr(TOO_MUCH))
            for row in self.rows:
                row.preview.set_amount(None)
            return

        for row, amount in zip(self.rows, previews, strict=True):
            row.preview.set_amount(amount)
        left = WHOLE - given
        self.remainder.set_amount(self.balance().remainder if left == 0 else None)
        sentence = "every agora is placed" if left == 0 else f"{left}% still to place"
        self.summary.setText(sentence)
        self.summary.setAccessibleName(sentence)

    def _all_amounts_read(self) -> bool:
        """Text that will not parse leaves the field marked and the old value in it.

        `MoneyField` deliberately keeps the last amount it understood, so a
        row being retyped as `1,2` still reports the number it held before.
        Without this check that stale number could balance a split and be
        saved - the one case where a half-typed amount becomes a decision.
        """
        if self.mode is Mode.PERCENT:
            return True
        return all(row.amount.is_valid for row in self.rows)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        """Enter saves when there is something to save, and never otherwise."""
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._save_clicked()
            return
        super().keyPressEvent(event)


def transaction_cannot_be_divided(transaction: Transaction) -> str:
    return f"{transaction.merchant_raw}: {NOTHING_TO_DIVIDE}"


__all__ = [
    "ADD_PART",
    "CANCEL",
    "DIVIDE_EVENLY",
    "MINIMUM_PARTS",
    "NOT_AN_AMOUNT",
    "NO_CATEGORY",
    "REMOVE_PART",
    "REMOVE_SPLIT",
    "REST_HERE",
    "SAVE",
    "TITLE",
    "TOO_MUCH",
    "Mode",
    "SplitEditor",
]
