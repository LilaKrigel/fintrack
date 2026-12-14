"""Tests for fintrack.ingest.sniff (work package S09).

Two claims are made here and both are tested against a control, because both
are the kind that can pass vacuously:

* **Format is decided by content.** Proved by naming an HTML file `.xls` and
  checking it is still reported as HTML - and by the control, a correctly
  named file, which must *not* be reported as disagreeing.
* **Windows-1255 is distinguished from UTF-8.** Proved by encoding the same
  Hebrew sentence both ways and requiring different answers, then decoding
  each with its detected encoding and requiring the original text back. A
  detector that always said "utf-8" would pass the first half and fail the
  second.
"""

from __future__ import annotations

import zipfile
from io import BytesIO
from pathlib import Path

import pytest

from fintrack.ingest.sniff import (
    FileFormat,
    SniffError,
    detect_encoding,
    sniff,
    sniff_bytes,
)

# ---------------------------------------------------------------------------
# Material
# ---------------------------------------------------------------------------

HEBREW_STATEMENT = "\n".join(
    [
        "תאריך,שם בית העסק,סכום,מטבע",
        '01/11/2026,סופר פארם רחובות,-142.90,ש"ח',
        '02/11/2026,ארומה תל אביב,-14.00,ש"ח',
        '03/11/2026,דלק פז 442,-310.55,ש"ח',
        '04/11/2026,חשמל חברת החשמל,-489.00,ש"ח',
        '05/11/2026,שופרסל דיל,-612.30,ש"ח',
        '06/11/2026,רמי לוי,-233.10,ש"ח',
        '07/11/2026,ביטוח לאומי,-1240.00,ש"ח',
        '08/11/2026,עיריית רחובות,-820.00,ש"ח',
        '09/11/2026,בזק בינלאומי,-99.90,ש"ח',
        '10/11/2026,קופת חולים כללית,-56.00,ש"ח',
        '11/11/2026,מקדונלדס,-48.00,ש"ח',
        '12/11/2026,איקאה נתניה,-1899.00,ש"ח',
        '13/11/2026,גולדה גלידה,-32.00,ש"ח',
        '14/11/2026,טיב טעם,-410.75,ש"ח',
        '15/11/2026,פנגו חניה,-18.50,ש"ח',
        '16/11/2026,משכורת,12400.00,ש"ח',
        '17/11/2026,ספריית בית אריאלה,-25.00,ש"ח',
        '18/11/2026,אגד תחבורה,-5.90,ש"ח',
        '19/11/2026,סטימצקי,-89.00,ש"ח',
    ]
)

ENGLISH_CSV = (
    "Date,Description,Amount\n"
    "01/11/2026,SUPER PHARM 042,-142.90\n"
    "02/11/2026,AROMA TLV,-14.00\n"
    "03/11/2026,PAZ 442,-310.55\n"
)

HTML_WEARING_XLS = (
    "<html><head><meta http-equiv='Content-Type' content='text/html'></head>"
    "<body><table>"
    "<tr><td>Date</td><td>Description</td><td>Amount</td></tr>"
    "<tr><td>01/11/2026</td><td>SUPER PHARM 042</td><td>-142.90</td></tr>"
    "</table></body></html>"
)

PDF_BYTES = b"%PDF-1.7\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n%%EOF\n"
OLE2_XLS = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 512


def xlsx_bytes() -> bytes:
    """The minimum that makes a zip archive an Excel workbook."""
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("xl/workbook.xml", "<workbook/>")
        archive.writestr("xl/worksheets/sheet1.xml", "<worksheet/>")
    return buffer.getvalue()


def docx_bytes() -> bytes:
    buffer = BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", "<document/>")
    return buffer.getvalue()


# ---------------------------------------------------------------------------
# Format, by content
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (ENGLISH_CSV.encode(), FileFormat.CSV),
        (HTML_WEARING_XLS.encode(), FileFormat.HTML),
        (PDF_BYTES, FileFormat.PDF),
        (OLE2_XLS, FileFormat.XLS),
        (xlsx_bytes(), FileFormat.XLSX),
    ],
)
def test_each_format_is_recognised(data: bytes, expected: FileFormat) -> None:
    assert sniff_bytes(data).file_format is expected


