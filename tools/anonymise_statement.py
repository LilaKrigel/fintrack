"""Turn a real statement into one that can be committed.

    python tools/anonymise_statement.py ~/Downloads/transactions.xls
    python tools/anonymise_statement.py statement.csv -o tests/fixtures/statements/bank.csv

The problem this solves is narrow and important. Making a template for a new
institution means having one of its files, and the only files anyone has are
their own. A fixture has to keep everything about the file that makes a
template work - its encoding, its junk rows, its column order, its date
format, its separators, the exact wording of its headers - while keeping
nothing about the person.

So this rewrites values and touches nothing else:

* **Merchant names** become pseudonyms, consistently. The same shop in rows
  3 and 40 becomes the same pseudonym in rows 3 and 40, because a fixture
  where every row has a unique merchant could not test merchant grouping or
  deduplication.
* **Long digit runs** - account numbers, card numbers, reference numbers -
  become zeros of the same length, so a column that was eight characters
  wide stays eight characters wide. Dates are left alone: they are structure
  here, the thing a template's `date_format` has to match.
* **Amounts** are scaled by a factor fixed by the seed, keeping their sign,
  their decimal places and their thousands separators, so a file that wrote
  `1,234.50` still writes something shaped like `1,234.50`.

What it cannot do is make a file safe to publish by itself. **Read the
result before committing it.** The scan at the end says what it found, and
`tests/unit/test_bank_templates.py` runs the same scan over every committed
fixture - but neither knows what your statement's free-text notes say about
you.

Legacy `.xls` and PDF are refused rather than half-handled: nothing here can
write the first, and rewriting the second would produce a file that no longer
behaves like a PDF statement.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fintrack.ingest.sniff import FileFormat, sniff

MERCHANTS: tuple[str, ...] = (
    "קפה לנדוור",
    "סופר פארם",
    "רמי לוי",
    "שופרסל דיל",
    "פז יעלים",
    "מקדונלדס",
    "קסטרו",
    "ארומה",
    "ויקטורי",
    "דלק מוטורס",
    "זара הום",
    "הום סנטר",
    "BOOKING.COM",
    "AMAZON",
    "GOOGLE PLAY",
    "NETFLIX",
)
BRANCHES: tuple[str, ...] = ("תל אביב", "רחובות", "חיפה", "באר שבע", "ירושלים", "")

_DATE = re.compile(r"^\s*\d{1,4}[/.\-]\d{1,2}[/.\-]\d{2,4}\s*$")
_DATE_INSIDE = re.compile(r"\d{1,4}[/.\-]\d{1,2}[/.\-]\d{2,4}")
_LONG_DIGITS = re.compile(r"\d{6,}")
_CARD = re.compile(r"\b\d{4}[\s\-]\d{4}[\s\-]\d{4}[\s\-]\d{4}\b")
_ACCOUNT = re.compile(r"\b\d{1,6}(?:[-\s]\d{1,6}){1,3}\b")
"""An account number written in groups, like `12-345-678901`. None of the
groups is long enough for the rule above to catch on its own, and together
they are the most identifying thing in the file."""
_AMOUNT = re.compile(r"^\s*[-+(]?\s*[\d,.\u00a0 ]*\d(?:[.,]\d{1,2})?\s*\)?\s*[₪$€£]?\s*$")
_HAS_LETTER = re.compile(r"[^\W\d_]", re.UNICODE)
_EMAIL_ADDRESS = re.compile(r"[^\s@,;]+@[^\s@,;]+\.[a-z]{2,}", re.IGNORECASE)

# The same scan test_bank_templates.py runs over committed fixtures.
_PERSONAL = (
    ("a long run of digits", re.compile(r"\d{9,}")),
    ("an IBAN", re.compile(r"\bIL\d{2}[A-Z0-9]{10,}\b", re.IGNORECASE)),
    ("an email address", re.compile(r"[^\s@]+@[^\s@]+\.[a-z]{2,}", re.IGNORECASE)),
)


class Anonymiser:
    """Deterministic for a given seed, so a fixture can be regenerated."""

    def __init__(self, seed: int = 0, *, keep_amounts: bool = False) -> None:
        self.seed = seed
        self.keep_amounts = keep_amounts
        self._names: dict[str, str] = {}
        self.changed = 0

    # -- the three rules ---------------------------------------------------

    def pseudonym(self, text: str) -> str:
        """The same input always gives the same output, within one run.

        Grouping is part of what a fixture is for: a statement where one shop
        appears eleven times is the file that catches a merchant-matching
        bug, and that only survives if the eleven stay together.
        """
        if text not in self._names:
            digest = hashlib.sha256(f"{self.seed}:{text}".encode()).digest()
            merchant = MERCHANTS[digest[0] % len(MERCHANTS)]
            branch = BRANCHES[digest[1] % len(BRANCHES)]
            self._names[text] = f"{merchant} {branch}".strip()
        return self._names[text]

    def mask_contacts(self, text: str) -> str:
        """Email addresses out, everywhere.

        Everywhere matters. A merchant cell is pseudonymised wholesale, but
        the junk above the header keeps its wording on purpose - templates
        count and sometimes match those rows - and `Sent to you at
        name@example.com` sits in exactly that part of a real statement. An
        address is never structure, so it never stays.
        """
        return _EMAIL_ADDRESS.sub("[email removed]", text)

    def mask_digits(self, text: str) -> str:
        """Account and card numbers out, their shape kept."""
        kept: list[tuple[int, int]] = [m.span() for m in _DATE_INSIDE.finditer(text)]

        def inside_a_date(start: int, end: int) -> bool:
            return any(s <= start and end <= e for s, e in kept)

        def replace(match: re.Match[str]) -> str:
            if inside_a_date(*match.span()):
                return match.group(0)
            return re.sub(r"\d", "0", match.group(0))

        masked = _CARD.sub(replace, text)
        masked = _ACCOUNT.sub(replace, masked)
        return _LONG_DIGITS.sub(replace, masked)

    def scale_amount(self, text: str) -> str:
        """A different number of the same shape.

        The separators, the decimal places, the sign, the brackets some
        exports use for a negative and the currency symbol all stay: they are
        exactly what a template has to be able to read.
        """
        if self.keep_amounts:
            return text
        found = re.search(r"[\d,.\u00a0 ]*\d", text)
        if found is None:
            return text
        core = found.group(0)

        tail = re.search(r"([.,])(\d{1,2})$", core)
        decimal_sep = tail.group(1) if tail else ""
        places = len(tail.group(2)) if tail else 0
        grouping = _grouping_character(core, decimal_sep)

        plain = core
        for character in (grouping, "\u00a0", " "):
            if character:
                plain = plain.replace(character, "")
        if decimal_sep == ",":
            plain = plain.replace(",", ".")
        try:
            value = float(plain)
        except ValueError:
            return text

        factor = 0.5 + hashlib.sha256(f"{self.seed}:amount".encode()).digest()[0] / 255.0
        rendered = f"{round(value * factor, places):,.{places}f}"
        # f-string grouping is always a comma and its decimal always a point;
        # put the file's own characters back, via a placeholder so that
        # swapping the two does not undo itself.
        rendered = rendered.replace(",", "\x00").replace(".", "\x01")
        rendered = rendered.replace("\x00", grouping).replace("\x01", decimal_sep or ".")
        # Only the number changes. The sign, the brackets some exports use
        # for a negative, and the currency symbol are the template's problem
        # and stay exactly as the file wrote them.
        return text.replace(core, rendered, 1)

    # -- one cell ----------------------------------------------------------

    def cell(self, text: str, *, below_header: bool) -> str:
        if not text.strip():
            return text
        if _DATE.match(text):
            return text  # structure, not content

        masked = self.mask_digits(self.mask_contacts(text))
        if masked != text:
            # A reference or account number, now zeros of the same width.
            # Scaling it as if it were an amount would turn `0000000` into
            # `0` and lose the width the template reads it by.
            self.changed += 1
            return masked
        if not below_header:
            # Junk above the header keeps its wording: a template's skip
            # rules are written against it. Only its numbers go.
            return masked

        if _AMOUNT.match(masked) and any(ch.isdigit() for ch in masked):
            scaled = self.scale_amount(masked)
            if scaled != text:
                self.changed += 1
            return scaled
        if _HAS_LETTER.search(masked):
            self.changed += 1
            return self.pseudonym(masked)
        if masked != text:
            self.changed += 1
        return masked


# ---------------------------------------------------------------------------
# One file, in its own format
# ---------------------------------------------------------------------------


def anonymise_csv(data: bytes, encoding: str, delimiter: str, worker: Anonymiser) -> bytes:
    text = data.decode(encoding, errors="replace")
    rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter))
    header_at = _header_index([tuple(r) for r in rows])

    out = io.StringIO(newline="")
    writer = csv.writer(out, delimiter=delimiter, lineterminator="\n")
    for index, row in enumerate(rows):
        if index == header_at:
            writer.writerow(row)
            continue
        writer.writerow([worker.cell(cell, below_header=index > header_at) for cell in row])
    return out.getvalue().encode(encoding, errors="replace")


def anonymise_html(data: bytes, encoding: str, worker: Anonymiser) -> bytes:
    from lxml import html as lxml_html

    document = lxml_html.fromstring(data.decode(encoding, errors="replace"))
    rows = list(document.iter("tr"))
    cells_by_row = [list(row.iter("td", "th")) for row in rows]
    header_at = _header_index([tuple(_text(c) for c in cells) for cells in cells_by_row])

    for index, cells in enumerate(cells_by_row):
        if index == header_at:
            continue
        for cell in cells:
            original = _text(cell)
            if not original.strip():
                continue
            replacement = worker.cell(original, below_header=index > header_at)
            if replacement != original:
                for child in list(cell):
                    cell.remove(child)
                cell.text = replacement
    return lxml_html.tostring(document, encoding=encoding)


def anonymise_xlsx(path: Path, destination: Path, worker: Anonymiser) -> None:
    from openpyxl import load_workbook

    book = load_workbook(path)
    for sheet in book.worksheets:
        grid = [
            tuple("" if cell.value is None else str(cell.value) for cell in row)
            for row in sheet.iter_rows()
        ]
        header_at = _header_index(grid)
        for index, row in enumerate(sheet.iter_rows()):
            if index == header_at:
                continue
            for cell in row:
                if cell.value is None or isinstance(cell.value, bool):
                    continue
                if not isinstance(cell.value, str):
                    continue  # a typed number or date: no name can hide in it
                cell.value = worker.cell(cell.value, below_header=index > header_at)
    book.save(destination)


def _grouping_character(core: str, decimal_sep: str) -> str:
    """Which character the file uses between thousands, if any.

    A comma is only grouping when it is not the decimal point, which is the
    difference between `1,234.50` and `1,50`.
    """
    for candidate in (",", ".", "\u00a0", " "):
        if candidate != decimal_sep and candidate in core:
            return candidate
    return ""


def _text(cell: Any) -> str:
    return " ".join("".join(cell.itertext()).split())


def _header_index(grid: list[tuple[str, ...]]) -> int:
    """Which row names the columns, by the same rule the readers use."""
    from fintrack.ingest.readers.base import RawRow, find_header

    rows = [RawRow(source_row=i + 1, cells=cells) for i, cells in enumerate(grid) if cells]
    found = find_header(rows)
    return found.source_row - 1 if found is not None else -1


# ---------------------------------------------------------------------------
# The command
# ---------------------------------------------------------------------------


def anonymise_file(source: Path, destination: Path, worker: Anonymiser) -> Path:
    sniffed = sniff(source)
    encoding = sniffed.encoding.encoding if sniffed.encoding else "utf-8"

    if sniffed.file_format is FileFormat.CSV:
        delimiter = sniffed.delimiter or ","
        destination.write_bytes(anonymise_csv(source.read_bytes(), encoding, delimiter, worker))
    elif sniffed.file_format is FileFormat.HTML:
        destination.write_bytes(anonymise_html(source.read_bytes(), encoding, worker))
    elif sniffed.file_format is FileFormat.XLSX:
        anonymise_xlsx(source, destination, worker)
    elif sniffed.file_format is FileFormat.XLS:
        raise SystemExit(
            "This is a genuine legacy .xls workbook. Nothing in this project writes that "
            "format, so it cannot be rewritten safely. Open it and save as .xlsx or .csv "
            "first - and check the saved copy still looks like the original export."
        )
    elif sniffed.file_format is FileFormat.PDF:
        raise SystemExit(
            "PDF statements are not anonymised here. Rewriting one produces a file that no "
            "longer behaves like the original, which makes it useless as a fixture. For a "
            "PDF fixture, model one in tests/fixtures/statements/build_pdf_fixtures.py: it "
            "builds a statement out of invented data rather than hiding a real one."
        )
    else:
        raise SystemExit(f"{source.name} is not a statement this tool recognises.")
    return destination


def scan(path: Path) -> list[str]:
    """What is still in the file that should not be committed."""
    data = path.read_bytes()
    text = data.decode("utf-8", errors="replace")
    if path.suffix == ".xlsx":
        import zipfile

        if zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as archive:
                text = " ".join(
                    archive.read(name).decode("utf-8", errors="replace")
                    for name in archive.namelist()
                    if name.endswith(".xml")
                )
    return [what for what, pattern in _PERSONAL if pattern.search(text)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Rewrite a statement's values so the file can be used as a fixture.",
        epilog="Read the result before committing it. This tool does not know what your "
        "statement's free-text columns say about you.",
    )
    parser.add_argument("source", type=Path, help="the statement to anonymise")
    parser.add_argument(
        "-o", "--out", type=Path, help="where to write it (default: alongside, .anon added)"
    )
    parser.add_argument("--seed", type=int, default=0, help="same seed, same pseudonyms")
    parser.add_argument(
        "--keep-amounts",
        action="store_true",
        help="leave the amounts alone, for checking a template's number parsing",
    )
    args = parser.parse_args(argv)

    source: Path = args.source
    if not source.is_file():
        raise SystemExit(f"{source} is not a file")

    destination: Path = args.out or source.with_suffix(f".anon{source.suffix}")
    if destination.resolve() == source.resolve():
        raise SystemExit("refusing to write over the original statement")

    worker = Anonymiser(seed=args.seed, keep_amounts=args.keep_amounts)
    anonymise_file(source, destination, worker)

    print(f"wrote {destination} ({worker.changed} values replaced)")
    remaining = scan(destination)
    if remaining:
        print("\nStill in the file, and worth a look before committing:")
        for item in remaining:
            print(f"  - {item}")
        return 1
    print("nothing in it looks like an account number, an IBAN or an email address")
    print("read it anyway: free-text columns are not something a pattern can judge")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
