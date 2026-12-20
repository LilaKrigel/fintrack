"""English display names for the enums the interface shows.

An enum member's `value` is a stable identifier: it goes in the
database, in `he.ts` keys, in saved settings, and changing it breaks
all three. What a person reads is a different string that happens to
have looked the same, because `AccountKind.CHECKING.value.title()` is
"Checking" and nobody noticed the difference until the interface was
asked to speak Hebrew - at which point every one of those came out in
English on an otherwise translated screen.

So the two are separated here. The identifier stays in `core`; the
word a person reads lives in this table and goes through `tr` like
every other word. S56's Hebrew screenshots found forty-odd of these.

**This is the only place in `i18n` that contains English.** Everything
else in the package is machinery. The words are here rather than in
each screen so that a kind shown on three screens is one entry rather
than three that can disagree.
"""

from __future__ import annotations

from typing import Final

from fintrack.core.models import AccountKind
from fintrack.storage.backup import Cadence
from fintrack.ui.i18n.catalogue import tr
from fintrack.ui.theme.tokens import Mode

ACCOUNT_KINDS: Final[dict[AccountKind, str]] = {
    AccountKind.CHECKING: "Current account",
    AccountKind.SAVINGS: "Savings",
    AccountKind.CARD: "Credit card",
    AccountKind.CASH: "Cash",
    AccountKind.LOAN: "Loan",
    AccountKind.INVESTMENT: "Investment",
    AccountKind.PENSION: "Pension",
    AccountKind.PROPERTY: "Property",
    AccountKind.OTHER: "Other",
}
"""Not `value.title()`. "Checking" is an American word for it; the
account a household in Israel has is a current account, and the enum
member is called CHECKING for reasons that are about the database."""

THEMES: Final[dict[Mode, str]] = {
    Mode.LIGHT: "Light",
    Mode.DARK: "Dark",
}

CADENCES: Final[dict[Cadence, str]] = {
    Cadence.OFF: "Never",
    Cadence.DAILY: "Every day",
    Cadence.WEEKLY: "Every week",
    Cadence.MONTHLY: "Every month",
}
"""Phrases rather than adjectives. The control reads "Back up: every
week", which is a sentence; "Back up: weekly" is a form field."""

WEEKDAYS: Final[tuple[str, ...]] = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)
"""Monday first, matching `date.weekday()`. Which day a *week* starts
on is the setting this feeds; it is not the order of this list."""


PRESETS: Final[dict[str, str]] = {
    "This month": "This month",
    "Last month": "Last month",
    "Last 3 months": "Last 3 months",
    "Last 6 months": "Last 6 months",
    "Last 12 months": "Last 12 months",
    "This year": "This year",
}
"""The date-range presets. `Preset` is a `StrEnum` whose values were
written as the words to show, which worked until the interface was
asked to speak Hebrew. Keyed by the value so a caller needs nothing
but the member, and separate from the enum so that the identifier
stays an identifier - see `View` in `views/reports.py` for what
happens when it does not."""


def preset(value: str) -> str:
    """A date-range preset's name. Unknown values pass through, so a
    preset added later shows its own text rather than nothing."""
    return tr(PRESETS.get(value, value))


def account_kind(kind: AccountKind) -> str:
    return tr(ACCOUNT_KINDS[kind])


def theme(mode: Mode) -> str:
    return tr(THEMES[mode])


def cadence(how_often: Cadence) -> str:
    return tr(CADENCES[how_often])


def weekday(number: int) -> str:
    """The name of a weekday, numbered as `date.weekday()` does."""
    return tr(WEEKDAYS[number % len(WEEKDAYS)])


__all__ = [
    "ACCOUNT_KINDS",
    "CADENCES",
    "PRESETS",
    "THEMES",
    "WEEKDAYS",
    "account_kind",
    "cadence",
    "preset",
    "theme",
    "weekday",
]
