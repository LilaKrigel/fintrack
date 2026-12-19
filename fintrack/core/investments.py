"""Holdings, what they cost, what they are worth, and how much of each.

Investments differ from the rest of this application in one way that
shapes the whole module: **nothing here knows a price.** The app never
reaches the network, so a price is a number somebody typed on a day
they remember, and a holding with no price yet is the ordinary case
rather than an error. A module that returned zero for it would quietly
report a portfolio as worth less than it is.

**Israeli vehicles are first-class kinds, not a text field.** A keren
hishtalmut is liquid six years after its first deposit and three if it
is for training; a gemel le'hashkaa can be withdrawn whenever you are
willing to pay the tax; a pension cannot be touched until retirement,
which is a fact about the person and not about the fund. Those are
different questions with different answers and a free-text "type"
column cannot answer any of them.

**Cost basis is averaged across purchases**, which is what an Israeli
fund statement does, and a partial sale takes its share of the average
rather than a particular lot. Choosing a lot is a tax decision this
application is not qualified to make, and pretending otherwise would
put a number in front of somebody that their accountant would have to
undo.

**Allocation sums to exactly a hundred.** Rounding six percentages to
two places and printing them gives 99.99 about half the time, and a
pie chart whose slices do not meet is the kind of detail that makes a
person doubt everything else on the screen. So the percentages are
apportioned by largest remainder over basis points and the total is
exact by construction.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, localcontext
from enum import StrEnum
from typing import Final

from fintrack.core.dates import add_months
from fintrack.core.money import Money

PRECISION: Final = 40
"""Decimal digits for unit arithmetic. Units are not money; they are
counted to five or six places by a fund and rounded to agorot exactly
once, where a quantity becomes an amount."""

BASIS_POINTS: Final = 10_000
"""Allocation is apportioned over these and reported as a percentage,
so the figures shown add to exactly 100.00."""

MONTHS_IN_YEAR: Final = 12
KEREN_YEARS: Final = 6
"""A keren hishtalmut is liquid six years after its first deposit."""

KEREN_TRAINING_YEARS: Final = 3
"""Three if it is drawn for training, which is what the fund is for."""


class VehicleKind(StrEnum):
    """What sort of holding this is, which decides when you can have it."""

    KEREN_HISHTALMUT = "keren_hishtalmut"
    GEMEL_LEHASHKAA = "gemel_lehashkaa"
    PENSION = "pension"
    MUTUAL_FUND = "mutual_fund"
    ETF = "etf"
    SHARE = "share"
    BOND = "bond"
    CRYPTO = "crypto"
    OTHER = "other"

    @property
    def is_locked(self) -> bool:
        """Whether getting at the money depends on a date or an age."""
        return self in {VehicleKind.KEREN_HISHTALMUT, VehicleKind.PENSION}

    @property
    def is_taxed_on_withdrawal(self) -> bool:
        """Reported, never computed. The rate depends on the person,
        the year and the fund, and a wrong tax figure is worse than
        none at all."""
        return self in {
            VehicleKind.GEMEL_LEHASHKAA,
            VehicleKind.PENSION,
            VehicleKind.KEREN_HISHTALMUT,
        }


class InvestmentError(ValueError):
    """A holding that cannot be read as given."""


# ---------------------------------------------------------------------------
# Buying and selling
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Lot:
    """One purchase: units bought at a price, plus what it cost to buy."""

    when: date
    units: Decimal
    price: Money
    fee: Money = field(default_factory=Money.zero)

    def __post_init__(self) -> None:
        if self.units <= 0:
            raise InvestmentError("a purchase is of a positive number of units")
        if self.price.is_negative:
            raise InvestmentError("a purchase at a negative price is not a purchase")
        if self.fee.is_negative:
            raise InvestmentError("a fee cannot be negative")

    @property
    def cost(self) -> Money:
        """What left the account: the units at the price, plus the fee.

        The fee is part of the cost basis because it is part of what
        the holding cost. Leaving it out overstates every gain by the
        commission, every time.
        """
        return _amount(self.units, self.price) + self.fee


@dataclass(frozen=True, slots=True)
class Sale:
    """Units sold, at a price, less what it cost to sell."""

    when: date
    units: Decimal
    price: Money
    fee: Money = field(default_factory=Money.zero)

    def __post_init__(self) -> None:
        if self.units <= 0:
            raise InvestmentError("a sale is of a positive number of units")
        if self.price.is_negative:
            raise InvestmentError("a sale at a negative price is not a sale")
        if self.fee.is_negative:
            raise InvestmentError("a fee cannot be negative")

    @property
    def proceeds(self) -> Money:
        """What arrived: the units at the price, less the fee."""
        return _amount(self.units, self.price) - self.fee


def _amount(units: Decimal, price: Money) -> Money:
    """Units at a price, rounded to the agora exactly once."""
    with localcontext() as context:
        context.prec = PRECISION
        return Money.from_decimal(units * price.to_decimal())


# ---------------------------------------------------------------------------
# A holding
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Holding:
    """One investment: what was bought, what was sold, and the last price."""

    name: str
    kind: VehicleKind = VehicleKind.OTHER
    lots: tuple[Lot, ...] = ()
    sales: tuple[Sale, ...] = ()
    price: Money | None = None
    """What one unit was last worth, and when. `None` until somebody
    says - which is the ordinary state of a holding, not an error."""

    priced_on: date | None = None
    account_id: int | None = None

    def __post_init__(self) -> None:
        if self.sold > self.bought:
            raise InvestmentError(
                f"{self.name}: {self.sold} units sold and only {self.bought} bought"
            )

    @property
    def bought(self) -> Decimal:
        return sum((lot.units for lot in self.lots), Decimal(0))

    @property
    def sold(self) -> Decimal:
        return sum((sale.units for sale in self.sales), Decimal(0))

    @property
    def units(self) -> Decimal:
        return self.bought - self.sold

    @property
    def is_closed(self) -> bool:
        return self.units == 0

    @property
    def is_priced(self) -> bool:
        return self.price is not None

    @property
    def spent(self) -> Money:
        """Everything paid for units, fees included, before any sale."""
        return sum((lot.cost for lot in self.lots), Money.zero())

    @property
    def average_cost(self) -> Money:
        """What one unit cost on average, fees included.

        Averaged rather than lot-by-lot because that is what an
        Israeli fund statement does, and because choosing a lot is a
        tax decision this application is not qualified to make.
        """
        if self.bought == 0:
            return Money.zero()
        with localcontext() as context:
            context.prec = PRECISION
            return Money.from_decimal(self.spent.to_decimal() / self.bought)

    @property
    def cost_basis(self) -> Money:
        """What the units still held cost.

        The average cost of the units that are left, so a partial sale
        takes its share of the average rather than a particular lot.
        """
        # No guard for a holding with nothing left: more cannot be
        # sold than was bought, so the units are never negative and
        # the arithmetic below gives nothing for nothing.
        if not self.sales:
            return self.spent
        return _amount(self.units, self.average_cost)

    @property
    def value(self) -> Money | None:
        """What the units are worth, or `None` if nobody has said.

        `None` rather than zero: a holding whose price nobody has
        entered is worth something unknown, and reporting it as
        nothing understates a portfolio by however much it is.
        """
        if self.price is None:
            return None
        return _amount(self.units, self.price)

    @property
    def unrealised_gain(self) -> Money | None:
        """Value less cost basis, or `None` if there is no price."""
        value = self.value
        return None if value is None else value - self.cost_basis

    @property
    def realised_gain(self) -> Money:
        """What the sales made, against what those units cost.

        Known whether or not there is a current price, because a sale
        has a price of its own: the money arrived.
        """
        # No guard for a holding never sold: no sales means no
        # proceeds and no units sold, which comes to nothing either
        # way.
        proceeds = sum((sale.proceeds for sale in self.sales), Money.zero())
        return proceeds - _amount(self.sold, self.average_cost)

    @property
    def gain_percent(self) -> Decimal | None:
        """The unrealised gain as a percentage of what it cost."""
        gain = self.unrealised_gain
        if gain is None or self.cost_basis.is_zero:
            return None
        with localcontext() as context:
            context.prec = PRECISION
            return (Decimal(gain.agorot) * 100 / Decimal(self.cost_basis.agorot)).quantize(
                Decimal("0.01")
            )

    @property
    def opened(self) -> date | None:
        """The first deposit, which is what a liquidity date counts from."""
        return min((lot.when for lot in self.lots), default=None)

    def liquid_on(self, *, for_training: bool = False) -> date | None:
        """When this can be withdrawn without a penalty.

        `None` for a pension, because the answer is a retirement age
        and that is a fact about the person rather than about the
        fund; this module will not guess at it. `None` too for
        anything with no deposits yet, and for the kinds that are
        liquid already - a caller asks `kind.is_locked` first.
        """
        if self.kind is not VehicleKind.KEREN_HISHTALMUT:
            return None
        first = self.opened
        if first is None:
            return None
        years = KEREN_TRAINING_YEARS if for_training else KEREN_YEARS
        return add_months(first, years * MONTHS_IN_YEAR)

    def is_liquid_on(self, when: date, *, for_training: bool = False) -> bool:
        """Whether the money is available on a day.

        A pension is never liquid as far as this module is concerned,
        and saying so is better than saying "yes" and being wrong
        about somebody's retirement.
        """
        if self.kind is VehicleKind.PENSION:
            return False
        due = self.liquid_on(for_training=for_training)
        return True if due is None else when >= due


# ---------------------------------------------------------------------------
# A portfolio
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Slice:
    """One holding's share of the portfolio, to the basis point."""

    name: str
    kind: VehicleKind
    value: Money
    basis_points: int

    @property
    def percent(self) -> Decimal:
        return (Decimal(self.basis_points) / 100).quantize(Decimal("0.01"))


