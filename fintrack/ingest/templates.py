"""How to read one institution's statement file.

A template is the answer to every question a statement file does not answer
about itself: which column is the date, what format that date is in, whether
`1.234,50` means a thousand or one, and how the file says that money left the
account rather than arrived.

**None of it is guessed.** A template is either shipped with the app for a
known institution (work package S16), matched automatically against a file
whose shape we recognise, or built by the user in the mapping wizard. When
matching is not confident, it returns nothing and the wizard opens - which is
the whole point of the confidence margin below. A wrong template produces an
import that looks successful and is wrong, and that is far worse than a
question.

Columns are referenced by position, not by header text. Header text is used
for *recognising* a file (`header_signature`), but once a template is chosen
the positions are what a reader uses, because a statement whose header row is
merged, split across two rows, or absent still has columns in an order.
"""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Final

from fintrack.ingest.sniff import FileFormat, Sniffed

MINIMUM_SCORE: Final = 0.60
"""How much of a template's header signature must be present before it is
considered a match at all."""

CONFIDENCE_MARGIN: Final = 0.15
"""How far ahead of the runner-up the winner must be. Two templates that both
fit are not a match - they are an ambiguity, and the user resolves it."""

_BIDI_MARKS: Final = "‎‏‪‫‬‭‮⁦⁧⁨⁩"


class TemplateError(ValueError):
    """A template is internally inconsistent, or could not be loaded."""


class SignConvention(StrEnum):
    """How a file says which way the money went.

    All three exist in Israeli statements, sometimes from the same bank in
    different exports.
    """

    SIGNED = "signed"
    """One amount column, carrying its own sign or parentheses."""

    DEBIT_CREDIT = "debit_credit"
    """Two columns. Whichever is filled decides the direction."""

    TYPE_COLUMN = "type_column"
    """One unsigned amount column plus a column of words saying which."""


DEFAULT_DEBIT_MARKERS: Final = (
    "חובה",
    "חיוב",
    "משיכה",
    "debit",
    "withdrawal",
    "d",
    "w",
)
DEFAULT_CREDIT_MARKERS: Final = (
    "זכות",
    "זיכוי",
    "הפקדה",
    "credit",
    "deposit",
    "c",
)


def normalise_header(text: str) -> str:
    """Reduce a header cell to something comparable across exports.

    The same column is written `תאריך`, ` תאריך `, `תאריך ` with a trailing
    bidi mark, and `Date` depending on who exported it. Comparing raw strings
    makes template matching fail for cosmetic reasons.
    """
    cleaned = unicodedata.normalize("NFKC", text)
    cleaned = cleaned.translate({ord(ch): None for ch in _BIDI_MARKS})
    cleaned = cleaned.replace("\u00a0", " ")
    return " ".join(cleaned.split()).strip().lower()


# ---------------------------------------------------------------------------
# The column map
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ColumnMap:
    """Which column holds what, by position, counting from zero."""

    purchase_date: int
    merchant: int

    amount: int | None = None
    charge_date: int | None = None
    debit: int | None = None
    credit: int | None = None
    kind: int | None = None
    """The column of words that says debit or credit, under TYPE_COLUMN."""

    note: int | None = None
    original_amount: int | None = None
    original_currency: int | None = None
    balance: int | None = None
    reference: int | None = None

    def __post_init__(self) -> None:
        for name, value in self.as_dict().items():
            if value is not None and value < 0:
                raise TemplateError(f"column {name} is at position {value}; positions start at 0")

    def as_dict(self) -> dict[str, int | None]:
        return {
            "purchase_date": self.purchase_date,
            "merchant": self.merchant,
            "amount": self.amount,
            "charge_date": self.charge_date,
            "debit": self.debit,
            "credit": self.credit,
            "kind": self.kind,
            "note": self.note,
            "original_amount": self.original_amount,
            "original_currency": self.original_currency,
            "balance": self.balance,
            "reference": self.reference,
        }

    @property
    def highest_position(self) -> int:
        """The narrowest file this map could possibly work on, minus one."""
        return max(value for value in self.as_dict().values() if value is not None)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ColumnMap:
        unknown = set(data) - set(cls.__dataclass_fields__)
        if unknown:
            raise TemplateError(f"unknown column names: {sorted(unknown)}")
        missing = {"purchase_date", "merchant"} - set(data)
        if missing:
            raise TemplateError(f"a column map needs {sorted(missing)}")
        return cls(**dict(data))


