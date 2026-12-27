"""The table every screen in this application is mostly made of.

Four things the plain `QTableView` does not give you, and one it does.

The one it does is **virtualization**, and it is the reason this is a
`QTableView` at all: it creates delegates for the rows on screen and nothing
else, so a hundred thousand transactions cost the same to scroll as a
hundred. Anything built out of per-row widgets would not.

The four added here are sorting that does not disturb the model underneath
it, multi-select, a column chooser, and keyboard navigation that reaches
every cell. The column chooser is the one worth arguing for: the transactions
table has a dozen columns and nobody wants all of them, but which dozen minus
four differs per person, so the choice belongs to the user rather than to a
screen.

**The model is not owned here.** A view that built its own model would make
every screen's data a private matter, and the sort proxy would be the only
thing that knew the real row numbers.
"""

from __future__ import annotations

from PySide6.QtCore import (
    QAbstractItemModel,
    QModelIndex,
    QPersistentModelIndex,
    QPoint,
    QSortFilterProxyModel,
    Qt,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QHeaderView,
    QMenu,
    QTableView,
    QWidget,
)

from fintrack.ui.i18n import tr
from fintrack.ui.theme import tokens

_Index = QModelIndex | QPersistentModelIndex
"""What Qt hands a comparison. A persistent index is the same row through
an insert above it, and the proxy is given both kinds."""


SORT_KEY = Qt.ItemDataRole.UserRole
"""Where a model puts the value a column should be *sorted* by, when that is
not the value it displays."""


class _SortProxy(QSortFilterProxyModel):
    """Sorts by a model's own sort key when it has one.

    Qt's default compares what is on screen, and what is on screen for an
    amount is `-14.00`, which sorts before `-212.40` because that is the
    order those two strings are in. In a ledger that is not a cosmetic
    problem: a user sorting by amount to find their largest expense is shown
    their smallest.

    So a model supplies agorot under `SORT_KEY` for its money columns and an
    ISO date for its date columns, and gets the order a person expects.
    Without a key, the behaviour is Qt's own, which is correct for text.
    """

    def lessThan(self, left: _Index, right: _Index) -> bool:
        mine, theirs = left.data(SORT_KEY), right.data(SORT_KEY)
        if mine is not None and theirs is not None:
            try:
                return bool(mine < theirs)
            except TypeError:
                pass  # two keys that cannot be compared: fall back to Qt's
        return super().lessThan(left, right)


class DataTable(QTableView):
    """A sortable, multi-selectable table with a column chooser."""

    def __init__(
        self,
        model: QAbstractItemModel | None = None,
        *,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._proxy = _SortProxy(self)
        self._proxy.setSortCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)

        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setSortingEnabled(True)
        self.setAlternatingRowColors(True)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setTabKeyNavigation(True)
        self.setCornerButtonEnabled(False)
        self.setAccessibleName(tr("transactions"))

        # Set the application font on the view, explicitly, even though
        # that is what the view would inherit anyway.
        #
        # It is not what the *cells* inherit. An item view paints
        # through a delegate, and the delegate resolves the font for a
        # cell from `Qt::FontRole` against the view's own font - and
        # `QFont::resolve` keeps only the properties the font was
        # explicitly given. An inherited font has none, so the family
        # list set on the application was dropped and the cells fell
        # back to the platform's default family. Everywhere else in the
        # interface drew a shekel in Tahoma and this one table drew it
        # in Segoe UI, as a filled block. Reassigning the font here
        # marks it as set, and the list survives the resolve.
        self.setFont(QApplication.font())

        vertical = self.verticalHeader()
        vertical.setVisible(False)
        vertical.setDefaultSectionSize(tokens.ROW_HEIGHT)
        # Every row the same height, which is what lets the view work out
        # where row 90,000 is without having measured the 89,999 above it.
        vertical.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)

        header = self.horizontalHeader()
        header.setHighlightSections(False)
        header.setSectionsMovable(True)
        header.setMinimumSectionSize(tokens.Space.XXL)
        header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        header.customContextMenuRequested.connect(self._open_column_chooser)

        if model is not None:
            self.set_model(model)

    # -- the model ---------------------------------------------------------

    def set_model(self, model: QAbstractItemModel) -> None:
        """Put a model behind the sort proxy.

        `setModel` is Qt's own and takes the proxy; this takes the real
        thing, so a caller never has to know the proxy is there.
        """
        self._proxy.setSourceModel(model)
        self.setModel(self._proxy)
        self.sortByColumn(-1, Qt.SortOrder.AscendingOrder)

    def source_model(self) -> QAbstractItemModel | None:
        return self._proxy.sourceModel()

    def proxy(self) -> QSortFilterProxyModel:
        return self._proxy

    def source_index(self, index: QModelIndex) -> QModelIndex:
        """A row of the view as a row of the real model.

        The two differ as soon as anything is sorted, and confusing them is
        how a user deletes a different transaction from the one they
        selected.
        """
        return self._proxy.mapToSource(index)

    def selected_source_rows(self) -> list[int]:
        """The selected rows, numbered in the real model and in its order."""
        rows = {self.source_index(index).row() for index in self.selectionModel().selectedRows()}
        return sorted(rows)

    # -- columns -----------------------------------------------------------

    def column_names(self) -> list[str]:
        model = self.model()
        return [
            str(model.headerData(column, Qt.Orientation.Horizontal) or "")
            for column in range(model.columnCount())
        ]

    def visible_columns(self) -> list[str]:
        return [
            name
            for column, name in enumerate(self.column_names())
            if not self.isColumnHidden(column)
        ]

    def set_column_visible(self, column: int, visible: bool) -> None:
        """Hide a column, unless it is the last one standing.

        A table with no columns is a grey rectangle with no way back, since
        the chooser itself lives on the header that is no longer there.
        """
        if not visible and len(self.visible_columns()) <= 1:
            return
        self.setColumnHidden(column, not visible)

    def column_chooser(self) -> QMenu:
        """The menu behind a right-click on the header."""
        menu = QMenu(self)
        menu.setAccessibleName(tr("choose columns"))
        for column, name in enumerate(self.column_names()):
            action = menu.addAction(name)
            action.setCheckable(True)
            action.setChecked(not self.isColumnHidden(column))
            action.toggled.connect(
                lambda shown, index=column: self.set_column_visible(index, shown)
            )
        return menu

    def _open_column_chooser(self, at: QPoint) -> None:
        self.column_chooser().popup(self.horizontalHeader().mapToGlobal(at))


__all__ = ["SORT_KEY", "DataTable"]
