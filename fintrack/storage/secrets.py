"""Remembering a password on one computer, for the person who asks.

Everything else in this package exists so that a stolen laptop is a
stolen brick. This module is the one place that trades some of that
away, on purpose, because the alternative people actually choose is
worse: a password short enough to retype twice a day, or the same one
they use everywhere, or a note beside the keyboard.

**What it protects and what it does not.** The password is sealed by
Windows DPAPI against the logged-in Windows account, so the sealed blob
is useless on another machine, to another Windows user, and in a backup
copied anywhere else. It is not useless to somebody sitting at an
unlocked session of *this* account - to them it is the password. That is
the whole of the trade, and the interface says it in those words rather
than offering "remember me" and letting people assume.

**It is bound to one database.** The path is mixed into the entropy, so
a blob remembered for one file cannot open another, and moving or
renaming a database makes its remembered password stop working rather
than quietly follow it somewhere.

**The password, not the key.** Sealing the derived key would be faster
to open - no Argon2 on startup - and would mean a file that unwraps
straight to the data. Sealing the password instead keeps exactly one
thing able to open the database, so changing the password still changes
what opens it, and forgetting the blob leaves nothing behind that works.

**Not in the settings file.** That file holds the window geometry and
the path of the last database, and its own docstring promises nothing
derived from the password goes near it. This is derived from the
password, so it lives in its own file under the application's data
folder, one per database.
"""

from __future__ import annotations

import ctypes
import hashlib
import sys
from ctypes import wintypes
from pathlib import Path
from typing import Final, Protocol

ENTROPY_LABEL: Final = b"fintrack.remembered.password.v1"
"""Mixed into the DPAPI entropy with the database path.

Versioned so that a later change of scheme cannot silently read blobs
written by this one; it would fail to unseal, and the user would be
asked for their password, which is the right failure.
"""

FOLDER_NAME: Final = "remembered"
SUFFIX: Final = ".bin"

CRYPTPROTECT_UI_FORBIDDEN: Final = 0x01
"""Never prompt. This runs while a window is being built, and a DPAPI
dialog appearing from under the unlock screen would be a prompt nobody
could explain."""


class SecretsError(Exception):
    """A password that could not be sealed or unsealed as asked."""


def name_for(path: Path | str) -> str:
    """The file a database's remembered password lives in.

    A hash rather than the path itself: the folder would otherwise be a
    readable list of where somebody keeps their money, sitting outside
    everything the password protects.
    """
    digest = hashlib.sha256(str(Path(path).resolve()).encode("utf-8")).hexdigest()
    return f"{digest[:32]}{SUFFIX}"


def entropy_for(path: Path | str) -> bytes:
    """What binds a sealed blob to one database."""
    return ENTROPY_LABEL + str(Path(path).resolve()).encode("utf-8")


class SecretStore(Protocol):
    """Somewhere a password can be left for next time."""

    @property
    def is_available(self) -> bool:
        """Whether this machine can keep a secret at all.

        Asked before the offer is made: a checkbox that cannot work is
        worse than no checkbox.
        """
        ...

    def remember(self, path: Path | str, password: str) -> None: ...

    def recall(self, path: Path | str) -> str | None: ...

    def forget(self, path: Path | str) -> None: ...

    def remembers(self, path: Path | str) -> bool: ...


class NoSecrets:
    """Remembers nothing, anywhere. The default, and the whole of the
    implementation on a platform with no account-bound sealing."""

    @property
    def is_available(self) -> bool:
        return False

    def remember(self, path: Path | str, password: str) -> None:
        return None

    def recall(self, path: Path | str) -> str | None:
        return None

    def forget(self, path: Path | str) -> None:
        return None

    def remembers(self, path: Path | str) -> bool:
        return False


class MemorySecrets:
    """A store that lasts as long as the process.

    For tests, and for the one honest use in the application: nowhere.
    It is here rather than in the test file so that what the tests check
    is a thing the package ships, with the same method names the real
    one has.
    """

    def __init__(self) -> None:
        self._held: dict[str, str] = {}

    @property
    def is_available(self) -> bool:
        return True

    def remember(self, path: Path | str, password: str) -> None:
        self._held[name_for(path)] = password

    def recall(self, path: Path | str) -> str | None:
        return self._held.get(name_for(path))

    def forget(self, path: Path | str) -> None:
        self._held.pop(name_for(path), None)

    def remembers(self, path: Path | str) -> bool:
        return name_for(path) in self._held


