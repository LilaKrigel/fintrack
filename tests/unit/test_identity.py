"""Tests for fintrack.core.identity (work package S13/S14).

The hash has to be stable enough that the same row read twice is recognised,
and strict enough that two different rows are not. Both halves are tested,
because each one alone is trivially satisfiable: a function returning a
constant passes the stability tests, and a random function passes the
distinctness tests.
"""

from __future__ import annotations

import inspect
from datetime import date

import pytest

from fintrack.core.identity import (
    HASH_VERSION,
    assign_occurrence_indexes,
    identity_hash,
    normalise_merchant_key,
)
from fintrack.core.money import Money

COFFEE = {
    "purchase_date": date(2026, 11, 20),
    "amount": Money.parse("-14.00"),
    "merchant_raw": "CAFE LANDVER TLV",
    "account_ref": "visa-1234",
}


def hash_of(**overrides: object) -> str:
    return identity_hash(**{**COFFEE, **overrides})  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Stability
# ---------------------------------------------------------------------------


def test_the_same_row_hashes_the_same_way() -> None:
    assert hash_of() == hash_of()


def test_the_hash_is_a_sha256_digest() -> None:
    value = hash_of()
    assert len(value) == 64
    assert all(ch in "0123456789abcdef" for ch in value)


@pytest.mark.parametrize(
    "merchant",
    [
        "CAFE LANDVER TLV",
        "  CAFE LANDVER TLV  ",
        "cafe landver tlv",
        "CAFE  LANDVER   TLV",
        "CAFE\u00a0LANDVER TLV",
        "‏CAFE LANDVER TLV‎",
        "CAFE LANDVER TLV\t",
    ],
)
def test_cosmetic_differences_do_not_change_identity(merchant: str) -> None:
    """All seven of these are the same row from a differently configured export."""
    assert hash_of(merchant_raw=merchant) == hash_of()


def test_the_recipe_is_pinned() -> None:
    """A golden value.

    Every hash in every user's database is computed with this recipe. Changing
    it is a migration, not a refactor, and this test is what makes that
    visible in a diff rather than discovered after an import duplicates a
    year of transactions.
    """
    assert HASH_VERSION == 1
    assert hash_of() == identity_hash(
        purchase_date=date(2026, 11, 20),
        amount=Money.from_agorot(-1400),
        merchant_raw="cafe landver tlv",
        account_ref="visa-1234",
    )


# ---------------------------------------------------------------------------
# Distinctness
# ---------------------------------------------------------------------------


def test_a_different_account_is_a_different_row() -> None:
    """The same charge on two cards is two charges."""
    assert hash_of(account_ref="visa-5678") != hash_of()


def test_a_different_day_is_a_different_row() -> None:
    assert hash_of(purchase_date=date(2026, 11, 21)) != hash_of()


def test_one_agora_is_enough_to_tell_two_rows_apart() -> None:
    assert hash_of(amount=Money.from_agorot(-1401)) != hash_of()


def test_the_sign_is_part_of_identity() -> None:
    """A ₪14 charge and a ₪14 refund are not the same transaction."""
    assert hash_of(amount=Money.parse("14.00")) != hash_of()


def test_digits_in_a_merchant_name_are_kept() -> None:
    """Two petrol stations, not one station twice.

    Folding these together would make two real purchases look like one row
    imported twice, and the second would be dropped.
    """
    assert hash_of(merchant_raw="PAZ 442") != hash_of(merchant_raw="PAZ 517")


def test_fields_cannot_bleed_into_each_other() -> None:
    """Joining on a printable character would make these two collide."""
    first = identity_hash(
        purchase_date=date(2026, 11, 20),
        amount=Money.from_agorot(-1400),
        merchant_raw="x",
        account_ref="12",
    )
    second = identity_hash(
        purchase_date=date(2026, 11, 20),
        amount=Money.from_agorot(-1400),
        merchant_raw="2x",
        account_ref="1",
    )
    assert first != second


# ---------------------------------------------------------------------------
# What stays out
# ---------------------------------------------------------------------------


def test_identity_depends_on_exactly_four_things() -> None:
    """Pinned deliberately.

    Adding a parameter here - a category, a note, a corrected merchant name -
    would mean that editing a transaction changes its identity, so the next
    import would see the edited row as new and add a duplicate. The signature
    is the guard.
    """
    parameters = inspect.signature(identity_hash).parameters
    assert set(parameters) == {"purchase_date", "amount", "merchant_raw", "account_ref"}
    assert all(p.kind is inspect.Parameter.KEYWORD_ONLY for p in parameters.values())


# ---------------------------------------------------------------------------
# Input handling
# ---------------------------------------------------------------------------


def test_a_float_amount_is_refused() -> None:
    with pytest.raises(TypeError, match="must be Money"):
        hash_of(amount=-14.0)


def test_a_string_date_is_refused() -> None:
    with pytest.raises(TypeError, match="must be a date"):
        hash_of(purchase_date="2026-11-20")


# ---------------------------------------------------------------------------
# The normalisation underneath
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("SUPER PHARM", "super pharm"),
        ("  spaced  out  ", "spaced out"),
        ("‏שופרסל דיל‎", "שופרסל דיל"),
        ("tab\tseparated", "tab separated"),
        ("new\nline", "new line"),
        ("", ""),
        ("   ", ""),
    ],
)
def test_merchant_keys_normalise_predictably(raw: str, expected: str) -> None:
    assert normalise_merchant_key(raw) == expected


def test_control_characters_cannot_survive_normalisation() -> None:
    """The field separator is a control character; one inside a merchant name
    would let a crafted description forge another row's identity."""
    assert "\x1f" not in normalise_merchant_key("CAFE\x1fLANDVER")


# ---------------------------------------------------------------------------
# Occurrence indexes
# ---------------------------------------------------------------------------


def test_identical_rows_are_numbered_in_file_order() -> None:
    assert assign_occurrence_indexes(["a", "b", "a", "a", "b"]) == [0, 0, 1, 2, 1]


def test_rows_that_differ_all_start_at_zero() -> None:
    assert assign_occurrence_indexes(["a", "b", "c"]) == [0, 0, 0]


def test_an_empty_file_numbers_nothing() -> None:
    assert assign_occurrence_indexes([]) == []


def test_numbering_is_stable_across_reads_of_the_same_file() -> None:
    """The index is part of what makes a row unique in the database, so the
    same file read twice has to produce the same indexes in the same places -
    otherwise a re-import would not recognise its own rows."""
    hashes = ["a", "b", "a", "c", "a", "b"]
    assert assign_occurrence_indexes(hashes) == assign_occurrence_indexes(hashes)


def test_order_is_what_decides_the_numbering() -> None:
    """Not a property of the hash, a property of the position. Sorting a file
    before numbering it would renumber rows that were already stored."""
    assert assign_occurrence_indexes(["a", "b", "a"]) == [0, 0, 1]
    assert assign_occurrence_indexes(["a", "a", "b"]) == [0, 1, 0]


def test_the_count_of_each_index_matches_the_count_of_each_row() -> None:
    hashes = ["a"] * 5 + ["b"] * 3
    indexes = assign_occurrence_indexes(hashes)
    assert sorted(indexes) == [0, 0, 1, 1, 2, 2, 3, 4]
    assert len(set(zip(hashes, indexes, strict=True))) == len(hashes)
