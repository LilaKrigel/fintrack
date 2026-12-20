"""Which way the interface runs, and keeping pieces of it from reordering.

docs/DESIGN.md section 10 opens with "RTL is a layout mode, not a
translation", and this module is the layout mode. Nothing here knows
any Hebrew; it knows which way a language runs and how to stop a
three-direction line from rearranging itself.

**Mixed direction is the hard part, so the isolate is a function with
a name per thing it wraps.** A Hebrew merchant name beside a Latin
amount beside a `#tag` is three directions in one line, and without
an isolate the amount's minus sign can land on the far side of the
number - a charge of -250 renders as 250-, which is a different
number to anybody skimming. `isolate` is the Unicode fix; the named
wrappers exist so that a call site says what it is protecting, and so
that a test can ask whether every amount on a screen was wrapped.

**Numbers stay Latin.** Not a formatting choice but a rule, and one
this module can check rather than hope for: `has_foreign_digits`
finds Eastern Arabic or Devanagari digits anywhere in a catalogue or
a rendered label.
"""

from __future__ import annotations

import re
import unicodedata
from enum import StrEnum
from typing import Final

from PySide6.QtCore import Qt

ISOLATE_START: Final = "\u2068"
"""FIRST STRONG ISOLATE: the run inside takes its direction from its
own first strong character, and the paragraph around it cannot pull
it apart."""

ISOLATE_END: Final = "\u2069"
"""POP DIRECTIONAL ISOLATE."""

LRM: Final = "\u200e"
RLM: Final = "\u200f"

_FOREIGN_DIGITS: Final = re.compile("[\u0660-\u0669\u06f0-\u06f9\u0966-\u096f]")
"""Eastern Arabic, Persian and Devanagari digits. Hebrew has no digits
of its own, so the rule "numbers stay Latin" is about these."""

_HEBREW: Final = re.compile("[\u0590-\u05ff]")


class Language(StrEnum):
    """What the interface speaks. Two, and the plan says two."""

    ENGLISH = "en"
    HEBREW = "he"

    @property
    def is_rtl(self) -> bool:
        return self is Language.HEBREW

    @property
    def endonym(self) -> str:
        """The language's name in itself, which is what a language
        picker should show: somebody who cannot read the current
        language cannot read "Hebrew" either."""
        return {Language.ENGLISH: "English", Language.HEBREW: "עברית"}[self]


def direction_for(language: Language) -> Qt.LayoutDirection:
    return Qt.LayoutDirection.RightToLeft if language.is_rtl else Qt.LayoutDirection.LeftToRight


def mirrored(alignment: Qt.AlignmentFlag) -> Qt.AlignmentFlag:
    """The same alignment, read from the other side.

    Qt mirrors `AlignLeft` and `AlignRight` automatically for widgets
    that use `AlignAbsolute`-free flags, but a custom-painted widget
    that worked out its own geometry gets no such help - and section
    10 says every one of those must be checked individually.
    """
    if alignment & Qt.AlignmentFlag.AlignLeft:
        return (alignment & ~Qt.AlignmentFlag.AlignLeft) | Qt.AlignmentFlag.AlignRight
    if alignment & Qt.AlignmentFlag.AlignRight:
        return (alignment & ~Qt.AlignmentFlag.AlignRight) | Qt.AlignmentFlag.AlignLeft
    return alignment


def mirrored_columns(columns: list[int] | tuple[int, ...]) -> tuple[int, ...]:
    """A table's column order, reversed for RTL.

    Written over indices rather than widgets so the chart axes and the
    transactions table can share one answer, and so a test can check
    the order without building either.
    """
    return tuple(reversed(tuple(columns)))


# ---------------------------------------------------------------------------
# Isolates
# ---------------------------------------------------------------------------


def isolate(text: str) -> str:
    """Wrap a run so the paragraph around it cannot reorder it.

    Invisible in every renderer that matters, and the difference
    between `-₪250` and `₪250-` in a Hebrew sentence.
    """
    if not text:
        return text
    if text.startswith(ISOLATE_START) and text.endswith(ISOLATE_END):
        # Wrapping twice is harmless to a renderer and confusing to a
        # test that reads the string back, so it is refused here.
        return text
    return f"{ISOLATE_START}{text}{ISOLATE_END}"


def isolated(text: str) -> bool:
    return text.startswith(ISOLATE_START) and text.endswith(ISOLATE_END)


def strip_isolates(text: str) -> str:
    """What a person sees, with the invisible characters taken off.

    Tests compare against this rather than against raw label text,
    because an assertion that fails on two invisible characters tells
    nobody anything.
    """
    return (
        text.replace(ISOLATE_START, "").replace(ISOLATE_END, "").replace(LRM, "").replace(RLM, "")
    )


def amount(text: str) -> str:
    """An amount, which must never reorder. See `isolate`."""
    return isolate(text)


def day(text: str) -> str:
    """A date. `12/03` is two numbers and a slash, and in an RTL
    paragraph the two numbers swap places without this."""
    return isolate(text)


def tag(text: str) -> str:
    """A `#tag`, whose hash is a neutral character and will drift to
    whichever end the paragraph pulls it to."""
    return isolate(text)


# ---------------------------------------------------------------------------
# Checking a string rather than trusting it
# ---------------------------------------------------------------------------


def first_strong(text: str) -> Qt.LayoutDirection | None:
    """Which way a string runs, by its first strongly-directional
    character - the same rule the isolate uses.

    `None` for a string with no strong character at all, such as
    "₪1,234.50", which is exactly the kind of run that takes its
    direction from whatever is around it and is therefore exactly the
    kind that needs wrapping.
    """
    for character in text:
        kind = unicodedata.bidirectional(character)
        if kind == "L":
            return Qt.LayoutDirection.LeftToRight
        if kind in ("R", "AL"):
            return Qt.LayoutDirection.RightToLeft
    return None


def is_neutral(text: str) -> bool:
    """True when nothing in the string says which way it runs.

    The isolate characters need no stripping: their bidirectional
    class is LRI/PDI, neither of which is strong, so `first_strong`
    walks straight past them. Stripping them first was a line no
    mutation could tell apart, so it is gone.
    """
    return first_strong(text) is None


def has_hebrew(text: str) -> bool:
    return bool(_HEBREW.search(text))


def has_foreign_digits(text: str) -> bool:
    """Any digit that is not a Latin one.

    Section 10: numbers stay Latin, `₪1,234.50` and not Hebrew or
    Eastern Arabic numerals.
    """
    return bool(_FOREIGN_DIGITS.search(text))


__all__ = [
    "ISOLATE_END",
    "ISOLATE_START",
    "LRM",
    "RLM",
    "Language",
    "amount",
    "day",
    "direction_for",
    "first_strong",
    "has_foreign_digits",
    "has_hebrew",
    "is_neutral",
    "isolate",
    "isolated",
    "mirrored",
    "mirrored_columns",
    "strip_isolates",
    "tag",
]
