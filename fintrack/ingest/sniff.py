"""What kind of file is this, and what encoding is its text?

**Extensions lie.** Israeli banks are particularly fond of serving an HTML
table saved as `statement.xls`, which Excel opens happily and every library
refuses. A reader chosen by extension therefore fails on a file a human can
read perfectly well, so this module chooses by content and reports when the
extension disagrees.

Encoding is the other half. A Hebrew statement exported from a Windows tool is
Windows-1255; one exported from a web app is UTF-8; the bytes are different and
neither carries a label. Decoding with the wrong one does not raise - it
produces mojibake that imports silently and corrupts every merchant name in
the file. The distinction matters enough to be tested directly.

Nothing here interprets the data. It answers two questions and stops.
"""

from __future__ import annotations

import zipfile
from dataclasses import dataclass
from enum import StrEnum
from io import BytesIO
from pathlib import Path
from typing import Final

from charset_normalizer import from_bytes

SAMPLE_BYTES: Final = 64 * 1024
"""How much of a file is enough to recognise it. Statements are small, but a
PDF can be large and reading all of it to look at its first five bytes is
wasteful."""


class FileFormat(StrEnum):
    """What a statement file actually is, regardless of its name."""

    CSV = "csv"
    XLSX = "xlsx"
    XLS = "xls"
    HTML = "html"
    PDF = "pdf"
    UNKNOWN = "unknown"


_MAGIC_PDF: Final = b"%PDF-"
_MAGIC_ZIP: Final = b"PK\x03\x04"
_MAGIC_OLE2: Final = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
"""The OLE2 compound-document header, which is what a genuine BIFF `.xls` is."""

_HTML_MARKERS: Final = (
    "<!doctype html",
    "<html",
    "<table",
    "<body",
    "<meta http-equiv",
    "<font",
)

_DELIMITERS: Final = (",", "\t", ";", "|")

_EXPECTED_SUFFIXES: Final[dict[FileFormat, frozenset[str]]] = {
    FileFormat.CSV: frozenset({".csv", ".txt", ".tsv"}),
    FileFormat.XLSX: frozenset({".xlsx", ".xlsm"}),
    FileFormat.XLS: frozenset({".xls"}),
    FileFormat.HTML: frozenset({".html", ".htm"}),
    FileFormat.PDF: frozenset({".pdf"}),
}


class SniffError(ValueError):
    """A file could not be examined at all."""


# ---------------------------------------------------------------------------
# Encoding
# ---------------------------------------------------------------------------

# Checked longest-first: a UTF-32 LE mark begins with a UTF-16 LE mark.
_BOMS: Final = (
    (b"\xff\xfe\x00\x00", "utf-32"),
    (b"\x00\x00\xfe\xff", "utf-32"),
    (b"\xef\xbb\xbf", "utf-8-sig"),
    (b"\xff\xfe", "utf-16"),
    (b"\xfe\xff", "utf-16"),
)

_WIDE_ENCODINGS: Final = ("utf-16", "utf-32")

_HEBREW_SINGLE_BYTE: Final = range(0xE0, 0xFB)
"""Where the Hebrew alphabet sits in both Windows-1255 and ISO-8859-8. The two
agree on the letters and differ only in punctuation; Windows exports are
Windows-1255, so that is what we name."""


@dataclass(frozen=True, slots=True)
class EncodingGuess:
    """A named encoding, how sure we are, and why."""

    encoding: str
    confidence: int
    reason: str

    def __post_init__(self) -> None:
        if not 0 <= self.confidence <= 100:
            raise ValueError(f"confidence must be 0-100, got {self.confidence}")

    def decode(self, data: bytes) -> str:
        """Decode with this encoding, replacing anything that will not fit.

        Replacement rather than failure is deliberate: one bad byte in a
        10,000-row file should produce one visibly wrong character that can be
        reported, not an import that refuses to start.
        """
        return data.decode(self.encoding, errors="replace")


def detect_encoding(data: bytes) -> EncodingGuess:
    """Name the encoding of some text bytes.

    The order matters. A byte-order mark is definitive. Failing that, a strict
    UTF-8 decode is a test rather than a guess: Hebrew written in Windows-1255
    is single bytes in 0xE0-0xFA, and those are invalid UTF-8 lead sequences,
    so Windows-1255 Hebrew will not decode as UTF-8 by accident. Only when
    both of those are inconclusive do we ask a statistical detector, which is
    the part that can be wrong.
    """
    if not data:
        return EncodingGuess("utf-8", 0, "the file is empty")

    for bom, name in _BOMS:
        if data.startswith(bom):
            return EncodingGuess(name, 100, f"a {name} byte-order mark")

    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        pass
    else:
        if text.isascii():
            return EncodingGuess("utf-8", 70, "pure ASCII, which UTF-8 contains")
        return EncodingGuess("utf-8", 100, "decodes as UTF-8 including multi-byte characters")

    high = [b for b in data if b >= 0x80]
    hebrew = [b for b in high if b in _HEBREW_SINGLE_BYTE]
    if len(hebrew) >= 3 and len(hebrew) / len(high) >= 0.5:
        return EncodingGuess(
            "cp1255",
            85,
            f"{len(hebrew)} of {len(high)} high bytes are single-byte Hebrew, "
            "and the file is not valid UTF-8",
        )

    best = from_bytes(data).best()
    if best is not None and best.encoding:
        return EncodingGuess(best.encoding, 60, "identified by charset-normalizer")

    return EncodingGuess("cp1252", 10, "nothing matched; this is a fallback, not a finding")


