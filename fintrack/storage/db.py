"""The encrypted database: creating, opening, closing and re-keying it.

## What a FinTrack database is on disk

A **folder** with a `.fintrack` suffix, not a single file::

    MyFinances.fintrack/
        data.db         the SQLCipher database - encrypted, unreadable alone
        keyring.json    wrapped keys, salts and KDF cost; no usable secret
        data.db-wal     SQLite's write-ahead log, while the app is running
        data.db-shm

The envelope design in `crypto.py` needs somewhere to keep the wrapped keys,
and that somewhere cannot be inside the encrypted database - you would need the
key to read the thing that gives you the key.

The alternative was a sidecar file sitting next to a `.fintrack` file. A folder
was chosen instead because the two parts are useless apart: someone who copies
or emails `MyFinances.fintrack` must get the keyring with it, and a folder moves
as one object where a loose pair of files does not. Backups bundle the folder
into one sealed file (S50), so the multi-file shape never reaches the user.

`data.db` is an ordinary SQLCipher database. Given the raw data key - which
Settings can show you - any standard tool opens it. That is the no-lock-in
promise in README.md, and it is worth noting the key, not the passphrase, is
what such a tool needs.

## Threads

SQLite connections are not safely shared between threads, so each thread asks
for its own with `connection()`. The data key is held once, in the `Database`
object, and reused for each connection.
"""

from __future__ import annotations

import contextlib
import json
import shutil
import threading
from pathlib import Path
from types import TracebackType
from typing import Any, Final

from fintrack.storage.crypto import (
    CryptoError,
    KdfParams,
    Keyring,
    WrongPassphraseError,
    calibrate_kdf,
)
from fintrack.storage.migrations import apply_migrations, current_version, latest_version

BUNDLE_SUFFIX: Final = ".fintrack"
DATA_FILENAME: Final = "data.db"
KEYRING_FILENAME: Final = "keyring.json"

__all__ = [
    "BUNDLE_SUFFIX",
    "Database",
    "DatabaseError",
    "NotAFintrackDatabaseError",
    "SQLCipherUnavailableError",
    "is_fintrack_database",
    "sqlcipher_version",
]


class DatabaseError(Exception):
    """Base class for storage failures."""


class SQLCipherUnavailableError(DatabaseError):
    """SQLCipher could not be loaded, so nothing can be encrypted."""


class NotAFintrackDatabaseError(DatabaseError):
    """The path is not a FinTrack database, or is missing part of one."""


# ---------------------------------------------------------------------------
# Capability probe
# ---------------------------------------------------------------------------


def _load_sqlcipher() -> Any:
    """Import SQLCipher, or explain clearly what to do about it.

    Checked on first use rather than at import, so that importing this module
    (for its constants, or in a test) does not require the native library.
    """
    try:
        from sqlcipher3 import dbapi2
    except ImportError as exc:  # pragma: no cover - environment-specific
        raise SQLCipherUnavailableError(
            "SQLCipher is not installed, so the database cannot be encrypted.\n"
            "Install it with:  pip install sqlcipher3-wheels\n"
            "FinTrack will not fall back to an unencrypted database."
        ) from exc
    return dbapi2


def sqlcipher_version() -> str:
    """The SQLCipher version in use, e.g. '4.12.0 community'."""
    module = _load_sqlcipher()
    connection = module.connect(":memory:")
    try:
        row = connection.execute("PRAGMA cipher_version").fetchone()
    finally:
        connection.close()
    if not row or not row[0]:
        raise SQLCipherUnavailableError(
            "The sqlite3 library in use is not SQLCipher: it reports no cipher "
            "version, which means it would write your finances in plaintext."
        )
    return str(row[0])


# ---------------------------------------------------------------------------
# Bundle paths
# ---------------------------------------------------------------------------


def _bundle_paths(path: Path | str) -> tuple[Path, Path, Path]:
    root = Path(path)
    return root, root / DATA_FILENAME, root / KEYRING_FILENAME


def is_fintrack_database(path: Path | str) -> bool:
    """True if `path` looks like a complete FinTrack database."""
    _, data, keyring = _bundle_paths(path)
    return data.is_file() and keyring.is_file()


# ---------------------------------------------------------------------------
# The database
# ---------------------------------------------------------------------------


