"""Reading `.xlsx` workbooks.

The modern spreadsheet, and the format most Israeli card issuers now offer
when a site says "download to Excel". Read through `openpyxl` in read-only
mode, which streams rather than building the whole workbook in memory - a
statement is small, but a year of them in one file is not.

`data_only=True` matters more than it looks. Without it a cell holding a
formula hands back `=SUM(C2:C40)` instead of the number, and a totals row
would arrive as text that no amount parser could read. With it, the cached
value Excel last calculated is used - which is what the person who exported
the file was looking at.

Merged cells hand their value to the top-left cell and `None` to the rest.
That is openpyxl's behaviour and it is left alone: a statement's data rows do
not use merged cells, and the title block above the header does, where the
emptiness is harmless and the junk is dropped anyway.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fintrack.ingest.readers.base import RawRow, ReaderError, render_cell
from fintrack.ingest.templates import Template


def read_xlsx(
    path: Path | str,
    template: Template | None = None,
    *,
    sniffed: Any = None,
    max_rows: int | None = None,
) -> list[RawRow]:
    """Every row of one sheet, junk rows and all."""
    try:
        from openpyxl import load_workbook
    except ImportError as exc:  # pragma: no cover - openpyxl is a dependency
        raise ReaderError("openpyxl is not installed, so .xlsx cannot be read") from exc

    path = Path(path)
    try:
        workbook = load_workbook(path, read_only=True, data_only=True)
    except Exception as exc:
        raise ReaderError(f"{path.name} could not be opened as a spreadsheet: {exc}") from exc

    try:
        sheet = _select_sheet(workbook, template, path.name)
        rows: list[RawRow] = []
        for number, values in enumerate(sheet.iter_rows(values_only=True), start=1):
            rows.append(
                RawRow(
                    source_row=number,
                    cells=tuple(render_cell(v, i, template) for i, v in enumerate(values)),
                )
            )
            if max_rows is not None and len(rows) >= max_rows:
                break
        return rows
    finally:
        workbook.close()


def _select_sheet(workbook: Any, template: Template | None, name: str) -> Any:
    """The sheet the template names, or the first one with anything in it.

    "The first one with anything in it" rather than "the first one" because
    exports do ship with an empty cover sheet, and an import that silently
    found nothing would be read as "this file has no transactions".
    """
    wanted = template.sheet if template is not None else None
    if isinstance(wanted, str):
        if wanted not in workbook.sheetnames:
            available = ", ".join(workbook.sheetnames)
            raise ReaderError(f"{name} has no sheet called {wanted!r}. It has: {available}")
        return workbook[wanted]
    if isinstance(wanted, int):
        try:
            return workbook.worksheets[wanted]
        except IndexError:
            raise ReaderError(
                f"{name} has {len(workbook.worksheets)} sheets, so there is no sheet {wanted}"
            ) from None

    if not workbook.worksheets:
        raise ReaderError(f"{name} has no sheets at all")
    for sheet in workbook.worksheets:
        if _has_data(sheet):
            return sheet
    return workbook.worksheets[0]


def _has_data(sheet: Any, depth: int = 20) -> bool:
    """Is there anything in this sheet at all?

    Asked by looking rather than by reading `max_row`, which reports 1 for a
    sheet that has never held a value - the cover sheet an export ships with
    looks exactly as occupied as a sheet with one transaction in it. Twenty
    rows is enough: a sheet whose first twenty rows are empty is not where
    the statement is.
    """
    for index, values in enumerate(sheet.iter_rows(values_only=True)):
        if any(value is not None and str(value).strip() for value in values):
            return True
        if index >= depth:
            break
    return False
