"""Every change, and how to take it back.

Two promises in README.md rest on this file: *nothing happens without
consent*, and *no automatic decision that cannot be seen and undone*. A rule
that silently recategorised 300 transactions is only acceptable if the user
can see that it did and reverse it in one action.

The journal stores the row as it was and as it became, in JSON. That is more
than a diff needs, and it is deliberate: reversing a change by replaying a
diff requires the row to still be exactly as the diff assumed, while writing
back a whole remembered row does not. A statement balance is not worth being
clever about.

Three rules that are easy to get wrong, so they are enforced here:

* **A change is undone once.** Undoing a delete re-inserts the row; doing it
  twice would insert a second copy. Entries are marked `undone` and an entry
  already marked is refused.
* **The journal is not itself undoable.** An entry recording a change to
  `audit_log` is refused, and undoing writes no new entry - the mark is the
  record. Otherwise undo would have an undo, and so on.
* **Undo of an import deletes what it imported.** `txn.import_id` is
  `ON DELETE SET NULL`, because deleting an old batch record should never
  delete someone's ledger. That makes it the wrong behaviour for undo, which
  means exactly "take those rows back out", so the dependent rows are
  deleted explicitly first (`_DEPENDENTS`).
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from typing import Any, Final

_IDENTIFIER: Final = re.compile(r"^[a-z_][a-z0-9_]*$")

_DEPENDENTS: Final[dict[str, tuple[tuple[str, str], ...]]] = {
    "import_batch": (("txn", "import_id"),),
}
"""Rows that must go when the parent row goes, as (table, column) pairs.

