"""Tests for splits (work package S22).

The build plan asks for four: an exact-sum property test, a three-way
percentage split of 100.01, editing one part, and deleting a split
restoring the whole.

**The property test is the important one.** docs/DESIGN.md invariant 3 is
`sum(split.amount) == transaction.amount`, and it has to hold for every
amount and every division, not for the three that happened to get
written down. So the exact-sum test runs over a spread of awkward
amounts and every way of dividing them this module offers, and it
asserts the sum rather than the individual parts: the parts are allowed
to differ by an agora, and the total is not allowed to differ at all.

**This module's tests live here even though some of its behaviour is
already covered by the split dialog's.** `tests/ui/test_dialogs.py`
tests what a person meets; these test what the arithmetic promises,
without a window, and they are what a future caller - the import
pipeline, a bulk action, a report - can rely on.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from fintrack.core.models import Split, Transaction
from fintrack.core.money import Money
from fintrack.core.splits import (
    NOTHING_TO_DIVIDE,
    TOO_FEW,
    WHOLE,
    BalanceState,
    Part,
    SplitError,
    absorb_remainder,
    allocated,
    balance_of,
    edited,
    even_parts,
    from_splits,
    is_still_a_split,
    percentage_parts,
    preview_amounts,
    removed,
    signed_like,
    to_splits,
    validated,
)

M = Money.parse

AWKWARD = [
    "-100.01",
    "-0.03",
    "-0.01",
    "-212.40",
    "-9999.99",
    "100.01",
    "0.07",
    "-33.33",
    "-1.00",
]
"""Amounts chosen to be unkind to division: a penny, three pennies, a
prime number of agorot, and the same again positive."""


def parts_of(*amounts: str) -> list[Part]:
    return [Part(amount=M(amount), category_id=index) for index, amount in enumerate(amounts)]


# ---------------------------------------------------------------------------
# The invariant
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("amount", AWKWARD)
@pytest.mark.parametrize("ways", [2, 3, 4, 7])
def test_an_even_split_sums_back_exactly(amount: str, ways: int) -> None:
    """**docs/DESIGN.md invariant 3.** The parts may differ by an agora;
    the total may not differ at all."""
    total = M(amount)
    parts = even_parts(total, [None] * ways)
    assert len(parts) == ways
    assert allocated(parts) == total


@pytest.mark.parametrize("amount", AWKWARD)
@pytest.mark.parametrize(
    "percentages", [(50, 50), (33, 33, 34), (10, 20, 70), (1, 99), (25, 25, 25, 25)]
)
def test_a_percentage_split_sums_back_exactly(amount: str, percentages: tuple[int, ...]) -> None:
    total = M(amount)
    parts = percentage_parts(total, list(percentages), [None] * len(percentages))
    assert allocated(parts) == total


def test_three_ways_of_a_hundred_and_one_agorot() -> None:
    """**The build plan's named case.** 100.01 in three is not a round
    number of agorot, and the odd one has to land somewhere rather than
    being lost or invented."""
    total = M("-100.01")
    parts = even_parts(total, [1, 2, 3])
    amounts = [part.amount for part in parts]
    assert allocated(parts) == total
    assert sorted(str(amount.agorot) for amount in amounts) == ["-3333", "-3334", "-3334"]


def test_three_equal_percentages_cannot_be_written_and_even_parts_is_why() -> None:
    """33, 33, 34 is the closest whole percentages come to a third, and
    it is not a third. `even_parts` divides without going through
    percentages at all, which is the case it exists for."""
    with pytest.raises(SplitError, match="must total 100"):
        percentage_parts(M("-100.01"), [33, 33, 33], [None] * 3)
    assert allocated(even_parts(M("-100.01"), [None] * 3)) == M("-100.01")


@pytest.mark.parametrize("amount", AWKWARD)
def test_an_edit_and_a_rebalance_still_sum_back_exactly(amount: str) -> None:
    total = M(amount)
    parts = even_parts(total, [1, 2, 3])
    changed = edited(total, parts, 0, M("0.01"), into=2)
    assert allocated(changed) == total


@pytest.mark.parametrize("amount", AWKWARD)
def test_removing_a_part_into_another_still_sums_back_exactly(amount: str) -> None:
    total = M(amount)
    parts = even_parts(total, [1, 2, 3])
    assert allocated(removed(total, parts, 1, into=0)) == total


# ---------------------------------------------------------------------------
# Signs
# ---------------------------------------------------------------------------


def test_a_part_of_a_debit_is_a_debit() -> None:
    """Somebody typing 50 into a part of a purchase means fifty shekels
    of that purchase, not fifty shekels of income."""
    assert signed_like(M("-212.40"), M("50")) == M("-50")
    assert signed_like(M("-212.40"), M("-50")) == M("-50")


def test_a_part_of_a_credit_is_a_credit() -> None:
    assert signed_like(M("212.40"), M("50")) == M("50")
    assert signed_like(M("212.40"), M("-50")) == M("50")


def test_dividing_a_refund_keeps_every_part_positive() -> None:
    parts = even_parts(M("100.01"), [1, 2, 3])
    assert all(part.amount.is_positive for part in parts)


# ---------------------------------------------------------------------------
# Balance
# ---------------------------------------------------------------------------


def test_a_balanced_split_says_so() -> None:
    balance = balance_of(M("-100"), parts_of("-60", "-40"))
    assert balance.is_balanced
    assert balance.state is BalanceState.BALANCED
    assert balance.sentence() == "every agora is placed"


def test_an_unfinished_split_says_what_is_left() -> None:
    balance = balance_of(M("-100"), parts_of("-60"))
    assert balance.state is BalanceState.SHORT
    assert balance.remainder == M("-40")
    assert "40.00 still to place" in balance.sentence()


def test_an_overfull_split_is_measured_by_magnitude_not_by_sign() -> None:
    """A purchase and its parts are both negative, so "more than the
    transaction" is a larger magnitude and not a larger number."""
    balance = balance_of(M("-100"), parts_of("-60", "-80"))
    assert balance.state is BalanceState.OVER
    assert "more than the transaction" in balance.sentence()