# ---------------------------------------------------------------------------
# Windows
# ---------------------------------------------------------------------------


class _Blob(ctypes.Structure):
    _fields_ = (("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char)))


def _to_blob(raw: bytes) -> _Blob:
    buffer = ctypes.create_string_buffer(raw, len(raw))
    return _Blob(len(raw), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))


def _from_blob(blob: _Blob) -> bytes:
    return ctypes.string_at(blob.pbData, blob.cbData)


def dpapi_is_available() -> bool:
    """Whether this process can call DPAPI."""
    if sys.platform != "win32":
        return False
    try:
        ctypes.windll.crypt32  # noqa: B018 - the attribute access is the test
    except (AttributeError, OSError):  # pragma: no cover - not reachable on Windows
        return False
    return True


class WindowsSecrets:
    """Passwords sealed by DPAPI to the logged-in Windows account."""

    def __init__(self, folder: Path) -> None:
        self._folder = Path(folder) / FOLDER_NAME

    @property
    def folder(self) -> Path:
        return self._folder

    @property
    def is_available(self) -> bool:
        return dpapi_is_available()

    def _file(self, path: Path | str) -> Path:
        return self._folder / name_for(path)

    def remember(self, path: Path | str, password: str) -> None:
        sealed = self._seal(password.encode("utf-8"), entropy_for(path))
        self._folder.mkdir(parents=True, exist_ok=True)
        # Written whole and moved into place: a half-written blob would
        # fail to unseal on the next start, and the user would be asked
        # for a password they had been told they would not be asked for.
        temporary = self._file(path).with_suffix(".part")
        temporary.write_bytes(sealed)
        temporary.replace(self._file(path))

    def recall(self, path: Path | str) -> str | None:
        file = self._file(path)
        if not file.exists():
            return None
        try:
            return self._unseal(file.read_bytes(), entropy_for(path)).decode("utf-8")
        except (SecretsError, OSError, UnicodeDecodeError):
            # A blob written by another Windows account, or on another
            # machine, or by an older scheme. Asking for the password is
            # the right answer to every one of them, and telling the
            # three apart would say more than the user needs.
            return None

    def forget(self, path: Path | str) -> None:
        self._file(path).unlink(missing_ok=True)

    def remembers(self, path: Path | str) -> bool:
        return self._file(path).exists()

    # -- DPAPI -------------------------------------------------------------

    @staticmethod
    def _seal(raw: bytes, entropy: bytes) -> bytes:
        out = _Blob()
        ok = ctypes.windll.crypt32.CryptProtectData(
            ctypes.byref(_to_blob(raw)),
            None,
            ctypes.byref(_to_blob(entropy)),
            None,
            None,
            CRYPTPROTECT_UI_FORBIDDEN,
            ctypes.byref(out),
        )
        if not ok:  # pragma: no cover - DPAPI failing on a live account
            raise SecretsError("Windows would not seal the password")
        try:
            return _from_blob(out)
        finally:
            ctypes.windll.kernel32.LocalFree(out.pbData)

    @staticmethod
    def _unseal(sealed: bytes, entropy: bytes) -> bytes:
        out = _Blob()
        ok = ctypes.windll.crypt32.CryptUnprotectData(
            ctypes.byref(_to_blob(sealed)),
            None,
            ctypes.byref(_to_blob(entropy)),
            None,
            None,
            CRYPTPROTECT_UI_FORBIDDEN,
            ctypes.byref(out),
        )
        if not ok:
            raise SecretsError("Windows would not unseal the password")
        try:
            return _from_blob(out)
        finally:
            ctypes.windll.kernel32.LocalFree(out.pbData)


def store_in(folder: Path | None) -> SecretStore:
    """The store this machine can offer, or one that offers nothing.

    A single place that decides, so that no screen has to ask what
    platform it is on.
    """
    if folder is None or not dpapi_is_available():
        return NoSecrets()
    return WindowsSecrets(folder)


__all__ = [
    "CRYPTPROTECT_UI_FORBIDDEN",
    "ENTROPY_LABEL",
    "FOLDER_NAME",
    "SUFFIX",
    "MemorySecrets",
    "NoSecrets",
    "SecretStore",
    "SecretsError",
    "WindowsSecrets",
    "dpapi_is_available",
    "entropy_for",
    "name_for",
    "store_in",
]