class Database:
    """An open, unlocked FinTrack database.

    Obtained from `create`, `open` or `open_with_recovery_key`; never
    constructed directly, because an instance always holds a live data key.
    """

    def __init__(self, root: Path, keyring: Keyring, data_key: bytes) -> None:
        self._root = root
        self._keyring = keyring
        self._data_key = data_key
        self._closed = False
        self._local = threading.local()
        self._lock = threading.Lock()
        self._connections: list[Any] = []

    # -- properties --------------------------------------------------------

    @property
    def path(self) -> Path:
        return self._root

    @property
    def data_path(self) -> Path:
        return self._root / DATA_FILENAME

    @property
    def keyring_path(self) -> Path:
        return self._root / KEYRING_FILENAME

    @property
    def keyring(self) -> Keyring:
        return self._keyring

    @property
    def is_closed(self) -> bool:
        return self._closed

    @property
    def data_key_hex(self) -> str:
        """The raw key, for opening `data.db` in another SQLite tool.

        Shown only when the user explicitly asks for it. Anyone holding this
        can read the database without the passphrase.
        """
        self._check_open()
        return self._data_key.hex()

    @property
    def schema_version(self) -> int:
        return current_version(self.connection())

    # -- creating and opening ---------------------------------------------

    @classmethod
    def create(
        cls,
        path: Path | str,
        passphrase: str,
        *,
        params: KdfParams | None = None,
        with_recovery_key: bool = True,
    ) -> tuple[Database, str | None]:
        """Create a new database and migrate it to the current schema.

        `params` defaults to cost measured on this machine, which takes a
        second or two - the caller should run this off the UI thread.

        Returns the open database and the recovery key, which is the only time
        that key exists in readable form.
        """
        root, data, keyring_file = _bundle_paths(path)
        if root.exists() and any(root.iterdir()):
            raise DatabaseError(f"{root} already exists and is not empty")

        chosen = params or calibrate_kdf()[0]
        keyring, data_key, recovery = Keyring.create(
            passphrase, params=chosen, with_recovery_key=with_recovery_key
        )

        root.mkdir(parents=True, exist_ok=True)
        try:
            keyring_file.write_bytes(keyring.to_json())
            database = cls(root, keyring, data_key)
            connection = database.connection()
            apply_migrations(connection)
        except Exception:
            # Leave nothing half-made behind.
            shutil.rmtree(root, ignore_errors=True)
            raise
        assert data.exists()
        return database, recovery

    @classmethod
    def open(cls, path: Path | str, passphrase: str) -> Database:
        """Open an existing database with the passphrase."""
        root, keyring = cls._require_bundle(path)
        return cls._finish_open(root, keyring, keyring.unlock(passphrase))

    @classmethod
    def open_with_recovery_key(cls, path: Path | str, recovery_key: str) -> Database:
        """Open an existing database with the written-down recovery key."""
        root, keyring = cls._require_bundle(path)
        return cls._finish_open(root, keyring, keyring.unlock_with_recovery_key(recovery_key))

    @classmethod
    def _require_bundle(cls, path: Path | str) -> tuple[Path, Keyring]:
        root, data, keyring_file = _bundle_paths(path)
        if not root.is_dir():
            raise NotAFintrackDatabaseError(f"{root} is not a FinTrack database")
        if not data.is_file():
            raise NotAFintrackDatabaseError(f"{root} has no {DATA_FILENAME}")
        if not keyring_file.is_file():
            raise NotAFintrackDatabaseError(
                f"{root} has no {KEYRING_FILENAME}. Without it the data cannot "
                "be unlocked by any passphrase. Restore it from a backup."
            )
        try:
            return root, Keyring.from_json(keyring_file.read_bytes())
        except CryptoError as exc:
            raise NotAFintrackDatabaseError(f"{keyring_file} is damaged: {exc}") from exc

    @classmethod
    def _finish_open(cls, root: Path, keyring: Keyring, data_key: bytes) -> Database:
        database = cls(root, keyring, data_key)
        try:
            connection = database.connection()
            if current_version(connection) > latest_version():
                raise DatabaseError(
                    "This database was made by a newer version of FinTrack. "
                    "Upgrade before opening it."
                )
            apply_migrations(connection)
        except Exception:
            database.close()
            raise
        return database

    # -- connections -------------------------------------------------------

    def connection(self) -> Any:
        """This thread's connection, opened and keyed on first use."""
        self._check_open()
        existing = getattr(self._local, "connection", None)
        if existing is not None:
            return existing

        module = _load_sqlcipher()
        connection = module.connect(str(self.data_path), isolation_level=None)
        try:
            # The raw-key form: SQLCipher uses these bytes directly instead of
            # running its own PBKDF2, because Argon2id has already done the
            # stretching in crypto.py.
            connection.execute(f"PRAGMA key = \"x'{self._data_key.hex()}'\"")
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA journal_mode = WAL")
            connection.execute("PRAGMA synchronous = NORMAL")
            connection.execute("PRAGMA busy_timeout = 5000")
            # Touch the database so a wrong key fails here rather than later.
            connection.execute("SELECT count(*) FROM sqlite_master").fetchone()
        except Exception as exc:
            connection.close()
            raise WrongPassphraseError("the database could not be unlocked") from exc

        connection.row_factory = module.Row
        self._local.connection = connection
        with self._lock:
            self._connections.append(connection)
        return connection

    ANALYSIS_LIMIT: Final = 400
    """How many index rows `PRAGMA optimize` may sample per index.

    SQLite's own recommendation. Unbounded, `ANALYZE` on a large table
    is slow enough to be noticed at exactly the moment somebody is
    closing the window; four hundred samples is enough to tell a
    useful index from a useless one.
    """

    def analyse(self) -> None:
        """Refresh the statistics the query planner reasons from.

        Without them SQLite assumes an equality constraint is
        selective, and `transfer_id IS NULL` - true of every row in a
        household that has never recorded a transfer - looks like the
        best index in the table. S56 measured a month report choosing
        that index and scanning all hundred thousand rows: 250 ms
        against a 300 ms target, with the right plan taking 3 ms.

        Called after an import, which is the only time the shape of
        the table changes enough to matter.
        """
        self._check_open()
        connection = self.connection()
        connection.execute("ANALYZE")
        connection.commit()

    def close(self) -> None:
        """Close every connection. Safe to call more than once.

        Each one is given a chance to refresh stale statistics on the
        way out - SQLite's recommended idiom, bounded so that closing
        a window never waits on a full table scan.
        """
        with self._lock:
            for connection in self._connections:
                with contextlib.suppress(Exception):
                    connection.execute(f"PRAGMA analysis_limit={self.ANALYSIS_LIMIT}")
                    connection.execute("PRAGMA optimize")
            for connection in self._connections:
                # A connection that is already broken must not stop us
                # closing the rest.
                with contextlib.suppress(Exception):
                    connection.close()
            self._connections.clear()
        self._local = threading.local()
        self._closed = True

    def __enter__(self) -> Database:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def _check_open(self) -> None:
        if self._closed:
            raise DatabaseError("this database is closed")

    # -- keys --------------------------------------------------------------

    def change_passphrase(
        self, old_passphrase: str, new_passphrase: str, *, params: KdfParams | None = None
    ) -> None:
        """Re-wrap the data key under a new passphrase.

        The database is not rewritten, so this is instant however large it is,
        and existing backups still open.
        """
        self._check_open()
        updated = self._keyring.change_passphrase(old_passphrase, new_passphrase, params=params)
        self._write_keyring(updated)

    def new_recovery_key(self, passphrase: str) -> str:
        """Issue a fresh recovery key and invalidate the previous one."""
        self._check_open()
        updated, recovery = self._keyring.with_new_recovery_key(passphrase)
        self._write_keyring(updated)
        return recovery

    def _write_keyring(self, keyring: Keyring) -> None:
        """Replace keyring.json without ever leaving it absent or half-written.

        Losing this file means losing the database, so it is written to a
        temporary name and moved into place, which is atomic.
        """
        temporary = self.keyring_path.with_suffix(".json.new")
        temporary.write_bytes(keyring.to_json())
        temporary.replace(self.keyring_path)
        self._keyring = keyring