# ---------------------------------------------------------------------------
# What cannot be saved
# ---------------------------------------------------------------------------


def test_an_unbalanced_split_cannot_be_saved() -> None:
    """**The build plan's acceptance criterion.**"""
    with pytest.raises(SplitError, match="do not come to the transaction"):
        validated(M("-100"), parts_of("-60", "-30"))


def test_a_transaction_of_nothing_cannot_be_divided() -> None:
    with pytest.raises(SplitError, match=NOTHING_TO_DIVIDE):
        validated(Money.zero(), parts_of("0", "0"))


def test_one_part_is_not_a_split() -> None:
    with pytest.raises(SplitError, match="at least two parts"):
        validated(M("-100"), parts_of("-100"))


def test_a_part_of_nothing_is_refused() -> None:
    with pytest.raises(SplitError, match="give it an amount"):
        validated(M("-100"), parts_of("-100", "0"))


def test_a_balanced_split_comes_back_as_a_tuple_of_parts() -> None:
    parts = validated(M("-100"), parts_of("-60", "-40"))
    assert isinstance(parts, tuple)
    assert allocated(parts) == M("-100")


def test_percentages_that_do_not_total_a_hundred_are_refused() -> None:
    with pytest.raises(SplitError, match=f"must total {WHOLE}"):
        percentage_parts(M("-100"), [50, 40], [None, None])


def test_dividing_into_no_parts_at_all_is_refused() -> None:
    with pytest.raises(SplitError, match=TOO_FEW):
        even_parts(M("-100"), [])


# ---------------------------------------------------------------------------
# Editing
# ---------------------------------------------------------------------------


def test_editing_a_part_changes_that_part_and_leaves_the_rest() -> None:
    """**The build plan's "editing one part".**"""
    parts = parts_of("-60", "-40")
    changed = edited(M("-100"), parts, 0, M("70"))
    assert [part.amount for part in changed] == [M("-70"), M("-40")]


