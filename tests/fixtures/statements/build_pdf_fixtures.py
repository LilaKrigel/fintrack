"""Builds the PDF statement fixtures beside this file.

    python tests/fixtures/statements/build_pdf_fixtures.py

Separate from `build_fixtures.py` because PDFs are built differently and come
with a condition that file does not have: **run this on a desktop, not under
`QT_QPA_PLATFORM=offscreen`.** The offscreen platform has no font database,
so Qt draws every glyph as a filled outline and the result is a PDF with no
text in it at all - which this project would correctly classify as a scan.
There is a check at the bottom that refuses to write a fixture that came out
that way, because a silently text-free fixture would make the reader's tests
pass while proving nothing.

**Nothing here is a real statement**, and no public source describes any
Israeli bank's PDF layout well enough to copy, so these are modelled: Hebrew
columns running right to left, a title block above the table, a header that
appears on the first page only, a totals line at the end. Every merchant is a
well-known chain, every amount is invented, every reference number is made
up, and no file carries an account number, an ID number or a name.
`test_bank_templates.py` scans the committed fixtures for all three rather
than relying on this paragraph.

Four files, one per thing the reader has to get right:

| file                        | what it is for                            |
|-----------------------------|-------------------------------------------|
| `pdf_unruled_two_pages.pdf` | the common case: no ruling lines, Hebrew  |
|                             | right-to-left columns, page 2 has no      |
|                             | header. Its `.csv` twin holds the same    |
|                             | ledger, and the two must read identically |
| `pdf_ruled_one_page.pdf`    | the other extraction path: a table drawn  |
|                             | with real lines                           |
| `pdf_english_one_page.pdf`  | the control: a left-to-right table, which |
|                             | none of the Hebrew handling may touch     |
| `pdf_scanned.pdf`           | the same statement photographed - a page  |
|                             | image and not one character of text       |
| `pdf_letter_no_table.pdf`   | prose. Text, no table, nothing to import  |

Qt stamps a creation date into every PDF it writes, so rebuilding these files
produces different bytes from the same input. That is why they are committed
rather than generated at test time.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).parent

# ---------------------------------------------------------------------------
# The ledger. One month of invented spending, in logical (reading) order:
# the date column is first, which on a Hebrew page means rightmost.
# ---------------------------------------------------------------------------

HEADER = ("תאריך", "תיאור", "אסמכתא", "חובה", "זכות", "יתרה")

SPENDING = (
    ("01/11/2026", "רמי לוי שיווק השקמה", "4417", "212.40"),
    ("02/11/2026", "קפה לנדוור תל אביב", "4418", "14.00"),
    ("03/11/2026", "פז יעלים 442", "4419", "310.55"),
    ("04/11/2026", "סופר פארם רחובות", "4420", "42.90"),
    ("05/11/2026", "חברת החשמל", "4421", "389.00"),
    ("06/11/2026", "ארומה אספרסו בר", "4422", "23.50"),
    ("09/11/2026", "מכולת השכונה", "4423", "88.25"),
    ("11/11/2026", "עיריית רחובות", "4424", "640.00"),
    ("13/11/2026", "שופרסל דיל", "4425", "317.80"),
    ("16/11/2026", "דלק מוטורס", "4426", "298.10"),
    ("19/11/2026", "בית מרקחת כללית", "4427", "61.40"),
    ("23/11/2026", "קפה לנדוור תל אביב", "4428", "14.00"),
    ("26/11/2026", "רמי לוי שיווק השקמה", "4429", "154.95"),
)

INCOME = ("08/11/2026", "משכורת", "4499", "12500.00")

OPENING_BALANCE = 20000.00


def ledger() -> list[tuple[str, ...]]:
    """Every data row, six cells each, in logical column order."""
    rows: list[tuple[str, ...]] = []
    balance = OPENING_BALANCE
    for day, merchant, reference, amount in SPENDING:
        if day > INCOME[0] and not any(row[1] == INCOME[1] for row in rows):
            balance += float(INCOME[3])
            rows.append((INCOME[0], INCOME[1], INCOME[2], "", INCOME[3], f"{balance:.2f}"))
        balance -= float(amount)
        rows.append((day, merchant, reference, amount, "", f"{balance:.2f}"))
    return rows


def totals_row(rows: list[tuple[str, ...]]) -> tuple[str, ...]:
    debit = sum(float(row[3]) for row in rows if row[3])
    credit = sum(float(row[4]) for row in rows if row[4])
    return ('סה"כ', "", "", f"{debit:.2f}", f"{credit:.2f}", "")


# ---------------------------------------------------------------------------
# Page layout. Boxes are given left to right, which for a Hebrew statement is
# the reverse of the reading order above - the date sits at the right edge.
# The ten points between boxes are the gaps the reader finds its columns in.
# ---------------------------------------------------------------------------

# (logical column, x, width)
COLUMNS: tuple[tuple[int, int, int], ...] = (
    (5, 40, 85),  # יתרה
    (4, 135, 60),  # זכות
    (3, 205, 60),  # חובה
    (2, 275, 55),  # אסמכתא
    (1, 340, 150),  # תיאור
    (0, 500, 55),  # תאריך
)

PAGE_WIDTH = 595  # A4 at 72 dpi
TOP = 50
LINE = 19
ROWS_ON_FIRST_PAGE = 8


def _painter(path: Path) -> tuple[Any, Any]:
    from PySide6.QtCore import QMarginsF
    from PySide6.QtGui import QPageSize, QPainter, QPdfWriter

    writer = QPdfWriter(str(path))
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    writer.setResolution(72)
    writer.setPageMargins(QMarginsF(0, 0, 0, 0))
    return writer, QPainter(writer)


def _draw_row(painter: Any, cells: tuple[str, ...], y: int, *, bold: bool = False) -> None:
    from PySide6.QtCore import QRectF, Qt

    font = painter.font()
    font.setBold(bold)
    painter.setFont(font)
    for logical, x, width in COLUMNS:
        text = cells[logical]
        if not text:
            continue
        painter.drawText(
            QRectF(x, y, width, LINE),
            int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
            text,
        )


def _draw_title(painter: Any, y: int, lines: tuple[str, ...]) -> int:
    """The block above the table, right-aligned as a Hebrew page has it.

    It is wide enough to cross one of the gaps between columns, which is the
    point of it: a reader that decides where the columns are by looking for
    empty vertical strips has to survive a line that runs across them.
    """
    from PySide6.QtCore import QRectF, Qt

    for line in lines:
        painter.drawText(
            QRectF(300, y, 255, LINE),
            int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
            line,
        )
        y += LINE
    return y


TITLE = (
    "בנק לאומי לישראל",
    "פירוט תנועות בחשבון עובר ושב",
    "מתאריך 01/11/2026 עד תאריך 30/11/2026",
)


def build_unruled_two_pages() -> Path:
    """No ruling lines, Hebrew columns, and a second page with no header."""
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QFont

    path = HERE / "pdf_unruled_two_pages.pdf"
    writer, painter = _painter(path)
    painter.setFont(QFont("Arial", 9))

    rows = ledger()
    y = _draw_title(painter, TOP, TITLE) + LINE
    _draw_row(painter, HEADER, y, bold=True)
    y += LINE + 4

    for cells in rows[:ROWS_ON_FIRST_PAGE]:
        _draw_row(painter, cells, y)
        y += LINE
    painter.drawText(
        QRectF(40, 780, 515, LINE),
        int(Qt.AlignmentFlag.AlignHCenter),
        "עמוד 1 מתוך 2",
    )

    writer.newPage()
    y = TOP
    for cells in rows[ROWS_ON_FIRST_PAGE:]:
        _draw_row(painter, cells, y)
        y += LINE
    _draw_row(painter, totals_row(rows), y + 4, bold=True)
    painter.drawText(
        QRectF(40, 780, 515, LINE),
        int(Qt.AlignmentFlag.AlignHCenter),
        "עמוד 2 מתוך 2",
    )

    painter.end()
    return path


def build_unruled_csv() -> Path:
    """The same ledger as a CSV, which is what the PDF is checked against."""
    import csv

    path = HERE / "pdf_unruled_two_pages.csv"
    rows = ledger()
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        for line in TITLE:
            writer.writerow([line])
        writer.writerow(HEADER)
        writer.writerows(rows)
        writer.writerow(totals_row(rows))
    return path


def build_ruled_one_page() -> Path:
    """The other extraction path: a table drawn with real lines."""
    from PySide6.QtGui import QFont

    path = HERE / "pdf_ruled_one_page.pdf"
    _writer, painter = _painter(path)
    painter.setFont(QFont("Arial", 9))

    rows = ledger()[:6]
    y = _draw_title(painter, TOP, TITLE) + LINE

    top = y
    _draw_row(painter, HEADER, y, bold=True)
    y += LINE
    for cells in rows:
        _draw_row(painter, cells, y)
        y += LINE

    # Two short separators in the title bar, of the kind a statement puts
    # between a logo and a date range. They are vertical rules that are not
    # column edges, and a reader that counted every vertical stroke would
    # split the description column in two because of them.
    painter.drawLine(320, TOP + 4, 320, TOP + 16)
    painter.drawLine(460, TOP + 4, 460, TOP + 16)

    left, right = 36, 559
    for index in range(len(rows) + 2):
        line_y = top + index * LINE
        painter.drawLine(left, line_y, right, line_y)
    painter.drawLine(left, top, left, y)
    painter.drawLine(right, top, right, y)
    for _, x, width in COLUMNS[:-1]:
        edge = x + width + 5
        painter.drawLine(edge, top, edge, y)

    painter.end()
    return path


def build_letter_no_table() -> Path:
    """Prose. Text on the page, no table, nothing to import."""
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QFont

    path = HERE / "pdf_letter_no_table.pdf"
    _writer, painter = _painter(path)
    painter.setFont(QFont("Arial", 11))

    paragraphs = (
        "בנק לאומי לישראל",
        "",
        "לקוח יקר,",
        "",
        "ברצוננו להודיעך כי החל מחודש ינואר 2027 יעודכנו תנאי ניהול החשבון.",
        "פירוט מלא של השינויים מופיע באתר הבנק ובסניפך.",
        "",
        "בכבוד רב,",
        "מחלקת שירות לקוחות",
    )
    y = TOP
    for line in paragraphs:
        if line:
            painter.drawText(
                QRectF(40, y, 515, 22),
                int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                line,
            )
        y += 22
    painter.end()
    return path


ENGLISH_HEADER = ("Date", "Description", "Amount", "Balance")

ENGLISH_ROWS = (
    ("01/11/2026", "COFFEE SHOP TEL AVIV", "14.00", "19986.00"),
    ("02/11/2026", "GROCERY MARKET", "212.40", "19773.60"),
    ("04/11/2026", "PHARMACY BRANCH 12", "42.90", "19730.70"),
    ("07/11/2026", "FUEL STATION 442", "310.55", "19420.15"),
    ("12/11/2026", "ELECTRIC COMPANY", "389.00", "19031.15"),
)

# Left to right, left-aligned: the mirror image of the Hebrew layout above.
ENGLISH_COLUMNS: tuple[tuple[int, int, int], ...] = (
    (0, 40, 80),
    (1, 140, 220),
    (2, 380, 70),
    (3, 470, 85),
)


def build_english_one_page() -> Path:
    """The control. A left-to-right table that must come back untouched.

    Everything this reader does to a Hebrew page - reversing the letters in a
    cell, reversing the order of the columns - would wreck this file, so it
    is here to prove that none of it happens when the script is latin.
    """
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QFont

    path = HERE / "pdf_english_one_page.pdf"
    _writer, painter = _painter(path)
    painter.setFont(QFont("Arial", 9))

    y = TOP
    for line in ("CARD STATEMENT", "01 November 2026 - 30 November 2026"):
        painter.drawText(
            QRectF(40, y, 300, LINE),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            line,
        )
        y += LINE
    y += LINE

    for cells in (ENGLISH_HEADER, *ENGLISH_ROWS):
        for logical, x, width in ENGLISH_COLUMNS:
            painter.drawText(
                QRectF(x, y, width, LINE),
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                cells[logical],
            )
        y += LINE

    painter.end()
    return path


def build_scanned(source: Path) -> Path:
    """The same statement photographed: page images, not one character.

    Built by rendering the digital fixture, so the scan and the statement it
    is a scan of say the same thing. A person can read it; the import cannot,
    and saying so clearly is the whole job.
    """
    import pdfplumber

    path = HERE / "pdf_scanned.pdf"
    images = []
    with pdfplumber.open(source) as pdf:
        for page in pdf.pages:
            images.append(page.to_image(resolution=100).original.convert("RGB"))
    images[0].save(path, "PDF", save_all=True, append_images=images[1:], resolution=100.0)
    return path


# ---------------------------------------------------------------------------


def _text_characters(path: Path) -> int:
    import pdfplumber

    with pdfplumber.open(path) as pdf:
        return sum(len(page.chars) for page in pdf.pages)


def main() -> int:
    from PySide6.QtGui import QGuiApplication

    QGuiApplication(sys.argv)

    digital = [
        build_unruled_two_pages(),
        build_ruled_one_page(),
        build_english_one_page(),
        build_letter_no_table(),
    ]
    built = [*digital, build_unruled_csv(), build_scanned(digital[0])]

    failed = False
    for path in digital:
        characters = _text_characters(path)
        if characters == 0:
            print(f"{path.name}: NO TEXT - see the module docstring; is this headless?")
            failed = True
    for path in built:
        print(f"{path.name:28} {path.stat().st_size:>8} bytes")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
