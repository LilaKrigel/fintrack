"""The month day by day, with the balance carried along beside it.

S31 answers "where will I be at the end of the month". This answers
the question people actually ask, which is "when does it go wrong" -
and those are different questions, because a month that ends at
seventeen thousand can go three hundred under on the 12th and the
closing figure says nothing about it.

**The calendar is a view of the forecast, not a second calculation.**
It is built from a `Forecast` and adds nothing to it: every day's
movement is that day's items and the running balance is their
cumulative sum. So the last day's closing balance *is* the forecast's
closing balance, which is the acceptance criterion of this package and
is asserted as an identity rather than as two numbers that happen to
agree.

**A day that dips and recovers has still dipped.** Rent on the 28th
and the salary on the 28th leave the day closing well in the black and
the balance underwater somewhere in the middle of it. Nobody knows
which the bank posts first, so the day reports both its closing
balance and its lowest point, and `is_negative` means the lowest -
because the overdraft fee is charged on the dip, not on the close.

**Every day exists, including the empty ones.** A calendar with holes
where nothing happened cannot be laid out as a grid, and the running
balance has to be readable on a day with no items - that is most of
them, and it is what a person scrolls through looking for the first
day in red.

This module names `fintrack.core.calendar`, which shadows nothing:
imports here are absolute, so `core/dates.py` still gets the standard
library's `calendar` when it asks for it.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Final

from fintrack.core.forecast import Expected, Forecast, in_order
from fintrack.core.money import Money

SUNDAY: Final = 6
"""`date.weekday()` numbers Monday 0 to Sunday 6. An Israeli week
starts on Sunday, so that is the default first column."""

DAYS_IN_WEEK: Final = 7

WEEKDAY_NAMES: Final = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)

MAX_DAYS: Final = 1100
"""Three years. A limit rather than an unbounded loop, because a bad
`until` should raise instead of exhausting the machine."""


class CalendarError(ValueError):
    """A calendar that cannot be built as asked."""


# ---------------------------------------------------------------------------
# One day
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Day:
    """One date: what happens, and where the balance is before and after."""

    when: date
    opening: Money
    items: tuple[Expected, ...] = ()

    @property
    def movement(self) -> Money:
        return sum((item.amount for item in self.items), Money.zero())

    @property
    def closing(self) -> Money:
        return self.opening + self.movement

    @property
    def lowest(self) -> Money:
        """The worst the balance gets during the day.

        Items are already ordered money-out-first by S31, so this is
        the balance after the last outgoing. On a day where rent and a
        salary land together it is a long way below the closing figure,
        and it is the one the bank charges for.
        """
        running = self.opening
        worst = self.opening
        for item in self.items:
            running = running + item.amount
            worst = min(worst, running)
        return worst

    @property
    def is_negative(self) -> bool:
        """Whether this day goes under at any point, not merely ends under."""
        return self.lowest.is_negative

    @property
    def has_items(self) -> bool:
        return bool(self.items)

    @property
    def outgoing(self) -> Money:
        return sum((item.amount for item in self.items if item.is_outgoing), Money.zero())

    @property
    def incoming(self) -> Money:
        return sum((item.amount for item in self.items if item.is_incoming), Money.zero())

    @property
    def is_payday(self) -> bool:
        return self.incoming.is_positive

    @property
    def sentence(self) -> str:
        if not self.has_items:
            return f"{self.when.isoformat()}  -  {self.closing.format()}"
        return (
            f"{self.when.isoformat()}  {len(self.items)} item"
            f"{'s' if len(self.items) != 1 else ''}  {self.closing.format()}"
        )


# ---------------------------------------------------------------------------
# The calendar
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Calendar:
    """Every day of the forecast's window, in order."""

    days: tuple[Day, ...] = ()
    opening: Money = field(default_factory=Money.zero)

    @property
    def closing(self) -> Money:
        """Where the window ends.

        The last day's closing balance, which is the same number as
        `Forecast.closing` because it is the same sum of the same
        items - the acceptance criterion of this package.
        """
        return self.days[-1].closing if self.days else self.opening

    @property
    def start(self) -> date:
        if not self.days:
            raise CalendarError("an empty calendar has no first day")
        return self.days[0].when

    @property
    def end(self) -> date:
        if not self.days:
            raise CalendarError("an empty calendar has no last day")
        return self.days[-1].when

    def day(self, when: date) -> Day:
        for item in self.days:
            if item.when == when:
                return item
        raise CalendarError(f"{when.isoformat()} is not in this calendar")

    @property
    def busy(self) -> tuple[Day, ...]:
        """Only the days something happens on, for a list rather than a grid."""
        return tuple(day for day in self.days if day.has_items)

    @property
    def negative_days(self) -> tuple[Day, ...]:
        return tuple(day for day in self.days if day.is_negative)

    @property
    def first_negative(self) -> Day | None:
        """The day a person needs to know about, which is the first one."""
        return self.negative_days[0] if self.negative_days else None

    @property
    def lowest(self) -> tuple[date, Money]:
        """The worst point of the window and the day it happens on."""
        if not self.days:
            raise CalendarError("an empty calendar has no lowest point")
        worst = min(self.days, key=lambda day: day.lowest.agorot)
        return worst.when, worst.lowest

    @property
    def goes_negative(self) -> bool:
        return bool(self.negative_days)

    def weeks(self, *, first_weekday: int = SUNDAY) -> list[tuple[Day | None, ...]]:
        """The days laid out in rows of seven, padded at both ends.

        `None` marks a cell outside the window rather than a day with
        nothing on it - a grid has to distinguish "this is not part of
        the month" from "nothing happened", and an empty `Day` already
        means the second.
        """
        if not self.days:
            return []
        if not 0 <= first_weekday <= DAYS_IN_WEEK - 1:
            raise CalendarError(f"{first_weekday} is not a weekday")

        lead = (self.days[0].when.weekday() - first_weekday) % DAYS_IN_WEEK
        cells: list[Day | None] = [None] * lead + list(self.days)
        while len(cells) % DAYS_IN_WEEK:
            cells.append(None)
        return [
            tuple(cells[index : index + DAYS_IN_WEEK])
            for index in range(0, len(cells), DAYS_IN_WEEK)
        ]


