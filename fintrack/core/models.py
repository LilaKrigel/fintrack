"""The domain objects, as immutable values that refuse to be wrong.

Every model here is a frozen dataclass that validates itself on construction.
An object that violates an invariant cannot be built at all, so the rest of the
code never has to ask whether its inputs make sense.

The invariants that matter most, and why:

* **Amounts are `Money`**, never `int` and never `float`. A bare number has no
  units, and a float has no exactness.
* **Splits sum to their parent exactly.** A pharmacy receipt divided across
  three categories must still be the same receipt.
* **A transfer's two legs sum to zero**, across two different accounts. This is
  what stops money moved between your own accounts being reported as spending.
* **Both dates are present** on every transaction, with a flag recording when
  the source only gave one.

Models carry ids as plain integers rather than object references. Resolving
them is the repository's job (S07); keeping these objects free of lazy loading
is what lets every calculation in `core` be tested with made-up values.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, datetime
from enum import StrEnum
from typing import Any

from fintrack.core.money import Money

# ---------------------------------------------------------------------------
# Enumerations
# ---------------------------------------------------------------------------


class AccountKind(StrEnum):
    CHECKING = "checking"
    SAVINGS = "savings"
    CARD = "card"
    CASH = "cash"
    LOAN = "loan"
    INVESTMENT = "investment"
    PENSION = "pension"
    PROPERTY = "property"
    OTHER = "other"

    @property
    def is_liability(self) -> bool:
        """Kinds whose positive balance is money owed, not money held."""
        return self in {AccountKind.CARD, AccountKind.LOAN}

    @property
    def is_asset(self) -> bool:
        return not self.is_liability


class CategoryKind(StrEnum):
    EXPENSE = "expense"
    INCOME = "income"
    TRANSFER = "transfer"


class TransactionStatus(StrEnum):
    CONFIRMED = "confirmed"
    PENDING = "pending"
    SCHEDULED = "scheduled"


class CategorySource(StrEnum):
    """How a category came to be set - always shown, never hidden."""

    USER = "user"
    RULE = "rule"
    MERCHANT = "merchant"
    LEARNED = "learned"


class RuleField(StrEnum):
    MERCHANT = "merchant"
    NOTE = "note"
    RAW = "raw"


class RuleMatch(StrEnum):
    CONTAINS = "contains"
    EQUALS = "equals"
    REGEX = "regex"


class BalanceSource(StrEnum):
    STATEMENT = "statement"
    USER = "user"


class BudgetPeriod(StrEnum):
    MONTH = "month"
    YEAR = "year"


# ---------------------------------------------------------------------------
# Shared validation
# ---------------------------------------------------------------------------


def _require_money(value: Any, field_name: str) -> None:
    if not isinstance(value, Money):
        raise TypeError(
            f"{field_name} must be Money, not {type(value).__name__}. "
            "Money is integer agorot; a bare number has no units and a float has no exactness."
        )


def _require_currency(value: str, field_name: str) -> None:
    if not isinstance(value, str) or len(value) != 3 or not value.isalpha():
        raise ValueError(f"{field_name} must be a three-letter currency code, got {value!r}")


def _require_text(value: str, field_name: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must not be empty")


# ---------------------------------------------------------------------------
# People, accounts, classification
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Profile:
    """A member of the household."""

    name: str
    id: int | None = None
    color: str | None = None
    display_order: int = 0

    def __post_init__(self) -> None:
        _require_text(self.name, "name")


@dataclass(frozen=True, slots=True)
class Account:
    name: str
    kind: AccountKind
    opening_date: date
    opening_balance: Money = field(default_factory=Money.zero)
    id: int | None = None
    profile_id: int | None = None
    institution: str | None = None
    currency: str = "ILS"
    charge_day: int | None = None
    is_closed: bool = False
    display_order: int = 0

    def __post_init__(self) -> None:
        _require_text(self.name, "name")
        _require_money(self.opening_balance, "opening_balance")
        _require_currency(self.currency, "currency")
        if not isinstance(self.kind, AccountKind):
            raise TypeError(f"kind must be an AccountKind, got {type(self.kind).__name__}")
        if self.charge_day is not None and not 1 <= self.charge_day <= 31:
            raise ValueError(f"charge_day must be 1-31, got {self.charge_day}")
        if self.charge_day is not None and self.kind is not AccountKind.CARD:
            raise ValueError("only a card account has a charge day")


@dataclass(frozen=True, slots=True)
class Category:
    name: str
    kind: CategoryKind
    id: int | None = None
    parent_id: int | None = None
    icon: str | None = None
    color: str | None = None
    display_order: int = 0

    def __post_init__(self) -> None:
        _require_text(self.name, "name")
        if not isinstance(self.kind, CategoryKind):
            raise TypeError(f"kind must be a CategoryKind, got {type(self.kind).__name__}")
        if self.parent_id is not None and self.parent_id == self.id:
            raise ValueError("a category cannot be its own parent")


@dataclass(frozen=True, slots=True)
class Merchant:
    display_name: str
    normalized_key: str
    id: int | None = None
    default_category_id: int | None = None

    def __post_init__(self) -> None:
        _require_text(self.display_name, "display_name")
        _require_text(self.normalized_key, "normalized_key")


@dataclass(frozen=True, slots=True)
class Tag:
    name: str
    id: int | None = None
    color: str | None = None

    def __post_init__(self) -> None:
        _require_text(self.name, "name")


@dataclass(frozen=True, slots=True)
class Rule:
    """A user's own categorisation rule. Tried before anything automatic."""

    field: RuleField
    match: RuleMatch
    pattern: str
    id: int | None = None
    priority: int = 0
    amount_min: Money | None = None
    amount_max: Money | None = None
    account_id: int | None = None
    set_category_id: int | None = None
    set_merchant_id: int | None = None
    set_tag_id: int | None = None
    enabled: bool = True

    def __post_init__(self) -> None:
        _require_text(self.pattern, "pattern")
        for name, value in (("amount_min", self.amount_min), ("amount_max", self.amount_max)):
            if value is not None:
                _require_money(value, name)
        if (
            self.amount_min is not None
            and self.amount_max is not None
            and self.amount_min > self.amount_max
        ):
            raise ValueError("amount_min cannot be above amount_max")
        if (self.set_category_id, self.set_merchant_id, self.set_tag_id) == (None, None, None):
            raise ValueError("a rule that sets nothing would do nothing")


