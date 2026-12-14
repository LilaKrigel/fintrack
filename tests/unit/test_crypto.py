"""Tests for fintrack.storage.crypto (work package S05).

Most tests use deliberately cheap KDF parameters. Argon2id at its real cost
takes about a second per call by design, and these tests call it dozens of
times; the cost parameters are what `test_calibration` covers, and every other
behaviour is independent of them.
"""

from __future__ import annotations

import base64
import json
import secrets
import time

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from fintrack.storage.crypto import (
    KEY_BYTES,
    NONCE_BYTES,
    RECOVERY_KEY_BYTES,
    SALT_BYTES,
    CryptoError,
    InvalidRecoveryKeyError,
    KdfParams,
    Keyring,
    SealError,
    WrongPassphraseError,
    calibrate_kdf,
    derive_key,
    generate_recovery_key,
    parse_recovery_key,
    seal,
    unseal,
)

FAST = KdfParams(time_cost=1, memory_cost=8, parallelism=1)
"""Cheap on purpose - see the module docstring."""

PASSPHRASE = "a passphrase with spaces, punctuation & שלום"


@pytest.fixture
def salt() -> bytes:
    return secrets.token_bytes(SALT_BYTES)


# ---------------------------------------------------------------------------
# Key derivation
# ---------------------------------------------------------------------------


def test_derivation_is_deterministic(salt: bytes) -> None:
    assert derive_key(PASSPHRASE, salt, FAST) == derive_key(PASSPHRASE, salt, FAST)


def test_derived_key_is_the_right_length(salt: bytes) -> None:
    assert len(derive_key(PASSPHRASE, salt, FAST)) == KEY_BYTES


def test_different_salts_give_different_keys() -> None:
    a = derive_key(PASSPHRASE, secrets.token_bytes(SALT_BYTES), FAST)
    b = derive_key(PASSPHRASE, secrets.token_bytes(SALT_BYTES), FAST)
    assert a != b


def test_different_passphrases_give_different_keys(salt: bytes) -> None:
    assert derive_key("one", salt, FAST) != derive_key("two", salt, FAST)


def test_different_cost_gives_a_different_key(salt: bytes) -> None:
    """Raising the cost must change the key, or the stored parameters would be
    decorative and an old database would open under new, stronger settings."""
    stronger = KdfParams(time_cost=2, memory_cost=8, parallelism=1)
    assert derive_key(PASSPHRASE, salt, FAST) != derive_key(PASSPHRASE, salt, stronger)


def test_salt_of_the_wrong_length_is_refused() -> None:
    with pytest.raises(ValueError, match="salt must be"):
        derive_key(PASSPHRASE, b"too short", FAST)


@pytest.mark.parametrize(
    ("time_cost", "memory_cost", "parallelism"),
    [(0, 8, 1), (1, 4, 1), (1, 8, 0)],
)
def test_nonsense_parameters_are_refused(
    time_cost: int, memory_cost: int, parallelism: int
) -> None:
    with pytest.raises(ValueError):
        KdfParams(time_cost=time_cost, memory_cost=memory_cost, parallelism=parallelism)


def test_kdf_params_round_trip() -> None:
    params = KdfParams(time_cost=7, memory_cost=1024, parallelism=2)
    assert KdfParams.from_dict(params.to_dict()) == params


@pytest.mark.slow
def test_calibration_hits_its_target() -> None:
    """The cost must be measured on the machine, not assumed."""
    target = 0.15
    params, elapsed = calibrate_kdf(target, memory_cost=8192, parallelism=1)

    assert params.time_cost >= 1
    assert 0.3 * target <= elapsed <= 4 * target, (
        f"calibration aimed at {target}s but landed at {elapsed:.3f}s"
    )

    start = time.perf_counter()
    derive_key(PASSPHRASE, secrets.token_bytes(SALT_BYTES), params)
    actual = time.perf_counter() - start
    assert 0.2 * target <= actual <= 6 * target


