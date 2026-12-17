"""The same numbers as a table, which is half of what a chart is for.

docs/DESIGN.md section 7: "Every chart has a table view toggle. This is the
accessibility fallback and also how a user checks a number they do not
believe." So the table is not a debugging aid bolted on afterwards - it is
built from the same `ChartData` the marks are, and a number that differs
between the two is a bug in one of them.

Amounts are shown formatted and sorted by agorot, through the sort key
`DataTable` already understands: sorting a money column by its text puts
`-14.00` before `-212.40`, which is exactly the wrong way round.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Final

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPersistentModelIndex, Qt

from fintrack.ui.widgets.table import SORT_KEY

_NO_PARENT: Final = QModelIndex()
"""A default argument may not be built at import time by Qt's rules about
object ownership, but this one is a null index and owns nothing."""

_Index = QModelIndex | QPersistentModelIndex


class ChartTableModel(QAbstractTableModel):
    """Headers, rows of text, and the keys those rows sort by."""

    def __init__(
        self,
        headers: Sequence[str],
        rows: Sequence[Sequence[str]],
        sort_keys: Sequence[Sequence[Any]] | None = None,
        *,
        parent: Any = None,
    ) -> None:
        super().__init__(parent)
        self._headers = list(headers)
        self._rows = [list(row) for row in rows]
        self._keys = [list(row) for row in sort_keys] if sort_keys is not None else None

    def rowCount(self, parent: _Index = _NO_PARENT) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(self, parent: _Index = _NO_PARENT) -> int:
        return 0 if parent.isValid() else len(self._headers)

    def data(self, index: _Index, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid():
            return None
        row, column = index.row(), index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            return self._rows[row][column]
        if role == SORT_KEY and self._keys is not None:
            return self._keys[row][column]
        if role == Qt.ItemDataRole.TextAlignmentRole and column > 0:
            return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        return None

    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> Any:
        if role != Qt.ItemDataRole.DisplayRole or orientation is not Qt.Orientation.Horizontal:
            return None
        return self._headers[section]


__all__ = ["ChartTableModel"]
