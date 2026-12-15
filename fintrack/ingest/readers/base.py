"""The shape every reader produces, and the row selection they share.

A reader's only job is to turn a file into ordered strings. It does not parse
dates, it does not interpret signs, and it does not know what a transaction
is - that is normalisation's job (`ingest/normalize.py`), and keeping the two
apart is what lets one set of normalisation tests cover CSV, XLSX, XLS, HTML
and PDF alike.

Everything stays a string. A spreadsheet cell holding `31/12/2026` may arrive
as a date object, a float, or text depending on the library and the file, and
converting all three to text here means the date format in the template is
applied to exactly one kind of value rather than three.

Deciding *which* rows are data is also here rather than in each reader. Every
format carries the same junk: branch details above the header, a totals line
at the bottom, blank rows between sections. Four readers solving that four
times would be four chances to solve it differently.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from fintrack.ingest.templates import Template

HEADER_SEARCH_DEPTH: Final = 20
"""How far down to look for the row that names the columns. Statements put
branch details, an account number and a date range above it; twenty rows is
further than any real file needs and still bounded."""

_NUMERIC_CHARACTERS: Final = frozenset("0123456789.,-+()₪$€% /:")


class ReaderError(ValueError):
    """A file could not be turned into rows at all.

    Not the same thing as a row that will not parse. One unreadable row out of
    three hundred is reported by normalisation and the other 299 import; this
    is the case where there is nothing to normalise.
    """


@dataclass(frozen=True, slots=True)
class RawRow:
    """One line of a statement file, before anything has been interpreted.

    `source_row` is the number a person would see if they opened the file:
    1-based, counted in the original file including every junk and header row
    a reader skipped. It exists so that a problem can be reported as "row 47"
    and found.
    """

    source_row: int
    cells: tuple[str, ...]

    def __post_init__(self) -> None:
        if self.source_row < 1:
            raise ValueError(f"source_row is 1-based, got {self.source_row}")
        if not all(isinstance(cell, str) for cell in self.cells):
            raise TypeError("every cell must already be a string")

    def cell(self, index: int | None) -> str:
        """The cell at `index`, stripped, or empty if there is no such cell.

        A missing column is empty rather than an error because statement files
        are ragged: a row with nothing in its last column is often written
        short rather than with a trailing separator. The caller decides
        whether empty is a problem, and it depends on the column.
        """
        if index is None or index < 0 or index >= len(self.cells):
            return ""
        return self.cells[index].strip()

    @property
    def is_blank(self) -> bool:
        """A separator row. Common between sections of a statement."""
        return not any(cell.strip() for cell in self.cells)

    @property
    def width(self) -> int:
        return len(self.cells)

    @property
    def filled(self) -> int:
        """How many cells actually hold something."""
        return sum(1 for cell in self.cells if cell.strip())


def looks_numeric(text: str) -> bool:
    """True for a cell that is a number, a date or an amount, not a word.

    Used only to tell a header row from a data row. It is deliberately crude:
    a header cell is text, a data cell in a statement is overwhelmingly a
    number or a date, and the question here is which of two rows names the
    columns - not what any value means.
    """
    stripped = text.strip()
    if not stripped:
        return False
    return all(ch in _NUMERIC_CHARACTERS for ch in stripped) and any(
        ch.isdigit() for ch in stripped
    )


def find_header(
    rows: Sequence[RawRow], template: Template | None = None, *, depth: int = HEADER_SEARCH_DEPTH
) -> RawRow | None:
    """The row that names the columns, or nothing if no row looks like one.

    With a template that states `header_row`, that is the answer and no
    guessing happens. Without one - which is the case while we are still
    deciding *which* template to use - the best candidate in the first
    `depth` rows wins: the widest row that is not itself made of numbers.

    Widest matters because the junk above a header is narrow: `בנק לאומי`
    alone in A1 is one cell, and the header below it is eight. Not-numeric
    matters because the first data row is exactly as wide as the header and
    would otherwise tie with it.
    """
    if template is not None and template.header_row is not None:
        index = template.header_row
        if 0 <= index < len(rows):
            return rows[index]
        return None

    best: RawRow | None = None
    for row in rows[:depth]:
        if row.is_blank or row.filled < 2:
            continue
        values = [cell for cell in row.cells if cell.strip()]
        if sum(1 for cell in values if looks_numeric(cell)) * 2 > len(values):
            continue  # a data row, not a header
        if best is None or row.filled > best.filled:
            best = row
    return best


def select_data_rows(rows: Sequence[RawRow], template: Template) -> list[RawRow]:
    """The rows that are transactions, in file order.

    Dropped, in this order: everything up to and including the header row;
    `skip_rows` further leading rows and `skip_trailing_rows` trailing ones;
    blank separators; and anything matching the template's `drop_row_markers`,
    which is how a `סה"כ` totals line stays out of the ledger.

    Trailing rows are counted before blanks are removed, because a file ending
    with a totals row and then two empty lines would otherwise lose its last
    two transactions instead.
    """
    start = 0
    if template.header_row is not None:
        start = template.header_row + 1
    start += template.skip_rows

    end = len(rows)
    if template.skip_trailing_rows:
        end = max(start, end - template.skip_trailing_rows)

    return [
        row
        for row in rows[start:end]
        if not row.is_blank and not template.is_dropped_row(row.cells)
    ]
