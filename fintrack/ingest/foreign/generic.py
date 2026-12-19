"""The CSV that budgeting applications export, whatever they call the columns.

Every one of them writes a date, an amount and a payee, and no two
agree on the headings. YNAB writes `Outflow` and `Inflow` in separate
columns; Mint writes `Amount` with a `Transaction Type` beside it
saying which way; the rest write a signed `Amount`. So this matches
headings against a table of aliases and works out the sign from
whichever shape it found.

**Headings are matched on their letters, not their punctuation.**
`Date`, `date`, `"Date "` and `Transaction Date` all mean the same
column, and a reader that required an exact string would fail on a
file that is obviously right.

**An amount's sign is worked out, never assumed.** Three shapes, each
detected and each tested: a signed column, an outflow/inflow pair, and
an amount beside a debit/credit type. A file this cannot read says
which heading it was missing, because "could not read your file" is
not something anybody can act on.

**The category column is kept as a name.** The same rule as QIF:
matching it to a category in this database is the import screen's
decision.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Mapping, Sequence
from datetime import date, datetime
from pathlib import Path
from typing import Final

from fintrack.core.money import Money, MoneyError
from fintrack.ingest.foreign.base import ForeignError, ForeignRow, Reading, Source

COLUMN_ALIASES: Final[dict[str, tuple[str, ...]]] = {
    "date": ("date", "transactiondate", "posteddate", "datum", "תאריך"),
    "amount": ("amount", "value", "sum", "סכום"),
    "outflow": ("outflow", "debit", "withdrawal", "spent", "חובה"),
    "inflow": ("inflow", "credit", "deposit", "received", "זכות"),
    "payee": ("payee", "description", "merchant", "name", "details", "תיאור", "עסק"),
    "memo": ("memo", "note", "notes", "comment", "הערה"),
    "category": ("category", "categorygroupcategory", "קטגוריה"),
    "kind": ("transactiontype", "type", "debitcredit"),
}
"""Heading to the thing it means. Hebrew included, because an Israeli
household's other application exports Hebrew headings."""

DEBIT_WORDS: Final = frozenset({"debit", "withdrawal", "expense", "חובה"})
CREDIT_WORDS: Final = frozenset({"credit", "deposit", "income", "זכות"})

DATE_FORMATS: Final = (
    "%Y-%m-%d",
    "%d/%m/%Y",
    "%m/%d/%Y",
    "%d.%m.%Y",
    "%d-%m-%Y",
    "%Y/%m/%d",
    "%d/%m/%y",
    "%m/%d/%y",
)
"""Tried in order, and the order matters: ISO first because it cannot
be misread, then day-first because that is what an Israeli file is.
A file whose dates fit two of these is reported rather than guessed -
see `read_generic_text`."""

MISSING_DATE: Final = "no column that looks like a date"
MISSING_AMOUNT: Final = "no column that looks like an amount"
MISSING_PAYEE: Final = "no column that looks like a payee or a description"
AMBIGUOUS_DATES: Final = (
    "these dates fit more than one format and none of them settles it. "
    "Open the file and check one, then say which."
)


def normalise_heading(text: str) -> str:
    """A heading reduced to its letters and digits, folded.

    `"Category Group/Category"` and `categorygroupcategory` are the
    same column, and a reader that insisted on the punctuation would
    fail on a file anybody can see is right.
    """
    return "".join(char for char in text.casefold() if char.isalnum())


def map_columns(headings: Sequence[str]) -> dict[str, int]:
    """Which column holds what, by matching headings against the aliases.

    First match wins, so a file with both `Description` and `Payee`
    uses whichever came first - which is what a person reading the
    file would assume.
    """
    found: dict[str, int] = {}
    for index, heading in enumerate(headings):
        name = normalise_heading(heading)
        for meaning, aliases in COLUMN_ALIASES.items():
            if meaning not in found and name in aliases:
                found[meaning] = index
                break
    return found


def read_generic_csv(path: Path | str, *, encoding: str = "utf-8-sig") -> Reading:
    try:
        text = Path(path).read_text(encoding=encoding)
    except UnicodeDecodeError:
        text = Path(path).read_text(encoding="cp1255", errors="replace")
    return read_generic_text(text)


def read_generic_text(text: str, *, date_format: str | None = None) -> Reading:
    """Read a CSV export, working out its columns and its date format.

    `date_format` overrides the detection for the file that is
    genuinely ambiguous.
    """
    table = list(csv.reader(io.StringIO(text)))
    if not table:
        raise ForeignError("the file is empty")

    columns = map_columns(table[0])
    _require(columns)

    body = [row for row in table[1:] if any(cell.strip() for cell in row)]
    samples = [_cell(row, columns, "date") for row in body]
    problems: list[str] = []

    if date_format is not None:
        chosen = date_format
    else:
        fits = fitting_formats(samples)
        if len(fits) > 1 and not _agree(samples, fits):
            # Read it the Israeli way and say so, rather than refusing
            # the file: a person who can see the rows can tell at a
            # glance whether the assumption was right.
            problems.append(AMBIGUOUS_DATES)
        chosen = fits[0] if fits else DATE_FORMATS[0]

    rows: list[ForeignRow] = []
    for number, row in enumerate(body, 2):
        found = _row(row, columns, number, chosen, problems)
        if found is not None:
            rows.append(found)
    return Reading(Source.CSV, tuple(rows), tuple(problems))


