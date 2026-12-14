"""Probe: does SQLCipher actually work, and actually encrypt, on this machine?

Run this before trusting the storage layer:

    .venv/Scripts/python tools/probe_sqlcipher.py

It checks the acceptance criteria for work package S06:

  1. sqlcipher3 imports and reports a SQLCipher version
  2. An encrypted database can be created and written to
  3. Reopening with the correct key returns the data
  4. Reopening with a WRONG key fails
  5. Opening with NO key at all fails
  6. The raw file on disk contains no plaintext of what we wrote
     (with an unencrypted control database, to prove the check can fail)
  7. Re-keying preserves all data and invalidates the old key
  8. Argon2id is deterministic, and calibrated to roughly one second here

SQLCipher writes "hmac check failed" to stderr when it rejects a wrong key.
That noise is the library working correctly, not an error in this probe.

Exits 0 if every check passes, 1 otherwise.
"""

from __future__ import annotations

import secrets
import shutil
import sqlite3
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

CANARY = "SUPER-PHARM 042 REHOVOT"
"""A distinctive string we write to the database. If this appears in the raw
file bytes, the database is not encrypted."""

EXPECTED_ROW = (CANARY, -3125)

results: list[tuple[str, bool, str]] = []


def check(name: str, passed: bool, detail: str = "") -> None:
    results.append((name, passed, detail))
    print(f"  [{'PASS' if passed else 'FAIL'}] {name}" + (f" - {detail}" if detail else ""))


def hexkey(raw: bytes) -> str:
    """SQLCipher raw-key form. 32 bytes of hex means 'use this key directly',
    so SQLCipher skips its own PBKDF2 and we rely on Argon2id instead."""
    return f"x'{raw.hex()}'"


def read_canary(sqlcipher: Any, path: Path, key: bytes | None) -> tuple[bool, Any]:
    """Open, optionally key, read the row back. Always closes the connection.

    Returns (succeeded, row) or (False, exception).
    """
    conn = None
    try:
        conn = sqlcipher.connect(str(path))
        if key is not None:
            conn.execute(f'PRAGMA key = "{hexkey(key)}"')
        return True, conn.execute("SELECT merchant, agorot FROM txn").fetchone()
    except Exception as exc:  # noqa: BLE001
        return False, exc
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001, S110
                pass


def calibrate_argon2(target_seconds: float = 1.0) -> None:
    """Find Argon2id parameters that take about one second on this machine.

    The cost must be tuned per machine: parameters that take a second on a
    laptop take far less on a workstation, and an attacker uses the faster one.
    """
    from argon2.low_level import Type, hash_secret_raw

    salt = secrets.token_bytes(16)
    secret = b"correct horse battery staple"
    base = {"memory_cost": 262144, "parallelism": 4, "hash_len": 32}  # 256 MiB

    k1 = hash_secret_raw(secret=secret, salt=salt, time_cost=3, type=Type.ID, **base)
    k2 = hash_secret_raw(secret=secret, salt=salt, time_cost=3, type=Type.ID, **base)
    k3 = hash_secret_raw(secret=b"a different passphrase", salt=salt,
                         time_cost=3, type=Type.ID, **base)

    check("Argon2id is deterministic", k1 == k2 and len(k1) == 32)
    check("Argon2id separates different passphrases", k1 != k3)

    chosen = None
    for time_cost in (1, 2, 3, 4, 6, 8, 12, 16, 24, 32):
        t0 = time.perf_counter()
        hash_secret_raw(secret=secret, salt=salt, time_cost=time_cost, type=Type.ID, **base)
        elapsed = time.perf_counter() - t0
        print(f"         m=256MiB p=4 t={time_cost:<2} -> {elapsed:.2f}s")
        if elapsed >= target_seconds:
            chosen = (time_cost, elapsed)
            break

    if chosen:
        check(
            "Argon2id calibrated to about one second",
            True,
            f"use time_cost={chosen[0]} (memory_cost=262144, parallelism=4) -> {chosen[1]:.2f}s",
        )
    else:
        check(
            "Argon2id calibrated to about one second",
            False,
            "even time_cost=32 was under target - raise memory_cost above 256 MiB",
        )


