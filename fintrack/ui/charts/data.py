"""What a chart is drawn from, with no Qt in it.

Every chart in this application plots money, so the values here are `Money`
and stay `Money` until the last possible moment. A float appears exactly
once, in `plot_value`, where a coordinate is handed to Qt's geometry - and
never on the way back: the table view and every label format from the
`Money`, not from the number that was drawn.

**A series carries a key as well as a name.** The key is the entity -
category 7, the merchant, "income" - and it is what a colour is attached
to. A name is what a person reads and can change; an entity is what makes
"Groceries is always blue" true across a filter, a month and a theme.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Final

from fintrack.core.money import Money
from fintrack.ui.i18n import tr
from fintrack.ui.theme.tokens import MAX_SERIES

OTHER_KEY: Final = "other"
OTHER_NAME: Final = "Other"
"""Where a ninth category goes. docs/DESIGN.md section 7: slots are never
cycled, so past the eighth the data folds rather than the palette wrapping."""


class ChartDataError(ValueError):
    """Data a chart cannot honestly draw."""


@dataclass(frozen=True, slots=True)
class Series:
    """One line, one set of bars, one area: an entity and its values."""

    key: str
    name: str
    values: tuple[Money, ...]

    def __post_init__(self) -> None:
        if not self.key:
            raise ChartDataError("a series needs a key: it is what the colour follows")
        if not self.name:
            raise ChartDataError(f"series {self.key} needs a name somebody can read")
        for value in self.values:
            if not isinstance(value, Money):
                raise ChartDataError(
                    f"series {self.key} holds {type(value).__name__}, not Money. "
                    "A float here is how an amount stops being exact."
                )

    @property
    def total(self) -> Money:
        return sum(self.values, Money.zero())

    @property
    def weight(self) -> int:
        """How big this series is, ignoring direction. Used for folding."""
        return sum(abs(value).agorot for value in self.values)


@dataclass(frozen=True, slots=True)
class ChartData:
    """The labels down one axis and the series across them."""

    labels: tuple[str, ...]
    series: tuple[Series, ...]
    currency: str = "ILS"

    def __post_init__(self) -> None:
        keys = [item.key for item in self.series]
        if len(set(keys)) != len(keys):
            raise ChartDataError(f"two series share a key: {sorted(keys)}")
        for item in self.series:
            if len(item.values) != len(self.labels):
                raise ChartDataError(
                    f"series {item.key} has {len(item.values)} values for {len(self.labels)} labels"
                )

    @property
    def is_empty(self) -> bool:
        return not self.labels or not self.series

    @property
    def count(self) -> int:
        return len(self.series)

    @property
    def keys(self) -> tuple[str, ...]:
        return tuple(item.key for item in self.series)

    def value(self, series_index: int, point_index: int) -> Money:
        return self.series[series_index].values[point_index]

    def column_total(self, point_index: int) -> Money:
        return sum((item.values[point_index] for item in self.series), Money.zero())

    @property
    def span(self) -> tuple[Money, Money]:
        """The smallest and largest value anywhere, for one axis to cover.

        Zero is included deliberately: bars grow from the baseline, and an
        axis that started at the smallest bar would make a 2% difference
        look like a doubling.
        """
        every = [value for item in self.series for value in item.values]
        if not every:
            return Money.zero(), Money.zero()
        return min(*every, Money.zero()), max(*every, Money.zero())

    @property
    def stacked_span(self) -> tuple[Money, Money]:
        """The same, for a form where the segments add up."""
        if self.is_empty:
            return Money.zero(), Money.zero()
        totals = [self.column_total(index) for index in range(len(self.labels))]
        return min(*totals, Money.zero()), max(*totals, Money.zero())


def plot_value(amount: Money) -> float:
    """The one place an amount becomes a float.

    Qt's geometry is `qreal`, so a coordinate has to be one. Nothing reads
    back from here: every number a person sees is formatted from the
    `Money` this was made from.
    """
    return float(amount.to_decimal())


def plot_decimal(amount: Money) -> Decimal:
    """The exact value, for anything that is not a coordinate."""
    return amount.to_decimal()


def fold_other(
    series: Iterable[Series],
    *,
    limit: int = MAX_SERIES,
    name: str = tr(OTHER_NAME),
) -> tuple[Series, ...]:
    """Keep the largest and gather the rest into one "Other".

    docs/DESIGN.md section 7 gives two ways out of a ninth category, and
    this is the first: the chart keeps `limit - 1` series and sums whatever
    is left into one. The other way is small multiples, which is a screen's
    decision and not this module's.

    The kept series stay in the order they arrived - a fold must not
    reshuffle the colours of the series that survived it - and "Other" goes
    last.
    """
    items = list(series)
    if limit < 2:
        raise ChartDataError(f"folding into {limit} series leaves nothing to fold into")
    if len(items) <= limit:
        return tuple(items)

    ranked = sorted(items, key=lambda item: (-item.weight, item.key))
    kept_keys = {item.key for item in ranked[: limit - 1]}
    kept = [item for item in items if item.key in kept_keys]
    folded = [item for item in items if item.key not in kept_keys]
    length = len(folded[0].values)
    totals = tuple(
        sum((item.values[index] for item in folded), Money.zero()) for index in range(length)
    )
    return (*kept, Series(key=OTHER_KEY, name=name, values=totals))


def renamed(series: Series, name: str) -> Series:
    """A new name, the same entity - so the same colour."""
    return replace(series, name=name)


def labelled(
    labels: Sequence[str], series: Iterable[Series], *, currency: str = "ILS"
) -> ChartData:
    return ChartData(tuple(labels), tuple(series), currency)


__all__ = [
    "OTHER_KEY",
    "OTHER_NAME",
    "ChartData",
    "ChartDataError",
    "Series",
    "fold_other",
    "labelled",
    "plot_decimal",
    "plot_value",
    "renamed",
]
