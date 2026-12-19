"""Tests for transfer matching (work package S24).

The build plan asks for five: the simple case, a month boundary, two
identical same-day transfers, a transfer with a fee, and a check that
expense totals are unaffected.

**The acceptance criterion is a negative one** - "a matched transfer
changes no total in any report" - so the test for it adds the month up
before and after matching and asserts the two agree, rather than
asserting that some particular row acquired some particular field.

**Cross-matching is the failure this module exists to prevent**, and it
is tested by building the situation where a greedy matcher gets it
wrong: two debits of the same amount on the same day, going to two
different accounts. Any matcher that pairs them by walking the list
will pair at least one of them with the wrong partner and be none the
wiser. The assertion is that nothing is confirmed, and that both pairs
land in `ambiguous` together.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta

import pytest

from fintrack.core.models import Account, AccountKind, Transaction
from fintrack.core.money import Money
from fintrack.core.transfers import (
    AMBIGUOUS,
    AUTO_CONFIRM,
    EXACT,
    SAME_DAY,
    WINDOW_DAYS,
    WORDING,
    Candidate,
    Matching,
    TransferError,
    could_pair,
    fee_between,
    fee_is_plausible,
    find_candidates,
    gap_between,
    index_accounts,
    interchangeable,
    is_transfer,
    linked,
    match,
    mentions_transfer,
    owner_of,
    score,
    without_transfers,
)

M = Money.parse

CURRENT = 1
SAVINGS = 2
CHILD = 3
SPOUSE = 4
ME = 10
THEM = 11

_COUNTER = {"n": 0}


def an_account(
    account_id: int, *, profile: int | None = ME, kind: AccountKind = AccountKind.CHECKING
) -> Account:
    return Account(
        name=f"account {account_id}",
        kind=kind,
        opening_date=date(2026, 1, 1),
        id=account_id,
        profile_id=profile,
    )


def the_accounts() -> list[Account]:
    """Three of mine and one of somebody else's."""
    return [
        an_account(CURRENT),
        an_account(SAVINGS),
        an_account(CHILD),
        an_account(SPOUSE, profile=THEM),
    ]


def a_row(
    amount: str,
    *,
    account: int = CURRENT,
    on: date = date(2026, 3, 10),
    text: str = "SHOP",
    note: str | None = None,
    row_id: int | None = None,
    transfer: int | None = None,
) -> Transaction:
    _COUNTER["n"] += 1
    return Transaction(
        account_id=account,
        purchase_date=on,
        charge_date=on,
        amount=M(amount),
        merchant_raw=text,
        identity_hash=f"h{_COUNTER['n']}".ljust(16, "0"),
        id=row_id if row_id is not None else _COUNTER["n"],
        note=note,
        transfer_id=transfer,
    )


def a_transfer(
    amount: str = "5000",
    *,
    out_of: int = CURRENT,
    into: int = SAVINGS,
    on: date = date(2026, 3, 10),
    arriving: date | None = None,
    received: str | None = None,
    text: str = "SHOP",
) -> list[Transaction]:
    """The two rows a transfer shows up as."""
    return [
        a_row(f"-{amount}", account=out_of, on=on, text=text),
        a_row(received or amount, account=into, on=arriving or on, text=text),
    ]


def only(candidates: list[Candidate]) -> Candidate:
    assert len(candidates) == 1, f"expected one candidate, got {len(candidates)}"
    return candidates[0]


# ---------------------------------------------------------------------------
# The hard requirements
# ---------------------------------------------------------------------------


def test_the_simple_case_is_matched_and_confident() -> None:
    rows = a_transfer()
    result = match(rows, the_accounts())

    assert len(result.confirmed) == 1
    assert not result.review
    assert not result.ambiguous

    pair = result.confirmed[0]
    assert pair.out_txn is rows[0]
    assert pair.in_txn is rows[1]
    assert pair.confidence == 100
    assert pair.amount == M("5000")
    assert not pair.has_fee
    assert EXACT in pair.reasons
    assert SAME_DAY in pair.reasons


def test_a_pair_within_one_account_is_not_a_transfer() -> None:
    rows = [
        a_row("-5000", account=CURRENT),
        a_row("5000", account=CURRENT),
    ]
    assert find_candidates(rows, the_accounts()) == []


