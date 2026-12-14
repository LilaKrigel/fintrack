"""Key derivation, key wrapping and authenticated encryption.

## How the keys fit together

The database is encrypted with a random 32-byte **data key** that the user
never sees. That data key is then *wrapped* (encrypted) twice, once with a key
derived from the passphrase and once with a key derived from a recovery key::

    passphrase ──Argon2id──> KEK ──┐
                                   ├──> wraps the same random data key
    recovery key ──HKDF──> KEK ────┘                 │
                                                     v
                                          SQLCipher uses the data key

This envelope arrangement buys three things that deriving the database key
straight from the passphrase cannot:

* **Changing the passphrase is instant.** Only the wrapper is replaced; the
  data key is unchanged, so the database is not rewritten.
* **A recovery key is possible at all.** Two independent wrappers open the same
  data key, so losing one does not lose the data.
* **Old backups keep working.** A backup is sealed with the data key, so it
  stays readable after a passphrase change.

The wrapped keys, the salt and the KDF parameters together are a `Keyring`,
which serialises to JSON. Where that JSON is stored is S06's decision, not
this module's - nothing here touches the filesystem.

## Why Argon2id for one and HKDF for the other

A passphrase is low-entropy and guessable, so it must be *stretched*: Argon2id
makes each guess cost time and memory. A recovery key is 160 random bits, which
is not guessable at any price, so stretching it would only make recovery slow
for no security gain. HKDF is the right tool there.

## What this module does not promise

Python cannot reliably erase a key from memory: `bytes` are immutable, the
garbage collector moves objects, and the interpreter may keep copies. Keys here
are therefore protected against an attacker who gets the *files*, not against
one who can read the *process*. README.md states the same limit rather than
implying otherwise.
"""

from __future__ import annotations

import base64
import json
import secrets
import time
from dataclasses import asdict, dataclass
from typing import Any, Final

from argon2.low_level import Type, hash_secret_raw
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

KEY_BYTES: Final = 32
"""AES-256 and SQLCipher both want 256 bits."""

SALT_BYTES: Final = 16
NONCE_BYTES: Final = 12
RECOVERY_KEY_BYTES: Final = 20
"""160 bits: far beyond brute force, and 32 base32 characters to write down."""

KEYRING_VERSION: Final = 1

DEFAULT_MEMORY_COST: Final = 262144  # KiB, i.e. 256 MiB
DEFAULT_PARALLELISM: Final = 4
MIN_TIME_COST: Final = 2
MAX_TIME_COST: Final = 64

# Authenticated-data tags. They bind each wrapped key to the slot it belongs
# in, so a passphrase-wrapped blob cannot be moved into the recovery slot to
# turn a known passphrase into a working recovery key.
_AAD_PASSPHRASE: Final = b"fintrack:keyring:passphrase:v1"
_AAD_RECOVERY: Final = b"fintrack:keyring:recovery:v1"

_RECOVERY_ALPHABET: Final = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"
"""RFC 4648 base32. It has no 0, 1, 8 or 9, so there is nothing to confuse
with O, I, B or g when the key is written on paper."""


class CryptoError(Exception):
    """Base class for every failure in this module."""


class SealError(CryptoError):
    """A sealed blob would not open: wrong key, tampering, or truncation.

    Deliberately does not say which. Telling an attacker whether the key was
    wrong or the data was damaged is free information.
    """


class WrongPassphraseError(CryptoError):
    """The passphrase or recovery key did not unwrap the data key."""


class InvalidRecoveryKeyError(CryptoError):
    """The recovery key is not well-formed - wrong length or stray characters."""


# ---------------------------------------------------------------------------
# Key derivation
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class KdfParams:
    """Argon2id cost parameters.

    Stored alongside the wrapped keys so that a database created on a slow
    machine still opens on a fast one, and so the cost can be raised later
    without breaking existing databases.
    """

    time_cost: int
    memory_cost: int = DEFAULT_MEMORY_COST
    parallelism: int = DEFAULT_PARALLELISM

    def __post_init__(self) -> None:
        if self.time_cost < 1:
            raise ValueError("time_cost must be at least 1")
        if self.memory_cost < 8:
            raise ValueError("memory_cost is in KiB and must be at least 8")
        if self.parallelism < 1:
            raise ValueError("parallelism must be at least 1")

    def to_dict(self) -> dict[str, int]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> KdfParams:
        return cls(
            time_cost=int(data["time_cost"]),
            memory_cost=int(data["memory_cost"]),
            parallelism=int(data["parallelism"]),
        )


