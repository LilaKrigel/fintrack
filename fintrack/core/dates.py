"""Dates, periods, and the Israeli credit-card billing cycle.

**Dates are never guessed.** `03/04/2026` is the 3rd of April in Israel and the
4th of March in America, and a parser that picks one silently corrupts a year
of data in a way nobody notices until a report looks wrong. So `parse_date`
takes the format as a required argument, supplied by the import template, and
there is deliberately no function here that infers one.

The other thing this module knows is that an Israeli card purchase and its
debit are different events on different dates - which is why every transaction
carries both (docs/DESIGN.md section 4).

Nothing here reads the clock. Anything that needs "today" takes it as an
argument, so every calculation is reproducible in a test.
"""

from __future__ import annotations

import calendar
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Final, Literal, NamedTuple

_BIDI_MARKS: Final = "\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
"""Invisible direction marks, common in Hebrew exports and meaningless here."""


class DateFormatOption(NamedTuple):
    """One choice in the import mapping wizard.

    The example is kept separate from the description so the wizard can show a
    real rendering of the date, and so a test can check that each format
    actually parses its own example - a list of formats nobody has verified is
    a list of future bugs.
    """

    fmt: str
    example: str
    description: str


COMMON_DATE_FORMATS: Final = (
    DateFormatOption("%d/%m/%Y", "31/12/2026", "Day first, four-digit year"),
    DateFormatOption("%d/%m/%y", "31/12/26", "Day first, two-digit year"),
    DateFormatOption("%d.%m.%Y", "31.12.2026", "Day first, dots"),
    DateFormatOption("%d-%m-%Y", "31-12-2026", "Day first, dashes"),
    DateFormatOption("%Y-%m-%d", "2026-12-31", "ISO, year first"),
    DateFormatOption("%m/%d/%Y", "12/31/2026", "Month first (American)"),
    DateFormatOption("%d/%m/%Y %H:%M", "31/12/2026 14:30", "Day first, with a time"),
    DateFormatOption("%Y-%m-%d %H:%M:%S", "2026-12-31 14:30:00", "ISO, with a time"),
)
"""Offered in the mapping wizard so the user picks by recognising their own
data rather than by reading strftime codes."""

ISO: Final = "%Y-%m-%d"


class DateError(ValueError):
    """A value could not be read as a date in the format given."""


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------


def parse_date(text: str, fmt: str) -> date:
    """Read a date in a known format.

    `fmt` is required and comes from the import template. Two-digit years
    follow Python's rule: 69-99 mean 1969-1999, 00-68 mean 2000-2068.

        >>> parse_date("03/04/2026", "%d/%m/%Y")
        datetime.date(2026, 4, 3)
        >>> parse_date("03/04/2026", "%m/%d/%Y")
        datetime.date(2026, 3, 4)
    """
    if not isinstance(text, str):
        raise TypeError(f"expected str, got {type(text).__name__}")
    cleaned = unicodedata.normalize("NFKC", text)
    cleaned = cleaned.translate({ord(ch): None for ch in _BIDI_MARKS}).strip()
    if not cleaned:
        raise DateError("the date is empty")
    try:
        return datetime.strptime(cleaned, fmt).date()
    except ValueError as exc:
        raise DateError(f"{text!r} is not a date in the format {fmt!r}") from exc


def to_iso(value: date) -> str:
    """The storage form. Every date column holds exactly this."""
    return value.strftime(ISO)


def from_iso(text: str) -> date:
    """Read back the storage form."""
    return parse_date(text, ISO)


# ---------------------------------------------------------------------------
# Month arithmetic
# ---------------------------------------------------------------------------


def days_in_month(year: int, month: int) -> int:
    return calendar.monthrange(year, month)[1]


def clamp_day(year: int, month: int, day: int) -> date:
    """The given day of that month, or its last day if the month is shorter.

    The 31st of February is the 28th, or the 29th in a leap year. Standing
    orders and card charge days both need this.
    """
    return date(year, month, min(day, days_in_month(year, month)))


