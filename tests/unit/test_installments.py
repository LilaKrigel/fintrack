"""Tests for fintrack.core.installments (work package S17).

The four cases the build plan asks for are marked as such. The rest are the
edges found while building it, and two of them changed the design: a marker
whose numbers arrive the wrong way round is refused rather than swapped, and
an uneven deal does not survive being stored as an amount and a count.

Every amount here keeps the ledger's sign - negative is money leaving the
account - because that is what the rest of the engine passes around and a
module that quietly flipped it would be found three screens away.
"""

from __future__ import annotations

from datetime import date

import pytest

from fintrack.core.dates import Period
from fintrack.core.identity import identity_hash, normalise_merchant_key
from fintrack.core.installments import (
    MAXIMUM_PAYMENTS,
    MINIMUM_PAYMENTS,
    Charge,
    InstallmentError,
    Marker,
    clean_text,
    find_charges,
    find_marker,
    group_charges,
    infer_plan,
    plans_from_transactions,
    read_installment_field,
)
from fintrack.core.models import InstallmentPlan, Transaction
from fintrack.core.money import Money

ACCOUNT = 7
SOFA = "רהיטי עידן"


def charge(
    number: int,
    total: int,
    amount: str,
    charged: date,
    *,
    bought: date | None = None,
    merchant: str = SOFA,
    account_id: int = ACCOUNT,
) -> Charge:
    """One installment charge as the ledger would hold it."""
    return Charge(
        account_id=account_id,
        merchant_key=normalise_merchant_key(merchant),
        number=number,
        total=total,
        amount=Money.parse(amount),
        charge_date=charged,
        purchase_date=bought or charged,
        description=merchant,
    )


def txn(
    merchant: str,
    amount: str,
    charged: date,
    *,
    bought: date | None = None,
    note: str | None = None,
    account_id: int = ACCOUNT,
) -> Transaction:
    """One transaction as normalisation would have produced it."""
    purchase = bought or charged
    money = Money.parse(amount)
    return Transaction(
        account_id=account_id,
        purchase_date=purchase,
        charge_date=charged,
        amount=money,
        merchant_raw=merchant,
        note=note,
        identity_hash=identity_hash(
            purchase_date=purchase,
            amount=money,
            merchant_raw=merchant,
            account_ref=str(account_id),
        ),
    )


# ---------------------------------------------------------------------------
# Reading the marker
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "number", "total"),
    [
        # -- the build plan's Hebrew case, and the ways issuers write it ----
        ("רהיטי עידן תשלום 3 מתוך 12", 3, 12),
        ("תשלום 3 מתוך 12", 3, 12),
        ("תשלום 3/12", 3, 12),
        ("תשלום 3 מ-12", 3, 12),
        ("תשלום 3 מ 12", 3, 12),
        ("תשלום מס' 3 מתוך 12", 3, 12),
        ("3 מתוך 12 תשלומים", 3, 12),
        ("תשלומים 3/12", 3, 12),
        ("תשלו 3 מתוך 12", 3, 12),
        ("תש' 3/12", 3, 12),
        # Zero padding, which a fixed-width column forces.
        ("תשלום 03 מתוך 06", 3, 6),
        # -- the build plan's English case ---------------------------------
        ("payment 3 of 12", 3, 12),
        ("PAYMENT 3 OF 12", 3, 12),
        ("installment 3 of 12", 3, 12),
        ("instalment 3/12", 3, 12),
        ("pmt 3/12", 3, 12),
        ("3 of 12 payments", 3, 12),
        ("IKEA RISHON payment 3 out of 12", 3, 12),
    ],
)
def test_a_marker_is_read_however_the_issuer_writes_it(text: str, number: int, total: int) -> None:
    marker = find_marker(text)
    assert marker is not None, text
    assert (marker.number, marker.total) == (number, total)


def test_the_invisible_direction_marks_do_not_hide_a_marker() -> None:
    """A Hebrew export is full of them, and they sit anywhere."""
    assert find_marker("‏תשלום‎ 3 מתוך 12‏") == Marker(
        number=3, total=12, text="תשלום 3 מתוך 12", rest=""
    )


