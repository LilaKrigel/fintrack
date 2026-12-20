"""Choosing a category, and the offer to correct the rest of the merchant.

docs/BUILD_PLAN.md S45: "the category picker with search and the 'also
apply to N others' offer", and "'apply to others' states the exact count
before acting". docs/DESIGN.md section 9.4 puts it as a principle:
"correcting once offers to correct always - proposed, never assumed".

**The count is exact because the rows are in hand.** The offer is not a
`COUNT(*)` that is then re-queried at the moment of acting: the merchant's
other transactions are fetched once when the dialog opens, and the offer is
the length of that list after the selection and the rows already in the
chosen category are taken out of it. The number on the button and the rows
the button changes are the same list, so the two cannot drift apart while
somebody reads the question.

**One query, not one per keystroke.** Which rows belong to the merchant
does not depend on the category being highlighted, so arrowing down the
list recomputes the offer in Python and touches the database not at all.

**The offer has a ceiling, and says so.** Fetching a merchant's whole
history is only safe because it is bounded; past `OFFER_CAP` rows the offer
is withdrawn and the dialog says to filter the table and categorise there,
which is the same action done where it belongs. Making it unbounded would
mean one click writing an unbounded number of audit rows.

**Clearing the category is an action, not an empty choice.** A wrong
automatic category that the user wants gone rather than replaced is the
case S44 left `category_id=None` for, so it is the first row of the list.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, cast

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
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

from fintrack.core.models import Category, Transaction
from fintrack.storage.repositories import Repositories, TransactionFilter
from fintrack.ui.i18n import tr
from fintrack.ui.theme import tokens

TITLE: Final = "Category"
PROMPT: Final = "Find a category"
CLEAR_IT: Final = "Clear the category"
APPLY: Final = "Apply"
CANCEL: Final = "Cancel"
NOTHING_MATCHES: Final = "No category matches. Try another word."

SEPARATOR: Final = " / "
"""Between a parent and its child, so that two categories called "Other"
can be told apart."""

NO_CATEGORY: Final = -1
"""The list row that clears the category. `None` in item data comes back
from Qt as an invalid QVariant; `-1` is never a row id."""

CATEGORY_ROLE: Final = Qt.ItemDataRole.UserRole

OFFER_CAP: Final = 1000
"""Above this many transactions for one merchant the offer is withdrawn.
See the module docstring: the cap is what makes fetching them safe."""

NOTHING_SELECTED: Final = "Nothing is selected."
CHOOSE_FIRST: Final = "Choose a category to see what else it could apply to."
MIXED_MERCHANTS: Final = "These transactions are from different merchants."
UNKNOWN_MERCHANT: Final = "This merchant has not been recognised yet, so there is nothing to match."
NO_OTHERS: Final = "There are no others from this merchant to change."


def too_many(merchant_name: str, cap: int = OFFER_CAP) -> str:
    """Said without a number, because the exact one was never counted.

    The fetch stops one row past the cap, so all this knows is "more than
    the cap" - and an offer whose whole promise is an exact count must not
    guess at one here.
    """
    return (
        f"{merchant_name} has more than {cap} transactions, more than this offer takes on. "
        "Filter the table by the merchant and categorise them there."
    )


def path_of(category: Category, by_id: dict[int, Category]) -> str:
    """ "Food / Groceries" - the parent is part of the name you search."""
    if category.parent_id is None:
        return category.name
    parent = by_id.get(category.parent_id)
    return category.name if parent is None else f"{parent.name}{SEPARATOR}{category.name}"


@dataclass(frozen=True, slots=True)
class Neighbourhood:
    """The merchant's other transactions, fetched once when the dialog opens."""

    merchant_name: str = ""
    merchant_id: int | None = None
    rows: tuple[Transaction, ...] = ()
    refusal: str | None = None


@dataclass(frozen=True, slots=True)
class Offer:
    """What "also apply to the others" would do, or why it cannot be offered."""

    merchant_name: str = ""
    ids: tuple[int, ...] = ()
    refusal: str | None = None

    @property
    def count(self) -> int:
        return len(self.ids)

    @property
    def is_open(self) -> bool:
        return self.refusal is None

    def sentence(self) -> str:
        if self.refusal is not None:
            return self.refusal
        if self.count == 1:
            return f"Also apply to the other {self.merchant_name} transaction?"
        return f"Also apply to the {self.count} other {self.merchant_name} transactions?"


