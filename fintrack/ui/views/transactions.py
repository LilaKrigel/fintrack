"""The screen where most of the time is spent, so it is built for speed.

docs/DESIGN.md section 8 asks for a filter bar in one row, a virtualized
table, multi-select with bulk actions, a detail pane, and a keyboard map.
The parts that needed deciding rather than assembling:

**Nothing sorts through the proxy.** `DataTable` puts a
`QSortFilterProxyModel` in front of its model, and with no filter and no sort
that proxy is lazy - measured at 588 `data` calls over a hundred thousand
rows. The moment anything calls `sort` on it, it reads every row to put them
in order. So this screen turns the view's own sorting off and handles header
clicks itself, by asking the model for a different `ORDER BY`. The test for
that counts page queries after a click.

**Filtering is debounced, and the number is small.** A search over a hundred
thousand rows was measured at 2.5 ms to count and 6.9 ms to fetch a page, so
per-keystroke would in fact be survivable; the delay is there so that typing
"Super-Pharm" is one query rather than eleven, not because one query is slow.

**The single-letter shortcuts belong to the table, not the window.** `c`, `t`,
`s` and `/` are the keyboard map from section 8, and a window-wide `c` would
mean the search box could not contain the letter. They are scoped to the
table and its children, so they fire when the table has focus and not while
somebody is typing a merchant's name.

**Saved views stay in memory, deliberately.** They hold filter criteria, and a
filter criterion is user content: a saved view called "lawyer" with a search
string to match is exactly as revealing as the transactions it finds. The
window's geometry and the last database's path live in `QSettings` because
neither says anything about anybody's money; a saved search does, so it must
live in the encrypted database - and there is no table for it yet. Until
there is, views last as long as the window, and `ViewStore` is the one seam
that has to change.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date
from typing import Final, Protocol

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from fintrack.core.dates import Period
from fintrack.services.transactions import BulkResult, TransactionService
from fintrack.storage.db import DatabaseError
from fintrack.storage.repositories import Repositories, SortBy, TransactionFilter
from fintrack.ui.i18n import tr
from fintrack.ui.models.transaction_model import (
    ID_ROLE,
    SORTABLE,
    Column,
    TransactionModel,
    total_of,
)
from fintrack.ui.theme import tokens
from fintrack.ui.widgets import DataTable, DateRangePicker, EmptyState, MoneyField, Preset

SEARCH_DEBOUNCE_MS: Final = 150
"""Long enough that a typed word is one query, short enough that the table
has caught up before the eye has."""

ALL_ACCOUNTS: Final = "All accounts"
ALL_CATEGORIES: Final = "All categories"
UNCATEGORISED_ONLY: Final = "Uncategorised only"
NO_VIEW: Final = "Saved views"

NOTHING_HERE: Final = "No transactions match these filters."
NAME_THIS_VIEW: Final = "Name this view"

NOTHING_YET: Final = "Import a statement and your transactions will be here."

IMPORT_ACTION: Final = "Import a statement"
"""The button under that sentence.