def test_calibration_refuses_a_nonsense_target() -> None:
    with pytest.raises(ValueError, match="must be positive"):
        calibrate_kdf(0)


# ---------------------------------------------------------------------------
# Sealing
# ---------------------------------------------------------------------------


def test_seal_round_trip() -> None:
    key = secrets.token_bytes(KEY_BYTES)
    plaintext = b"-312500 agorot at SUPER-PHARM"
    assert unseal(key, seal(key, plaintext)) == plaintext


@given(plaintext=st.binary(max_size=4096))
@settings(max_examples=50, deadline=None)
def test_seal_round_trips_arbitrary_bytes(plaintext: bytes) -> None:
    key = secrets.token_bytes(KEY_BYTES)
    assert unseal(key, seal(key, plaintext)) == plaintext


def test_sealing_the_same_thing_twice_gives_different_output() -> None:
    """A fresh nonce each time, so identical plaintexts are not recognisable."""
    key = secrets.token_bytes(KEY_BYTES)
    assert seal(key, b"same") != seal(key, b"same")


def test_wrong_key_does_not_open() -> None:
    blob = seal(secrets.token_bytes(KEY_BYTES), b"secret")
    with pytest.raises(SealError):
        unseal(secrets.token_bytes(KEY_BYTES), blob)


def test_every_single_bit_flip_is_detected() -> None:
    """Not a sample: every byte of a short blob, one bit each."""
    key = secrets.token_bytes(KEY_BYTES)
    blob = seal(key, b"a short message")
    for index in range(len(blob)):
        damaged = bytearray(blob)
        damaged[index] ^= 0x01
        with pytest.raises(SealError):
            unseal(key, bytes(damaged))


def test_truncation_is_detected() -> None:
    key = secrets.token_bytes(KEY_BYTES)
    blob = seal(key, b"a message long enough to truncate")
    for cut in (0, 1, NONCE_BYTES, NONCE_BYTES + 1, len(blob) - 1):
        with pytest.raises(SealError):
            unseal(key, blob[:cut])


def test_extra_trailing_bytes_are_detected() -> None:
    key = secrets.token_bytes(KEY_BYTES)
    with pytest.raises(SealError):
        unseal(key, seal(key, b"message") + b"\x00")


def test_aad_must_match() -> None:
    key = secrets.token_bytes(KEY_BYTES)
    blob = seal(key, b"message", aad=b"context-a")
    assert unseal(key, blob, aad=b"context-a") == b"message"
    with pytest.raises(SealError):
        unseal(key, blob, aad=b"context-b")


@pytest.mark.parametrize("length", [0, 1, KEY_BYTES - 1, KEY_BYTES + 1])
def test_keys_of_the_wrong_length_are_refused(length: int) -> None:
    with pytest.raises(ValueError, match="key must be"):
        seal(secrets.token_bytes(length), b"x")
    with pytest.raises(ValueError, match="key must be"):
        unseal(secrets.token_bytes(length), b"x" * 40)


# ---------------------------------------------------------------------------
# Recovery keys
# ---------------------------------------------------------------------------


def test_recovery_key_round_trip() -> None:
    text = generate_recovery_key()
    assert len(parse_recovery_key(text)) == RECOVERY_KEY_BYTES


def test_recovery_keys_are_unique() -> None:
    assert len({generate_recovery_key() for _ in range(200)}) == 200


def test_recovery_key_is_written_in_readable_groups() -> None:
    text = generate_recovery_key()
    groups = text.split("-")
    assert len(groups) == 8
    assert all(len(g) == 4 for g in groups)
    assert not set(text) & set("0189"), "ambiguous characters must not appear"


@pytest.mark.parametrize("transform", [str.lower, str.upper, lambda s: s.replace("-", "")])
def test_recovery_key_parsing_forgives_formatting(transform: object) -> None:
    """Someone reading a key off paper should not have to match the layout."""
    text = generate_recovery_key()
    assert parse_recovery_key(transform(text)) == parse_recovery_key(text)  # type: ignore[operator]


