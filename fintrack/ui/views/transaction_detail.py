"""One transaction, and where every part of it came from.

docs/DESIGN.md section 8 asks this pane for both dates, the raw text from the
file, the import it came from, the rule or model that chose the category and
why, splits, tags, notes and attachments. Section 9 says why: "automatic
decisions are visible - every auto-categorised row carries a badge saying so,
and one click shows why and overrides it."

So the organising idea here is **provenance, not display**. Each field says
where it got its value, and the ones a machine decided say which machine and
how sure it was. A pane that showed the category without saying it was a
guess would be the thing section 9 exists to prevent.

Two decisions worth stating.

**An absent value is named, not blank.** "No note", "Not categorised", "Typed
in by hand" - because a blank row in a detail pane reads as a rendering fault,
and the difference between "this transaction has no import" and "this pane
failed to load the import" is exactly what a user needs to be able to see.

**What the file actually said is kept verbatim.** `merchant_raw` is shown as
it came out of the statement, direction marks and all, beside the tidied name.
That is the field somebody checks when a merchant looks wrong, and tidying it
here would hide the only evidence of what went in.
"""

from __future__ import annotations

from typing import Final

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFormLayout,
    QFrame,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from fintrack.core.models import CategorySource, ImportBatch, Transaction
from fintrack.storage.repositories import Repositories
from fintrack.ui.i18n import tr
from fintrack.ui.theme import tokens
from fintrack.ui.widgets import SURE_ENOUGH, ConfidenceBadge, Decision, MoneyLabel, isolate

NOT_CATEGORISED: Final = "Not categorised"
NO_NOTE: Final = "No note"
NO_TAGS: Final = "No tags"
NO_IMPORT: Final = "Not from an import"
BY_HAND: Final = "Typed in by hand"
NO_SELECTION: Final = "Select a transaction to see where it came from."

_DECISION_FOR: Final[dict[CategorySource, Decision]] = {
    CategorySource.RULE: Decision.RULE,
    CategorySource.MERCHANT: Decision.MERCHANT,
    CategorySource.LEARNED: Decision.LEARNED,
}
"""`CategorySource` is how the ledger records it; `Decision` is how the chip
reads. `USER` has no entry on purpose - a category somebody typed is not a
decision with a confidence, and badging it would invite doubt about the one
value in the row that is certain."""


def decision_for(transaction: Transaction) -> Decision | None:
    """Which badge a category wears, or none when a person chose it.

    Below `SURE_ENOUGH` any automatic choice reads as a guess whatever
    mechanism produced it, which is the rule in `ui/widgets/chips.py` and is
    applied here rather than restated.
    """
    source = transaction.category_source
    if source is None or source is CategorySource.USER:
        return None
    confidence = transaction.confidence
    if confidence is not None and confidence < SURE_ENOUGH:
        return Decision.GUESS
    return _DECISION_FOR.get(source, Decision.GUESS)


def why_this_category(transaction: Transaction, category_name: str | None) -> str:
    """The sentence under the category: what chose it, and how sure.

    Plain words rather than an enum name. "Learned from your corrections,
    82% sure" is something a person can disagree with; `LEARNED/82` is not.
    """
    if transaction.category_id is None:
        return "Nothing has chosen a category for this yet."
    name = category_name or "a category"
    source = transaction.category_source
    if source is None:
        return f"{name}. How it was chosen was not recorded."
    if source is CategorySource.USER:
        return f"{name}, {tr(BY_HAND).lower()}."

    reason = {
        CategorySource.RULE: "chosen by one of your rules",
        CategorySource.MERCHANT: "this merchant's usual category",
        CategorySource.LEARNED: "learned from your corrections",
    }.get(source, "chosen automatically")
    if transaction.confidence is None:
        return f"{name}, {reason}."
    return f"{name}, {reason}, {transaction.confidence}% sure."