# ---------------------------------------------------------------------------
# The ledger
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Split:
    """Part of a transaction belonging to a different category."""

    amount: Money
    category_id: int | None = None
    id: int | None = None
    transaction_id: int | None = None
    note: str | None = None

    def __post_init__(self) -> None:
        _require_money(self.amount, "amount")


@dataclass(frozen=True, slots=True)
class Transaction:
    """One row of the ledger.

    `amount` is signed: negative means money left the account.
    """

    account_id: int
    purchase_date: date
    charge_date: date
    amount: Money
    merchant_raw: str
    identity_hash: str

    id: int | None = None
    occurrence_index: int = 0
    dates_are_same_source: bool = False

    currency: str = "ILS"
    original_amount: Money | None = None
    original_currency: str | None = None

    merchant_id: int | None = None
    category_id: int | None = None
    note: str | None = None
    status: TransactionStatus = TransactionStatus.CONFIRMED

    transfer_id: int | None = None
    installment_id: int | None = None
    installment_number: int | None = None
    billing_cycle_id: int | None = None
    refund_of_txn_id: int | None = None

    import_id: int | None = None
    source_row: int | None = None

    category_source: CategorySource | None = None
    confidence: int | None = None

    splits: tuple[Split, ...] = ()
    tags: frozenset[str] = frozenset()
    created_at: datetime | None = None

    def __post_init__(self) -> None:
        _require_money(self.amount, "amount")
        _require_currency(self.currency, "currency")
        _require_text(self.merchant_raw, "merchant_raw")
        _require_text(self.identity_hash, "identity_hash")

        if self.original_amount is not None:
            _require_money(self.original_amount, "original_amount")
            if self.original_currency is None:
                raise ValueError("an original amount needs its original currency")
        if self.original_currency is not None:
            _require_currency(self.original_currency, "original_currency")

        if self.occurrence_index < 0:
            raise ValueError("occurrence_index cannot be negative")
        if self.confidence is not None and not 0 <= self.confidence <= 100:
            raise ValueError(f"confidence must be 0-100, got {self.confidence}")
        if self.installment_number is not None and self.installment_number < 1:
            raise ValueError("installment_number starts at 1")

        if self.splits:
            total = sum((s.amount for s in self.splits), Money.zero())
            if total != self.amount:
                raise ValueError(
                    f"splits total {total} but the transaction is {self.amount}. "
                    "A split receipt must still be the same receipt."
                )

    # -- questions ---------------------------------------------------------

    @property
    def is_expense(self) -> bool:
        return self.amount.is_negative

    @property
    def is_income(self) -> bool:
        return self.amount.is_positive

    @property
    def is_transfer(self) -> bool:
        """Transfers are neither income nor expense in any report."""
        return self.transfer_id is not None

    @property
    def is_split(self) -> bool:
        return bool(self.splits)

    @property
    def is_foreign_currency(self) -> bool:
        return self.original_currency is not None and self.original_currency != self.currency

    @property
    def was_categorised_automatically(self) -> bool:
        return self.category_source is not None and self.category_source != CategorySource.USER

    def dates_differ(self) -> bool:
        """True when the purchase and the debit fall on different days."""
        return self.purchase_date != self.charge_date

    def with_category(
        self, category_id: int | None, source: CategorySource, confidence: int | None = None
    ) -> Transaction:
        """A copy with a different category. The original is untouched."""
        return replace(self, category_id=category_id, category_source=source, confidence=confidence)

    def with_splits(self, splits: tuple[Split, ...]) -> Transaction:
        """A copy with these splits, validated to sum back to the amount."""
        return replace(self, splits=splits)


