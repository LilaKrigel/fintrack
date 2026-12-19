"""Credit-card billing cycles, and the bank debit that pays one.

An Israeli card is not a running balance you pay down at will. It bills
on a fixed day - the 2nd, the 10th, the 15th - and on that day the whole
cycle leaves the current account in one lump. So the same money appears
twice in the files: once as thirty-odd purchases on the card statement,
and once as a single debit on the bank statement.

**Counting it twice is the mistake this module exists to prevent**, and
it is a large one: a household that spends 8,000 a month on the card
would be shown 16,000 and would have no way to see why. So the paying
debit is found, linked to the cycle it pays, and left out of spending -
the purchases are the spending, and the debit is the money moving from
one of your pockets to another.

**The cycle is derived from the charge date, not from the account's
settings.** A row already carries the day its money left, put there by
the import template that read the statement; a cycle is every row that
leaves on the same day, and its bounds run back a month from there.
Recomputing it from `Account.charge_day` would mean overruling the
statement with a setting, and the statement is the evidence.

**A debit that does not equal its cycle is reported, never adjusted.**
Nine times in ten it means a row is missing from the import, which is
exactly the thing a person needs told. The settlement carries the
difference and says which way it goes; nothing here edits an amount to
make two numbers agree.

**Rows already linked as transfers are not part of any cycle.** Where a
statement shows both sides of the payment - the debit on the bank and
the matching credit on the card - S24 has already paired them, and a
credit that pays the card is not a purchase. Skipping linked rows is
what keeps the two modules from disagreeing about the same money.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import Final

from fintrack.core.dates import BillingCycle, add_months
from fintrack.core.models import Account, AccountKind, BillingCycleRecord, Transaction
from fintrack.core.money import Money

PAYMENT_WINDOW: Final = 3
"""How far from the charge date the paying debit may be posted. Banks
move a debit off a Saturday or a holiday, and three days covers both."""

SETTLED: Final = "settled"
SHORT: Final = "the debit is less than the cycle"
OVER: Final = "the debit is more than the cycle"
UNPAID: Final = "no debit found for this cycle"
UNCLEAR: Final = "more than one debit could be the payment"


class BillingError(ValueError):
    """A cycle that cannot be formed from what was given."""


# ---------------------------------------------------------------------------
# Cycles
# ---------------------------------------------------------------------------


def is_card(accounts: Mapping[int, Account], account_id: int) -> bool:
    account = accounts.get(account_id)
    return account is not None and account.kind is AccountKind.CARD


def index_accounts(accounts: Iterable[Account]) -> dict[int, Account]:
    return {account.id: account for account in accounts if account.id is not None}


def cycle_debited_on(charge_date: date, *, cutoff_days: int = 0) -> BillingCycle:
    """The statement period whose money leaves on `charge_date`.

    A month back from the charge date, less the gap between the cycle
    closing and the debit landing. `add_months` clamps the day, so a
    cycle debited on 31 March opens the day after 28 February and a
    cycle debited on 2 January opens in December of the year before.
    """
    if cutoff_days < 0:
        raise BillingError("cutoff_days cannot be negative")
    end = charge_date - timedelta(days=cutoff_days)
    previous_end = add_months(charge_date, -1) - timedelta(days=cutoff_days)
    return BillingCycle(previous_end + timedelta(days=1), end, charge_date)


@dataclass(frozen=True, slots=True)
class Cycle:
    """One card statement: the rows on it and what they come to."""

    account_id: int
    period: BillingCycle
    transactions: tuple[Transaction, ...] = ()

    @property
    def charge_date(self) -> date:
        return self.period.charge_date

    @property
    def start(self) -> date:
        return self.period.start

    @property
    def end(self) -> date:
        return self.period.end

    @property
    def total(self) -> Money:
        """Signed, like every other amount here: negative is money spent."""
        return sum((row.amount for row in self.transactions), Money.zero())

    @property
    def due(self) -> Money:
        """What the bank will take: the magnitude of the total."""
        return abs(self.total)

    @property
    def charges(self) -> tuple[Transaction, ...]:
        return tuple(row for row in self.transactions if row.amount.is_negative)

    @property
    def refunds(self) -> tuple[Transaction, ...]:
        return tuple(row for row in self.transactions if row.amount.is_positive)

    @property
    def is_empty(self) -> bool:
        return not self.transactions


def belongs_to_a_cycle(transaction: Transaction) -> bool:
    """Whether a card row is part of what the next debit pays.

    A row already linked as a transfer is the card side of a payment
    rather than a purchase, and putting it on the statement it settles
    would net the cycle against itself.
    """
    return transaction.transfer_id is None


def cycles_for(
    account_id: int, transactions: Iterable[Transaction], *, cutoff_days: int = 0
) -> list[Cycle]:
    """Every statement period this account's rows fall into, oldest first."""
    grouped: dict[date, list[Transaction]] = {}
    for row in transactions:
        if row.account_id != account_id or not belongs_to_a_cycle(row):
            continue
        grouped.setdefault(row.charge_date, []).append(row)

    return [
        Cycle(account_id, cycle_debited_on(charge_date, cutoff_days=cutoff_days), tuple(rows))
        for charge_date, rows in sorted(grouped.items())
    ]


