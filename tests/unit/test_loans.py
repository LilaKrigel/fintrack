"""Tests for loans and mortgages (work package S36).

The build plan asks for four: standard amortisation against known
values, a CPI-linked track with a rising and falling index, a
lump-sum repayment, and a rate change on a variable track.

**The plan also says this package is not accepted until a schedule has
been checked against a real lender statement, and that has not
happened.** No statement was available, and none may be put in the
repository. What is here instead is the strongest substitute that can
be built without one:

* the closed-form payment asserted against three published figures a
  reader can look up - 100,000 at 6 % over 30 years is 599.55, 200,000
  at 5 % over 30 years is 1,073.64, and 1,000,000 at 4 % over 25 years
  is 5,278.37;
* a two-month loan worked out on paper in full, every line of it;
* and three invariants asserted over every track, method and rate -
  principal repaid sums to the principal borrowed, the last closing
  balance is exactly zero, and each payment is its own interest plus
  its own principal.

Those catch an amortisation that is wrong. They cannot catch one that
is right in a different way from a particular lender's, which is what
the statement check is for.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from itertools import pairwise

import pytest

from fintrack.core.loans import (
    MAX_MONTHS,
    MONTHS_IN_YEAR,
    LoanError,
    Method,
    Mortgage,
    Payment,
    Strategy,
    Track,
    TrackKind,
    annuity_payment,
    balance_at,
    index_factor,
    monthly_rate,
    months_to_clear,
    payment_in,
    rate_on,
    repay_early,
    schedule,
    total_indexation,
    total_interest,
    total_paid,
    total_principal,
)
from fintrack.core.money import Money

M = Money.parse
D = Decimal

START = date(2026, 1, 10)


def a_track(
    principal: str = "1000000",
    *,
    rate: str = "0.04",
    months: int = 300,
    kind: TrackKind = TrackKind.FIXED_UNLINKED,
    method: Method = Method.SPITZER,
    changes: dict[int, Decimal] | None = None,
    index: dict[int, Decimal] | None = None,
    base: str = "100",
    name: str = "Track",
) -> Track:
    return Track(
        name=name,
        kind=kind,
        principal=M(principal),
        annual_rate=D(rate),
        months=months,
        first_payment=START,
        method=method,
        rate_changes=changes or {},
        index=index or {},
        base_index=D(base),
    )


# ---------------------------------------------------------------------------
# Published figures
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("principal", "rate", "months", "expected"),
    [
        # Figures a reader can look up in any amortisation table.
        ("100000", "0.06", 360, "599.55"),
        ("200000", "0.05", 360, "1073.64"),
        ("1000000", "0.04", 300, "5278.37"),
        ("1000000", "0.03", 360, "4216.04"),
    ],
)
def test_the_payment_matches_a_published_figure(
    principal: str, rate: str, months: int, expected: str
) -> None:
    assert annuity_payment(M(principal), monthly_rate(D(rate)), months) == M(expected)


def test_the_monthly_rate_is_a_twelfth_of_the_annual_one() -> None:
    """Simple division, not the twelfth root of the compound: that is
    how a lender quotes it and how a statement charges it."""
    assert monthly_rate(D("0.12")) == D("0.01")
    assert MONTHS_IN_YEAR == 12


def test_a_rate_of_nothing_divides_the_principal_by_the_term() -> None:
    """The formula cannot compute it and a person can."""
    assert annuity_payment(M("1200"), D(0), 12) == M("100")


def test_a_payment_at_no_interest_rounds_up() -> None:
    """Rounding down would leave the last payment larger than the rest,
    which is the wrong way round on a statement."""
    assert annuity_payment(M("1000"), D(0), 3) == M("333.34")


@pytest.mark.parametrize(
    ("principal", "rate", "months", "message"),
    [
        ("1000", "0.05", 0, "at least one month"),
        ("1000", "0.05", MAX_MONTHS + 1, "longer than this models"),
        ("0", "0.05", 12, "positive amount"),
    ],
)
def test_a_payment_that_cannot_be_computed(
    principal: str, rate: str, months: int, message: str
) -> None:
    with pytest.raises(LoanError, match=message):
        annuity_payment(M(principal), D(rate), months)


def test_a_negative_rate_is_not_a_mortgage() -> None:
    with pytest.raises(LoanError, match="negative interest rate"):
        monthly_rate(D("-0.01"))


# ---------------------------------------------------------------------------
# A schedule worked out on paper
# ---------------------------------------------------------------------------

#   1,200 at 12 % a year over two months. The monthly rate is 1 %.
#   Payment = 1200 x 0.01 / (1 - 1.01^-2) = 609.0149... -> 609.01
#
#   #1  opening 1,200.00  interest 12.00  principal 597.01  closing 602.99
#   #2  opening   602.99  interest  6.03  principal 602.99  closing   0.00
#       (the last payment is 609.02, absorbing the agora the rounding left)
#
#   Interest 18.03, paid 1,218.03.


def a_worked_loan(method: Method = Method.SPITZER) -> Track:
    return a_track("1200", rate="0.12", months=2, method=method)


def test_the_worked_schedule_line_by_line() -> None:
    first, second = schedule(a_worked_loan())

    assert first.opening == M("1200")
    assert first.amount == M("609.01")
    assert first.interest == M("12")
    assert first.principal == M("597.01")
    assert first.closing == M("602.99")

    assert second.opening == M("602.99")
    assert second.interest == M("6.03")
    assert second.principal == M("602.99")
    assert second.closing == M("0")


def test_the_last_payment_absorbs_the_rounding() -> None:
    """A loan that ends owing an agora is not a loan, and lenders do
    exactly this."""
    first, second = schedule(a_worked_loan())
    assert second.amount == M("609.02")
    assert second.amount != first.amount
    assert second.closing == M("0")


def test_the_worked_totals() -> None:
    payments = schedule(a_worked_loan())
    assert total_interest(payments) == M("18.03")
    assert total_paid(payments) == M("1218.03")
    assert total_principal(payments) == M("1200")


def test_the_worked_schedule_on_equal_principal() -> None:
    """600 of principal each month, so the payment falls and the loan
    costs three agorot less."""
    first, second = schedule(a_worked_loan(Method.EQUAL_PRINCIPAL))

    assert first.principal == second.principal == M("600")
    assert first.amount == M("612")
    assert second.amount == M("606")
    assert total_interest([first, second]) == M("18")


def test_the_dates_run_monthly_from_the_first_payment() -> None:
    payments = schedule(a_track("1200", rate="0.12", months=3))
    assert [item.due for item in payments] == [
        date(2026, 1, 10),
        date(2026, 2, 10),
        date(2026, 3, 10),
    ]
    assert a_track("1200", rate="0.12", months=3).last_payment == date(2026, 3, 10)


# ---------------------------------------------------------------------------
# The invariants
# ---------------------------------------------------------------------------

EVERY_TRACK = [
    a_track("1000000", rate="0.04", months=300),
    a_track("1000000", rate="0.04", months=300, method=Method.EQUAL_PRINCIPAL),
    a_track("1200", rate="0.12", months=2),
    a_track("1200", rate="0", months=7),
    a_track("333333.33", rate="0.0333", months=97),
    a_track("1", rate="0.05", months=1),
    a_track("500000", rate="0.031", months=240, changes={60: D("0.045"), 120: D("0.02")}),
    a_track(
        "400000",
        rate="0.028",
        months=120,
        kind=TrackKind.FIXED_LINKED,
        index={12: D("103.2"), 24: D("101.9"), 36: D("107.4")},
    ),
]


@pytest.mark.parametrize("track", EVERY_TRACK, ids=lambda item: f"{item.months}m")
def test_the_principal_repaid_is_the_principal_borrowed(track: Track) -> None:
    payments = schedule(track)
    assert total_principal(payments) == track.principal + total_indexation(payments)


@pytest.mark.parametrize("track", EVERY_TRACK, ids=lambda item: f"{item.months}m")
def test_a_schedule_ends_at_exactly_nothing(track: Track) -> None:
    assert schedule(track)[-1].closing == M("0")


@pytest.mark.parametrize("track", EVERY_TRACK, ids=lambda item: f"{item.months}m")
def test_every_payment_is_its_interest_plus_its_principal(track: Track) -> None:
    assert all(item.adds_up for item in schedule(track))


@pytest.mark.parametrize("track", EVERY_TRACK, ids=lambda item: f"{item.months}m")
def test_every_balance_moves_by_what_was_paid_off(track: Track) -> None:
    assert all(item.balance_moves for item in schedule(track))


@pytest.mark.parametrize("track", EVERY_TRACK, ids=lambda item: f"{item.months}m")
def test_each_payment_opens_where_the_last_one_closed(track: Track) -> None:
    payments = schedule(track)
    for earlier, later in pairwise(payments):
        assert later.opening == earlier.closing


@pytest.mark.parametrize("track", EVERY_TRACK, ids=lambda item: f"{item.months}m")
def test_a_schedule_has_one_payment_per_month_of_the_term(track: Track) -> None:
    assert len(schedule(track)) == track.months


def test_a_payment_that_does_not_add_up_says_so() -> None:
    """The control for the invariant above."""
    honest = schedule(a_worked_loan())[0]
    from dataclasses import replace

    assert honest.adds_up
    assert not replace(honest, interest=honest.interest + M("1")).adds_up


# ---------------------------------------------------------------------------
# A standard mortgage
# ---------------------------------------------------------------------------


def test_a_million_over_twenty_five_years_at_four_percent() -> None:
    payments = schedule(a_track())

    assert len(payments) == 300
    assert payments[0].amount == M("5278.37")
    assert payments[0].interest == M("3333.33")
    assert payments[0].principal == M("1945.04")
    assert total_principal(payments) == M("1000000")

    # 5,278.37 x 300 is 1,583,511.00, so a table that ignores the last
    # payment puts the interest at 583,511.00. The real last payment
    # is 79 agorot smaller because it clears the balance exactly, and
    # that is the difference between the two figures.
    assert total_interest(payments) == M("583510.21")
    assert total_paid(payments) == M("1583510.21")
    assert payments[-1].amount == M("5278.37") - M("0.79")


def test_interest_falls_and_principal_rises_across_the_term() -> None:
    """Which is what a Spitzer schedule is, and the thing people are
    surprised by in the first years."""
    payments = schedule(a_track())
    assert payments[0].interest > payments[-1].interest
    assert payments[0].principal < payments[-1].principal
    assert payments[0].amount == payments[150].amount


def test_equal_principal_costs_less_over_the_same_term() -> None:
    """And starts higher, which is the trade a person is making."""
    spitzer = schedule(a_track())
    equal = schedule(a_track(method=Method.EQUAL_PRINCIPAL))

    assert total_interest(equal) < total_interest(spitzer)
    assert equal[0].amount > spitzer[0].amount
    assert equal[-1].amount < spitzer[-1].amount


def test_a_balance_can_be_read_on_a_date() -> None:
    payments = schedule(a_track())
    assert balance_at(payments, date(2025, 1, 1)) == M("1000000")
    assert balance_at(payments, date(2026, 1, 10)) == payments[0].closing
    assert balance_at(payments, date(2051, 1, 1)) == M("0")


def test_the_payment_due_in_a_month() -> None:
    payments = schedule(a_track())
    found = payment_in(payments, date(2026, 3, 20))
    assert found is not None
    assert found.number == 3
    assert payment_in(payments, date(2020, 1, 1)) is None


# ---------------------------------------------------------------------------
# A rate change on a variable track
# ---------------------------------------------------------------------------


def test_a_rate_change_moves_the_payment() -> None:
    """A prime track after a central bank decision: the payment is
    recomputed on what is left and for how long, which is what a
    lender's letter says."""
    track = a_track(
        "500000", rate="0.03", months=240, kind=TrackKind.PRIME, changes={61: D("0.05")}
    )
    payments = schedule(track)

    assert payments[0].annual_rate == D("0.03")
    assert payments[59].annual_rate == D("0.03")
    assert payments[60].annual_rate == D("0.05")
    assert payments[60].amount > payments[59].amount
    assert payments[-1].closing == M("0")


