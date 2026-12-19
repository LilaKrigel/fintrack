"""QIF, the oldest format anybody still exports and the least specified.

A QIF file is lines, each beginning with a one-letter code, and `^`
between transactions. There is no standard: Quicken wrote it,
everybody copied it differently, and the date format in particular is
whatever the machine that wrote the file happened to use.

**The date format is detected from the file, once, and then fixed.**
`03/04/2026` is the 3rd of April or the 4th of March depending on who
wrote it, and guessing per row would read half a file one way and half
the other. So the whole file is scanned for a date with a day above
twelve, which settles the order for every row; a file with no such
date is ambiguous and says so rather than picking.

**`L` is the category and it is kept as written.** QIF writes
`L[Account]` for a transfer and `LFood:Groceries` for a subcategory,
and this reads both as the string they are - matching them to
categories here belongs to the import screen.

**Split lines (`S`, `E`, `$`) are read and their amounts kept.** A
split in QIF repeats for each part, and the parent amount is the
total. This reads the parts into one row's category when there is one
part and leaves the row uncategorised when there are several, because
a split needs category ids this reader has not got - and the amounts
are preserved for S22 to divide once they exist.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Final

from fintrack.core.money import Money, MoneyError
from fintrack.ingest.foreign.base import ForeignError, ForeignRow, Reading, Source

END: Final = "^"
TYPE_PREFIX: Final = "!"

DATE: Final = "D"
AMOUNT: Final = "T"
AMOUNT_ALT: Final = "U"
"""Some writers emit both `T` and `U` with the same figure. `T` wins."""

PAYEE: Final = "P"
MEMO: Final = "M"
CATEGORY: Final = "L"
NUMBER: Final = "N"
SPLIT_CATEGORY: Final = "S"
SPLIT_MEMO: Final = "E"
SPLIT_AMOUNT: Final = "$"
CLEARED: Final = "C"

AMBIGUOUS: Final = (
    "every date in this file could be read either way round. "
    "Open it and check one against what you remember, then say which."
)

MAX_DAY: Final = 12
"""A day above this settles the order: there is no thirteenth month."""


def read_qif(path: Path | str, *, encoding: str = "utf-8") -> Reading:
    try:
        text = Path(path).read_text(encoding=encoding)
    except UnicodeDecodeError:
        text = Path(path).read_text(encoding="cp1252", errors="replace")
    return read_qif_text(text)


def read_qif_text(text: str, *, day_first: bool | None = None) -> Reading:
    """Every transaction in a QIF file.

    `day_first` overrides the detection, for the file that is genuinely
    ambiguous and whose owner knows which way round it is.
    """
    lines = text.splitlines()
    order = day_first if day_first is not None else detect_day_first(lines)
    rows: list[ForeignRow] = []
    problems: list[str] = []

    if order is None:
        problems.append(AMBIGUOUS)
        order = True

    fields: dict[str, str] = {}
    splits: list[tuple[str, str]] = []
    started = 1

    for number, raw in enumerate(lines, 1):
        line = raw.rstrip("\r\n")
        if not line.strip():
            continue
        # No skip for a `!Type:` header: `!` is not one of the field
        # codes below, and the line a transaction started on is set
        # by the first line that *is* one - so the check was
        # indistinguishable from no check.
        if line.startswith(END):
            found = _row(fields, splits, started, order, problems)
            if found is not None:
                rows.append(found)
            fields, splits = {}, []
            started = number + 1
            continue

        code, value = line[0], line[1:].strip()
        if not fields:
            started = number
        if code == SPLIT_CATEGORY:
            splits.append((value, ""))
        elif code == SPLIT_AMOUNT and splits:
            splits[-1] = (splits[-1][0], value)
        elif code == AMOUNT_ALT:
            # Some writers emit `T` and `U` with the same figure, and a
            # few emit `U` first. `setdefault` lets `T` win either way.
            fields.setdefault(code, value)
        elif code in {DATE, AMOUNT, PAYEE, MEMO, CATEGORY, NUMBER, CLEARED}:
            fields[code] = value
        elif code == SPLIT_MEMO:
            continue

    if fields:
        # A file whose last transaction has no `^`. Common enough from
        # hand-edited files that refusing the whole import over it
        # would be the wrong call.
        found = _row(fields, splits, started, order, problems)
        if found is not None:
            rows.append(found)

    return Reading(Source.QIF, tuple(rows), tuple(problems))


def detect_day_first(lines: Sequence[str]) -> bool | None:
    """Which way round this file writes its dates.

    Decided once for the whole file by finding any date whose first
    number is above twelve, or whose second is. A file where every
    date could be read either way returns `None` - saying so is better
    than picking, because picking wrong moves half the year.
    """
    for line in lines:
        if not line.startswith(DATE):
            continue
        parts = _parts(line[1:].strip())
        if parts is None:
            continue
        first, second, _ = parts
        if first > MAX_DAY:
            return True  # the first number must be the day
        if second > MAX_DAY:
            return False  # the second number must be the day
    return None


def _parts(text: str) -> tuple[int, int, int] | None:
    """The three numbers in a QIF date, whatever separates them.

    Quicken wrote `3/ 4'26`, `03/04/2026` and `3-4-26`, all meaning
    the same thing, so the separators are not worth distinguishing.
    """
    found: list[int] = []
    digits = ""
    for char in text:
        if char.isdigit():
            digits += char
        elif digits:
            found.append(int(digits))
            digits = ""
    if digits:
        found.append(int(digits))
    if len(found) != 3:
        return None
    return found[0], found[1], found[2]


def parse_date(text: str, *, day_first: bool) -> date | None:
    parts = _parts(text)
    if parts is None:
        return None
    first, second, third = parts
    day, month = (first, second) if day_first else (second, first)
    year = third + 2000 if third < 100 else third
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _row(
    fields: dict[str, str],
    splits: Sequence[tuple[str, str]],
    line: int,
    day_first: bool,
    problems: list[str],
) -> ForeignRow | None:
    if not fields:
        return None

    when = parse_date(fields.get(DATE, ""), day_first=day_first)
    if when is None:
        problems.append(f"line {line}: {fields.get(DATE, '')!r} is not a date")
        return None

    raw = fields.get(AMOUNT) or fields.get(AMOUNT_ALT) or ""
    try:
        amount = Money.parse(raw)
    except MoneyError:
        problems.append(f"line {line}: {raw!r} is not an amount")
        return None

    payee = fields.get(PAYEE, "")
    memo = fields.get(MEMO, "")
    if not payee.strip() and not memo.strip():
        problems.append(f"line {line}: no payee and no memo")
        return None

    return ForeignRow(
        source=Source.QIF,
        line=line,
        when=when,
        amount=amount,
        payee=payee,
        memo=memo,
        category=_category(fields, splits),
        reference=fields.get(NUMBER, ""),
    )


def _category(fields: dict[str, str], splits: Sequence[tuple[str, str]]) -> str | None:
    """The category, from `L` or from a split with only one part.

    A split with several parts is left uncategorised: putting one of
    them on the whole row would be wrong by the other parts' amounts,
    and this reader has no category ids to build a real split with.
    """
    found = fields.get(CATEGORY, "").strip()
    if found:
        return found
    if len(splits) == 1 and splits[0][0].strip():
        return splits[0][0].strip()
    return None


def split_amounts(text: str) -> list[Money]:
    """The `$` amounts of one transaction's splits, for a caller that
    wants to rebuild the division once it has category ids."""
    found: list[Money] = []
    for line in text.splitlines():
        if line.startswith(SPLIT_AMOUNT):
            try:
                found.append(Money.parse(line[1:].strip()))
            except MoneyError as error:
                raise ForeignError(f"{line!r} is not a split amount") from error
    return found


__all__ = [
    "AMBIGUOUS",
    "AMOUNT",
    "CATEGORY",
    "DATE",
    "END",
    "MAX_DAY",
    "PAYEE",
    "detect_day_first",
    "parse_date",
    "read_qif",
    "read_qif_text",
    "split_amounts",
]