# ---------------------------------------------------------------------------
# The template
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Template:
    """Everything needed to read one institution's export."""

    id: str
    name: str
    columns: ColumnMap
    date_format: str

    charge_date_format: str | None = None
    """Only when the charge-date column is written differently from the
    purchase-date column, which does happen."""

    charge_date_line: str | None = None
    """A regular expression, with exactly one group, that finds the charge
    date in the block of text above the header.

    A card statement often has no charge-date column at all and states the
    date once instead, in a sentence: Cal writes
    `עסקאות לחיוב ב-02/01/2027: 5,276.53 ₪` three rows above its header and
    never mentions it again. Without this, every row's charge date has to be
    worked out from the account's billing day - which is a model of a cycle,
    and models are wrong at the edges: four purchases on a real Cal statement
    landed a month early that way, while the file had said the answer all
    along.

    The pattern is matched against the row's cells joined with spaces and
    passed through `normalise_header`, so it sees lower case, collapsed
    whitespace and no bidi marks. The group is parsed with
    `charge_date_format` if there is one and `date_format` otherwise."""

    decimal_sep: str = "."
    thousands_sep: str = ","
    sign: SignConvention = SignConvention.SIGNED

    expense_is_negative: bool = True
    """Under SIGNED. A card statement often writes a purchase as positive
    because every row on it is a charge; a bank statement writes it negative."""

    debit_markers: tuple[str, ...] = DEFAULT_DEBIT_MARKERS
    credit_markers: tuple[str, ...] = DEFAULT_CREDIT_MARKERS

    file_format: FileFormat | None = None
    encoding: str | None = None
    delimiter: str | None = None
    sheet: str | int | None = None

    header_row: int | None = None
    """Zero-based row holding the column names, when there is one. Statements
    routinely put four rows of branch details above it."""

    skip_rows: int = 0
    skip_trailing_rows: int = 0
    drop_row_markers: tuple[str, ...] = ()
    """A row whose first cells contain one of these is a totals or section
    line, not a transaction. `סה"כ` is the common one."""

    currency: str = "ILS"
    institution: str | None = None
    header_signature: tuple[str, ...] = field(default=())
    notes: str | None = None

    def __post_init__(self) -> None:
        if not self.id.strip():
            raise TemplateError("a template needs an id")
        if not self.name.strip():
            raise TemplateError("a template needs a name")
        if "%" not in self.date_format:
            raise TemplateError(
                f"date_format {self.date_format!r} is not a strftime pattern. "
                "Dates are never guessed, so this has to be right."
            )
        if self.charge_date_format is not None and "%" not in self.charge_date_format:
            raise TemplateError(f"charge_date_format {self.charge_date_format!r} is not a pattern")
        self._check_charge_date_line()
        if self.decimal_sep == self.thousands_sep:
            raise TemplateError("the decimal and thousands separators must differ")
        if len(self.currency) != 3 or not self.currency.isalpha():
            raise TemplateError(f"currency must be a three-letter code, got {self.currency!r}")
        if self.skip_rows < 0 or self.skip_trailing_rows < 0:
            raise TemplateError("rows to skip cannot be negative")
        if self.header_row is not None and self.header_row < 0:
            raise TemplateError("header_row is zero-based and cannot be negative")

        self._check_sign_columns()

    def _check_charge_date_line(self) -> None:
        """One group, and a pattern that compiles.

        Checked here rather than where it is used, because a template with a
        broken pattern in it is broken whether or not anyone imports a file
        today, and the error wants to name the template rather than a row.
        """
        if self.charge_date_line is None:
            return
        try:
            compiled = re.compile(self.charge_date_line)
        except re.error as exc:
            raise TemplateError(
                f"charge_date_line {self.charge_date_line!r} is not a regular expression: {exc}"
            ) from exc
        if compiled.groups != 1:
            raise TemplateError(
                f"charge_date_line {self.charge_date_line!r} has {compiled.groups} groups; "
                "it needs exactly one, around the date itself"
            )

    def _check_sign_columns(self) -> None:
        """A sign convention that names no columns cannot resolve a sign."""
        if self.sign is SignConvention.SIGNED:
            if self.columns.amount is None:
                raise TemplateError("a signed template needs an amount column")
        elif self.sign is SignConvention.DEBIT_CREDIT:
            if self.columns.debit is None or self.columns.credit is None:
                raise TemplateError("a debit/credit template needs both columns")
        elif self.sign is SignConvention.TYPE_COLUMN:
            if self.columns.amount is None:
                raise TemplateError("a type-column template needs an amount column")
            if self.columns.kind is None:
                raise TemplateError("a type-column template needs the column that says which")
            if not self.debit_markers and not self.credit_markers:
                raise TemplateError("a type-column template needs at least one set of markers")

    @property
    def minimum_columns(self) -> int:
        """How wide a file has to be for this template to apply."""
        return self.columns.highest_position + 1

    def is_dropped_row(self, cells: Iterable[str]) -> bool:
        """A totals line, a section heading, or anything else not a transaction."""
        if not self.drop_row_markers:
            return False
        joined = normalise_header(" ".join(cells))
        return any(normalise_header(marker) in joined for marker in self.drop_row_markers)

    # -- serialisation -----------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "id": self.id,
            "name": self.name,
            "columns": {k: v for k, v in self.columns.as_dict().items() if v is not None},
            "date_format": self.date_format,
            "charge_date_format": self.charge_date_format,
            "charge_date_line": self.charge_date_line,
            "decimal_sep": self.decimal_sep,
            "thousands_sep": self.thousands_sep,
            "sign": str(self.sign),
            "expense_is_negative": self.expense_is_negative,
            "debit_markers": list(self.debit_markers),
            "credit_markers": list(self.credit_markers),
            "file_format": str(self.file_format) if self.file_format else None,
            "encoding": self.encoding,
            "delimiter": self.delimiter,
            "sheet": self.sheet,
            "header_row": self.header_row,
            "skip_rows": self.skip_rows,
            "skip_trailing_rows": self.skip_trailing_rows,
            "drop_row_markers": list(self.drop_row_markers),
            "currency": self.currency,
            "institution": self.institution,
            "header_signature": list(self.header_signature),
            "notes": self.notes,
        }
        return {key: value for key, value in data.items() if value is not None}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Template:
        unknown = set(data) - set(cls.__dataclass_fields__)
        if unknown:
            raise TemplateError(f"unknown template keys: {sorted(unknown)}")
        for required in ("id", "name", "columns", "date_format"):
            if required not in data:
                raise TemplateError(f"a template needs {required!r}")

        payload = dict(data)
        payload["columns"] = ColumnMap.from_dict(payload["columns"])
        if "sign" in payload:
            payload["sign"] = SignConvention(payload["sign"])
        if payload.get("file_format") is not None:
            payload["file_format"] = FileFormat(payload["file_format"])
        for tuple_key in (
            "debit_markers",
            "credit_markers",
            "drop_row_markers",
            "header_signature",
        ):
            if tuple_key in payload:
                payload[tuple_key] = tuple(payload[tuple_key])
        return cls(**payload)

    def to_json(self, *, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=indent, sort_keys=True)

    @classmethod
    def from_json(cls, text: str) -> Template:
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise TemplateError(f"not valid JSON: {exc}") from exc
        if not isinstance(data, dict):
            raise TemplateError("a template file holds one JSON object")
        return cls.from_dict(data)

    @classmethod
    def from_file(cls, path: Path | str) -> Template:
        path = Path(path)
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise TemplateError(f"could not read {path}: {exc}") from exc
        try:
            return cls.from_json(text)
        except TemplateError as exc:
            raise TemplateError(f"{path.name}: {exc}") from exc