Its own string rather than the shell's `IMPORT_STATEMENT`, which
says only "Import": a view that imports from the shell has the
dependency pointing the wrong way, and this screen has room to say
the whole thing."""

KEY_CATEGORISE: Final = "c"
KEY_TAG: Final = "t"
KEY_SPLIT: Final = "s"
KEY_SEARCH: Final = "/"


# ---------------------------------------------------------------------------
# Saved views
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SavedView:
    """A filter bar somebody wants back tomorrow."""

    name: str
    filters: TransactionFilter
    sort_by: SortBy = SortBy.DATE
    descending: bool = True


class ViewStore(Protocol):
    """Where saved views live. See the module docstring for why that is
    not `QSettings`."""

    def list_views(self) -> list[SavedView]: ...

    def save(self, view: SavedView) -> None: ...

    def remove(self, name: str) -> None: ...


class InMemoryViews:
    """Views that last as long as the window, which is the honest scope
    until the encrypted database has somewhere to keep them."""

    def __init__(self) -> None:
        self._views: dict[str, SavedView] = {}

    def list_views(self) -> list[SavedView]:
        return [self._views[name] for name in sorted(self._views)]

    def save(self, view: SavedView) -> None:
        self._views[view.name] = view

    def remove(self, name: str) -> None:
        self._views.pop(name, None)


# ---------------------------------------------------------------------------
# The screen
# ---------------------------------------------------------------------------


class TransactionsView(QWidget):
    """The filter bar, the table, and the pane beside it."""

    selection_changed = Signal(object)
    """The ids now selected, as a tuple."""

    action_done = Signal(object)
    """A `BulkResult`. The shell turns this into a toast with an Undo."""

    categorise_requested = Signal(object)
    tag_requested = Signal(object)
    split_requested = Signal(object)
    import_requested = Signal()
    """The empty state's button was pressed. The shell connects it to
    the same import the heading row and Ctrl+I reach."""
    """The selected ids. The pickers are S45's; this screen asks for them
    and provides the methods they call back into."""

    def __init__(
        self,
        repos: Repositories,
        *,
        service: TransactionService | None = None,
        views: ViewStore | None = None,
        today: date | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._repos = repos
        self._service = service if service is not None else TransactionService(repos)
        self._views = views if views is not None else InMemoryViews()
        self._today = today if today is not None else date.today()
        self._period: Period | None = None
        self._sort_column = Column.CHARGED

        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(tokens.Space.M)
        column.addWidget(self._build_filter_bar())

        body = QHBoxLayout()
        body.setSpacing(tokens.Space.M)

        self.model = TransactionModel(repos)
        self.table = DataTable(self.model)
        self.table.setAccessibleName(tr("transactions"))
        self._tame_sorting()
        self.table.selectionModel().selectionChanged.connect(self._selection_changed)
        self.table.doubleClicked.connect(lambda _: self._open_detail())
        self.table.clicked.connect(self._cell_clicked)
        body.addWidget(self.table, stretch=1)

        # `EmptyState` has taken an action button since it was written
        # - "a blank screen that explains itself is still a dead end",
        # says its own docstring - and not one screen passed one. This
        # is the screen where it matters: a sentence telling somebody
        # to import a statement, on a screen with no way to import a
        # statement, is an instruction with nowhere to carry it out.
        self.empty = EmptyState(chr(0x2261), tr(NOTHING_YET), action=tr(IMPORT_ACTION))
        self.empty.triggered.connect(self.import_requested.emit)
        body.addWidget(self.empty, stretch=1)

        from fintrack.ui.views.transaction_detail import TransactionDetail

        self.detail = TransactionDetail(repos)
        self.detail.setFixedWidth(tokens.DETAIL_PANE_WIDTH - tokens.HAIRLINE)
        self.detail.categorise_requested.connect(
            lambda: self.categorise_requested.emit(self.selected_ids())
        )
        self.detail.hide()
        body.addWidget(self.detail)
        column.addLayout(body, stretch=1)

        self.footer = QLabel()
        self.footer.setProperty("role", "caption")
        column.addWidget(self.footer)

        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(SEARCH_DEBOUNCE_MS)
        self._debounce.timeout.connect(self.apply_filters)

        self._install_shortcuts()
        self.apply_filters()

    # -- the filter bar ----------------------------------------------------

    def _build_filter_bar(self) -> QWidget:
        """The filters, on two lines.

        Nine controls were asked to share one line. Qt gives each the
        width it asks for while there is any, and then takes the
        shortfall out of all of them at once - so on a laptop the date
        range read `6-01-01 to 2026-03`, which is not a date range, and
        the search box ended up underneath the saved-views list. A
        button does not elide when it is squeezed; it cuts.

        So the line is two: what to show on the first, and how to find
        something on the second. They are also the two different
        questions, which is the reason to keep them apart even on a
        screen wide enough for one line.
        """
        bar = QFrame()
        bar.setProperty("role", "card")
        lines = QVBoxLayout(bar)
        lines.setSpacing(tokens.Space.S)

        row = QHBoxLayout()
        row.setSpacing(tokens.Space.M)
        lines.addLayout(row)

        self.period_button = QPushButton()
        self.period_button.setAccessibleName(tr("date range"))
        self.period_button.clicked.connect(self._open_period_picker)
        row.addWidget(self.period_button)

        self.account_combo = QComboBox()
        self.account_combo.setAccessibleName(tr("account"))
        self.account_combo.currentIndexChanged.connect(self.apply_filters)
        row.addWidget(self.account_combo)

        self.category_combo = QComboBox()
        self.category_combo.setAccessibleName(tr("category"))
        self.category_combo.currentIndexChanged.connect(self.apply_filters)
        row.addWidget(self.category_combo)

        self.basis_combo = QComboBox()
        self.basis_combo.setAccessibleName(tr("which date"))
        self.basis_combo.addItem(tr("By charge date"), "charge")
        self.basis_combo.addItem(tr("By purchase date"), "purchase")
        self.basis_combo.currentIndexChanged.connect(self.apply_filters)
        row.addWidget(self.basis_combo)

        self.amount_min = MoneyField()
        self.amount_min.setAccessibleName(tr("smallest amount"))
        self.amount_min.setPlaceholderText(tr("Min"))
        self.amount_min.value_changed.connect(lambda _: self.apply_filters())
        row.addWidget(self.amount_min)

        self.amount_max = MoneyField()
        self.amount_max.setAccessibleName(tr("largest amount"))
        self.amount_max.setPlaceholderText(tr("Max"))
        self.amount_max.value_changed.connect(lambda _: self.apply_filters())
        row.addWidget(self.amount_max)
        row.addStretch(1)

        finding = QHBoxLayout()
        finding.setSpacing(tokens.Space.M)
        lines.addLayout(finding)

        self.search = QLineEdit()
        self.search.setAccessibleName(tr("search"))
        self.search.setPlaceholderText(tr("Search merchants and notes"))
        # A stretch alone did not hold it open. The other controls each
        # ask for a width and Qt honours those first, so the search box
        # - the one control with no natural width - came out about
        # forty pixels wide, showing `Se...` where its own placeholder
        # should be.
        self.search.setMinimumWidth(tokens.CONTROL_WIDTH)
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _: self._debounce.start())
        finding.addWidget(self.search, stretch=1)

        self.view_combo = QComboBox()
        self.view_combo.setAccessibleName(tr("saved views"))
        self.view_combo.currentIndexChanged.connect(self._saved_view_chosen)
        finding.addWidget(self.view_combo)

        self.save_view_button = QPushButton(tr("Save view"))
        self.save_view_button.setProperty("variant", "quiet")
        # `save_current_view` was written, tested and never called: the
        # button was built and added to the bar with nothing connected
        # to it, so pressing it did nothing at all.
        self.save_view_button.clicked.connect(self.ask_to_save_view)
        finding.addWidget(self.save_view_button)

        self._fill_choices()
        self._set_period(Preset.LAST_3.period(self._today))
        return bar

    def _fill_choices(self) -> None:
        for combo, blank in (
            (self.account_combo, tr(ALL_ACCOUNTS)),
            (self.category_combo, tr(ALL_CATEGORIES)),
        ):
            combo.blockSignals(True)
            combo.clear()
            combo.addItem(blank, None)
            combo.blockSignals(False)

        self.account_combo.blockSignals(True)
        for account in self._repos.accounts.list_all(include_closed=True):
            self.account_combo.addItem(account.name, account.id)
        self.account_combo.blockSignals(False)

        self.category_combo.blockSignals(True)
        self.category_combo.addItem(tr(UNCATEGORISED_ONLY), tr(UNCATEGORISED_ONLY))
        for category in self._repos.categories.list_all():
            self.category_combo.addItem(category.name, category.id)
        self.category_combo.blockSignals(False)
        self._refresh_views()

    def _open_period_picker(self) -> None:
        """The picker is a column of presets, so it opens as a popup rather
        than being flattened into the one-row bar."""
        popup = QFrame(self, Qt.WindowType.Popup)
        popup.setProperty("role", "card")
        inside = QVBoxLayout(popup)
        inside.setContentsMargins(0, 0, 0, 0)
        picker = DateRangePicker(today=self._today, preset=Preset.LAST_3)
        picker.range_changed.connect(lambda period: self._period_picked(period, popup))
        inside.addWidget(picker)
        popup.move(self.period_button.mapToGlobal(self.period_button.rect().bottomLeft()))
        popup.show()

    def _period_picked(self, period: Period, popup: QWidget) -> None:
        self._set_period(period)
        popup.close()
        self.apply_filters()

    def _set_period(self, period: Period | None) -> None:
        self._period = period
        if period is None:
            self.period_button.setText(tr("All dates"))
        else:
            self.period_button.setText(
                tr("{} to {}").format(period.start.isoformat(), period.end.isoformat())
            )

    # -- what the bar says -------------------------------------------------

    def build_filters(self) -> TransactionFilter:
        """The filter bar as a `TransactionFilter`.

        Separated out so a test can read what the bar means without going
        anywhere near the database.
        """
        category = self.category_combo.currentData()
        account = self.account_combo.currentData()
        text = self.search.text().strip()
        return TransactionFilter(
            account_ids=None if account is None else (int(account),),
            category_ids=(None if category in (None, tr(UNCATEGORISED_ONLY)) else (int(category),)),
            only_uncategorised=category == tr(UNCATEGORISED_ONLY),
            period=self._period,
            date_basis=self.basis_combo.currentData() or "charge",
            amount_min=self.amount_min.value(),
            amount_max=self.amount_max.value(),
            search=text or None,
        )

    def apply_filters(self) -> None:
        self._debounce.stop()
        self.model.set_filters(self.build_filters())
        self._refresh_emptiness()
        self._update_footer()

    def _refresh_emptiness(self) -> None:
        """An empty table and an empty ledger are different states and say
        different things. docs/DESIGN.md section 9: empty states teach.

        The count is guarded because locking the session closes the
        database under a built screen, and a `QWidget` slot that raises
        does so inside Qt's event loop where nothing catches it. A locked
        session reads as an empty ledger, which is what it looks like.
        """
        has_rows = self.model.rowCount() > 0
        self.table.setVisible(has_rows)
        self.empty.setVisible(not has_rows)
        if not has_rows:
            try:
                everything = self._repos.transactions.count()
            except DatabaseError:
                everything = 0
            self.empty.setAccessibleName(tr(NOTHING_YET) if everything == 0 else tr(NOTHING_HERE))

    def selected_positions(self) -> tuple[int, ...]:
        """Which rows of the table are selected, by position."""
        model = self.table.selectionModel()
        return tuple(sorted({index.row() for index in model.selectedIndexes()}))

    def _update_footer(self) -> None:
        """What is shown, or what is selected and what it comes to.

        The selected rows come from the model's own pages rather than from
        `get()` per id. Selecting five hundred rows would otherwise be five
        hundred queries on every change of selection - and would raise on a
        locked database, where the model simply has nothing.
        """
        positions = self.selected_positions()
        if positions:
            rows = [self.model.transaction_at(position) for position in positions]
            total = total_of([row for row in rows if row is not None])
            self.footer.setText(
                tr("{} selected {} {}").format(len(positions), chr(183), total.format())
            )
            return
        shown = self.model.rowCount()
        self.footer.setText(tr("{} transaction{}").format(shown, "" if shown == 1 else "s"))

    # -- sorting -----------------------------------------------------------

    def _tame_sorting(self) -> None:
        """Take sorting away from the proxy and give it to the model.

        `DataTable` enables the view's sorting, which routes a header click
        into `QSortFilterProxyModel.sort` - and that reads every row. On a
        hundred thousand rows it would fetch all five hundred pages to
        produce an order the database can give in one query.
        """
        self.table.setSortingEnabled(False)
        header = self.table.horizontalHeader()
        header.setSortIndicatorShown(True)
        header.setSectionsClickable(True)
        header.sectionClicked.connect(self.sort_by_column)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)

        # The two columns that hold names take whatever width is going.
        #
        # Every column was `Interactive`, which means "the width Qt
        # worked out once, until somebody drags it" - so the table
        # stopped at about 700 pixels and left the rest of the window
        # blank while `Electric co...` and `Leumi curr...` sat cut off
        # inside it. A date or an amount has a width it needs and no
        # use for more; a merchant name and an account name have no
        # natural length at all, so they are the two that should
        # absorb the slack, and the two that should give it back when
        # the detail pane opens.
        for column in (Column.MERCHANT, Column.ACCOUNT):
            header.setSectionResizeMode(int(column), QHeaderView.ResizeMode.Stretch)
        self._show_sort_indicator()

    def sort_by_column(self, section: int) -> None:
        """Re-order by asking for a different query."""
        column = Column(section)
        wanted = SORTABLE.get(column)
        if wanted is None:
            return
        descending = not self.model.descending if column is self._sort_column else True
        self._sort_column = column
        self.model.set_sort(wanted, descending=descending)
        self._show_sort_indicator()

    def _show_sort_indicator(self) -> None:
        order = (
            Qt.SortOrder.DescendingOrder if self.model.descending else Qt.SortOrder.AscendingOrder
        )
        self.table.horizontalHeader().setSortIndicator(int(self._sort_column), order)

    # -- the selection -----------------------------------------------------

    def selected_ids(self) -> tuple[int, ...]:
        """The transaction ids selected, in the order the table shows them."""
        model = self.table.selectionModel()
        rows = sorted({index.row() for index in model.selectedIndexes()})
        found = [found_id for row in rows if (found_id := self.id_at(row)) is not None]
        return tuple(found)

    def id_at(self, row: int) -> int | None:
        """The transaction id at a position in the table as it is sorted."""
        source = self.table.source_index(self.table.proxy().index(row, 0))
        value = self.model.data(source, ID_ROLE)
        return value if isinstance(value, int) else None

    def _cell_clicked(self, index: object) -> None:
        """A click in the Category or Tags column asks for its picker.

        **The column that says what is wrong is the one to press.** Every
        way of re-filing a row went through something that does not name
        a category: select the row and press `C`, or open the detail pane
        and find a button there. The word `Uncategorised` sat in its own
        column on eighteen rows, which is the application telling somebody
        eighteen times that there is a job to do, and the one thing it did
        not respond to was being clicked.

        One click, not two: the double click belongs to the detail pane and
        taking it here would be taking it from there. A click on this cell
        is unambiguous - nothing else is reachable by clicking it - so
        there is nothing for the second click to disambiguate.

        **Tags work the same way, for the same reason.** The tag picker
        was reachable by pressing `T` on a selected row and in no other
        way, so the Tags column had the same defect the Category column
        had: a cell naming the thing you want to change that does not
        respond to being changed. One handler rather than two, because
        the rule is about the pair of them - the column decides which
        picker, and everything else about the click is identical.

        **What it applies to.** The selection, when the clicked row is part
        of it: somebody who has selected a dozen rows and clicks one of
        their category cells means the dozen, and filing only the one they
        pressed would silently throw the selection away. Otherwise the row
        pressed, which Qt has just made the selection anyway.
        """
        column = getattr(index, "column", None)
        row = getattr(index, "row", None)
        if column is None or row is None:
            return
        wanted = {
            int(Column.CATEGORY): self.categorise_requested,
            int(Column.TAGS): self.tag_requested,
        }.get(int(column()))
        if wanted is None:
            return
        clicked = self.id_at(int(row()))
        if clicked is None:
            return
        chosen = self.selected_ids()
        wanted.emit(chosen if clicked in chosen else (clicked,))

    def select_rows(self, rows: Sequence[int]) -> None:
        """Select by position, for the keyboard and for tests."""
        model = self.table.selectionModel()
        model.clearSelection()
        for row in rows:
            model.select(
                self.table.proxy().index(row, 0),
                model.SelectionFlag.Select | model.SelectionFlag.Rows,
            )

    def _selection_changed(self) -> None:
        chosen = self.selected_ids()
        self._show_detail(chosen[0] if len(chosen) == 1 else None)
        self._update_footer()
        self.selection_changed.emit(chosen)

    def _open_detail(self) -> None:
        chosen = self.selected_ids()
        self._show_detail(chosen[0] if chosen else None)

    def _show_detail(self, transaction_id: int | None) -> None:
        """Open the pane on a transaction, or take it off the screen.

        **Away rather than empty.** The pane is a fixed 360 pixels and
        it used to hold them whatever was selected, so a screen opened
        with nothing selected - which is how it always opens - spent a
        quarter of its width on the sentence "Select a transaction to
        see where it came from". The table paid for it in the two
        columns that hold names: merchants read `Electric co...` and
        accounts read `Leumi curr...` beside an empty panel with room
        for both.

        Selecting a row brings the pane in, which is the same gesture
        the sentence was asking for.
        """
        self.detail.show_transaction(transaction_id)
        self.detail.setVisible(transaction_id is not None)

    # -- the keyboard ------------------------------------------------------

    def _install_shortcuts(self) -> None:
        """The map from docs/DESIGN.md section 8.

        Scoped to the table rather than the window: a window-wide `c` would
        mean the search box could never contain the letter.
        """
        self.shortcuts: dict[str, QShortcut] = {}
        for key, slot in (
            (KEY_CATEGORISE, lambda: self.categorise_requested.emit(self.selected_ids())),
            (KEY_TAG, lambda: self.tag_requested.emit(self.selected_ids())),
            (KEY_SPLIT, lambda: self.split_requested.emit(self.selected_ids())),
        ):
            shortcut = QShortcut(QKeySequence(key), self.table, slot)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            self.shortcuts[key] = shortcut

        enter = QShortcut(QKeySequence(Qt.Key.Key_Return), self.table, self._open_detail)
        enter.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)

        delete = QShortcut(QKeySequence(Qt.Key.Key_Delete), self.table, self.delete_selection)
        delete.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)

        # `/` is the one that belongs to the whole screen: its job is to get
        # focus *into* the search box from anywhere on it.
        QShortcut(QKeySequence(KEY_SEARCH), self, self.search.setFocus)

    # -- the bulk actions --------------------------------------------------

    # Categorising, tagging and untagging a selection used to live here too,
    # as three methods that called the service and were called by nothing.
    # The docstring on the first of them said "called by S45's category
    # picker", and it was not: the picker emits `categorise_requested` and
    # the shell does the work, because the shell is what owns the toast, the
    # refresh and the undo. Three unreachable copies of that path were three
    # places for it to drift. Deleting is the fix. `delete_selection` stays
    # because the Delete key really does call it.

    def delete_selection(self) -> BulkResult | None:
        """No confirmation. docs/DESIGN.md section 9 prefers an Undo toast,
        and the rows are recorded in full before they go."""
        chosen = self.selected_ids()
        if not chosen:
            return None
        return self._after(self._service.delete(chosen))

    def undo(self, batch_id: str) -> int:
        removed = self._service.undo(batch_id)
        self.model.refresh()
        self._refresh_emptiness()
        self._update_footer()
        return removed

    def _after(self, result: BulkResult) -> BulkResult:
        self.model.refresh()
        self._refresh_emptiness()
        self._update_footer()
        self.action_done.emit(result)
        return result

    # -- saved views -------------------------------------------------------

    def save_current_view(self, name: str) -> SavedView:
        view = SavedView(
            name=name,
            filters=self.build_filters(),
            sort_by=self.model.sort_by,
            descending=self.model.descending,
        )
        self._views.save(view)
        self._refresh_views()
        return view

    def ask_to_save_view(self) -> SavedView | None:
        """Name the filters now on the bar, and keep them.

        The name is asked for rather than generated. A list of
        "View 1", "View 2", "View 3" is a list nobody reads, and the
        whole point of a saved view is to be recognised later.
        """
        name, said_yes = QInputDialog.getText(self, tr(NAME_THIS_VIEW), tr(NAME_THIS_VIEW))
        name = name.strip()
        if not said_yes or not name:
            return None
        view = self.save_current_view(name)
        self._select_data(self.view_combo, view.name)
        return view

    def saved_views(self) -> list[SavedView]:
        return self._views.list_views()

    def apply_view(self, name: str) -> None:
        for view in self._views.list_views():
            if view.name == name:
                self._load(view)
                return

    def refresh(self) -> None:
        """Read the database again, keeping the bar where it is.

        Named `refresh` to match the other screens, because the shell
        calls it on all nine after an import and this one is the screen
        an import changes most. It was the only screen without the
        method, so it was the only screen an import did not update - the
        rows were written, the Overview moved, and the table went on
        showing what it had read before.

        The choices are re-read as well as the rows. An import can
        introduce an account nobody had and categorisation can introduce
        a category, and a filter bar that cannot offer either until the
        window is reopened is a bar that disagrees with the table beside
        it. The current selection is put back by id afterwards, so a
        refresh never silently widens what somebody is looking at.
        """
        account = self.account_combo.currentData()
        category = self.category_combo.currentData()
        self._fill_choices()
        self._select_data(self.account_combo, account)
        self._select_data(self.category_combo, category)
        self.apply_filters()

    def show_filters(self, filters: TransactionFilter) -> None:
        """Show exactly these transactions, and say so in the bar.

        The other end of every screen's `drill_through`. Eight screens
        emit a `TransactionFilter` when a figure is clicked, and until
        this method there was nothing on this screen that could take
        one: the bar could build a filter and could be restored from a
        saved view, and a filter arriving from somewhere else had no
        door. Every one of those signals was connected to nothing.

        Reuses the saved-view path deliberately, rather than setting
        the model alone. A table filtered to one category while the bar
        says "All categories" is a screen lying about what it shows,
        and the first thing somebody does after drilling through is
        widen the filter - from a bar that does not match what they
        are looking at.
        """
        self._load(
            SavedView(
                name="",
                filters=filters,
                sort_by=self.model.sort_by,
                descending=self.model.descending,
            )
        )

    def _load(self, view: SavedView) -> None:
        """Put the bar back the way the view remembers it.

        The widgets are set as well as the model, because a view that
        filtered correctly while the bar showed something else would be a
        screen lying about what it was showing.
        """
        filters = view.filters
        self._set_period(filters.period)
        self._select_data(
            self.account_combo, filters.account_ids[0] if filters.account_ids else None
        )
        self._select_data(
            self.category_combo,
            tr(UNCATEGORISED_ONLY)
            if filters.only_uncategorised
            else (filters.category_ids[0] if filters.category_ids else None),
        )
        self._select_data(self.basis_combo, filters.date_basis)
        self.amount_min.set_value(filters.amount_min)
        self.amount_max.set_value(filters.amount_max)
        self.search.blockSignals(True)
        self.search.setText(filters.search or "")
        self.search.blockSignals(False)
        self.model.set_sort(view.sort_by, descending=view.descending)
        self.apply_filters()

    @staticmethod
    def _select_data(combo: QComboBox, value: object) -> None:
        combo.blockSignals(True)
        index = combo.findData(value)
        combo.setCurrentIndex(index if index >= 0 else 0)
        combo.blockSignals(False)

    def _refresh_views(self) -> None:
        self.view_combo.blockSignals(True)
        self.view_combo.clear()
        self.view_combo.addItem(tr(NO_VIEW), None)
        for view in self._views.list_views():
            self.view_combo.addItem(view.name, view.name)
        self.view_combo.blockSignals(False)

    def _saved_view_chosen(self) -> None:
        name = self.view_combo.currentData()
        if isinstance(name, str):
            self.apply_view(name)


def with_search(filters: TransactionFilter, text: str) -> TransactionFilter:
    """A filter with a different search string, and nothing else changed."""
    return replace(filters, search=text or None)


__all__ = [
    "ALL_ACCOUNTS",
    "ALL_CATEGORIES",
    "IMPORT_ACTION",
    "KEY_CATEGORISE",
    "KEY_SEARCH",
    "KEY_SPLIT",
    "KEY_TAG",
    "NAME_THIS_VIEW",
    "NOTHING_HERE",
    "NOTHING_YET",
    "NO_VIEW",
    "SEARCH_DEBOUNCE_MS",
    "UNCATEGORISED_ONLY",
    "InMemoryViews",
    "SavedView",
    "TransactionsView",
    "ViewStore",
    "with_search",
]