def test_a_pair_across_two_owners_is_not_a_transfer() -> None:
    """Paying a spouse is a payment, not a movement between my pockets."""
    rows = [
        a_row("-5000", account=CURRENT),
        a_row("5000", account=SPOUSE),
    ]
    assert find_candidates(rows, the_accounts()) == []


def test_unassigned_accounts_count_as_one_owner() -> None:
    """Before anybody fills in the profiles screen, every account is mine."""
    accounts = [an_account(CURRENT, profile=None), an_account(SAVINGS, profile=None)]
    assert len(match(a_transfer(), accounts).confirmed) == 1


def test_a_transaction_on_an_unknown_account_is_an_error() -> None:
    with pytest.raises(TransferError, match="unknown account"):
        owner_of(index_accounts(the_accounts()), 99)


def test_two_debits_are_not_a_pair() -> None:
    rows = [a_row("-5000", account=CURRENT), a_row("-5000", account=SAVINGS)]
    assert find_candidates(rows, the_accounts()) == []


def test_a_row_already_linked_is_left_alone() -> None:
    rows = [
        a_row("-5000", account=CURRENT, transfer=7),
        a_row("5000", account=SAVINGS),
    ]
    assert find_candidates(rows, the_accounts()) == []


@pytest.mark.parametrize("gap", [0, 1, 2, 3, WINDOW_DAYS])
def test_pairs_inside_the_window_are_candidates(gap: int) -> None:
    rows = a_transfer(on=date(2026, 3, 10), arriving=date(2026, 3, 10) + timedelta(days=gap))
    assert only(find_candidates(rows, the_accounts())).gap_days == gap


def test_a_pair_outside_the_window_is_not_a_candidate() -> None:
    rows = a_transfer(
        on=date(2026, 3, 10), arriving=date(2026, 3, 10) + timedelta(days=WINDOW_DAYS + 1)
    )
    assert find_candidates(rows, the_accounts()) == []


def test_the_window_is_measured_on_the_charge_date() -> None:
    """A card row is bought in November and debited in December.

    The purchase dates here are five weeks apart and the charge dates
    are the same day, which is the whole point: a transfer is a cash
    movement, so the date that matters is the one the balance moved on.
    """
    out_txn = Transaction(
        account_id=CURRENT,
        purchase_date=date(2026, 2, 3),
        charge_date=date(2026, 3, 10),
        amount=M("-5000"),
        merchant_raw="MOVE",
        identity_hash="purchase000000000",
    )
    in_txn = a_row("5000", account=SAVINGS, on=date(2026, 3, 10))
    assert gap_between(out_txn, in_txn) == 0
    assert only(find_candidates([out_txn, in_txn], the_accounts())).confidence == 100


def test_the_money_may_arrive_before_it_leaves() -> None:
    """Banks post the two sides in whatever order they please."""
    rows = a_transfer(on=date(2026, 3, 10), arriving=date(2026, 3, 9))
    assert only(find_candidates(rows, the_accounts())).gap_days == 1


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("gap", "expected"),
    [(0, 100), (1, 96), (2, 92), (3, 88), (4, 84)],
)
def test_distance_in_time_costs_confidence(gap: int, expected: int) -> None:
    pair = score(
        a_row("-5000", account=CURRENT, on=date(2026, 3, 10)),
        a_row("5000", account=SAVINGS, on=date(2026, 3, 10) + timedelta(days=gap)),
    )
    assert pair.confidence == expected
    assert pair.is_confident is (expected >= AUTO_CONFIRM)


def test_three_days_apart_is_offered_but_not_confirmed() -> None:
    """The boundary the threshold draws, asserted at the point it moves."""
    rows = a_transfer(on=date(2026, 3, 10), arriving=date(2026, 3, 13))
    result = match(rows, the_accounts())
    assert not result.confirmed
    assert len(result.review) == 1
    assert result.review[0].confidence == 88


def test_transfer_wording_is_a_nudge_not_a_verdict() -> None:
    plain = score(
        a_row("-5000", account=CURRENT, on=date(2026, 3, 10)),
        a_row("5000", account=SAVINGS, on=date(2026, 3, 13)),
    )
    worded = score(
        a_row("-5000", account=CURRENT, on=date(2026, 3, 10), text="העברה לחשבון"),
        a_row("5000", account=SAVINGS, on=date(2026, 3, 13)),
    )
    assert worded.confidence == plain.confidence + 3
    assert WORDING in worded.reasons
    assert WORDING not in plain.reasons