@pytest.mark.parametrize(
    "text",
    [
        # **The build plan's false positive.** `3/12` is the third of December.
        "SUPERPHARM 3/12",
        "סופר פארם 3/12",
        "3/12",
        "03/12/2026",
        # A ratio, a size, a branch code - all pairs, none of them deals.
        "חניון תל אביב 2/4",
        "PAUL 1/2 BAGUETTE",
    ],
)
def test_a_pair_of_numbers_with_nothing_to_say_it_is_a_deal_is_not_one(text: str) -> None:
    assert find_marker(text) is None


def test_a_single_payment_is_a_purchase_not_a_plan() -> None:
    """`MINIMUM_PAYMENTS`. Reading `1 of 1` as a deal would wrap an ordinary
    charge in a plan that owes nothing."""
    assert MINIMUM_PAYMENTS == 2
    assert find_marker("תשלום 1 מתוך 1") is None
    assert find_marker("payment 2 of 2") is not None


def test_a_number_too_large_to_be_a_deal_is_not_read_as_one() -> None:
    assert find_marker(f"payment 3 of {MAXIMUM_PAYMENTS}") is not None
    assert find_marker(f"payment 3 of {MAXIMUM_PAYMENTS + 1}") is None


def test_a_marker_whose_numbers_arrive_backwards_is_refused_not_swapped() -> None:
    """Hebrew from a PDF arrives in visual order unless something reverses it,
    and reversed, `תשלום 3 מתוך 12` reads as payment 12 of 3.

    Swapping them back would be the friendly thing to do and the wrong one: it
    would hide a broken extraction behind a plan that looks perfectly fine.
    """
    assert find_marker("תשלום 12 מתוך 3") is None
    assert find_marker("payment 12 of 3") is None


def test_the_marker_is_taken_out_of_the_merchant_name() -> None:
    """Without this the twelve rows of one deal are twelve merchants."""
    first = find_marker("רהיטי עידן תשלום 1 מתוך 12")
    second = find_marker("רהיטי עידן תשלום 2 מתוך 12")
    assert first is not None and second is not None
    assert first.rest == second.rest == "רהיטי עידן"


def test_the_seam_left_by_cutting_the_marker_out_is_tidied() -> None:
    marker = find_marker("IKEA RISHON - payment 3 of 12")
    assert marker is not None
    assert marker.rest == "IKEA RISHON"


def test_a_marker_knows_where_it_is_in_the_deal() -> None:
    marker = find_marker("payment 3 of 12")
    assert marker is not None
    assert marker.remaining_payments == 9
    assert not marker.is_last

    last = find_marker("payment 12 of 12")
    assert last is not None
    assert last.is_last
    assert last.remaining_payments == 0


def test_clean_text_leaves_ordinary_text_alone() -> None:
    assert clean_text("  IKEA   RISHON  ") == "IKEA RISHON"


def test_nothing_is_found_in_nothing() -> None:
    assert find_marker(None) is None
    assert find_marker("") is None
    assert read_installment_field(None) is None


# ---------------------------------------------------------------------------
# A column the file says holds the payment number
# ---------------------------------------------------------------------------


def test_in_the_installments_column_a_bare_pair_is_a_marker() -> None:
    """A column headed `מספר תשלום` has nothing else to put in it."""
    marker = read_installment_field("3/12")
    assert marker is not None
    assert (marker.number, marker.total) == (3, 12)


def test_the_installments_column_still_refuses_what_cannot_be_a_payment() -> None:
    assert read_installment_field("12/3") is None
    assert read_installment_field("1/1") is None
    assert read_installment_field("") is None


def test_the_installments_column_reads_a_spelled_out_marker_too() -> None:
    marker = read_installment_field("תשלום 3 מתוך 12")
    assert marker is not None
    assert (marker.number, marker.total) == (3, 12)


# ---------------------------------------------------------------------------
# Rebuilding the deal
# ---------------------------------------------------------------------------