def test_a_rate_that_never_changes_gives_a_level_payment() -> None:
    payments = schedule(a_track("500000", rate="0.03", months=240))
    assert len({item.amount for item in payments[:-1]}) == 1


def test_a_rate_falling_lowers_the_payment() -> None:
    track = a_track(
        "500000", rate="0.05", months=240, kind=TrackKind.PRIME, changes={61: D("0.03")}
    )
    payments = schedule(track)
    assert payments[60].amount < payments[59].amount


def test_two_changes_are_both_honoured() -> None:
    track = a_track(
        "500000",
        rate="0.03",
        months=240,
        kind=TrackKind.VARIABLE,
        changes={61: D("0.05"), 121: D("0.02")},
    )
    rates = [item.annual_rate for item in schedule(track)]
    assert rates[0] == D("0.03")
    assert rates[60] == D("0.05")
    assert rates[120] == D("0.02")


@pytest.mark.parametrize(
    ("month", "expected"),
    [(1, "0.03"), (60, "0.03"), (61, "0.05"), (200, "0.05")],
)
def test_which_rate_is_in_force(month: int, expected: str) -> None:
    assert rate_on({61: D("0.05")}, month, D("0.03")) == D(expected)


def test_a_rate_change_does_not_change_the_term() -> None:
    track = a_track(
        "500000", rate="0.03", months=240, kind=TrackKind.PRIME, changes={61: D("0.05")}
    )
    assert len(schedule(track)) == 240