def add_months(value: date, months: int) -> date:
    """Shift by whole months, clamping the day. 31 Jan + 1 month = 28 Feb."""
    total = value.year * 12 + (value.month - 1) + months
    return clamp_day(total // 12, total % 12 + 1, value.day)


def month_start(value: date) -> date:
    return value.replace(day=1)


def month_end(value: date) -> date:
    return date(value.year, value.month, days_in_month(value.year, value.month))


# ---------------------------------------------------------------------------
# Credit-card billing cycles
# ---------------------------------------------------------------------------


class BillingCycle(NamedTuple):
    """One card statement period and the day it is debited."""

    start: date
    end: date
    charge_date: date

    def contains(self, value: date) -> bool:
        return self.start <= value <= self.end


def israeli_billing_cycle(purchase: date, charge_day: int, *, cutoff_days: int = 0) -> BillingCycle:
    """Which statement a purchase lands on, and when it is actually debited.

    An Israeli card bills on a fixed day of the month - commonly the 2nd, 10th
    or 15th. A purchase made on 20 November with a charge day of the 10th is
    debited on 10 December: a different month from the one it was spent in.

    `cutoff_days` is the gap between the cycle closing and the money leaving,
    which issuers do have and which varies between them. It defaults to zero
    because the right value belongs to the account, not to this function.

        >>> israeli_billing_cycle(date(2026, 11, 20), 10)
        BillingCycle(start=datetime.date(2026, 11, 11),
                     end=datetime.date(2026, 12, 10),
                     charge_date=datetime.date(2026, 12, 10))
    """
    if not 1 <= charge_day <= 31:
        raise ValueError(f"charge_day must be between 1 and 31, got {charge_day}")
    if cutoff_days < 0:
        raise ValueError("cutoff_days cannot be negative")

    year, month = purchase.year, purchase.month
    for _ in range(4):  # at most a couple of steps, but never loop forever
        charge_date = clamp_day(year, month, charge_day)
        if charge_date - timedelta(days=cutoff_days) >= purchase:
            break
        month += 1
        if month > 12:
            year, month = year + 1, 1
    else:  # pragma: no cover - unreachable for any valid charge_day
        raise ValueError(f"no billing cycle found for {purchase} with charge day {charge_day}")

    end = charge_date - timedelta(days=cutoff_days)
    previous_year, previous_month = (year, month - 1) if month > 1 else (year - 1, 12)
    previous_end = clamp_day(previous_year, previous_month, charge_day) - timedelta(
        days=cutoff_days
    )
    return BillingCycle(start=previous_end + timedelta(days=1), end=end, charge_date=charge_date)


# ---------------------------------------------------------------------------
# Periods
# ---------------------------------------------------------------------------

PeriodKind = Literal["month", "quarter", "year", "custom"]


@dataclass(frozen=True)
class Period:
    """A span of dates, both ends included.

    Both ends are inclusive because that is how a person reads "1 to 31
    January", and an off-by-one at a month boundary silently moves a
    transaction between reports.
    """

    start: date
    end: date
    kind: PeriodKind = "custom"

    def __post_init__(self) -> None:
        if self.end < self.start:
            raise ValueError(f"a period cannot end ({self.end}) before it starts ({self.start})")

    # -- builders ----------------------------------------------------------

    @classmethod
    def of_month(cls, year: int, month: int) -> Period:
        first = date(year, month, 1)
        return cls(first, month_end(first), "month")

    @classmethod
    def of_quarter(cls, year: int, quarter: int) -> Period:
        if not 1 <= quarter <= 4:
            raise ValueError(f"quarter must be 1-4, got {quarter}")
        first = date(year, (quarter - 1) * 3 + 1, 1)
        return cls(first, month_end(add_months(first, 2)), "quarter")

    @classmethod
    def of_year(cls, year: int) -> Period:
        return cls(date(year, 1, 1), date(year, 12, 31), "year")

    @classmethod
    def containing(cls, value: date, kind: PeriodKind = "month") -> Period:
        if kind == "month":
            return cls.of_month(value.year, value.month)
        if kind == "quarter":
            return cls.of_quarter(value.year, (value.month - 1) // 3 + 1)
        if kind == "year":
            return cls.of_year(value.year)
        raise ValueError(f"cannot build a {kind} period around a date")

    @classmethod
    def last_months(cls, count: int, *, ending: date) -> Period:
        """The `count` whole months up to and including the one `ending` is in."""
        if count < 1:
            raise ValueError("need at least one month")
        last = Period.of_month(ending.year, ending.month)
        first = add_months(last.start, -(count - 1))
        return cls(month_start(first), last.end, "custom")

    # -- questions ---------------------------------------------------------

    def contains(self, value: date) -> bool:
        return self.start <= value <= self.end

    def __contains__(self, value: date) -> bool:
        return self.contains(value)

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1

    def iter_months(self) -> Iterator[date]:
        """The first day of every month this period touches."""
        current = month_start(self.start)
        while current <= self.end:
            yield current
            current = add_months(current, 1)

    def iter_days(self) -> Iterator[date]:
        current = self.start
        while current <= self.end:
            yield current
            current += timedelta(days=1)

    def previous(self) -> Period:
        """The comparable period before this one, for year-on-year and
        month-on-month reporting."""
        if self.kind == "month":
            before = add_months(self.start, -1)
            return Period.of_month(before.year, before.month)
        if self.kind == "quarter":
            before = add_months(self.start, -3)
            return Period.of_quarter(before.year, (before.month - 1) // 3 + 1)
        if self.kind == "year":
            return Period.of_year(self.start.year - 1)
        length = self.days
        return Period(self.start - timedelta(days=length), self.start - timedelta(days=1))

    def same_period_last_year(self) -> Period:
        if self.kind == "month":
            return Period.of_month(self.start.year - 1, self.start.month)
        if self.kind == "quarter":
            return Period.of_quarter(self.start.year - 1, (self.start.month - 1) // 3 + 1)
        if self.kind == "year":
            return Period.of_year(self.start.year - 1)
        return Period(add_months(self.start, -12), add_months(self.end, -12))

    def __str__(self) -> str:
        if self.kind == "month":
            return self.start.strftime("%B %Y")
        if self.kind == "quarter":
            return f"Q{(self.start.month - 1) // 3 + 1} {self.start.year}"
        if self.kind == "year":
            return str(self.start.year)
        return f"{to_iso(self.start)} to {to_iso(self.end)}"
