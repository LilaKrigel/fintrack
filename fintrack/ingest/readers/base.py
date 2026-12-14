"""The shape every reader produces.

A reader's only job is to turn a file into ordered strings. It does not parse
dates, it does not interpret signs, and it does not know what a transaction
is - that is normalisation's job (`ingest/normalize.py`), and keeping the two
apart is what lets one set of normalisation tests cover CSV, XLSX, XLS, HTML
and PDF alike.

Everything stays a string. A spreadsheet cell holding `31/12/2026` may arrive
as a date object, a float, or text depending on the library and the file, and
converting all three to text here means the date format in the template is
applied to exactly one kind of value rather than three.
"""

from __future__ import annotations

from dataclasses import dataclass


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