def test_a_twelve_payment_deal_found_at_payment_three_projects_the_other_eleven() -> None:
    """**The build plan's acceptance case.**

    One row of one statement, and out of it comes the whole deal: what the
    sofa cost, when it was bought, and the nine charges still to come.
    """
    plan = infer_plan([charge(3, 12, "-100.00", date(2026, 11, 10), bought=date(2026, 9, 5))])

    assert plan.total_payments == 12
    assert plan.original_amount == Money.parse("-1200.00")
    assert plan.first_charge_date == date(2026, 9, 10)
    assert plan.last_charge_date == date(2027, 8, 10)

    assert plan.observed_payments == 1
    assert not plan.is_fully_observed
    assert [p.number for p in plan.payments if p.observed] == [3]

    remaining = plan.remaining_at(date(2026, 11, 10))
    assert remaining.payments_left == 9
    assert remaining.payments_made == 3
    assert remaining.amount == Money.parse("-900.00")


def test_the_hebrew_and_the_english_row_rebuild_the_same_deal() -> None:
    """The control for the whole marker layer: one deal, two spellings."""
    hebrew = plans_from_transactions(
        [txn("רהיטי עידן תשלום 3 מתוך 12", "-100.00", date(2026, 11, 10))]
    )
    english = plans_from_transactions(
        [txn("רהיטי עידן payment 3 of 12", "-100.00", date(2026, 11, 10))]
    )
    assert len(hebrew) == len(english) == 1
    assert hebrew[0].payments == english[0].payments
    assert hebrew[0].original_amount == english[0].original_amount


def test_a_deal_seen_midway_projects_backwards_as_well_as_forwards() -> None:
    """**The build plan's "first seen mid-way" case.**

    Payments 5 and 6 are in the ledger. Four charges happened before this
    ledger existed and six have not happened yet, and the plan says which is
    which rather than pretending it saw ten.
    """
    plan = infer_plan(
        [
            charge(5, 10, "-250.00", date(2026, 11, 2)),
            charge(6, 10, "-250.00", date(2026, 12, 2)),
        ]
    )
    assert plan.first_charge_date == date(2026, 7, 2)
    assert plan.last_charge_date == date(2027, 4, 2)
    assert [p.number for p in plan.payments if p.observed] == [5, 6]
    assert plan.observed_payments == 2
    assert plan.original_amount == Money.parse("-2500.00")


def test_an_observed_charge_keeps_its_own_date() -> None:
    """A charge that moved is recorded where it actually landed; only the
    charges nobody has seen are placed by counting months."""
    plan = infer_plan(
        [
            charge(1, 3, "-50.00", date(2026, 1, 10)),
            charge(2, 3, "-50.00", date(2026, 2, 12)),  # a weekend pushed it
        ]
    )
    assert [p.due_date for p in plan.payments] == [
        date(2026, 1, 10),
        date(2026, 2, 12),
        date(2026, 3, 12),
    ]


def test_a_deal_charged_on_the_last_day_of_a_month_does_not_fall_off_february() -> None:
    plan = infer_plan([charge(1, 4, "-25.00", date(2026, 1, 31))])
    assert [p.due_date for p in plan.payments] == [
        date(2026, 1, 31),
        date(2026, 2, 28),
        date(2026, 3, 31),
        date(2026, 4, 30),
    ]


def test_an_uneven_deal_keeps_the_amounts_that_were_actually_charged() -> None:
    """**The build plan's uneven case.** ₪1,000 over three does not divide, so
    one charge is an agora different. The plan records what was charged; it
    does not tidy it into thirds."""
    plan = infer_plan(
        [
            charge(1, 3, "-333.33", date(2026, 1, 2)),
            charge(2, 3, "-333.33", date(2026, 2, 2)),
            charge(3, 3, "-333.34", date(2026, 3, 2)),
        ]
    )
    assert plan.is_fully_observed
    assert [p.amount for p in plan.payments] == [
        Money.parse("-333.33"),
        Money.parse("-333.33"),
        Money.parse("-333.34"),
    ]
    assert plan.original_amount == Money.parse("-1000.00")