Only for undo. The schema's own foreign keys are right for the schema - an
import batch deleted years later leaves the transactions alone - and wrong for
this, where deleting the batch *is* the undo of the import that created it."""


class AuditAction(StrEnum):
    INSERT = "insert"
    UPDATE = "update"
    DELETE = "delete"


class AuditSource(StrEnum):
    """Who did it. The distinction the user actually cares about."""

    USER = "user"
    AUTO = "auto"


class AuditError(Exception):
    """The journal could not record or reverse something."""


class UndoError(AuditError):
    """This change cannot be taken back, and the message says why."""


@dataclass(frozen=True, slots=True)
class AuditEntry:
    """One recorded change.

    `entity` is a table name and `entity_id` its primary key, so an entry can
    be reversed without the journal knowing anything about what the row means.

    `batch_id` groups changes a user thinks of as one action: an import, a
    bulk re-categorisation, a merchant merge. It is a string rather than a
    number because it is generated before anything has an id.
    """

    action: AuditAction
    entity: str
    entity_id: int
    at: datetime
    source: AuditSource = AuditSource.USER
    before: Mapping[str, Any] | None = None
    after: Mapping[str, Any] | None = None
    batch_id: str | None = None
    id: int | None = None
    undone: bool = False

    def __post_init__(self) -> None:
        if not self.entity.strip():
            raise AuditError("an audit entry needs an entity")
        if self.action is AuditAction.INSERT and self.before is not None:
            raise AuditError("an insert has no before state")
        if self.action is AuditAction.DELETE and self.after is not None:
            raise AuditError("a delete has no after state")
        if self.action is AuditAction.DELETE and self.before is None:
            raise AuditError("a delete that did not record the row cannot be undone")
        if self.action is AuditAction.UPDATE and self.before is None:
            raise AuditError("an update that did not record the row cannot be undone")

    def __str__(self) -> str:
        who = "you" if self.source is AuditSource.USER else "FinTrack"
        return f"{who} {self.action}d {self.entity} {self.entity_id}"


class AuditLog:
    """The journal, over one database.

    Takes the same `connection` callable the repositories take, so everything
    written inside one `Repositories.transaction()` - the rows and the entry
    that records them - commits or rolls back together.
    """

    def __init__(self, connect: Any) -> None:
        self._connect = connect
        self._tables: frozenset[str] | None = None

    @property
    def _db(self) -> Any:
        return self._connect()

    # -- recording ---------------------------------------------------------

    def record(self, entry: AuditEntry) -> AuditEntry:
        """Write one entry. Returns it with its id filled in."""
        self._require_table(entry.entity)
        cursor = self._db.execute(
            """INSERT INTO audit_log (at, action, entity, entity_id, before_json,
                                      after_json, source, batch_id, undone)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)""",
            (
                entry.at.isoformat(),
                str(entry.action),
                entry.entity,
                entry.entity_id,
                _dump(entry.before),
                _dump(entry.after),
                str(entry.source),
                entry.batch_id,
            ),
        )
        return replace(entry, id=int(cursor.lastrowid))

    def inserted(
        self,
        entity: str,
        entity_id: int,
        after: Mapping[str, Any] | None = None,
        *,
        source: AuditSource = AuditSource.USER,
        batch_id: str | None = None,
        at: datetime | None = None,
    ) -> AuditEntry:
        return self.record(
            AuditEntry(
                action=AuditAction.INSERT,
                entity=entity,
                entity_id=entity_id,
                at=at or datetime.now(),
                source=source,
                after=after,
                batch_id=batch_id,
            )
        )

    def updated(
        self,
        entity: str,
        entity_id: int,
        before: Mapping[str, Any],
        after: Mapping[str, Any] | None = None,
        *,
        source: AuditSource = AuditSource.USER,
        batch_id: str | None = None,
        at: datetime | None = None,
    ) -> AuditEntry:
        return self.record(
            AuditEntry(
                action=AuditAction.UPDATE,
                entity=entity,
                entity_id=entity_id,
                at=at or datetime.now(),
                source=source,
                before=before,
                after=after,
                batch_id=batch_id,
            )
        )

    def deleted(
        self,
        entity: str,
        entity_id: int,
        before: Mapping[str, Any],
        *,
        source: AuditSource = AuditSource.USER,
        batch_id: str | None = None,
        at: datetime | None = None,
    ) -> AuditEntry:
        return self.record(
            AuditEntry(
                action=AuditAction.DELETE,
                entity=entity,
                entity_id=entity_id,
                at=at or datetime.now(),
                source=source,
                before=before,
                batch_id=batch_id,
            )
        )

    def snapshot(self, entity: str, entity_id: int) -> dict[str, Any] | None:
        """The row as it is now, ready to be remembered as a before state.

        Callers use this immediately before changing or deleting a row. It
        returns `None` when the row is not there, which is the honest answer
        and lets the caller decide whether that is a problem.
        """
        table = self._require_table(entity)
        row = self._db.execute(
            f"SELECT * FROM {table} WHERE id = ?",  # table name proved above
            (entity_id,),
        ).fetchone()
        return dict(row) if row is not None else None

    # -- reading -----------------------------------------------------------

    def entries(
        self,
        *,
        entity: str | None = None,
        entity_id: int | None = None,
        batch_id: str | None = None,
        include_undone: bool = True,
        newest_first: bool = True,
        limit: int | None = None,
    ) -> list[AuditEntry]:
        clauses: list[str] = []
        values: list[Any] = []
        if entity is not None:
            clauses.append("entity = ?")
            values.append(entity)
        if entity_id is not None:
            clauses.append("entity_id = ?")
            values.append(entity_id)
        if batch_id is not None:
            clauses.append("batch_id = ?")
            values.append(batch_id)
        if not include_undone:
            clauses.append("undone = 0")

        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        order = "DESC" if newest_first else "ASC"
        sql = f"SELECT * FROM audit_log{where} ORDER BY id {order}"  # clauses are fixed text
        if limit is not None:
            sql += " LIMIT ?"
            values.append(limit)
        return [_to_entry(row) for row in self._db.execute(sql, tuple(values))]

    def last(self) -> AuditEntry | None:
        """The most recent change that has not been taken back."""
        found = self.entries(include_undone=False, limit=1)
        return found[0] if found else None

    def batch_ids(self) -> list[str]:
        """Every batch, most recent first."""
        return [
            str(row[0])
            for row in self._db.execute(
                "SELECT batch_id FROM audit_log WHERE batch_id IS NOT NULL "
                "GROUP BY batch_id ORDER BY MAX(id) DESC"
            )
        ]

    # -- undoing -----------------------------------------------------------

    def undo(self, entry: AuditEntry) -> None:
        """Put the row back the way it was.

        The caller is expected to hold a transaction open around this when
        more than one entry is being reversed; `undo_batch` does.
        """
        if entry.id is None:
            raise UndoError("this entry was never written, so there is nothing to reverse")
        if entry.entity == "audit_log":
            raise UndoError("the audit log is the record of what happened and is not undoable")
        if self._is_undone(entry.id):
            raise UndoError(
                f"audit entry {entry.id} has already been undone. Undoing it twice would "
                "not restore anything; it would add a second copy of the row."
            )

        table = self._require_table(entry.entity)
        if entry.action is AuditAction.INSERT:
            self._delete_row(table, entry.entity_id)
        elif entry.action is AuditAction.DELETE:
            self._insert_row(table, _required(entry.before, entry))
        else:
            self._restore_row(table, entry.entity_id, _required(entry.before, entry))

        self._db.execute("UPDATE audit_log SET undone = 1 WHERE id = ?", (entry.id,))

    def undo_batch(self, batch_id: str) -> int:
        """Reverse a whole action. Returns how many entries were reversed.

        Newest first, because a batch can contain a row that was inserted and
        then updated, and putting the update back before removing the insert
        is the order that works in every case.
        """
        found = self.entries(batch_id=batch_id, include_undone=False, newest_first=True)
        if not found:
            raise UndoError(f"there is nothing left to undo in batch {batch_id!r}")
        for entry in found:
            self.undo(entry)
        return len(found)

    def undo_last(self) -> AuditEntry | None:
        """Reverse the most recent change, whole batch and all."""
        entry = self.last()
        if entry is None:
            return None
        if entry.batch_id is not None:
            self.undo_batch(entry.batch_id)
        else:
            self.undo(entry)
        return entry

    # -- the small amount of SQL that has to build its own identifiers -----

    def _require_table(self, name: str) -> str:
        """Confirm `name` is a real table, since it cannot be a parameter.

        A table name cannot be bound as a `?`, so it is interpolated - which
        means it has to be proved safe first. Two checks: it matches a plain
        identifier, and it is a table this database actually has.
        """
        if not _IDENTIFIER.match(name):
            raise AuditError(f"{name!r} is not a table name")
        if self._tables is None:
            self._tables = frozenset(
                str(row[0])
                for row in self._db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
            )
        if name not in self._tables:
            raise AuditError(f"this database has no table called {name!r}")
        return name

    def _is_undone(self, entry_id: int) -> bool:
        row = self._db.execute("SELECT undone FROM audit_log WHERE id = ?", (entry_id,)).fetchone()
        if row is None:
            raise UndoError(f"audit entry {entry_id} is not in this database")
        return bool(row[0])

    def _delete_row(self, table: str, row_id: int) -> None:
        for child_table, column in _DEPENDENTS.get(table, ()):
            child = self._require_table(child_table)
            if not _IDENTIFIER.match(column):
                raise AuditError(f"{column!r} is not a column name")
            self._db.execute(
                f"DELETE FROM {child} WHERE {column} = ?",  # both names proved
                (row_id,),
            )
        self._db.execute(f"DELETE FROM {table} WHERE id = ?", (row_id,))  # table name proved above

    def _insert_row(self, table: str, row: Mapping[str, Any]) -> None:
        columns = [name for name in row if _IDENTIFIER.match(name)]
        if len(columns) != len(row):
            raise AuditError(f"the remembered row for {table} has a column name that is not one")
        placeholders = ", ".join("?" for _ in columns)
        self._db.execute(
            f"INSERT INTO {table} ({', '.join(columns)}) "  # names proved above
            f"VALUES ({placeholders})",
            tuple(row[name] for name in columns),
        )

    def _restore_row(self, table: str, row_id: int, row: Mapping[str, Any]) -> None:
        exists = self._db.execute(
            f"SELECT 1 FROM {table} WHERE id = ?",  # table name proved above
            (row_id,),
        ).fetchone()
        if exists is None:
            # The row was deleted after the change we are reversing. Putting
            # it back is still the closest thing to "as it was", and silently
            # doing nothing would be worse.
            self._insert_row(table, row)
            return
        columns = [name for name in row if name != "id" and _IDENTIFIER.match(name)]
        assignments = ", ".join(f"{name} = ?" for name in columns)
        self._db.execute(
            f"UPDATE {table} SET {assignments} WHERE id = ?",  # names proved above
            (*[row[name] for name in columns], row_id),
        )


# ---------------------------------------------------------------------------
# Row <-> entry
# ---------------------------------------------------------------------------


def _dump(state: Mapping[str, Any] | None) -> str | None:
    if state is None:
        return None
    return json.dumps(dict(state), ensure_ascii=False, sort_keys=True, default=str)


def _load(text: str | None) -> dict[str, Any] | None:
    if text is None:
        return None
    loaded: dict[str, Any] = json.loads(text)
    return loaded


def _required(state: Mapping[str, Any] | None, entry: AuditEntry) -> Mapping[str, Any]:
    if state is None:
        raise UndoError(f"audit entry {entry.id} did not record the row, so it cannot be restored")
    return state


def _to_entry(row: Any) -> AuditEntry:
    return AuditEntry(
        id=row["id"],
        at=datetime.fromisoformat(row["at"]),
        action=AuditAction(row["action"]),
        entity=row["entity"],
        entity_id=row["entity_id"],
        before=_load(row["before_json"]),
        after=_load(row["after_json"]),
        source=AuditSource(row["source"]),
        batch_id=row["batch_id"],
        undone=bool(row["undone"]),
    )


def new_batch_id(prefix: str = "batch") -> str:
    """A grouping key for changes a user thinks of as one action.

    Readable and time-ordered, so a journal read by a human is roughly in the
    order things happened even before it is sorted - and then random, because
    the clock is not a source of uniqueness.

    Windows gave `time.time()` a resolution of about 15.6 ms until Python
    3.13, so two batches started in the same breath got the same timestamp to
    the microsecond and therefore the same id. Two unrelated actions sharing
    a batch id is not a cosmetic problem: undoing one would undo the other.
    """
    stamp = datetime.now().strftime("%Y%m%d%H%M%S")
    return f"{prefix}-{stamp}-{uuid.uuid4().hex[:8]}"


__all__ = [
    "AuditAction",
    "AuditEntry",
    "AuditError",
    "AuditLog",
    "AuditSource",
    "UndoError",
    "new_batch_id",
]