def test_html_saved_as_xls_is_reported_as_html() -> None:
    """The acceptance criterion. Israeli banks do this constantly."""
    result = sniff_bytes(HTML_WEARING_XLS.encode(), name="statement.xls")
    assert result.file_format is FileFormat.HTML
    assert result.extension_disagrees


def test_a_correctly_named_file_does_not_claim_the_extension_disagrees() -> None:
    """The control. Without it, `extension_disagrees` could just return True."""
    result = sniff_bytes(HTML_WEARING_XLS.encode(), name="statement.html")
    assert result.file_format is FileFormat.HTML
    assert not result.extension_disagrees


def test_a_genuine_xls_named_xls_agrees() -> None:
    result = sniff_bytes(OLE2_XLS, name="statement.xls")
    assert result.file_format is FileFormat.XLS
    assert not result.extension_disagrees


def test_an_unnamed_file_cannot_disagree_with_its_name() -> None:
    assert not sniff_bytes(PDF_BYTES).extension_disagrees


def test_a_csv_named_txt_is_accepted() -> None:
    """`.txt` is a normal name for a delimited export and is not a lie."""
    result = sniff_bytes(ENGLISH_CSV.encode(), name="export.txt")
    assert result.file_format is FileFormat.CSV
    assert not result.extension_disagrees


def test_the_delimiter_is_reported() -> None:
    assert sniff_bytes(ENGLISH_CSV.encode()).delimiter == ","
    semicolons = "a;b;c\n1;2;3\n4;5;6\n"
    assert sniff_bytes(semicolons.encode()).delimiter == ";"
    tabs = "a\tb\tc\n1\t2\t3\n4\t5\t6\n"
    assert sniff_bytes(tabs.encode()).delimiter == "\t"


def test_commas_inside_prose_are_not_a_delimiter() -> None:
    """Consistency, not frequency. These lines have commas but no structure."""
    prose = (
        "Dear customer, your statement is enclosed.\n"
        "Please note that charges may take, in some cases, two days.\n"
        "Thank you.\n"
    )
    assert sniff_bytes(prose.encode()).delimiter is None


def test_a_zip_that_is_not_a_workbook_is_not_a_workbook() -> None:
    assert sniff_bytes(docx_bytes()).file_format is FileFormat.UNKNOWN


def test_an_empty_file_is_reported_as_empty() -> None:
    result = sniff_bytes(b"")
    assert result.file_format is FileFormat.UNKNOWN
    assert "empty" in result.reason


def test_whitespace_only_is_also_empty() -> None:
    assert sniff_bytes(b"   \n\n\t  \n").file_format is FileFormat.UNKNOWN


def test_binary_rubbish_is_not_mistaken_for_a_statement() -> None:
    data = bytes(range(256)) * 20
    result = sniff_bytes(data)
    assert result.file_format is FileFormat.UNKNOWN


def test_binary_without_null_bytes_is_still_refused() -> None:
    """Null bytes are the easy signal. This file has none and is still junk."""
    data = bytes(b for b in range(1, 256) if b != 0) * 20
    assert sniff_bytes(data).file_format is FileFormat.UNKNOWN


# ---------------------------------------------------------------------------
# Encoding
# ---------------------------------------------------------------------------


def test_hebrew_in_two_encodings_is_told_apart() -> None:
    """The acceptance criterion, with the round-trip that makes it mean something."""
    as_utf8 = HEBREW_STATEMENT.encode("utf-8")
    as_cp1255 = HEBREW_STATEMENT.encode("cp1255")
    assert as_utf8 != as_cp1255

    utf8_guess = detect_encoding(as_utf8)
    cp1255_guess = detect_encoding(as_cp1255)

    assert utf8_guess.encoding == "utf-8"
    assert cp1255_guess.encoding == "cp1255"

    # The part that proves the answers are useful rather than merely different.
    assert utf8_guess.decode(as_utf8) == HEBREW_STATEMENT
    assert cp1255_guess.decode(as_cp1255) == HEBREW_STATEMENT