class TransactionDetail(QWidget):
    """The right-hand pane: one transaction, with its provenance."""

    categorise_requested = Signal()
    """The "override" of docs/DESIGN.md section 9. The pane does not own the
    category picker - that is S45 - so it asks."""

    def __init__(self, repos: Repositories, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._repos = repos
        self._transaction: Transaction | None = None
        self._values: dict[str, str] = {}

        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(tokens.Space.M)

        self.empty = QLabel(tr(NO_SELECTION))
        self.empty.setProperty("role", "body")
        self.empty.setWordWrap(True)
        column.addWidget(self.empty)

        self.card = QFrame()
        self.card.setProperty("role", "card")
        inner = QVBoxLayout(self.card)
        inner.setSpacing(tokens.Space.S)

        self.merchant = QLabel()
        self.merchant.setProperty("role", "h2")
        self.merchant.setWordWrap(True)
        inner.addWidget(self.merchant)

        self.amount = MoneyLabel()
        inner.addWidget(self.amount)

        # `ConfidenceBadge` takes its decision at construction and has no
        # setter, so the badge is replaced rather than updated. A holder
        # keeps it in the right place in the column while it comes and goes.
        self._badge_holder = QWidget()
        badge_row = QVBoxLayout(self._badge_holder)
        badge_row.setContentsMargins(0, 0, 0, 0)
        self.badge: ConfidenceBadge | None = None
        inner.addWidget(self._badge_holder)

        self.why = QLabel()
        self.why.setProperty("role", "caption")
        self.why.setWordWrap(True)
        inner.addWidget(self.why)

        self.override = QPushButton(tr("Change category"))
        self.override.setProperty("variant", "quiet")
        self.override.clicked.connect(self.categorise_requested)
        inner.addWidget(self.override)

        self.fields = QFormLayout()
        self.fields.setSpacing(tokens.Space.S)
        self.labels: dict[str, QLabel] = {}
        for name in (
            "Purchased",
            "Charged",
            "Account",
            "As the file said it",
            "Tags",
            "Splits",
            "Note",
            "Imported from",
            "Row in the file",
        ):
            value = QLabel()
            value.setProperty("role", "body")
            value.setWordWrap(True)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.labels[name] = value
            self.fields.addRow(name, value)
        inner.addLayout(self.fields)
        inner.addStretch(1)

        column.addWidget(self.card, stretch=1)
        self.show_transaction(None)

    # -- what it is showing ------------------------------------------------

    @property
    def transaction(self) -> Transaction | None:
        return self._transaction

    def show_transaction(self, transaction_id: int | None) -> None:
        """Load one transaction whole - splits and tags included.

        By id rather than by the row the table already has, because the
        table's rows come from `page()`, which deliberately loads neither.
        `get()` is one indexed query and was measured at 0.04 ms.
        """
        if transaction_id is None:
            self._transaction = None
            self.empty.show()
            self.card.hide()
            return

        txn = self._repos.transactions.get(transaction_id)
        self._transaction = txn
        self.empty.hide()
        self.card.show()

        self.merchant.setText(isolate(self._display_name(txn)))
        self.merchant.setAccessibleName(self._display_name(txn))
        self.amount.set_amount(txn.amount)

        category = self._category_name(txn)
        self.why.setText(why_this_category(txn, category))
        self._show_badge(decision_for(txn), txn.confidence or 0)

        self._set("Purchased", txn.purchase_date.isoformat())
        self._set("Charged", self._charged_text(txn))
        self._set("Account", self._account_name(txn))
        self._set("As the file said it", txn.merchant_raw)
        self._set("Tags", ", ".join(sorted(txn.tags)) or tr(NO_TAGS))
        self._set("Splits", self._splits_text(txn))
        self._set("Note", txn.note or tr(NO_NOTE))
        self._set("Imported from", self._import_text(txn))
        self._set("Row in the file", "" if txn.source_row is None else str(txn.source_row))

    def _show_badge(self, decision: Decision | None, confidence: int) -> None:
        layout = self._badge_holder.layout()
        assert layout is not None
        if self.badge is not None:
            layout.removeWidget(self.badge)
            self.badge.setParent(None)
            self.badge.deleteLater()
            self.badge = None
        if decision is None:
            return
        self.badge = ConfidenceBadge(decision, confidence)
        self.badge.explain_requested.connect(self.categorise_requested)
        layout.addWidget(self.badge)

    def _set(self, name: str, text: str) -> None:
        label = self.labels[name]
        label.setText(isolate(text) if text else "-")
        label.setAccessibleName(f"{name}: {text or 'nothing'}")
        self._values[name] = text

    def value_of(self, name: str) -> str:
        """What a field says, without the direction marks.

        The label holds the isolated form, which is what keeps a Hebrew
        merchant and an ISO date the right way round inside a right-to-left
        paragraph. Those marks are for the eye; a caller asking what the
        field says wants the value.
        """
        return self._values.get(name, "")

    # -- the parts that need a lookup --------------------------------------

    def _display_name(self, txn: Transaction) -> str:
        if txn.merchant_id is None:
            return txn.merchant_raw
        merchant = self._repos.merchants.get(txn.merchant_id)
        return merchant.display_name or txn.merchant_raw

    def _category_name(self, txn: Transaction) -> str | None:
        if txn.category_id is None:
            return None
        return self._repos.categories.get(txn.category_id).name

    def _account_name(self, txn: Transaction) -> str:
        return self._repos.accounts.get(txn.account_id).name

    @staticmethod
    def _charged_text(txn: Transaction) -> str:
        """The charge date, and whether it was really in the file.

        An Israeli card statement often carries one date per row, and the
        charge date is then worked out from the billing day rather than
        read. Saying which is the difference between a date and a guess
        that looks like one.
        """
        if txn.dates_are_same_source:
            return f"{txn.charge_date.isoformat()} (the file gave one date for both)"
        return txn.charge_date.isoformat()

    @staticmethod
    def _splits_text(txn: Transaction) -> str:
        if not txn.splits:
            return "Not split"
        return ", ".join(f"{split.amount.format()}" for split in txn.splits)

    def _import_text(self, txn: Transaction) -> str:
        if txn.import_id is None:
            return tr(NO_IMPORT)
        batch: ImportBatch = self._repos.imports.get(txn.import_id)
        return f"{batch.file_name}, {batch.imported_at.date().isoformat()}"


__all__ = [
    "BY_HAND",
    "NOT_CATEGORISED",
    "NO_IMPORT",
    "NO_NOTE",
    "NO_SELECTION",
    "NO_TAGS",
    "TransactionDetail",
    "decision_for",
    "why_this_category",
]
