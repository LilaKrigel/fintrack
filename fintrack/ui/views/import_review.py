"""The last thing a user sees before anything is written.

This is step three of the import wizard, and it is the step the other two
exist to reach. Everything here is in service of one question: *if I press
the button, what will be true that is not true now?*

Three decisions are worth defending.

**Every row of the file is in the table, including the ones that failed.**
An import screen that lists only what it managed to read is how four
unreadable rows out of three hundred go unnoticed, and the user discovers
them a month later as a balance that is wrong by an amount they cannot find.
Unreadable rows sit in their place in the file, badged, with the reason.

**There are five badges, where docs/DESIGN.md names four.** The fifth is
`skipped` - the rows a template drops on purpose, a total line or a row
before the cutoff. They are not transactions and must not be imported, but
they were in the file, and a row that is in the file and not on this screen
has been deleted silently. Naming them is cheaper than the alternative.

**The reconciliation banner refuses to tick when nothing was checked.** None
of the templates in this project capture a closing balance - the column
exists in `ColumnMap` and the normaliser does not read it - so the honest
default is not a green tick but a request: type the balance from your
statement and this will check it. A banner that said nothing when it knew
nothing would read, at a glance, exactly like one that had checked.

The check is run against the ledger *as it would be after the import*,
because that is the question the user is asking. Run against the ledger as
it is, the gap would be the whole statement and the banner would be useless
on every first import.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from enum import IntEnum, StrEnum
from typing import Final

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPersistentModelIndex, Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from fintrack.core.models import Account, BalanceAssertion, BalanceSource, Transaction
from fintrack.core.money import Money
from fintrack.core.reconcile import Reconciliation, reconcile
from fintrack.ingest.dedup import Verdict
from fintrack.ingest.normalize import RowProblem
from fintrack.ingest.pipeline import ImportPreview
from fintrack.ui.theme import tokens
from fintrack.ui.widgets import DataTable, MoneyField, isolate
from fintrack.ui.widgets.table import SORT_KEY

_Index = QModelIndex | QPersistentModelIndex

_NO_PARENT: Final = QModelIndex()
"""Qt asks a flat model for its row count with an invalid parent. One
shared instance rather than a default argument that constructs a QObject
at import time."""


# ---------------------------------------------------------------------------
# What a row of the file turned out to be
# ---------------------------------------------------------------------------


class RowBadge(StrEnum):
    """The state of one row of the file, as the review table shows it."""

    NEW = "new"
    DUPLICATE = "duplicate"
    NEEDS_REVIEW = "needs review"
    SKIPPED = "skipped"
    UNREADABLE = "could not read"

    @property
    def glyph(self) -> str:
        """A mark beside the word, never instead of it.

        ASCII on purpose: these sit in a table cell next to Hebrew merchant
        names, and a glyph that needs a font the user may not have is a
        glyph that renders as a box in the one column that has to be read at
        a glance.
        """
        return {
            RowBadge.NEW: "+",
            RowBadge.DUPLICATE: "=",
            RowBadge.NEEDS_REVIEW: "?",
            RowBadge.SKIPPED: "-",
            RowBadge.UNREADABLE: "!",
        }[self]

    @property
    def status(self) -> str | None:
        """The reserved status colour this badge wears, if any.

        Colour is the third channel here, after the word and the glyph, and
        it is reserved for the two states that need acting on. `new` is not
        coloured: the overwhelming majority of rows are new, and a table
        that is entirely green says nothing.
        """
        return {
            RowBadge.NEEDS_REVIEW: "warning",
            RowBadge.UNREADABLE: "critical",
        }.get(self)

    @property
    def will_import(self) -> bool:
        return self is RowBadge.NEW

    def __str__(self) -> str:
        return f"{self.glyph} {self.value}"


_BADGE_FOR_VERDICT: Final = {
    Verdict.NEW: RowBadge.NEW,
    Verdict.DUPLICATE: RowBadge.DUPLICATE,
    Verdict.NEEDS_REVIEW: RowBadge.NEEDS_REVIEW,
}


def badge_for(verdict: Verdict) -> RowBadge:
    """The badge a dedup verdict wears.

    A `KeyError` here is the right failure: a verdict this screen has never
    heard of must not quietly become "new" and get written to the ledger.
    """
    return _BADGE_FOR_VERDICT[verdict]


@dataclass(frozen=True, slots=True)
class ReviewRow:
    """One line of the review table - a row of the file, read or not."""

    badge: RowBadge
    source_row: int | None
    merchant: str
    why: str
    purchase_date: date | None = None
    charge_date: date | None = None
    amount: Money | None = None

    @property
    def will_import(self) -> bool:
        return self.badge.will_import


def _problem_row(problem: RowProblem, badge: RowBadge) -> ReviewRow:
    """A row that produced no transaction, as a line of the table.

    The merchant cell is left empty rather than filled with the cell that
    caused the trouble. That was the first thing tried and it is wrong: a
    row whose date would not parse then shows `not a date` under the
    heading *Merchant*, which is a false statement about the file. The bad
    value belongs in the reason, beside the column it came from, and the
    row number is what the user needs to go and look.
    """
    where = f" ({problem.column})" if problem.column else ""
    shown = f": {problem.raw!r}" if problem.raw and problem.raw not in problem.reason else ""
    return ReviewRow(
        badge=badge,
        source_row=problem.source_row,
        merchant="",
        why=f"{problem.reason}{where}{shown}",
    )


def review_rows(preview: ImportPreview) -> tuple[ReviewRow, ...]:
    """Every row of the file, in the order the file had them.

    Ordered by the row number in the source rather than by what happened to
    it, because the user's next move after seeing `row 47 could not read` is
    to open the file and look at row 47, and a table sorted by badge makes
    them hunt for it.
    """
    lost: dict[int | None, str] = {w.source_row: w.reason for w in preview.warnings}

    rows: list[ReviewRow] = []
    for classified in preview.rows:
        txn = classified.transaction
        warning = lost.get(txn.source_row)
        rows.append(
            ReviewRow(
                badge=badge_for(classified.verdict),
                source_row=txn.source_row,
                merchant=txn.merchant_raw,
                why=f"{classified.reason}; {warning}" if warning else classified.reason,
                purchase_date=txn.purchase_date,
                charge_date=txn.charge_date,
                amount=txn.amount,
            )
        )
    rows.extend(_problem_row(p, RowBadge.UNREADABLE) for p in preview.problems)
    rows.extend(_problem_row(p, RowBadge.SKIPPED) for p in preview.skipped)

    # A row with no source number sorts last rather than crashing the sort:
    # a reader that could not say where a row came from is a reader bug, not
    # a reason to refuse to show the user their import.
    return tuple(sorted(rows, key=lambda r: (r.source_row is None, r.source_row or 0)))


def counts(rows: Iterable[ReviewRow]) -> dict[RowBadge, int]:
    """How many rows wear each badge. Badges with none are present as zero,
    so a caller reading `counts[RowBadge.UNREADABLE]` never has to guess
    whether a missing key means none or means not counted."""
    tally = dict.fromkeys(RowBadge, 0)
    for row in rows:
        tally[row.badge] += 1
    return tally


def summarise(rows: Sequence[ReviewRow]) -> str:
    """The counts line above the table, naming only what happened.

    Zero-count badges are left out: `0 could not read` is reassuring noise
    that trains the eye to skip the line the one time it says something.
    """
    tally = counts(rows)
    said = [f"{n} {badge.value}" for badge, n in tally.items() if n]
    return " / ".join(said) if said else "no rows"


# ---------------------------------------------------------------------------
# The table
# ---------------------------------------------------------------------------


class Column(IntEnum):
    ROW = 0
    STATUS = 1
    PURCHASE = 2
    CHARGE = 3
    MERCHANT = 4
    AMOUNT = 5
    WHY = 6


HEADINGS: Final = {
    Column.ROW: "Row",
    Column.STATUS: "Status",
    Column.PURCHASE: "Purchased",
    Column.CHARGE: "Charged",
    Column.MERCHANT: "Merchant",
    Column.AMOUNT: "Amount",
    Column.WHY: "Why",
}


class ReviewModel(QAbstractTableModel):
    """The preview, as rows and columns.

    Dates go out as ISO text and amounts as agorot under `SORT_KEY`, so that
    sorting the table by amount orders by value rather than by the string
    Qt would otherwise compare. The display forms stay human.
    """

    def __init__(self, rows: Sequence[ReviewRow] = (), parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._rows: tuple[ReviewRow, ...] = tuple(rows)

    def set_rows(self, rows: Sequence[ReviewRow]) -> None:
        self.beginResetModel()
        self._rows = tuple(rows)
        self.endResetModel()

    @property
    def rows(self) -> tuple[ReviewRow, ...]:
        return self._rows

    def rowCount(self, parent: _Index = _NO_PARENT) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent: _Index = _NO_PARENT) -> int:
        return 0 if parent.isValid() else len(Column)

    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> object:
        if orientation is not Qt.Orientation.Horizontal or role != Qt.ItemDataRole.DisplayRole:
            return None
        return HEADINGS[Column(section)]

    def data(self, index: _Index, role: int = Qt.ItemDataRole.DisplayRole) -> object:
        if not index.isValid():
            return None
        row = self._rows[index.row()]
        column = Column(index.column())

        if role == Qt.ItemDataRole.DisplayRole:
            return self._display(row, column)
        if role == SORT_KEY:
            return self._sort_key(row, column)
        if role == Qt.ItemDataRole.ToolTipRole:
            return row.why or None
        if role == Qt.ItemDataRole.AccessibleTextRole:
            return self._accessible(row, column)
        return None

    @staticmethod
    def _display(row: ReviewRow, column: Column) -> str:
        if column is Column.ROW:
            return "" if row.source_row is None else str(row.source_row)
        if column is Column.STATUS:
            return str(row.badge)
        if column is Column.PURCHASE:
            return row.purchase_date.isoformat() if row.purchase_date else ""
        if column is Column.CHARGE:
            return row.charge_date.isoformat() if row.charge_date else ""
        if column is Column.MERCHANT:
            return isolate(row.merchant)
        if column is Column.AMOUNT:
            return isolate(row.amount.format()) if row.amount is not None else ""
        return row.why

    @staticmethod
    def _sort_key(row: ReviewRow, column: Column) -> object:
        if column is Column.ROW:
            return row.source_row if row.source_row is not None else -1
        if column is Column.AMOUNT:
            return row.amount.agorot if row.amount is not None else 0
        return None

    @staticmethod
    def _accessible(row: ReviewRow, column: Column) -> str:
        """What a screen reader says, which for two columns is not what is
        drawn: the bidi isolates that make a Hebrew merchant sit the right
        way round are noise when spoken, and an amount should be read with
        its currency rather than its symbol."""
        if column is Column.MERCHANT:
            return row.merchant
        if column is Column.AMOUNT:
            return row.amount.format() if row.amount is not None else "no amount"
        return ReviewModel._display(row, column)


# ---------------------------------------------------------------------------
# The reconciliation banner
# ---------------------------------------------------------------------------


class BalanceState(StrEnum):
    """What the banner is able to say."""

    NOTHING_TO_CHECK = "nothing to check"
    """The file produced no dated rows, so there is no day to check against."""

    UNSTATED = "unstated"
    """No closing balance has been given, so nothing has been checked."""

    CLEAN = "clean"
    GAP = "gap"

    @property
    def status(self) -> str | None:
        return {BalanceState.CLEAN: "good", BalanceState.GAP: "critical"}.get(self)


@dataclass(frozen=True, slots=True)
class BalanceCheck:
    """The banner's content as a value, so it can be asserted on."""

    state: BalanceState
    as_of: date | None = None
    stated: Money | None = None
    result: Reconciliation | None = None
    held_back: int = 0
    """Rows the import will not write because they need review. They are the
    commonest innocent explanation for a gap, and saying so beside the number
    is the difference between a useful banner and an alarming one."""

    @property
    def gap(self) -> Money | None:
        return self.result.gap if self.result is not None else None

    def headline(self) -> str:
        if self.state is BalanceState.NOTHING_TO_CHECK:
            return "No dated rows in this file, so there is no balance to check."
        if self.state is BalanceState.UNSTATED or self.result is None:
            return (
                "Not checked. Type the closing balance from your statement "
                "and this will compare it with the ledger."
            )

        both = (
            f"Closing balance {isolate(self.result.expected.format())} "
            f"{chr(0x00B7)} computed {isolate(self.result.computed.format())}"
        )
        if self.state is BalanceState.CLEAN:
            return f"{both} {chr(0x2713)}"

        gap = self.result.gap
        line = f"{both} {chr(0x2014)} off by {isolate(gap.format(sign='always'))}"
        if self.held_back:
            return f"{line}. {self.held_back} row(s) held back for review are not counted."
        return line