def apportion(values: Sequence[int], total: int = BASIS_POINTS) -> list[int]:
    """Divide `total` between `values` in proportion, exactly.

    Largest remainder: every share is rounded down, and the units left
    over go to whoever was rounded down hardest. Rounding each share
    on its own gives a total of 99.99 about half the time, and a pie
    chart whose slices do not meet makes a person doubt everything
    else on the screen.
    """
    if any(value < 0 for value in values):
        raise InvestmentError("a share of a portfolio cannot be negative")
    whole = sum(values)
    if whole <= 0 or not values:
        return [0] * len(values)

    shares = [value * total // whole for value in values]
    remainders = sorted(
        range(len(values)),
        key=lambda index: (-(values[index] * total % whole), index),
    )
    for index in remainders[: total - sum(shares)]:
        shares[index] += 1
    return shares


@dataclass(frozen=True, slots=True)
class Portfolio:
    """Several holdings, and how they divide up."""

    holdings: tuple[Holding, ...] = ()

    @property
    def priced(self) -> tuple[Holding, ...]:
        return tuple(item for item in self.holdings if item.is_priced and not item.is_closed)

    @property
    def unpriced(self) -> tuple[Holding, ...]:
        """Holdings nobody has put a price on, named rather than hidden.

        A total that silently left them out would be wrong by however
        much they are worth, and the only honest thing a portfolio can
        do is say which ones they are.
        """
        return tuple(item for item in self.holdings if not item.is_priced and not item.is_closed)

    @property
    def is_complete(self) -> bool:
        return not self.unpriced

    @property
    def value(self) -> Money:
        """What the priced holdings come to. See `unpriced`."""
        return sum((item.value or Money.zero() for item in self.priced), Money.zero())

    @property
    def cost_basis(self) -> Money:
        return sum((item.cost_basis for item in self.priced), Money.zero())

    @property
    def unrealised_gain(self) -> Money:
        return self.value - self.cost_basis

    @property
    def realised_gain(self) -> Money:
        return sum((item.realised_gain for item in self.holdings), Money.zero())

    def allocation(self) -> list[Slice]:
        """Each priced holding's share, largest first, summing to 100.00."""
        found = sorted(
            self.priced,
            key=lambda item: (-(item.value or Money.zero()).agorot, item.name),
        )
        shares = apportion([(item.value or Money.zero()).agorot for item in found])
        return [
            Slice(item.name, item.kind, item.value or Money.zero(), share)
            for item, share in zip(found, shares, strict=True)
        ]

    def by_kind(self) -> list[Slice]:
        """The same shares grouped by vehicle, which is the question
        somebody asks when they want to know how much is locked up."""
        totals: dict[VehicleKind, Money] = {}
        for item in self.priced:
            totals[item.kind] = totals.get(item.kind, Money.zero()) + (item.value or Money.zero())
        found = sorted(totals.items(), key=lambda pair: (-pair[1].agorot, pair[0].value))
        shares = apportion([value.agorot for _, value in found])
        return [
            Slice(kind.value, kind, value, share)
            for (kind, value), share in zip(found, shares, strict=True)
        ]

    def locked_until(self, when: date, *, for_training: bool = False) -> tuple[Holding, ...]:
        """The holdings that cannot be got at on a day."""
        return tuple(
            item for item in self.priced if not item.is_liquid_on(when, for_training=for_training)
        )

    def liquid_value(self, when: date, *, for_training: bool = False) -> Money:
        """What could actually be reached on a day.

        The figure that matters in an emergency, and a long way below
        the portfolio total for most Israeli households.
        """
        return sum(
            (
                item.value or Money.zero()
                for item in self.priced
                if item.is_liquid_on(when, for_training=for_training)
            ),
            Money.zero(),
        )


def total_gain(holdings: Iterable[Holding]) -> Money:
    """Realised and unrealised together, over the priced holdings."""
    return sum(
        (item.realised_gain + (item.unrealised_gain or Money.zero()) for item in holdings),
        Money.zero(),
    )


__all__ = [
    "BASIS_POINTS",
    "KEREN_TRAINING_YEARS",
    "KEREN_YEARS",
    "MONTHS_IN_YEAR",
    "PRECISION",
    "Holding",
    "InvestmentError",
    "Lot",
    "Portfolio",
    "Sale",
    "Slice",
    "VehicleKind",
    "apportion",
    "total_gain",
]
