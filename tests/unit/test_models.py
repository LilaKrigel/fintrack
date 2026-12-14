"""Tests for fintrack.core.models (work package S04)."""

from __future__ import annotations

import dataclasses
from datetime import date, datetime

import pytest

from fintrack.core.models import (
    Account,
    AccountKind,
    BalanceAssertion,
    BillingCycleRecord,
    Budget,
    BudgetPeriod,
    Category,
    CategoryKind,
    CategorySource,
    ImportBatch,
    InstallmentPlan,
    Merchant,
    Profile,
    Rule,
    RuleField,
    RuleMatch,
    Split,
    Tag,
    Transaction,
    TransactionStatus,
    Transfer,
    check_transfer_legs,
)
from fintrack.core.money import Money


def txn(**overrides: object) -> Transaction:
    """A valid transaction; override only what a test is about."""
    base: dict[str, object] = {
        "account_id": 1,
        "purchase_date": date(2026, 11, 20),
        "charge_date": date(2026, 12, 10),
        "amount": Money.parse("-31.25"),
        "merchant_raw": "SUPER-PHARM 042 REHOVOT",
        "identity_hash": "abc123",
    }
    base.update(overrides)
    return Transaction(**base)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Money is required everywhere money is meant
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad", [100, 1.5, "100", None])
def test_a_transaction_amount_must_be_money(bad: object) -> None:
    with pytest.raises(TypeError, match="must be Money"):
        txn(amount=bad)


def test_the_error_explains_why() -> None:
    with pytest.raises(TypeError, match="integer agorot"):
        txn(amount=100)


@pytest.mark.parametrize(
    ("model", "kwargs"),
    [
        (
            Account,
            {
                "name": "A",
                "kind": AccountKind.CHECKING,
                "opening_date": date(2026, 1, 1),
                "opening_balance": 100,
            },
        ),
        (Split, {"amount": 100}),
        (
            Budget,
            {
                "category_id": 1,
                "period": BudgetPeriod.MONTH,
                "period_start": date(2026, 1, 1),
                "amount": 100,
            },
        ),
        (BalanceAssertion, {"account_id": 1, "as_of": date(2026, 1, 1), "balance": 100}),
    ],
)
def test_every_money_field_refuses_a_bare_number(model: type, kwargs: dict[str, object]) -> None:
    with pytest.raises(TypeError, match="must be Money"):
        model(**kwargs)


# ---------------------------------------------------------------------------
# Immutability
# ---------------------------------------------------------------------------


def test_models_are_frozen() -> None:
    transaction = txn()
    with pytest.raises(dataclasses.FrozenInstanceError):
        transaction.amount = Money.zero()  # type: ignore[misc]


def test_with_category_returns_a_copy() -> None:
    original = txn()
    changed = original.with_category(7, CategorySource.RULE, confidence=90)
    assert original.category_id is None
    assert changed.category_id == 7
    assert changed.category_source is CategorySource.RULE
    assert changed.confidence == 90


# ---------------------------------------------------------------------------
# Splits must sum to their parent
# ---------------------------------------------------------------------------


def test_splits_that_sum_correctly_are_accepted() -> None:
    amount = Money.parse("-100.01")
    parts = tuple(Split(amount=p, category_id=i) for i, p in enumerate(amount.split_evenly(3)))
    transaction = txn(amount=amount, splits=parts)
    assert transaction.is_split
    assert sum((s.amount for s in transaction.splits), Money.zero()) == amount


def test_splits_that_do_not_sum_are_refused() -> None:
    with pytest.raises(ValueError, match="splits total"):
        txn(
            amount=Money.parse("-100.00"),
            splits=(Split(amount=Money.parse("-50.00")), Split(amount=Money.parse("-49.99"))),
        )


def test_a_split_off_by_one_agora_is_refused() -> None:
    """The whole point: 'close enough' is not good enough."""
    with pytest.raises(ValueError, match="splits total"):
        txn(
            amount=Money.parse("-100.00"),
            splits=(Split(amount=Money.parse("-50.00")), Split(amount=Money.parse("-50.01"))),
        )


def test_no_splits_is_fine() -> None:
    assert not txn().is_split


# ---------------------------------------------------------------------------
# Transfers must cancel out
# ---------------------------------------------------------------------------


def test_a_valid_transfer_pair() -> None:
    out_leg = txn(id=1, account_id=1, amount=Money.parse("-5000.00"))
    in_leg = txn(id=2, account_id=2, amount=Money.parse("5000.00"))
    transfer = Transfer.from_legs(out_leg, in_leg, confidence=95)
    assert (transfer.out_txn_id, transfer.in_txn_id) == (1, 2)
    assert transfer.confidence == 95


def test_legs_that_do_not_cancel_are_refused() -> None:
    """₪5,000 out and ₪4,950 in is a transfer with a fee, not a matched pair.
    It must be offered for review, never matched silently."""
    out_leg = txn(id=1, account_id=1, amount=Money.parse("-5000.00"))
    in_leg = txn(id=2, account_id=2, amount=Money.parse("4950.00"))
    with pytest.raises(ValueError, match="must cancel out"):
        check_transfer_legs(out_leg, in_leg)