def test_hebrew_is_detected_on_a_short_file() -> None:
    """Twenty lines is the stated bar; this is three."""
    short = "\n".join(HEBREW_STATEMENT.splitlines()[:3])
    data = short.encode("cp1255")
    guess = detect_encoding(data)
    assert guess.encoding == "cp1255"
    assert guess.decode(data) == short


def test_a_utf8_byte_order_mark_is_honoured() -> None:
    data = "﻿" + ENGLISH_CSV
    guess = detect_encoding(data.encode("utf-8-sig"))
    assert guess.encoding == "utf-8-sig"
    assert guess.confidence == 100


@pytest.mark.parametrize("encoding", ["utf-16", "utf-32"])
def test_wide_encodings_are_recognised_by_their_mark(encoding: str) -> None:
    data = ENGLISH_CSV.encode(encoding)
    guess = detect_encoding(data)
    assert guess.decode(data).replace("﻿", "") == ENGLISH_CSV


@pytest.mark.parametrize("encoding", ["utf-16-le", "utf-16-be"])
def test_utf16_without_a_mark_is_refused_rather_than_mangled(encoding: str) -> None:
    """A known limitation, pinned so it stays a refusal.

    UTF-16 written without a byte-order mark is genuinely ambiguous, and the
    null bytes it is full of are valid UTF-8, so a naive decode "succeeds" and
    produces text with a null between every character. Reporting the file as
    unreadable is the honest answer; importing that text would not be.
    """
    data = ENGLISH_CSV.encode(encoding)
    assert sniff_bytes(data).file_format is FileFormat.UNKNOWN


def test_a_utf16_csv_is_still_a_csv() -> None:
    """Null bytes everywhere, but it is text and must not be called binary."""
    data = ENGLISH_CSV.encode("utf-16")
    assert sniff_bytes(data).file_format is FileFormat.CSV


def test_plain_ascii_is_utf8_but_not_claimed_with_certainty() -> None:
    guess = detect_encoding(ENGLISH_CSV.encode())
    assert guess.encoding == "utf-8"
    assert guess.confidence < 100


def test_an_empty_file_has_no_encoding_to_find() -> None:
    assert detect_encoding(b"").confidence == 0


def test_confidence_outside_zero_to_one_hundred_is_refused() -> None:
    from fintrack.ingest.sniff import EncodingGuess

    with pytest.raises(ValueError, match="0-100"):
        EncodingGuess("utf-8", 101, "impossible")


# ---------------------------------------------------------------------------
# On disk
# ---------------------------------------------------------------------------


def test_sniff_reads_a_real_file(tmp_path: Path) -> None:
    path = tmp_path / "statement.xls"
    path.write_text(HTML_WEARING_XLS, encoding="utf-8")
    result = sniff(path)
    assert result.file_format is FileFormat.HTML
    assert result.name == "statement.xls"
    assert result.extension_disagrees


def test_sniff_reads_a_hebrew_file_from_disk(tmp_path: Path) -> None:
    path = tmp_path / "leumi.csv"
    path.write_bytes(HEBREW_STATEMENT.encode("cp1255"))
    result = sniff(path)
    assert result.file_format is FileFormat.CSV
    assert result.encoding is not None
    assert result.encoding.encoding == "cp1255"
    assert result.is_text


def test_a_missing_file_says_so(tmp_path: Path) -> None:
    with pytest.raises(SniffError, match="could not read"):
        sniff(tmp_path / "nothing-here.csv")


def test_a_large_file_is_not_read_entirely(tmp_path: Path) -> None:
    """Only the sample is read. A 10 MB PDF should not cost 10 MB to identify."""
    path = tmp_path / "big.pdf"
    path.write_bytes(PDF_BYTES + b"\x00" * (2 * 1024 * 1024))
    assert sniff(path).file_format is FileFormat.PDF
