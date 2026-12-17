"""Changing many transactions at once, so that one click can be taken back.

docs/BUILD_PLAN.md lists three files for S44 and all three are in `ui/`. This
is a fourth, and it exists because docs/DESIGN.md section 2 says `ui/` holds
no business logic: "every bulk action is undoable" is not a property of a
table widget, it is a rule about how writes are recorded, and a `QWidget` that
assembled audit entries would be the place that rule quietly stopped being
true.

**Undo is the audit log's, where the audit log can reach.** Every row changed
in one action is recorded under one `batch_id` with the row as it was, so
`audit.undo_batch` puts all of them back in one transaction - the same
machinery an import undo uses, so there is one answer in this program to "what
happened and can it be reversed" rather than one per screen.

**Tags are the exception, and the reason is in the schema.** `transaction_tag`
has a composite primary key and no `id` column, and the audit log addresses
every row as `WHERE id = ?`. Recording a tag change there would write an entry
that looked undoable and failed at the moment somebody tried it, which is the
worst of the three options. So tag changes are reversed by this service from
its own memory of what it did, which makes that undo **session-scoped**: it
works for as long as the window is open, which is the life of an Undo toast,
and is gone after a restart. Durable tag undo needs an audit log that can
address a row by something other than an integer id, and that is S08's.

**A deleted transaction comes back whole.** The row itself is restored by the
audit log, but its tags and splits are removed by `ON DELETE CASCADE` and the
log knows nothing about them, so they are remembered here and put back after.
Without that, "undo" would return a transaction stripped of the work somebody
had done to it, which is not what the word means.

**Nothing here confirms.** docs/DESIGN.md section 9: "undo, not confirm". The
caller does the thing and shows a toast; these methods return enough for that
toast to say what happened and to offer the way back.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Final

from fintrack.core.models import CategorySource, Split, Tag
from fintrack.storage.audit import AuditSource, UndoError, new_batch_id
from fintrack.storage.repositories import Repositories

ENTITY: Final = "txn"
"""The audit log names rows by their table."""


class BulkAction(StrEnum):
    """What was done to a selection, for the toast and the log."""

    CATEGORISE = "categorised"
    TAG = "tagged"
    UNTAG = "untagged"
    DELETE = "deleted"

    def sentence(self, count: int) -> str:
        noun = "transaction" if count == 1 else "transactions"
        return f"{count} {noun} {self.value}"

    @property
    def undo_is_durable(self) -> bool:
        """Whether this survives a restart.

        False for the two tag actions: see the module docstring. The screen
        shows the difference rather than hiding it, because an Undo that
        silently expired would be worse than one that said when it would.
        """
        return self in {BulkAction.CATEGORISE, BulkAction.DELETE}


class BulkError(Exception):
    """A bulk action could not be carried out."""


@dataclass(frozen=True, slots=True)
class BulkResult:
    """What an action did, and the handle that undoes it."""

    action: BulkAction
    changed: int
    batch_id: str

    @property
    def changed_anything(self) -> bool:
        return self.changed > 0

    def message(self) -> str:
        return self.action.sentence(self.changed)


@dataclass(frozen=True, slots=True)
class _Restoration:
    """What this service has to put back itself, because the log cannot."""

    transaction_id: int
    tags: frozenset[str] = frozenset()
    splits: tuple[Split, ...] = ()
    detach: bool = False
    """True when the undo is to remove a tag rather than restore one."""


@dataclass(slots=True)
class _Batch:
    """One action, as this service remembers it."""

    action: BulkAction
    in_audit_log: bool
    restorations: list[_Restoration] = field(default_factory=list)
    tag_name: str | None = None


class TransactionService:
    """Bulk edits to the ledger, each one reversible."""

    def __init__(self, repos: Repositories) -> None:
        self._repos = repos
        self._batches: dict[str, _Batch] = {}

    # -- categorising ------------------------------------------------------

    def categorise(
        self,
        transaction_ids: Sequence[int],
        category_id: int | None,
        *,
        source: CategorySource = CategorySource.USER,
        confidence: int | None = None,
    ) -> BulkResult:
        """Put a category on many rows at once.

        `category_id` of `None` clears it, which is a real action and not a
        no-op: a user who sees a wrong automatic category and wants it gone
        rather than replaced must be able to say so.
        """
        batch_id = new_batch_id("categorise")
        before = self._snapshot(transaction_ids)
        changed = self._repos.transactions.set_category(
            list(before), category_id, source, confidence
        )
        for transaction_id, state in before.items():
            self._repos.audit.updated(
                ENTITY,
                transaction_id,
                before=state,
                after=self._repos.audit.snapshot(ENTITY, transaction_id),
                source=AuditSource.USER,
                batch_id=batch_id,
            )
        self._batches[batch_id] = _Batch(BulkAction.CATEGORISE, in_audit_log=True)
        return BulkResult(BulkAction.CATEGORISE, changed, batch_id)

    # -- tagging -----------------------------------------------------------

    def tag(self, transaction_ids: Sequence[int], name: str) -> BulkResult:
        """Attach a tag, creating it if this is the first use.

        Creating on first use rather than refusing: a tag is a word the user
        chose, and a dialog that made them register it first would be a form
        standing in front of a label.
        """
        tag = self._tag_named(name)
        assert tag.id is not None
        batch_id = new_batch_id("tag")
        batch = _Batch(BulkAction.TAG, in_audit_log=False, tag_name=tag.name)

        for transaction_id in self._present(transaction_ids):
            if tag.name in self._repos.tags.names_for(transaction_id):
                continue
            self._repos.tags.attach(transaction_id, tag.id)
            batch.restorations.append(_Restoration(transaction_id, detach=True))

        self._batches[batch_id] = batch
        return BulkResult(BulkAction.TAG, len(batch.restorations), batch_id)

    def untag(self, transaction_ids: Sequence[int], name: str) -> BulkResult:
        existing = self._repos.tags.find_by_name(name.strip())
        batch_id = new_batch_id("untag")
        if existing is None or existing.id is None:
            self._batches[batch_id] = _Batch(BulkAction.UNTAG, in_audit_log=False)
            return BulkResult(BulkAction.UNTAG, 0, batch_id)

        batch = _Batch(BulkAction.UNTAG, in_audit_log=False, tag_name=existing.name)
        for transaction_id in self._present(transaction_ids):
            if existing.name not in self._repos.tags.names_for(transaction_id):
                continue
            self._repos.tags.detach(transaction_id, existing.id)
            batch.restorations.append(_Restoration(transaction_id, detach=False))

        self._batches[batch_id] = batch
        return BulkResult(BulkAction.UNTAG, len(batch.restorations), batch_id)

    def _tag_named(self, name: str) -> Tag:
        cleaned = name.strip()
        if not cleaned:
            raise BulkError("a tag needs a name")
        found = self._repos.tags.find_by_name(cleaned)
        return found if found is not None else self._repos.tags.add(Tag(name=cleaned))

    # -- deleting ----------------------------------------------------------

    def delete(self, transaction_ids: Sequence[int]) -> BulkResult:
        """Remove rows from the ledger, reversibly and whole.

        CONTRIBUTING.md: nothing is deleted silently. The row goes into the
        audit log in full, and its tags and splits - which the cascade takes
        and the log does not see - are remembered here so that the undo
        returns the transaction somebody had, not a stripped copy of it.
        """
        batch_id = new_batch_id("delete")
        batch = _Batch(BulkAction.DELETE, in_audit_log=True)
        before = self._snapshot(transaction_ids)

        for transaction_id, state in before.items():
            whole = self._repos.transactions.get(transaction_id)
            batch.restorations.append(
                _Restoration(transaction_id, tags=whole.tags, splits=whole.splits)
            )
            self._repos.audit.deleted(
                ENTITY, transaction_id, before=state, source=AuditSource.USER, batch_id=batch_id
            )
            self._repos.transactions.delete(transaction_id)

        self._batches[batch_id] = batch
        return BulkResult(BulkAction.DELETE, len(before), batch_id)

    # -- taking it back ----------------------------------------------------

    def undo(self, batch_id: str) -> int:
        """Reverse a whole action. Returns how many rows went back."""
        batch = self._batches.pop(batch_id, None)
        if batch is None:
            # Not this session's. The audit log may still know it, which is
            # what "durable" means; if it does not, it says so itself.
            return self._repos.audit.undo_batch(batch_id)

        undone = 0
        if batch.in_audit_log:
            undone = self._repos.audit.undo_batch(batch_id)
        self._put_back(batch)
        return undone if batch.in_audit_log else len(batch.restorations)

    def can_undo(self, batch_id: str) -> bool:
        if batch_id in self._batches:
            return True
        try:
            return bool(self._repos.audit.entries(batch_id=batch_id, include_undone=False))
        except UndoError:  # pragma: no cover - entries does not raise today
            return False

    def _put_back(self, batch: _Batch) -> None:
        for item in batch.restorations:
            if batch.tag_name is not None:
                self._reverse_tag(item, batch.tag_name)
                continue
            if item.tags:
                self._attach_all(item.transaction_id, item.tags)
            if item.splits:
                self._repos.transactions.set_splits(item.transaction_id, item.splits)

    def _reverse_tag(self, item: _Restoration, name: str) -> None:
        tag = self._repos.tags.find_by_name(name)
        if tag is None or tag.id is None:
            return
        if item.detach:
            self._repos.tags.detach(item.transaction_id, tag.id)
        else:
            self._repos.tags.attach(item.transaction_id, tag.id)

    def _attach_all(self, transaction_id: int, names: frozenset[str]) -> None:
        for name in names:
            tag = self._tag_named(name)
            if tag.id is not None:
                self._repos.tags.attach(transaction_id, tag.id)

    # -- shared ------------------------------------------------------------

    def _snapshot(self, transaction_ids: Sequence[int]) -> dict[int, dict[str, Any]]:
        """Each row as it is now, skipping ids that are not there.

        Skipping rather than raising: a selection can go stale between the
        click and the write - another window, an undone import - and losing
        the whole action because one row of forty has gone is worse than
        doing the thirty-nine.
        """
        found: dict[int, dict[str, Any]] = {}
        for transaction_id in dict.fromkeys(transaction_ids):
            state = self._repos.audit.snapshot(ENTITY, transaction_id)
            if state is not None:
                found[transaction_id] = state
        return found

    def _present(self, transaction_ids: Sequence[int]) -> list[int]:
        return [
            transaction_id
            for transaction_id in dict.fromkeys(transaction_ids)
            if self._repos.audit.snapshot(ENTITY, transaction_id) is not None
        ]


__all__ = ["ENTITY", "BulkAction", "BulkError", "BulkResult", "TransactionService"]
