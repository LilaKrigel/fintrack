"""Dividing one transaction across several categories, losing nothing.

docs/DESIGN.md invariant 3: `sum(split.amount) == transaction.amount`,
always. Everything here exists to make that true by construction rather
than by checking afterwards - every division goes through `Money.split`,
which places the odd agora deterministically, so the parts sum back to
the parent exactly and no amount of editing can make them not.

**This module was written for S45 and lived in `ui/views/dialogs/` until
now.** The split dialog needed the arithmetic before `core` had anywhere
to put it, so it was written Qt-free, importing nothing but `core` and
the standard library, so that this package could lift it unchanged. It
has been moved with `git mv`, so its history is one file; what S22 added
is at the end - editing a part, removing one, and knowing when what is
left has stopped being a split.

Four decisions are worth reading before the code.

**A part of a debit is a debit.** The sign of a transaction is the sign of
every part of it, so a person who types `50` into a part of a purchase of
`-212.40` means fifty shekels of that purchase, not fifty shekels of
income. `signed_like` applies the parent's sign to whatever magnitude was
typed, which means `50` and `-50` are the same part and neither can break
invariant 3 in docs/DESIGN.md: `sum(split.amount) == transaction.amount`.

**Percentages are whole numbers.** `33.33` is a float, and a float that is
then multiplied by an amount is how money stops being exact. Whole
percentages go through `Money.split`, which places the odd agora
deterministically, and the case whole percentages cannot express - three
equal thirds - is what `even_parts` is for.

**Nothing here rounds.** Every division goes through `Money.split`, so the
parts always sum back to the parent exactly, and the editor's job is only
to refuse what does not balance.

**A split of one part is not a split.** Removing parts until one is left
leaves a transaction with a single category, which is what a transaction
has anyway - so `is_still_a_split` says when the answer is to clear the
split rather than to store it. The alternative is a row that reports
correctly and looks, for ever, as though somebody had meant something by
it.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from enum import StrEnum
from typing import Final

from fintrack.core.models import Split
from fintrack.core.money import Money

NOTHING_TO_DIVIDE: Final = "a transaction of nothing cannot be divided"
TOO_FEW: Final = "a split needs at least two parts - one part is just a category"
A_PART_OF_NOTHING: Final = "a part of nothing is not a part: give it an amount or remove it"

WHOLE: Final = 100
"""Percentages are whole and total this. See the module docstring."""


class SplitError(ValueError):
    """A split that cannot be saved, with a sentence saying why."""


class BalanceState(StrEnum):
    """Where a split stands. A word, so that nothing is said by colour alone."""

    BALANCED = "balanced"
    SHORT = "short"
    OVER = "over"


@dataclass(frozen=True, slots=True)
class Part:
    """One piece of a transaction, on its way to becoming a `Split`."""

    amount: Money
    category_id: int | None = None
    note: str | None = None


@dataclass(frozen=True, slots=True)
class Balance:
    """What the editor shows while somebody is still typing."""

    total: Money
    allocated: Money
    currency: str = "ILS"

    @property
    def remainder(self) -> Money:
        return self.total - self.allocated

    @property
    def is_balanced(self) -> bool:
        return self.remainder.is_zero

    @property
    def state(self) -> BalanceState:
        """Short or over, by magnitude rather than by sign.

        A purchase and its parts are both negative, so "more than the
        transaction" is a larger magnitude, not a larger number.
        """
        if self.is_balanced:
            return BalanceState.BALANCED
        return BalanceState.SHORT if abs(self.allocated) < abs(self.total) else BalanceState.OVER

    def sentence(self) -> str:
        """Plain language, per docs/DESIGN.md section 9.7."""
        left = abs(self.remainder).format(currency=self.currency)
        if self.state is BalanceState.BALANCED:
            return "every agora is placed"
        if self.state is BalanceState.SHORT:
            return f"{left} still to place"
        return f"{left} more than the transaction"


def signed_like(total: Money, typed: Money) -> Money:
    """The typed magnitude, carrying the transaction's own sign."""
    magnitude = abs(typed)
    return -magnitude if total.is_negative else magnitude


def allocated(parts: Sequence[Part]) -> Money:
    return sum((part.amount for part in parts), Money.zero())


def balance_of(total: Money, parts: Sequence[Part], *, currency: str = "ILS") -> Balance:
    return Balance(total, allocated(parts), currency)


def even_parts(total: Money, categories: Sequence[int | None]) -> list[Part]:
    """Equal parts that sum back exactly - including three ways of 100.01."""
    if not categories:
        raise SplitError(TOO_FEW)
    amounts = total.split_evenly(len(categories))
    return [
        Part(amount=amount, category_id=category)
        for amount, category in zip(amounts, categories, strict=True)
    ]


def percentage_parts(
    total: Money, percentages: Sequence[int], categories: Sequence[int | None]
) -> list[Part]:
    """Parts by whole percentage. They must total 100, and they sum back exactly."""
    given = sum(percentages)
    if given != WHOLE:
        raise SplitError(f"percentages must total {WHOLE}, these total {given}")
    amounts = total.allocate_percentages([Decimal(p) for p in percentages])
    return [
        Part(amount=amount, category_id=category)
        for amount, category in zip(amounts, categories, strict=True)
    ]