def look_around(
    repos: Repositories, selection: Sequence[Transaction], *, cap: int = OFFER_CAP
) -> Neighbourhood:
    """The one database read this offer makes."""
    if not selection:
        return Neighbourhood(refusal=tr(NOTHING_SELECTED))
    merchant_ids = {transaction.merchant_id for transaction in selection}
    if len(merchant_ids) > 1:
        return Neighbourhood(refusal=tr(MIXED_MERCHANTS))
    merchant_id = next(iter(merchant_ids))
    if merchant_id is None:
        return Neighbourhood(refusal=tr(UNKNOWN_MERCHANT))

    name = repos.merchants.get(merchant_id).display_name
    rows = repos.transactions.page(TransactionFilter(merchant_ids=(merchant_id,)), limit=cap + 1)
    if len(rows) > cap:
        return Neighbourhood(name, merchant_id, refusal=too_many(name, cap))
    return Neighbourhood(name, merchant_id, tuple(rows))


def offer_in(
    neighbourhood: Neighbourhood, selection: Sequence[Transaction], category_id: int | None
) -> Offer:
    """The offer for one category, in Python, from rows already in hand."""
    if neighbourhood.refusal is not None:
        return Offer(neighbourhood.merchant_name, refusal=neighbourhood.refusal)
    chosen = {transaction.id for transaction in selection}
    others = tuple(
        row.id
        for row in neighbourhood.rows
        if row.id is not None and row.id not in chosen and row.category_id != category_id
    )
    if not others:
        return Offer(neighbourhood.merchant_name, refusal=tr(NO_OTHERS))
    return Offer(neighbourhood.merchant_name, others)


@dataclass(frozen=True, slots=True)
class Choice:
    """What the dialog decided: the category, and every row it applies to."""

    category_id: int | None
    ids: tuple[int, ...]
    others: int = 0

    def sentence(self) -> str:
        if not self.others:
            return f"{len(self.ids)} selected"
        return f"{len(self.ids) - self.others} selected and {self.others} others"


def highlighted(widget: QListWidget) -> QListWidgetItem | None:
    """The current row, or nothing when no row is current.

    PySide6 types `currentItem()` as non-optional, which is not true: a
    list that nobody has arrowed into has no current item, and that is most
    of a dialog's life. Without this cast, mypy calls every check for it
    unreachable and the dialog would be written as though a list always had
    a selection.
    """
    return cast("QListWidgetItem | None", widget.currentItem())