def test_wording_cannot_push_a_pair_past_certainty() -> None:
    pair = score(
        a_row("-5000", account=CURRENT, text="TRANSFER TO SAVINGS"),
        a_row("5000", account=SAVINGS),
    )
    assert pair.confidence == 100


def test_wording_is_read_from_the_note_as_well() -> None:
    assert mentions_transfer(a_row("-10", note="own account top-up"))
    assert not mentions_transfer(a_row("-10", text="SUPERMARKET", note="milk"))


def test_the_reasons_say_what_was_decided() -> None:
    pair = score(
        a_row("-5000", account=CURRENT, on=date(2026, 3, 10)),
        a_row("5000", account=SAVINGS, on=date(2026, 3, 11)),
    )
    assert pair.reasons == (EXACT, "1 day apart")


# ---------------------------------------------------------------------------
# A fee
# ---------------------------------------------------------------------------


def test_a_fee_makes_a_candidate_not_a_match() -> None:
    """₪500 out, ₪493 in. Probably a fee; possibly two real events."""
    rows = a_transfer("500", received="493")
    result = match(rows, the_accounts())

    assert not result.confirmed
    assert len(result.review) == 1
    pair = result.review[0]
    assert pair.has_fee
    assert pair.fee == M("7")
    assert pair.confidence == 75
    assert any("fee" in reason for reason in pair.reasons)


def test_a_fee_can_never_be_confirmed_however_good_the_rest_is() -> None:
    """Same day, transfer wording, a fee of one agora - still a question."""
    rows = a_transfer("500", received="499.99", text="העברה")
    assert not match(rows, the_accounts()).confirmed


@pytest.mark.parametrize(
    ("sent", "received", "plausible"),
    [
        ("500", "500", True),
        ("500", "493", True),
        ("500", "475.01", True),
        ("500", "474.99", False),
        ("100000", "99200", True),
        ("100000", "98900", False),
        # Exactly one part in a hundred of what was *sent*. One agora
        # more and it is not a fee; measured against what arrived it
        # would already be too much, which is the wrong reading.
        ("10100", "9999", True),
        ("10100", "9998.99", False),
        ("500", "510", False),
    ],
)
def test_how_large_a_difference_is_still_a_fee(sent: str, received: str, plausible: bool) -> None:
    out_txn = a_row(f"-{sent}", account=CURRENT)
    in_txn = a_row(received, account=SAVINGS)
    assert fee_is_plausible(out_txn, in_txn) is plausible


def test_more_money_arriving_than_left_is_not_a_transfer() -> None:
    """A fee is taken off, never added on."""
    out_txn = a_row("-500", account=CURRENT)
    in_txn = a_row("510", account=SAVINGS)
    assert fee_between(out_txn, in_txn) == M("-10")
    assert not could_pair(out_txn, in_txn, index_accounts(the_accounts()))


# ---------------------------------------------------------------------------
# The month boundary
# ---------------------------------------------------------------------------


def test_a_caller_can_ask_for_only_the_strong_candidates() -> None:
    """Nothing is filtered by default; an unattended import raises the bar."""
    rows = a_transfer(on=date(2026, 3, 10), arriving=date(2026, 3, 13))
    assert len(find_candidates(rows, the_accounts())) == 1
    assert find_candidates(rows, the_accounts(), floor=95) == []


def test_a_transfer_across_a_month_boundary_is_still_one_transfer() -> None:
    rows = a_transfer(on=date(2026, 3, 31), arriving=date(2026, 4, 1))
    result = match(rows, the_accounts())
    assert len(result.confirmed) == 1
    assert result.confirmed[0].gap_days == 1


def test_a_transfer_across_a_year_boundary_is_still_one_transfer() -> None:
    rows = a_transfer(on=date(2026, 12, 31), arriving=date(2027, 1, 2))
    assert len(match(rows, the_accounts()).confirmed) == 1


