"""Tests for tools/anonymise_statement.py (work package S16).

The tool has one job with two halves that pull against each other: remove
everything about the person, keep everything about the file. A fixture that
has lost its encoding, its junk rows or its number format is useless for
building a template, and a fixture that has kept a name or an account number
should never have been committed.

So the tests come in two groups - what must change, and what must not - and
the second group is the longer one.
"""

from __future__ import annotations

import csv
import importlib.util
import io
from pathlib import Path
from typing import Any

import pytest

TOOL = Path(__file__).resolve().parents[2] / "tools" / "anonymise_statement.py"


def load_tool() -> Any:
    spec = importlib.util.spec_from_file_location("anonymise_statement", TOOL)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


anonymise = load_tool()

ORIGINAL = [
    "בנק לדוגמה - חשבון 12-345-678901",
    "מתאריך 01/11/2026 עד 30/11/2026",
    "תאריך,תיאור,אסמכתא,חובה,זכות,יתרה",
    '03/11/2026,מכולת השכונה,4521907,"1,234.50",,"18,765.50"',
    "04/11/2026,מכולת השכונה,4521908,42.90,,18722.60",
    "05/11/2026,העברה לישראל ישראלי,4521909,,500.00,19222.60",
]


@pytest.fixture
def statement(tmp_path: Path) -> Path:
    path = tmp_path / "statement.csv"
    path.write_bytes(("\n".join(ORIGINAL) + "\n").encode("cp1255"))
    return path


def run(source: Path, out: Path, *extra: str) -> int:
    return anonymise.main([str(source), "-o", str(out), *extra])


def rows_of(path: Path, encoding: str = "cp1255") -> list[list[str]]:
    text = path.read_bytes().decode(encoding)
    return list(csv.reader(io.StringIO(text, newline="")))


# ---------------------------------------------------------------------------
# What must change
# ---------------------------------------------------------------------------


def test_the_account_number_is_gone(statement: Path, tmp_path: Path) -> None:
    run(statement, tmp_path / "out.csv")
    text = (tmp_path / "out.csv").read_bytes().decode("cp1255")
    assert "678901" not in text
    assert "12-345" not in text


def test_a_reference_number_keeps_its_width(statement: Path, tmp_path: Path) -> None:
    """A template reads a column by position and width. `4521907` becoming
    `0` would change what the file looks like; it becomes `0000000`."""
    run(statement, tmp_path / "out.csv")
    rows = rows_of(tmp_path / "out.csv")
    assert rows[3][2] == "0000000"


def test_merchant_names_are_replaced(statement: Path, tmp_path: Path) -> None:
    run(statement, tmp_path / "out.csv")
    text = (tmp_path / "out.csv").read_bytes().decode("cp1255")
    assert "השכונה" not in text
    assert "ישראל ישראלי" not in text


def test_the_same_shop_stays_the_same_shop(statement: Path, tmp_path: Path) -> None:
    """Rows 4 and 5 are the same merchant. A fixture where every row had a
    unique name could not test merchant grouping or deduplication - which is
    most of what a fixture is for."""
    run(statement, tmp_path / "out.csv")
    rows = rows_of(tmp_path / "out.csv")
    assert rows[3][1] == rows[4][1]
    assert rows[3][1] != rows[5][1]


def test_amounts_are_not_the_original_amounts(statement: Path, tmp_path: Path) -> None:
    run(statement, tmp_path / "out.csv")
    text = (tmp_path / "out.csv").read_bytes().decode("cp1255")
    assert "1,234.50" not in text
    assert "42.90" not in text


def test_the_same_seed_gives_the_same_file(statement: Path, tmp_path: Path) -> None:
    """A fixture has to be regenerable, or correcting one means rebuilding
    every expectation around it."""
    run(statement, tmp_path / "a.csv", "--seed", "7")
    run(statement, tmp_path / "b.csv", "--seed", "7")
    run(statement, tmp_path / "c.csv", "--seed", "8")

    assert (tmp_path / "a.csv").read_bytes() == (tmp_path / "b.csv").read_bytes()
    assert (tmp_path / "c.csv").read_bytes() != (tmp_path / "a.csv").read_bytes()