# ---------------------------------------------------------------------------
# A CPI-linked track
# ---------------------------------------------------------------------------


def test_the_index_restates_the_debt() -> None:
    """Ten per cent of inflation on a 1,000 interest-free loan makes it
    1,100 - linkage multiplies the debt, it does not add interest."""
    track = a_track("1000", rate="0", months=2, kind=TrackKind.FIXED_LINKED, index={1: D("110")})
    first, second = schedule(track)

    assert first.indexation == M("100")
    assert first.interest == M("0")
    assert first.amount == M("550")
    assert second.amount == M("550")
    assert total_indexation([first, second]) == M("100")
    assert second.closing == M("0")


def test_a_falling_index_gives_money_back() -> None:
    """Deflation is rare and real, and a model that could only go one
    way would be wrong in the year it happened."""
    track = a_track(
        "1000",
        rate="0",
        months=3,
        kind=TrackKind.FIXED_LINKED,
        index={1: D("110"), 2: D("104.5")},
    )
    payments = schedule(track)

    assert payments[0].indexation == M("100")
    assert payments[1].indexation.is_negative
    assert payments[-1].closing == M("0")


def test_the_index_restates_what_is_left_not_what_was_borrowed() -> None:
    """A balance already paid down is restated from where it is.
    Applying the factor to the original principal instead would add
    indexation on money that has been repaid."""
    track = a_track("1000", rate="0", months=4, kind=TrackKind.FIXED_LINKED, index={3: D("110")})
    payments = schedule(track)

    assert payments[0].indexation == M("0")
    assert payments[2].opening == M("500")
    assert payments[2].indexation == M("50"), "a tenth of what is left, not of the loan"