# ---------------------------------------------------------------------------
# Format
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Sniffed:
    """What a file turned out to be."""

    file_format: FileFormat
    reason: str
    confidence: int
    encoding: EncodingGuess | None = None
    delimiter: str | None = None
    name: str = ""

    def __post_init__(self) -> None:
        if not 0 <= self.confidence <= 100:
            raise ValueError(f"confidence must be 0-100, got {self.confidence}")

    @property
    def is_text(self) -> bool:
        return self.encoding is not None

    @property
    def extension_disagrees(self) -> bool:
        """True when the file's name would have sent us to the wrong reader.

        This is the HTML-saved-as-`.xls` case, and it is worth surfacing to
        the user rather than silently handling: it tells them something about
        where their file came from.
        """
        suffix = Path(self.name).suffix.lower()
        if not suffix or self.file_format is FileFormat.UNKNOWN:
            return False
        return suffix not in _EXPECTED_SUFFIXES.get(self.file_format, frozenset())


def sniff(path: Path | str) -> Sniffed:
    """Examine a file on disk."""
    path = Path(path)
    try:
        with path.open("rb") as handle:
            sample = handle.read(SAMPLE_BYTES)
    except OSError as exc:
        raise SniffError(f"could not read {path}: {exc}") from exc
    return sniff_bytes(sample, name=path.name)


def sniff_bytes(data: bytes, *, name: str = "") -> Sniffed:
    """Examine bytes already in hand, optionally with the file's name.

    The name is used only to report that it disagreed. It never decides
    anything.
    """
    if not data.strip():
        return Sniffed(FileFormat.UNKNOWN, "the file is empty", 100, name=name)

    if data.startswith(_MAGIC_PDF):
        return Sniffed(FileFormat.PDF, "begins with the PDF header", 100, name=name)

    if data.startswith(_MAGIC_OLE2):
        return Sniffed(
            FileFormat.XLS,
            "an OLE2 compound document, which is what a real .xls is",
            95,
            name=name,
        )

    if data.startswith(_MAGIC_ZIP):
        return _sniff_zip(data, name)

    return _sniff_text(data, name)


def _sniff_zip(data: bytes, name: str) -> Sniffed:
    """An .xlsx is a zip archive. So are several things that are not."""
    try:
        with zipfile.ZipFile(BytesIO(data)) as archive:
            members = set(archive.namelist())
    except (zipfile.BadZipFile, OSError):
        # A truncated sample of a large workbook lands here: the central
        # directory sits at the end of the archive, past what we read.
        return Sniffed(
            FileFormat.XLSX,
            "a zip archive whose directory is past the sample; assuming a workbook",
            50,
            name=name,
        )

    if any(member.startswith("xl/") for member in members):
        return Sniffed(FileFormat.XLSX, "a zip archive containing xl/ parts", 100, name=name)
    if any(member.startswith("word/") for member in members):
        return Sniffed(FileFormat.UNKNOWN, "a Word document, not a statement", 100, name=name)
    return Sniffed(FileFormat.UNKNOWN, "a zip archive, but not a workbook", 90, name=name)


def _sniff_text(data: bytes, name: str) -> Sniffed:
    encoding = detect_encoding(data)

    if b"\x00" in data and not encoding.encoding.startswith(_WIDE_ENCODINGS):
        return Sniffed(
            FileFormat.UNKNOWN,
            "contains null bytes, so it is binary of a kind we do not read",
            90,
            name=name,
        )

    text = encoding.decode(data)
    if _looks_binary(text):
        return Sniffed(
            FileFormat.UNKNOWN,
            "mostly control characters once decoded, so it is not a text table",
            85,
            name=name,
        )

    head = text[:4096].lstrip().lower()
    if any(marker in head for marker in _HTML_MARKERS):
        return Sniffed(FileFormat.HTML, "contains HTML markup", 100, encoding=encoding, name=name)

    delimiter, agreement = _sniff_delimiter(text)
    if delimiter is not None:
        return Sniffed(
            FileFormat.CSV,
            f"the delimiter {delimiter!r} appears the same number of times "
            f"on {agreement:.0%} of lines",
            90,
            encoding=encoding,
            delimiter=delimiter,
            name=name,
        )

    return Sniffed(
        FileFormat.CSV,
        "plain text with no consistent delimiter, so a single column at best",
        35,
        encoding=encoding,
        name=name,
    )


def _looks_binary(text: str) -> bool:
    """Control characters that are not whitespace mean this is not a table."""
    sample = text[:4096]
    if not sample:
        return False
    control = sum(1 for ch in sample if ch < " " and ch not in "\t\r\n")
    replacement = sample.count("�")
    return (control + replacement) / len(sample) > 0.05


def _sniff_delimiter(text: str) -> tuple[str | None, float]:
    """Which separator this file uses, and how consistently.

    Consistency is the test rather than frequency: a comma that appears four
    times on every line is a delimiter, while one appearing four times on one
    line and not at all on the next is punctuation inside a description.
    """
    lines = [line for line in text.splitlines()[:40] if line.strip()]
    if len(lines) < 2:
        return None, 0.0

    best_delimiter: str | None = None
    best_score = (0.0, 0)
    for candidate in _DELIMITERS:
        counts = [line.count(candidate) for line in lines]
        non_zero = [c for c in counts if c > 0]
        if len(non_zero) < 2:
            continue
        modal = max(set(non_zero), key=non_zero.count)
        agreement = counts.count(modal) / len(counts)
        if agreement >= 0.8 and (agreement, modal) > best_score:
            best_delimiter, best_score = candidate, (agreement, modal)

    return best_delimiter, best_score[0]