# ---------------------------------------------------------------------------
# What must not change
# ---------------------------------------------------------------------------


def test_the_encoding_survives(statement: Path, tmp_path: Path) -> None:
    """Windows-1255 in, Windows-1255 out. A fixture quietly converted to
    UTF-8 stops being a test of the encoding detection that reads it."""
    out = tmp_path / "out.csv"
    run(statement, out)
    data = out.read_bytes()

    decoded = data.decode("cp1255")
    assert "תאריך" in decoded
    with pytest.raises(UnicodeDecodeError):
        data.decode("utf-8")


def test_the_structure_survives(statement: Path, tmp_path: Path) -> None:
    run(statement, tmp_path / "out.csv")
    before, after = rows_of(statement), rows_of(tmp_path / "out.csv")

    assert len(after) == len(before)
    assert [len(row) for row in after] == [len(row) for row in before]


def test_the_header_row_is_untouched(statement: Path, tmp_path: Path) -> None:
    """It is the one row a template matches on. Pseudonymising it would make
    the fixture match nothing."""
    run(statement, tmp_path / "out.csv")
    assert rows_of(tmp_path / "out.csv")[2] == rows_of(statement)[2]


def test_a_header_cell_survives_even_when_it_holds_a_number(tmp_path: Path) -> None:
    """max names a column "4 digits of the card". A header is matched on its
    exact wording, so the digit masking that protects the rows must not reach
    it - which is why the header row is skipped outright rather than merely
    treated as junk."""
    source = tmp_path / "card.csv"
    source.write_text(
        "date,merchant,card 1234567890,amount\n03/11/2026,shop,0000,42.90\n",
        encoding="utf-8",
    )
    out = tmp_path / "out.csv"
    anonymise.main([str(source), "-o", str(out)])

    assert out.read_text(encoding="utf-8").splitlines()[0] == (
        "date,merchant,card 1234567890,amount"
    )


def test_the_junk_above_the_header_keeps_its_wording(statement: Path, tmp_path: Path) -> None:
    """Templates skip those rows by counting them, and some match on their
    text. Only the numbers in them go."""
    text = tmp_path / "out.csv"
    run(statement, text)
    first = text.read_bytes().decode("cp1255").splitlines()[0]
    assert first.startswith("בנק לדוגמה - חשבון")


def test_dates_are_left_exactly_as_written(statement: Path, tmp_path: Path) -> None:
    """A date is structure here: it is what `date_format` has to match, and
    scaling or masking it would make the fixture untestable."""
    run(statement, tmp_path / "out.csv")
    after = rows_of(tmp_path / "out.csv")
    assert [row[0] for row in after[3:]] == ["03/11/2026", "04/11/2026", "05/11/2026"]
    assert "01/11/2026" in (tmp_path / "out.csv").read_bytes().decode("cp1255")


def test_the_number_format_survives(statement: Path, tmp_path: Path) -> None:
    """Thousands separator, decimal places and quoting all stay, because all
    three are things a template has to be able to read."""
    run(statement, tmp_path / "out.csv")
    rows = rows_of(tmp_path / "out.csv")

    assert "," in rows[3][3], "the thousands separator was dropped"
    assert rows[3][3].count(".") == 1
    assert len(rows[3][3].split(".")[-1]) == 2
    assert '"' in (tmp_path / "out.csv").read_bytes().decode("cp1255")


def test_the_balances_still_add_up(statement: Path, tmp_path: Path) -> None:
    """Every amount is scaled by the same factor, so the arithmetic inside
    the file survives: balance minus debit still equals the next balance.
    A fixture whose balances contradicted its rows could not be used to test
    reconciliation (work package S18)."""
    run(statement, tmp_path / "out.csv")
    rows = rows_of(tmp_path / "out.csv")

    def number(text: str) -> float:
        return float(text.replace(",", "")) if text.strip() else 0.0

    first_balance = number(rows[3][5])
    second_balance = number(rows[4][5])
    debit = number(rows[4][3])
    assert abs(first_balance - debit - second_balance) < 0.02


def test_amounts_can_be_kept_when_only_the_names_matter(statement: Path, tmp_path: Path) -> None:
    run(statement, tmp_path / "out.csv", "--keep-amounts")
    rows = rows_of(tmp_path / "out.csv")
    assert rows[3][3] == "1,234.50"
    assert "השכונה" not in (tmp_path / "out.csv").read_bytes().decode("cp1255")


