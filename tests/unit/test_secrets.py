"""Leaving a password on one computer, and the limits of that.

The interesting assertions here are the negative ones. A store that
remembers a password is easy to write and easy to test; what has to be
true is that the blob is bound to one database, that forgetting really
forgets, and that a blob which cannot be opened produces "ask for the
password" rather than an exception out of a window that is still being
built.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from fintrack.storage.secrets import (
    ENTROPY_LABEL,
    FOLDER_NAME,
    MemorySecrets,
    NoSecrets,
    SecretsError,
    WindowsSecrets,
    dpapi_is_available,
    entropy_for,
    name_for,
    store_in,
)

PASSWORD = "correct horse battery staple"
OTHER = "incorrect horse battery staple"

on_windows = pytest.mark.skipif(sys.platform != "win32", reason="DPAPI is Windows only")


# ---------------------------------------------------------------------------
# Naming and binding
# ---------------------------------------------------------------------------


def test_the_file_name_does_not_say_where_the_database_is(tmp_path: Path) -> None:
    """The folder sits outside everything the password protects. Named
    after the path, it would be a readable list of where somebody keeps
    their money."""
    path = tmp_path / "Household finances 2026.fintrack"
    name = name_for(path)
    assert "Household" not in name
    assert "fintrack" not in name.removesuffix(".bin")
    assert name.endswith(".bin")


def test_two_databases_get_two_names(tmp_path: Path) -> None:
    assert name_for(tmp_path / "A.fintrack") != name_for(tmp_path / "B.fintrack")


def test_the_same_database_gets_the_same_name_however_it_is_spelled(tmp_path: Path) -> None:
    """`recall` is handed whatever the session is holding, which may be
    a relative path or one with a different case on Windows."""
    path = tmp_path / "A.fintrack"
    assert name_for(path) == name_for(str(path))
    assert name_for(path) == name_for(tmp_path / "." / "A.fintrack")


def test_the_entropy_carries_the_path_and_a_version(tmp_path: Path) -> None:
    """The path is what binds a blob to one database. The version label
    is what stops a later scheme silently reading blobs written by this
    one - it would fail to unseal, and the user would be asked for their
    password, which is the right failure."""
    entropy = entropy_for(tmp_path / "A.fintrack")
    assert entropy.startswith(ENTROPY_LABEL)
    assert str((tmp_path / "A.fintrack").resolve()).encode("utf-8") in entropy
    assert entropy != entropy_for(tmp_path / "B.fintrack")


# ---------------------------------------------------------------------------
# The store that refuses
# ---------------------------------------------------------------------------


def test_a_machine_that_cannot_keep_a_secret_says_so(tmp_path: Path) -> None:
    """The checkbox is only offered when this is True, so a platform
    with no account-bound sealing shows no offer rather than one that
    quietly does nothing."""
    store = NoSecrets()
    assert store.is_available is False
    store.remember(tmp_path / "A.fintrack", PASSWORD)
    assert store.recall(tmp_path / "A.fintrack") is None
    assert store.remembers(tmp_path / "A.fintrack") is False


def test_no_folder_means_no_store(tmp_path: Path) -> None:
    """A machine with no writable application-data folder. Better a
    store that remembers nothing than one that writes a password
    somewhere nobody chose."""
    assert isinstance(store_in(None), NoSecrets)


# ---------------------------------------------------------------------------
# The store that is only a dictionary
# ---------------------------------------------------------------------------


def test_the_memory_store_keeps_one_password_per_database(tmp_path: Path) -> None:
    store = MemorySecrets()
    first, second = tmp_path / "A.fintrack", tmp_path / "B.fintrack"
    store.remember(first, PASSWORD)
    store.remember(second, OTHER)

    assert store.recall(first) == PASSWORD
    assert store.recall(second) == OTHER
    assert store.remembers(first)

    store.forget(first)
    assert store.recall(first) is None
    assert store.remembers(first) is False
    assert store.recall(second) == OTHER, "forgetting one must not forget the other"


def test_forgetting_what_was_never_remembered_is_quiet(tmp_path: Path) -> None:
    """The unlock screen forgets on every unlock where the box is
    unticked, which is most of them."""
    MemorySecrets().forget(tmp_path / "A.fintrack")


# ---------------------------------------------------------------------------
# Windows
# ---------------------------------------------------------------------------


@on_windows
def test_a_password_comes_back(tmp_path: Path) -> None:
    store = WindowsSecrets(tmp_path)
    path = tmp_path / "A.fintrack"
    store.remember(path, PASSWORD)
    assert store.recall(path) == PASSWORD


@on_windows
def test_the_sealed_blob_is_not_the_password(tmp_path: Path) -> None:
    """The control for the test above. A store that wrote the password
    out and read it back would pass every other test in this file."""
    store = WindowsSecrets(tmp_path)
    path = tmp_path / "A.fintrack"
    store.remember(path, PASSWORD)
    raw = (tmp_path / FOLDER_NAME / name_for(path)).read_bytes()
    assert PASSWORD.encode("utf-8") not in raw
    assert PASSWORD.encode("utf-16-le") not in raw


@on_windows
def test_a_blob_does_not_open_another_database(tmp_path: Path) -> None:
    """The path is in the entropy, so renaming a database or copying its
    blob beside another one gives nothing."""
    store = WindowsSecrets(tmp_path)
    mine, theirs = tmp_path / "Mine.fintrack", tmp_path / "Theirs.fintrack"
    store.remember(mine, PASSWORD)

    folder = tmp_path / FOLDER_NAME
    (folder / name_for(theirs)).write_bytes((folder / name_for(mine)).read_bytes())

    assert store.recall(mine) == PASSWORD
    assert store.recall(theirs) is None, "a blob must not open the database it was not sealed for"


@on_windows
def test_a_damaged_blob_asks_for_the_password_instead_of_raising(tmp_path: Path) -> None:
    """This runs while the window is being built. An exception here
    would come out of a half-constructed unlock screen; `None` is read
    as "nothing remembered", which is the honest answer and the one the
    screen already knows how to show."""
    store = WindowsSecrets(tmp_path)
    path = tmp_path / "A.fintrack"
    store.remember(path, PASSWORD)
    (tmp_path / FOLDER_NAME / name_for(path)).write_bytes(b"not a DPAPI blob")
    assert store.recall(path) is None


@on_windows
def test_forgetting_removes_the_file(tmp_path: Path) -> None:
    store = WindowsSecrets(tmp_path)
    path = tmp_path / "A.fintrack"
    store.remember(path, PASSWORD)
    store.forget(path)
    assert store.recall(path) is None
    assert list((tmp_path / FOLDER_NAME).glob("*.bin")) == []


@on_windows
def test_remembering_twice_replaces_rather_than_accumulates(tmp_path: Path) -> None:
    """Somebody changes their password and ticks the box again."""
    store = WindowsSecrets(tmp_path)
    path = tmp_path / "A.fintrack"
    store.remember(path, PASSWORD)
    store.remember(path, OTHER)
    assert store.recall(path) == OTHER
    assert len(list((tmp_path / FOLDER_NAME).glob("*"))) == 1, "no half-written leftovers"


@on_windows
def test_nothing_is_written_until_something_is_remembered(tmp_path: Path) -> None:
    """Building the store must not create a folder on a machine whose
    owner never asked for any of this."""
    WindowsSecrets(tmp_path)
    assert not (tmp_path / FOLDER_NAME).exists()


@on_windows
def test_this_machine_can_seal(tmp_path: Path) -> None:
    """The control for every skip in this file: if DPAPI were
    unavailable here, the tests above would pass by not running."""
    assert dpapi_is_available()
    assert isinstance(store_in(tmp_path), WindowsSecrets)


@on_windows
def test_unsealing_rubbish_is_an_error_not_a_crash(tmp_path: Path) -> None:
    with pytest.raises(SecretsError):
        WindowsSecrets._unseal(b"nonsense", entropy_for(tmp_path / "A.fintrack"))