class CategoryPicker(QDialog):
    """Search the categories, pick one, and be offered the rest of the merchant."""

    chosen = Signal(object)
    """A `Choice`. The caller writes it, in one batch, so one undo covers it."""

    def __init__(
        self,
        categories: Sequence[Category],
        *,
        selection: Sequence[Transaction],
        repos: Repositories | None = None,
        cap: int = OFFER_CAP,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._categories = list(categories)
        self._by_id = {c.id: c for c in self._categories if c.id is not None}
        self._selection = list(selection)
        self._neighbourhood = (
            Neighbourhood(refusal=tr(NOTHING_SELECTED))
            if repos is None
            else look_around(repos, self._selection, cap=cap)
        )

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
        self.list.setAccessibleName(tr("categories"))
        self.list.currentItemChanged.connect(lambda *_: self._refresh_offer())
        self.list.itemActivated.connect(lambda _: self.apply_chosen())
        layout.addWidget(self.list, 1)

        self.also = QCheckBox()
        self.also.setAccessibleName(tr("also apply to the others"))
        self.also.toggled.connect(lambda _: self._refresh_apply())
        layout.addWidget(self.also)

        self.note = QLabel()
        self.note.setProperty("role", "caption")
        self.note.setWordWrap(True)
        self.note.setAccessibleName(tr("why there is no offer"))
        layout.addWidget(self.note)

        buttons = QHBoxLayout()
        buttons.setSpacing(tokens.Space.S)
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

    def visible_paths(self) -> list[str]:
        return [self.list.item(row).text() for row in range(self.list.count())]

    def category_id(self) -> int | None:
        current = highlighted(self.list)
        if current is None:
            return None
        found = current.data(CATEGORY_ROLE)
        return None if found == NO_CATEGORY else int(found)

    def set_category_id(self, category_id: int | None) -> None:
        wanted = NO_CATEGORY if category_id is None else category_id
        for row in range(self.list.count()):
            item = self.list.item(row)
            if item.data(CATEGORY_ROLE) == wanted:
                self.list.setCurrentItem(item)
                return

    @property
    def has_choice(self) -> bool:
        return highlighted(self.list) is not None

    def offer(self) -> Offer:
        """What the others would be, for the category currently highlighted.

        An offer needs a category: with nothing highlighted there is no
        "apply this to them", and answering for the top of the list would
        be an offer about a choice nobody has made.
        """
        if not self.has_choice:
            return Offer(self._neighbourhood.merchant_name, refusal=tr(CHOOSE_FIRST))
        return offer_in(self._neighbourhood, self._selection, self.category_id())

    def selected_ids(self) -> tuple[int, ...]:
        return tuple(t.id for t in self._selection if t.id is not None)

    def ids_to_apply(self) -> tuple[int, ...]:
        """The selection, and the others when the offer was accepted.

        One list, so the caller writes one batch and one Undo takes the
        whole correction back - including the part the user was offered.
        """
        offer = self.offer()
        if not (self.also.isChecked() and offer.is_open):
            return self.selected_ids()
        return (*self.selected_ids(), *offer.ids)

    # -- acting ------------------------------------------------------------

    def apply_chosen(self) -> Choice | None:
        if not self.has_choice:
            return None
        offer = self.offer()
        accepted = self.also.isChecked() and offer.is_open
        choice = Choice(
            category_id=self.category_id(),
            ids=self.ids_to_apply(),
            others=offer.count if accepted else 0,
        )
        self.chosen.emit(choice)
        self.accept()
        return choice

    # -- keeping the screen honest ----------------------------------------

    def _refresh(self) -> None:
        self._rebuild_list()
        self._refresh_offer()

    def _rebuild_list(self) -> None:
        wanted = self.search.text().strip().casefold()
        keep = highlighted(self.list)
        keep_id = None if keep is None else keep.data(CATEGORY_ROLE)
        self.list.clear()

        clear_row = QListWidgetItem(tr(CLEAR_IT))
        clear_row.setData(CATEGORY_ROLE, NO_CATEGORY)
        if not wanted or wanted in tr(CLEAR_IT).casefold():
            self.list.addItem(clear_row)

        for category in self._categories:
            if category.id is None:
                continue
            path = path_of(category, self._by_id)
            if wanted and wanted not in path.casefold():
                continue
            item = QListWidgetItem(path)
            item.setData(CATEGORY_ROLE, category.id)
            self.list.addItem(item)

        self._restore(keep_id)

    def _restore(self, keep_id: object) -> None:
        for row in range(self.list.count()):
            item = self.list.item(row)
            if item.data(CATEGORY_ROLE) == keep_id:
                self.list.setCurrentItem(item)
                return

    def _refresh_offer(self) -> None:
        offer = self.offer()
        if offer.is_open:
            self.also.setText(offer.sentence())
        else:
            self.also.setChecked(False)
        self.also.setVisible(offer.is_open)
        self._refresh_note(offer)
        self._refresh_apply()

    def _refresh_note(self, offer: Offer) -> None:
        """One line under the list: what is missing, or why there is no offer.

        docs/DESIGN.md section 9.6 - a dialog that showed an empty list and
        said nothing would leave the person to guess whether the search was
        wrong or the database was empty.
        """
        if not self.list.count():
            self.note.setText(tr(NOTHING_MATCHES))
            return
        self.note.setText(tr("" if offer.is_open else offer.sentence()))

    def _refresh_apply(self) -> None:
        self.apply_button.setEnabled(self.has_choice)
        if not self.has_choice:
            self.apply_button.setText(tr(APPLY))
            return
        count = len(self.ids_to_apply())
        self.apply_button.setText(f"{tr(APPLY)} to {count}" if count > 1 else tr(APPLY))


__all__ = [
    "APPLY",
    "CANCEL",
    "CATEGORY_ROLE",
    "CLEAR_IT",
    "MIXED_MERCHANTS",
    "NOTHING_MATCHES",
    "NOTHING_SELECTED",
    "NO_CATEGORY",
    "NO_OTHERS",
    "OFFER_CAP",
    "PROMPT",
    "SEPARATOR",
    "TITLE",
    "UNKNOWN_MERCHANT",
    "CategoryPicker",
    "Choice",
    "Neighbourhood",
    "Offer",
    "look_around",
    "offer_in",
    "path_of",
    "too_many",
]
