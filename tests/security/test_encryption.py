"""The file on disk gives nothing away (work package S55).

The claim is that a FinTrack database is useless to somebody who has
the file and not the passphrase. The only way to check that is to
write real-looking data, close the database, and read the bytes.

**The marker strings are deliberately unnatural.** A test that
searched for "Shufersal" could pass on an empty file, on a file that
was never written, or on a test that pointed at the wrong path. A
string like `ZZQQ-CONFIDENTIAL-MERCHANT` cannot appear unless this
application put it there, and its absence is therefore evidence
rather than coincidence.

**And the control matters more than the test.** `test_the_search_
would_find_it_in_the_clear` writes the same strings into an unencrypted
file in the same way and finds them, which is what proves the search
works. Without it, "not found" could mean "looked in the wrong place".
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from fintrack.core.models import Account, Transaction
from fintrack.core.money import Money
from fintrack.storage.crypto import KdfParams, WrongPassphraseError
from fintrack.storage.db import DATA_FILENAME, KEYRING_FILENAME, Database
from fintrack.storage.repositories import Repositories
from tests.security.conftest import (
    FAST,
    PASSPHRASE,
    SECRET_AGOROT,
    SECRET_AMOUNT,
    SECRET_MERCHANT,
    SECRET_NOTE,
)

M = Money.parse


def _stock(repos: Repositories, account: Account) -> None:
    assert account.id is not None
    repos.transactions.add(
        Transaction(
            account_id=account.id,
            purchase_date=__import__("datetime").date(2026, 3, 2),
            charge_date=__import__("datetime").date(2026, 3, 2),
            amount=M(SECRET_AMOUNT),
            merchant_raw=SECRET_MERCHANT,
            identity_hash="s1".ljust(16, "0"),
            note=SECRET_NOTE,
        )
    )


# ---------------------------------------------------------------------------
# What is on disk
# ---------------------------------------------------------------------------


@pytest.fixture
def written(database: Database, repos: Repositories, account: Account, bundle: Path) -> Path:
    """A closed bundle with one very recognisable transaction in it."""
    _stock(repos, account)
    database.close()
    return bundle / DATA_FILENAME


def test_the_file_holds_no_merchant_name(written: Path) -> None:
    payload = written.read_bytes()
    assert SECRET_MERCHANT.encode("utf-8") not in payload
    assert SECRET_MERCHANT.encode("utf-16-le") not in payload


def test_the_file_holds_no_note(written: Path) -> None:
    assert SECRET_NOTE.encode("utf-8") not in written.read_bytes()


def test_the_file_holds_no_amount(written: Path) -> None:
    """Neither as a person would read it nor as it is stored.

    A leak test that only looked for "-8,204.37" would miss the way
    the amount is actually written, which is the integer.
    """
    payload = written.read_bytes()
    assert SECRET_AMOUNT.encode("utf-8") not in payload
    assert SECRET_AGOROT.encode("utf-8") not in payload


def test_the_file_holds_no_table_names(written: Path) -> None:
    """SQLite writes its schema into the first page in the clear.
    Finding `CREATE TABLE txn` would mean the file is not encrypted at
    all, whatever else is or is not in it."""
    payload = written.read_bytes()
    assert b"CREATE TABLE" not in payload
    assert b"txn" not in payload


def test_the_file_is_not_a_sqlite_file_to_look_at(written: Path) -> None:
    """A plain SQLite database begins `SQLite format 3`. An encrypted
    one begins with the salt, which is random."""
    assert not written.read_bytes().startswith(b"SQLite format 3")


def test_the_search_would_find_it_in_the_clear(tmp_path: Path) -> None:
    """The control, and the more important half: this writes the same
    strings into an unencrypted database the same way and finds them.

    Without it, every assertion above could be passing because the
    search is broken or the path is wrong.
    """
    plain = tmp_path / "plain.db"
    connection = sqlite3.connect(plain)
    connection.execute("CREATE TABLE txn (merchant TEXT, note TEXT, amount INTEGER)")
    connection.execute(
        "INSERT INTO txn VALUES (?, ?, ?)",
        (SECRET_MERCHANT, SECRET_NOTE, int(SECRET_AGOROT)),
    )
    connection.commit()
    connection.close()

    payload = plain.read_bytes()
    assert SECRET_MERCHANT.encode("utf-8") in payload
    assert SECRET_NOTE.encode("utf-8") in payload
    assert b"CREATE TABLE" in payload
    assert payload.startswith(b"SQLite format 3")


# ---------------------------------------------------------------------------
# What it takes to open
# ---------------------------------------------------------------------------


def test_the_wrong_passphrase_opens_nothing(written: Path, bundle: Path) -> None:
    with pytest.raises(WrongPassphraseError):
        Database.open(bundle, PASSPHRASE + "!")


def test_the_right_passphrase_gives_it_all_back(written: Path, bundle: Path) -> None:
    """The other half of the claim: encrypted is not the same as lost."""
    reopened = Database.open(bundle, PASSPHRASE)
    try:
        rows = Repositories(reopened).transactions.page(None)
        assert [row.merchant_raw for row in rows] == [SECRET_MERCHANT]
        assert rows[0].note == SECRET_NOTE
        assert rows[0].amount == M(SECRET_AMOUNT)
    finally:
        reopened.close()


def test_the_keyring_holds_no_passphrase(written: Path, bundle: Path) -> None:
    """It holds what is needed to *check* one, which is not the same
    thing - and a keyring with the passphrase in it would make the
    encryption decorative."""
    payload = (bundle / KEYRING_FILENAME).read_bytes()
    assert PASSPHRASE.encode("utf-8") not in payload
    assert SECRET_MERCHANT.encode("utf-8") not in payload


def test_the_keyring_is_no_use_without_the_data(
    written: Path, bundle: Path, tmp_path: Path
) -> None:
    """Both files or nothing: a backup that copied one would be a
    backup of nothing, which is why S50 copies both."""
    lonely = tmp_path / "Half.fintrack"
    lonely.mkdir()
    (lonely / KEYRING_FILENAME).write_bytes((bundle / KEYRING_FILENAME).read_bytes())

    with pytest.raises(Exception, match=r"has no data[.]db"):
        Database.open(lonely, PASSPHRASE)


def test_two_databases_with_one_passphrase_look_different(tmp_path: Path) -> None:
    """The salt is per database. Two files made the same way with the
    same words must not be byte-identical, or one cracked passphrase
    would be every household's."""
    first, _ = Database.create(tmp_path / "A.fintrack", PASSPHRASE, params=FAST)
    second, _ = Database.create(tmp_path / "B.fintrack", PASSPHRASE, params=FAST)
    first.close()
    second.close()

    a = (tmp_path / "A.fintrack" / DATA_FILENAME).read_bytes()
    b = (tmp_path / "B.fintrack" / DATA_FILENAME).read_bytes()
    assert a != b

    ka = (tmp_path / "A.fintrack" / KEYRING_FILENAME).read_bytes()
    kb = (tmp_path / "B.fintrack" / KEYRING_FILENAME).read_bytes()
    assert ka != kb


def test_the_kdf_parameters_this_suite_uses_are_not_the_real_ones() -> None:
    """Said out loud: these tests run with Argon2 turned down so they
    finish, and that is a property of the tests and not of the
    application."""
    from fintrack.storage.crypto import DEFAULT_MEMORY_COST, DEFAULT_PARALLELISM

    assert FAST.memory_cost < DEFAULT_MEMORY_COST
    assert isinstance(FAST, KdfParams)
    assert DEFAULT_PARALLELISM >= 1
