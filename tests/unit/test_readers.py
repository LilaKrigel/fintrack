"""Tests for the spreadsheet and HTML readers (work package S11).

The acceptance criterion is the first test here and the rest exist to support
it: **one logical ledger, expressed in every format, must read back as exactly
the same rows**. If that holds, the hundred-odd normalisation tests written
against constructed rows cover every format at once, and a bank that switches
its export from CSV to HTML changes nothing downstream.

The formats are not equally easy to build fixtures for. CSV, XLSX and HTML are
written here from the same table of values. Genuine legacy `.xls` cannot be:
`xlrd` reads that format and nothing writes it in this project's
dependencies. Its reader is therefore tested against a stand-in workbook that
behaves the way `xlrd` does - which covers the conversion this project owns,
including the 1900-versus-1904 date epoch, and does not cover `xlrd` itself.
That gap is real and is recorded in docs/BUILD_PLAN.md rather than papered
over.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

import pytest

from fintrack.ingest.readers.base import RawRow, ReaderError, render_cell, select_data_rows
from fintrack.ingest.readers.csv_reader import read_csv
from fintrack.ingest.readers.html_xls import read_html_bytes, read_html_xls
from fintrack.ingest.readers.xls import _cell_text, _select_sheet
from fintrack.ingest.readers.xlsx import read_xlsx
from fintrack.ingest.sniff import FileFormat, sniff
from fintrack.ingest.templates import ColumnMap, Template

# One ledger. Everything below is this table in a different wrapper.
HEADER = ("תאריך", "בית עסק", "סכום")
LEDGER = (
    ("03/11/2026", "קפה לנדוור", "-14.00"),
    ("04/11/2026", "סופר פארם", "-42.90"),
    ("05/11/2026", "רמי לוי", "-212.40"),
)

TEMPLATE = Template(
    id="four-formats",
    name="The same ledger, four ways",
    columns=ColumnMap(purchase_date=0, merchant=1, amount=2),
    date_format="%d/%m/%Y",
    header_row=0,
)


def write_csv(path: Path) -> Path:
    lines = [",".join(HEADER), *[",".join(row) for row in LEDGER]]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def write_xlsx(path: Path, *, typed_dates: bool = False) -> Path:
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.append(list(HEADER))
    for day, merchant, amount in LEDGER:
        when = dt.datetime.strptime(day, "%d/%m/%Y") if typed_dates else day
        sheet.append([when, merchant, amount])
    book.save(path)
    return path


def write_html(path: Path, *, encoding: str = "utf-8", wrapped: bool = True) -> Path:
    body = ["<tr>" + "".join(f"<th>{cell}</th>" for cell in HEADER) + "</tr>"]
    body += ["<tr>" + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>" for row in LEDGER]
    table = "<table>" + "".join(body) + "</table>"
    if wrapped:
        # What the banks actually send: the data table inside a layout table.
        table = f"<table><tr><td><img src='logo.gif'/></td></tr><tr><td>{table}</td></tr></table>"
    html = f"<html><head><meta charset='{encoding}'></head><body>{table}</body></html>"
    path.write_bytes(html.encode(encoding))
    return path


def cells_of(rows: list[RawRow]) -> list[tuple[str, ...]]:
    return [row.cells for row in rows]


# ---------------------------------------------------------------------------
# The acceptance criterion
# ---------------------------------------------------------------------------


def test_every_format_reads_back_as_the_same_rows(tmp_path: Path) -> None:
    """One ledger, three wrappers, one result. This is what lets the
    normalisation tests cover formats they never open."""
    from_csv = read_csv(write_csv(tmp_path / "statement.csv"), TEMPLATE)
    from_xlsx = read_xlsx(write_xlsx(tmp_path / "statement.xlsx"), TEMPLATE)
    from_html = read_html_xls(write_html(tmp_path / "statement.xls"), TEMPLATE)

    assert cells_of(from_csv) == [HEADER, *LEDGER]
    assert cells_of(from_xlsx) == cells_of(from_csv)
    assert cells_of(from_html) == cells_of(from_csv)


def test_every_format_selects_the_same_transactions(tmp_path: Path) -> None:
    """And the shared row selection agrees too, header row and all."""
    selections = [
        select_data_rows(reader(path, TEMPLATE), TEMPLATE)
        for reader, path in (
            (read_csv, write_csv(tmp_path / "s.csv")),
            (read_xlsx, write_xlsx(tmp_path / "s.xlsx")),
            (read_html_xls, write_html(tmp_path / "s.xls")),
        )
    ]
    assert all(cells_of(rows) == list(LEDGER) for rows in selections)
    assert all([r.source_row for r in rows] == [2, 3, 4] for rows in selections)


def test_a_typed_spreadsheet_matches_a_text_one(tmp_path: Path) -> None:
    """The same statement exported twice: once with the date column formatted
    as text, once as real dates. A date cell carries no ambiguity about which
    number is the day, so it is rendered in the format the template's parser
    already expects and the two files take the same path afterwards."""
    as_text = read_xlsx(write_xlsx(tmp_path / "text.xlsx"), TEMPLATE)
    as_dates = read_xlsx(write_xlsx(tmp_path / "typed.xlsx", typed_dates=True), TEMPLATE)

    assert cells_of(as_dates) == cells_of(as_text)


# ---------------------------------------------------------------------------
# XLSX
# ---------------------------------------------------------------------------


def test_a_formula_arrives_as_its_value(tmp_path: Path) -> None:
    """A totals row is usually a formula. Without the cached value it would
    arrive as `=SUM(C2:C4)`, which no amount parser can read - and which the
    person who exported the file never saw."""
    from openpyxl import Workbook

    path = tmp_path / "with-total.xlsx"
    book = Workbook()
    sheet = book.active
    sheet.append(list(HEADER))
    sheet.append(["03/11/2026", "קפה לנדוור", -14.0])
    sheet["C3"] = "=SUM(C2:C2)"
    book.save(path)

    rows = read_xlsx(path, TEMPLATE)

    assert not rows[2].cells[2].startswith("="), "a formula leaked into the ledger"


def test_an_empty_cover_sheet_is_skipped(tmp_path: Path) -> None:
    """Exports do ship with one. Reading it would report "no transactions"
    about a file that is full of them."""
    from openpyxl import Workbook

    path = tmp_path / "cover.xlsx"
    book = Workbook()
    book.active.title = "Cover"
    data = book.create_sheet("תנועות")
    data.append(list(HEADER))
    data.append(list(LEDGER[0]))
    book.save(path)

    assert cells_of(read_xlsx(path, TEMPLATE)) == [HEADER, LEDGER[0]]


def test_the_template_can_name_the_sheet(tmp_path: Path) -> None:
    from openpyxl import Workbook

    path = tmp_path / "two.xlsx"
    book = Workbook()
    first = book.active
    first.title = "Summary"
    first.append(["not", "the", "data"])
    second = book.create_sheet("Transactions")
    second.append(list(HEADER))
    second.append(list(LEDGER[0]))
    book.save(path)

    named = Template(
        id="named",
        name="Named sheet",
        columns=ColumnMap(purchase_date=0, merchant=1, amount=2),
        date_format="%d/%m/%Y",
        header_row=0,
        sheet="Transactions",
    )
    assert cells_of(read_xlsx(path, named)) == [HEADER, LEDGER[0]]


def test_a_sheet_that_is_not_there_says_what_is(tmp_path: Path) -> None:
    missing = Template(
        id="missing",
        name="Missing sheet",
        columns=ColumnMap(purchase_date=0, merchant=1, amount=2),
        date_format="%d/%m/%Y",
        sheet="תנועות",
    )
    with pytest.raises(ReaderError, match="has no sheet called"):
        read_xlsx(write_xlsx(tmp_path / "s.xlsx"), missing)


def test_a_file_that_is_not_a_workbook_says_so(tmp_path: Path) -> None:
    path = tmp_path / "not-really.xlsx"
    path.write_bytes(b"this is not a spreadsheet")
    with pytest.raises(ReaderError, match="could not be opened"):
        read_xlsx(path)


# ---------------------------------------------------------------------------
# HTML wearing an .xls extension
# ---------------------------------------------------------------------------


def test_an_html_table_named_xls_is_routed_by_content(tmp_path: Path) -> None:
    """The case this reader exists for. The name says spreadsheet, the bytes
    say HTML, and the bytes win."""
    path = write_html(tmp_path / "transactions.xls")
    sniffed = sniff(path)

    assert sniffed.file_format is FileFormat.HTML
    assert sniffed.extension_disagrees
    assert cells_of(read_html_xls(path, TEMPLATE, sniffed=sniffed)) == [HEADER, *LEDGER]


def test_the_layout_tables_around_the_data_are_ignored(tmp_path: Path) -> None:
    """Row numbers count rows of the data table, which is what a person sees
    when they open the file - the wrapper is not rows to them."""
    rows = read_html_xls(write_html(tmp_path / "wrapped.xls", wrapped=True), TEMPLATE)
    assert [r.source_row for r in rows] == [1, 2, 3, 4]


def test_hebrew_in_windows_1255_html_survives(tmp_path: Path) -> None:
    path = write_html(tmp_path / "cp1255.xls", encoding="cp1255")
    assert read_html_xls(path, TEMPLATE)[1].cells[1] == "קפה לנדוור"


def test_a_merchant_split_by_a_line_break_stays_two_words() -> None:
    html = b"<table><tr><td>SUPER<br/>PHARM</td><td>x</td></tr></table>"
    assert read_html_bytes(html)[0].cells[0] == "SUPER PHARM"


def test_a_number_split_by_styling_does_not_gain_a_space() -> None:
    """The opposite case, and the reason the pieces are joined with nothing."""
    html = b"<table><tr><td>1,234<span>.56</span></td><td>x</td></tr></table>"
    assert read_html_bytes(html)[0].cells[0] == "1,234.56"


def test_a_non_breaking_space_does_not_survive_as_content() -> None:
    """Exports are full of them. `cell()` strips, and in Python a
    non-breaking space is whitespace, so it does not become part of a
    merchant name."""
    html = "<table><tr><td>&nbsp;קפה&nbsp;</td><td>x</td></tr></table>".encode()
    assert read_html_bytes(html)[0].cell(0) == "קפה"


def test_a_page_with_no_table_says_there_is_nothing_to_import() -> None:
    html = b"<html><body><p>Your session has expired. Please sign in again.</p></body></html>"
    with pytest.raises(ReaderError, match="no table"):
        read_html_bytes(html, name="transactions.xls")


# ---------------------------------------------------------------------------
# Genuine legacy .xls, through a stand-in for xlrd
# ---------------------------------------------------------------------------


class FakeSheet:
    """A sheet that answers the four questions the reader asks of xlrd."""

    def __init__(self, cells: list[list[tuple[int, Any]]]) -> None:
        self._cells = cells
        self.nrows = len(cells)
        self.ncols = max((len(row) for row in cells), default=0)

    def cell_type(self, row: int, column: int) -> int:
        return self._cells[row][column][0]

    def cell_value(self, row: int, column: int) -> Any:
        return self._cells[row][column][1]


class FakeBook:
    def __init__(self, sheets: dict[str, FakeSheet], datemode: int = 0) -> None:
        self._sheets = sheets
        self.datemode = datemode
        self.nsheets = len(sheets)

    def sheet_names(self) -> list[str]:
        return list(self._sheets)

    def sheet_by_name(self, name: str) -> FakeSheet:
        return self._sheets[name]

    def sheet_by_index(self, index: int) -> FakeSheet:
        return list(self._sheets.values())[index]


def test_a_date_cell_uses_the_workbooks_own_epoch() -> None:
    """A BIFF file stores a date as days since an epoch that is 1900 in some
    workbooks and 1904 in others, so the same number means two different days
    in two files. Reading the flag rather than assuming it is the difference
    between 3 November and 4 November - and nobody would notice."""
    import xlrd

    serial = 46329.0  # 3 November 2026 under the 1900 epoch
    nineteen_hundred = FakeBook({"S": FakeSheet([])}, datemode=0)
    nineteen_oh_four = FakeBook({"S": FakeSheet([])}, datemode=1)

    as_1900 = _cell_text(nineteen_hundred, xlrd.XL_CELL_DATE, serial, 0, TEMPLATE)
    as_1904 = _cell_text(nineteen_oh_four, xlrd.XL_CELL_DATE, serial, 0, TEMPLATE)

    assert as_1900 == "03/11/2026"
    assert as_1904 != as_1900


def test_an_empty_or_broken_cell_is_empty_text() -> None:
    import xlrd

    book = FakeBook({"S": FakeSheet([])})
    assert _cell_text(book, xlrd.XL_CELL_EMPTY, "", 0, TEMPLATE) == ""
    assert _cell_text(book, xlrd.XL_CELL_BLANK, "", 0, TEMPLATE) == ""
    assert _cell_text(book, xlrd.XL_CELL_ERROR, 42, 0, TEMPLATE) == ""


def test_a_number_cell_keeps_what_the_file_said() -> None:
    import xlrd

    book = FakeBook({"S": FakeSheet([])})
    assert _cell_text(book, xlrd.XL_CELL_NUMBER, -42.90, 2, TEMPLATE) == "-42.9"
    assert _cell_text(book, xlrd.XL_CELL_NUMBER, 1234.0, 2, TEMPLATE) == "1234"


def test_the_first_sheet_with_rows_is_chosen() -> None:
    book = FakeBook({"Cover": FakeSheet([]), "Data": FakeSheet([[(1, "x")]])})
    assert _select_sheet(book, None, "s.xls") is book.sheet_by_name("Data")


def test_an_xls_reader_handed_something_else_explains_itself(tmp_path: Path) -> None:
    """Which is the common case: a file named .xls that is really HTML."""
    from fintrack.ingest.readers.xls import read_xls

    path = write_html(tmp_path / "transactions.xls")
    with pytest.raises(ReaderError, match="genuine format only"):
        read_xls(path)


# ---------------------------------------------------------------------------
# Cell rendering, shared by both spreadsheet readers
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, ""),
        ("already text", "already text"),
        (True, "TRUE"),
        (False, "FALSE"),
        (42, "42"),
        (-42.90, "-42.9"),
        (1234.0, "1234"),
        (1234.5600000000001, "1234.56"),
        (float("nan"), ""),
    ],
)
def test_cells_render_as_a_person_would_have_typed_them(value: Any, expected: str) -> None:
    assert render_cell(value, 9, TEMPLATE) == expected


def test_a_date_outside_the_date_columns_is_written_plainly() -> None:
    """Nothing is going to parse it, and ISO is the least surprising thing to
    find in a note."""
    assert render_cell(dt.date(2026, 11, 3), 7, TEMPLATE) == "2026-11-03"


def test_the_charge_date_column_can_be_written_differently() -> None:
    """Statements do write the two dates in different formats, and the
    template says so per column."""
    two_formats = Template(
        id="two",
        name="Two formats",
        columns=ColumnMap(purchase_date=0, merchant=1, amount=2, charge_date=3),
        date_format="%d/%m/%Y",
        charge_date_format="%d/%m/%y",
    )
    assert render_cell(dt.date(2026, 11, 3), 0, two_formats) == "03/11/2026"
    assert render_cell(dt.date(2026, 11, 3), 3, two_formats) == "03/11/26"


def test_without_a_template_a_date_is_iso() -> None:
    assert render_cell(dt.datetime(2026, 11, 3, 14, 30), 0) == "2026-11-03"