def cycles(
    transactions: Iterable[Transaction],
    accounts: Iterable[Account],
    *,
    cutoff_days: int = 0,
) -> list[Cycle]:
    """Every card cycle in the ledger, oldest first then by account."""
    index = index_accounts(accounts)
    rows = [row for row in transactions if is_card(index, row.account_id)]
    found = [
        cycle
        for account_id in sorted({row.account_id for row in rows})
        for cycle in cycles_for(account_id, rows, cutoff_days=cutoff_days)
    ]
    return sorted(found, key=lambda cycle: (cycle.charge_date, cycle.account_id))


# ---------------------------------------------------------------------------
# The debit that pays a cycle
# ---------------------------------------------------------------------------


def could_pay(
    cycle: Cycle,
    transaction: Transaction,
    accounts: Mapping[int, Account],
    *,
    window: int = PAYMENT_WINDOW,
) -> bool:
    """Whether this row could be the bank debit that settles the cycle.

    Deliberately not a test of the amount: a debit that does not equal
    its cycle is the interesting case, and a matcher that insisted on
    equality would simply report every short cycle as unpaid.

    The window is symmetric. A debit normally lands on the charge date
    or a day or two after it, when the charge day falls on a Saturday or
    a holiday - but the charge date on a card row is whatever the import
    template read, and a template that writes the nominal billing day
    while the bank took the money on the Thursday before would otherwise
    leave every cycle unpaid.
    """
    # No separate guard against the row being on the card it would be
    # paying: the cycle's own account is a card, so the check above has
    # already refused it, and no mutation could tell the two apart.
    if is_card(accounts, transaction.account_id):
        return False
    if not transaction.amount.is_negative:
        return False
    return abs((transaction.charge_date - cycle.charge_date).days) <= window


@dataclass(frozen=True, slots=True)
class Settlement:
    """A cycle and the debit that pays it, or does not."""

    cycle: Cycle
    payment: Transaction | None = None
    candidates: tuple[Transaction, ...] = ()
    """What was looked at. Kept so a person asked to choose has something
    to choose from."""

    @property
    def paid(self) -> Money:
        return abs(self.payment.amount) if self.payment is not None else Money.zero()

    @property
    def discrepancy(self) -> Money:
        """What the cycle wanted less what the bank took.

        Positive means the debit was short, which usually means a row is
        missing from the import rather than that the bank underpaid.
        """
        if self.payment is None:
            return Money.zero()
        return self.cycle.due - self.paid

    @property
    def is_paid(self) -> bool:
        return self.payment is not None

    @property
    def balances(self) -> bool:
        return self.is_paid and self.discrepancy.is_zero

    @property
    def reason(self) -> str:
        if self.payment is None:
            return UNCLEAR if len(self.candidates) > 1 else UNPAID
        if self.discrepancy.is_zero:
            return SETTLED
        return SHORT if self.discrepancy.is_positive else OVER

    def as_record(self) -> BillingCycleRecord:
        return BillingCycleRecord(
            account_id=self.cycle.account_id,
            cycle_start=self.cycle.start,
            cycle_end=self.cycle.end,
            charge_date=self.cycle.charge_date,
            total=self.cycle.total,
            paid_by_txn_id=self.payment.id if self.payment is not None else None,
        )