def test_editing_a_part_carries_the_transaction_s_sign() -> None:
    changed = edited(M("-100"), parts_of("-60", "-40"), 0, M("70"))
    assert changed[0].amount == M("-70")


def test_editing_with_a_target_rebalances_the_remainder() -> None:
    """**"Editing a split rebalances the remainder".** The other part
    absorbs whatever the edit left unplaced, so the split is still
    balanced the moment the typing stops."""
    changed = edited(M("-100"), parts_of("-60", "-40"), 0, M("70"), into=1)
    assert [part.amount for part in changed] == [M("-70"), M("-30")]
    assert allocated(changed) == M("-100")


def test_editing_without_a_target_leaves_the_remainder_showing() -> None:
    """Which is what the dialog does: it shows what is still to place
    rather than silently moving somebody else's number."""
    changed = edited(M("-100"), parts_of("-60", "-40"), 0, M("70"))
    assert balance_of(M("-100"), changed).state is BalanceState.OVER


def test_a_part_cannot_absorb_its_own_remainder() -> None:
    with pytest.raises(SplitError, match="its own remainder"):
        edited(M("-100"), parts_of("-60", "-40"), 0, M("70"), into=0)


def test_editing_a_part_that_is_not_there() -> None:
    with pytest.raises(SplitError, match="no part 5 to edit"):
        edited(M("-100"), parts_of("-60", "-40"), 5, M("10"))


def test_the_remainder_can_be_given_to_any_part() -> None:
    parts = parts_of("-30", "-30")
    assert [part.amount for part in absorb_remainder(M("-100"), parts, 1)] == [
        M("-30"),
        M("-70"),
    ]


def test_giving_the_remainder_to_a_part_that_is_not_there() -> None:
    with pytest.raises(SplitError, match="no part 9"):
        absorb_remainder(M("-100"), parts_of("-60", "-40"), 9)


# ---------------------------------------------------------------------------
# Removing
# ---------------------------------------------------------------------------


def test_removing_a_part_leaves_the_rest() -> None:
    kept = removed(M("-100"), parts_of("-50", "-30", "-20"), 1)
    assert [part.amount for part in kept] == [M("-50"), M("-20")]


def test_removing_a_part_into_another_keeps_the_split_balanced() -> None:
    kept = removed(M("-100"), parts_of("-50", "-30", "-20"), 1, into=0)
    assert [part.amount for part in kept] == [M("-80"), M("-20")]
    assert allocated(kept) == M("-100")


def test_the_target_is_the_index_the_caller_is_looking_at() -> None:
    """`into=2` means the third row on screen, which is the second row
    once the one being removed has gone."""
    kept = removed(M("-100"), parts_of("-50", "-30", "-20"), 0, into=2)
    assert [part.amount for part in kept] == [M("-30"), M("-70")]


def test_a_part_cannot_be_given_to_itself() -> None:
    with pytest.raises(SplitError, match="given to itself"):
        removed(M("-100"), parts_of("-50", "-50"), 0, into=0)


def test_removing_a_part_that_is_not_there() -> None:
    with pytest.raises(SplitError, match="no part 9 to remove"):
        removed(M("-100"), parts_of("-50", "-50"), 9)


def test_giving_a_removed_part_to_somewhere_that_is_not_there() -> None:
    with pytest.raises(SplitError, match="no part 9 to give it to"):
        removed(M("-100"), parts_of("-50", "-50"), 0, into=9)


def test_deleting_a_split_restores_the_whole() -> None:
    """**The build plan's named case.** Removing parts until one is left
    leaves a transaction with a single category, which is what a
    transaction has anyway - so the answer is to clear the split, not to
    store a split of one."""
    parts = parts_of("-50", "-50")
    one_left = removed(M("-100"), parts, 1, into=0)
    assert [part.amount for part in one_left] == [M("-100")]
    assert not is_still_a_split(one_left)
    with pytest.raises(SplitError, match="at least two parts"):
        validated(M("-100"), one_left)


