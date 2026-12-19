"""Grouping money up, with the rows behind every figure.

Every report in this application is the same operation with a
different key: by category, by merchant, by tag, by account, by person
or by month. Writing it six times would give six slightly different
answers to the questions they share - what a split contributes, what a
transfer counts as, what happens to a refund - and those differences
would show up as a screen that disagrees with another screen.

**One total, one list, one walk.** A line's figure and the rows behind
it come out of the same pass, so `Report.adds_up` can re-derive every
figure from its own rows and say whether the report is honest. That is
the acceptance criterion of this package and it is checked
automatically over every grouping, not asserted by hand for one.

**The date basis is a parameter, not a default with an exception.**
"What did I spend in November" is a question about purchase dates and
"what leaves my account in November" is a question about charge dates,
and in a country where a card bought in November is debited in
December those are different months. Neither is the right answer, so
both are arguments.

**A row contributes to exactly one key, except where it honestly does
not.** Splits divide a row between categories, and a row with two tags
is counted once under each. The first keeps the total intact; the
second does not, and `Report.is_exclusive` says which kind of report
this is rather than letting a caller print a total that overlapping
tags make wrong.

**Refunds move, they do not vanish.** A credit explained by an earlier
charge is attributed to that charge's key, which for a merchant or an
account report is where it already was and for a category report is
the whole point. Nothing is deleted, and the ledger total is the same
before and after.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum
from typing import Final, Literal

from fintrack.core.dates import Period, month_start
from fintrack.core.models import Account, Transaction
from fintrack.core.money import Money
from fintrack.core.refunds import Matching
from fintrack.core.tags import UNTAGGED, tags_of

Basis = Literal["purchase", "charge"]

PURCHASE: Final[Basis] = "purchase"
CHARGE: Final[Basis] = "charge"

UNCATEGORISED: Final = "Uncategorised"
UNKNOWN_MERCHANT: Final = "Unknown"
UNKNOWN_ACCOUNT: Final = "Unknown account"
NOBODY: Final = "Unassigned"


class GroupBy(StrEnum):
    """What a report is grouped by. Six, and no catch-all."""

    CATEGORY = "category"
    MERCHANT = "merchant"
    TAG = "tag"
    ACCOUNT = "account"
    PROFILE = "profile"
    PERIOD = "period"


class ReportError(ValueError):
    """A report that cannot be built as asked."""


# ---------------------------------------------------------------------------
# What a row is worth, and where
# ---------------------------------------------------------------------------


def date_of(transaction: Transaction, basis: Basis) -> date:
    return transaction.purchase_date if basis == PURCHASE else transaction.charge_date


def counts(transaction: Transaction) -> bool:
    """Whether this row is money at all.

    A transfer is movement between your own pockets, and a report that
    counted it would show a household that saves diligently as one that
    spends twice what it earns.
    """
    return transaction.transfer_id is None


@dataclass(frozen=True, slots=True)
class Labels:
    """The names to show, by id. Anything missing gets a stated default."""

    categories: Mapping[int, str] = field(default_factory=dict)
    merchants: Mapping[int, str] = field(default_factory=dict)
    accounts: Mapping[int, str] = field(default_factory=dict)
    profiles: Mapping[int, str] = field(default_factory=dict)
    owners: Mapping[int, int | None] = field(default_factory=dict)
    """Which profile each account belongs to."""

    @classmethod
    def from_accounts(
        cls,
        accounts: Iterable[Account],
        *,
        categories: Mapping[int, str] | None = None,
        merchants: Mapping[int, str] | None = None,
        profiles: Mapping[int, str] | None = None,
    ) -> Labels:
        """Build the account names and the ownership map from the accounts.

        Two of the six groupings need to know which profile an account
        belongs to, and working it out twice is how two screens come to
        disagree about whose card it is.
        """
        found = [account for account in accounts if account.id is not None]
        return cls(
            categories=categories or {},
            merchants=merchants or {},
            accounts={account.id: account.name for account in found if account.id is not None},
            profiles=profiles or {},
            owners={account.id: account.profile_id for account in found if account.id is not None},
        )


@dataclass(frozen=True, slots=True)
class Part:
    """One row's contribution to one line."""

    key: str
    label: str
    amount: Money
    transaction: Transaction


def _category_key(category_id: int | None, labels: Labels) -> tuple[str, str]:
    if category_id is None:
        return ("", UNCATEGORISED)
    return (str(category_id), labels.categories.get(category_id, UNCATEGORISED))


