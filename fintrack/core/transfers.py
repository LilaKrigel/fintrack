"""Transfers between your own accounts, which are not income and not spending.

Moving ₪5,000 from the current account to the savings account is one
event that a statement reports twice: a debit on one side and a credit
on the other. Left alone it reads as ₪5,000 of spending *and* ₪5,000 of
income, and both numbers are wrong. Finding the pair and marking it is
the whole of this module.

**The pair is never guessed into existence.** A match is scored, and
below `AUTO_CONFIRM` it is a question for a person rather than an
answer. The expensive mistake here is not a transfer left unmatched -
that is visible, and a person can fix it - but two unrelated rows
silently welded together, which quietly removes a real expense from
every report and leaves nothing on screen to notice.

**Ambiguity is a result, not a tie to be broken.** Two ₪500 debits on
one day with two ₪500 credits to choose from have no best answer, and
picking one is a coin toss dressed up as a decision. So the matcher
asks whether the alternatives are *interchangeable* - same account,
same amount, same day, so that any pairing gives the same ledger - and
only then pairs them off. When they are not, every pair in the tangle
goes to review together. That is what stops a transfer to the savings
account being cross-matched with one to a child's account.

**A fee is a candidate, never a match.** ₪500 out and ₪493 in is very
probably a transfer with a ₪7 charge, and it is also what a real ₪500
expense beside a real ₪493 refund looks like. It is offered, with the
fee named, and it waits.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Final

from fintrack.core.models import Account, Transaction, Transfer
from fintrack.core.money import Money

WINDOW_DAYS: Final = 4
"""How far apart the two legs may land. A same-bank transfer clears the
same day; a transfer between banks takes one or two, and three over a
weekend. Past four days the amount matching alone is coincidence."""

AUTO_CONFIRM: Final = 90
"""Below this nothing is linked without a person saying so."""

PERFECT: Final = 100

GAP_PENALTY: Final = 4
"""Per day between the legs. Two days still auto-confirms; three does not."""

FEE_PENALTY: Final = 25
"""A mismatched amount can never auto-confirm, whatever else is right."""

WORDING_BONUS: Final = 3
"""Only a nudge. The text of a bank line is a hint, not evidence."""

FEE_CEILING: Final = Money.from_agorot(2500)
"""The largest flat difference still read as a fee: ₪25."""

FEE_FRACTION: Final = 100
"""...or one part in this many of the amount sent, whichever is bigger, so
that a percentage fee on a large transfer is still recognised."""

TRANSFER_WORDS: Final = frozenset(
    {
        "העברה",
        "העברת",
        "לחשבון",
        "מחשבון",
        "העברה עצמית",
        "transfer",
        "xfer",
        "to savings",
        "own account",
        "internal",
    }
)

EXACT: Final = "amounts match exactly"
SAME_DAY: Final = "same day"
WORDING: Final = "the text says transfer"
AMBIGUOUS: Final = "several equally good matches"


class TransferError(ValueError):
    """A transfer that cannot be formed from what was given."""


# ---------------------------------------------------------------------------
# What counts as a pair at all
# ---------------------------------------------------------------------------


def owner_of(accounts: Mapping[int, Account], account_id: int) -> int | None:
    """Whose account this is. Unassigned accounts share one owner: `None`.

    A household with no profiles set up is a household whose accounts are
    all its own, which is the only reading that makes transfers work
    before anybody has filled in the profiles screen.
    """
    account = accounts.get(account_id)
    if account is None:
        raise TransferError(f"transaction on unknown account {account_id}")
    return account.profile_id


def index_accounts(accounts: Iterable[Account]) -> dict[int, Account]:
    return {account.id: account for account in accounts if account.id is not None}


def gap_between(out_txn: Transaction, in_txn: Transaction) -> int:
    """Days between the money leaving and the money arriving.

    Charge dates, because a transfer is a cash movement: the purchase
    date of a bank row is the same day anyway, and where the two differ
    it is the charge date that says when the balance changed.
    """
    return abs((in_txn.charge_date - out_txn.charge_date).days)


def fee_between(out_txn: Transaction, in_txn: Transaction) -> Money:
    """What the pair does not account for. Zero when the legs agree."""
    return abs(out_txn.amount) - abs(in_txn.amount)


def fee_is_plausible(out_txn: Transaction, in_txn: Transaction) -> bool:
    """Whether a difference between the legs is small enough to be a charge.

    A fee is taken off the money arriving, never added to it: ₪500 out
    and ₪510 in is not a transfer with a negative fee, it is two
    different events. The proportion is of the amount *sent*, which is
    the number the bank charges against and the only one of the two that
    does not already have the fee taken out of it.
    """
    fee = fee_between(out_txn, in_txn)
    if fee.is_zero:
        return True
    if fee.is_negative:
        return False
    sent = abs(out_txn.amount).agorot
    return fee.agorot <= max(FEE_CEILING.agorot, sent // FEE_FRACTION)


def mentions_transfer(transaction: Transaction) -> bool:
    text = f"{transaction.merchant_raw} {transaction.note or ''}".casefold()
    return any(word in text for word in TRANSFER_WORDS)


def could_pair(
    out_txn: Transaction,
    in_txn: Transaction,
    accounts: Mapping[int, Account],
    *,
    window: int = WINDOW_DAYS,
) -> bool:
    """The hard requirements, all of which a real transfer meets."""
    if not out_txn.amount.is_negative or not in_txn.amount.is_positive:
        return False
    if out_txn.account_id == in_txn.account_id:
        return False
    if owner_of(accounts, out_txn.account_id) != owner_of(accounts, in_txn.account_id):
        return False
    if out_txn.transfer_id is not None or in_txn.transfer_id is not None:
        return False
    if gap_between(out_txn, in_txn) > window:
        return False
    return fee_is_plausible(out_txn, in_txn)


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Candidate:
    """Two rows that might be one transfer, and how sure we are."""

    out_txn: Transaction
    in_txn: Transaction
    confidence: int
    reasons: tuple[str, ...] = ()
    fee: Money = field(default_factory=Money.zero)
    gap_days: int = 0

    @property
    def amount(self) -> Money:
        """The size of the movement, as the money that left."""
        return abs(self.out_txn.amount)

    @property
    def has_fee(self) -> bool:
        return not self.fee.is_zero

    @property
    def is_confident(self) -> bool:
        return self.confidence >= AUTO_CONFIRM

    @property
    def legs(self) -> tuple[Transaction, Transaction]:
        return (self.out_txn, self.in_txn)

    def as_transfer(self, *, confirmed: bool = False) -> Transfer:
        out_id, in_id = self.out_txn.id, self.in_txn.id
        if out_id is None or in_id is None:
            raise TransferError("both legs must be saved before they can be linked")
        return Transfer(
            out_txn_id=out_id,
            in_txn_id=in_id,
            confidence=self.confidence,
            confirmed=confirmed,
        )


def score(out_txn: Transaction, in_txn: Transaction) -> Candidate:
    """How good a pair this is, and why.

    The reasons are not decoration. "Matched because the amounts are
    identical and it happened the same day" is checkable by the person
    reading it; a bare 94 is not.
    """
    gap = gap_between(out_txn, in_txn)
    fee = fee_between(out_txn, in_txn)
    reasons: list[str] = []
    points = PERFECT

    if fee.is_zero:
        reasons.append(EXACT)
    else:
        points -= FEE_PENALTY
        reasons.append(f"{fee.format()} unaccounted for, probably a fee")

    if gap == 0:
        reasons.append(SAME_DAY)
    else:
        points -= GAP_PENALTY * gap
        reasons.append(f"{gap} day{'s' if gap > 1 else ''} apart")

    if mentions_transfer(out_txn) or mentions_transfer(in_txn):
        points = min(PERFECT, points + WORDING_BONUS)
        reasons.append(WORDING)

    return Candidate(out_txn, in_txn, points, tuple(reasons), fee, gap)


def find_candidates(
    transactions: Iterable[Transaction],
    accounts: Iterable[Account],
    *,
    window: int = WINDOW_DAYS,
    floor: int = 0,
) -> list[Candidate]:
    """Every pair worth considering, best first.

    Nothing is filtered by default: `could_pair` has already thrown out
    everything that is not a transfer, and what is left is worth putting
    in front of a person however weak. `floor` is for the caller who
    wants only the strong ones - an unattended import, say, rather than
    a review screen.

    Both orders of every pair are tried rather than splitting the rows
    into debits and credits first, so that the rule about which way the
    money went lives in `could_pair` and nowhere else.
    """
    index = index_accounts(accounts)
    rows = list(transactions)

    found: list[Candidate] = []
    for out_txn in rows:
        for in_txn in rows:
            if not could_pair(out_txn, in_txn, index, window=window):
                continue
            candidate = score(out_txn, in_txn)
            if candidate.confidence >= floor:
                found.append(candidate)
    return sorted(found, key=_ordering)


def _ordering(candidate: Candidate) -> tuple[int, date, date, str, str]:
    """Best first, then oldest first, then by identity so that two runs
    over the same ledger agree."""
    return (
        -candidate.confidence,
        candidate.out_txn.charge_date,
        candidate.in_txn.charge_date,
        candidate.out_txn.identity_hash,
        candidate.in_txn.identity_hash,
    )


# ---------------------------------------------------------------------------
# Resolving the pairs
# ---------------------------------------------------------------------------


def interchangeable(left: Transaction, right: Transaction) -> bool:
    """Whether swapping these two legs would leave the ledger identical.

    Same account, same amount, same day. Anything else and choosing
    between them is a decision, which is exactly what this module
    refuses to make on its own.
    """
    return (
        left.account_id == right.account_id
        and left.amount == right.amount
        and left.charge_date == right.charge_date
    )


def _tangle(seed: Candidate, pool: Sequence[Candidate]) -> list[Candidate]:
    """Every candidate reachable from `seed` through a shared leg, at the
    same confidence.

    One hop is not enough: A-x conflicts with A-y, and A-y conflicts with
    B-y, so B-y is part of the same decision even though it shares
    nothing with A-x.
    """
    group = [seed]
    taken = {id(seed)}
    legs = {id(seed.out_txn), id(seed.in_txn)}
    changed = True
    while changed:
        changed = False
        for candidate in pool:
            if id(candidate) in taken or candidate.confidence != seed.confidence:
                continue
            if id(candidate.out_txn) in legs or id(candidate.in_txn) in legs:
                group.append(candidate)
                taken.add(id(candidate))
                legs |= {id(candidate.out_txn), id(candidate.in_txn)}
                changed = True
    return group


def _all_interchangeable(rows: Sequence[Transaction]) -> bool:
    return all(interchangeable(rows[0], row) for row in rows[1:])


def _unique(rows: Iterable[Transaction]) -> list[Transaction]:
    seen: dict[int, Transaction] = {}
    for row in rows:
        seen.setdefault(id(row), row)
    return list(seen.values())


@dataclass(frozen=True, slots=True)
class Matching:
    """What the matcher decided, in three piles rather than one."""

    confirmed: tuple[Candidate, ...] = ()
    """Confident and unambiguous. Safe to link without asking."""

    review: tuple[Candidate, ...] = ()
    """Plausible, but not confident enough to link on its own."""

    ambiguous: tuple[Candidate, ...] = ()
    """More than one equally good answer. A person has to choose."""

    @property
    def needs_a_person(self) -> tuple[Candidate, ...]:
        return tuple(sorted([*self.review, *self.ambiguous], key=_ordering))

    @property
    def matched_ids(self) -> frozenset[int]:
        """The ids of rows the matcher is confident about."""
        return frozenset(
            row.id for candidate in self.confirmed for row in candidate.legs if row.id is not None
        )


def match(
    transactions: Iterable[Transaction],
    accounts: Iterable[Account],
    *,
    window: int = WINDOW_DAYS,
    threshold: int = AUTO_CONFIRM,
) -> Matching:
    """Pair up what can be paired, and say what cannot."""
    pool = find_candidates(transactions, accounts, window=window)
    used: set[int] = set()
    confirmed: list[Candidate] = []
    review: list[Candidate] = []
    ambiguous: list[Candidate] = []

    for candidate in pool:
        if id(candidate.out_txn) in used or id(candidate.in_txn) in used:
            continue
        live = [
            other
            for other in pool
            if id(other.out_txn) not in used and id(other.in_txn) not in used
        ]
        group = _tangle(candidate, live)
        outs = _unique(item.out_txn for item in group)
        ins = _unique(item.in_txn for item in group)

        if not (_all_interchangeable(outs) and _all_interchangeable(ins)):
            ambiguous.extend(replace(item, reasons=(*item.reasons, AMBIGUOUS)) for item in group)
            used |= {id(row) for row in [*outs, *ins]}
            continue

        # Every leg on a side is a copy of every other, so pairing them off
        # in order gives the same ledger as any other pairing would. An
        # uneven group leaves the extras unmatched, which is correct:
        # there is nothing left to pair them with.
        for out_txn, in_txn in zip(outs, ins, strict=False):
            paired = score(out_txn, in_txn)
            (confirmed if paired.confidence >= threshold else review).append(paired)
        used |= {id(row) for row in [*outs, *ins]}

    return Matching(
        tuple(sorted(confirmed, key=_ordering)),
        tuple(sorted(review, key=_ordering)),
        tuple(sorted(ambiguous, key=_ordering)),
    )


# ---------------------------------------------------------------------------
# Living with the answer
# ---------------------------------------------------------------------------


def is_transfer(transaction: Transaction) -> bool:
    return transaction.transfer_id is not None


def without_transfers(transactions: Iterable[Transaction]) -> list[Transaction]:
    """The rows a report should add up.

    Every total in the application goes through something like this. A
    transfer is movement, not income and not expense, and the acceptance
    criterion for this package is that matching one changes no total
    anywhere.
    """
    return [row for row in transactions if not is_transfer(row)]


def linked(
    transactions: Iterable[Transaction],
    candidates: Sequence[Candidate],
    *,
    first_id: int = 1,
) -> list[Transaction]:
    """The same rows with each matched pair carrying one transfer id.

    Both legs get the same id, which is what makes a transfer one thing
    rather than two rows that happen to agree.
    """
    marks: dict[str, int] = {}
    for offset, candidate in enumerate(candidates):
        for row in candidate.legs:
            marks[row.identity_hash] = first_id + offset
    return [
        replace(row, transfer_id=marks[row.identity_hash]) if row.identity_hash in marks else row
        for row in transactions
    ]


__all__ = [
    "AMBIGUOUS",
    "AUTO_CONFIRM",
    "EXACT",
    "FEE_CEILING",
    "FEE_PENALTY",
    "GAP_PENALTY",
    "PERFECT",
    "SAME_DAY",
    "TRANSFER_WORDS",
    "WINDOW_DAYS",
    "WORDING",
    "WORDING_BONUS",
    "Candidate",
    "Matching",
    "TransferError",
    "could_pair",
    "fee_between",
    "fee_is_plausible",
    "find_candidates",
    "gap_between",
    "index_accounts",
    "interchangeable",
    "is_transfer",
    "linked",
    "match",
    "mentions_transfer",
    "owner_of",
    "score",
    "without_transfers",
]