def derive_key(passphrase: str, salt: bytes, params: KdfParams) -> bytes:
    """Stretch a passphrase into a 32-byte key with Argon2id."""
    if len(salt) != SALT_BYTES:
        raise ValueError(f"salt must be {SALT_BYTES} bytes, got {len(salt)}")
    return hash_secret_raw(
        secret=passphrase.encode("utf-8"),
        salt=salt,
        time_cost=params.time_cost,
        memory_cost=params.memory_cost,
        parallelism=params.parallelism,
        hash_len=KEY_BYTES,
        type=Type.ID,
    )


def calibrate_kdf(
    target_seconds: float = 1.0,
    *,
    memory_cost: int = DEFAULT_MEMORY_COST,
    parallelism: int = DEFAULT_PARALLELISM,
) -> tuple[KdfParams, float]:
    """Find Argon2id parameters costing about `target_seconds` on *this* machine.

    Cost must be measured, never assumed. A fixed `time_cost` that takes a
    second on a modest laptop takes a fraction of that on a fast workstation -
    and the attacker is running the fast one. Measured on one development
    machine, `time_cost=3` took 0.20 s while `time_cost=24` took 1.19 s.

    Returns the chosen parameters and how long they actually took.
    """
    if target_seconds <= 0:
        raise ValueError("target_seconds must be positive")

    salt = secrets.token_bytes(SALT_BYTES)
    probe = "calibration probe, not a real passphrase"

    def measure(time_cost: int) -> float:
        params = KdfParams(time_cost, memory_cost, parallelism)
        start = time.perf_counter()
        derive_key(probe, salt, params)
        return time.perf_counter() - start

    # Argon2's running time is close to linear in time_cost, so one measurement
    # gives a good estimate and a second confirms it.
    baseline = max(measure(1), 1e-6)
    estimate = round(target_seconds / baseline)
    time_cost = max(MIN_TIME_COST, min(MAX_TIME_COST, estimate))

    elapsed = measure(time_cost)
    if elapsed < target_seconds * 0.75 and time_cost < MAX_TIME_COST:
        time_cost = min(
            MAX_TIME_COST, max(time_cost + 1, round(time_cost * target_seconds / elapsed))
        )
        elapsed = measure(time_cost)

    return KdfParams(time_cost, memory_cost, parallelism), elapsed


# ---------------------------------------------------------------------------
# Authenticated encryption
# ---------------------------------------------------------------------------


def seal(key: bytes, plaintext: bytes, *, aad: bytes = b"") -> bytes:
    """Encrypt and authenticate. Returns nonce || ciphertext || tag.

    AES-GCM, so any change to the output - a flipped bit, a truncation, a
    swapped blob - makes `unseal` raise instead of returning wrong plaintext.
    """
    if len(key) != KEY_BYTES:
        raise ValueError(f"key must be {KEY_BYTES} bytes, got {len(key)}")
    nonce = secrets.token_bytes(NONCE_BYTES)
    return nonce + AESGCM(key).encrypt(nonce, plaintext, aad)


def unseal(key: bytes, blob: bytes, *, aad: bytes = b"") -> bytes:
    """Reverse of `seal`. Raises `SealError` if anything is wrong."""
    if len(key) != KEY_BYTES:
        raise ValueError(f"key must be {KEY_BYTES} bytes, got {len(key)}")
    if len(blob) <= NONCE_BYTES:
        raise SealError("sealed data is too short")
    nonce, ciphertext = blob[:NONCE_BYTES], blob[NONCE_BYTES:]
    try:
        return AESGCM(key).decrypt(nonce, ciphertext, aad)
    except InvalidTag as exc:
        raise SealError("sealed data could not be opened") from exc


# ---------------------------------------------------------------------------
# Recovery keys
# ---------------------------------------------------------------------------


def generate_recovery_key() -> str:
    """A fresh recovery key, grouped for writing on paper.

    Example shape: ``A3K9-7F2M-QRTD-5XB4-HJ6N-PW2S-CZ4V-M7KG``
    """
    return _format_recovery_key(secrets.token_bytes(RECOVERY_KEY_BYTES))