def parts_of(
    transaction: Transaction,
    how: GroupBy,
    *,
    labels: Labels,
    basis: Basis = PURCHASE,
    amount: Money | None = None,
) -> Iterator[Part]:
    """Where this row's money goes in this grouping, and how much.

    `amount` overrides the row's own, which is how a refund hands part
    of a credit to the charge it undoes without pretending the charge
    happened twice.
    """
    total = transaction.amount if amount is None else amount

    if how is GroupBy.CATEGORY:
        if transaction.splits and amount is None:
            for split in transaction.splits:
                key, label = _category_key(split.category_id, labels)
                yield Part(key, label, split.amount, transaction)
            return
        key, label = _category_key(transaction.category_id, labels)
        yield Part(key, label, total, transaction)
        return

    if how is GroupBy.MERCHANT:
        if transaction.merchant_id is not None:
            key = f"#{transaction.merchant_id}"
            label = labels.merchants.get(transaction.merchant_id, transaction.merchant_raw)
        else:
            key, label = transaction.merchant_raw, transaction.merchant_raw or UNKNOWN_MERCHANT
        yield Part(key, label, total, transaction)
        return

    if how is GroupBy.TAG:
        for name in sorted(tags_of(transaction) or {UNTAGGED}):
            yield Part(name, name, total, transaction)
        return

    if how is GroupBy.ACCOUNT:
        account_id = transaction.account_id
        label = labels.accounts.get(account_id, UNKNOWN_ACCOUNT)
        yield Part(str(account_id), label, total, transaction)
        return

    if how is GroupBy.PROFILE:
        owner = labels.owners.get(transaction.account_id)
        if owner is None:
            yield Part("", NOBODY, total, transaction)
        else:
            yield Part(str(owner), labels.profiles.get(owner, NOBODY), total, transaction)
        return

    when = month_start(date_of(transaction, basis))
    yield Part(when.isoformat(), when.strftime("%B %Y"), total, transaction)


# ---------------------------------------------------------------------------
# Refunds
# ---------------------------------------------------------------------------


def attributions(
    transaction: Transaction, refunds: Matching | None
) -> list[tuple[Transaction, Money | None]]:
    """Which row each part of this one's money really belongs to.

    Usually itself, and `None` for the amount says exactly that: take
    the row whole, splits and all. A credit explained by an earlier
    charge hands that much to the charge instead, so a returned coat
    lands back on the category it was bought under rather than
    appearing as income.

    A refund of a *split* charge goes to the charge's own category and
    is not divided between the parts: nothing in the data says which
    part came back, and guessing would put money in a category the
    shop never heard of.
    """
    if refunds is None:
        return [(transaction, None)]
    found: list[tuple[Transaction, Money | None]] = [
        (refund.charge, refund.amount)
        for refund in refunds.refunds
        if refund.credit.identity_hash == transaction.identity_hash
    ]
    if not found:
        return [(transaction, None)]
    explained = sum((amount for _, amount in found if amount is not None), Money.zero())
    left = transaction.amount - explained
    if not left.is_zero:
        found.append((transaction, left))
    return found


# ---------------------------------------------------------------------------
# A report
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Line:
    """One group: what it came to, and the rows it came from."""

    key: str
    label: str
    amount: Money
    parts: tuple[Part, ...] = ()

    @property
    def count(self) -> int:
        """Transactions, not parts: a row split three ways is one row."""
        return len({part.transaction.identity_hash for part in self.parts})

    @property
    def rows(self) -> tuple[Transaction, ...]:
        seen: dict[str, Transaction] = {}
        for part in self.parts:
            seen.setdefault(part.transaction.identity_hash, part.transaction)
        return tuple(seen.values())

    def adds_up(self) -> bool:
        return self.amount == sum((part.amount for part in self.parts), Money.zero())


