"""Tests for fintrack.ingest.readers.pdf (work package S12).

A PDF has no table in it. It has glyphs with coordinates, and every row below
is a claim about the inference that turns one into the other - so each claim
is made against a real PDF on disk rather than against a constructed object.
The fixtures are built by `tests/fixtures/statements/build_pdf_fixtures.py`
and committed, because Qt needs a font database to write text into a PDF and
CI has none.

Two of these tests are controls rather than cases, and they are the ones to
keep if the file ever has to shrink. This reader reverses Hebrew letters and
reverses the order of the columns, and both would wreck a latin statement:
`test_a_latin_statement_is_left_alone` is what says they do not happen there.
"""

from __future__ import annotations

from datetime import date
from functools import cache
from pathlib import Path

import pytest

from fintrack.core.money import Money
from fintrack.ingest.normalize import normalise
from fintrack.ingest.readers.base import RawRow, ReaderError, select_data_rows
from fintrack.ingest.readers.csv_reader import read_csv
from fintrack.ingest.readers.pdf import (
    ScannedPdfError,
    is_right_to_left,
    read_pdf,
    to_logical,
)
from fintrack.ingest.sniff import FileFormat, sniff
from fintrack.ingest.templates import ColumnMap, SignConvention, Template

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "statements"

UNRULED = FIXTURES / "pdf_unruled_two_pages.pdf"
UNRULED_CSV = FIXTURES / "pdf_unruled_two_pages.csv"
RULED = FIXTURES / "pdf_ruled_one_page.pdf"
ENGLISH = FIXTURES / "pdf_english_one_page.pdf"
LETTER = FIXTURES / "pdf_letter_no_table.pdf"
SCANNED = FIXTURES / "pdf_scanned.pdf"

STATEMENT = Template(
    id="test-pdf-bank",
    name="Test Bank PDF statement",
    columns=ColumnMap(purchase_date=0, merchant=1, reference=2, debit=3, credit=4, balance=5),
    date_format="%d/%m/%Y",
    file_format=FileFormat.PDF,
    sign=SignConvention.DEBIT_CREDIT,
    header_row=3,
    drop_row_markers=('סה"כ', "עמוד"),
    institution="Test Bank",
)
"""A template for the fixture, written the way a person reading the file
would write one. `עמוד` is in the drop markers because a PDF has page
furniture that an export does not - that is what the field is for."""


@cache
def rows(path: Path) -> tuple[RawRow, ...]:
    """Read once; every test below looks at the same rows."""
    return tuple(read_pdf(path))


def data_rows(path: Path) -> list[RawRow]:
    return select_data_rows(list(rows(path)), STATEMENT)


# ---------------------------------------------------------------------------
# The statement
# ---------------------------------------------------------------------------


def test_a_two_page_statement_reads_as_one_table() -> None:
    """Both pages, every line, one width."""
    read = rows(UNRULED)

    assert len(read) == 21
    assert {row.width for row in read} == {6}


def test_the_pdf_and_the_csv_of_one_statement_read_identically() -> None:
    """The acceptance test for this package, and the only one that can show
    the inference got the *right* answer rather than a self-consistent one.

    Both files hold the same ledger; one states its columns and the other has
    to be measured. Cell for cell, they must not differ - not in the text of
    a merchant, not in a trailing zero, not in which column anything landed.
    """
    from_pdf = data_rows(UNRULED)
    from_csv = select_data_rows(read_csv(UNRULED_CSV), STATEMENT)

    assert len(from_pdf) == 14
    assert [row.cells for row in from_pdf] == [row.cells for row in from_csv]


def test_the_second_page_keeps_the_columns_of_the_first() -> None:
    """The header is printed once, on page one. Page two is bare rows, and
    nothing on it says where a column starts - which is the reason the
    columns are measured across the document rather than page by page.
    """
    second_page = [row for row in data_rows(UNRULED) if row.cell(0).endswith("/11/2026")]
    last = second_page[-1]

    assert last.cell(0) == "26/11/2026"
    assert last.cell(1) == "רמי לוי שיווק השקמה"
    assert last.cell(3) == "154.95"
    assert last.cell(5) == "29933.15"


def test_a_row_is_numbered_by_the_line_a_person_would_count() -> None:
    """Across the page break, without restarting. Row 14 is the first line of
    page two, and 13 lines come before it including page one's footer."""
    read = rows(UNRULED)

    assert [row.source_row for row in read] == list(range(1, 22))
    assert read[13].cell(0) == "11/11/2026"


