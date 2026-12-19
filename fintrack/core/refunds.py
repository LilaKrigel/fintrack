"""Money coming back from a shop, which is not income.

Returning a 400 coat puts 400 back on the card. Left alone that reads
as 400 of income in a month that had none, and the clothing category
still shows the 400 that was spent - so the report is wrong twice over,
and in opposite directions. Finding the charge the credit undoes is the
whole of this module.

**Both rows stay.** Netting is done in the reporting, not by deleting a
row or editing an amount: the statement said two things happened and it
was right, and a ledger that quietly removed the coat would not
reconcile against the bank. So `net_by_category` nets, `linked` records
which charge a credit undoes, and nothing is thrown away.

**A credit with no charge behind it is income, and stays income.** The
expensive mistake here is the mirror of the one in S24: a salary, a
tax rebate or a gift silently reclassified as a refund disappears out
of the income total and quietly reduces some category it has nothing to
do with. So a credit has to point at a specific earlier charge from the
same shop on the same account, and failing that it is left alone.

**A charge can only be refunded once over.** Three 200 credits against
a single 400 charge is not three refunds; the first two exhaust it and
the third is something else. Each charge carries a remaining balance
that the matcher draws down, which is what makes repeated partial
refunds add up rather than multiply.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Final

from fintrack.core.merchants import key_of
from fintrack.core.models import CategoryKind, Transaction
from fintrack.core.money import Money

WINDOW_DAYS: Final = 180
"""How long after a purchase a credit can still be its refund. Israeli
consumer law gives fourteen days for most goods, but a warranty return,
a cancelled course or a disputed charge can all land months later, and
a window that only covered the legal period would miss the cases a
person most wants explained."""

FULL: Final = 100
"""An exact reversal of a charge from the same shop. There is very
little else this can be."""

PARTIAL: Final = 80
"""Part of a charge. Common and genuine - one item out of three sent
back - but also what a shop paying you for something else looks like."""

AGE_PENALTY_PER_MONTH: Final = 2
"""A credit four months after the charge is still probably its refund,
but less obviously so than one four days after."""

DAYS_PER_MONTH: Final = 30


class RefundError(ValueError):
    """A refund that cannot be formed from what was given."""


# ---------------------------------------------------------------------------
# What a credit is allowed to point at
# ---------------------------------------------------------------------------


def merchant_key(transaction: Transaction) -> str:
    """How two rows are judged to be from the same shop.

    The merchant id when the row has been resolved, and the normalised
    text when it has not - so refunds work before anybody has run the
    merchant screen, which is when a person is most likely to be looking
    at an unexplained credit.
    """
    if transaction.merchant_id is not None:
        return f"#{transaction.merchant_id}"
    return key_of(transaction.merchant_raw)


def is_income(transaction: Transaction, kinds: Mapping[int, CategoryKind]) -> bool:
    """Whether this credit has already been called income by somebody.

    A salary filed under Salary is not a refund however many times you
    have bought something from your employer.
    """
    if transaction.category_id is None:
        return False
    return kinds.get(transaction.category_id) is CategoryKind.INCOME


def age_in_days(credit: Transaction, charge: Transaction) -> int:
    return (credit.purchase_date - charge.purchase_date).days


def could_refund(
    credit: Transaction,
    charge: Transaction,
    *,
    window: int = WINDOW_DAYS,
) -> bool:
    """The hard requirements, all of which a real refund meets."""
    if not credit.amount.is_positive or not charge.amount.is_negative:
        return False
    if credit.account_id != charge.account_id:
        return False
    if merchant_key(credit) != merchant_key(charge):
        return False
    if credit.transfer_id is not None or charge.transfer_id is not None:
        return False
    age = age_in_days(credit, charge)
    return 0 <= age <= window


# ---------------------------------------------------------------------------
# A match
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Refund:
    """A credit and the charge it gives back part or all of."""

    credit: Transaction
    charge: Transaction
    amount: Money
    """How much of the charge this credit undoes. Positive."""

    confidence: int
    age_days: int = 0

    @property
    def is_full(self) -> bool:
        return self.amount == abs(self.charge.amount)

    @property
    def is_partial(self) -> bool:
        return not self.is_full

    @property
    def category_id(self) -> int | None:
        """The category the money comes back off, which is the charge's.

        Not the credit's: a shop refunding a coat does not know what you
        filed it under, and a credit that arrived uncategorised would
        otherwise net against nothing.
        """
        return self.charge.category_id

    @property
    def sentence(self) -> str:
        what = "refund of" if self.is_full else "partial refund of"
        return (
            f"{self.amount.format()} {what} {abs(self.charge.amount).format()} "
            f"on {self.charge.purchase_date.isoformat()}"
        )


def score(credit: Transaction, charge: Transaction, amount: Money) -> Refund:
    """How good a match this is, and by how much the age discounts it."""
    age = age_in_days(credit, charge)
    base = FULL if amount == abs(charge.amount) else PARTIAL
    points = base - AGE_PENALTY_PER_MONTH * (age // DAYS_PER_MONTH)
    return Refund(credit, charge, amount, points, age)


# ---------------------------------------------------------------------------
# Matching
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Matching:
    """What was explained, and what was left as income."""

    refunds: tuple[Refund, ...] = ()
    income: tuple[Transaction, ...] = ()
    """Credits with no charge behind them. Still income, deliberately."""

    @property
    def by_credit(self) -> dict[str, tuple[Refund, ...]]:
        found: dict[str, list[Refund]] = {}
        for refund in self.refunds:
            found.setdefault(refund.credit.identity_hash, []).append(refund)
        return {key: tuple(value) for key, value in found.items()}

    @property
    def total(self) -> Money:
        return sum((refund.amount for refund in self.refunds), Money.zero())

    def explained_of(self, transaction: Transaction) -> Money:
        """How much of this credit is accounted for by an earlier charge.

        Usually all of it or none of it, but a 300 credit against a 200
        charge is 200 explained and 100 still income, and a report that
        rounded that to one or the other would lose a hundred shekels.
        """
        return sum(
            (
                refund.amount
                for refund in self.refunds
                if refund.credit.identity_hash == transaction.identity_hash
            ),
            Money.zero(),
        )


def find_refunds(
    transactions: Iterable[Transaction],
    *,
    kinds: Mapping[int, CategoryKind] | None = None,
    window: int = WINDOW_DAYS,
    floor: int = 0,
) -> Matching:
    """Explain every credit that can be explained by an earlier charge.

    Credits are taken oldest first and each one is matched against the
    oldest charge it could undo, because a shop refunds the thing you
    bought rather than the most recent thing of that price. An exact
    reversal is preferred over an older partial, which is the one place
    the order is overruled.

    Nothing is filtered by default. `could_refund` has already thrown
    out everything that is not a refund, and a weak match is still worth
    showing a person; `floor` is for the caller who wants only the
    certain ones.
    """
    rows = list(transactions)
    labels = kinds or {}
    incoming = sorted(
        (row for row in rows if row.amount.is_positive and not is_income(row, labels)),
        key=lambda row: (row.purchase_date, row.identity_hash),
    )
    charges = sorted(
        (row for row in rows if row.amount.is_negative),
        key=lambda row: (row.purchase_date, row.identity_hash),
    )
    remaining = {charge.identity_hash: abs(charge.amount) for charge in charges}

    found: list[Refund] = []
    unexplained: list[Transaction] = []
    for credit in incoming:
        left = credit.amount
        matched = False
        for charge in _best_first(credit, charges, remaining, window=window):
            if not left.is_positive:
                break
            # No guard against a charge with nothing left on it:
            # `_best_first` has already dropped those, and a second
            # check here was indistinguishable from no check.
            available = remaining[charge.identity_hash]
            taken = min(left, available)
            refund = score(credit, charge, taken)
            if refund.confidence < floor:
                continue
            found.append(refund)
            remaining[charge.identity_hash] = available - taken
            left = left - taken
            matched = True
        if not matched:
            unexplained.append(credit)

    return Matching(tuple(found), tuple(unexplained))


def _best_first(
    credit: Transaction,
    charges: Sequence[Transaction],
    remaining: Mapping[str, Money],
    *,
    window: int,
) -> list[Transaction]:
    """The charges this credit could undo, exact reversals first.

    Within each group the oldest charge comes first: a shop refunds the
    thing you bought, and where two charges would do equally well the
    earlier one is the one that has been waiting.
    """
    usable = [
        charge
        for charge in charges
        if remaining[charge.identity_hash].is_positive
        and could_refund(credit, charge, window=window)
    ]
    return sorted(usable, key=lambda charge: abs(charge.amount) != credit.amount)


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------


def linked(transactions: Iterable[Transaction], matching: Matching) -> list[Transaction]:
    """The same rows, each refund credit pointing at the charge it undoes.

    A credit that undoes two charges points at the first of them, which
    is a limitation of the column rather than of the matcher: the full
    picture is in `Matching`.
    """
    marks: dict[str, int] = {}
    for refund in matching.refunds:
        if refund.charge.id is None:
            raise RefundError("a charge must be saved before a credit can point at it")
        marks.setdefault(refund.credit.identity_hash, refund.charge.id)
    return [
        replace(row, refund_of_txn_id=marks[row.identity_hash])
        if row.identity_hash in marks
        else row
        for row in transactions
    ]


@dataclass(frozen=True, slots=True)
class CategoryLine:
    """One category, with the refunds netted off and both rows still there."""

    category_id: int | None
    spent: Money = field(default_factory=Money.zero)
    refunded: Money = field(default_factory=Money.zero)

    @property
    def net(self) -> Money:
        """What the category actually cost. Signed, like everything else."""
        return self.spent + self.refunded


def net_by_category(
    transactions: Iterable[Transaction],
    matching: Matching,
) -> dict[int | None, CategoryLine]:
    """Category totals with every refund netted against its own charge.

    The refund lands on the *charge's* category, not the credit's, and
    the credit is kept out of income - those two together are what makes
    a returned coat leave the clothing total alone instead of showing up
    as income in a month that had none.
    """
    lines: dict[int | None, CategoryLine] = {}

    def line(category_id: int | None) -> CategoryLine:
        return lines.setdefault(category_id, CategoryLine(category_id))

    for row in transactions:
        # The explained part of a credit is taken off here and added back
        # against the charge's category below, so the money moves rather
        # than disappearing. A credit only partly explained keeps its
        # remainder where it was, which is what makes `net_total` equal
        # the raw total to the agora.
        current = line(row.category_id)
        kept = row.amount - matching.explained_of(row)
        lines[row.category_id] = replace(current, spent=current.spent + kept)

    for refund in matching.refunds:
        current = line(refund.category_id)
        lines[refund.category_id] = replace(current, refunded=current.refunded + refund.amount)
    return lines


def net_total(transactions: Iterable[Transaction], matching: Matching) -> Money:
    """What the whole ledger comes to once refunds are netted.

    Identical to summing the raw amounts - netting moves money between
    categories, it never creates or destroys any - and the test for that
    is how this module proves it is not quietly losing a row.
    """
    return sum(
        (line.net for line in net_by_category(transactions, matching).values()), Money.zero()
    )


def income_after(transactions: Iterable[Transaction], matching: Matching) -> Money:
    """Credits that really were income, which is what a report should show.

    Computed from the rows rather than from `Matching.income`, so that a
    credit only partly explained contributes the part that was not.
    """
    return sum(
        (row.amount - matching.explained_of(row) for row in transactions if row.amount.is_positive),
        Money.zero(),
    )


__all__ = [
    "AGE_PENALTY_PER_MONTH",
    "DAYS_PER_MONTH",
    "FULL",
    "PARTIAL",
    "WINDOW_DAYS",
    "CategoryLine",
    "Matching",
    "Refund",
    "RefundError",
    "age_in_days",
    "could_refund",
    "find_refunds",
    "income_after",
    "is_income",
    "linked",
    "merchant_key",
    "net_by_category",
    "net_total",
    "score",
]