@dataclass(frozen=True, slots=True)
class Report:
    """A grouping, its lines, and whether it can be added up."""

    group_by: GroupBy
    basis: Basis
    lines: tuple[Line, ...] = ()
    period: Period | None = None
    counted: int = 0
    """Transactions that went into it, counted once each."""

    @property
    def total(self) -> Money:
        return sum((line.amount for line in self.lines), Money.zero())

    @property
    def ledger(self) -> Money:
        """The rows behind this report, each counted once.

        Not the same as `total` whenever a row lands in more than one
        line at its full amount, which is exactly what `is_exclusive`
        is about.
        """
        seen: dict[str, Transaction] = {}
        for line in self.lines:
            for part in line.parts:
                seen.setdefault(part.transaction.identity_hash, part.transaction)
        return sum((row.amount for row in seen.values()), Money.zero())

    @property
    def is_exclusive(self) -> bool:
        """Whether the lines add up to the ledger they came from.

        A question about the money, not about the rows. A split row
        appears in two lines and its *amount* is divided between them,
        so the total still holds; a row carrying two tags appears in
        two lines at its full amount, and the total is then double-
        counting. Only the second makes printing a total dishonest, and
        this is how a caller asks which kind of report it is holding
        rather than discovering it from a figure that looks wrong.
        """
        return self.total == self.ledger

    @property
    def is_empty(self) -> bool:
        return not self.lines

    def line(self, key: str) -> Line:
        for item in self.lines:
            if item.key == key:
                return item
        raise ReportError(f"no line for {key!r}")

    def adds_up(self) -> bool:
        """Whether every figure equals the rows behind it.

        The acceptance criterion of this package, available to a caller
        as well as to a test: a screen that can check itself can refuse
        to show a number it cannot justify.
        """
        return all(line.adds_up() for line in self.lines) and self.total == sum(
            (part.amount for line in self.lines for part in line.parts), Money.zero()
        )


def build(
    transactions: Iterable[Transaction],
    how: GroupBy,
    *,
    labels: Labels | None = None,
    basis: Basis = PURCHASE,
    period: Period | None = None,
    refunds: Matching | None = None,
    include_transfers: bool = False,
) -> Report:
    """Group a ledger, largest by magnitude first.

    Ordered by size rather than by name because a report is read to
    find where the money went, and the line that answers that would
    otherwise be somewhere in the middle of an alphabet.
    """
    names = labels if labels is not None else Labels()
    grouped: dict[str, list[Part]] = {}
    seen: set[str] = set()

    for row in transactions:
        if not include_transfers and not counts(row):
            continue
        if period is not None and date_of(row, basis) not in period:
            continue
        seen.add(row.identity_hash)
        for owner, amount in attributions(row, refunds):
            for part in parts_of(owner, how, labels=names, basis=basis, amount=amount):
                # The part is filed under the row it belongs to, and
                # carries the row the money actually came from, so a
                # drill-down shows the credit as well as the charge.
                grouped.setdefault(part.key, []).append(
                    Part(part.key, part.label, part.amount, row)
                )

    lines = [
        Line(
            key=key,
            label=parts[0].label,
            amount=sum((part.amount for part in parts), Money.zero()),
            parts=tuple(parts),
        )
        for key, parts in grouped.items()
    ]
    lines.sort(key=lambda line: (-abs(line.amount).agorot, line.label))
    return Report(how, basis, tuple(lines), period, len(seen))


def compare(earlier: Report, later: Report) -> list[tuple[str, Money, Money, Money]]:
    """The same grouping over two periods, line by line.

    Lines missing from one side count as nothing rather than being left
    out, because "we spent 900 on this last month and nothing this
    month" is the interesting row and dropping it is how a comparison
    flatters you.
    """
    if earlier.group_by is not later.group_by:
        raise ReportError("two reports grouped differently cannot be compared")
    keys = {line.key: line.label for line in (*earlier.lines, *later.lines)}
    found = []
    for key, label in keys.items():
        was = _amount_of(earlier, key)
        now = _amount_of(later, key)
        found.append((label, was, now, now - was))
    return sorted(found, key=lambda row: (-abs(row[3]).agorot, row[0]))


def _amount_of(report: Report, key: str) -> Money:
    for line in report.lines:
        if line.key == key:
            return line.amount
    return Money.zero()


def biggest(report: Report, *, limit: int = 8) -> tuple[list[Line], Money]:
    """The top lines and everything else as one figure.

    A chart with forty slices is not a chart. The remainder is returned
    rather than dropped, so the parts still add up to the total.
    """
    if limit < 1:
        raise ReportError("a report needs at least one line to show")
    head = list(report.lines[:limit])
    rest = sum((line.amount for line in report.lines[limit:]), Money.zero())
    return head, rest


def only_spending(report: Report) -> list[Line]:
    """The lines where money went out, which is what a chart wants."""
    return [line for line in report.lines if line.amount.is_negative]


__all__ = [
    "CHARGE",
    "NOBODY",
    "PURCHASE",
    "UNCATEGORISED",
    "UNKNOWN_ACCOUNT",
    "UNKNOWN_MERCHANT",
    "Basis",
    "GroupBy",
    "Labels",
    "Line",
    "Part",
    "Report",
    "ReportError",
    "attributions",
    "biggest",
    "build",
    "compare",
    "counts",
    "date_of",
    "only_spending",
    "parts_of",
]