def test_the_page_furniture_arrives_as_rows_and_the_template_drops_it() -> None:
    """The reader returns everything on the page; deciding what is a
    transaction belongs to the template, same as for every other format."""
    everything = " ".join(cell for row in rows(UNRULED) for cell in row.cells)

    assert "עמוד" in everything
    assert 'סה"כ' in everything
    assert not any(
        "עמוד" in cell or 'סה"כ' in cell for row in data_rows(UNRULED) for cell in row.cells
    )


def test_the_statement_normalises_into_transactions() -> None:
    """End to end: the rows this reader infers are rows normalisation can
    use, with the signs the debit and credit columns imply."""
    result = normalise(data_rows(UNRULED), STATEMENT, account_id=1)

    assert not result.problems
    assert len(result.transactions) == 14
    salary = [t for t in result.transactions if t.merchant_raw == "משכורת"]
    assert [t.amount for t in salary] == [Money.parse("12500.00")]
    coffee = [t for t in result.transactions if t.purchase_date == date(2026, 11, 2)]
    assert [t.amount for t in coffee] == [Money.parse("-14.00")]


def test_only_the_rows_asked_for_are_returned() -> None:
    assert len(read_pdf(UNRULED, max_rows=5)) == 5


# ---------------------------------------------------------------------------
# Hebrew, which comes out of a PDF backwards
# ---------------------------------------------------------------------------


def test_hebrew_comes_back_in_reading_order() -> None:
    """`תאריך` is extracted as `ךיראת`, because characters sorted by position
    are in visual order. The header is where it shows up first."""
    header = rows(UNRULED)[3]

    assert header.cells == ("תאריך", "תיאור", "אסמכתא", "חובה", "זכות", "יתרה")


@pytest.mark.parametrize(
    ("visual", "logical"),
    [
        ("ךיראת", "תאריך"),
        ("442 םילעי זפ", "פז יעלים 442"),
        ("12 תיזכרמ הפינס", "סניפה מרכזית 12"),
        ("USD 14.00 הפק", "קפה 14.00 USD"),
        ("03/11/2026 ךיראתב", "בתאריך 03/11/2026"),
    ],
)
def test_a_number_inside_a_hebrew_line_is_not_reversed(visual: str, logical: str) -> None:
    """Reversing the whole line is right for the letters and wrong for
    everything else: `14.00` would become `00.41` and a date would become
    another date. The latin and numeric runs are reversed back."""
    assert to_logical(visual) == logical


@pytest.mark.parametrize(
    "text",
    ["COFFEE SHOP", "14.00", "01/11/2026", "", "A-1", "Smith & Co.", "42,00 EUR"],
)
def test_text_with_no_hebrew_in_it_is_returned_unchanged(text: str) -> None:
    """The control for the whole mechanism. Nothing happens to a latin cell,
    which is what makes it safe to run this over every cell of every PDF."""
    assert to_logical(text) == text


def test_reading_order_is_its_own_inverse_on_a_simple_line() -> None:
    """A pure right-to-left line reversed twice is itself. Not true of a
    mixed line, which is the point of the cases above."""
    assert to_logical(to_logical("שלום עולם")) == "שלום עולם"


def test_the_columns_of_a_hebrew_table_run_right_to_left() -> None:
    """On the page the date is the rightmost column, so reading the columns
    left to right would hand normalisation this bank's columns in the
    opposite order to the same bank's CSV."""
    first = data_rows(UNRULED)[0]

    assert first.cell(0) == "01/11/2026"
    assert first.cell(5) == "19787.60"


def test_the_order_of_the_columns_can_be_overridden() -> None:
    """Auto-detection is a majority vote on the script, and a Hebrew file
    with latin columns would lose it. The flag exists for that file."""
    ltr = read_pdf(UNRULED, right_to_left=False)

    assert ltr[4].cells[0] == "19787.60"
    assert ltr[4].cells[-1] == "01/11/2026"


