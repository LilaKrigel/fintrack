-- The undo journal (migration 003)
--
-- 001 gave audit_log everything needed to *describe* a change, and indexed it
-- by entity and by batch. Reversing a change needs one thing more.
--
-- `undone` stops a change being reversed twice. Undoing a delete re-inserts
-- the row; doing that twice would insert it again, and undoing an insert
-- twice would delete whatever had since taken the id. Undo therefore marks
-- the entry, and an entry already marked is refused rather than replayed.

ALTER TABLE audit_log ADD COLUMN undone INTEGER NOT NULL DEFAULT 0
    CHECK (undone IN (0, 1));