def check_balance(
    *,
    account: Account,
    stored: Sequence[Transaction],
    preview: ImportPreview,
    stated: Money | None,
) -> BalanceCheck:
    """Check a statement's closing balance against the ledger this import
    would produce.

    `stored` is what the account already holds; `preview.to_import` is what
    would be added. Duplicates are deliberately not added again - they are
    already in `stored`, and counting them twice would invent a gap the size
    of every row the user re-imported.

    The day checked is the last charge date anywhere in the file, including
    rows that will not be written. A statement's closing balance covers the
    whole statement, so a file whose last two rows are duplicates still
    closes on their date.
    """
    dates = [c.transaction.charge_date for c in preview.rows]
    if not dates:
        return BalanceCheck(state=BalanceState.NOTHING_TO_CHECK, stated=stated)

    as_of = max(dates)
    held_back = len(preview.needs_review)
    if stated is None:
        return BalanceCheck(state=BalanceState.UNSTATED, as_of=as_of, held_back=held_back)

    result = reconcile(
        account=account,
        transactions=[*stored, *preview.to_import],
        assertion=BalanceAssertion(
            account_id=account.id if account.id is not None else preview.account_id,
            as_of=as_of,
            balance=stated,
            source=BalanceSource.STATEMENT,
        ),
        unread_rows=len(preview.problems),
    )
    return BalanceCheck(
        state=BalanceState.CLEAN if result.is_clean else BalanceState.GAP,
        as_of=as_of,
        stated=stated,
        result=result,
        held_back=held_back,
    )