def test_legs_on_the_same_account_are_refused() -> None:
    out_leg = txn(id=1, account_id=1, amount=Money.parse("-100.00"))
    in_leg = txn(id=2, account_id=1, amount=Money.parse("100.00"))
    with pytest.raises(ValueError, match="two different accounts"):
        check_transfer_legs(out_leg, in_leg)


def test_the_outgoing_leg_must_be_negative() -> None:
    a = txn(id=1, account_id=1, amount=Money.parse("100.00"))
    b = txn(id=2, account_id=2, amount=Money.parse("-100.00"))
    with pytest.raises(ValueError, match="outgoing leg"):
        check_transfer_legs(a, b)


def test_a_transfer_cannot_change_currency() -> None:
    out_leg = txn(id=1, account_id=1, amount=Money.parse("-100.00"), currency="ILS")
    in_leg = txn(id=2, account_id=2, amount=Money.parse("100.00"), currency="USD")
    with pytest.raises(ValueError, match="currency"):
        check_transfer_legs(out_leg, in_leg)


def test_unsaved_legs_cannot_be_linked() -> None:
    out_leg = txn(account_id=1, amount=Money.parse("-100.00"))
    in_leg = txn(account_id=2, amount=Money.parse("100.00"))
    with pytest.raises(ValueError, match="saved"):
        Transfer.from_legs(out_leg, in_leg)


def test_a_transfer_cannot_link_a_transaction_to_itself() -> None:
    with pytest.raises(ValueError, match="two different transactions"):
        Transfer(out_txn_id=1, in_txn_id=1)


def test_a_transfer_is_neither_income_nor_expense() -> None:
    assert txn(transfer_id=5).is_transfer


# ---------------------------------------------------------------------------
# Other transaction invariants
# ---------------------------------------------------------------------------


def test_sign_decides_income_or_expense() -> None:
    assert txn(amount=Money.parse("-50.00")).is_expense
    assert txn(amount=Money.parse("50.00")).is_income


def test_the_two_dates_are_both_kept() -> None:
    transaction = txn()
    assert transaction.purchase_date == date(2026, 11, 20)
    assert transaction.charge_date == date(2026, 12, 10)
    assert transaction.dates_differ()


def test_a_single_source_date_is_recorded_as_such() -> None:
    """So a report can say the precision is not there, rather than imply it."""
    same = date(2026, 11, 20)
    transaction = txn(purchase_date=same, charge_date=same, dates_are_same_source=True)
    assert transaction.dates_are_same_source
    assert not transaction.dates_differ()


def test_foreign_currency_needs_its_currency() -> None:
    with pytest.raises(ValueError, match="original currency"):
        txn(original_amount=Money.parse("30.00"))


def test_foreign_currency_pair_is_accepted() -> None:
    transaction = txn(original_amount=Money.parse("30.00"), original_currency="USD")
    assert transaction.is_foreign_currency


@pytest.mark.parametrize("bad", ["IL", "SHEKEL", "12A", ""])
def test_bad_currency_codes_are_refused(bad: str) -> None:
    with pytest.raises(ValueError, match="currency code"):
        txn(currency=bad)


@pytest.mark.parametrize("bad", [-1, 101])
def test_confidence_must_be_a_percentage(bad: int) -> None:
    with pytest.raises(ValueError, match="confidence"):
        txn(confidence=bad)


def test_merchant_text_cannot_be_empty() -> None:
    with pytest.raises(ValueError, match="merchant_raw"):
        txn(merchant_raw="   ")


def test_occurrence_index_cannot_be_negative() -> None:
    with pytest.raises(ValueError, match="occurrence_index"):
        txn(occurrence_index=-1)


def test_automatic_categorisation_is_visible() -> None:
    assert txn(category_source=CategorySource.LEARNED).was_categorised_automatically
    assert not txn(category_source=CategorySource.USER).was_categorised_automatically
    assert not txn().was_categorised_automatically


def test_default_status_is_confirmed() -> None:
    assert txn().status is TransactionStatus.CONFIRMED


# ---------------------------------------------------------------------------
# Accounts
# ---------------------------------------------------------------------------


def test_account_kinds_know_whether_they_are_debts() -> None:
    assert AccountKind.CARD.is_liability
    assert AccountKind.LOAN.is_liability
    assert AccountKind.CHECKING.is_asset
    assert AccountKind.PROPERTY.is_asset


def test_only_a_card_has_a_charge_day() -> None:
    Account(name="Visa", kind=AccountKind.CARD, opening_date=date(2026, 1, 1), charge_day=10)
    with pytest.raises(ValueError, match="only a card"):
        Account(
            name="Current",
            kind=AccountKind.CHECKING,
            opening_date=date(2026, 1, 1),
            charge_day=10,
        )