# ---------------------------------------------------------------------------
# Matching a file to a template
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class FileFingerprint:
    """What we know about a file before choosing how to read it."""

    file_format: FileFormat
    header: tuple[str, ...] = ()
    column_count: int = 0

    @classmethod
    def of(cls, sniffed: Sniffed, header: Iterable[str] = ()) -> FileFingerprint:
        cells = tuple(header)
        return cls(
            file_format=sniffed.file_format,
            header=cells,
            column_count=len(cells),
        )

    @property
    def normalised_header(self) -> frozenset[str]:
        return frozenset(normalise_header(cell) for cell in self.header if cell.strip())


@dataclass(frozen=True, slots=True)
class MatchResult:
    """One template's fit against one file."""

    template: Template
    score: float
    reason: str


def score_template(template: Template, fingerprint: FileFingerprint) -> MatchResult:
    """How well one template fits one file, from 0.0 to 1.0.

    A score of zero means disqualified rather than merely poor: the format is
    wrong, or the file is too narrow for the columns the template names. Those
    are facts, not opinions, and no amount of matching header text should
    overturn them.
    """
    if template.file_format is not None and template.file_format is not fingerprint.file_format:
        return MatchResult(
            template, 0.0, f"the file is {fingerprint.file_format}, not {template.file_format}"
        )

    if fingerprint.column_count and fingerprint.column_count < template.minimum_columns:
        return MatchResult(
            template,
            0.0,
            f"the template reads column {template.columns.highest_position} "
            f"but the file has {fingerprint.column_count}",
        )

    if not template.header_signature:
        return MatchResult(template, 0.0, "the template has no header signature to match on")

    wanted = {normalise_header(cell) for cell in template.header_signature}
    present = fingerprint.normalised_header
    if not present:
        return MatchResult(template, 0.0, "the file has no header row to match against")

    found = wanted & present
    score = len(found) / len(wanted)
    return MatchResult(
        template,
        score,
        f"{len(found)} of {len(wanted)} expected header cells are present",
    )