def test_recovery_key_parsing_forgives_spaces() -> None:
    text = generate_recovery_key()
    assert parse_recovery_key(text.replace("-", " ")) == parse_recovery_key(text)


@pytest.mark.parametrize("bad", ["", "   ", "ABCD-EFGH", "A" * 100, "ABCD-EF0H-IJKL-MNOP"])
def test_malformed_recovery_keys_are_refused(bad: str) -> None:
    with pytest.raises(InvalidRecoveryKeyError):
        parse_recovery_key(bad)


# ---------------------------------------------------------------------------
# The keyring
# ---------------------------------------------------------------------------


def test_create_and_unlock() -> None:
    keyring, data_key, recovery = Keyring.create(PASSPHRASE, params=FAST)
    assert len(data_key) == KEY_BYTES
    assert recovery is not None
    assert keyring.unlock(PASSPHRASE) == data_key


def test_wrong_passphrase_is_refused() -> None:
    keyring, _, _ = Keyring.create(PASSPHRASE, params=FAST)
    with pytest.raises(WrongPassphraseError):
        keyring.unlock(PASSPHRASE + "!")


def test_recovery_key_opens_the_same_data_key() -> None:
    keyring, data_key, recovery = Keyring.create(PASSPHRASE, params=FAST)
    assert recovery is not None
    assert keyring.unlock_with_recovery_key(recovery) == data_key


def test_wrong_recovery_key_is_refused() -> None:
    keyring, _, _ = Keyring.create(PASSPHRASE, params=FAST)
    with pytest.raises(WrongPassphraseError):
        keyring.unlock_with_recovery_key(generate_recovery_key())


def test_a_keyring_can_be_created_without_a_recovery_key() -> None:
    keyring, data_key, recovery = Keyring.create(PASSPHRASE, params=FAST, with_recovery_key=False)
    assert recovery is None
    assert not keyring.has_recovery_key
    assert keyring.unlock(PASSPHRASE) == data_key
    with pytest.raises(WrongPassphraseError, match="no recovery key"):
        keyring.unlock_with_recovery_key(generate_recovery_key())


def test_empty_passphrase_is_refused() -> None:
    with pytest.raises(ValueError, match="must not be empty"):
        Keyring.create("", params=FAST)


def test_two_keyrings_never_share_a_data_key() -> None:
    _, first, _ = Keyring.create(PASSPHRASE, params=FAST)
    _, second, _ = Keyring.create(PASSPHRASE, params=FAST)
    assert first != second


def test_a_wrapped_key_cannot_be_moved_between_slots() -> None:
    """The authenticated data binds each wrapper to its slot.

    Without it, someone who knew the passphrase could copy the
    passphrase-wrapped blob into the recovery slot and unlock the database
    with a key the owner never wrote down.
    """
    keyring, _, _ = Keyring.create(PASSPHRASE, params=FAST)
    swapped = Keyring(
        kdf_params=keyring.kdf_params,
        passphrase_salt=keyring.passphrase_salt,
        passphrase_wrapped=keyring.passphrase_wrapped,
        recovery_salt=keyring.passphrase_salt,
        recovery_wrapped=keyring.passphrase_wrapped,
    )
    with pytest.raises(WrongPassphraseError):
        swapped.unlock_with_recovery_key(generate_recovery_key())


# -- changing the passphrase ------------------------------------------------


def test_changing_the_passphrase_keeps_the_data_key() -> None:
    """The whole point of the envelope: the database is never rewritten."""
    keyring, data_key, _ = Keyring.create(PASSPHRASE, params=FAST)
    changed = keyring.change_passphrase(PASSPHRASE, "a new passphrase")
    assert changed.unlock("a new passphrase") == data_key


def test_the_old_passphrase_stops_working() -> None:
    keyring, _, _ = Keyring.create(PASSPHRASE, params=FAST)
    changed = keyring.change_passphrase(PASSPHRASE, "a new passphrase")
    with pytest.raises(WrongPassphraseError):
        changed.unlock(PASSPHRASE)