def test_two_parts_are_still_a_split() -> None:
    assert is_still_a_split(parts_of("-50", "-50"))


def test_nothing_at_all_is_not_a_split() -> None:
    assert not is_still_a_split([])


# ---------------------------------------------------------------------------
# Previews, for a dialog that is still being typed in
# ---------------------------------------------------------------------------


def test_a_preview_of_part_of_the_whole_is_the_amount_that_will_be_saved() -> None:
    """Not each row rounded on its own, or an agora would appear from
    nowhere between the preview and the save."""
    total = M("-100.01")
    preview = preview_amounts(total, [33, 33])
    assert preview is not None
    saved = percentage_parts(total, [33, 33, 34], [None] * 3)
    assert preview == [part.amount for part in saved[:2]]


def test_a_preview_of_more_than_everything_is_no_preview() -> None:
    assert preview_amounts(M("-100"), [60, 60]) is None


def test_a_preview_of_nothing_is_zero_rather_than_nothing() -> None:
    assert preview_amounts(M("-100"), [0, 0]) == [Money.zero(), Money.zero()]


def test_a_full_preview_is_the_whole_amount() -> None:
    preview = preview_amounts(M("-100.01"), [50, 50])
    assert preview is not None
    assert sum(preview, Money.zero()) == M("-100.01")


# ---------------------------------------------------------------------------
# To and from storage
# ---------------------------------------------------------------------------


def test_parts_become_splits_carrying_the_transaction() -> None:
    splits = to_splits(42, parts_of("-60", "-40"))
    assert [split.transaction_id for split in splits] == [42, 42]
    assert sum((split.amount for split in splits), Money.zero()) == M("-100")


def test_a_part_s_note_reaches_storage() -> None:
    """Somebody wrote it down for a reason, and it is the only part of a
    split that cannot be worked out again from the numbers."""
    parts = [Part(amount=M("-60"), category_id=7, note="hers"), Part(amount=M("-40"))]
    assert [split.note for split in to_splits(42, parts)] == ["hers", None]


def test_splits_can_be_read_back_as_parts() -> None:
    stored = [
        Split(amount=M("-60"), category_id=7, note="hers"),
        Split(amount=M("-40"), category_id=8),
    ]
    parts = from_splits(stored)
    assert [part.amount for part in parts] == [M("-60"), M("-40")]
    assert [part.category_id for part in parts] == [7, 8]
    assert parts[0].note == "hers"


def test_a_round_trip_through_storage_changes_nothing() -> None:
    parts = even_parts(M("-100.01"), [1, 2, 3])
    assert from_splits(to_splits(7, parts)) == [
        Part(amount=part.amount, category_id=part.category_id, note=part.note) for part in parts
    ]


def test_a_split_transaction_refuses_parts_that_do_not_add_up() -> None:
    """The model says the same thing the validator does, one layer down,
    so a caller that skipped the validator still cannot store a lie."""
    with pytest.raises(ValueError, match="same receipt"):
        Transaction(
            account_id=1,
            purchase_date=date(2026, 3, 1),
            charge_date=date(2026, 3, 1),
            amount=M("-100"),
            merchant_raw="SHOP",
            identity_hash="a" * 16,
            splits=(Split(amount=M("-60")), Split(amount=M("-30"))),
        )


# ---------------------------------------------------------------------------
# The percentages themselves
# ---------------------------------------------------------------------------


def test_percentages_are_whole_numbers_on_purpose() -> None:
    """A float multiplied by an amount is how money stops being exact.
    `Money.allocate_percentages` takes `Decimal`, and this module hands
    it whole numbers."""
    parts = percentage_parts(M("-100.01"), [33, 67], [None, None])
    assert allocated(parts) == M("-100.01")
    assert M("-100.01").allocate_percentages([Decimal(33), Decimal(67)]) == [
        part.amount for part in parts
    ]