def preview_amounts(total: Money, percentages: Sequence[int]) -> list[Money] | None:
    """What each percentage is worth while the row is still being typed.

    `None` when the percentages come to more than the whole: there is no
    honest preview of a share of more than everything, and saying nothing
    beats showing a number that changes the moment it becomes valid.

    Below the whole, the unplaced remainder is carried as one more weight so
    that the previews are the same agorot the save would write, rather than
    each row rounded on its own and a missing agora appearing at the end.
    """
    given = sum(percentages)
    if given > WHOLE:
        return None
    # No special case for nothing placed yet: the unplaced remainder is
    # already carried as one more weight, so percentages of zero divide
    # into zeroes on their own. The early return that used to be here
    # returned the same list and no mutation could tell it apart.
    weights = [*percentages, WHOLE - given] if given < WHOLE else list(percentages)
    return total.split(weights)[: len(percentages)]


def absorb_remainder(total: Money, parts: Sequence[Part], index: int) -> list[Part]:
    """Give whatever is unplaced to one part - S22's "rebalances the remainder"."""
    if not 0 <= index < len(parts):
        raise SplitError(f"there is no part {index} to give the remainder to")
    left = balance_of(total, parts).remainder
    return [
        replace(part, amount=part.amount + left) if position == index else part
        for position, part in enumerate(parts)
    ]


def edited(
    total: Money,
    parts: Sequence[Part],
    index: int,
    amount: Money,
    *,
    into: int | None = None,
) -> list[Part]:
    """Change one part's amount, carrying the parent's sign.

    With `into`, whatever that makes unplaced is given to another part, so
    the split stays balanced as somebody types - which is what S22 means
    by "editing a split rebalances the remainder". Without it the caller
    gets an unbalanced set and is expected to show the remainder, which is
    what the split dialog does.
    """
    if not 0 <= index < len(parts):
        raise SplitError(f"there is no part {index} to edit")
    changed = [
        replace(part, amount=signed_like(total, amount)) if position == index else part
        for position, part in enumerate(parts)
    ]
    if into is None:
        return changed
    if into == index:
        raise SplitError("a part cannot absorb its own remainder")
    return absorb_remainder(total, changed, into)


def removed(
    total: Money, parts: Sequence[Part], index: int, *, into: int | None = None
) -> list[Part]:
    """Take a part out.

    With `into`, its amount goes to another part and the split stays
    balanced; without, what it held becomes unplaced. `into` is the index
    in the *original* list, because that is the one the caller is looking
    at.
    """
    if not 0 <= index < len(parts):
        raise SplitError(f"there is no part {index} to remove")
    if into == index:
        raise SplitError("a part cannot be given to itself")
    kept = [part for position, part in enumerate(parts) if position != index]
    if into is None:
        return kept
    moved = into - 1 if into > index else into
    if not 0 <= moved < len(kept):
        raise SplitError(f"there is no part {into} to give it to")
    return absorb_remainder(total, kept, moved)


def is_still_a_split(parts: Sequence[Part]) -> bool:
    """Whether what is left is worth storing as a split.

    One part is a category, not a split, and no parts is a transaction.
    A caller that gets `False` clears the split rather than saving it.
    """
    return len(parts) >= 2


def from_splits(splits: Sequence[Split]) -> list[Part]:
    """Read stored splits back into parts, to be edited again."""
    return [
        Part(amount=split.amount, category_id=split.category_id, note=split.note)
        for split in splits
    ]


def validated(total: Money, parts: Sequence[Part]) -> tuple[Part, ...]:
    """The parts, or a refusal in a sentence. Nothing unbalanced gets past here."""
    if total.is_zero:
        raise SplitError(NOTHING_TO_DIVIDE)
    if len(parts) < 2:
        raise SplitError(TOO_FEW)
    if any(part.amount.is_zero for part in parts):
        raise SplitError(A_PART_OF_NOTHING)
    balance = balance_of(total, parts)
    if not balance.is_balanced:
        raise SplitError(f"the parts do not come to the transaction: {balance.sentence()}")
    return tuple(parts)


def to_splits(transaction_id: int | None, parts: Sequence[Part]) -> list[Split]:
    return [
        Split(
            amount=part.amount,
            category_id=part.category_id,
            transaction_id=transaction_id,
            note=part.note,
        )
        for part in parts
    ]


__all__ = [
    "A_PART_OF_NOTHING",
    "NOTHING_TO_DIVIDE",
    "TOO_FEW",
    "WHOLE",
    "Balance",
    "BalanceState",
    "Part",
    "SplitError",
    "absorb_remainder",
    "allocated",
    "balance_of",
    "edited",
    "even_parts",
    "from_splits",
    "is_still_a_split",
    "percentage_parts",
    "preview_amounts",
    "removed",
    "signed_like",
    "to_splits",
    "validated",
]