@dataclass(frozen=True, slots=True)
class Transfer:
    """Two legs of one movement between the user's own accounts."""

    out_txn_id: int
    in_txn_id: int
    id: int | None = None
    confidence: int = 0
    confirmed: bool = False

    def __post_init__(self) -> None:
        if self.out_txn_id == self.in_txn_id:
            raise ValueError("a transfer needs two different transactions")
        if not 0 <= self.confidence <= 100:
            raise ValueError(f"confidence must be 0-100, got {self.confidence}")

    @classmethod
    def from_legs(
        cls,
        out_txn: Transaction,
        in_txn: Transaction,
        *,
        confidence: int = 0,
        confirmed: bool = False,
    ) -> Transfer:
        """Build from the two transactions, checking they really are a pair.

        This is where the invariant that keeps reports honest is enforced: the
        legs must cancel out, and they must be on different accounts. Without
        it, moving ₪5,000 to savings looks like ₪5,000 of spending.
        """
        check_transfer_legs(out_txn, in_txn)
        if out_txn.id is None or in_txn.id is None:
            raise ValueError("both legs must be saved before they can be linked")
        return cls(
            out_txn_id=out_txn.id,
            in_txn_id=in_txn.id,
            confidence=confidence,
            confirmed=confirmed,
        )


def check_transfer_legs(out_txn: Transaction, in_txn: Transaction) -> None:
    """Raise unless these two transactions are a valid transfer pair."""
    if out_txn.account_id == in_txn.account_id:
        raise ValueError("a transfer moves money between two different accounts")
    if out_txn.amount + in_txn.amount != Money.zero():
        raise ValueError(
            f"transfer legs must cancel out: {out_txn.amount} and {in_txn.amount} "
            f"leave {out_txn.amount + in_txn.amount}"
        )
    if not out_txn.amount.is_negative:
        raise ValueError("the outgoing leg must be negative")
    if out_txn.currency != in_txn.currency:
        raise ValueError("a transfer cannot change currency between its legs")


# ---------------------------------------------------------------------------
# Cards, installments, budgets, reconciliation
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class BillingCycleRecord:
    """A card statement period as stored."""

    account_id: int
    cycle_start: date
    cycle_end: date
    charge_date: date
    total: Money = field(default_factory=Money.zero)
    id: int | None = None
    paid_by_txn_id: int | None = None

    def __post_init__(self) -> None:
        _require_money(self.total, "total")
        if self.cycle_end < self.cycle_start:
            raise ValueError("a billing cycle cannot end before it starts")


@dataclass(frozen=True, slots=True)
class InstallmentPlan:
    """A payments deal: one purchase, several charges, a remaining debt."""

    account_id: int
    original_amount: Money
    total_payments: int
    first_charge_date: date
    id: int | None = None
    merchant_id: int | None = None
    description: str | None = None

    def __post_init__(self) -> None:
        _require_money(self.original_amount, "original_amount")
        if self.total_payments < 1:
            raise ValueError("an installment plan has at least one payment")

    def payment_amounts(self) -> list[Money]:
        """What each payment is, losing nothing to rounding."""
        return self.original_amount.split_evenly(self.total_payments)

    def remaining_after(self, payments_made: int) -> Money:
        """The debt still outstanding - what belongs on the balance sheet."""
        if not 0 <= payments_made <= self.total_payments:
            raise ValueError(f"payments_made must be 0-{self.total_payments}")
        amounts = self.payment_amounts()
        return sum(amounts[payments_made:], Money.zero())


@dataclass(frozen=True, slots=True)
class Budget:
    category_id: int
    period: BudgetPeriod
    period_start: date
    amount: Money
    id: int | None = None
    rollover: bool = False

    def __post_init__(self) -> None:
        _require_money(self.amount, "amount")
        if self.amount.is_negative:
            raise ValueError("a budget cannot be negative")


@dataclass(frozen=True, slots=True)
class BalanceAssertion:
    """What a statement said the balance was on a given day."""

    account_id: int
    as_of: date
    balance: Money
    source: BalanceSource = BalanceSource.STATEMENT
    id: int | None = None

    def __post_init__(self) -> None:
        _require_money(self.balance, "balance")


@dataclass(frozen=True, slots=True)
class ImportBatch:
    """One import of one file: the unit of undo."""

    file_name: str
    file_hash: str
    imported_at: datetime
    id: int | None = None
    template_id: str | None = None
    row_count: int = 0
    committed: bool = False

    def __post_init__(self) -> None:
        _require_text(self.file_name, "file_name")
        _require_text(self.file_hash, "file_hash")
        if self.row_count < 0:
            raise ValueError("row_count cannot be negative")