class TemplateRegistry:
    """The templates available to match against, by id."""

    def __init__(self, templates: Iterable[Template] = ()) -> None:
        self._templates: dict[str, Template] = {}
        for template in templates:
            self.add(template)

    def add(self, template: Template) -> None:
        if template.id in self._templates:
            raise TemplateError(f"there is already a template with id {template.id!r}")
        self._templates[template.id] = template

    def get(self, template_id: str) -> Template:
        try:
            return self._templates[template_id]
        except KeyError:
            raise TemplateError(f"no template with id {template_id!r}") from None

    def __len__(self) -> int:
        return len(self._templates)

    def __iter__(self) -> Iterator[Template]:
        return iter(self._templates.values())

    def __contains__(self, template_id: object) -> bool:
        return template_id in self._templates

    def score_all(self, fingerprint: FileFingerprint) -> list[MatchResult]:
        """Every template scored, best first."""
        results = [score_template(t, fingerprint) for t in self._templates.values()]
        return sorted(results, key=lambda r: (-r.score, r.template.id))

    def best_match(self, fingerprint: FileFingerprint) -> MatchResult | None:
        """The one template that clearly fits, or nothing.

        Two conditions, and both must hold. The winner must actually fit
        (`MINIMUM_SCORE`), and it must fit distinctly better than whatever came
        second (`CONFIDENCE_MARGIN`). Near-identical candidates therefore
        return `None`: a bank's current-account and savings exports share most
        of their headers, and picking one at random would be a silent error.
        """
        ranked = self.score_all(fingerprint)
        if not ranked:
            return None

        winner = ranked[0]
        if winner.score < MINIMUM_SCORE:
            return None

        runner_up = ranked[1].score if len(ranked) > 1 else 0.0
        if winner.score - runner_up < CONFIDENCE_MARGIN:
            return None

        return winner

    @classmethod
    def from_directory(cls, directory: Path | str) -> TemplateRegistry:
        """Load every `*.json` in a directory. Used for the shipped templates."""
        directory = Path(directory)
        if not directory.is_dir():
            raise TemplateError(f"{directory} is not a directory")
        return cls(Template.from_file(path) for path in sorted(directory.glob("*.json")))