def _require(columns: Mapping[str, int]) -> None:
    if "date" not in columns:
        raise ForeignError(MISSING_DATE)
    if not {"amount", "outflow", "inflow"} & set(columns):
        raise ForeignError(MISSING_AMOUNT)
    if "payee" not in columns and "memo" not in columns:
        raise ForeignError(MISSING_PAYEE)


def detect_date_format(samples: Sequence[str]) -> str | None:
    """The one format that reads every date in the file.

    Every date, not the first: a file whose first row is `2026-01-05`
    and whose hundredth is `2026-13-05` was never ISO. Where two
    formats both read everything the file is genuinely ambiguous and
    this returns `None` rather than choosing.
    """
    fits = fitting_formats(samples)
    if not fits:
        return None
    if len(fits) > 1 and not _agree(samples, fits):
        return None
    return fits[0]


def fitting_formats(samples: Sequence[str]) -> list[str]:
    """Every format that reads every date in the file, in preference order.

    More than one means the file cannot settle it from its own
    contents; none means no format here reads it at all. The caller
    decides which of those is worth reporting.
    """
    usable = [sample for sample in samples if sample.strip()]
    if not usable:
        return []
    return [
        found for found in DATE_FORMATS if all(_try(sample, found) is not None for sample in usable)
    ]


def _agree(samples: Sequence[str], formats: Sequence[str]) -> bool:
    """Whether every format that fits gives the same dates.

    `2026-01-05` under two formats that both read it to the same day
    is not ambiguous at all, and refusing it would refuse most ISO
    files.
    """
    usable = [sample for sample in samples if sample.strip()]
    first = [_try(sample, formats[0]) for sample in usable]
    return all([_try(sample, other) for sample in usable] == first for other in formats[1:])


def _try(text: str, pattern: str) -> date | None:
    try:
        return datetime.strptime(text.strip(), pattern).date()
    except ValueError:
        return None


def _cell(row: Sequence[str], columns: Mapping[str, int], name: str) -> str:
    index = columns.get(name)
    if index is None or index >= len(row):
        return ""
    return row[index].strip()


def _row(
    row: Sequence[str],
    columns: Mapping[str, int],
    line: int,
    pattern: str,
    problems: list[str],
) -> ForeignRow | None:
    when = _try(_cell(row, columns, "date"), pattern)
    if when is None:
        problems.append(f"line {line}: {_cell(row, columns, 'date')!r} is not a date")
        return None

    try:
        amount = _amount(row, columns)
    except (MoneyError, ForeignError) as error:
        problems.append(f"line {line}: {error}")
        return None
    if amount is None:
        problems.append(f"line {line}: no amount")
        return None

    payee = _cell(row, columns, "payee")
    memo = _cell(row, columns, "memo")
    if not payee and not memo:
        problems.append(f"line {line}: no payee and no description")
        return None

    return ForeignRow(
        source=Source.CSV,
        line=line,
        when=when,
        amount=amount,
        payee=payee,
        memo=memo,
        category=_cell(row, columns, "category") or None,
    )


def _amount(row: Sequence[str], columns: Mapping[str, int]) -> Money | None:
    """The signed amount, from whichever of the three shapes this file is.

    Outflow and inflow first, because a file with both of those *and*
    an amount column has the pair as the authority - YNAB writes both
    and the amount column is a derived one.
    """
    outflow = _cell(row, columns, "outflow")
    inflow = _cell(row, columns, "inflow")
    if "outflow" in columns or "inflow" in columns:
        out = Money.parse(outflow) if outflow else Money.zero()
        into = Money.parse(inflow) if inflow else Money.zero()
        if out.is_zero and into.is_zero:
            return Money.zero()
        return into - abs(out)

    raw = _cell(row, columns, "amount")
    if not raw:
        return None
    amount = Money.parse(raw)

    kind = _cell(row, columns, "kind").casefold()
    if kind:
        if kind in DEBIT_WORDS:
            return -abs(amount)
        if kind in CREDIT_WORDS:
            return abs(amount)
        raise ForeignError(f"{kind!r} is neither a debit nor a credit")
    return amount


__all__ = [
    "AMBIGUOUS_DATES",
    "COLUMN_ALIASES",
    "CREDIT_WORDS",
    "DATE_FORMATS",
    "DEBIT_WORDS",
    "MISSING_AMOUNT",
    "MISSING_DATE",
    "MISSING_PAYEE",
    "detect_date_format",
    "fitting_formats",
    "map_columns",
    "normalise_heading",
    "read_generic_csv",
    "read_generic_text",
]