def test_the_payment_is_recomputed_after_an_indexation() -> None:
    """A lender restates the debt and then tells you the new payment.
    Keeping the old one would clear the loan a different way and leave
    a very different last payment."""
    track = a_track("1000", rate="0", months=4, kind=TrackKind.FIXED_LINKED, index={3: D("110")})
    payments = schedule(track)

    assert [item.amount for item in payments[:2]] == [M("250"), M("250")]
    assert payments[2].amount == M("275"), "550 left over two months"
    assert payments[3].amount == M("275")


def test_an_unlinked_track_is_never_restated() -> None:
    track = a_track("1000", rate="0", months=2, index={1: D("200")})
    assert all(item.indexation == M("0") for item in schedule(track))
    assert not track.is_linked


def test_a_linked_track_costs_more_than_its_rate_suggests() -> None:
    """Which is why a 3 % linked track and a 4 % unlinked one cannot be
    compared by their rates."""
    linked = a_track(
        "400000",
        rate="0.03",
        months=120,
        kind=TrackKind.FIXED_LINKED,
        index={month: D(100) + D(month) / 4 for month in range(1, 121)},
    )
    unlinked = a_track("400000", rate="0.04", months=120)

    assert total_paid(schedule(linked)) > total_paid(schedule(unlinked))


@pytest.mark.parametrize(
    ("month", "expected"),
    [(1, "1"), (12, "1.032"), (13, "1.032"), (24, "1.019")],
)
def test_how_far_the_index_has_moved(month: int, expected: str) -> None:
    found = index_factor({12: D("103.2"), 24: D("101.9")}, month, D("100"))
    assert found == D(expected)


def test_a_base_index_of_nothing_is_refused() -> None:
    with pytest.raises(LoanError, match="base index"):
        index_factor({}, 1, D(0))


# ---------------------------------------------------------------------------
# Repaying early
# ---------------------------------------------------------------------------