def _format_recovery_key(raw: bytes) -> str:
    text = base64.b32encode(raw).decode("ascii").rstrip("=")
    return "-".join(text[i : i + 4] for i in range(0, len(text), 4))


def parse_recovery_key(text: str) -> bytes:
    """Accept a recovery key however the user typed it.

    Case, spaces and dashes are all ignored, because someone reading a key off
    a piece of paper should not have to reproduce the formatting.
    """
    cleaned = "".join(ch for ch in text.upper() if ch not in {"-", " ", "\t", "\n"})
    if not cleaned:
        raise InvalidRecoveryKeyError("recovery key is empty")
    if any(ch not in _RECOVERY_ALPHABET for ch in cleaned):
        raise InvalidRecoveryKeyError("recovery key contains characters that are not part of a key")

    padding = "=" * (-len(cleaned) % 8)
    try:
        # binascii.Error, which b32decode raises, is a subclass of ValueError.
        raw = base64.b32decode(cleaned + padding)
    except ValueError as exc:
        raise InvalidRecoveryKeyError("recovery key is not a valid key") from exc
    if len(raw) != RECOVERY_KEY_BYTES:
        raise InvalidRecoveryKeyError(
            f"recovery key should be {RECOVERY_KEY_BYTES * 8} bits, got {len(raw) * 8}"
        )
    return raw


def _recovery_kek(raw: bytes, salt: bytes) -> bytes:
    """Derive a wrapping key from an already-random recovery key.

    HKDF, not Argon2id: there is nothing to stretch in 160 random bits, and
    making recovery slow would protect nothing.
    """
    return HKDF(
        algorithm=hashes.SHA256(),
        length=KEY_BYTES,
        salt=salt,
        info=b"fintrack recovery key v1",
    ).derive(raw)


