"""Reading the statement PDF, which is the hardest format in the project.

A PDF does not contain a table. It contains glyphs with coordinates, and the
table is something a human eye assembles from them. Everything here is that
assembly, done explicitly so that each decision can be argued with.

**Rows are lines of text, columns come from the page, cells come from both.**
A row is a group of words sharing a baseline. A column is either a ruling
line the file actually draws, or - far more often - a vertical strip of white
space that no row crosses. Both are measured across the whole document rather
than per page, which is what lets a statement whose header appears only on
page one keep its columns on page two.

**`pdfplumber.extract_table` is not used**, although the build plan named it
and it is a good tool. On the unruled fixture it returns five columns on the
page without a header and six on the page with one, because its text strategy
derives columns from the word gaps of each page separately; and it splits a
merchant whose name contains a space across two columns. Neither is a defect
in pdfplumber - it has no way to know that two pages are one table. pdfplumber
is still what reads the file: its words, characters, images and edges are the
input to everything below.

**Hebrew comes out backwards, and that is not a bug either.** pdfplumber
orders characters by position, so a right-to-left run arrives in visual order:
`תאריך` is extracted as `ךיראת`. The fix is not a guess, because the input is
always visual: glyph positions have no reading order, so any extractor that
sorts by coordinate produces the same thing for a file stored in logical order
as for one stored in visual order. `to_logical` below reverses it back, and
leaves text with no right-to-left characters in it untouched.

The same argument applies one level up. On a Hebrew statement the date column
is the rightmost one, so a left-to-right reading of the columns would hand
normalisation its columns in the opposite order to the same bank's CSV. When
the table is predominantly Hebrew the columns are emitted right to left, and a
test holds the PDF and the CSV of one ledger to the identical rows.

**What this reader will not do is OCR.** A scanned statement is detected and
refused with an error that says what to do instead. Guessing at the numbers in
a photograph of a bank statement is not a feature anyone should want.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from typing import Any, Final

from fintrack.ingest.readers.base import RawRow, ReaderError
from fintrack.ingest.templates import Template

LINE_TOLERANCE: Final = 3.0
"""How far apart two words' tops may be and still be the same row, in points.
Generous enough for a font rendered a shade higher in one cell, far short of
the ~19pt between rows of a statement."""

MINIMUM_CORRIDOR: Final = 5.0
"""How wide a strip of white space must be to count as a gap between columns,
in points. A space between two words of the same cell is around 2.5pt at the
sizes statements use; the gap between two columns is rarely under 8pt. The
constant lives between them, and it is the one number here most likely to
need changing for a real file."""

MINIMUM_RULINGS: Final = 2
"""How many internal vertical rules a page must draw before they are believed
to be a table rather than a border or a decoration."""

RULING_HEIGHT: Final = 20.0
"""How tall a vertical rule must be to be a column edge, in points - taller
than a row, so that a box drawn around one cell is not mistaken for one."""

MINIMUM_CHARACTERS: Final = 40
"""Fewer characters than this in a whole document and there is no text in it
worth the name. A scan often carries a few: a page number stamped by the
scanner, or a watermark."""

MINIMUM_COLUMNS: Final = 2
MINIMUM_ROWS: Final = 2
"""Below either of these there is no table. One column is prose; one row is a
heading."""

_RTL = re.compile("[\u0590-\u05ff\u0600-\u06ff\u0700-\u074f\ufb1d-\ufdff\ufe70-\ufefc]")
"""Hebrew, Arabic, Syriac and their presentation forms."""

_LTR_RUN = re.compile("[A-Za-z0-9]+(?:[.,:/'\u2019-][A-Za-z0-9]+)*")
"""A latin or numeric run, including the punctuation inside a date, a decimal
number or a hyphenated word - the part of a right-to-left line that is itself
written left to right and must not be reversed with the rest of it."""


class ScannedPdfError(ReaderError):
    """The file is a photograph of a statement, not a statement.

    Its own class because it is the one reader failure with an obvious
    remedy, and the interface should be able to offer it rather than printing
    a sentence about file formats.
    """


def to_logical(text: str) -> str:
    """Text recovered from glyph positions, put back into reading order.

    Only correct for text that came out of a PDF, and only because of how it
    came out: characters sorted by coordinate are in visual order, left to
    right, whatever order the file stored them in. Reversing the whole string
    restores a right-to-left run, and reversing each latin or numeric run back
    again restores the parts of it that were never right-to-left - which is
    how `קפה 14.00 USD` survives instead of becoming `קפה 00.41 DSU`.

    Text with no right-to-left character in it is returned unchanged, which
    makes this safe to call on every cell of every PDF.
    """
    if not _RTL.search(text):
        return text
    reversed_text = text[::-1]
    return _LTR_RUN.sub(lambda match: match.group()[::-1], reversed_text)


def is_right_to_left(cells: Iterable[str]) -> bool:
    """Is this table written in a right-to-left script?

    Decided by counting letters rather than by looking at the first one: a
    Hebrew statement is full of latin-scripted merchants (`AMAZON`, `PAYPAL`)
    and every one of its amounts is in digits. The question is which script
    the *table* is in, and the majority of its letters answers it.
    """
    rtl = 0
    ltr = 0
    for cell in cells:
        for character in cell:
            if _RTL.match(character):
                rtl += 1
            elif character.isalpha():
                ltr += 1
    return rtl > ltr


@dataclass(frozen=True, slots=True)
class _Word:
    """One run of characters pdfplumber found, and where it sits."""

    x0: float
    x1: float
    top: float
    text: str

    @property
    def middle(self) -> float:
        return (self.x0 + self.x1) / 2


def read_pdf(
    path: Path | str,
    template: Template | None = None,
    *,
    sniffed: Any = None,
    max_rows: int | None = None,
    right_to_left: bool | None = None,
) -> list[RawRow]:
    """Every line of the document, split into the columns the pages show.

    `right_to_left` overrides the script majority, for the Hebrew statement
    whose columns happen to run left to right. Nothing passes it yet; it is
    here so that the day a real file needs it, the answer is a flag and not a
    rewrite.
    """
    try:
        import pdfplumber
    except ImportError as exc:  # pragma: no cover - pdfplumber is a dependency
        raise ReaderError("pdfplumber is not installed, so PDFs cannot be read") from exc

    path = Path(path)
    try:
        document = pdfplumber.open(path)
    except Exception as exc:
        raise ReaderError(f"{path.name} could not be opened as a PDF: {exc}") from exc

    try:
        pages = list(document.pages)
        _refuse_a_scan(pages, path.name)
        lines = _lines(pages)
        boundaries = _column_boundaries(pages, lines)
        if len(boundaries) + 1 < MINIMUM_COLUMNS:
            raise ReaderError(
                f"{path.name} has text in it but nothing laid out in columns, so "
                "there is no table to import. A statement saved as a letter or a "
                "summary page reads like this."
            )
        rows = _rows(lines, boundaries, right_to_left=right_to_left)
        if len(rows) < MINIMUM_ROWS:
            raise ReaderError(f"{path.name} has only {len(rows)} line(s) of text in it")
        return rows[:max_rows] if max_rows is not None else rows
    finally:
        document.close()


def _refuse_a_scan(pages: Sequence[Any], name: str) -> None:
    """Stop before extracting nothing from a photograph.

    The alternative - returning no rows - is the failure this is here to
    prevent: an import that reports success and adds nothing, for a file the
    person can read perfectly well on their screen.
    """
    characters = sum(len(page.chars) for page in pages)
    if characters >= MINIMUM_CHARACTERS:
        return
    if any(page.images for page in pages):
        raise ScannedPdfError(
            f"{name} is a scan: its {len(pages)} page(s) are images with no text "
            "in them. FinTrack does not read text out of pictures, because a "
            "misread digit in a bank statement is worse than no import at all. "
            "Every Israeli bank offers the same statement as CSV or Excel from "
            "the page you downloaded this from - use that instead."
        )
    raise ReaderError(f"{name} has no text in it at all, and no image either")


def _lines(pages: Sequence[Any]) -> list[list[_Word]]:
    """Words grouped into the rows a person sees, in document order."""
    lines: list[list[_Word]] = []
    for page in pages:
        words = [
            _Word(float(w["x0"]), float(w["x1"]), float(w["top"]), str(w["text"]))
            for w in page.extract_words()
        ]
        words.sort(key=lambda word: (word.top, word.x0))
        current: list[_Word] = []
        top = 0.0
        for word in words:
            if current and word.top - top > LINE_TOLERANCE:
                lines.append(current)
                current = []
            if not current:
                top = word.top
            current.append(word)
        if current:
            lines.append(current)
    return lines


def _column_boundaries(pages: Sequence[Any], lines: Sequence[Sequence[_Word]]) -> list[float]:
    """Where one column ends and the next begins, in page coordinates.

    Rulings first, because a file that draws its own column edges has already
    answered the question and no amount of inference beats being told. White
    space otherwise, which is the common case.
    """
    ruled = _boundaries_from_rulings(pages)
    if len(ruled) >= MINIMUM_RULINGS:
        return ruled
    return _boundaries_from_corridors(lines)


def _boundaries_from_rulings(pages: Sequence[Any]) -> list[float]:
    """The x of every tall vertical rule, deduplicated across pages."""
    positions: list[float] = []
    for page in pages:
        for edge in page.edges:
            if edge.get("orientation") != "v":
                continue
            if float(edge["bottom"]) - float(edge["top"]) < RULING_HEIGHT:
                continue
            positions.append(round(float(edge["x0"]), 1))
    if not positions:
        return []
    unique = _cluster(positions, tolerance=2.0)
    # The outermost two are the table's border, not a boundary between
    # columns. Everything between them splits one column from the next.
    return unique[1:-1] if len(unique) > 2 else []


def _boundaries_from_corridors(lines: Sequence[Sequence[_Word]]) -> list[float]:
    """The middle of every vertical strip of white space the rows agree on.

    Two decisions make this work on a real page.

    **Only the rows that look like each other get a vote.** A statement's
    title block and its page footer run clean across the columns, and letting
    them speak would merge two columns into one. The rows of a table are the
    most common shape on the page, so the most common cell count wins and the
    rest are fitted into the columns those rows define.

    **A corridor has a minimum width.** Every row has small gaps inside its
    own cells, between the words of a merchant's name, and a strip that is
    free in every row by coincidence is otherwise indistinguishable from the
    gap between two columns.
    """
    table_lines = _table_shaped(lines)
    if not table_lines:
        return []

    left = min(word.x0 for line in table_lines for word in line)
    right = max(word.x1 for line in table_lines for word in line)
    if right - left < MINIMUM_CORRIDOR:
        return []

    occupied = [False] * (int(right - left) + 1)
    for line in table_lines:
        for word in line:
            start = max(0, int(word.x0 - left))
            end = min(len(occupied) - 1, int(word.x1 - left + 0.5))
            for index in range(start, end + 1):
                occupied[index] = True

    boundaries: list[float] = []
    run = 0
    for index, taken in enumerate([*occupied, True]):
        if not taken:
            run += 1
            continue
        if run >= MINIMUM_CORRIDOR:
            boundaries.append(left + index - run / 2)
        run = 0
    return boundaries


def _table_shaped(lines: Sequence[Sequence[_Word]]) -> list[Sequence[_Word]]:
    """The rows whose shape is the most common one on the page.

    Shape means how many cells a row has, where a cell is a group of words
    with no corridor-sized gap inside it. Counting cells rather than words is
    what keeps a two-word merchant from making its row look different from a
    one-word merchant's.
    """
    shapes: dict[int, list[Sequence[_Word]]] = {}
    for line in lines:
        cells = _provisional_cells(line)
        if cells < MINIMUM_COLUMNS:
            continue
        shapes.setdefault(cells, []).append(line)
    if not shapes:
        return []
    # Most lines wins; a tie goes to the wider shape, which is the one more
    # likely to be a table row and less likely to be a heading.
    best = max(shapes, key=lambda cells: (len(shapes[cells]), cells))
    return shapes[best]


def _provisional_cells(line: Sequence[_Word]) -> int:
    """How many cells this row would have, judged on its own."""
    words = sorted(line, key=lambda word: word.x0)
    cells = 1
    for previous, word in pairwise(words):
        if word.x0 - previous.x1 >= MINIMUM_CORRIDOR:
            cells += 1
    return cells


def _cluster(values: Sequence[float], *, tolerance: float) -> list[float]:
    """Sorted values, with anything within `tolerance` merged into its mean."""
    clusters: list[list[float]] = []
    for value in sorted(values):
        if clusters and value - clusters[-1][-1] <= tolerance:
            clusters[-1].append(value)
        else:
            clusters.append([value])
    return [sum(group) / len(group) for group in clusters]


def _rows(
    lines: Sequence[Sequence[_Word]],
    boundaries: Sequence[float],
    *,
    right_to_left: bool | None,
) -> list[RawRow]:
    """Each line of text as cells, one per column, in reading order."""
    table = [_cells(line, boundaries) for line in lines]
    rtl = (
        right_to_left
        if right_to_left is not None
        else is_right_to_left(cell for row in table for cell in row)
    )
    rows: list[RawRow] = []
    for number, cells in enumerate(table, start=1):
        ordered = tuple(reversed(cells)) if rtl else tuple(cells)
        rows.append(RawRow(source_row=number, cells=tuple(to_logical(c) for c in ordered)))
    return rows


def _cells(line: Sequence[_Word], boundaries: Sequence[float]) -> list[str]:
    """One line's words, dropped into the column each one sits in.

    Two words in the same column are joined with a space in page order, which
    for a right-to-left line is the reverse of reading order - `to_logical`
    puts both the words and their letters back afterwards, in one pass over
    the finished cell.
    """
    columns: list[list[str]] = [[] for _ in range(len(boundaries) + 1)]
    for word in sorted(line, key=lambda word: word.x0):
        index = sum(1 for boundary in boundaries if word.middle > boundary)
        columns[index].append(word.text)
    return [" ".join(parts) for parts in columns]


__all__ = [
    "ScannedPdfError",
    "is_right_to_left",
    "read_pdf",
    "to_logical",
]