def test_a_lump_sum_that_shortens_the_term() -> None:
    track = a_track()
    found = repay_early(track, M("100000"), at_payment=12, strategy=Strategy.SHORTEN_TERM)

    assert found.months_saved > 0
    assert found.interest_saved.is_positive
    assert found.ends_after is not None
    assert found.ends_before is not None
    assert found.ends_after < found.ends_before
    assert found.after[-1].closing == M("0")
    assert "saves" in found.sentence


def test_a_lump_sum_that_lowers_the_payment() -> None:
    track = a_track()
    found = repay_early(track, M("100000"), at_payment=12, strategy=Strategy.REDUCE_PAYMENT)

    assert found.months_saved == 0
    assert found.interest_saved.is_positive
    assert found.after[12].amount < found.before[12].amount
    assert found.after[-1].closing == M("0")


def test_shortening_the_term_saves_more_than_lowering_the_payment() -> None:
    """The choice is real and the two answers differ, which is the
    whole reason a person is shown both."""
    track = a_track()
    shorter = repay_early(track, M("100000"), at_payment=12, strategy=Strategy.SHORTEN_TERM)
    smaller = repay_early(track, M("100000"), at_payment=12, strategy=Strategy.REDUCE_PAYMENT)
    assert shorter.interest_saved > smaller.interest_saved


def test_the_payments_before_the_lump_are_untouched() -> None:
    """The comparison is between two real schedules, not between a
    schedule and a formula."""
    track = a_track()
    found = repay_early(track, M("100000"), at_payment=12, strategy=Strategy.SHORTEN_TERM)
    assert found.before[:12] == found.after[:12]


def test_the_payments_after_a_lump_fall_on_the_same_dates() -> None:
    """The lump does not restart the loan; it changes what is left of
    it, and payment thirteen is still due in month thirteen."""
    track = a_track()
    found = repay_early(track, M("100000"), at_payment=12, strategy=Strategy.REDUCE_PAYMENT)
    assert [item.due for item in found.after] == [item.due for item in found.before]


def test_the_payments_keep_their_numbering_after_a_lump() -> None:
    track = a_track()
    found = repay_early(track, M("100000"), at_payment=12, strategy=Strategy.SHORTEN_TERM)
    assert [item.number for item in found.after] == list(range(1, len(found.after) + 1))


def test_a_schedule_holds_no_payments_of_nothing() -> None:
    """A balance can reach zero before the stated term when a lump sum
    has gone against it, and the months after that are not months
    anybody pays."""
    track = a_track("1200", rate="0.12", months=12)
    found = repay_early(track, M("1100"), at_payment=1, strategy=Strategy.SHORTEN_TERM)
    assert all(item.amount.is_positive for item in found.after)
    assert found.after[-1].closing == M("0")


def test_a_lump_that_clears_the_loan_ends_it() -> None:
    track = a_track("1200", rate="0.12", months=12)
    found = repay_early(track, M("10000"), at_payment=1, strategy=Strategy.SHORTEN_TERM)
    assert len(found.after) == 1
    assert found.months_saved == 11


def test_repaying_nothing_early_is_refused() -> None:
    with pytest.raises(LoanError, match="repaying nothing"):
        repay_early(a_track(), M("0"), at_payment=12, strategy=Strategy.SHORTEN_TERM)


def test_repaying_after_a_payment_that_is_not_there_is_refused() -> None:
    with pytest.raises(LoanError, match="no payment"):
        repay_early(a_track(), M("1000"), at_payment=999, strategy=Strategy.SHORTEN_TERM)


def test_a_lump_on_a_rate_changing_track_keeps_the_later_changes() -> None:
    track = a_track(
        "500000", rate="0.03", months=240, kind=TrackKind.PRIME, changes={61: D("0.05")}
    )
    found = repay_early(track, M("50000"), at_payment=12, strategy=Strategy.REDUCE_PAYMENT)
    assert found.after[60].annual_rate == D("0.05")
    assert found.after[-1].closing == M("0")


# ---------------------------------------------------------------------------
# How long a balance takes
# ---------------------------------------------------------------------------


def test_how_long_a_balance_takes_at_a_payment_you_keep() -> None:
    """An upper bound by at most a month: this counts strictly and a
    schedule's last payment absorbs the remainder, so 1,200 at 12 %
    paid off at 609.01 counts as three here and runs to two there -
    which is the loan worked out at the top of this file."""
    track = a_worked_loan()
    assert months_to_clear(M("1200"), track, 0, M("609.01")) == 3
    assert len(schedule(a_worked_loan())) == 2
    assert months_to_clear(M("1200"), track, 0, M("1200")) == 2, "the interest is owed too"
    assert months_to_clear(M("1200"), track, 0, M("1212")) == 1


