"""Tags, and reporting over one as though it were a category.

"What did the trip cost" crosses flights, hotels, food and a hire car,
and no category answers it. A tag does: it is a second, overlapping way
to group the same rows, and the point of this module is that a report
over a tag is as trustworthy as a report over a category.

**A tag total is the sum of its transactions, and splits do not change
it.** A split divides a transaction between categories; it does not
divide it between tags, because the tag is on the transaction. So a
tagged transaction of 212.40 contributes 212.40 whether it is split
three ways or not at all, and the test for that is the acceptance
criterion of this package.

**Where splits do matter is the breakdown.** Asking what the trip cost
*by category* has to attribute each split portion to its own category,
exactly as a category report does - otherwise a split hotel bill shows
up entirely under whatever the parent row happens to say.

**Tags overlap on purpose, so their totals do not add up to the ledger.**
A row tagged `trip` and `work` is counted once under each, and a report
that summed every tag would double it. That is not a bug to be fixed by
dividing the row between its tags - a row is not half a trip - it is a
fact about tags, and `TagReport.is_exclusive` is how a caller asks
whether this particular set of tags happens not to overlap.

**Names are compared without their case or their hash.** The interface
writes `#trip`, so somebody typing that back is typing the tag they are
looking at; `Trip` and `trip` are one tag, and the first spelling seen
is the one shown. Renaming and merging are both here, because merging is
renaming where the destination already exists and nothing good comes of
treating them as two features.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Final

from fintrack.core.models import Transaction
from fintrack.core.money import Money

HASH: Final = "#"
UNTAGGED: Final = "untagged"
"""The bucket for rows carrying no tag at all. A name rather than `None`
so that a report can be read without a special case, and one nobody can
collide with by accident: a tag typed as `untagged` folds onto it and
means the same thing."""

UNCATEGORISED: Final = "Uncategorised"


class TagError(ValueError):
    """A tag that cannot be used as given."""


def canonical(name: str) -> str:
    """The comparable form of a tag name: no hash, no edges, no case.

    Used for deciding whether two names are the same tag. What a person
    sees is `display_of`, which keeps the spelling they typed.
    """
    return " ".join(name.strip().lstrip(HASH).split()).casefold()


def display_of(name: str) -> str:
    """The name as written, tidied but not folded."""
    return " ".join(name.strip().lstrip(HASH).split())


def is_usable(name: str) -> bool:
    return bool(canonical(name))


def tags_of(transaction: Transaction) -> frozenset[str]:
    """The canonical tags on a row, which is how they are compared."""
    return frozenset(canonical(tag) for tag in transaction.tags if is_usable(tag))


def carries(transaction: Transaction, tag: str) -> bool:
    return canonical(tag) in tags_of(transaction)


# ---------------------------------------------------------------------------
# Totals
# ---------------------------------------------------------------------------


def total_for(tag: str, transactions: Iterable[Transaction]) -> Money:
    """What this tag cost.

    The sum of the whole transactions carrying it. A split transaction
    counts once, for its whole amount: the split divides it between
    categories and the tag is on the row.
    """
    wanted = canonical(tag)
    return sum((item.amount for item in transactions if wanted in tags_of(item)), Money.zero())


def count_for(tag: str, transactions: Iterable[Transaction]) -> int:
    wanted = canonical(tag)
    return sum(1 for item in transactions if wanted in tags_of(item))


def totals(transactions: Iterable[Transaction]) -> dict[str, Money]:
    """Every tag and what it cost, plus `untagged` for the rest.

    A row with two tags appears under both, at its full amount, so these
    do not sum to the ledger. See the module docstring.
    """
    found: dict[str, Money] = {}
    for item in transactions:
        names = tags_of(item) or {UNTAGGED}
        for name in names:
            found[name] = found.get(name, Money.zero()) + item.amount
    return found


def by_category(
    tag: str,
    transactions: Iterable[Transaction],
    *,
    names: Mapping[int, str] | None = None,
) -> dict[str, Money]:
    """What this tag cost, broken down the way a category report would.

    Split portions are attributed to their own categories. This is the
    only place a split changes a tag's answer, and it is the place it
    has to: a hotel bill split between `accommodation` and `food` is two
    lines of the trip, not one.
    """
    wanted = canonical(tag)
    labels = names or {}
    found: dict[str, Money] = {}

    def add(category_id: int | None, amount: Money) -> None:
        label = labels.get(category_id, UNCATEGORISED) if category_id is not None else UNCATEGORISED
        found[label] = found.get(label, Money.zero()) + amount

    for item in transactions:
        if wanted not in tags_of(item):
            continue
        if item.splits:
            for split in item.splits:
                add(split.category_id, split.amount)
        else:
            add(item.category_id, item.amount)
    return found


# ---------------------------------------------------------------------------
# A report over several tags at once
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TagReport:
    """What a set of tags cost, and whether the answer can be added up."""

    amounts: Mapping[str, Money]
    counts: Mapping[str, int]
    rows: int
    """How many transactions went into it, counted once each."""

    @property
    def tags(self) -> tuple[str, ...]:
        """Biggest by magnitude first, then by name."""
        return tuple(sorted(self.amounts, key=lambda tag: (-abs(self.amounts[tag]).agorot, tag)))

    @property
    def total(self) -> Money:
        """The sum of the tag lines, which is not the ledger total unless
        the tags happen not to overlap - see `is_exclusive`."""
        return sum(self.amounts.values(), Money.zero())

    @property
    def is_exclusive(self) -> bool:
        """Whether every row carried exactly one of these tags.

        When it is true the lines add up and a total is honest. When it
        is false the caller should not print one, and this is how it
        knows rather than guessing.
        """
        return sum(self.counts.values()) == self.rows


def report(transactions: Sequence[Transaction]) -> TagReport:
    amounts = totals(transactions)
    counts: dict[str, int] = {}
    for item in transactions:
        for name in tags_of(item) or {UNTAGGED}:
            counts[name] = counts.get(name, 0) + 1
    return TagReport(amounts, counts, len(transactions))


# ---------------------------------------------------------------------------
# Renaming and merging
# ---------------------------------------------------------------------------


def renamed(transaction: Transaction, old: str, new: str) -> Transaction:
    """One row with a tag renamed. Returns the row unchanged if it had none.

    A rename onto a tag the row already carries is a merge of one row:
    the set absorbs it, which is the whole of what merging is.
    """
    source, target = canonical(old), canonical(new)
    if not target:
        raise TagError("a tag needs a name to be renamed to")
    if source == target:
        return transaction
    if source not in tags_of(transaction):
        return transaction
    kept = [tag for tag in transaction.tags if canonical(tag) != source]
    return replace(transaction, tags=frozenset([*kept, display_of(new)]))


def rename_all(transactions: Iterable[Transaction], old: str, new: str) -> list[Transaction]:
    return [renamed(item, old, new) for item in transactions]


def merged(
    transactions: Iterable[Transaction], sources: Sequence[str], into: str
) -> list[Transaction]:
    """Fold several tags into one.

    Merging is renaming where the destination already exists, so it is
    the same operation applied in turn - and a row that carried two of
    the sources ends up carrying the destination once, because a set is
    a set. That property is what makes merging safe to repeat.
    """
    if not is_usable(into):
        raise TagError("a merge needs a tag to merge into")
    rows = list(transactions)
    for source in sources:
        # No guard against merging a tag into itself: `renamed` already
        # returns the row untouched when the two names fold together,
        # and a second check here was indistinguishable from no check.
        rows = rename_all(rows, source, into)
    return rows


def names_in(transactions: Iterable[Transaction]) -> list[str]:
    """Every tag in use, by its displayed spelling, alphabetically.

    The first spelling seen wins, so a tag typed `Trip` once and `trip`
    twice is shown the way it was first written rather than the way it
    was last.
    """
    seen: dict[str, str] = {}
    for item in transactions:
        for tag in item.tags:
            if is_usable(tag):
                seen.setdefault(canonical(tag), display_of(tag))
    return [seen[key] for key in sorted(seen)]


__all__ = [
    "HASH",
    "UNCATEGORISED",
    "UNTAGGED",
    "TagError",
    "TagReport",
    "by_category",
    "canonical",
    "carries",
    "count_for",
    "display_of",
    "is_usable",
    "merged",
    "names_in",
    "rename_all",
    "renamed",
    "report",
    "tags_of",
    "total_for",
    "totals",
]