def main() -> int:
    print("SQLCipher probe")
    print("=" * 68)

    # --- 1. import -------------------------------------------------------
    try:
        from sqlcipher3 import dbapi2 as sqlcipher
    except Exception as exc:  # noqa: BLE001
        check("sqlcipher3 imports", False, f"{type(exc).__name__}: {exc}")
        print("\nSQLCipher is unavailable. Stop and report before building S06.")
        return 1

    tmp = Path(tempfile.mkdtemp(prefix="fintrack_probe_"))
    db_path = tmp / "probe.fintrack"
    plain_path = tmp / "control_plain.sqlite"

    conn = sqlcipher.connect(str(db_path))
    try:
        version = conn.execute("PRAGMA cipher_version").fetchone()
    finally:
        conn.close()
    db_path.unlink(missing_ok=True)
    check(
        "sqlcipher3 imports and reports a cipher version",
        bool(version),
        f"SQLCipher {version[0]}" if version else "no version reported",
    )

    key_a = secrets.token_bytes(32)
    key_b = secrets.token_bytes(32)

    # --- 2. create and write ---------------------------------------------
    conn = sqlcipher.connect(str(db_path))
    try:
        conn.execute(f'PRAGMA key = "{hexkey(key_a)}"')
        conn.execute("CREATE TABLE txn (id INTEGER PRIMARY KEY, merchant TEXT, agorot INTEGER)")
        conn.execute("INSERT INTO txn (merchant, agorot) VALUES (?, ?)", EXPECTED_ROW)
        conn.commit()
    except Exception as exc:  # noqa: BLE001
        check("encrypted database created and written", False, f"{type(exc).__name__}: {exc}")
        return 1
    finally:
        conn.close()
    check("encrypted database created and written", True, f"{db_path.stat().st_size} bytes")

    # --- 3/4/5. key handling ---------------------------------------------
    ok, row = read_canary(sqlcipher, db_path, key_a)
    check("reopens with the correct key", ok and row == EXPECTED_ROW, f"read back {row!r}")

    ok, err = read_canary(sqlcipher, db_path, key_b)
    check("wrong key is rejected", not ok, type(err).__name__ if not ok else "IT OPENED - data is NOT protected")

    ok, err = read_canary(sqlcipher, db_path, None)
    check("opening with no key is rejected", not ok, type(err).__name__ if not ok else "IT OPENED - file is plaintext")

    # --- 6. the file really is encrypted ----------------------------------
    raw = db_path.read_bytes()
    canary_bytes = CANARY.encode()
    leaked = canary_bytes in raw
    check(
        "canary string absent from the raw encrypted file",
        not leaked,
        "FOUND IN PLAINTEXT" if leaked else f"scanned {len(raw)} bytes",
    )
    check(
        "file header is not a plain SQLite header",
        raw[:15] != b"SQLite format 3",
        f"starts with {raw[:16]!r}",
    )

    # control: an UNENCRYPTED database must leak, proving the check works
    cc = sqlite3.connect(str(plain_path))
    try:
        cc.execute("CREATE TABLE txn (id INTEGER PRIMARY KEY, merchant TEXT)")
        cc.execute("INSERT INTO txn (merchant) VALUES (?)", (CANARY,))
        cc.commit()
    finally:
        cc.close()
    control_leaks = canary_bytes in plain_path.read_bytes()
    check(
        "control: an unencrypted database DOES leak the canary",
        control_leaks,
        "so the leak check is meaningful" if control_leaks else "LEAK CHECK IS BROKEN",
    )

    # --- 7. re-key --------------------------------------------------------
    conn = sqlcipher.connect(str(db_path))
    try:
        conn.execute(f'PRAGMA key = "{hexkey(key_a)}"')
        conn.execute(f'PRAGMA rekey = "{hexkey(key_b)}"')
        rekeyed = True
    except Exception as exc:  # noqa: BLE001
        check("re-key succeeds", False, f"{type(exc).__name__}: {exc}")
        rekeyed = False
    finally:
        conn.close()

    if rekeyed:
        ok, row = read_canary(sqlcipher, db_path, key_b)
        check("re-key preserves the data", ok and row == EXPECTED_ROW, f"read back {row!r}")
        ok, _ = read_canary(sqlcipher, db_path, key_a)
        check("re-key invalidates the old key", not ok)

    # --- 8. Argon2id ------------------------------------------------------
    try:
        calibrate_argon2()
    except Exception as exc:  # noqa: BLE001
        check("Argon2id works", False, f"{type(exc).__name__}: {exc}")

    shutil.rmtree(tmp, ignore_errors=True)

    print("=" * 68)
    failed = [name for name, passed, _ in results if not passed]
    if failed:
        print(f"{len(failed)} of {len(results)} checks FAILED:")
        for name in failed:
            print(f"  - {name}")
        return 1
    print(f"All {len(results)} checks passed. SQLCipher is usable on this machine.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