def settle(
    cycle: Cycle,
    transactions: Iterable[Transaction],
    accounts: Iterable[Account],
    *,
    window: int = PAYMENT_WINDOW,
    taken: frozenset[str] = frozenset(),
) -> Settlement:
    """Find the debit that pays this cycle.

    An exact match wins outright, however many near misses there are -
    the bank taking exactly what the statement says is not a coincidence
    worth second-guessing. Failing that, a single candidate is accepted
    and its discrepancy reported. Several candidates and none of them
    exact is a question for a person, the same answer S24 gives to an
    ambiguous transfer, and for the same reason.
    """
    index = index_accounts(accounts)
    candidates = tuple(
        row
        for row in transactions
        if row.identity_hash not in taken and could_pay(cycle, row, index, window=window)
    )
    exact = [row for row in candidates if abs(row.amount) == cycle.due]
    if len(exact) == 1:
        return Settlement(cycle, exact[0], candidates)
    if len(exact) > 1:
        return Settlement(cycle, None, tuple(exact))
    if len(candidates) == 1:
        return Settlement(cycle, candidates[0], candidates)
    return Settlement(cycle, None, candidates)


def settle_all(
    found: Sequence[Cycle],
    transactions: Iterable[Transaction],
    accounts: Iterable[Account],
    *,
    window: int = PAYMENT_WINDOW,
) -> list[Settlement]:
    """Pay off every cycle, oldest first, without using a debit twice."""
    rows = list(transactions)
    taken: set[str] = set()
    settlements: list[Settlement] = []
    for cycle in found:
        settlement = settle(cycle, rows, accounts, window=window, taken=frozenset(taken))
        if settlement.payment is not None:
            taken.add(settlement.payment.identity_hash)
        settlements.append(settlement)
    return settlements


# ---------------------------------------------------------------------------
# Not counting it twice
# ---------------------------------------------------------------------------


def payment_hashes(settlements: Iterable[Settlement]) -> frozenset[str]:
    return frozenset(
        settlement.payment.identity_hash
        for settlement in settlements
        if settlement.payment is not None
    )


def without_card_payments(
    transactions: Iterable[Transaction], settlements: Iterable[Settlement]
) -> list[Transaction]:
    """The rows a spending report should add up.

    The card purchases stay and the debit that pays for them goes, which
    is the right way round: the purchases say *what* the money went on,
    and the debit says only that a bill was settled.
    """
    paid = payment_hashes(settlements)
    return [row for row in transactions if row.identity_hash not in paid]


def assigned(
    transactions: Iterable[Transaction], found: Sequence[Cycle], *, first_id: int = 1
) -> list[Transaction]:
    """The same rows, each card row carrying the id of its cycle."""
    marks: dict[str, int] = {}
    for offset, cycle in enumerate(found):
        for row in cycle.transactions:
            marks[row.identity_hash] = first_id + offset
    return [
        replace(row, billing_cycle_id=marks[row.identity_hash])
        if row.identity_hash in marks
        else row
        for row in transactions
    ]


# ---------------------------------------------------------------------------
# Reporting on what was found
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Discrepancy:
    """A cycle whose debit did not match it, in the words a person needs."""

    cycle: Cycle
    expected: Money
    actual: Money
    reason: str
    difference: Money = field(default_factory=Money.zero)

    @property
    def sentence(self) -> str:
        when = self.cycle.charge_date.isoformat()
        if self.reason in {UNPAID, UNCLEAR}:
            return f"{self.expected.format()} due on {when}: {self.reason}"
        return (
            f"{self.expected.format()} due on {when}, {self.actual.format()} taken "
            f"({abs(self.difference).format()} {'short' if self.reason == SHORT else 'over'})"
        )


def discrepancies(settlements: Iterable[Settlement]) -> list[Discrepancy]:
    """Every cycle that does not add up, which is what a person is shown."""
    return [
        Discrepancy(
            settlement.cycle,
            settlement.cycle.due,
            settlement.paid,
            settlement.reason,
            settlement.discrepancy,
        )
        for settlement in settlements
        if not settlement.balances and not settlement.cycle.is_empty
    ]


__all__ = [
    "OVER",
    "PAYMENT_WINDOW",
    "SETTLED",
    "SHORT",
    "UNCLEAR",
    "UNPAID",
    "BillingError",
    "Cycle",
    "Discrepancy",
    "Settlement",
    "assigned",
    "belongs_to_a_cycle",
    "could_pay",
    "cycle_debited_on",
    "cycles",
    "cycles_for",
    "discrepancies",
    "index_accounts",
    "is_card",
    "payment_hashes",
    "settle",
    "settle_all",
    "without_card_payments",
]