class ReconciliationBanner(QFrame):
    """Where the user types the number on their statement, and is answered."""

    stated_changed = Signal(object)
    """The `Money` now typed, or `None`. Named for what it is rather than
    `changed`, so that a slot reading it cannot be mistaken for one watching
    the check itself."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ReconciliationBanner")
        self.setProperty("role", "card")

        row = QHBoxLayout(self)
        row.setContentsMargins(tokens.Space.M, tokens.Space.S, tokens.Space.M, tokens.Space.S)
        row.setSpacing(tokens.Space.M)

        prompt = QLabel("Closing balance on your statement")
        prompt.setProperty("role", "body")
        row.addWidget(prompt)

        self.field = MoneyField()
        self.field.setAccessibleName("closing balance from the statement")
        self.field.setMaximumWidth(tokens.SIDEBAR_WIDTH)
        self.field.value_changed.connect(self.stated_changed)
        row.addWidget(self.field)

        self.verdict = QLabel()
        self.verdict.setProperty("role", "body")
        self.verdict.setWordWrap(True)
        row.addWidget(self.verdict, stretch=1)

        self._check = BalanceCheck(state=BalanceState.UNSTATED)
        self.show_check(self._check)

    def show_check(self, check: BalanceCheck) -> None:
        self._check = check
        self.verdict.setText(check.headline())
        self.verdict.setAccessibleName(check.headline())
        self.setProperty("state", check.state.status)
        self.field.setEnabled(check.state is not BalanceState.NOTHING_TO_CHECK)
        self._repolish()

    @property
    def check(self) -> BalanceCheck:
        return self._check

    def stated(self) -> Money | None:
        return self.field.value()

    def _repolish(self) -> None:
        style = self.style()
        style.unpolish(self)
        style.polish(self)
        self.update()


# ---------------------------------------------------------------------------
# The whole step
# ---------------------------------------------------------------------------


class ImportReview(QWidget):
    """Step three: the table, the counts, and the banner.

    It holds no service and no database. Everything it needs arrives through
    `show_preview`, which is what lets the whole screen be built and checked
    from an `ImportPreview` alone.
    """

    stated_changed = Signal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("ImportReview")

        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(tokens.Space.M)

        self.heading = QLabel()
        self.heading.setProperty("role", "h2")
        column.addWidget(self.heading)

        self.counts_label = QLabel()
        self.counts_label.setProperty("role", "body")
        column.addWidget(self.counts_label)

        self.notice = QLabel()
        self.notice.setProperty("role", "body")
        self.notice.setProperty("state", "warning")
        self.notice.setWordWrap(True)
        self.notice.hide()
        column.addWidget(self.notice)

        self.model = ReviewModel()
        self.table = DataTable(self.model)
        self.table.setAccessibleName("rows this import would add")
        column.addWidget(self.table, stretch=1)

        self.banner = ReconciliationBanner()
        self.banner.stated_changed.connect(self.stated_changed)
        column.addWidget(self.banner)

        self._preview: ImportPreview | None = None

    # -- what it is showing ------------------------------------------------

    def show_preview(self, preview: ImportPreview) -> None:
        self._preview = preview
        rows = review_rows(preview)
        self.model.set_rows(rows)
        self.heading.setText(f"{preview.file_name} {chr(0x2014)} {preview.template.name}")
        self.counts_label.setText(summarise(rows))

        if preview.file_seen_before:
            self.notice.setText(
                "This exact file has been imported before. Every row will most "
                "likely come back as already imported."
            )
            self.notice.show()
        else:
            self.notice.hide()

    @property
    def preview(self) -> ImportPreview | None:
        return self._preview

    @property
    def rows(self) -> tuple[ReviewRow, ...]:
        return self.model.rows

    def commit_label(self) -> str:
        """What the commit button says.

        It states the number, because `Import` beside a table of three
        hundred rows of which eleven are new is a button whose effect the
        user has to work out for themselves.
        """
        new = sum(1 for row in self.model.rows if row.will_import)
        if not new:
            return "Nothing to import"
        return f"Import {new} transaction{'' if new == 1 else 's'}"

    def can_commit(self) -> bool:
        return any(row.will_import for row in self.model.rows)


__all__ = [
    "HEADINGS",
    "BalanceCheck",
    "BalanceState",
    "Column",
    "ImportReview",
    "ReconciliationBanner",
    "ReviewModel",
    "ReviewRow",
    "RowBadge",
    "badge_for",
    "check_balance",
    "counts",
    "review_rows",
    "summarise",
]