def test_the_odd_agora_on_the_first_charge_does_not_become_the_regular_amount() -> None:
    """An Israeli issuer puts what will not divide on the first charge. Two
    charges seen, both once, and the later one is the one to project."""
    plan = infer_plan(
        [
            charge(1, 12, "-100.04", date(2026, 1, 10)),
            charge(2, 12, "-100.00", date(2026, 2, 10)),
        ]
    )
    projected = {p.amount for p in plan.payments if p.is_projected}
    assert projected == {Money.parse("-100.00")}
    assert plan.original_amount == Money.parse("-1200.04")


def test_a_total_built_from_one_charge_is_an_estimate_and_says_so() -> None:
    """₪1,000 over three really cost ₪1,000, but a ledger holding only the two
    regular charges can only reach ₪999.99. The agora is not a bug; claiming
    to be sure of the total would be."""
    partial = infer_plan(
        [
            charge(1, 3, "-333.33", date(2026, 1, 2)),
            charge(2, 3, "-333.33", date(2026, 2, 2)),
        ]
    )
    assert not partial.is_fully_observed
    assert partial.original_amount == Money.parse("-999.99")


# ---------------------------------------------------------------------------
# The three views
# ---------------------------------------------------------------------------


def test_the_purchase_view_puts_the_whole_deal_on_the_day_it_was_bought() -> None:
    """A sofa bought in September is September's decision, whatever the card
    does with it for the next year."""
    plan = infer_plan([charge(3, 12, "-100.00", date(2026, 11, 10), bought=date(2026, 9, 5))])
    purchase = plan.as_purchase()
    assert purchase.on == date(2026, 9, 5)
    assert purchase.amount == Money.parse("-1200.00")


def test_the_cash_flow_view_is_what_the_bank_will_actually_take() -> None:
    plan = infer_plan([charge(3, 12, "-100.00", date(2026, 11, 10), bought=date(2026, 9, 5))])
    assert plan.cash_flow(Period.of_month(2026, 11)) == Money.parse("-100.00")
    assert plan.cash_flow(Period.of_month(2026, 9)) == Money.parse("-100.00")
    assert plan.cash_flow(Period.of_month(2027, 9)) == Money.zero()
    assert plan.cash_flow(Period.of_year(2026)) == Money.parse("-400.00")


def test_the_three_views_agree_with_each_other() -> None:
    """The invariant that keeps a report honest: however the deal is sliced,
    it is the same money."""
    plan = infer_plan([charge(3, 12, "-100.00", date(2026, 11, 10), bought=date(2026, 9, 5))])
    whole = Period(plan.purchase_date, plan.last_charge_date)

    assert plan.as_purchase().amount == plan.original_amount
    assert plan.cash_flow(whole) == plan.original_amount
    assert plan.remaining_at(plan.first_charge_date - (whole.end - whole.start)).amount == (
        plan.original_amount
    )
    assert plan.remaining_at(plan.last_charge_date).amount == Money.zero()


def test_a_charge_due_today_has_already_been_taken() -> None:
    """The money is gone on the charge day, so it is not still owed."""
    plan = infer_plan([charge(1, 3, "-50.00", date(2026, 1, 10))])
    assert plan.remaining_at(date(2026, 1, 9)).payments_left == 3
    assert plan.remaining_at(date(2026, 1, 10)).payments_left == 2
    assert plan.remaining_at(date(2026, 3, 10)).is_settled


def test_the_remaining_view_carries_the_schedule_that_will_clear_it() -> None:
    plan = infer_plan([charge(1, 3, "-50.00", date(2026, 1, 10))])
    remaining = plan.remaining_at(date(2026, 1, 10))
    assert [p.number for p in remaining.schedule] == [2, 3]
    assert [p.due_date for p in remaining.schedule] == [date(2026, 2, 10), date(2026, 3, 10)]
    assert remaining.amount == Money.parse("-100.00")
    assert remaining.as_of == date(2026, 1, 10)


# ---------------------------------------------------------------------------
# Sorting loose charges into deals
# ---------------------------------------------------------------------------


