"""Tests for fintrack.ingest.readers (work packages S11 and S15).

Two things are being checked here, and they are different.

The reader turns bytes into strings and nothing else: every row, in order,
with the number a person would see if they opened the file. It does not know
what a transaction is.

`base.py` decides which of those rows are data. That lives outside the readers
because every format has the same junk - branch details above the header, a
totals line below it, blank separators - and four readers solving it four
times would be four chances to solve it differently.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from fintrack.ingest.readers.base import (
    RawRow,
    ReaderError,
    find_header,
    looks_numeric,
    select_data_rows,
)
from fintrack.ingest.readers.csv_reader import read_csv, read_csv_bytes, read_csv_text
from fintrack.ingest.sniff import FileFormat, sniff
from fintrack.ingest.templates import ColumnMap, Template

HEBREW_HEADER = "תאריך,בית עסק,סכום"
HEBREW_ROW = "01/11/2026,סופר פארם,-42.90"


def template(**overrides: object) -> Template:
    base: dict[str, object] = {
        "id": "test",
        "name": "Test",
        "columns": ColumnMap(purchase_date=0, merchant=1, amount=2),
        "date_format": "%d/%m/%Y",
        "header_row": 0,
    }
    base.update(overrides)
    return Template(**base)  # type: ignore[arg-type]


def write(path: Path, text: str, encoding: str = "utf-8") -> Path:
    path.write_bytes(text.encode(encoding))
    return path


# ---------------------------------------------------------------------------
# Rows in, rows out
# ---------------------------------------------------------------------------


def test_every_row_comes_back_including_the_header() -> None:
    rows = read_csv_text("a,b\n1,2\n3,4\n")
    assert [r.cells for r in rows] == [("a", "b"), ("1", "2"), ("3", "4")]


def test_row_numbers_are_what_a_person_would_see() -> None:
    rows = read_csv_text("a,b\n1,2\n3,4\n")
    assert [r.source_row for r in rows] == [1, 2, 3]


def test_a_quoted_newline_does_not_desynchronise_the_row_numbers() -> None:
    """The fourth record can start on the sixth line. If the numbering
    counted records, every problem reported after a multi-line cell would
    point at the wrong row."""
    rows = read_csv_text('a,b\n1,"two\nlines"\n3,4\n')
    assert [r.source_row for r in rows] == [1, 2, 4]
    assert rows[1].cells == ("1", "two\nlines")


def test_a_ragged_row_keeps_the_cells_it_has() -> None:
    rows = read_csv_text("a,b,c\n1,2\n")
    assert rows[1].cells == ("1", "2")
    assert rows[1].cell(2) == ""


def test_a_semicolon_file_needs_its_delimiter() -> None:
    assert read_csv_text("a;b\n1;2\n", delimiter=";")[0].cells == ("a", "b")
    assert read_csv_text("a;b\n1;2\n")[0].cells == ("a;b",)


def test_max_rows_stops_early() -> None:
    rows = read_csv_text("\n".join(f"{n},x" for n in range(1000)), max_rows=5)
    assert len(rows) == 5


def test_a_byte_order_mark_is_not_part_of_the_first_header() -> None:
    """Excel writes one. Left in place it becomes part of the first column's
    name, and every template match on that column silently fails."""
    rows = read_csv_bytes("date,merchant,amount\n".encode("utf-8-sig"))
    assert rows[0].cells[0] == "date"


def test_the_mark_is_stripped_from_text_as_well() -> None:
    """The test above passes for a reason that is not this module's doing:
    detection reports `utf-8-sig`, which drops the mark while decoding. Text
    that arrives already decoded has had no such help, and a template that
    pins the encoding to plain `utf-8` gets none either."""
    assert read_csv_text("\ufeffdate,merchant\n")[0].cells == ("date", "merchant")


def test_a_template_pinned_to_plain_utf8_still_loses_the_mark(tmp_path: Path) -> None:
    path = write(tmp_path / "statement.csv", "date,merchant,amount\n", "utf-8-sig")
    assert read_csv(path, template(encoding="utf-8"))[0].cells[0] == "date"


# ---------------------------------------------------------------------------
# Encoding: the decision belongs to whoever can tell
# ---------------------------------------------------------------------------


def test_hebrew_survives_windows_1255(tmp_path: Path) -> None:
    path = write(tmp_path / "statement.csv", f"{HEBREW_HEADER}\n{HEBREW_ROW}\n", "cp1255")
    rows = read_csv(path)
    assert rows[0].cells == ("תאריך", "בית עסק", "סכום")
    assert rows[1].cells[1] == "סופר פארם"


def test_hebrew_survives_utf8(tmp_path: Path) -> None:
    path = write(tmp_path / "statement.csv", f"{HEBREW_HEADER}\n{HEBREW_ROW}\n", "utf-8")
    assert read_csv(path)[1].cells[1] == "סופר פארם"


def test_the_two_encodings_produce_the_same_rows(tmp_path: Path) -> None:
    """The control for the pair above: same ledger, two encodings, one
    result. Either test alone could pass on mojibake that happened to be
    stable."""
    text = f"{HEBREW_HEADER}\n{HEBREW_ROW}\n"
    one = read_csv(write(tmp_path / "a.csv", text, "cp1255"))
    other = read_csv(write(tmp_path / "b.csv", text, "utf-8"))
    assert [r.cells for r in one] == [r.cells for r in other]


def test_the_template_overrides_detection(tmp_path: Path) -> None:
    """A user who corrected the encoding once has corrected it. Detection is
    a guess made before seeing the result; the template is a decision made
    after."""
    path = write(tmp_path / "statement.csv", f"{HEBREW_HEADER}\n{HEBREW_ROW}\n", "cp1255")
    mangled = read_csv(path, template(encoding="cp1252"))
    assert mangled[1].cells[1] != "סופר פארם"


def test_the_template_delimiter_wins(tmp_path: Path) -> None:
    path = write(tmp_path / "statement.csv", "a;b\n1;2\n")
    assert read_csv(path, template(delimiter=";"))[0].cells == ("a", "b")


def test_a_missing_file_says_so(tmp_path: Path) -> None:
    with pytest.raises(ReaderError, match="could not read"):
        read_csv(tmp_path / "nothing.csv")


def test_the_sniffed_delimiter_is_used_when_the_template_is_silent(tmp_path: Path) -> None:
    path = write(tmp_path / "statement.csv", "date;merchant;amount\n01/11/2026;shop;-1.00\n")
    sniffed = sniff(path)
    assert sniffed.file_format is FileFormat.CSV
    assert read_csv(path, sniffed=sniffed)[0].width == 3


# ---------------------------------------------------------------------------
# Finding the header without being told
# ---------------------------------------------------------------------------


def rows_of(*lines: tuple[str, ...]) -> list[RawRow]:
    return [RawRow(source_row=n, cells=cells) for n, cells in enumerate(lines, start=1)]


def test_the_header_is_the_widest_row_of_words() -> None:
    found = find_header(
        rows_of(
            ("בנק לאומי",),
            ("",),
            ("תאריך", "בית עסק", "סכום"),
            ("01/11/2026", "סופר פארם", "-42.90"),
        )
    )
    assert found is not None
    assert found.cells == ("תאריך", "בית עסק", "סכום")


def test_a_data_row_is_not_mistaken_for_a_header() -> None:
    """The first data row is exactly as wide as the header. Width alone would
    tie, and the tie-break is that a header is made of words."""
    found = find_header(rows_of(("01/11/2026", "-42.90", "1234"), ("date", "amount", "card")))
    assert found is not None
    assert found.cells[0] == "date"


def test_the_template_header_row_is_taken_as_given() -> None:
    rows = rows_of(("junk",), ("date", "merchant", "amount"), ("01/11/2026", "shop", "-1"))
    found = find_header(rows, template(header_row=1))
    assert found is not None
    assert found.cells == ("date", "merchant", "amount")


def test_a_file_with_no_header_says_so() -> None:
    assert find_header(rows_of(("01/11/2026", "-42.90"), ("02/11/2026", "-9.00"))) is None


@pytest.mark.parametrize("text", ["01/11/2026", "-42.90", "1,234.00", "(42.90)", "12:30"])
def test_numbers_dates_and_amounts_are_numeric(text: str) -> None:
    assert looks_numeric(text)


@pytest.mark.parametrize("text", ["date", "סכום", "card 1234", ""])
def test_words_are_not_numeric(text: str) -> None:
    assert not looks_numeric(text)


# ---------------------------------------------------------------------------
# Which rows are transactions
# ---------------------------------------------------------------------------


def test_the_header_and_everything_above_it_is_dropped() -> None:
    rows = rows_of(
        ("Bank Leumi",),
        ("date", "merchant", "amount"),
        ("01/11/2026", "shop", "-1"),
    )
    kept = select_data_rows(rows, template(header_row=1))
    assert [r.source_row for r in kept] == [3]


def test_blank_separator_rows_go() -> None:
    rows = rows_of(
        ("date", "merchant", "amount"),
        ("01/11/2026", "shop", "-1"),
        ("", "", ""),
        ("02/11/2026", "shop", "-2"),
    )
    assert len(select_data_rows(rows, template())) == 2


def test_a_totals_line_is_not_a_transaction() -> None:
    rows = rows_of(
        ("date", "merchant", "amount"),
        ("01/11/2026", "shop", "-1"),
        ('סה"כ', "", "-1"),
    )
    kept = select_data_rows(rows, template(drop_row_markers=('סה"כ',)))
    assert [r.cells[1] for r in kept] == ["shop"]


def test_trailing_rows_are_counted_before_blanks_are_removed() -> None:
    """A file ending in a totals row and two empty lines. Counting trailing
    rows after dropping blanks would take the last two transactions
    instead."""
    rows = rows_of(
        ("date", "merchant", "amount"),
        ("01/11/2026", "shop", "-1"),
        ("02/11/2026", "shop", "-2"),
        ("total", "", "-3"),
        ("",),
        ("",),
    )
    kept = select_data_rows(rows, template(skip_trailing_rows=3))
    assert [r.cells[1] for r in kept] == ["shop", "shop"]


def test_skip_rows_applies_after_the_header() -> None:
    rows = rows_of(
        ("date", "merchant", "amount"),
        ("opening balance", "", "0"),
        ("01/11/2026", "shop", "-1"),
    )
    kept = select_data_rows(rows, template(skip_rows=1))
    assert [r.source_row for r in kept] == [3]


def test_a_file_that_is_all_junk_selects_nothing() -> None:
    rows = rows_of(("date", "merchant", "amount"), ("",), ("",))
    assert select_data_rows(rows, template()) == []


def test_asking_for_more_trailing_rows_than_exist_does_not_wrap_around() -> None:
    rows = rows_of(("date", "merchant", "amount"), ("01/11/2026", "shop", "-1"))
    assert select_data_rows(rows, template(skip_trailing_rows=99)) == []
