"""Tests for fintrack.ingest.dedup (work package S14).

Every test here is written as a situation a real import produces, because the
failures this module exists to prevent are both invisible: a dropped row
understates spending by an amount nobody notices, and a duplicated statement
overstates it three screens away from the cause.

The four acceptance cases from the build plan are marked as such. The rest
are the edges found while building it, including two the plan did not
anticipate: a deleted row being re-imported, and a resemblance that a later
row in the same file already explains.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest

from fintrack.core.identity import identity_hash
from fintrack.core.models import Account, AccountKind, Transaction
from fintrack.core.money import Money
from fintrack.ingest.dedup import (
    Classified,
    DedupResult,
    EmptyIndex,
    InMemoryIndex,
    RepositoryIndex,
    StoredRow,
    Verdict,
    classify,
)
from fintrack.ingest.normalize import normalise
from fintrack.ingest.readers.base import RawRow
from fintrack.ingest.templates import ColumnMap, Template
from fintrack.storage.crypto import KdfParams
from fintrack.storage.db import Database
from fintrack.storage.repositories import Repositories

ACCOUNT = 1

STATEMENT = Template(
    id="statement",
    name="A plain statement",
    columns=ColumnMap(purchase_date=0, merchant=1, amount=2),
    date_format="%d/%m/%Y",
)


def txn(
    day: int,
    merchant: str,
    amount: str,
    *,
    account_id: int = ACCOUNT,
    source_row: int = 1,
) -> Transaction:
    """One transaction as normalisation would have produced it."""
    purchase = date(2026, 11, day)
    money = Money.parse(amount)
    return Transaction(
        account_id=account_id,
        purchase_date=purchase,
        charge_date=purchase,
        amount=money,
        merchant_raw=merchant,
        identity_hash=identity_hash(
            purchase_date=purchase,
            amount=money,
            merchant_raw=merchant,
            account_ref=str(account_id),
        ),
        dates_are_same_source=True,
        source_row=source_row,
    )


def stored(*transactions: Transaction) -> InMemoryIndex:
    """A ledger holding exactly these rows, with occurrence indexes assigned
    the way an earlier import would have left them."""
    index = InMemoryIndex()
    seen: dict[str, int] = {}
    for transaction in transactions:
        position = seen.get(transaction.identity_hash, 0)
        seen[transaction.identity_hash] = position + 1
        index.add(
            StoredRow(
                account_id=transaction.account_id,
                identity_hash=transaction.identity_hash,
                occurrence_index=position,
                purchase_date=transaction.purchase_date,
                amount=transaction.amount,
                merchant_raw=transaction.merchant_raw,
                transaction_id=100 + len(index),
            )
        )
    return index


def verdicts(result: DedupResult) -> list[Verdict]:
    return [row.verdict for row in result.rows]


# ---------------------------------------------------------------------------
# The four acceptance cases
# ---------------------------------------------------------------------------


def test_two_genuine_coffees_on_the_same_day_both_import() -> None:
    """Acceptance case one.

    A statement never lists the same charge twice, so two identical rows in
    one file are two purchases. Collapsing them would understate the month by
    ₪14 with nothing on screen to say so.
    """
    file = [txn(20, "AROMA", "-14.00", source_row=1), txn(20, "AROMA", "-14.00", source_row=2)]
    result = classify(file, EmptyIndex())

    assert verdicts(result) == [Verdict.NEW, Verdict.NEW]
    assert [t.occurrence_index for t in result.to_import] == [0, 1]
    assert len(result.to_import) == 2


def test_re_importing_the_same_file_adds_nothing() -> None:
    """Acceptance case two."""
    file = [txn(20, "AROMA", "-14.00"), txn(21, "SUPER PHARM 042", "-142.90")]
    result = classify(file, stored(*file))

    assert verdicts(result) == [Verdict.DUPLICATE, Verdict.DUPLICATE]
    assert result.to_import == ()


def test_re_importing_a_file_with_repeats_adds_nothing() -> None:
    """The same, with the two coffees in it. This is where a naive
    implementation adds one of them every time."""
    file = [
        txn(20, "AROMA", "-14.00", source_row=1),
        txn(20, "AROMA", "-14.00", source_row=2),
        txn(21, "PAZ 442", "-310.55", source_row=3),
    ]
    result = classify(file, stored(*file))

    assert verdicts(result) == [Verdict.DUPLICATE] * 3
    assert result.to_import == ()


def test_an_overlapping_statement_adds_only_the_new_rows() -> None:
    """Acceptance case three.

    November's statement was imported. December's repeats the last ten days
    of it and carries three weeks nobody has seen.
    """
    already = [txn(20, "AROMA", "-14.00"), txn(21, "SUPER PHARM 042", "-142.90")]
    overlapping = [
        txn(20, "AROMA", "-14.00", source_row=1),
        txn(21, "SUPER PHARM 042", "-142.90", source_row=2),
        txn(25, "RAMI LEVY", "-233.10", source_row=3),
        txn(26, "PAZ 442", "-310.55", source_row=4),
    ]
    result = classify(overlapping, stored(*already))

    assert verdicts(result) == [
        Verdict.DUPLICATE,
        Verdict.DUPLICATE,
        Verdict.NEW,
        Verdict.NEW,
    ]
    assert [t.merchant_raw for t in result.to_import] == ["RAMI LEVY", "PAZ 442"]


def test_a_restated_description_goes_to_review_not_silently_in_or_out() -> None:
    """Acceptance case four.

    The bank rewrites `SUPER PHARM 042` as `SUPERPHARM REHOVOT` on the next
    statement. The identity hash changes, so the row looks new - but a charge
    for the same amount on the same day is worth a person's attention, and
    neither adding it nor dropping it is defensible without one.
    """
    already = txn(21, "SUPER PHARM 042", "-142.90")
    restated = txn(21, "SUPERPHARM REHOVOT", "-142.90")

    result = classify([restated], stored(already))

    assert verdicts(result) == [Verdict.NEEDS_REVIEW]
    assert result.to_import == ()
    assert result.rows[0].resembles is not None
    assert result.rows[0].resembles.merchant_raw == "SUPER PHARM 042"
    assert "restated" in result.rows[0].reason


# ---------------------------------------------------------------------------
# The control for the restated case
# ---------------------------------------------------------------------------


def test_a_resemblance_already_explained_by_an_exact_match_is_not_flagged() -> None:
    """The control, and the reason classification needs two passes.

    Here the file contains the stored row *and* a genuinely different charge
    for the same amount on the same day. The stored row is accounted for, so
    the second row is new rather than a possible restatement. Without this,
    every import would flag rows it had just recognised.
    """
    already = txn(21, "SUPER PHARM 042", "-142.90")
    file = [
        txn(21, "SUPER PHARM 042", "-142.90", source_row=1),
        txn(21, "SHUFERSAL DEAL", "-142.90", source_row=2),
    ]
    result = classify(file, stored(already))

    assert verdicts(result) == [Verdict.DUPLICATE, Verdict.NEW]


def test_a_different_amount_on_the_same_day_is_not_a_resemblance() -> None:
    already = txn(21, "SUPER PHARM 042", "-142.90")
    result = classify([txn(21, "SUPERPHARM REHOVOT", "-142.91")], stored(already))
    assert verdicts(result) == [Verdict.NEW]


def test_the_same_amount_on_a_different_day_is_not_a_resemblance() -> None:
    already = txn(21, "SUPER PHARM 042", "-142.90")
    result = classify([txn(22, "SUPERPHARM REHOVOT", "-142.90")], stored(already))
    assert verdicts(result) == [Verdict.NEW]


def test_a_resemblance_in_another_account_is_not_a_resemblance() -> None:
    """The same charge on two cards is two charges."""
    already = txn(21, "SUPER PHARM 042", "-142.90", account_id=1)
    result = classify([txn(21, "SUPERPHARM REHOVOT", "-142.90", account_id=2)], stored(already))
    assert verdicts(result) == [Verdict.NEW]


def test_one_stored_row_is_worth_at_most_one_review() -> None:
    """Three new charges of the same shape against one unexplained stored row
    should ask one question, not three."""
    already = txn(21, "SUPER PHARM 042", "-142.90")
    file = [
        txn(21, "SUPERPHARM REHOVOT", "-142.90", source_row=1),
        txn(21, "SHUFERSAL DEAL", "-142.90", source_row=2),
        txn(21, "RAMI LEVY", "-142.90", source_row=3),
    ]
    result = classify(file, stored(already))

    assert verdicts(result) == [Verdict.NEEDS_REVIEW, Verdict.NEW, Verdict.NEW]
    assert len(result.needs_review) == 1


# ---------------------------------------------------------------------------
# Ambiguous occurrence counts
# ---------------------------------------------------------------------------


def test_a_file_showing_fewer_repeats_than_are_stored_asks() -> None:
    """The genuinely unresolvable case, and why the third verdict exists.

    Two identical coffees are stored. A later statement lists one. Nothing in
    the data says whether that is one of the two already there or a third
    coffee on the same day, so the import asks instead of choosing.
    """
    already = [txn(20, "AROMA", "-14.00"), txn(20, "AROMA", "-14.00")]
    result = classify([txn(20, "AROMA", "-14.00")], stored(*already))

    assert verdicts(result) == [Verdict.NEEDS_REVIEW]
    assert "could be one of them" in result.rows[0].reason
    assert result.to_import == ()


def test_a_file_showing_as_many_repeats_as_are_stored_does_not_ask() -> None:
    """The control. If asking fired here it would fire on every re-import of
    a statement containing any repeated charge, which is most of them."""
    already = [txn(20, "AROMA", "-14.00"), txn(20, "AROMA", "-14.00")]
    file = [
        txn(20, "AROMA", "-14.00", source_row=1),
        txn(20, "AROMA", "-14.00", source_row=2),
    ]
    assert verdicts(classify(file, stored(*already))) == [Verdict.DUPLICATE, Verdict.DUPLICATE]


def test_a_third_identical_charge_in_a_fuller_statement_is_added() -> None:
    """Two are stored, the file lists three: the third is new."""
    already = [txn(20, "AROMA", "-14.00"), txn(20, "AROMA", "-14.00")]
    file = [txn(20, "AROMA", "-14.00", source_row=i) for i in (1, 2, 3)]
    result = classify(file, stored(*already))

    assert verdicts(result) == [Verdict.DUPLICATE, Verdict.DUPLICATE, Verdict.NEW]
    assert result.to_import[0].occurrence_index == 2


def test_a_deleted_row_can_be_imported_again() -> None:
    """Found while building this, not in the plan.

    A user deletes the first of two identical coffees, then re-imports the
    statement. The slot at index 0 is free, so the row comes back - which is
    what deleting-then-reimporting is *for*. Counting from the highest stored
    index instead of the occupied slots would have silently refused it.
    """
    index = InMemoryIndex()
    coffee = txn(20, "AROMA", "-14.00")
    index.add(
        StoredRow(
            account_id=ACCOUNT,
            identity_hash=coffee.identity_hash,
            occurrence_index=1,  # index 0 was deleted
            purchase_date=coffee.purchase_date,
            amount=coffee.amount,
            merchant_raw=coffee.merchant_raw,
        )
    )
    file = [
        txn(20, "AROMA", "-14.00", source_row=1),
        txn(20, "AROMA", "-14.00", source_row=2),
    ]
    result = classify(file, index)

    assert verdicts(result) == [Verdict.NEW, Verdict.DUPLICATE]
    assert result.to_import[0].occurrence_index == 0


# ---------------------------------------------------------------------------
# The result object
# ---------------------------------------------------------------------------


def test_rows_needing_review_are_held_back_not_imported() -> None:
    already = txn(21, "SUPER PHARM 042", "-142.90")
    file = [
        txn(21, "SUPERPHARM REHOVOT", "-142.90", source_row=1),
        txn(25, "RAMI LEVY", "-233.10", source_row=2),
    ]
    result = classify(file, stored(already))

    assert len(result.rows) == 2
    assert len(result.to_import) == 1
    assert result.to_import[0].merchant_raw == "RAMI LEVY"


def test_the_groups_partition_the_rows() -> None:
    already = [txn(20, "AROMA", "-14.00")]
    file = [
        txn(20, "AROMA", "-14.00", source_row=1),
        txn(20, "CAFE CAFE", "-14.00", source_row=2),
        txn(25, "RAMI LEVY", "-233.10", source_row=3),
    ]
    result = classify(file, stored(*already))

    assert len(result.new) + len(result.duplicates) + len(result.needs_review) == len(result.rows)


def test_a_summary_reads_as_a_sentence() -> None:
    already = txn(21, "SUPER PHARM 042", "-142.90")
    file = [
        txn(21, "SUPER PHARM 042", "-142.90", source_row=1),
        txn(25, "RAMI LEVY", "-233.10", source_row=2),
    ]
    text = classify(file, stored(already)).summary()
    assert text == "1 new, 1 already imported, 0 need review"


def test_a_classified_row_names_its_source_row() -> None:
    result = classify([txn(20, "AROMA", "-14.00", source_row=47)], EmptyIndex())
    assert str(result.rows[0]).startswith("row 47")
    assert result.rows[0].is_new


def test_an_empty_file_classifies_to_nothing() -> None:
    result = classify([], EmptyIndex())
    assert result.rows == ()
    assert result.to_import == ()
    assert result.summary() == "0 new, 0 already imported, 0 need review"


def test_classification_never_alters_anything_but_the_occurrence_index() -> None:
    original = txn(20, "AROMA", "-14.00", source_row=5)
    result = classify([original], EmptyIndex())
    placed = result.rows[0].transaction

    assert placed.occurrence_index == 0
    assert placed.identity_hash == original.identity_hash
    assert placed.amount == original.amount
    assert placed.merchant_raw == original.merchant_raw
    assert placed.source_row == original.source_row


# ---------------------------------------------------------------------------
# Straight from normalisation
# ---------------------------------------------------------------------------


def test_a_whole_file_goes_from_raw_rows_to_a_verdict() -> None:
    """The two halves joined, which is what S15 will do for real."""
    rows = [
        RawRow(source_row=2, cells=("20/11/2026", "AROMA", "-14.00")),
        RawRow(source_row=3, cells=("20/11/2026", "AROMA", "-14.00")),
        RawRow(source_row=4, cells=("21/11/2026", "SUPER PHARM 042", "-142.90")),
    ]
    first = normalise(rows, STATEMENT, account_id=ACCOUNT)
    assert first.row_count == 3

    opening = classify(first.transactions, EmptyIndex())
    assert verdicts(opening) == [Verdict.NEW] * 3

    # The same file again, with everything it added already stored.
    again = classify(
        normalise(rows, STATEMENT, account_id=ACCOUNT).transactions,
        InMemoryIndex.of(opening.to_import),
    )
    assert verdicts(again) == [Verdict.DUPLICATE] * 3
    assert again.to_import == ()


# ---------------------------------------------------------------------------
# Against a real database
# ---------------------------------------------------------------------------

FAST = KdfParams(time_cost=1, memory_cost=8, parallelism=1)


@pytest.fixture
def repos(tmp_path: Path) -> Iterator[Repositories]:
    db, _ = Database.create(tmp_path / "Dedup.fintrack", "pass", params=FAST)
    yield Repositories(db)
    db.close()


def test_the_repository_index_gives_the_same_answers(repos: Repositories) -> None:
    """The in-memory index is what the other tests use, so it had better
    agree with the one that queries SQL."""
    account = repos.accounts.add(
        Account(name="Visa", kind=AccountKind.CARD, opening_date=date(2026, 1, 1), charge_day=10)
    )
    assert account.id is not None

    first_file = [
        txn(20, "AROMA", "-14.00", account_id=account.id, source_row=1),
        txn(20, "AROMA", "-14.00", account_id=account.id, source_row=2),
        txn(21, "SUPER PHARM 042", "-142.90", account_id=account.id, source_row=3),
    ]
    opening = classify(first_file, RepositoryIndex(repos.transactions))
    assert verdicts(opening) == [Verdict.NEW] * 3
    repos.transactions.add_many(opening.to_import)

    # Re-importing the same file now adds nothing.
    again = classify(first_file, RepositoryIndex(repos.transactions))
    assert verdicts(again) == [Verdict.DUPLICATE] * 3

    # And a restated description is held for review, not added.
    restated = [txn(21, "SUPERPHARM REHOVOT", "-142.90", account_id=account.id)]
    review = classify(restated, RepositoryIndex(repos.transactions))
    assert verdicts(review) == [Verdict.NEEDS_REVIEW]
    assert review.rows[0].resembles is not None
    assert review.rows[0].resembles.transaction_id is not None


def test_the_repository_counts_rows_rather_than_indexes(repos: Repositories) -> None:
    """`occurrence_count` is not `max_occurrence_index() + 1`, and a deleted
    row is what makes the difference."""
    account = repos.accounts.add(
        Account(name="Visa", kind=AccountKind.CARD, opening_date=date(2026, 1, 1), charge_day=10)
    )
    assert account.id is not None

    file = [
        txn(20, "AROMA", "-14.00", account_id=account.id, source_row=1),
        txn(20, "AROMA", "-14.00", account_id=account.id, source_row=2),
    ]
    result = classify(file, RepositoryIndex(repos.transactions))
    repos.transactions.add_many(result.to_import)

    digest = file[0].identity_hash
    assert repos.transactions.occurrence_count(account.id, digest) == 2
    assert repos.transactions.max_occurrence_index(account.id, digest) == 1

    stored_first = repos.transactions.page(limit=10)
    to_delete = next(t for t in stored_first if t.occurrence_index == 0)
    assert to_delete.id is not None
    repos.transactions.delete(to_delete.id)

    assert repos.transactions.occurrence_count(account.id, digest) == 1
    assert repos.transactions.max_occurrence_index(account.id, digest) == 1


def test_an_unknown_identity_counts_zero(repos: Repositories) -> None:
    assert repos.transactions.occurrence_count(1, "0" * 64) == 0


# ---------------------------------------------------------------------------
# The index implementations
# ---------------------------------------------------------------------------


def test_the_empty_index_is_empty() -> None:
    index = EmptyIndex()
    assert not index.contains(1, "abc", 0)
    assert index.occurrences(1, "abc") == 0
    assert index.resemblances(1, date(2026, 11, 20), Money.parse("-14.00")) == ()


def test_an_in_memory_index_can_be_built_from_transactions() -> None:
    rows = [txn(20, "AROMA", "-14.00"), txn(21, "PAZ 442", "-310.55")]
    index = InMemoryIndex.of(rows)
    assert len(index) == 2
    assert index.contains(ACCOUNT, rows[0].identity_hash, 0)
    assert index.occurrences(ACCOUNT, rows[0].identity_hash) == 1


def test_a_stored_row_knows_what_makes_it_unique() -> None:
    row = StoredRow.of(txn(20, "AROMA", "-14.00"))
    assert row.slot == (ACCOUNT, row.identity_hash, 0)


def test_a_classified_row_without_a_source_row_still_reads() -> None:
    bare = Classified(txn(20, "AROMA", "-14.00", source_row=1), Verdict.NEW, "because")
    assert "because" in str(bare)


# ---------------------------------------------------------------------------
# The window: one query instead of one per row (work package S15)
# ---------------------------------------------------------------------------


def test_an_in_memory_index_is_already_its_own_window() -> None:
    index = InMemoryIndex.of([txn(20, "AROMA", "-14.00")])
    assert index.window(ACCOUNT, date(2026, 11, 1), date(2026, 11, 30)) is index
    empty = EmptyIndex()
    assert empty.window(ACCOUNT, date(2026, 11, 1), date(2026, 11, 30)) is empty


def test_the_window_gives_exactly_the_same_verdicts(repos: Repositories) -> None:
    """The point of the window is speed, so the test that matters is that it
    changes nothing else. Classifying the same file both ways has to produce
    the same verdicts, with the same reasons, in the same order."""
    account = repos.accounts.add(
        Account(name="Visa", kind=AccountKind.CARD, opening_date=date(2026, 1, 1), charge_day=10)
    )
    assert account.id is not None
    stored = [
        txn(20, "AROMA", "-14.00", account_id=account.id, source_row=1),
        txn(20, "AROMA", "-14.00", account_id=account.id, source_row=2),
        txn(21, "SUPER PHARM 042", "-142.90", account_id=account.id, source_row=3),
    ]
    repos.transactions.add_many(classify(stored, EmptyIndex()).to_import)

    incoming = [
        txn(20, "AROMA", "-14.00", account_id=account.id, source_row=1),
        txn(21, "SUPERPHARM REHOVOT", "-142.90", account_id=account.id, source_row=2),
        txn(22, "RAMI LEVY", "-212.40", account_id=account.id, source_row=3),
    ]
    per_row = classify(incoming, RepositoryIndex(repos.transactions))
    windowed = classify(
        incoming,
        RepositoryIndex(repos.transactions).window(
            account.id, date(2026, 11, 20), date(2026, 11, 22)
        ),
    )

    assert verdicts(windowed) == verdicts(per_row)
    assert [r.reason for r in windowed.rows] == [r.reason for r in per_row.rows]


def test_a_window_over_an_empty_range_knows_there_is_nothing(repos: Repositories) -> None:
    account = repos.accounts.add(
        Account(name="Visa", kind=AccountKind.CARD, opening_date=date(2026, 1, 1), charge_day=10)
    )
    assert account.id is not None
    index = RepositoryIndex(repos.transactions).window(
        account.id, date(2020, 1, 1), date(2020, 12, 31)
    )
    assert isinstance(index, EmptyIndex)


def test_too_large_a_window_falls_back_to_asking_per_row(
    repos: Repositories, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both paths are correct; only one of them is a trade of memory for
    queries, and past a point it stops being a good trade."""
    account = repos.accounts.add(
        Account(name="Visa", kind=AccountKind.CARD, opening_date=date(2026, 1, 1), charge_day=10)
    )
    assert account.id is not None
    repos.transactions.add_many(
        classify([txn(20, "AROMA", "-14.00", account_id=account.id)], EmptyIndex()).to_import
    )
    monkeypatch.setattr("fintrack.ingest.dedup.WINDOW_LIMIT", 0)

    index = RepositoryIndex(repos.transactions)
    assert index.window(account.id, date(2026, 1, 1), date(2026, 12, 31)) is index
