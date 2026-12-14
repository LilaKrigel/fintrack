"""The fingerprint that decides whether two rows are the same transaction.

This is the hinge of the whole import story. Get it too loose and two genuine
₪14 coffees bought on the same day collapse into one, and the user's spending
is understated by a number they will never find. Get it too tight and
re-importing an overlapping statement duplicates half of it, and their
spending is overstated instead. Neither failure announces itself.

The hash is deliberately **not** the whole answer. It identifies rows that
*look* identical; deciding how many of them are real is a separate step
(`assign_occurrence_indexes`, work package S14), because the only thing that
distinguishes two real coffees from one re-imported coffee is how many times
the row appeared in the file versus how many are already stored.

What goes into the hash:

* the account, so the same charge on two cards stays two rows;
* the purchase date, not the charge date - a card's charge date is derived
  from the billing day, and a later statement that states it directly must
  not produce a different hash for a row already stored;
* the exact signed amount in agorot;
* the merchant text, normalised only for things that vary cosmetically
  between exports.

What stays out: anything the user can edit. A category, a note or a corrected
merchant name must never change a row's identity, or editing a transaction
would make the next import think it is new.
"""

from __future__ import annotations

import hashlib
import unicodedata
from collections.abc import Sequence
from datetime import date
from typing import Final

from fintrack.core.money import Money

_SEPARATOR: Final = "\x1f"
"""The ASCII unit separator, between fields. A plain join on a printable
character would let `account "12", merchant "x"` collide with
`account "1", merchant "2x"`; this cannot appear in a normalised field."""

_BIDI_MARKS: Final = "‎‏‪‫‬‭‮⁦⁧⁨⁩"

HASH_VERSION: Final = 1
"""Bump when the recipe below changes. Every stored hash would need
recomputing, so this is a migration, not a tweak."""


def normalise_merchant_key(text: str) -> str:
    """Reduce merchant text to what is stable between two exports of one row.

    Only cosmetic variation is removed: Unicode form, the invisible
    direction marks Hebrew exports are full of, non-breaking spaces, runs of
    whitespace, and letter case.

    Digits are deliberately **kept**. `SHELL 442` and `SHELL 517` are
    different petrol stations, and folding them together here would make two
    separate purchases look like one row imported twice. Grouping merchants
    for display is a different problem with a different answer (work package
    S19) and it does not touch identity.
    """
    cleaned = unicodedata.normalize("NFKC", text)
    cleaned = cleaned.translate({ord(ch): None for ch in _BIDI_MARKS})
    cleaned = "".join(" " if ch.isspace() or ch < " " else ch for ch in cleaned)
    return " ".join(cleaned.split()).casefold()


def identity_hash(
    *,
    purchase_date: date,
    amount: Money,
    merchant_raw: str,
    account_ref: str,
) -> str:
    """A stable SHA-256 over the fields that make a transaction itself.

    Stable means: the same row read from the same file next year, on another
    machine, through another reader, produces the same string.

        >>> from datetime import date
        >>> from fintrack.core.money import Money
        >>> a = identity_hash(purchase_date=date(2026, 11, 20),
        ...                   amount=Money.parse("-14.00"),
        ...                   merchant_raw="  CAFE  LANDVER ",
        ...                   account_ref="visa-1234")
        >>> b = identity_hash(purchase_date=date(2026, 11, 20),
        ...                   amount=Money.parse("-14.00"),
        ...                   merchant_raw="cafe landver",
        ...                   account_ref="visa-1234")
        >>> a == b
        True
    """
    if not isinstance(amount, Money):
        raise TypeError(f"amount must be Money, not {type(amount).__name__}")
    if not isinstance(purchase_date, date):
        raise TypeError(f"purchase_date must be a date, not {type(purchase_date).__name__}")

    fields = (
        str(HASH_VERSION),
        normalise_merchant_key(account_ref),
        purchase_date.isoformat(),
        str(amount.agorot),
        normalise_merchant_key(merchant_raw),
    )
    return hashlib.sha256(_SEPARATOR.join(fields).encode("utf-8")).hexdigest()


def assign_occurrence_indexes(hashes: Sequence[str]) -> list[int]:
    """Within one file, the 1st, 2nd and 3rd identical row get 0, 1 and 2.

    This is the other half of deduplication, and it is what distinguishes two
    real coffees from one coffee imported twice. Two rows that hash alike
    inside a single file are two separate purchases: a statement does not list
    the same charge twice. Two rows that hash alike across *different* files
    may well be one charge seen twice, and deciding that needs the store
    (`ingest/dedup.py`).

    Order is file order, and it matters: the index is what makes the row
    unique in the database, so reading the same file twice has to produce the
    same indexes in the same places.

        >>> assign_occurrence_indexes(["a", "b", "a", "a"])
        [0, 0, 1, 2]

    Takes hashes rather than rows so that `core` stays free of the ingest
    types. The account is already inside the hash, so rows from two accounts
    never collide here.
    """
    seen: dict[str, int] = {}
    indexes: list[int] = []
    for value in hashes:
        index = seen.get(value, 0)
        indexes.append(index)
        seen[value] = index + 1
    return indexes
