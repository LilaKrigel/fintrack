"""Reading genuine legacy `.xls` workbooks.

Genuine means the OLE2 container with BIFF records inside, the format Excel
wrote until 2007 - not the HTML table that several Israeli banks still serve
under an `.xls` name. Those go to `html_xls.py`, and `sniff.py` tells them
apart by their first bytes rather than by their name, which is the whole
reason that step exists.

`xlrd` 2.0 reads this format and nothing else: support for `.xlsx` was
deliberately removed, after years of people reading modern files through a
library that had stopped being maintained for them. That narrowness is
convenient here - a file this reader cannot open is almost always a file that
should have gone somewhere else, and saying so is more useful than a parse
error from deep inside a library.

Dates are the awkward part of the format. A BIFF file stores a date as a
number of days since an epoch that is either 1900 or 1904 depending on a flag
in the workbook, so the same number means two different days in two files.
`xldate_as_datetime` is given the workbook's own flag rather than an
assumption.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fintrack.ingest.readers.base import RawRow, ReaderError, render_cell
from fintrack.ingest.templates import Template


def read_xls(
    path: Path | str,
    template: Template | None = None,
    *,
    sniffed: Any = None,
    max_rows: int | None = None,
) -> list[RawRow]:
    """Every row of one sheet, junk rows and all."""
    try:
        import xlrd
    except ImportError as exc:  # pragma: no cover - xlrd is a dependency
        raise ReaderError("xlrd is not installed, so legacy .xls cannot be read") from exc

    path = Path(path)
    try:
        book = xlrd.open_workbook(str(path))
    except Exception as exc:
        raise ReaderError(
            f"{path.name} could not be opened as a legacy .xls workbook: {exc}. "
            "A file named .xls that is really an HTML table or a modern .xlsx "
            "is read elsewhere; this reader is for the genuine format only."
        ) from exc

    sheet = _select_sheet(book, template, path.name)
    rows: list[RawRow] = []
    for index in range(sheet.nrows):
        cells = tuple(
            _cell_text(
                book,
                sheet.cell_type(index, column),
                sheet.cell_value(index, column),
                column,
                template,
            )
            for column in range(sheet.ncols)
        )
        rows.append(RawRow(source_row=index + 1, cells=cells))
        if max_rows is not None and len(rows) >= max_rows:
            break
    return rows


def _cell_text(book: Any, kind: int, value: Any, column: int, template: Template | None) -> str:
    """One BIFF cell as text, with the workbook's own date epoch applied."""
    import xlrd

    if kind in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
        return ""
    if kind == xlrd.XL_CELL_ERROR:
        # A cell holding #N/A or #VALUE!. Empty is the honest rendering: the
        # file does not hold a value here, and inventing one would be worse.
        return ""
    if kind == xlrd.XL_CELL_DATE:
        moment = xlrd.xldate_as_datetime(value, book.datemode)
        return render_cell(moment, column, template)
    if kind == xlrd.XL_CELL_BOOLEAN:
        return render_cell(bool(value), column, template)
    return render_cell(value, column, template)


def _select_sheet(book: Any, template: Template | None, name: str) -> Any:
    wanted = template.sheet if template is not None else None
    if isinstance(wanted, str):
        try:
            return book.sheet_by_name(wanted)
        except Exception:
            available = ", ".join(book.sheet_names())
            raise ReaderError(
                f"{name} has no sheet called {wanted!r}. It has: {available}"
            ) from None
    if isinstance(wanted, int):
        try:
            return book.sheet_by_index(wanted)
        except Exception:
            raise ReaderError(
                f"{name} has {book.nsheets} sheets, so there is no sheet {wanted}"
            ) from None

    for index in range(book.nsheets):
        sheet = book.sheet_by_index(index)
        if sheet.nrows:
            return sheet
    if not book.nsheets:
        raise ReaderError(f"{name} has no sheets at all")
    return book.sheet_by_index(0)
