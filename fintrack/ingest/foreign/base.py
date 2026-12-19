"""The one shape every foreign format lands on, and the way out of it.

A `ForeignRow` is deliberately not a `Transaction`. It holds what the
file said - a payee string, a category *name*, a date the format wrote
in its own way - and nothing that needs a database to resolve. Turning
one into a transaction needs an account id and is a separate step, so
that a reader can be tested on a fixture with no database at all.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum
from typing import Final

from fintrack.core.identity import assign_occurrence_indexes, identity_hash
from fintrack.core.models import Transaction, TransactionStatus
from fintrack.core.money import Money

MAX_NOTE: Final = 500
"""Memo fields in these formats are free text and occasionally hold a
whole paragraph. Truncated rather than refused: the amount and the
date are what matter and a long memo should not lose a row."""


class Source(StrEnum):
    """Which format a row came from. Carried so that a problem can be
    reported as "line 40 of the QIF" rather than "a row"."""

    OFX = "ofx"
    QIF = "qif"
    CSV = "csv"


class ForeignError(ValueError):
    """A file that cannot be read as the format it claims to be."""


@dataclass(frozen=True, slots=True)
class ForeignRow:
    """One transaction as another application wrote it."""

    source: Source
    line: int
    """Where in the file, 1-based, so a problem can be found."""

    when: date
    amount: Money
    payee: str
    memo: str = ""
    category: str | None = None
    """The name the other application used. Not an id: matching it to
    a category here is the import screen's decision, not a guess made
    while reading a file."""

    reference: str = ""
    """A cheque number, an OFX `FITID`, whatever the format offers.
    Kept for a person to recognise, never used as identity - two
    applications number the same transaction differently."""

    def __post_init__(self) -> None:
        if not isinstance(self.amount, Money):
            raise ForeignError(
                f"line {self.line}: amount is {type(self.amount).__name__}, not Money"
            )
        if self.line < 1:
            raise ForeignError("a line number is 1-based")

    @property
    def description(self) -> str:
        """What goes in `merchant_raw`.

        The payee, and the memo after it when the payee is empty -
        which happens in OFX from banks that put everything in `MEMO`.
        A row with neither is not a row.
        """
        found = self.payee.strip() or self.memo.strip()
        return found

    @property
    def note(self) -> str | None:
        """The memo, unless it is the only description there was."""
        memo = self.memo.strip()
        if not memo or memo == self.description:
            return None
        return memo[:MAX_NOTE]


# ---------------------------------------------------------------------------
# Turning them into transactions
# ---------------------------------------------------------------------------


def to_transactions(
    rows: Sequence[ForeignRow],
    *,
    account_id: int,
    account_ref: str,
) -> list[Transaction]:
    """One transaction per row, with this application's identity hash.

    The same hash a statement import computes, which is what lets a
    foreign import de-duplicate against the bank's own file for the
    same month - the thing somebody doing both actually needs.

    Occurrence indexes are assigned across the whole batch, because
    two identical charges on one day are two transactions and the
    index is what keeps them apart.
    """
    usable = [row for row in rows if row.description]
    hashes = [
        identity_hash(
            purchase_date=row.when,
            amount=row.amount,
            merchant_raw=row.description,
            account_ref=account_ref,
        )
        for row in usable
    ]
    indexes = assign_occurrence_indexes(hashes)
    return [
        Transaction(
            account_id=account_id,
            purchase_date=row.when,
            charge_date=row.when,
            amount=row.amount,
            merchant_raw=row.description,
            identity_hash=found,
            occurrence_index=index,
            dates_are_same_source=True,
            note=row.note,
            status=TransactionStatus.CONFIRMED,
        )
        for row, found, index in zip(usable, hashes, indexes, strict=True)
    ]


def categories_in(rows: Iterable[ForeignRow]) -> list[str]:
    """Every category name the file mentioned, once each, alphabetically.

    What the import screen needs to offer a mapping: these are the
    names a person has to match against their own categories, and a
    list with the same name three times is a worse list.
    """
    return sorted({row.category for row in rows if row.category})


def without_categories(rows: Iterable[ForeignRow]) -> list[ForeignRow]:
    """The rows that arrived with no category of their own."""
    return [row for row in rows if not row.category]


@dataclass(frozen=True, slots=True)
class Reading:
    """What one file turned into, and what it could not."""

    source: Source
    rows: tuple[ForeignRow, ...] = ()
    problems: tuple[str, ...] = field(default_factory=tuple)

    @property
    def ok(self) -> bool:
        return not self.problems

    @property
    def count(self) -> int:
        return len(self.rows)

    @property
    def categories(self) -> list[str]:
        return categories_in(self.rows)

    def summary(self) -> str:
        return (
            f"{self.count} transactions from {self.source.value}, "
            f"{len(self.categories)} categories, {len(self.problems)} unreadable"
        )


__all__ = [
    "MAX_NOTE",
    "ForeignError",
    "ForeignRow",
    "Reading",
    "Source",
    "categories_in",
    "to_transactions",
    "without_categories",
]
