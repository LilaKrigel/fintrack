"""Tests for fintrack.storage.audit (work package S08).

The journal exists to make two promises in README.md true: every change is
visible, and every change can be taken back. A test suite for it therefore has
to do more than check that rows appear in a table - it has to prove that a
reversal really restores what was there, field by field, including the fields
nobody thought about.

So the shape of most tests here is: read the whole row, change it, undo, read
the whole row again, and compare the dictionaries.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

import pytest

from fintrack.core.identity import identity_hash
from fintrack.core.models import Account, AccountKind, ImportBatch, Transaction
from fintrack.core.money import Money
from fintrack.storage import audit
from fintrack.storage.audit import (
    AuditAction,
    AuditEntry,
    AuditError,
    AuditSource,
    UndoError,
    new_batch_id,
)
from fintrack.storage.crypto import KdfParams
from fintrack.storage.db import Database
from fintrack.storage.repositories import Repositories

FAST = KdfParams(time_cost=1, memory_cost=8, parallelism=1)


@pytest.fixture
def repos(tmp_path: Path) -> Iterator[Repositories]:
    db, _ = Database.create(tmp_path / "T.fintrack", "pass", params=FAST)
    yield Repositories(db)
    db.close()


@pytest.fixture
def account(repos: Repositories) -> Account:
    return repos.accounts.add(
        Account(name="Current", kind=AccountKind.CHECKING, opening_date=date(2026, 1, 1))
    )


def a_transaction(account_id: int, merchant: str = "Cafe", day: int = 3) -> Transaction:
    when = date(2026, 11, day)
    amount = Money.parse("-14.00")
    return Transaction(
        account_id=account_id,
        purchase_date=when,
        charge_date=when,
        amount=amount,
        merchant_raw=merchant,
        identity_hash=identity_hash(
            purchase_date=when, amount=amount, merchant_raw=merchant, account_ref=str(account_id)
        ),
    )


def row(repos: Repositories, table: str, row_id: int) -> dict[str, object] | None:
    found = repos.connection.execute(f"SELECT * FROM {table} WHERE id = ?", (row_id,)).fetchone()
    return dict(found) if found is not None else None


# ---------------------------------------------------------------------------
# Recording
# ---------------------------------------------------------------------------


def test_an_entry_round_trips(repos: Repositories, account: Account) -> None:
    assert account.id is not None
    written = repos.audit.inserted("account", account.id, after={"name": "Current"})
    [read_back] = repos.audit.entries()

    assert read_back.id == written.id
    assert read_back.action is AuditAction.INSERT
    assert read_back.entity == "account"
    assert read_back.after == {"name": "Current"}
    assert read_back.source is AuditSource.USER
    assert read_back.undone is False


def test_hebrew_survives_the_journal(repos: Repositories, account: Account) -> None:
    assert account.id is not None
    repos.audit.updated("account", account.id, before={"name": "עובר ושב"}, after={"name": "חשבון"})
    [entry] = repos.audit.entries()
    assert entry.before == {"name": "עובר ושב"}


def test_an_automatic_change_is_marked_as_one(repos: Repositories, account: Account) -> None:
    """The distinction the user cares about: did I do this, or did a rule?"""
    assert account.id is not None
    repos.audit.updated(
        "account", account.id, before={"a": 1}, after={"a": 2}, source=AuditSource.AUTO
    )
    [entry] = repos.audit.entries()
    assert entry.source is AuditSource.AUTO
    assert "FinTrack" in str(entry)


def test_a_delete_without_the_row_is_refused() -> None:
    """Recording a delete that did not remember the row is recording something
    that can never be undone. Better to fail where it happened."""
    with pytest.raises(AuditError, match="cannot be undone"):
        AuditEntry(
            action=AuditAction.DELETE, entity="txn", entity_id=1, at=datetime.now(), before=None
        )


def test_an_insert_has_no_before_state() -> None:
    with pytest.raises(AuditError, match="no before state"):
        AuditEntry(
            action=AuditAction.INSERT,
            entity="txn",
            entity_id=1,
            at=datetime.now(),
            before={"a": 1},
        )


def test_a_table_that_does_not_exist_is_refused(repos: Repositories) -> None:
    with pytest.raises(AuditError, match="no table called"):
        repos.audit.inserted("not_a_table", 1)


def test_a_table_name_that_is_not_a_name_is_refused(repos: Repositories) -> None:
    """A table name cannot be a bound parameter, so it is interpolated, so it
    has to be proved safe first."""
    with pytest.raises(AuditError, match="not a table name"):
        repos.audit.inserted("txn; DROP TABLE txn", 1)


def test_entries_can_be_filtered(repos: Repositories, account: Account) -> None:
    assert account.id is not None
    repos.audit.inserted("account", account.id, after={"n": 1})
    repos.audit.inserted("txn", 7, after={"n": 2}, batch_id="b1")
    repos.audit.inserted("txn", 8, after={"n": 3}, batch_id="b1")

    assert len(repos.audit.entries(entity="txn")) == 2
    assert len(repos.audit.entries(batch_id="b1")) == 2
    assert len(repos.audit.entries(entity="txn", entity_id=7)) == 1
    assert len(repos.audit.entries()) == 3


def test_entries_come_back_newest_first(repos: Repositories) -> None:
    repos.audit.inserted("txn", 1)
    repos.audit.inserted("txn", 2)
    assert [e.entity_id for e in repos.audit.entries()] == [2, 1]
    assert [e.entity_id for e in repos.audit.entries(newest_first=False)] == [1, 2]


def test_batch_ids_are_listed_most_recent_first(repos: Repositories) -> None:
    repos.audit.inserted("txn", 1, batch_id="older")
    repos.audit.inserted("txn", 2, batch_id="newer")
    assert repos.audit.batch_ids() == ["newer", "older"]


def test_a_batch_id_is_unique_even_when_the_clock_does_not_move() -> None:
    """The clock is not a source of uniqueness, and on Windows it was barely
    a source of ordering: `time.time()` had a resolution of about 15.6 ms
    until Python 3.13, so two batches started in the same breath got the same
    timestamp to the microsecond. Two unrelated actions sharing a batch id
    means undoing one undoes the other.

    Frozen here rather than left to the platform, so the test fails on the
    machine that has the fast clock too.
    """

    class StoppedClock(datetime):
        @classmethod
        def now(cls, tz: object = None) -> datetime:
            return datetime(2026, 12, 15, 10, 30, 0, 123456)

    with patch.object(audit, "datetime", StoppedClock):
        made = [new_batch_id("import") for _ in range(100)]

    assert len(set(made)) == 100
    assert all(name.startswith("import-20261215103000-") for name in made)


def test_a_batch_id_still_says_when_it_happened() -> None:
    """Readable and roughly sorted is the point of keeping the timestamp."""
    assert new_batch_id("import").startswith("import-")
    assert new_batch_id() < new_batch_id("zzz")


def test_a_snapshot_of_a_missing_row_is_nothing(repos: Repositories) -> None:
    assert repos.audit.snapshot("account", 999) is None


# ---------------------------------------------------------------------------
# Undoing one change
# ---------------------------------------------------------------------------


def test_undoing_an_insert_removes_the_row(repos: Repositories, account: Account) -> None:
    assert account.id is not None
    stored = repos.transactions.add(a_transaction(account.id))
    assert stored.id is not None
    entry = repos.audit.inserted("txn", stored.id, after=repos.audit.snapshot("txn", stored.id))

    repos.audit.undo(entry)

    assert row(repos, "txn", stored.id) is None


def test_undoing_a_delete_restores_every_field(repos: Repositories, account: Account) -> None:
    assert account.id is not None
    stored = repos.transactions.add(a_transaction(account.id))
    assert stored.id is not None
    before = repos.audit.snapshot("txn", stored.id)
    assert before is not None

    entry = repos.audit.deleted("txn", stored.id, before=before)
    repos.transactions.delete(stored.id)
    repos.audit.undo(entry)

    assert row(repos, "txn", stored.id) == before


def test_undoing_an_update_restores_every_field(repos: Repositories, account: Account) -> None:
    """Not just the field that changed. A reversal that restores the columns
    someone remembered to check is how the other columns drift."""
    assert account.id is not None
    stored = repos.transactions.add(a_transaction(account.id))
    assert stored.id is not None
    before = repos.audit.snapshot("txn", stored.id)
    assert before is not None

    repos.transactions.update(replace(stored, note="edited", merchant_raw="Changed"))
    entry = repos.audit.updated(
        "txn", stored.id, before=before, after=repos.audit.snapshot("txn", stored.id)
    )

    repos.audit.undo(entry)

    assert row(repos, "txn", stored.id) == before


def test_a_change_is_undone_once(repos: Repositories, account: Account) -> None:
    """Undoing a delete twice would not restore anything. It would add a
    second copy of the row."""
    assert account.id is not None
    stored = repos.transactions.add(a_transaction(account.id))
    assert stored.id is not None
    before = repos.audit.snapshot("txn", stored.id)
    assert before is not None
    entry = repos.audit.deleted("txn", stored.id, before=before)
    repos.transactions.delete(stored.id)

    repos.audit.undo(entry)
    with pytest.raises(UndoError, match="already been undone"):
        repos.audit.undo(entry)

    assert repos.transactions.count() == 1


def test_the_journal_itself_is_not_undoable(repos: Repositories) -> None:
    entry = repos.audit.inserted("audit_log", 1)
    with pytest.raises(UndoError, match="not undoable"):
        repos.audit.undo(entry)


def test_an_entry_that_was_never_written_cannot_be_undone(repos: Repositories) -> None:
    entry = AuditEntry(action=AuditAction.INSERT, entity="txn", entity_id=1, at=datetime.now())
    with pytest.raises(UndoError, match="never written"):
        repos.audit.undo(entry)


def test_an_undone_change_is_not_the_last_one_any_more(
    repos: Repositories, account: Account
) -> None:
    assert account.id is not None
    stored = repos.transactions.add(a_transaction(account.id))
    assert stored.id is not None
    entry = repos.audit.inserted("txn", stored.id, after=repos.audit.snapshot("txn", stored.id))
    assert repos.audit.last() is not None

    repos.audit.undo(entry)

    assert repos.audit.last() is None


def test_undo_survives_an_unrelated_change_in_between(
    repos: Repositories, account: Account
) -> None:
    """The row being reversed goes back; the row someone edited meanwhile
    stays edited. Undo is not a time machine for the whole database."""
    assert account.id is not None
    one = repos.transactions.add(a_transaction(account.id, "Cafe", day=3))
    other = repos.transactions.add(a_transaction(account.id, "Pharmacy", day=4))
    assert one.id is not None and other.id is not None

    before = repos.audit.snapshot("txn", one.id)
    assert before is not None
    entry = repos.audit.deleted("txn", one.id, before=before)
    repos.transactions.delete(one.id)

    repos.connection.execute("UPDATE txn SET note = 'later edit' WHERE id = ?", (other.id,))

    repos.audit.undo(entry)

    assert row(repos, "txn", one.id) == before
    after_other = row(repos, "txn", other.id)
    assert after_other is not None
    assert after_other["note"] == "later edit"


# ---------------------------------------------------------------------------
# Undoing a whole action
# ---------------------------------------------------------------------------


def test_a_batch_is_reversed_as_one(repos: Repositories, account: Account) -> None:
    assert account.id is not None
    batch = new_batch_id("recategorise")
    kept: list[int] = []
    for day in (3, 4, 5):
        stored = repos.transactions.add(a_transaction(account.id, f"Shop {day}", day=day))
        assert stored.id is not None
        kept.append(stored.id)
        repos.audit.inserted(
            "txn", stored.id, after=repos.audit.snapshot("txn", stored.id), batch_id=batch
        )

    assert repos.audit.undo_batch(batch) == 3

    assert repos.transactions.count() == 0
    assert all(e.undone for e in repos.audit.entries(batch_id=batch))


def test_a_batch_is_reversed_newest_first(repos: Repositories, account: Account) -> None:
    """A batch can insert a row and then update it. Removing the insert before
    putting the update back would fail; the other order always works."""
    assert account.id is not None
    batch = new_batch_id()
    stored = repos.transactions.add(a_transaction(account.id))
    assert stored.id is not None
    inserted_state = repos.audit.snapshot("txn", stored.id)
    repos.audit.inserted("txn", stored.id, after=inserted_state, batch_id=batch)

    repos.connection.execute("UPDATE txn SET note = 'tagged' WHERE id = ?", (stored.id,))
    repos.audit.updated(
        "txn",
        stored.id,
        before=inserted_state or {},
        after=repos.audit.snapshot("txn", stored.id),
        batch_id=batch,
    )

    repos.audit.undo_batch(batch)

    assert row(repos, "txn", stored.id) is None


def test_an_empty_batch_says_so(repos: Repositories) -> None:
    with pytest.raises(UndoError, match="nothing left to undo"):
        repos.audit.undo_batch("never-happened")


def test_undoing_an_import_takes_its_rows_with_it(repos: Repositories, account: Account) -> None:
    """`txn.import_id` is ON DELETE SET NULL, which is right for the schema and
    wrong for undo: deleting an old batch record should leave the ledger
    alone, but undoing an import means exactly "take those rows back out"."""
    assert account.id is not None
    batch = repos.imports.add(
        ImportBatch(file_name="nov.csv", file_hash="abc", imported_at=datetime.now())
    )
    assert batch.id is not None
    repos.transactions.add_many(
        replace(a_transaction(account.id, "Shop", day=day), import_id=batch.id) for day in (3, 4, 5)
    )
    entry = repos.audit.inserted("import_batch", batch.id, batch_id=f"import-{batch.id}")

    repos.audit.undo(entry)

    assert repos.transactions.count() == 0
    assert row(repos, "import_batch", batch.id) is None


def test_undo_last_reverses_the_whole_batch(repos: Repositories, account: Account) -> None:
    assert account.id is not None
    batch = new_batch_id()
    for day in (3, 4):
        stored = repos.transactions.add(a_transaction(account.id, f"Shop {day}", day=day))
        assert stored.id is not None
        repos.audit.inserted("txn", stored.id, batch_id=batch)

    repos.audit.undo_last()

    assert repos.transactions.count() == 0


def test_undo_last_with_nothing_to_undo_is_not_an_error(repos: Repositories) -> None:
    assert repos.audit.undo_last() is None