def test_the_recovery_key_survives_a_passphrase_change() -> None:
    """An old backup, sealed with the data key, must still open afterwards."""
    keyring, data_key, recovery = Keyring.create(PASSPHRASE, params=FAST)
    assert recovery is not None
    changed = keyring.change_passphrase(PASSPHRASE, "a new passphrase")
    assert changed.unlock_with_recovery_key(recovery) == data_key


def test_changing_the_passphrase_needs_the_old_one() -> None:
    keyring, _, _ = Keyring.create(PASSPHRASE, params=FAST)
    with pytest.raises(WrongPassphraseError):
        keyring.change_passphrase("not the passphrase", "a new passphrase")


def test_changing_the_passphrase_can_raise_the_cost() -> None:
    keyring, data_key, _ = Keyring.create(PASSPHRASE, params=FAST)
    stronger = KdfParams(time_cost=2, memory_cost=16, parallelism=1)
    changed = keyring.change_passphrase(PASSPHRASE, "new", params=stronger)
    assert changed.kdf_params == stronger
    assert changed.unlock("new") == data_key


def test_replacing_the_recovery_key_invalidates_the_old_one() -> None:
    keyring, data_key, old = Keyring.create(PASSPHRASE, params=FAST)
    assert old is not None
    replaced, new = keyring.with_new_recovery_key(PASSPHRASE)
    assert replaced.unlock_with_recovery_key(new) == data_key
    with pytest.raises(WrongPassphraseError):
        replaced.unlock_with_recovery_key(old)


# -- serialisation ----------------------------------------------------------


def test_keyring_json_round_trip() -> None:
    keyring, data_key, recovery = Keyring.create(PASSPHRASE, params=FAST)
    assert recovery is not None
    restored = Keyring.from_json(keyring.to_json())
    assert restored == keyring
    assert restored.unlock(PASSPHRASE) == data_key
    assert restored.unlock_with_recovery_key(recovery) == data_key


def test_keyring_json_round_trip_without_recovery() -> None:
    keyring, data_key, _ = Keyring.create(PASSPHRASE, params=FAST, with_recovery_key=False)
    restored = Keyring.from_json(keyring.to_json())
    assert not restored.has_recovery_key
    assert restored.unlock(PASSPHRASE) == data_key


def test_the_serialised_keyring_holds_no_usable_secret() -> None:
    """It is stored unencrypted beside the database, so it must be inert."""
    keyring, data_key, recovery = Keyring.create(PASSPHRASE, params=FAST)
    assert recovery is not None
    blob = keyring.to_json()

    assert data_key not in blob
    assert base64.b64encode(data_key) not in blob
    assert PASSPHRASE.encode() not in blob
    assert recovery.encode() not in blob
    assert parse_recovery_key(recovery) not in blob


def test_a_damaged_keyring_is_refused() -> None:
    for blob in (b"", b"not json", b"{}", b'{"version": 1}'):
        with pytest.raises(CryptoError):
            Keyring.from_json(blob)


def test_a_keyring_from_a_future_version_is_refused() -> None:
    keyring, _, _ = Keyring.create(PASSPHRASE, params=FAST)
    payload = json.loads(keyring.to_json())
    payload["version"] = 99
    with pytest.raises(CryptoError, match="not supported"):
        Keyring.from_json(json.dumps(payload).encode())


def test_tampering_with_the_wrapped_key_is_detected() -> None:
    keyring, _, _ = Keyring.create(PASSPHRASE, params=FAST)
    payload = json.loads(keyring.to_json())
    wrapped = bytearray(base64.b64decode(payload["passphrase_wrapped"]))
    wrapped[-1] ^= 0x01
    payload["passphrase_wrapped"] = base64.b64encode(bytes(wrapped)).decode()

    with pytest.raises(WrongPassphraseError):
        Keyring.from_json(json.dumps(payload).encode()).unlock(PASSPHRASE)