def test_the_month_a_deal_started_means_what_it_says() -> None:
    """`start_month` is only ever compared with another charge's, so an
    off-by-one in it would group exactly as well and still be wrong.

    What pins it is the schedule, which reaches the same month by counting
    backwards with `add_months` instead: the grouping key and the first charge
    of the plan it builds have to agree, or the two halves of this module are
    describing different deals.
    """
    third = charge(3, 12, "-100.00", date(2026, 11, 10))
    first_charge = infer_plan([third]).first_charge_date

    assert first_charge == date(2026, 9, 10)
    assert third.start_month == first_charge.year * 12 + first_charge.month - 1


def test_two_charges_of_one_deal_in_two_months_are_one_plan() -> None:
    plans = group_charges(
        [
            charge(3, 12, "-100.00", date(2026, 11, 10)),
            charge(4, 12, "-100.00", date(2026, 12, 10)),
        ]
    )
    assert len(plans) == 1
    assert plans[0].observed_payments == 2


def test_two_deals_at_one_shop_bought_in_different_months_stay_apart() -> None:
    """The same shop, the same twelve payments, two different sofas. What
    separates them is the month the first charge fell in."""
    plans = group_charges(
        [
            charge(3, 12, "-100.00", date(2026, 11, 10)),
            charge(1, 12, "-250.00", date(2026, 11, 10)),
        ]
    )
    assert len(plans) == 2
    assert [p.first_charge_date for p in plans] == [date(2026, 9, 10), date(2026, 11, 10)]


def test_two_deals_of_different_lengths_stay_apart() -> None:
    plans = group_charges(
        [
            charge(1, 12, "-100.00", date(2026, 11, 10)),
            charge(1, 6, "-100.00", date(2026, 11, 10)),
        ]
    )
    assert {p.total_payments for p in plans} == {6, 12}


def test_two_shops_stay_apart() -> None:
    plans = group_charges(
        [
            charge(1, 3, "-100.00", date(2026, 11, 10)),
            charge(1, 3, "-100.00", date(2026, 11, 10), merchant="IKEA RISHON"),
        ]
    )
    assert len(plans) == 2


def test_the_same_deal_on_two_cards_stays_apart() -> None:
    plans = group_charges(
        [
            charge(1, 3, "-100.00", date(2026, 11, 10)),
            charge(1, 3, "-100.00", date(2026, 11, 10), account_id=ACCOUNT + 1),
        ]
    )
    assert len(plans) == 2


def test_nothing_in_nothing_out() -> None:
    assert group_charges([]) == []
    assert plans_from_transactions([]) == []


# ---------------------------------------------------------------------------
# Charges that cannot be one deal
# ---------------------------------------------------------------------------


def test_a_plan_cannot_be_built_from_no_charges() -> None:
    with pytest.raises(InstallmentError, match="no charges"):
        infer_plan([])


def test_charges_on_two_accounts_are_not_one_deal() -> None:
    with pytest.raises(InstallmentError, match="accounts"):
        infer_plan(
            [
                charge(1, 3, "-100.00", date(2026, 1, 10)),
                charge(2, 3, "-100.00", date(2026, 2, 10), account_id=ACCOUNT + 1),
            ]
        )


def test_charges_that_disagree_on_the_length_are_not_one_deal() -> None:
    with pytest.raises(InstallmentError, match="disagree"):
        infer_plan(
            [
                charge(1, 3, "-100.00", date(2026, 1, 10)),
                charge(2, 6, "-100.00", date(2026, 2, 10)),
            ]
        )


def test_one_payment_charged_two_different_amounts_is_refused() -> None:
    """Re-importing a statement cannot do this - deduplication has already
    run. Two different amounts for payment 2 means something is wrong, and
    guessing which is right would bury it."""
    with pytest.raises(InstallmentError, match="payment 2"):
        infer_plan(
            [
                charge(2, 3, "-100.00", date(2026, 2, 10)),
                charge(2, 3, "-120.00", date(2026, 2, 10)),
            ]
        )


