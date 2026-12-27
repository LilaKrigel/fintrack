"""A hundred thousand transactions, of which the model holds a few hundred.

`QTableView` creates delegates only for the rows on screen, which is half of
what makes a big table fast. The other half is this: a model that does not
hold the rows either. `rowCount` is a `SELECT COUNT(*)`, and the rows
themselves arrive a page at a time as the view asks for them, with the last
few pages kept and the rest let go.

Three things follow from that, and each one is a rule rather than a detail.

**Nothing may sort this model from outside.** A `QSortFilterProxyModel` sorts
by reading every row, which for a windowed model means fetching all five
hundred pages to put them in an order the database could have produced in one
query. So this model carries no `SORT_KEY`, and `sort` re-queries instead of
rearranging - the order is the `ORDER BY`, and the view's job is to say which
one it wants. `tests/ui/test_transactions.py` checks that clicking a header
does not pull the whole table.

**Counting is separate from reading.** The count changes only when the filter
does, so it is taken once per filter and not once per repaint. A `rowCount`
that ran a query would be called thousands of times during a single scroll.

**Names are resolved in bulk, not per row.** Category and account names come
from two dictionaries loaded once, because a join per row is what turned the
repositories' own page query from 10 ms into 92 ms (work package S07). Tags
are the exception and are fetched per row of a loaded page: measured at about
1 ms for two hundred rows, which is affordable once every two hundred rows of
scrolling and not affordable per repaint.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from datetime import date
from enum import IntEnum
from typing import Final

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPersistentModelIndex, Qt

from fintrack.core.models import Transaction
from fintrack.core.money import Money
from fintrack.storage.db import DatabaseError
from fintrack.storage.repositories import Repositories, SortBy, TransactionFilter
from fintrack.ui.i18n import tr
from fintrack.ui.widgets.money import isolate

_Index = QModelIndex | QPersistentModelIndex

_NO_PARENT: Final = QModelIndex()

PAGE_SIZE: Final = 200
"""Rows fetched at once. Measured at about 4 ms at the top of a hundred
thousand rows and 6 ms at the bottom, so a page load fits inside one frame
and happens once every two hundred rows of scrolling."""

CACHED_PAGES: Final = 8
"""Pages kept. Eight is sixteen hundred rows - several screens either side of
where the user is, so that scrolling back up is free, and small enough that
the model's memory does not grow with the size of the ledger."""

ID_ROLE: Final = Qt.ItemDataRole.UserRole + 1
"""The transaction's id, so a selection can be turned into ids without the
view knowing what a row is made of."""

UNCATEGORISED: Final = "Uncategorised"
"""Said rather than left blank. An empty category cell reads as a rendering
fault; the word reads as a state, and it is one the user can act on."""


class Column(IntEnum):
    """The columns of docs/DESIGN.md section 8, in order."""

    PURCHASED = 0
    CHARGED = 1
    MERCHANT = 2
    CATEGORY = 3
    TAGS = 4
    AMOUNT = 5
    ACCOUNT = 6


HEADINGS: Final = {
    Column.PURCHASED: "Purchased",
    Column.CHARGED: "Charged",
    Column.MERCHANT: "Merchant",
    Column.CATEGORY: "Category",
    Column.TAGS: "Tags",
    Column.AMOUNT: "Amount",
    Column.ACCOUNT: "Account",
}

SORTABLE: Final[dict[Column, SortBy]] = {
    Column.PURCHASED: SortBy.DATE,
    Column.CHARGED: SortBy.DATE,
    Column.MERCHANT: SortBy.MERCHANT,
    Column.CATEGORY: SortBy.CATEGORY,
    Column.AMOUNT: SortBy.AMOUNT,
}
"""Which columns can order the query.

Tags are not here: a row has several and there is no single value to sort on.
Both date columns map to the same `SortBy.DATE`, which orders by whichever
basis the filter is set to - the filter bar is where that choice is made,
because "sort by purchase date" and "filter November by purchase date" are
the same question and must not be answered two different ways by two
different controls.
"""


@dataclass(frozen=True, slots=True)
class Row:
    """One line of the table: the transaction, and the names it shows.

    The names are resolved when the page is fetched rather than when the cell
    is painted, so that a repaint is a dictionary lookup.
    """

    transaction: Transaction
    category: str
    account: str
    tags: tuple[str, ...]

    @property
    def transaction_id(self) -> int | None:
        return self.transaction.id