def weekday_names(*, first_weekday: int = SUNDAY) -> tuple[str, ...]:
    """The column headings, rotated to match `weeks`."""
    if not 0 <= first_weekday <= DAYS_IN_WEEK - 1:
        raise CalendarError(f"{first_weekday} is not a weekday")
    return tuple(
        WEEKDAY_NAMES[(first_weekday + offset) % DAYS_IN_WEEK] for offset in range(DAYS_IN_WEEK)
    )


# ---------------------------------------------------------------------------
# Building it
# ---------------------------------------------------------------------------


def days_between(start: date, end: date) -> list[date]:
    if end < start:
        raise CalendarError("a calendar cannot end before it starts")
    span = (end - start).days + 1
    if span > MAX_DAYS:
        raise CalendarError(f"{span} days is more calendar than this is meant for")
    return [start + timedelta(days=offset) for offset in range(span)]


def group_by_day(items: Iterable[Expected]) -> dict[date, list[Expected]]:
    """Items keyed by their date, each day's list in S31's order."""
    grouped: dict[date, list[Expected]] = {}
    for item in in_order(items):
        grouped.setdefault(item.when, []).append(item)
    return grouped


def from_forecast(forecast: Forecast) -> Calendar:
    """Lay a forecast out one day at a time.

    Adds nothing: the running balance is the cumulative sum of the same
    items, which is why the last day agrees with `Forecast.closing` by
    construction rather than by coincidence.
    """
    grouped = group_by_day(forecast.items)
    running = forecast.opening
    days: list[Day] = []
    for when in days_between(forecast.today, forecast.until):
        day = Day(when, running, tuple(grouped.get(when, ())))
        days.append(day)
        running = day.closing
    return Calendar(tuple(days), forecast.opening)


def running_balance(calendar: Calendar) -> list[tuple[date, Money]]:
    """The series a sparkline wants: one closing balance per day."""
    return [(day.when, day.closing) for day in calendar.days]


def summary(days: Sequence[Day]) -> tuple[Money, Money]:
    """Everything out and everything in across a span of days."""
    return (
        sum((day.outgoing for day in days), Money.zero()),
        sum((day.incoming for day in days), Money.zero()),
    )


__all__ = [
    "DAYS_IN_WEEK",
    "MAX_DAYS",
    "SUNDAY",
    "WEEKDAY_NAMES",
    "Calendar",
    "CalendarError",
    "Day",
    "days_between",
    "from_forecast",
    "group_by_day",
    "running_balance",
    "summary",
    "weekday_names",
]