def test_a_month_boundary_does_not_widen_the_window() -> None:
    """The window is days, not "somewhere near the end of the month"."""
    rows = a_transfer(on=date(2026, 3, 25), arriving=date(2026, 4, 1))
    assert find_candidates(rows, the_accounts()) == []


# ---------------------------------------------------------------------------
# Two identical transfers on one day
# ---------------------------------------------------------------------------


def test_two_identical_transfers_on_one_day_are_both_matched() -> None:
    """Every pairing gives the same ledger, so pairing them is safe."""
    rows = [*a_transfer("500"), *a_transfer("500")]
    result = match(rows, the_accounts())

    assert len(result.confirmed) == 2
    assert not result.ambiguous
    outs = {id(pair.out_txn) for pair in result.confirmed}
    ins = {id(pair.in_txn) for pair in result.confirmed}
    assert len(outs) == 2, "an out leg was used twice"
    assert len(ins) == 2, "an in leg was used twice"


def test_two_transfers_to_different_accounts_are_never_cross_matched() -> None:
    """The failure this module exists to prevent.

    Two ₪500 debits on one day, one going to savings and one to the
    child's account. A matcher that walks the list will pair them by
    accident and be confident about it; there is no evidence here for
    either pairing over the other.
    """
    rows = [
        *a_transfer("500", into=SAVINGS),
        *a_transfer("500", into=CHILD),
    ]
    result = match(rows, the_accounts())

    assert not result.confirmed
    assert len(result.ambiguous) == 4
    assert all(AMBIGUOUS in pair.reasons for pair in result.ambiguous)
    assert len(result.needs_a_person) == 4


def test_two_debits_from_different_accounts_are_also_ambiguous() -> None:
    """The mirror of the test above: this time the credits are the
    identical pair and the debits are the ones that have to be told
    apart. Checking only one side of the tangle gets this wrong."""
    on = date(2026, 3, 10)
    rows = [
        a_row("-500", account=CURRENT, on=on),
        a_row("-500", account=CHILD, on=on),
        a_row("500", account=SAVINGS, on=on),
        a_row("500", account=SAVINGS, on=on),
    ]
    result = match(rows, the_accounts())
    assert not result.confirmed
    assert len(result.ambiguous) == 4


def test_a_clearly_better_match_is_not_made_ambiguous_by_a_worse_one() -> None:
    """Ambiguity is a tie, not the mere existence of an alternative."""
    out_txn = a_row("-500", account=CURRENT, on=date(2026, 3, 10))
    same_day = a_row("500", account=SAVINGS, on=date(2026, 3, 10))
    two_days_later = a_row("500", account=CHILD, on=date(2026, 3, 12))
    result = match([out_txn, same_day, two_days_later], the_accounts())

    assert len(result.confirmed) == 1
    assert result.confirmed[0].in_txn is same_day
    assert not result.ambiguous


def test_three_debits_and_two_credits_leave_one_unmatched() -> None:
    """An uneven tangle of interchangeable legs pairs what it can."""
    on = date(2026, 3, 10)
    rows = [
        a_row("-500", account=CURRENT, on=on),
        a_row("-500", account=CURRENT, on=on),
        a_row("-500", account=CURRENT, on=on),
        a_row("500", account=SAVINGS, on=on),
        a_row("500", account=SAVINGS, on=on),
    ]
    result = match(rows, the_accounts())
    assert len(result.confirmed) == 2
    assert not result.ambiguous


@pytest.mark.parametrize(
    ("other", "same"),
    [
        (a_row("500", account=SAVINGS, on=date(2026, 3, 10)), True),
        (a_row("500", account=CHILD, on=date(2026, 3, 10)), False),
        (a_row("501", account=SAVINGS, on=date(2026, 3, 10)), False),
        (a_row("500", account=SAVINGS, on=date(2026, 3, 11)), False),
    ],
)
def test_what_makes_two_legs_swappable(other: Transaction, same: bool) -> None:
    leg = a_row("500", account=SAVINGS, on=date(2026, 3, 10))
    assert interchangeable(leg, other) is same


# ---------------------------------------------------------------------------
# The acceptance criterion: no total moves
# ---------------------------------------------------------------------------


def spending(rows: list[Transaction]) -> Money:
    return sum((row.amount for row in rows if row.amount.is_negative), Money.zero())