@pytest.mark.parametrize("bad", [0, 32])
def test_an_impossible_charge_day_is_refused(bad: int) -> None:
    with pytest.raises(ValueError, match="charge_day"):
        Account(name="Visa", kind=AccountKind.CARD, opening_date=date(2026, 1, 1), charge_day=bad)


def test_an_account_needs_a_name() -> None:
    with pytest.raises(ValueError, match="name"):
        Account(name="", kind=AccountKind.CHECKING, opening_date=date(2026, 1, 1))


def test_account_kind_must_be_the_enum() -> None:
    with pytest.raises(TypeError, match="AccountKind"):
        Account(name="A", kind="checking", opening_date=date(2026, 1, 1))  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Installments
# ---------------------------------------------------------------------------


def test_installment_payments_lose_nothing() -> None:
    """A ₪3,600 sofa over 12 payments, and an awkward amount over 7."""
    plan = InstallmentPlan(
        account_id=1,
        original_amount=Money.parse("-3600.00"),
        total_payments=12,
        first_charge_date=date(2026, 1, 10),
    )
    payments = plan.payment_amounts()
    assert len(payments) == 12
    assert sum(p.agorot for p in payments) == -360000
    assert all(p.agorot == -30000 for p in payments)


def test_installment_payments_that_do_not_divide_evenly() -> None:
    plan = InstallmentPlan(
        account_id=1,
        original_amount=Money.parse("-100.01"),
        total_payments=7,
        first_charge_date=date(2026, 1, 10),
    )
    assert sum(p.agorot for p in plan.payment_amounts()) == -10001


def test_remaining_debt_after_some_payments() -> None:
    """The number that belongs on the balance sheet."""
    plan = InstallmentPlan(
        account_id=1,
        original_amount=Money.parse("-3600.00"),
        total_payments=12,
        first_charge_date=date(2026, 1, 10),
    )
    assert plan.remaining_after(3) == Money.parse("-2700.00")
    assert plan.remaining_after(0) == Money.parse("-3600.00")
    assert plan.remaining_after(12) == Money.zero()


def test_remaining_debt_rejects_impossible_counts() -> None:
    plan = InstallmentPlan(
        account_id=1,
        original_amount=Money.parse("-100.00"),
        total_payments=4,
        first_charge_date=date(2026, 1, 10),
    )
    for bad in (-1, 5):
        with pytest.raises(ValueError, match="payments_made"):
            plan.remaining_after(bad)


def test_a_plan_needs_at_least_one_payment() -> None:
    with pytest.raises(ValueError, match="at least one payment"):
        InstallmentPlan(
            account_id=1,
            original_amount=Money.parse("-100.00"),
            total_payments=0,
            first_charge_date=date(2026, 1, 10),
        )


# ---------------------------------------------------------------------------
# Everything else
# ---------------------------------------------------------------------------


def test_a_rule_that_sets_nothing_is_refused() -> None:
    with pytest.raises(ValueError, match="would do nothing"):
        Rule(field=RuleField.MERCHANT, match=RuleMatch.CONTAINS, pattern="PHARM")


def test_a_rule_with_a_backwards_amount_range_is_refused() -> None:
    with pytest.raises(ValueError, match="amount_min"):
        Rule(
            field=RuleField.MERCHANT,
            match=RuleMatch.CONTAINS,
            pattern="x",
            set_category_id=1,
            amount_min=Money.parse("100.00"),
            amount_max=Money.parse("10.00"),
        )


def test_a_budget_cannot_be_negative() -> None:
    with pytest.raises(ValueError, match="cannot be negative"):
        Budget(
            category_id=1,
            period=BudgetPeriod.MONTH,
            period_start=date(2026, 1, 1),
            amount=Money.parse("-100.00"),
        )


def test_a_billing_cycle_cannot_end_before_it_starts() -> None:
    with pytest.raises(ValueError, match="cannot end before"):
        BillingCycleRecord(
            account_id=1,
            cycle_start=date(2026, 12, 10),
            cycle_end=date(2026, 11, 11),
            charge_date=date(2026, 12, 10),
        )


def test_simple_models_validate_their_names() -> None:
    for build in (
        lambda: Profile(name=""),
        lambda: Tag(name="  "),
        lambda: Category(name="", kind=CategoryKind.EXPENSE),
        lambda: Merchant(display_name="", normalized_key="x"),
    ):
        with pytest.raises(ValueError):
            build()


def test_a_category_cannot_be_its_own_parent() -> None:
    with pytest.raises(ValueError, match="own parent"):
        Category(id=3, parent_id=3, name="Food", kind=CategoryKind.EXPENSE)


def test_import_batch_validates() -> None:
    batch = ImportBatch(
        file_name="leumi.xlsx", file_hash="deadbeef", imported_at=datetime(2026, 12, 14, 10, 0)
    )
    assert not batch.committed
    with pytest.raises(ValueError, match="row_count"):
        ImportBatch(
            file_name="a",
            file_hash="b",
            imported_at=datetime(2026, 12, 14, 10, 0),
            row_count=-1,
        )
