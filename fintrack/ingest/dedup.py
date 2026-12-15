"""Is this row already in the ledger?

Both ways of getting this wrong are silent, and that is what makes it the
hinge of the whole import story.

Too loose, and two genuine ₪14 coffees bought on the same morning collapse
into one. The user's spending is understated by ₪14 they will never find,
because nothing on screen says a row was dropped.

Too tight, and re-importing a statement that overlaps the last one by three
weeks duplicates three weeks of spending. Their November doubles, and the
cause is three screens away from the symptom.

So this module refuses to guess. It answers one of three things about every
incoming row, and the third answer is the important one:

* **New** - nothing stored matches it, and nothing stored resembles it.
* **Duplicate** - the store already holds this exact row at this occurrence.
* **Needs review** - it could be either, and a person should look.

Rows needing review are *held back*, not imported and not discarded. That is
the whole design: an import that is unsure says so, instead of picking the
answer that happens to be easier to implement.

What makes the counting work is `occurrence_index` (`core/identity.py`): the
first, second and third identical rows inside one file get 0, 1 and 2. A
statement never lists the same charge twice, so two identical rows in one file
are two purchases. Two identical rows across two files usually are not.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import date
from enum import StrEnum
from typing import Any, Final, Protocol

from fintrack.core.dates import Period
from fintrack.core.identity import assign_occurrence_indexes
from fintrack.core.models import Transaction
from fintrack.core.money import Money

WINDOW_LIMIT: Final = 50_000
"""How many stored rows a date-range window may hold before a database-backed
index gives up on loading it and goes back to asking per row. Both paths give
the same answers; this one is a trade of memory for queries."""


class Verdict(StrEnum):
    """What we concluded about one incoming row."""

    NEW = "new"
    DUPLICATE = "duplicate"
    NEEDS_REVIEW = "needs_review"


@dataclass(frozen=True, slots=True)
class StoredRow:
    """The part of an already-stored transaction deduplication needs.

    Deliberately not a `Transaction`: the comparison uses five fields, and
    carrying the whole row would mean an index has to load categories, splits
    and tags it will never look at.
    """

    account_id: int
    identity_hash: str
    occurrence_index: int
    purchase_date: date
    amount: Money
    merchant_raw: str
    transaction_id: int | None = None

    @classmethod
    def of(cls, transaction: Transaction) -> StoredRow:
        return cls(
            account_id=transaction.account_id,
            identity_hash=transaction.identity_hash,
            occurrence_index=transaction.occurrence_index,
            purchase_date=transaction.purchase_date,
            amount=transaction.amount,
            merchant_raw=transaction.merchant_raw,
            transaction_id=transaction.id,
        )

    @property
    def slot(self) -> tuple[int, str, int]:
        """What makes this row unique in the database."""
        return (self.account_id, self.identity_hash, self.occurrence_index)


class ExistingIndex(Protocol):
    """What deduplication needs to know about what is already stored.

    A protocol rather than the repository itself, so the classifier can be
    tested against a handful of rows in memory without a database, and so a
    preview can run against a cached view without holding a connection open.
    """

    def contains(self, account_id: int, identity_hash: str, occurrence_index: int) -> bool:
        """Is that exact slot taken?"""
        ...

    def occurrences(self, account_id: int, identity_hash: str) -> int:
        """How many rows with this identity are stored, gaps and all."""
        ...

    def resemblances(
        self, account_id: int, purchase_date: date, amount: Money
    ) -> Sequence[StoredRow]:
        """Stored rows with the same account, day and amount.

        This is how a restated description is caught. If a bank rewrites
        `SUPER PHARM 042` as `SUPERPHARM REHOVOT` on a later statement, the
        identity hash changes and the row looks new - but a charge for exactly
        the same amount on exactly the same day is worth a second look.
        """
        ...

    def window(self, account_id: int, start: date, end: date) -> ExistingIndex:
        """An index for one account over one span of purchase dates.

        A declaration by the caller: every question after this is about that
        account and that range, so an index backed by a database may answer
        them from one query instead of one per row. Everything that could
        match an incoming file is inside the window by definition - the
        identity hash contains the purchase date, and so does resemblance.

        Returning `self` is always correct and is what the in-memory
        implementations do.
        """
        ...


# ---------------------------------------------------------------------------
# Two implementations
# ---------------------------------------------------------------------------


class EmptyIndex:
    """Nothing is stored. The first import of a new database."""

    def contains(self, account_id: int, identity_hash: str, occurrence_index: int) -> bool:
        return False

    def occurrences(self, account_id: int, identity_hash: str) -> int:
        return 0

    def resemblances(
        self, account_id: int, purchase_date: date, amount: Money
    ) -> Sequence[StoredRow]:
        return ()

    def window(self, account_id: int, start: date, end: date) -> ExistingIndex:
        return self


class InMemoryIndex:
    """An index over rows already in hand.

    Used by tests, and by a preview that has already loaded the affected date
    range rather than querying per row.
    """

    def __init__(self, rows: Iterable[StoredRow] = ()) -> None:
        self._slots: set[tuple[int, str, int]] = set()
        self._counts: Counter[tuple[int, str]] = Counter()
        self._by_shape: dict[tuple[int, str, int], list[StoredRow]] = {}
        for row in rows:
            self.add(row)

    @classmethod
    def of(cls, transactions: Iterable[Transaction]) -> InMemoryIndex:
        return cls(StoredRow.of(t) for t in transactions)

    def add(self, row: StoredRow) -> None:
        self._slots.add(row.slot)
        self._counts[(row.account_id, row.identity_hash)] += 1
        shape = (row.account_id, row.purchase_date.isoformat(), row.amount.agorot)
        self._by_shape.setdefault(shape, []).append(row)

    def contains(self, account_id: int, identity_hash: str, occurrence_index: int) -> bool:
        return (account_id, identity_hash, occurrence_index) in self._slots

    def occurrences(self, account_id: int, identity_hash: str) -> int:
        return self._counts[(account_id, identity_hash)]

    def resemblances(
        self, account_id: int, purchase_date: date, amount: Money
    ) -> Sequence[StoredRow]:
        return tuple(self._by_shape.get((account_id, purchase_date.isoformat(), amount.agorot), ()))

    def window(self, account_id: int, start: date, end: date) -> ExistingIndex:
        return self

    def __len__(self) -> int:
        return len(self._slots)


class RepositoryIndex:
    """An index that asks the database.

    Takes the transaction repository rather than the whole set, so nothing
    here can reach the rest of the schema.
    """

    def __init__(self, transactions: Any) -> None:
        self._repo = transactions

    def contains(self, account_id: int, identity_hash: str, occurrence_index: int) -> bool:
        exists: bool = self._repo.exists(account_id, identity_hash, occurrence_index)
        return exists

    def occurrences(self, account_id: int, identity_hash: str) -> int:
        count: int = self._repo.occurrence_count(account_id, identity_hash)
        return count

    def resemblances(
        self, account_id: int, purchase_date: date, amount: Money
    ) -> Sequence[StoredRow]:
        from fintrack.storage.repositories import TransactionFilter

        found = self._repo.page(
            TransactionFilter(
                account_ids=(account_id,),
                period=Period(start=purchase_date, end=purchase_date),
                date_basis="purchase",
                amount_min=amount,
                amount_max=amount,
            ),
            limit=50,
        )
        return tuple(StoredRow.of(t) for t in found)

    def window(self, account_id: int, start: date, end: date) -> ExistingIndex:
        """Load the whole affected range at once, if it is small enough.

        Measured, not guessed. Classifying 5,000 new rows against a ledger of
        5,000 asks `resemblances` 5,000 times, because every row misses the
        exact-identity check and goes on to the second pass. One query per row
        took **10.2 seconds** against a 3-second budget; one query for the
        range takes a fraction of a second, and the rows that come back are
        exactly the ones those 5,000 queries would have returned between them.

        Beyond `WINDOW_LIMIT` rows the window is not loaded and the per-row
        queries stand. A file spanning five years of a busy account would
        otherwise pull the ledger into memory to save time it does not need
        saving - and the per-row path is correct, only slower.
        """
        from fintrack.storage.repositories import TransactionFilter

        criteria = TransactionFilter(
            account_ids=(account_id,),
            period=Period(start=start, end=end),
            date_basis="purchase",
        )
        held = self._repo.count(criteria)
        if held > WINDOW_LIMIT:
            return self
        if held == 0:
            return EmptyIndex()
        return InMemoryIndex.of(self._repo.page(criteria, limit=held))


# ---------------------------------------------------------------------------
# The verdict
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Classified:
    """One incoming row, with its occurrence index set and its verdict."""

    transaction: Transaction
    verdict: Verdict
    reason: str
    resembles: StoredRow | None = None

    @property
    def is_new(self) -> bool:
        return self.verdict is Verdict.NEW

    def __str__(self) -> str:
        where = f"row {self.transaction.source_row}" if self.transaction.source_row else "a row"
        return f"{where}: {self.verdict} - {self.reason}"


@dataclass(frozen=True, slots=True)
class DedupResult:
    """What an import would do, before it does any of it."""

    rows: tuple[Classified, ...] = ()

    @property
    def new(self) -> tuple[Classified, ...]:
        return tuple(r for r in self.rows if r.verdict is Verdict.NEW)

    @property
    def duplicates(self) -> tuple[Classified, ...]:
        return tuple(r for r in self.rows if r.verdict is Verdict.DUPLICATE)

    @property
    def needs_review(self) -> tuple[Classified, ...]:
        return tuple(r for r in self.rows if r.verdict is Verdict.NEEDS_REVIEW)

    @property
    def to_import(self) -> tuple[Transaction, ...]:
        """The rows an import would write.

        Rows needing review are **not** here. They are held for the user, who
        is the only one who can tell a third coffee from a restated one.
        """
        return tuple(r.transaction for r in self.rows if r.verdict is Verdict.NEW)

    def summary(self) -> str:
        return (
            f"{len(self.new)} new, "
            f"{len(self.duplicates)} already imported, "
            f"{len(self.needs_review)} need review"
        )


def classify(transactions: Sequence[Transaction], existing: ExistingIndex) -> DedupResult:
    """Decide, for every incoming row, whether the ledger already has it.

    Two passes, because the second depends on the whole of the first. The
    resemblance check has to know which stored rows were already accounted
    for by an exact match, or every import would flag rows it had just
    recognised.
    """
    rows = list(transactions)
    indexes = assign_occurrence_indexes([t.identity_hash for t in rows])
    in_file = Counter(t.identity_hash for t in rows)

    placed = [replace(t, occurrence_index=i) for t, i in zip(rows, indexes, strict=True)]

    # Pass one: exact identity. Also records which stored slots this file
    # explains, so pass two does not flag them as unaccounted for.
    verdicts: list[Classified | None] = []
    claimed: set[tuple[int, str, int]] = set()

    for transaction in placed:
        key = (transaction.account_id, transaction.identity_hash)
        slot = (*key, transaction.occurrence_index)

        if not existing.contains(*slot):
            verdicts.append(None)  # a candidate for pass two
            continue

        stored = existing.occurrences(*key)
        here = in_file[transaction.identity_hash]
        if here >= stored:
            claimed.add(slot)
            verdicts.append(
                Classified(
                    transaction,
                    Verdict.DUPLICATE,
                    "already imported, and this file lists every copy of it that is stored",
                )
            )
        else:
            # The file shows fewer of these identical charges than are stored.
            # This row might be one of them, or it might be a further one, and
            # nothing in the data says which.
            claimed.add(slot)
            verdicts.append(
                Classified(
                    transaction,
                    Verdict.NEEDS_REVIEW,
                    f"the ledger holds {stored} identical charges and this file lists "
                    f"{here}, so this row could be one of them or another one",
                )
            )

    # Pass two: rows with no exact match. A stored row of the same shape that
    # nothing else in this file explains means the description may have been
    # restated, so the row is held rather than added.
    spent: set[tuple[int, str, int]] = set()
    result: list[Classified] = []

    for transaction, verdict in zip(placed, verdicts, strict=True):
        if verdict is not None:
            result.append(verdict)
            continue

        unexplained = [
            row
            for row in existing.resemblances(
                transaction.account_id, transaction.purchase_date, transaction.amount
            )
            if row.identity_hash != transaction.identity_hash
            and row.slot not in claimed
            and row.slot not in spent
        ]
        if unexplained:
            match = unexplained[0]
            spent.add(match.slot)
            result.append(
                Classified(
                    transaction,
                    Verdict.NEEDS_REVIEW,
                    f"same account, day and amount as a stored charge described as "
                    f"{match.merchant_raw!r}; this may be that charge restated",
                    resembles=match,
                )
            )
        else:
            result.append(Classified(transaction, Verdict.NEW, "nothing stored matches it"))

    return DedupResult(tuple(result))