# ---------------------------------------------------------------------------
# The keyring
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Keyring:
    """Everything needed to unlock the data key, and nothing secret on its own.

    Safe to store unencrypted next to the database: without the passphrase or
    the recovery key it is two opaque blobs.
    """

    kdf_params: KdfParams
    passphrase_salt: bytes
    passphrase_wrapped: bytes
    recovery_salt: bytes | None = None
    recovery_wrapped: bytes | None = None
    version: int = KEYRING_VERSION

    @property
    def has_recovery_key(self) -> bool:
        return self.recovery_wrapped is not None

    # -- creation ----------------------------------------------------------

    @classmethod
    def create(
        cls,
        passphrase: str,
        *,
        params: KdfParams,
        with_recovery_key: bool = True,
    ) -> tuple[Keyring, bytes, str | None]:
        """Make a new keyring around a fresh random data key.

        Returns the keyring, the data key (hand it to SQLCipher) and the
        recovery key as text - the only time it is ever available, because only
        its wrapped form is kept.
        """
        if not passphrase:
            raise ValueError("passphrase must not be empty")

        data_key = secrets.token_bytes(KEY_BYTES)
        passphrase_salt = secrets.token_bytes(SALT_BYTES)
        passphrase_wrapped = seal(
            derive_key(passphrase, passphrase_salt, params), data_key, aad=_AAD_PASSPHRASE
        )

        recovery_salt: bytes | None = None
        recovery_wrapped: bytes | None = None
        recovery_text: str | None = None
        if with_recovery_key:
            recovery_text = generate_recovery_key()
            recovery_salt = secrets.token_bytes(SALT_BYTES)
            recovery_wrapped = seal(
                _recovery_kek(parse_recovery_key(recovery_text), recovery_salt),
                data_key,
                aad=_AAD_RECOVERY,
            )

        keyring = cls(
            kdf_params=params,
            passphrase_salt=passphrase_salt,
            passphrase_wrapped=passphrase_wrapped,
            recovery_salt=recovery_salt,
            recovery_wrapped=recovery_wrapped,
        )
        return keyring, data_key, recovery_text

    # -- unlocking ---------------------------------------------------------

    def unlock(self, passphrase: str) -> bytes:
        """Recover the data key from the passphrase."""
        kek = derive_key(passphrase, self.passphrase_salt, self.kdf_params)
        try:
            return unseal(kek, self.passphrase_wrapped, aad=_AAD_PASSPHRASE)
        except SealError as exc:
            raise WrongPassphraseError("that passphrase does not open this database") from exc

    def unlock_with_recovery_key(self, recovery_key: str) -> bytes:
        """Recover the data key from the written-down recovery key."""
        if self.recovery_wrapped is None or self.recovery_salt is None:
            raise WrongPassphraseError("this database has no recovery key")
        kek = _recovery_kek(parse_recovery_key(recovery_key), self.recovery_salt)
        try:
            return unseal(kek, self.recovery_wrapped, aad=_AAD_RECOVERY)
        except SealError as exc:
            raise WrongPassphraseError("that recovery key does not open this database") from exc

    # -- changing the passphrase -------------------------------------------

    def change_passphrase(
        self, old_passphrase: str, new_passphrase: str, *, params: KdfParams | None = None
    ) -> Keyring:
        """Re-wrap the same data key under a new passphrase.

        The database itself is untouched, so this is instant however large it
        is, and any existing backup still opens.
        """
        if not new_passphrase:
            raise ValueError("passphrase must not be empty")
        data_key = self.unlock(old_passphrase)
        chosen = params or self.kdf_params
        salt = secrets.token_bytes(SALT_BYTES)
        return Keyring(
            kdf_params=chosen,
            passphrase_salt=salt,
            passphrase_wrapped=seal(
                derive_key(new_passphrase, salt, chosen), data_key, aad=_AAD_PASSPHRASE
            ),
            recovery_salt=self.recovery_salt,
            recovery_wrapped=self.recovery_wrapped,
        )

    def with_new_recovery_key(self, passphrase: str) -> tuple[Keyring, str]:
        """Replace the recovery key, invalidating the old one."""
        data_key = self.unlock(passphrase)
        recovery_text = generate_recovery_key()
        salt = secrets.token_bytes(SALT_BYTES)
        wrapped = seal(
            _recovery_kek(parse_recovery_key(recovery_text), salt), data_key, aad=_AAD_RECOVERY
        )
        return (
            Keyring(
                kdf_params=self.kdf_params,
                passphrase_salt=self.passphrase_salt,
                passphrase_wrapped=self.passphrase_wrapped,
                recovery_salt=salt,
                recovery_wrapped=wrapped,
            ),
            recovery_text,
        )

    # -- serialisation -----------------------------------------------------

    def to_json(self) -> bytes:
        def b64(raw: bytes | None) -> str | None:
            return None if raw is None else base64.b64encode(raw).decode("ascii")

        payload: dict[str, Any] = {
            "version": self.version,
            "kdf": {"algorithm": "argon2id", **self.kdf_params.to_dict()},
            "passphrase_salt": b64(self.passphrase_salt),
            "passphrase_wrapped": b64(self.passphrase_wrapped),
            "recovery_salt": b64(self.recovery_salt),
            "recovery_wrapped": b64(self.recovery_wrapped),
        }
        return json.dumps(payload, indent=2, sort_keys=True).encode("utf-8")

    @classmethod
    def from_json(cls, data: bytes) -> Keyring:
        try:
            payload = json.loads(data.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise CryptoError("keyring is not readable") from exc

        version = int(payload.get("version", 0))
        if version != KEYRING_VERSION:
            raise CryptoError(
                f"keyring version {version} is not supported by this build "
                f"(expected {KEYRING_VERSION})"
            )

        def unb64(value: str | None) -> bytes | None:
            return None if value is None else base64.b64decode(value)

        try:
            passphrase_salt = unb64(payload["passphrase_salt"])
            passphrase_wrapped = unb64(payload["passphrase_wrapped"])
            kdf_params = KdfParams.from_dict(payload["kdf"])
        except (KeyError, TypeError, ValueError) as exc:
            raise CryptoError("keyring is missing required fields") from exc

        if passphrase_salt is None or passphrase_wrapped is None:
            raise CryptoError("keyring is missing required fields")

        return cls(
            kdf_params=kdf_params,
            passphrase_salt=passphrase_salt,
            passphrase_wrapped=passphrase_wrapped,
            recovery_salt=unb64(payload.get("recovery_salt")),
            recovery_wrapped=unb64(payload.get("recovery_wrapped")),
            version=version,
        )
