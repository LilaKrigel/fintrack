"""Tests for fintrack.storage.db and .migrations (work package S06)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from fintrack.storage.crypto import KdfParams, WrongPassphraseError
from fintrack.storage.db import (
    DATA_FILENAME,
    KEYRING_FILENAME,
    Database,
    DatabaseError,
    NotAFintrackDatabaseError,
    describe,
    is_fintrack_database,
    read_keyring,
    sqlcipher_version,
)
from fintrack.storage.migrations import (
    MigrationError,
    apply_migrations,
    current_version,
    discover_migrations,
    latest_version,
)

FAST = KdfParams(time_cost=1, memory_cost=8, parallelism=1)
PASSPHRASE = "a passphrase for the tests"
CANARY = "SUPER-PHARM 042 REHOVOT"


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "MyFinances.fintrack"


@pytest.fixture
def database(db_path: Path):  # type: ignore[no-untyped-def]
    db, _ = Database.create(db_path, PASSPHRASE, params=FAST)
    yield db
    db.close()


def insert_canary(db: Database) -> None:
    """One account and one transaction, for the leak and round-trip checks."""
    conn = db.connection()
    conn.execute(
        "INSERT INTO account (id, name, kind, opening_date) VALUES (1, 'Current', 'checking', ?)",
        ("2026-01-01",),
    )
    conn.execute(
        """INSERT INTO txn (account_id, purchase_date, charge_date, amount,
                            merchant_raw, identity_hash, created_at)
           VALUES (1, '2026-11-20', '2026-12-10', -3125, ?, 'hash-1', '2026-12-14T10:00:00')""",
        (CANARY,),
    )


# ---------------------------------------------------------------------------
# SQLCipher itself
# ---------------------------------------------------------------------------


def test_sqlcipher_is_present_and_is_really_sqlcipher() -> None:
    version = sqlcipher_version()
    assert version, "no cipher version: this is plain SQLite, not SQLCipher"
    assert version[0].isdigit()


# ---------------------------------------------------------------------------
# Migrations
# ---------------------------------------------------------------------------


def test_migrations_are_discovered_and_numbered_correctly() -> None:
    migrations = discover_migrations()
    assert migrations, "no migrations found"
    assert [m.version for m in migrations] == list(range(1, len(migrations) + 1))


def test_latest_version_matches_the_last_migration() -> None:
    assert latest_version() == discover_migrations()[-1].version


def test_a_new_database_is_at_the_latest_version(database: Database) -> None:
    assert database.schema_version == latest_version()


def test_applying_migrations_again_does_nothing(database: Database) -> None:
    assert apply_migrations(database.connection()) == []


def test_badly_named_migration_is_rejected(tmp_path: Path) -> None:
    (tmp_path / "oops.sql").write_text("SELECT 1;", encoding="utf-8")
    with pytest.raises(MigrationError, match="not a valid migration name"):
        discover_migrations(tmp_path)


def test_a_gap_in_the_numbering_is_rejected(tmp_path: Path) -> None:
    (tmp_path / "001_first.sql").write_text("SELECT 1;", encoding="utf-8")
    (tmp_path / "003_third.sql").write_text("SELECT 1;", encoding="utf-8")
    with pytest.raises(MigrationError, match="no gaps"):
        discover_migrations(tmp_path)


def test_a_failing_migration_leaves_the_version_unchanged(database: Database) -> None:
    """A half-applied schema is worse than a refused upgrade."""
    conn = database.connection()
    before = current_version(conn)

    broken = Path(database.path) / "broken_migrations"
    broken.mkdir()
    (broken / "001_ok.sql").write_text("CREATE TABLE probe_a (id INTEGER);", encoding="utf-8")
    (broken / "002_bad.sql").write_text(
        "CREATE TABLE probe_b (id INTEGER);\nTHIS IS NOT SQL;", encoding="utf-8"
    )
    conn.execute("PRAGMA user_version = 0")

    with pytest.raises(MigrationError, match="002_bad"):
        apply_migrations(conn, broken)

    assert current_version(conn) == 1, "the good migration should have stuck"
    assert (
        conn.execute("SELECT count(*) FROM sqlite_master WHERE name = 'probe_b'").fetchone()[0] == 0
    ), "the failed migration must leave no tables behind"

    conn.execute(f"PRAGMA user_version = {before}")


def test_a_database_from_the_future_is_refused(database: Database) -> None:
    database.connection().execute("PRAGMA user_version = 9999")
    with pytest.raises(MigrationError, match="newer version"):
        apply_migrations(database.connection())


# ---------------------------------------------------------------------------
# Creating, opening, closing
# ---------------------------------------------------------------------------


def test_create_makes_a_bundle(db_path: Path) -> None:
    db, recovery = Database.create(db_path, PASSPHRASE, params=FAST)
    try:
        assert (db_path / DATA_FILENAME).is_file()
        assert (db_path / KEYRING_FILENAME).is_file()
        assert is_fintrack_database(db_path)
        assert recovery is not None
    finally:
        db.close()


def test_round_trip_close_and_reopen(db_path: Path) -> None:
    db, _ = Database.create(db_path, PASSPHRASE, params=FAST)
    insert_canary(db)
    db.close()

    reopened = Database.open(db_path, PASSPHRASE)
    try:
        row = (
            reopened.connection()
            .execute("SELECT merchant_raw, amount, purchase_date, charge_date FROM txn")
            .fetchone()
        )
        assert tuple(row) == (CANARY, -3125, "2026-11-20", "2026-12-10")
    finally:
        reopened.close()


def test_wrong_passphrase_is_refused(db_path: Path) -> None:
    db, _ = Database.create(db_path, PASSPHRASE, params=FAST)
    db.close()
    with pytest.raises(WrongPassphraseError):
        Database.open(db_path, "not the passphrase")


def test_recovery_key_opens_the_database(db_path: Path) -> None:
    db, recovery = Database.create(db_path, PASSPHRASE, params=FAST)
    insert_canary(db)
    db.close()
    assert recovery is not None

    reopened = Database.open_with_recovery_key(db_path, recovery)
    try:
        assert reopened.connection().execute("SELECT count(*) FROM txn").fetchone()[0] == 1
    finally:
        reopened.close()


def test_creating_over_an_existing_database_is_refused(db_path: Path) -> None:
    db, _ = Database.create(db_path, PASSPHRASE, params=FAST)
    db.close()
    with pytest.raises(DatabaseError, match="already exists"):
        Database.create(db_path, PASSPHRASE, params=FAST)


def test_opening_something_that_is_not_a_database(tmp_path: Path) -> None:
    with pytest.raises(NotAFintrackDatabaseError):
        Database.open(tmp_path / "nothing-here", PASSPHRASE)


def test_a_missing_keyring_is_reported_clearly(db_path: Path) -> None:
    """Without keyring.json no passphrase can ever open the data, so the
    message has to say that rather than looking like a wrong passphrase."""
    db, _ = Database.create(db_path, PASSPHRASE, params=FAST)
    db.close()
    (db_path / KEYRING_FILENAME).unlink()
    with pytest.raises(NotAFintrackDatabaseError, match="Restore it from a backup"):
        Database.open(db_path, PASSPHRASE)


def test_a_damaged_keyring_is_reported_clearly(db_path: Path) -> None:
    db, _ = Database.create(db_path, PASSPHRASE, params=FAST)
    db.close()
    (db_path / KEYRING_FILENAME).write_bytes(b"not json at all")
    with pytest.raises(NotAFintrackDatabaseError, match="damaged"):
        Database.open(db_path, PASSPHRASE)


def test_using_a_closed_database_is_refused(database: Database) -> None:
    database.close()
    with pytest.raises(DatabaseError, match="closed"):
        database.connection()


def test_close_is_idempotent(database: Database) -> None:
    database.close()
    database.close()
    assert database.is_closed


def test_context_manager_closes(db_path: Path) -> None:
    db, _ = Database.create(db_path, PASSPHRASE, params=FAST)
    with db:
        assert not db.is_closed
    assert db.is_closed


# ---------------------------------------------------------------------------
# The data really is encrypted
# ---------------------------------------------------------------------------


def test_the_data_file_holds_no_plaintext(db_path: Path) -> None:
    """The acceptance criterion for S06: search the raw bytes for what we wrote."""
    db, _ = Database.create(db_path, PASSPHRASE, params=FAST)
    insert_canary(db)
    db.connection().execute("PRAGMA wal_checkpoint(FULL)")
    db.close()

    for name in (DATA_FILENAME, f"{DATA_FILENAME}-wal"):
        candidate = db_path / name
        if not candidate.is_file():
            continue
        raw = candidate.read_bytes()
        assert CANARY.encode() not in raw, f"{name} contains the merchant name in plaintext"
        assert raw[:15] != b"SQLite format 3", f"{name} has a plain SQLite header"


def test_the_keyring_holds_no_plaintext_secret(db_path: Path) -> None:
    db, recovery = Database.create(db_path, PASSPHRASE, params=FAST)
    key = bytes.fromhex(db.data_key_hex)
    db.close()
    assert recovery is not None

    raw = (db_path / KEYRING_FILENAME).read_bytes()
    assert PASSPHRASE.encode() not in raw
    assert recovery.encode() not in raw
    assert key not in raw


def test_the_data_key_is_available_for_other_tools(database: Database) -> None:
    """The no-lock-in promise: a standard SQLite tool needs the key, not the
    passphrase, so the app has to be able to show it."""
    key = database.data_key_hex
    assert len(key) == 64
    assert int(key, 16) >= 0


# ---------------------------------------------------------------------------
# Changing keys
# ---------------------------------------------------------------------------


def test_changing_the_passphrase_keeps_the_data(db_path: Path) -> None:
    db, _ = Database.create(db_path, PASSPHRASE, params=FAST)
    insert_canary(db)
    db.change_passphrase(PASSPHRASE, "a new passphrase")
    db.close()

    reopened = Database.open(db_path, "a new passphrase")
    try:
        assert reopened.connection().execute("SELECT merchant_raw FROM txn").fetchone()[0] == CANARY
    finally:
        reopened.close()

    with pytest.raises(WrongPassphraseError):
        Database.open(db_path, PASSPHRASE)


def test_changing_the_passphrase_needs_the_old_one(database: Database) -> None:
    with pytest.raises(WrongPassphraseError):
        database.change_passphrase("wrong", "new")


def test_a_new_recovery_key_invalidates_the_old(db_path: Path) -> None:
    db, old = Database.create(db_path, PASSPHRASE, params=FAST)
    assert old is not None
    new = db.new_recovery_key(PASSPHRASE)
    db.close()

    reopened = Database.open_with_recovery_key(db_path, new)
    reopened.close()
    with pytest.raises(WrongPassphraseError):
        Database.open_with_recovery_key(db_path, old)


# ---------------------------------------------------------------------------
# Schema behaviour
# ---------------------------------------------------------------------------


def test_foreign_keys_are_enforced(database: Database) -> None:
    with pytest.raises(Exception, match="FOREIGN KEY"):
        database.connection().execute(
            """INSERT INTO txn (account_id, purchase_date, charge_date, amount,
                                merchant_raw, identity_hash, created_at)
               VALUES (999, '2026-01-01', '2026-01-01', -100, 'x', 'h', 'now')"""
        )


def test_a_badly_formed_date_is_rejected(database: Database) -> None:
    """Guards the invariant that every date is ISO-8601."""
    insert_canary(database)
    with pytest.raises(Exception, match="CHECK"):
        database.connection().execute(
            """INSERT INTO txn (account_id, purchase_date, charge_date, amount,
                                merchant_raw, identity_hash, created_at)
               VALUES (1, '20/11/2026', '2026-12-10', -100, 'x', 'h2', 'now')"""
        )


def test_the_deduplication_key_is_unique(database: Database) -> None:
    """(account, identity_hash, occurrence_index) is what stops a re-imported
    row landing twice - and what lets two identical real charges both land."""
    insert_canary(database)
    conn = database.connection()
    with pytest.raises(Exception, match="UNIQUE"):
        conn.execute(
            """INSERT INTO txn (account_id, purchase_date, charge_date, amount,
                                merchant_raw, identity_hash, occurrence_index, created_at)
               VALUES (1, '2026-11-20', '2026-12-10', -3125, ?, 'hash-1', 0, 'now')""",
            (CANARY,),
        )
    # The same charge genuinely occurring twice is allowed, at a new index.
    conn.execute(
        """INSERT INTO txn (account_id, purchase_date, charge_date, amount,
                            merchant_raw, identity_hash, occurrence_index, created_at)
           VALUES (1, '2026-11-20', '2026-12-10', -3125, ?, 'hash-1', 1, 'now')""",
        (CANARY,),
    )
    assert conn.execute("SELECT count(*) FROM txn").fetchone()[0] == 2


def test_an_unknown_account_kind_is_rejected(database: Database) -> None:
    with pytest.raises(Exception, match="CHECK"):
        database.connection().execute(
            "INSERT INTO account (name, kind, opening_date) VALUES ('x', 'crypto', '2026-01-01')"
        )


def test_full_text_search_finds_a_transaction(database: Database) -> None:
    insert_canary(database)
    conn = database.connection()
    rows = conn.execute("SELECT rowid FROM txn_fts WHERE txn_fts MATCH 'PHARM'").fetchall()
    assert len(rows) == 1


def test_full_text_search_follows_updates_and_deletes(database: Database) -> None:
    insert_canary(database)
    conn = database.connection()
    conn.execute("UPDATE txn SET merchant_raw = 'RAMI LEVY' WHERE id = 1")
    assert not conn.execute("SELECT rowid FROM txn_fts WHERE txn_fts MATCH 'PHARM'").fetchall()
    assert conn.execute("SELECT rowid FROM txn_fts WHERE txn_fts MATCH 'LEVY'").fetchall()

    conn.execute("DELETE FROM txn WHERE id = 1")
    assert not conn.execute("SELECT rowid FROM txn_fts WHERE txn_fts MATCH 'LEVY'").fetchall()


def test_every_schema_table_stores_money_as_integer(database: Database) -> None:
    """No REAL column anywhere: floats and money do not mix."""
    conn = database.connection()
    tables = [
        r[0]
        for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
        )
    ]
    offenders = []
    for table in tables:
        for column in conn.execute(f"PRAGMA table_info('{table}')"):
            if str(column[2]).upper() in {"REAL", "FLOAT", "DOUBLE", "NUMERIC"}:
                offenders.append(f"{table}.{column[1]} is {column[2]}")
    assert not offenders, "money must be integer agorot: " + ", ".join(offenders)


# ---------------------------------------------------------------------------
# Inspection without unlocking
# ---------------------------------------------------------------------------


def test_read_keyring_without_a_passphrase(db_path: Path) -> None:
    db, _ = Database.create(db_path, PASSPHRASE, params=FAST)
    db.close()
    keyring = read_keyring(db_path)
    assert keyring.has_recovery_key


def test_describe_reports_without_unlocking(db_path: Path) -> None:
    db, _ = Database.create(db_path, PASSPHRASE, params=FAST)
    db.close()
    info = describe(db_path)
    assert info["is_database"] is True
    assert info["has_recovery_key"] is True
    assert info["kdf"]["algorithm"] == "argon2id"
    assert info["data_bytes"] > 0
    assert PASSPHRASE not in json.dumps(info)


def test_an_existing_database_upgrades_to_a_new_migration(database: Database) -> None:
    """New migrations must reach databases that already exist, not just new
    ones. Simulated by winding everything after 001 back off an open database.

    Every new migration adds a line below. That is on purpose: undoing a
    migration by hand is the only way to prove the forward path really runs
    against an old database rather than only against a fresh one, and a line
    someone has to add is a line someone has to think about.
    """
    conn = database.connection()
    assert latest_version() >= 3, "this test needs at least three migrations"

    conn.execute("DROP INDEX IF EXISTS idx_txn_charge_date")  # 002
    conn.execute("DROP INDEX IF EXISTS idx_txn_amount")  # 002
    conn.execute("ALTER TABLE audit_log DROP COLUMN undone")  # 003
    conn.execute("DROP INDEX IF EXISTS idx_txn_account_charge_amount")  # 004
    conn.execute("PRAGMA user_version = 1")

    applied = apply_migrations(conn)

    assert [m.version for m in applied] == list(range(2, latest_version() + 1))
    assert current_version(conn) == latest_version()
    indexes = {
        r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'") if r[0]
    }
    assert "idx_txn_charge_date" in indexes
    assert "idx_txn_amount" in indexes
    assert "idx_txn_account_charge_amount" in indexes
    columns = {r[1] for r in conn.execute("PRAGMA table_info(audit_log)")}
    assert "undone" in columns
