"""Reading the HTML table that several Israeli banks call a spreadsheet.

Click "ייצוא לאקסל" on more than one Israeli banking site and what arrives is
`transactions.xls` containing `<html><table>`. Excel opens it, which is why
nobody at the bank considers it a bug, and every tool that trusts the file
name falls over. `sniff.py` decides by content, and this reader handles the
result.

Two decisions worth stating.

**lxml directly, not `pandas.read_html`.** The build plan said pandas, and
pandas is the wrong tool here for one specific reason: it infers types. It
would hand back `42.9` for a cell the file wrote as `42.90`, `NaN` for an
empty cell, and a date for whatever it thinks looks like one - and the whole
design depends on the reader passing the file's own text through untouched so
that the template decides what it means. The dependency stays in the project
for data work; this path does not use it.

**The innermost table wins.** These files wrap the data in layout tables, so
the first `<table>` is often the page frame and the one after it the bank's
logo. The table that holds transactions is the one with no table inside it
and the most rows, which is a rule that survives a redesign of the wrapper.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fintrack.ingest.readers.base import RawRow, ReaderError
from fintrack.ingest.sniff import Sniffed, detect_encoding
from fintrack.ingest.templates import Template

_ROW_TAGS = ("tr",)
_CELL_TAGS = ("td", "th")


def read_html_xls(
    path: Path | str,
    template: Template | None = None,
    *,
    sniffed: Sniffed | None = None,
    max_rows: int | None = None,
) -> list[RawRow]:
    """Every row of the data table, junk rows and all."""
    path = Path(path)
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise ReaderError(f"could not read {path}: {exc}") from exc
    return read_html_bytes(data, template, sniffed=sniffed, max_rows=max_rows, name=path.name)


def read_html_bytes(
    data: bytes,
    template: Template | None = None,
    *,
    sniffed: Sniffed | None = None,
    max_rows: int | None = None,
    name: str = "",
) -> list[RawRow]:
    try:
        from lxml import html as lxml_html
    except ImportError as exc:  # pragma: no cover - lxml is a dependency
        raise ReaderError("lxml is not installed, so HTML tables cannot be read") from exc

    if template is not None and template.encoding:
        text = data.decode(template.encoding, errors="replace")
    elif sniffed is not None and sniffed.encoding is not None:
        text = sniffed.encoding.decode(data)
    else:
        text = detect_encoding(data).decode(data)

    try:
        document = lxml_html.fromstring(text)
    except Exception as exc:
        raise ReaderError(f"{name or 'this file'} is not readable as HTML: {exc}") from exc

    table = _data_table(document)
    if table is None:
        raise ReaderError(
            f"{name or 'this file'} is an HTML page with no table in it, so there is "
            "nothing to import"
        )

    rows: list[RawRow] = []
    for number, element in enumerate(table.iter(*_ROW_TAGS), start=1):
        cells = tuple(_cell_text(cell) for cell in element.iter(*_CELL_TAGS))
        rows.append(RawRow(source_row=number, cells=cells))
        if max_rows is not None and len(rows) >= max_rows:
            break
    return rows


def _data_table(document: Any) -> Any | None:
    """The innermost table with the most rows, or nothing.

    Row numbers are counted within that table, which is what a person sees
    when they open the file in Excel - the layout tables around it are not
    rows to them and should not be rows to us.
    """
    best: Any | None = None
    best_rows = 0
    for table in document.iter("table"):
        if any(True for _ in table.iter("table") if _ is not table):
            continue  # a wrapper, not the data
        count = sum(1 for _ in table.iter(*_ROW_TAGS))
        if count > best_rows:
            best, best_rows = table, count
    return best


def _cell_text(cell: Any) -> str:
    """The cell's text, with the markup inside it flattened.

    Two cases pull in opposite directions and both are real. `<td>SUPER<br/>
    PHARM</td>` is one merchant written across two lines and must not run
    together as `SUPERPHARM`; `<td>1,234<span>.56</span></td>` is one number
    split by styling and must not become `1,234 .56`. So the pieces are
    joined with nothing, and only a line break puts a space in.
    """
    pieces: list[str] = []

    def walk(node: Any) -> None:
        if node.tag in ("br", "p", "div"):
            pieces.append(" ")
        if node.text:
            pieces.append(node.text)
        for child in node:
            walk(child)
        if node is not cell and node.tail:
            pieces.append(node.tail)

    walk(cell)
    return " ".join("".join(pieces).split())
