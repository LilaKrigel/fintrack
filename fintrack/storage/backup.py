"""Backups, and a restore that checks before it destroys anything.

A backup system has one job that matters more than making backups,
which is not making things worse. The failure that costs a person
their data is not a backup that was never taken; it is a restore that
replaced a working database with a corrupted archive and then found
out. So **nothing is replaced until the archive has been verified and
the live bundle has been set aside**, and if anything goes wrong in
the middle the original is put back.

**A backup is a copy of the bundle, not an export.** The bundle is
`data.db` and `keyring.json`, and `data.db` is SQLCipher-encrypted at
rest - so a copy of it is encrypted too, with the same passphrase,
without this module ever holding a key. An export (S50's other half)
is plaintext and is a different thing for a different purpose; saying
"backup" of one and "export" of the other is most of what stops
somebody emailing the wrong file.

**Verification is a digest written at the time, checked at restore.**
A manifest records the size and SHA-256 of every file, and a restore
recomputes them. That catches a truncated copy, a half-written file
and a bit that rotted on a USB stick. It does not catch a deliberate
forgery, and it is not meant to: the threat here is a bad disk, not an
adversary who has already got at your backup folder.

**A schedule is a question about dates, not a thread.** `due_backups`
takes the last run and the policy and says whether one is owed. What
runs it is the application's business; what counts as owed is this
module's, and keeping those apart is what makes the rule testable
without waiting a day.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import zipfile
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any, Final

from fintrack.storage.db import (
    BUNDLE_SUFFIX,
    DATA_FILENAME,
    KEYRING_FILENAME,
    is_fintrack_database,
)

MANIFEST_NAME: Final = "fintrack-backup.json"
MANIFEST_VERSION: Final = 1
DIGEST: Final = "sha256"
CHUNK: Final = 1 << 20
BACKUP_SUFFIX: Final = ".fintrack-backup"
SET_ASIDE_SUFFIX: Final = ".replaced"
"""What the live bundle is renamed to while a restore runs. Left
behind if anything fails, and removed only once the new one is in
place and verified."""

CONTENTS: Final = (DATA_FILENAME, KEYRING_FILENAME)
"""The two files a bundle is. Both are required: the data without the
keyring cannot be opened, and nor can the keyring without the data."""


class BackupError(Exception):
    """A backup that cannot be made, or an archive that cannot be trusted."""


class CorruptBackupError(BackupError):
    """The archive does not match the manifest written with it."""


# ---------------------------------------------------------------------------
# Digests
# ---------------------------------------------------------------------------


def digest_of(path: Path) -> str:
    """The SHA-256 of a file, read in chunks.

    In chunks because a database is not guaranteed to fit in memory
    twice and a backup should not be the thing that runs a machine out
    of it.
    """
    found = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(CHUNK):
            found.update(chunk)
    return found.hexdigest()


def digest_of_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


# ---------------------------------------------------------------------------
# The manifest
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Entry:
    """One file in the archive, with enough to check it came back whole."""

    name: str
    size: int
    digest: str

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "size": self.size, DIGEST: self.digest}


@dataclass(frozen=True, slots=True)
class Manifest:
    """What was backed up, when, and what it should hash to."""

    taken_at: datetime
    source: str
    entries: tuple[Entry, ...] = ()
    version: int = MANIFEST_VERSION

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(entry.name for entry in self.entries)

    @property
    def total_size(self) -> int:
        return sum(entry.size for entry in self.entries)

    def entry(self, name: str) -> Entry:
        for item in self.entries:
            if item.name == name:
                return item
        raise BackupError(f"the manifest has no entry for {name!r}")

    def as_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "taken_at": self.taken_at.isoformat(),
            "source": self.source,
            "digest": DIGEST,
            "files": [entry.as_dict() for entry in self.entries],
        }


def manifest_from(payload: Any) -> Manifest:
    """Read a manifest back, refusing a version or digest it cannot check."""
    if not isinstance(payload, dict):
        raise CorruptBackupError("the manifest is not an object")
    if payload.get("version") != MANIFEST_VERSION:
        raise CorruptBackupError(
            f"this backup says version {payload.get('version')!r} and this reads "
            f"version {MANIFEST_VERSION}"
        )
    if payload.get("digest") != DIGEST:
        raise CorruptBackupError(
            f"this backup is checked with {payload.get('digest')!r}, not {DIGEST}"
        )
    try:
        return Manifest(
            taken_at=datetime.fromisoformat(payload["taken_at"]),
            source=payload["source"],
            entries=tuple(
                Entry(name=item["name"], size=item["size"], digest=item[DIGEST])
                for item in payload["files"]
            ),
            version=payload["version"],
        )
    except (KeyError, TypeError, ValueError) as error:
        raise CorruptBackupError(f"the manifest cannot be read: {error}") from error


# ---------------------------------------------------------------------------
# Taking one
# ---------------------------------------------------------------------------


def backup_name(source: Path, when: datetime) -> str:
    """`Household-2026-03-15-1407.fintrack-backup`.

    Sortable, and with the time in it, because the commonest thing
    anybody does with a backup folder is look for the newest.
    """
    stem = source.name.removesuffix(BUNDLE_SUFFIX) or "fintrack"
    return f"{stem}-{when:%Y-%m-%d-%H%M}{BACKUP_SUFFIX}"


def create(source: Path, destination: Path, *, now: datetime | None = None) -> Path:
    """Copy a bundle into a verified archive.

    The database is encrypted on disk, so the archive is too - this
    function never sees a key and never asks for a passphrase. The
    manifest goes in last, after every file has been written and
    hashed from what was actually copied.
    """
    when = now if now is not None else datetime.now()
    if not is_fintrack_database(source):
        raise BackupError(f"{source} is not a FinTrack database")

    destination.mkdir(parents=True, exist_ok=True)
    target = destination / backup_name(source, when)
    if target.exists():
        raise BackupError(f"{target.name} already exists")

    entries: list[Entry] = []
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name in CONTENTS:
            # No per-file check: `is_fintrack_database` above is
            # exactly "both of these files are there", so a missing
            # one has already been refused and the check here was
            # indistinguishable from no check.
            path = source / name
            archive.write(path, name)
            entries.append(Entry(name=name, size=path.stat().st_size, digest=digest_of(path)))
        manifest = Manifest(taken_at=when, source=source.name, entries=tuple(entries))
        archive.writestr(
            MANIFEST_NAME, json.dumps(manifest.as_dict(), ensure_ascii=False, indent=2)
        )
    return target


def read_manifest(archive: Path) -> Manifest:
    if not zipfile.is_zipfile(archive):
        raise CorruptBackupError(f"{archive.name} is not a backup archive")
    with zipfile.ZipFile(archive) as zipped:
        if MANIFEST_NAME not in zipped.namelist():
            raise CorruptBackupError(f"{archive.name} has no manifest")
        return manifest_from(json.loads(zipped.read(MANIFEST_NAME)))


@dataclass(frozen=True, slots=True)
class Check:
    """What a verification found. Reasons, not a bare boolean."""

    archive: Path
    manifest: Manifest | None = None
    problems: tuple[str, ...] = ()

    @property
    def is_good(self) -> bool:
        return self.manifest is not None and not self.problems

    @property
    def sentence(self) -> str:
        if self.is_good:
            assert self.manifest is not None
            return (
                f"{self.archive.name}: {len(self.manifest.entries)} files, "
                f"taken {self.manifest.taken_at:%Y-%m-%d %H:%M}"
            )
        return f"{self.archive.name}: " + "; ".join(self.problems or ("unreadable",))


def verify(archive: Path) -> Check:
    """Check an archive against the manifest written inside it.

    Reads every byte and recomputes every digest. Slower than trusting
    the file, and this is the one place in the application where being
    slow is obviously the right trade.
    """
    try:
        manifest = read_manifest(archive)
    except CorruptBackupError as error:
        return Check(archive, None, (str(error),))

    problems: list[str] = []
    with zipfile.ZipFile(archive) as zipped:
        held = set(zipped.namelist())
        for name in CONTENTS:
            if name not in held:
                problems.append(f"{name} is missing from the archive")
        for entry in manifest.entries:
            if entry.name not in held:
                problems.append(f"{entry.name} is in the manifest and not the archive")
                continue
            payload = zipped.read(entry.name)
            if len(payload) != entry.size:
                problems.append(f"{entry.name} is {len(payload)} bytes and should be {entry.size}")
            elif digest_of_bytes(payload) != entry.digest:
                problems.append(f"{entry.name} does not match its digest")
    return Check(archive, manifest, tuple(problems))


# ---------------------------------------------------------------------------
# Putting one back
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Restored:
    """What a restore did, including where the old one went."""

    destination: Path
    manifest: Manifest
    replaced: bool
    set_aside: Path | None = None


def restore(archive: Path, destination: Path, *, keep_replaced: bool = False) -> Restored:
    """Put a verified backup in place of a bundle.

    In this order, and the order is the whole point:

    1. verify the archive, and refuse before touching anything;
    2. unpack it beside the destination, not over it;
    3. move the live bundle aside;
    4. move the new one in;
    5. and only then remove what was set aside.

    A failure at any step leaves the original where it was. The worst
    case is a half-unpacked folder next to a working database, which
    is a tidying job rather than a loss.

    **The database must be closed.** Windows will not rename a folder
    that has an open file in it, so a restore over a live bundle
    raises `PermissionError` - which is the right failure, loudly, at
    the step that sets the original aside and before anything has
    been removed.
    """
    check = verify(archive)
    if not check.is_good:
        raise CorruptBackupError(
            f"refusing to restore: {check.sentence}. The database was not touched."
        )
    assert check.manifest is not None

    staging = destination.with_name(destination.name + ".incoming")
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)

    with zipfile.ZipFile(archive) as zipped:
        for name in CONTENTS:
            (staging / name).write_bytes(zipped.read(name))

    # No check that the unpacked folder is a FinTrack database:
    # `verify` has already refused an archive missing either of
    # `CONTENTS`, and those two files are what makes one. The check
    # was indistinguishable from no check.

    set_aside: Path | None = None
    replaced = destination.exists()
    if replaced:
        set_aside = destination.with_name(destination.name + SET_ASIDE_SUFFIX)
        if set_aside.exists():
            shutil.rmtree(set_aside)
        destination.rename(set_aside)

    try:
        staging.rename(destination)
    except OSError:
        # Putting the original back is the only thing that matters here.
        if set_aside is not None:
            set_aside.rename(destination)
        raise

    if set_aside is not None and not keep_replaced:
        shutil.rmtree(set_aside)
        set_aside = None
    return Restored(destination, check.manifest, replaced, set_aside)


# ---------------------------------------------------------------------------
# Scheduling
# ---------------------------------------------------------------------------


class Cadence(StrEnum):
    """How often a backup is owed."""

    OFF = "off"
    DAILY = "daily"
    WEEKLY = "weekly"
    MONTHLY = "monthly"

    @property
    def days(self) -> int:
        return {
            Cadence.OFF: 0,
            Cadence.DAILY: 1,
            Cadence.WEEKLY: 7,
            Cadence.MONTHLY: 30,
        }[self]


@dataclass(frozen=True, slots=True)
class Policy:
    """When to back up, and how many to keep."""

    cadence: Cadence = Cadence.WEEKLY
    keep: int = 8
    folder: Path | None = None

    def __post_init__(self) -> None:
        if self.keep < 1:
            raise BackupError("a policy that keeps nothing is not a backup policy")


def is_due(policy: Policy, last: datetime | None, now: datetime) -> bool:
    """Whether a backup is owed.

    A policy that is off never is. A policy that has never run always
    is - the first backup is the one most likely to be missing.
    """
    if policy.cadence is Cadence.OFF:
        return False
    if last is None:
        return True
    return now - last >= timedelta(days=policy.cadence.days)


def next_due(policy: Policy, last: datetime | None, now: datetime) -> datetime | None:
    """When the next one falls, or `None` if the policy is off."""
    if policy.cadence is Cadence.OFF:
        return None
    if last is None:
        return now
    return last + timedelta(days=policy.cadence.days)


def archives_in(folder: Path) -> list[Path]:
    """Every backup in a folder, newest first by name.

    By name rather than by modification time, because the name holds
    the moment it was taken and a file copied between folders does
    not keep its timestamps.
    """
    # No guard for a folder that is not there: `glob` on one yields
    # nothing, so the check was indistinguishable from no check.
    return sorted(folder.glob(f"*{BACKUP_SUFFIX}"), reverse=True)


def prune(folder: Path, policy: Policy) -> list[Path]:
    """Delete the oldest archives past the keep count, and say which.

    Returns what it deleted rather than how many, because "it removed
    four" is not something anybody can check and a list of names is.
    """
    found = archives_in(folder)
    doomed = found[policy.keep :]
    for path in doomed:
        path.unlink()
    return doomed


def run_scheduled(
    source: Path,
    policy: Policy,
    *,
    last: datetime | None,
    now: datetime,
) -> Path | None:
    """Take a backup if one is owed, then prune. `None` if none was owed.

    One function so that a caller cannot take a backup and forget to
    prune, which is how a backup folder becomes the largest thing on
    a machine.
    """
    if policy.folder is None:
        raise BackupError("a scheduled backup needs somewhere to put it")
    if not is_due(policy, last, now):
        return None
    made = create(source, policy.folder, now=now)
    prune(policy.folder, policy)
    return made


def latest(folder: Path) -> Path | None:
    found = archives_in(folder)
    return found[0] if found else None


def taken_dates(archives: Iterable[Path]) -> list[date]:
    """The day each archive was taken, read from its manifest."""
    found: list[date] = []
    for path in archives:
        try:
            found.append(read_manifest(path).taken_at.date())
        except CorruptBackupError:
            continue
    return found


def describe(archives: Sequence[Path]) -> list[str]:
    """One line per archive, for a settings screen."""
    return [verify(path).sentence for path in archives]


__all__ = [
    "BACKUP_SUFFIX",
    "CHUNK",
    "CONTENTS",
    "DIGEST",
    "MANIFEST_NAME",
    "MANIFEST_VERSION",
    "SET_ASIDE_SUFFIX",
    "BackupError",
    "Cadence",
    "Check",
    "CorruptBackupError",
    "Entry",
    "Manifest",
    "Policy",
    "Restored",
    "archives_in",
    "backup_name",
    "create",
    "describe",
    "digest_of",
    "digest_of_bytes",
    "is_due",
    "latest",
    "manifest_from",
    "next_due",
    "prune",
    "read_manifest",
    "restore",
    "run_scheduled",
    "taken_dates",
    "verify",
]