@pytest.mark.parametrize(
    ("cells", "expected"),
    [
        (["תאריך", "סכום", "01/11/2026", "14.00"], True),
        (["Date", "Amount", "01/11/2026", "14.00"], False),
        (["תאריך", "AMAZON MARKETPLACE SERVICES", "72.30"], False),
        ([], False),
        (["01/11/2026", "14.00"], False),
    ],
)
def test_the_script_majority_decides_which_way_a_table_runs(
    cells: list[str], expected: bool
) -> None:
    """Counted over letters, not over cells and not over the first one: a
    Hebrew statement is full of latin merchants and digits, and a table of
    only digits is not right-to-left at all."""
    assert is_right_to_left(cells) is expected


def test_a_latin_statement_is_left_alone() -> None:
    """The other control. Everything this reader does for Hebrew would wreck
    this file: the columns stay in page order and the text is untouched."""
    read = rows(ENGLISH)

    assert read[2].cells == ("Date", "Description", "Amount", "Balance")
    assert read[3].cells == ("01/11/2026", "COFFEE SHOP TEL AVIV", "14.00", "19986.00")


# ---------------------------------------------------------------------------
# Where the columns come from
# ---------------------------------------------------------------------------


def test_a_table_drawn_with_lines_reads_like_one_drawn_without() -> None:
    """Two files, two ways of finding the columns - ruling lines in one, the
    white space between them in the other - and the same six rows out.

    The ruled fixture also draws two short strokes in its title bar, which
    are vertical rules and are not column edges. A reader that believed
    every vertical stroke would split the description column in two and
    this comparison would fail.
    """
    ruled = select_data_rows(list(rows(RULED)), STATEMENT)
    unruled = data_rows(UNRULED)[:6]

    assert len(ruled) == 6
    assert [row.cells for row in ruled] == [row.cells for row in unruled]


def test_a_title_that_crosses_the_columns_does_not_merge_them() -> None:
    """The title block and the page footer run clean across the table. If
    every line voted on where the columns are, the two widest would merge
    and the date would land in the description. Only the rows that look like
    each other get a vote, which is why six columns survive three title lines
    that cross five of them."""
    read = rows(UNRULED)

    assert "מתאריך" in read[2].cell(0)
    assert read[4].width == 6
    assert read[4].cell(0) == "01/11/2026"


# ---------------------------------------------------------------------------
# The files that cannot be read, and must say so
# ---------------------------------------------------------------------------


def test_a_scan_is_refused_with_something_to_do_about_it() -> None:
    """The failure this package exists to get right. A photograph of a
    statement extracts to nothing; returning no rows would report a
    successful import of a file the person can read on their screen."""
    with pytest.raises(ScannedPdfError) as caught:
        read_pdf(SCANNED)

    message = str(caught.value)
    assert "scan" in message
    assert "CSV" in message and "Excel" in message
    assert "OCR" not in message  # tell them what to do, not what we lack


def test_a_scan_is_a_reader_failure_like_any_other() -> None:
    """Callers that only know about `ReaderError` still catch it; the
    interface can offer the remedy by catching the narrower class."""
    assert issubclass(ScannedPdfError, ReaderError)
    with pytest.raises(ReaderError):
        read_pdf(SCANNED)


def test_the_scan_really_is_the_same_statement() -> None:
    """Otherwise the test above proves only that some picture is a picture.
    Both files have two pages, and one was rendered from the other."""
    with pytest.raises(ScannedPdfError, match="2 page"):
        read_pdf(SCANNED)
    assert len({row.source_row for row in rows(UNRULED)}) == 21


def test_a_letter_with_no_table_is_refused() -> None:
    """Text on the page, nothing laid out in columns. A different failure
    from a scan and it has to read as one, because the remedy is different:
    this file is simply not a statement."""
    with pytest.raises(ReaderError) as caught:
        read_pdf(LETTER)

    assert "no table" in str(caught.value)
    assert not isinstance(caught.value, ScannedPdfError)


def test_a_file_that_is_not_a_pdf_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "statement.pdf"
    path.write_bytes(b"%PDF-1.7 and then nothing that follows the rules")

    with pytest.raises(ReaderError, match="could not be opened"):
        read_pdf(path)


def test_a_pdf_is_recognised_by_its_content(tmp_path: Path) -> None:
    """The reader is only ever reached because sniffing says PDF, and
    sniffing reads the header rather than the name."""
    misnamed = tmp_path / "statement.xls"
    misnamed.write_bytes(UNRULED.read_bytes())

    assert sniff(misnamed).file_format is FileFormat.PDF