class TransactionModel(QAbstractTableModel):
    """The ledger, one page at a time."""

    def __init__(
        self,
        repos: Repositories,
        *,
        filters: TransactionFilter | None = None,
        sort_by: SortBy = SortBy.DATE,
        descending: bool = True,
        page_size: int = PAGE_SIZE,
        cached_pages: int = CACHED_PAGES,
        parent: QAbstractTableModel | None = None,
    ) -> None:
        super().__init__(parent)
        if page_size < 1:
            raise ValueError(f"a page of {page_size} rows would never fill the screen")
        if cached_pages < 1:
            raise ValueError("a cache of no pages is not a cache")
        self._repos = repos
        self._filters = filters if filters is not None else TransactionFilter()
        self._sort_by = sort_by
        self._descending = descending
        self._page_size = page_size
        self._cached_pages = cached_pages

        self._pages: OrderedDict[int, tuple[Row, ...]] = OrderedDict()
        self._count = 0
        self._categories: dict[int, str] = {}
        self._accounts: dict[int, str] = {}
        self.queries = 0
        """How many page queries this model has run. Read by the tests that
        check the table is windowed rather than loaded."""

        self.refresh()

    # -- what it is showing ------------------------------------------------

    @property
    def filters(self) -> TransactionFilter:
        return self._filters

    @property
    def sort_by(self) -> SortBy:
        return self._sort_by

    @property
    def descending(self) -> bool:
        return self._descending

    @property
    def pages_held(self) -> int:
        return len(self._pages)

    @property
    def rows_held(self) -> int:
        """How many transactions the model is holding right now.

        The number this class exists to keep small. It is bounded by
        `page_size * cached_pages` whatever the ledger does, and a test
        asserts that - a model that asked for a page and was handed the
        whole table would still answer every question correctly and would
        have stopped being a windowed model.
        """
        return sum(len(page) for page in self._pages.values())

    def set_filters(self, filters: TransactionFilter) -> None:
        self._filters = filters
        self.refresh()

    def set_sort(self, sort_by: SortBy, *, descending: bool) -> None:
        """Re-order by asking the database, not by rearranging rows here."""
        if sort_by is self._sort_by and descending == self._descending:
            return
        self._sort_by = sort_by
        self._descending = descending
        self.refresh()

    def refresh(self) -> None:
        """Re-count, forget every page, and tell the view to start again.

        A locked session is an empty table, not an error. `Session.lock`
        closes the database while this screen is still built - that is what
        auto-lock does - and a model that raised from `refresh` would turn
        a timeout into a crash.
        """
        self.beginResetModel()
        self._pages.clear()
        try:
            self._categories = {
                c.id: c.name for c in self._repos.categories.list_all() if c.id is not None
            }
            self._accounts = {
                a.id: a.name
                for a in self._repos.accounts.list_all(include_closed=True)
                if a.id is not None
            }
            self._count = self._repos.transactions.count(self._filters)
        except DatabaseError:
            self._categories = {}
            self._accounts = {}
            self._count = 0
        self.endResetModel()

    # -- Qt's questions ----------------------------------------------------

    def rowCount(self, parent: _Index = _NO_PARENT) -> int:
        return 0 if parent.isValid() else self._count

    def columnCount(self, parent: _Index = _NO_PARENT) -> int:
        return 0 if parent.isValid() else len(Column)

    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> object:
        if orientation is not Qt.Orientation.Horizontal:
            return None
        if role == Qt.ItemDataRole.TextAlignmentRole:
            # The same alignment as the cells underneath. A header
            # centres itself by default, which nobody notices while
            # every column is as narrow as its contents - and which
            # became obvious the moment the name columns were given
            # the leftover width and their headings floated into the
            # middle of them.
            return self._alignment(Column(section))
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        return tr(HEADINGS[Column(section)])

    def data(self, index: _Index, role: int = Qt.ItemDataRole.DisplayRole) -> object:
        if not index.isValid():
            return None
        row = self.row_at(index.row())
        if row is None:
            return None
        column = Column(index.column())

        if role == Qt.ItemDataRole.DisplayRole:
            return self._display(row, column)
        if role == ID_ROLE:
            return row.transaction_id
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return self._alignment(column)
        if role == Qt.ItemDataRole.ToolTipRole:
            return self._tooltip(row, column)
        if role == Qt.ItemDataRole.AccessibleTextRole:
            return self._accessible(row, column)
        return None

    @staticmethod
    def _alignment(column: Column) -> int:
        """Amounts right, everything else leading.

        Right rather than trailing: a column of money is read down its
        decimal point, and mirroring it in Hebrew would put the agorot of
        one row under the shekels of the next.
        """
        if column is Column.AMOUNT:
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return int(Qt.AlignmentFlag.AlignLeading | Qt.AlignmentFlag.AlignVCenter)

    @staticmethod
    def _display(row: Row, column: Column) -> str:
        txn = row.transaction
        if column is Column.PURCHASED:
            return txn.purchase_date.isoformat()
        if column is Column.CHARGED:
            return txn.charge_date.isoformat()
        if column is Column.MERCHANT:
            return isolate(txn.merchant_raw)
        if column is Column.CATEGORY:
            return row.category
        if column is Column.TAGS:
            return ", ".join(row.tags)
        if column is Column.AMOUNT:
            return isolate(txn.amount.format(currency=txn.currency))
        return row.account

    @staticmethod
    def _tooltip(row: Row, column: Column) -> str | None:
        """Where a cell is a summary, the tooltip is the thing itself."""
        txn = row.transaction
        if column is Column.MERCHANT:
            return txn.merchant_raw
        if column is Column.CATEGORY and txn.category_source is not None:
            confidence = "" if txn.confidence is None else f", {txn.confidence}% sure"
            return f"chosen by {txn.category_source.value}{confidence}"
        if column is Column.TAGS and row.tags:
            return "\n".join(row.tags)
        return None

    @staticmethod
    def _accessible(row: Row, column: Column) -> str:
        """Spoken, which for two columns is not what is drawn: the direction
        marks that keep a Hebrew merchant the right way round are noise when
        read aloud."""
        txn = row.transaction
        if column is Column.MERCHANT:
            return txn.merchant_raw
        if column is Column.AMOUNT:
            return txn.amount.format(currency=txn.currency)
        return TransactionModel._display(row, column)

    # -- the window --------------------------------------------------------

    def row_at(self, position: int) -> Row | None:
        """The row at `position`, fetching its page if it is not held."""
        if not 0 <= position < self._count:
            return None
        page_number, offset = divmod(position, self._page_size)
        page = self._pages.get(page_number)
        if page is None:
            # `_fetch` stores what it got, and stores nothing when the
            # database has gone - so the cache is only re-ordered on a hit.
            page = self._fetch(page_number)
        else:
            self._pages.move_to_end(page_number)
        return page[offset] if offset < len(page) else None

    def transaction_at(self, position: int) -> Transaction | None:
        row = self.row_at(position)
        return None if row is None else row.transaction

    def id_at(self, position: int) -> int | None:
        row = self.row_at(position)
        return None if row is None else row.transaction_id

    def _fetch(self, page_number: int) -> tuple[Row, ...]:
        """One page, or an empty one if the database has gone.

        `data` is called from inside Qt's event loop, where an exception
        does not reach a handler - it is printed and the paint is
        abandoned. The database can genuinely disappear underneath a
        painted table, because locking the session closes it, so this
        returns nothing rather than raising. The count is left alone:
        changing the row count during a read is the one thing a model may
        not do, and `refresh` is what the lock calls next.
        """
        self.queries += 1
        try:
            found = self._repos.transactions.page(
                self._filters,
                sort_by=self._sort_by,
                descending=self._descending,
                limit=self._page_size,
                offset=page_number * self._page_size,
            )
        except DatabaseError:
            return ()
        page = tuple(self._to_row(txn) for txn in found)
        self._pages[page_number] = page
        while len(self._pages) > self._cached_pages:
            self._pages.popitem(last=False)
        return page

    def _to_row(self, txn: Transaction) -> Row:
        return Row(
            transaction=txn,
            category=(
                tr(UNCATEGORISED)
                if txn.category_id is None
                else self._categories.get(txn.category_id, tr(UNCATEGORISED))
            ),
            account=self._accounts.get(txn.account_id, ""),
            tags=tuple(sorted(self._repos.tags.names_for(txn.id))) if txn.id else (),
        )


def date_range_of(rows: list[Transaction]) -> tuple[date, date] | None:
    """The span a set of transactions covers, by charge date.

    Here rather than in the view because it is a calculation, and
    docs/DESIGN.md section 2 is explicit that a calculation in a widget
    belongs somewhere else.
    """
    if not rows:
        return None
    charged = [txn.charge_date for txn in rows]
    return min(charged), max(charged)


def total_of(rows: list[Transaction]) -> Money:
    """What a selection comes to. Money, never a float, as everywhere."""
    return sum((txn.amount for txn in rows), Money.zero())


__all__ = [
    "CACHED_PAGES",
    "HEADINGS",
    "ID_ROLE",
    "PAGE_SIZE",
    "SORTABLE",
    "UNCATEGORISED",
    "Column",
    "Row",
    "TransactionModel",
    "date_range_of",
    "total_of",
]