# ---------------------------------------------------------------------------
# Refusing to do the wrong thing
# ---------------------------------------------------------------------------


def test_it_will_not_write_over_the_original(statement: Path) -> None:
    """The input is somebody's actual statement. There is no undo."""
    with pytest.raises(SystemExit, match="refusing to write over"):
        anonymise.main([str(statement), "-o", str(statement)])


def test_a_pdf_is_refused_with_a_reason(tmp_path: Path) -> None:
    source = tmp_path / "statement.pdf"
    source.write_bytes(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
    with pytest.raises(SystemExit, match="no longer behaves like the original"):
        anonymise.main([str(source), "-o", str(tmp_path / "out.pdf")])


def test_a_missing_file_is_refused(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="is not a file"):
        anonymise.main([str(tmp_path / "nothing.csv"), "-o", str(tmp_path / "out.csv")])


def test_an_email_address_never_survives_even_in_the_junk_rows() -> None:
    """A merchant cell is pseudonymised wholesale, so an address in one goes
    with it. The rows above the header are different: they keep their wording
    on purpose, because templates count and sometimes match them - and that
    is exactly where a statement writes "sent to you at ...". So addresses go
    everywhere, separately."""
    worker = anonymise.Anonymiser()
    above = worker.cell("Sent to you at liliya@example.com", below_header=False)
    below = worker.cell("refund liliya@example.com", below_header=True)

    assert "@example.com" not in above
    assert above.startswith("Sent to you at")
    assert "@example.com" not in below


def test_the_scan_speaks_up_about_what_it_cannot_fix(tmp_path: Path) -> None:
    """The last check before committing, and it errs towards saying
    something. An IBAN whose digits have been zeroed is no longer anybody's
    account, but it is still IBAN-shaped, and a fixture carrying one is worth
    a human glance. The exit code says so rather than the tool declaring
    success."""
    source = tmp_path / "statement.csv"
    source.write_text(
        "bank statement IL620108000000099999999\ndate,description,amount\n03/11/2026,shop,42.90\n",
        encoding="utf-8",
    )
    code = anonymise.main([str(source), "-o", str(tmp_path / "out.csv")])

    assert code == 1
    assert "99999999" not in (tmp_path / "out.csv").read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# The other formats
# ---------------------------------------------------------------------------


def test_an_html_statement_keeps_its_table(tmp_path: Path) -> None:
    source = tmp_path / "transactions.xls"
    source.write_bytes(
        (
            "<html><body><table>"
            "<tr><th>תאריך</th><th>תיאור</th><th>חובה</th></tr>"
            "<tr><td>03/11/2026</td><td>מכולת השכונה</td><td>42.90</td></tr>"
            "</table></body></html>"
        ).encode("cp1255")
    )
    out = tmp_path / "out.xls"
    anonymise.main([str(source), "-o", str(out)])

    text = out.read_bytes().decode("cp1255")
    assert "<table" in text and "</table>" in text
    assert "03/11/2026" in text
    assert "השכונה" not in text


def test_a_workbook_keeps_its_sheet_and_shape(tmp_path: Path) -> None:
    from openpyxl import Workbook, load_workbook

    source = tmp_path / "statement.xlsx"
    book = Workbook()
    sheet = book.active
    sheet.title = "תנועות"
    sheet.append(["תאריך", "תיאור", "חובה"])
    sheet.append(["03/11/2026", "מכולת השכונה", "42.90"])
    sheet.append(["04/11/2026", "מכולת השכונה", "1,234.50"])
    book.save(source)

    out = tmp_path / "out.xlsx"
    anonymise.main([str(source), "-o", str(out)])

    after = load_workbook(out)
    assert after.sheetnames == ["תנועות"]
    data = [[cell.value for cell in row] for row in after.active.iter_rows()]
    assert data[0] == ["תאריך", "תיאור", "חובה"]
    assert data[1][0] == "03/11/2026"
    assert "השכונה" not in str(data)
    assert data[1][1] == data[2][1], "the same shop should stay the same shop"
