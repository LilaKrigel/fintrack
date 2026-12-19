"""Tests for investments (work package S37).

The build plan asks for four: multiple purchases averaging the cost
basis, a partial sale, a holding with no price yet, and the
liquidity-date calculation.

**Both acceptance criteria are tested as properties.** Gain equals
value less cost basis over every holding in an awkward portfolio, and
allocation sums to exactly 100.00 over a parametrised set of splits
chosen because rounding each share on its own gets them wrong - three
equal thirds, seven holdings, and a set with a one-agora tail.

**A holding with no price is `None`, never zero.** That distinction is
the whole reason this module exists in an application that will not
fetch a price: reporting an unpriced holding as worth nothing
understates a portfolio by however much it is worth, silently, and
the test asserts the portfolio names the gap rather than hiding it.

**The liquidity date is about the fund and the age is about the
person.** A keren hishtalmut is liquid six years after its first
deposit, three for training; a pension's date is a retirement age
this module will not guess at, so it answers `None` and refuses to
call it liquid.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from fintrack.core.investments import (
    BASIS_POINTS,
    KEREN_TRAINING_YEARS,
    KEREN_YEARS,
    Holding,
    InvestmentError,
    Lot,
    Portfolio,
    Sale,
    VehicleKind,
    apportion,
    total_gain,
)
from fintrack.core.money import Money

M = Money.parse
D = Decimal

JANUARY = date(2026, 1, 15)
JUNE = date(2026, 6, 15)
TODAY = date(2026, 12, 31)


def a_holding(
    *lots: tuple[str, str],
    kind: VehicleKind = VehicleKind.ETF,
    price: str | None = None,
    sales: tuple[tuple[str, str], ...] = (),
    name: str = "Fund",
    opened: date = JANUARY,
) -> Holding:
    return Holding(
        name=name,
        kind=kind,
        lots=tuple(Lot(opened, D(units), M(unit_price)) for units, unit_price in lots),
        sales=tuple(Sale(JUNE, D(units), M(unit_price)) for units, unit_price in sales),
        price=M(price) if price is not None else None,
        priced_on=TODAY if price is not None else None,
    )


# ---------------------------------------------------------------------------
# A purchase
# ---------------------------------------------------------------------------


def test_what_a_purchase_cost() -> None:
    lot = Lot(JANUARY, D("10"), M("150"), fee=M("12.50"))
    assert lot.cost == M("1512.50")


def test_the_fee_is_part_of_the_cost() -> None:
    """Leaving it out overstates every gain by the commission."""
    assert Lot(JANUARY, D("10"), M("150")).cost == M("1500")
    assert Lot(JANUARY, D("10"), M("150"), fee=M("12.50")).cost == M("1512.50")


def test_fractional_units() -> None:
    """A fund sells you 3.472 units and the agorot still have to work."""
    assert Lot(JANUARY, D("3.472"), M("287.31")).cost == M("997.54")


@pytest.mark.parametrize(
    ("units", "price", "fee", "message"),
    [
        ("0", "150", "0", "positive number of units"),
        ("-1", "150", "0", "positive number of units"),
        ("10", "-150", "0", "negative price"),
        ("10", "150", "-1", "fee cannot be negative"),
    ],
)
def test_a_purchase_that_cannot_exist(units: str, price: str, fee: str, message: str) -> None:
    with pytest.raises(InvestmentError, match=message):
        Lot(JANUARY, D(units), M(price), fee=M(fee))


def test_what_a_sale_brought_in() -> None:
    """The fee comes off this time, because it came off the money."""
    assert Sale(JUNE, D("10"), M("180"), fee=M("15")).proceeds == M("1785")


@pytest.mark.parametrize(
    ("units", "price", "fee", "message"),
    [
        ("0", "150", "0", "positive number of units"),
        ("10", "-150", "0", "negative price"),
        ("10", "150", "-1", "fee cannot be negative"),
    ],
)
def test_a_sale_that_cannot_exist(units: str, price: str, fee: str, message: str) -> None:
    with pytest.raises(InvestmentError, match=message):
        Sale(JUNE, D(units), M(price), fee=M(fee))


# ---------------------------------------------------------------------------
# Several purchases
# ---------------------------------------------------------------------------


def test_several_purchases_average_their_cost() -> None:
    """10 at 100 and 10 at 140 is 20 units costing 120 each."""
    holding = a_holding(("10", "100"), ("10", "140"))

    assert holding.units == D("20")
    assert holding.spent == M("2400")
    assert holding.average_cost == M("120")
    assert holding.cost_basis == M("2400")


def test_the_average_is_weighted_by_the_units() -> None:
    """30 at 100 and 10 at 140 is 110 on average, not 120."""
    holding = a_holding(("30", "100"), ("10", "140"))
    assert holding.average_cost == M("110")


def test_fees_raise_the_average() -> None:
    holding = Holding(
        name="Fund",
        lots=(Lot(JANUARY, D("10"), M("100"), fee=M("50")),),
    )
    assert holding.average_cost == M("105")


def test_a_holding_with_no_purchases() -> None:
    holding = Holding(name="Empty")
    assert holding.units == D(0)
    assert holding.spent == M("0")
    assert holding.average_cost == M("0")
    assert holding.cost_basis == M("0")
    assert holding.is_closed
    assert holding.opened is None


def test_when_a_holding_was_opened() -> None:
    holding = Holding(
        name="Fund",
        lots=(
            Lot(date(2026, 6, 1), D("1"), M("100")),
            Lot(date(2024, 3, 1), D("1"), M("100")),
        ),
    )
    assert holding.opened == date(2024, 3, 1)


# ---------------------------------------------------------------------------
# A partial sale
# ---------------------------------------------------------------------------


def a_part_sold() -> Holding:
    """20 units at 120 on average; 8 sold at 180."""
    return a_holding(("10", "100"), ("10", "140"), sales=(("8", "180"),), price="200")


def test_a_partial_sale_leaves_what_is_left() -> None:
    holding = a_part_sold()
    assert holding.bought == D("20")
    assert holding.sold == D("8")
    assert holding.units == D("12")
    assert not holding.is_closed


def test_a_partial_sale_takes_its_share_of_the_average() -> None:
    """Not a particular lot: choosing one is a tax decision this
    application is not qualified to make."""
    holding = a_part_sold()
    assert holding.average_cost == M("120")
    assert holding.cost_basis == M("1440"), "12 units at 120"


def test_what_a_partial_sale_made() -> None:
    """8 at 180 is 1,440 in, against 8 at 120 of cost: 480 realised."""
    assert a_part_sold().realised_gain == M("480")


def test_the_unrealised_gain_is_on_what_is_left() -> None:
    """12 units worth 200 is 2,400, against 1,440 of cost."""
    holding = a_part_sold()
    assert holding.value == M("2400")
    assert holding.unrealised_gain == M("960")


def test_a_holding_sold_entirely() -> None:
    holding = a_holding(("10", "100"), sales=(("10", "150"),), price="200")
    assert holding.is_closed
    assert holding.units == D("0")
    assert holding.cost_basis == M("0")
    assert holding.value == M("0")
    assert holding.realised_gain == M("500")


def test_a_sale_at_a_loss() -> None:
    holding = a_holding(("10", "100"), sales=(("10", "80"),))
    assert holding.realised_gain == M("-200")


def test_a_sale_fee_comes_off_what_was_made() -> None:
    holding = Holding(
        name="Fund",
        lots=(Lot(JANUARY, D("10"), M("100")),),
        sales=(Sale(JUNE, D("10"), M("150"), fee=M("25")),),
    )
    assert holding.realised_gain == M("475")


def test_a_holding_never_sold_has_realised_nothing() -> None:
    assert a_holding(("10", "100"), price="200").realised_gain == M("0")


# ---------------------------------------------------------------------------
# Gain
# ---------------------------------------------------------------------------


def a_portfolio() -> Portfolio:
    """Everything awkward in one place: a fund bought twice, a part
    sale, a locked study fund, a pension and one nobody has priced."""
    return Portfolio(
        (
            a_holding(("10", "100"), ("10", "140"), price="200", name="Global ETF"),
            a_holding(
                ("10", "100"), ("10", "140"), sales=(("8", "180"),), price="200", name="Bonds"
            ),
            a_holding(
                ("100", "10"),
                kind=VehicleKind.KEREN_HISHTALMUT,
                price="13.50",
                name="Keren",
                opened=date(2023, 4, 1),
            ),
            a_holding(("500", "10"), kind=VehicleKind.PENSION, price="11", name="Pension"),
            a_holding(("5", "300"), name="Unpriced share", kind=VehicleKind.SHARE),
        )
    )


def test_gain_is_value_less_cost_basis_for_every_holding() -> None:
    """The first acceptance criterion, over the awkward portfolio."""
    for holding in a_portfolio().holdings:
        if holding.value is None:
            assert holding.unrealised_gain is None
            continue
        assert holding.unrealised_gain == holding.value - holding.cost_basis


def test_gain_is_value_less_cost_basis_for_the_portfolio() -> None:
    portfolio = a_portfolio()
    assert portfolio.unrealised_gain == portfolio.value - portfolio.cost_basis


def test_a_worked_gain() -> None:
    """20 units costing 2,400, worth 200 each: 4,000 against 2,400."""
    holding = a_holding(("10", "100"), ("10", "140"), price="200")
    assert holding.value == M("4000")
    assert holding.cost_basis == M("2400")
    assert holding.unrealised_gain == M("1600")
    assert holding.gain_percent == D("66.67")


def test_a_holding_that_cost_nothing_has_no_percentage() -> None:
    """Units from an employer at no cost: the gain is real and a
    percentage of nothing is not a number."""
    holding = a_holding(("10", "0"), price="50")
    assert holding.cost_basis == M("0")
    assert holding.unrealised_gain == M("500")
    assert holding.gain_percent is None


def test_more_cannot_be_sold_than_was_bought() -> None:
    with pytest.raises(InvestmentError, match="units sold and only"):
        a_holding(("10", "100"), sales=(("11", "150"),))


def test_a_holding_at_a_loss() -> None:
    holding = a_holding(("10", "100"), price="80")
    assert holding.unrealised_gain == M("-200")
    assert holding.gain_percent == D("-20")


def test_a_holding_that_has_not_moved() -> None:
    holding = a_holding(("10", "100"), price="100")
    assert holding.unrealised_gain == M("0")
    assert holding.gain_percent == D("0")


def test_realised_and_unrealised_together() -> None:
    assert total_gain([a_part_sold()]) == M("480") + M("960")


# ---------------------------------------------------------------------------
# A holding with no price yet
# ---------------------------------------------------------------------------


def test_a_holding_with_no_price_is_worth_nobody_knows() -> None:
    """`None` rather than zero. The application will not fetch a
    price, so this is the ordinary state of a holding, not an error."""
    holding = a_holding(("5", "300"))

    assert not holding.is_priced
    assert holding.value is None
    assert holding.unrealised_gain is None
    assert holding.gain_percent is None
    assert holding.cost_basis == M("1500"), "what it cost is still known"


def test_a_portfolio_names_the_holdings_it_cannot_value() -> None:
    """A total that silently left them out would be wrong by however
    much they are worth."""
    portfolio = a_portfolio()
    assert [item.name for item in portfolio.unpriced] == ["Unpriced share"]
    assert not portfolio.is_complete


def test_a_portfolio_with_a_price_on_everything_says_so() -> None:
    portfolio = Portfolio((a_holding(("10", "100"), price="200"),))
    assert portfolio.is_complete
    assert portfolio.unpriced == ()


def test_an_unpriced_holding_is_left_out_of_the_total_not_counted_as_nothing() -> None:
    with_it = a_portfolio()
    priced_only = Portfolio(tuple(item for item in with_it.holdings if item.is_priced))
    assert with_it.value == priced_only.value
    assert with_it.unpriced, "and the difference is named"


def test_a_closed_holding_is_not_in_the_allocation() -> None:
    portfolio = Portfolio(
        (
            a_holding(("10", "100"), price="200", name="Open"),
            a_holding(("10", "100"), sales=(("10", "150"),), price="200", name="Gone"),
        )
    )
    assert [item.name for item in portfolio.allocation()] == ["Open"]
    assert portfolio.realised_gain == M("500"), "but what it made is still counted"


# ---------------------------------------------------------------------------
# Allocation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "values",
    [
        [1, 1, 1],
        [1, 1, 1, 1, 1, 1, 1],
        [100000, 1],
        [333, 333, 334],
        [1],
        [7, 11, 13, 17, 19, 23],
        [1000000, 999999, 999998],
    ],
)
def test_an_allocation_always_sums_to_the_whole(values: list[int]) -> None:
    """The second acceptance criterion, over splits chosen because
    rounding each share on its own gets them wrong."""
    assert sum(apportion(values)) == BASIS_POINTS


def test_the_leftovers_go_to_whoever_was_rounded_down_hardest() -> None:
    """Three equal thirds: 3333, 3333, 3334 rather than three 3333s
    and a missing basis point."""
    assert apportion([1, 1, 1]) == [3334, 3333, 3333]


def test_the_leftovers_follow_the_remainders_and_not_the_order() -> None:
    """Six uneven holdings. Three basis points are left over and they
    go to the three rounded down hardest, which are not the first
    three in the list."""
    assert apportion([7, 11, 13, 17, 19, 23]) == [778, 1222, 1444, 1889, 2111, 2556]


def test_an_allocation_of_nothing() -> None:
    assert apportion([]) == []
    assert apportion([0, 0]) == [0, 0]


def test_a_negative_share_is_refused() -> None:
    with pytest.raises(InvestmentError, match="cannot be negative"):
        apportion([5, -1])


def test_an_allocation_is_in_proportion() -> None:
    assert apportion([3, 1]) == [7500, 2500]


def test_the_portfolio_allocation_sums_to_a_hundred() -> None:
    found = a_portfolio().allocation()
    assert sum((item.percent for item in found), D(0)) == D("100.00")
    assert sum(item.basis_points for item in found) == BASIS_POINTS


def test_the_largest_holding_comes_first() -> None:
    found = a_portfolio().allocation()
    sizes = [item.value.agorot for item in found]
    assert sizes == sorted(sizes, reverse=True)


def test_the_allocation_covers_the_priced_value() -> None:
    portfolio = a_portfolio()
    assert sum((item.value for item in portfolio.allocation()), Money.zero()) == portfolio.value


def test_an_allocation_by_vehicle() -> None:
    """The question somebody asks when they want to know how much is
    locked up."""
    found = a_portfolio().by_kind()
    assert sum(item.basis_points for item in found) == BASIS_POINTS
    kinds = {item.kind for item in found}
    assert VehicleKind.PENSION in kinds
    assert VehicleKind.KEREN_HISHTALMUT in kinds


def test_two_holdings_of_one_kind_are_one_slice() -> None:
    portfolio = Portfolio(
        (
            a_holding(("10", "100"), price="100", name="A", kind=VehicleKind.ETF),
            a_holding(("10", "100"), price="100", name="B", kind=VehicleKind.ETF),
        )
    )
    found = portfolio.by_kind()
    assert len(found) == 1
    assert found[0].value == M("2000")
    assert found[0].percent == D("100.00")


def test_an_empty_portfolio() -> None:
    portfolio = Portfolio()
    assert portfolio.value == M("0")
    assert portfolio.cost_basis == M("0")
    assert portfolio.unrealised_gain == M("0")
    assert portfolio.allocation() == []
    assert portfolio.by_kind() == []
    assert portfolio.is_complete


# ---------------------------------------------------------------------------
# Liquidity
# ---------------------------------------------------------------------------


def a_keren(opened: date = date(2023, 4, 1)) -> Holding:
    return a_holding(("100", "10"), kind=VehicleKind.KEREN_HISHTALMUT, price="13.50", opened=opened)


def test_a_study_fund_is_liquid_six_years_after_its_first_deposit() -> None:
    assert a_keren().liquid_on() == date(2029, 4, 1)
    assert KEREN_YEARS == 6


def test_a_study_fund_drawn_for_training_is_liquid_in_three() -> None:
    assert a_keren().liquid_on(for_training=True) == date(2026, 4, 1)
    assert KEREN_TRAINING_YEARS == 3


def test_the_date_is_counted_from_the_first_deposit_not_the_last() -> None:
    holding = Holding(
        name="Keren",
        kind=VehicleKind.KEREN_HISHTALMUT,
        lots=(
            Lot(date(2026, 1, 1), D("1"), M("10")),
            Lot(date(2023, 4, 1), D("1"), M("10")),
        ),
    )
    assert holding.liquid_on() == date(2029, 4, 1)


def test_a_study_fund_before_and_after_its_date() -> None:
    keren = a_keren()
    assert not keren.is_liquid_on(date(2029, 3, 31))
    assert keren.is_liquid_on(date(2029, 4, 1))
    assert keren.is_liquid_on(date(2030, 1, 1))


def test_a_study_fund_with_no_deposits_has_no_date() -> None:
    assert Holding(name="K", kind=VehicleKind.KEREN_HISHTALMUT).liquid_on() is None


def test_a_pension_has_no_liquidity_date_this_module_will_guess_at() -> None:
    """The answer is a retirement age, which is a fact about the
    person rather than about the fund."""
    pension = a_holding(("500", "10"), kind=VehicleKind.PENSION, price="11")
    assert pension.liquid_on() is None
    assert not pension.is_liquid_on(date(2099, 1, 1))


def test_an_ordinary_holding_is_liquid_today() -> None:
    assert a_holding(("10", "100"), price="200").is_liquid_on(TODAY)
    assert a_holding(("10", "100"), price="200").liquid_on() is None


def test_a_gemel_lehashkaa_is_liquid_whenever_you_will_pay_the_tax() -> None:
    gemel = a_holding(("10", "100"), kind=VehicleKind.GEMEL_LEHASHKAA, price="110")
    assert gemel.is_liquid_on(TODAY)
    assert gemel.kind.is_taxed_on_withdrawal
    assert not gemel.kind.is_locked


@pytest.mark.parametrize(
    ("kind", "locked"),
    [
        (VehicleKind.KEREN_HISHTALMUT, True),
        (VehicleKind.PENSION, True),
        (VehicleKind.GEMEL_LEHASHKAA, False),
        (VehicleKind.ETF, False),
        (VehicleKind.SHARE, False),
    ],
)
def test_which_vehicles_are_locked(kind: VehicleKind, locked: bool) -> None:
    assert kind.is_locked is locked


def test_what_a_portfolio_could_actually_reach() -> None:
    """A long way below the total for most Israeli households, and the
    figure that matters in an emergency."""
    portfolio = a_portfolio()
    assert portfolio.liquid_value(TODAY) < portfolio.value
    locked = {item.name for item in portfolio.locked_until(TODAY)}
    assert locked == {"Keren", "Pension"}


def test_what_a_portfolio_can_reach_grows_when_a_fund_matures() -> None:
    portfolio = a_portfolio()
    before = portfolio.liquid_value(date(2029, 3, 31))
    after = portfolio.liquid_value(date(2029, 4, 1))
    assert after == before + M("1350")


def test_training_unlocks_a_study_fund_early() -> None:
    portfolio = a_portfolio()
    assert portfolio.liquid_value(TODAY, for_training=True) > portfolio.liquid_value(TODAY)