def test_a_larger_payment_clears_a_balance_sooner() -> None:
    track = a_track()
    assert months_to_clear(M("100000"), track, 0, M("1000")) > months_to_clear(
        M("100000"), track, 0, M("2000")
    )


def test_the_interest_is_taken_off_before_the_balance_falls() -> None:
    """A 1,000 payment against 100,000 at 4 % pays off 666.67, not
    1,000, and a count that forgot the interest would be a third
    short."""
    track = a_track()
    assert months_to_clear(M("100000"), track, 0, M("1000")) == 122
    assert M("100000").agorot // M("1000").agorot == 100, "ignoring it would say a hundred"


def test_a_payment_that_does_not_cover_the_interest_never_clears() -> None:
    track = a_track()
    with pytest.raises(LoanError, match="does not cover the interest"):
        months_to_clear(M("1000000"), track, 0, M("100"))


def test_a_payment_of_nothing_never_clears() -> None:
    with pytest.raises(LoanError, match="never clears"):
        months_to_clear(M("1000"), a_track(), 0, M("0"))


def test_a_balance_that_takes_longer_than_the_model_allows() -> None:
    """A payment one agora above the interest crawls, and the loop is
    bounded rather than left to run."""
    track = a_track("1000000", rate="0.04", months=300)
    with pytest.raises(LoanError, match="never clears the balance"):
        months_to_clear(M("1000000"), track, 0, M("3333.34"))


# ---------------------------------------------------------------------------
# A whole mortgage
# ---------------------------------------------------------------------------


def a_mortgage() -> Mortgage:
    return Mortgage(
        (
            a_track("400000", rate="0.035", months=240, name="Fixed"),
            a_track("300000", rate="0.052", months=180, kind=TrackKind.PRIME, name="Prime"),
            a_track(
                "300000",
                rate="0.028",
                months=300,
                kind=TrackKind.FIXED_LINKED,
                index={12: D("102")},
                name="Linked",
            ),
        )
    )


def test_a_mortgage_is_the_sum_of_its_tracks() -> None:
    mortgage = a_mortgage()
    assert mortgage.principal == M("1000000")
    assert len(mortgage.schedules()) == 3
    assert mortgage.last_payment == date(2050, 12, 10)


def test_the_monthly_payment_is_the_sum_of_what_is_running() -> None:
    """And it changes when a track finishes, which a single blended
    rate could not show."""
    mortgage = a_mortgage()
    early = mortgage.monthly(date(2026, 6, 1))
    late = mortgage.monthly(date(2045, 6, 1))

    assert early > late, "two tracks have finished by then"
    assert mortgage.monthly(date(2060, 1, 1)) == M("0")


def test_a_mortgage_adds_up_its_interest() -> None:
    mortgage = a_mortgage()
    by_hand = sum((total_interest(found) for found in mortgage.schedules().values()), Money.zero())
    assert mortgage.total_interest() == by_hand
    assert mortgage.total_interest().is_positive


def test_an_empty_mortgage() -> None:
    mortgage = Mortgage()
    assert mortgage.principal == M("0")
    assert mortgage.total_interest() == M("0")
    assert mortgage.last_payment is None
    assert mortgage.monthly(date(2026, 1, 1)) == M("0")


# ---------------------------------------------------------------------------
# Tracks that cannot exist
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("principal", "months", "rate", "message"),
    [
        ("0", 12, "0.04", "positive amount"),
        ("1000", 0, "0.04", "at least one month"),
        ("1000", MAX_MONTHS + 1, "0.04", "longer than this models"),
        ("1000", 12, "-0.01", "negative interest rate"),
    ],
)
def test_a_track_that_cannot_exist(principal: str, months: int, rate: str, message: str) -> None:
    with pytest.raises(LoanError, match=message):
        a_track(principal, rate=rate, months=months)


def test_a_payment_carries_the_rate_it_was_charged_at() -> None:
    payments = schedule(a_track("1000", rate="0.06", months=2))
    assert all(item.annual_rate == D("0.06") for item in payments)
    assert isinstance(payments[0], Payment)