def test_the_same_charge_twice_is_not_a_conflict() -> None:
    plan = infer_plan(
        [
            charge(2, 3, "-100.00", date(2026, 2, 10)),
            charge(2, 3, "-100.00", date(2026, 2, 10)),
        ]
    )
    assert plan.observed_payments == 1


def test_charges_pointing_in_both_directions_are_not_one_deal() -> None:
    """A refund is not a payment of the deal it reverses (work package S26)."""
    with pytest.raises(InstallmentError, match="both directions"):
        infer_plan(
            [
                charge(1, 3, "-100.00", date(2026, 1, 10)),
                charge(2, 3, "100.00", date(2026, 2, 10)),
            ]
        )


def test_a_charge_outside_its_own_deal_cannot_be_built() -> None:
    with pytest.raises(ValueError, match="not a payment"):
        charge(4, 3, "-100.00", date(2026, 1, 10))


# ---------------------------------------------------------------------------
# From the ledger
# ---------------------------------------------------------------------------


def test_a_deal_is_found_in_the_merchant_text_of_a_transaction() -> None:
    plans = plans_from_transactions(
        [
            txn("רהיטי עידן תשלום 1 מתוך 3", "-100.00", date(2026, 1, 10)),
            txn("רהיטי עידן תשלום 2 מתוך 3", "-100.00", date(2026, 2, 10)),
            txn("קפה לנדוור", "-14.00", date(2026, 2, 11)),
        ]
    )
    assert len(plans) == 1
    assert plans[0].merchant_key == normalise_merchant_key(SOFA)
    assert plans[0].observed_payments == 2
    assert plans[0].total_payments == 3


def test_a_deal_is_found_in_the_note_when_the_merchant_text_is_clean() -> None:
    plans = plans_from_transactions(
        [txn("IKEA RISHON", "-100.00", date(2026, 1, 10), note="payment 1 of 3")]
    )
    assert len(plans) == 1
    assert plans[0].total_payments == 3


def test_a_row_that_is_nothing_but_a_marker_still_makes_a_plan() -> None:
    charges = find_charges([txn("תשלום 1 מתוך 3", "-100.00", date(2026, 1, 10))])
    assert len(charges) == 1
    assert charges[0].merchant_key


def test_the_transaction_id_follows_the_charge() -> None:
    """So a screen showing the plan can get back to the rows behind it."""
    rows = find_charges([txn("IKEA payment 1 of 3", "-100.00", date(2026, 1, 10))])
    assert rows[0].transaction_id is None  # unsaved
    assert rows[0].purchase_date == date(2026, 1, 10)


# ---------------------------------------------------------------------------
# Storage
# ---------------------------------------------------------------------------


def test_an_even_deal_survives_being_stored() -> None:
    plan = infer_plan([charge(3, 12, "-100.00", date(2026, 11, 10))])
    assert plan.schedule_survives_storage

    stored = plan.as_model(merchant_id=4)
    assert isinstance(stored, InstallmentPlan)
    assert stored.total_payments == 12
    assert stored.original_amount == Money.parse("-1200.00")
    assert stored.first_charge_date == date(2026, 9, 10)
    assert stored.merchant_id == 4
    assert stored.payment_amounts() == [p.amount for p in plan.payments]
    assert stored.remaining_after(3) == Money.parse("-900.00")


def test_a_deal_whose_odd_agora_is_on_the_last_charge_does_not_survive_storage() -> None:
    """A plan is stored as an amount, a count and a date, and read back as an
    even split with the remainder on the earliest charges. That is not where
    this issuer put it.

    Nothing is lost - the exact amounts are on the transactions - but a screen
    that draws the schedule from the stored plan will be two agorot out, and
    this is how it can know not to.
    """
    plan = infer_plan(
        [
            charge(1, 3, "-333.33", date(2026, 1, 2)),
            charge(2, 3, "-333.33", date(2026, 2, 2)),
            charge(3, 3, "-333.34", date(2026, 3, 2)),
        ]
    )
    assert not plan.schedule_survives_storage
    assert plan.as_model().payment_amounts() != [p.amount for p in plan.payments]
    assert sum(plan.as_model().payment_amounts(), Money.zero()) == plan.original_amount
