"""Versioned schema migrations.

Migrations are plain `.sql` files in `schema/`, named `NNN_description.sql`.
The database records how far it has got in SQLite's own `PRAGMA user_version`,
so no bookkeeping table is needed and the number travels with the file.

Rules for adding one:

* **Never edit a migration that has shipped.** Someone's database has already
  applied it; changing it means their schema and yours silently differ. Add a
  new numbered file instead.
* Each file is applied inside a transaction, so a failure leaves the database
  at the previous version rather than half-migrated.
"""

from __future__ import annotations

import contextlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SCHEMA_DIR = Path(__file__).parent / "schema"
_FILENAME = re.compile(r"^(\d{3})_([a-z0-9_]+)\.sql$")


class MigrationError(Exception):
    """A migration could not be applied, or the set of them is malformed."""


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    sql: str


def discover_migrations(directory: Path | None = None) -> list[Migration]:
    """Every migration on disk, in order.

    Raises if the numbering is broken, because a gap or a duplicate means two
    people added a migration at once and one of them is about to be skipped.
    """
    folder = directory or SCHEMA_DIR
    if not folder.is_dir():
        raise MigrationError(f"no schema directory at {folder}")

    found: list[Migration] = []
    for path in sorted(folder.glob("*.sql")):
        match = _FILENAME.match(path.name)
        if match is None:
            raise MigrationError(
                f"{path.name} is not a valid migration name; "
                "expected NNN_lower_case_description.sql"
            )
        found.append(
            Migration(
                version=int(match.group(1)),
                name=match.group(2),
                sql=path.read_text(encoding="utf-8"),
            )
        )

    versions = [m.version for m in found]
    if len(set(versions)) != len(versions):
        raise MigrationError(f"two migrations share a number: {sorted(versions)}")
    if versions and versions != list(range(1, len(versions) + 1)):
        raise MigrationError(f"migration numbers must run 1..N with no gaps, got {versions}")
    return found


def latest_version(directory: Path | None = None) -> int:
    migrations = discover_migrations(directory)
    return migrations[-1].version if migrations else 0


def current_version(connection: Any) -> int:
    """How far this database has been migrated."""
    row = connection.execute("PRAGMA user_version").fetchone()
    return int(row[0]) if row else 0


def apply_migrations(connection: Any, directory: Path | None = None) -> list[Migration]:
    """Bring the database up to the latest version. Returns what was applied.

    Applying an already-current database is a no-op, so this is safe to call on
    every open.
    """
    migrations = discover_migrations(directory)
    already = current_version(connection)

    if already > (migrations[-1].version if migrations else 0):
        raise MigrationError(
            f"this database is at schema version {already}, but this build only "
            f"knows up to {latest_version(directory)}. It was made by a newer "
            "version of FinTrack; upgrade rather than risk damaging it."
        )

    applied: list[Migration] = []
    for migration in migrations:
        if migration.version <= already:
            continue
        # BEGIN and COMMIT go *inside* the script rather than around it:
        # executescript commits any open transaction before it starts, so a
        # transaction opened out here would be discarded and each statement
        # would land on its own. Bundling them in means a failed migration
        # rolls back to the previous version instead of leaving half a schema.
        #
        # PRAGMA takes no parameters, and the version is an int parsed from a
        # \d{3} filename match, so it cannot carry anything hostile.
        script = f"BEGIN;\n{migration.sql}\nPRAGMA user_version = {migration.version};\nCOMMIT;"
        try:
            connection.executescript(script)
        except Exception as exc:
            # Nothing left to roll back is a perfectly good outcome here.
            with contextlib.suppress(Exception):
                connection.execute("ROLLBACK")
            raise MigrationError(
                f"migration {migration.version:03d}_{migration.name} failed: {exc}"
            ) from exc
        applied.append(migration)

    return applied