def income(rows: list[Transaction]) -> Money:
    return sum((row.amount for row in rows if row.amount.is_positive), Money.zero())


def a_month() -> list[Transaction]:
    """A month's real activity, with no transfer in it."""
    return [
        a_row("-1200", account=CURRENT, text="SUPERMARKET", on=date(2026, 3, 2)),
        a_row("-340", account=CURRENT, text="PETROL", on=date(2026, 3, 5)),
        a_row("18000", account=CURRENT, text="SALARY", on=date(2026, 3, 1)),
        a_row("-89", account=CURRENT, text="COFFEE", on=date(2026, 3, 20)),
    ]


def test_matching_a_transfer_changes_no_total() -> None:
    before = a_month()
    with_transfer = [*before, *a_transfer("5000")]

    result = match(with_transfer, the_accounts())
    after = without_transfers(linked(with_transfer, result.confirmed))

    assert spending(after) == spending(before)
    assert income(after) == income(before)
    assert len(after) == len(before)


def test_an_unmatched_transfer_does_move_the_totals() -> None:
    """The control. Without this the test above passes on an empty ledger."""
    before = a_month()
    with_transfer = [*before, *a_transfer("5000")]
    assert spending(with_transfer) != spending(before)
    assert income(with_transfer) != income(before)


def test_a_transfer_left_in_review_is_not_quietly_removed() -> None:
    """A pair nobody confirmed still counts, because it might be real."""
    before = a_month()
    with_fee = [*before, *a_transfer("500", received="493")]
    result = match(with_fee, the_accounts())

    after = without_transfers(linked(with_fee, result.confirmed))
    assert len(after) == len(with_fee)
    assert spending(after) != spending(before)


# ---------------------------------------------------------------------------
# Linking
# ---------------------------------------------------------------------------


def test_both_legs_get_the_same_transfer_id() -> None:
    rows = a_transfer()
    result = match(rows, the_accounts())
    marked = linked(rows, result.confirmed, first_id=42)

    assert [row.transfer_id for row in marked] == [42, 42]
    assert all(is_transfer(row) for row in marked)


def test_two_transfers_get_two_ids() -> None:
    rows = [*a_transfer("500"), *a_transfer("900")]
    result = match(rows, the_accounts())
    marked = linked(rows, result.confirmed, first_id=1)
    ids = {row.transfer_id for row in marked}
    assert ids == {1, 2}


def test_rows_that_are_not_part_of_a_transfer_are_untouched() -> None:
    shopping = a_row("-1200", text="SUPERMARKET")
    rows = [shopping, *a_transfer()]
    marked = linked(rows, match(rows, the_accounts()).confirmed)
    assert marked[0] is shopping
    assert marked[0].transfer_id is None


def test_a_candidate_becomes_a_transfer_record() -> None:
    rows = a_transfer()
    pair = match(rows, the_accounts()).confirmed[0]
    record = pair.as_transfer(confirmed=True)
    assert record.out_txn_id == rows[0].id
    assert record.in_txn_id == rows[1].id
    assert record.confidence == 100
    assert record.confirmed


def test_an_unsaved_row_cannot_be_linked() -> None:
    out_txn = a_row("-500", account=CURRENT)
    in_txn = replace(a_row("500", account=SAVINGS), id=None)
    with pytest.raises(TransferError, match="saved"):
        score(out_txn, in_txn).as_transfer()


# ---------------------------------------------------------------------------
# Determinism
# ---------------------------------------------------------------------------


def test_the_same_ledger_in_a_different_order_gives_the_same_answer() -> None:
    rows = [*a_month(), *a_transfer("500"), *a_transfer("900", into=CHILD)]
    forwards = match(rows, the_accounts())
    backwards = match(list(reversed(rows)), the_accounts())

    def shape(result: Matching) -> list[tuple[str, str]]:
        return sorted(
            (pair.out_txn.identity_hash, pair.in_txn.identity_hash) for pair in result.confirmed
        )

    assert shape(forwards) == shape(backwards)


def test_gap_is_measured_in_whole_days_either_way() -> None:
    earlier = a_row("-500", on=date(2026, 3, 10))
    later = a_row("500", account=SAVINGS, on=date(2026, 3, 14))
    assert gap_between(earlier, later) == 4
    assert gap_between(later, earlier) == 4