def read_keyring(path: Path | str) -> Keyring:
    """The keyring of a database, without unlocking it.

    Lets the unlock screen tell whether a recovery key is even an option
    before asking for a passphrase.
    """
    _, _, keyring_file = _bundle_paths(path)
    if not keyring_file.is_file():
        raise NotAFintrackDatabaseError(f"no {KEYRING_FILENAME} at {keyring_file}")
    try:
        return Keyring.from_json(keyring_file.read_bytes())
    except CryptoError as exc:
        raise NotAFintrackDatabaseError(f"{keyring_file} is damaged: {exc}") from exc


def describe(path: Path | str) -> dict[str, Any]:
    """Facts about a database that need no passphrase. For diagnostics."""
    root, data, keyring_file = _bundle_paths(path)
    info: dict[str, Any] = {
        "path": str(root),
        "is_database": is_fintrack_database(root),
        "data_bytes": data.stat().st_size if data.is_file() else None,
    }
    if keyring_file.is_file():
        try:
            payload = json.loads(keyring_file.read_bytes())
            info["keyring_version"] = payload.get("version")
            info["kdf"] = payload.get("kdf")
            info["has_recovery_key"] = payload.get("recovery_wrapped") is not None
        except (ValueError, OSError):
            info["keyring"] = "damaged"
    return info
