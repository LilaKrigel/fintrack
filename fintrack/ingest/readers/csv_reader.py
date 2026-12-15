"""Reading delimited text into rows.

The simplest of the readers, and the one every other format is checked
against: the same ledger exported as CSV, XLSX, XLS and HTML must produce the
same `RawRow` list, and this is the copy the others are compared to.

Three things here are not obvious.

**The encoding is decided before a single character is read**, by `sniff.py`,
and the template may override it. A Windows-1255 statement decoded as UTF-8
does not fail; it yields mojibake that parses perfectly and lands Hebrew
nonsense in the ledger. The decision belongs to the step that can tell.

**Row numbers are physical lines, not record numbers.** A quoted cell may
contain a newline, so the fourth record can begin on the sixth line of the
file. `csv.reader.line_num` counts lines, and that is the number a person
sees when they open the file to look at the row we complained about.

**The file name is not evidence.** This module is handed bytes or a path that
`sniff.py` has already decided is delimited text, including the HTML-table
files Israeli banks name `.xls` - those are not this reader's problem, they
are routed elsewhere.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path
from typing import Final

from fintrack.ingest.readers.base import RawRow, ReaderError
from fintrack.ingest.sniff import EncodingGuess, Sniffed, detect_encoding, sniff
from fintrack.ingest.templates import Template

DEFAULT_DELIMITER: Final = ","
_BOM: Final = "﻿"


def read_csv(
    path: Path | str,
    template: Template | None = None,
    *,
    sniffed: Sniffed | None = None,
    max_rows: int | None = None,
) -> list[RawRow]:
    """Every row of a delimited file, junk rows and all.

    Nothing is filtered here. Choosing which rows are transactions needs the
    template, happens in `base.select_data_rows`, and is shared by all the
    readers - but the header and the junk above it are also what template
    *matching* looks at, so they have to survive this far.
    """
    path = Path(path)
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise ReaderError(f"could not read {path}: {exc}") from exc
    if sniffed is None:
        sniffed = sniff(path)
    return read_csv_bytes(data, template, sniffed=sniffed, max_rows=max_rows)


def read_csv_bytes(
    data: bytes,
    template: Template | None = None,
    *,
    sniffed: Sniffed | None = None,
    max_rows: int | None = None,
) -> list[RawRow]:
    """The same, for bytes already in hand."""
    guess = _encoding_for(data, template, sniffed)
    text = guess.decode(data)
    delimiter = _delimiter_for(text, template, sniffed)
    return read_csv_text(text, delimiter=delimiter, max_rows=max_rows)


def read_csv_text(
    text: str, *, delimiter: str = DEFAULT_DELIMITER, max_rows: int | None = None
) -> list[RawRow]:
    """Rows from text that is already decoded.

    `max_rows` stops early. It exists for the mapping wizard, which shows the
    first few rows of a file beside the column map and has no reason to parse
    the other nine thousand.
    """
    if text.startswith(_BOM):
        text = text[len(_BOM) :]

    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    rows: list[RawRow] = []
    line = 0
    try:
        for record in reader:
            rows.append(RawRow(source_row=line + 1, cells=tuple(record)))
            line = reader.line_num
            if max_rows is not None and len(rows) >= max_rows:
                break
    except csv.Error as exc:
        raise ReaderError(f"the file stopped being readable at line {line + 1}: {exc}") from exc
    return rows


# ---------------------------------------------------------------------------
# What the template says, then what the file said, then the default
# ---------------------------------------------------------------------------


def _encoding_for(data: bytes, template: Template | None, sniffed: Sniffed | None) -> EncodingGuess:
    """The template wins, because a user who fixed it once has fixed it.

    A template's encoding is a correction someone made after seeing the
    result; detection is a guess made before. When both exist the correction
    is the better evidence.
    """
    if template is not None and template.encoding:
        return EncodingGuess(template.encoding, 100, f"the {template.id} template says so")
    if sniffed is not None and sniffed.encoding is not None:
        return sniffed.encoding
    return detect_encoding(data)


def _delimiter_for(text: str, template: Template | None, sniffed: Sniffed | None) -> str:
    if template is not None and template.delimiter:
        return template.delimiter
    if sniffed is not None and sniffed.delimiter:
        return sniffed.delimiter
    return DEFAULT_DELIMITER
