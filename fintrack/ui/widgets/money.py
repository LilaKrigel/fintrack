"""Showing an amount, and reading one back from a person.

Two widgets and one rule between them: **money never becomes a float**, and
the sign is never carried by colour alone.

`MoneyLabel` writes a direction glyph beside every amount and gives it a
status colour as a third, redundant channel. A user who cannot tell the red
from the green reads the arrow and the sign instead, and gets the same answer.

`MoneyField` holds a `Money` or nothing at all. There is no moment in its life
when the value is a `float` - not while the user is typing, not while it is
being validated. The text goes to `Money.parse`, which either returns exact
agorot or refuses, and a refusal leaves the previous value alone rather than
guessing.
"""

from __future__ import annotations

import re
from typing import Final

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QLabel, QLineEdit, QWidget

from fintrack.core.money import Money, MoneyError

ISOLATE_START: Final = chr(0x2068)
"""FIRST STRONG ISOLATE. Opens a run whose direction is decided by its own
first strong character rather than by the paragraph around it."""

ISOLATE_END: Final = chr(0x2069)
"""POP DIRECTIONAL ISOLATE."""

UP: Final = chr(0x2191)
DOWN: Final = chr(0x2193)
"""The redundant channel. docs/DESIGN.md section 6: money signs never rely on
colour, so income carries an upward glyph and spending a downward one."""

ARABIC_INDIC_ZERO: Final = 0x0660
EXTENDED_ARABIC_INDIC_ZERO: Final = 0x06F0
"""Two more ways to write the digits 0-9. A keyboard set to Arabic produces
the first; a Persian or Urdu layout produces the second. Neither survives
`unicodedata.normalize`, so they are translated here before parsing."""

_DIGIT_MAP: Final = {ARABIC_INDIC_ZERO + offset: ord("0") + offset for offset in range(10)} | {
    EXTENDED_ARABIC_INDIC_ZERO + offset: ord("0") + offset for offset in range(10)
}


def isolate(text: str) -> str:
    """Wrap text so the paragraph around it cannot reorder it.

    An amount beside a Hebrew merchant name beside a Latin tag is three
    directions in one line, and without an isolate the amount's own minus
    sign can end up on the far side of the number. This is the fix Unicode
    provides for it, and it is invisible in every renderer that matters.
    """
    return f"{ISOLATE_START}{text}{ISOLATE_END}"


_NUMBER_CORE: Final = re.compile(r"[\d.,]+")
_GROUPED: Final = re.compile(r"^\d{1,3}(?:,\d{3})*(?:\.\d*)?$")


def grouping_is_coherent(text: str) -> bool:
    """Do the thousands separators in this text separate thousands?

    `Money.parse` strips every separator before reading the number, which is
    right for a file - a statement's own grouping is its business and the
    template already said what the separators are. It is wrong for a person
    mid-keystroke: half of `1,234.50` is `1,2`, and stripped of its comma
    that is twelve shekels. Tab away at that moment and twelve is what gets
    stored.

    So a field refuses grouping that does not group. Text with no comma in it
    is left entirely alone, which is every amount typed by anyone who does
    not use them.
    """
    core = _NUMBER_CORE.search(text)
    if core is None or "," not in core.group():
        return True
    return bool(_GROUPED.match(core.group()))


def to_latin_digits(text: str) -> str:
    """Arabic-Indic digits as the ASCII digits `Money.parse` expects.

    Hebrew has no digits of its own - Hebrew numerals are letters, and no
    keyboard or bank statement produces them for an amount - so the digit
    problem this solves is the Arabic one, which is real in Israel.
    """
    return text.translate(_DIGIT_MAP)


class MoneyLabel(QLabel):
    """One amount, with its sign, its direction glyph and its currency.

    `as_of` becomes a tooltip rather than more text on screen: a balance is
    always as of some moment, and a table that said so in every row would be
    unreadable.
    """

    def __init__(
        self,
        amount: Money | None = None,
        *,
        currency: str = "ILS",
        show_direction: bool = True,
        as_of: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._currency = currency
        self._show_direction = show_direction
        self.setProperty("role", "money")
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.set_amount(amount, as_of=as_of)

    def set_amount(self, amount: Money | None, *, as_of: str | None = None) -> None:
        self._amount = amount
        if amount is None:
            self.setText("")
            self.setAccessibleName("no amount")
            self.setProperty("state", None)
        else:
            self.setText(isolate(self._rendered(amount)))
            self.setAccessibleName(amount.format(currency=self._currency))
            self.setProperty("state", "good" if amount.is_positive else None)
        self.setToolTip(f"as of {as_of}" if as_of else "")
        self._repolish()

    def amount(self) -> Money | None:
        return self._amount

    def _rendered(self, amount: Money) -> str:
        body = amount.format(currency=self._currency, sign="always" if amount else "auto")
        if not self._show_direction or amount.is_zero:
            return body
        return f"{UP if amount.is_positive else DOWN} {body}"

    def _repolish(self) -> None:
        """Qt re-reads a dynamic property only when asked to."""
        style = self.style()
        style.unpolish(self)
        style.polish(self)


class MoneyField(QLineEdit):
    """An amount typed by a person, held as exact agorot or not at all.

    Accepts what people and statements actually write: `1,234.50`, `1234.5`,
    a currency symbol or the word in Hebrew, a trailing minus, parentheses
    for a negative, and the invisible direction marks a Hebrew keyboard
    leaves behind. `Money.parse` does that work; this widget's job is to
    decide what to do when it refuses.

    **What it does is nothing.** Text that will not parse leaves the stored
    value untouched and marks the field, so a half-typed `1,2` does not
    silently become `12` and a mistake does not quietly become a number.
    """

    value_changed = Signal(object)
    """The new `Money`, or `None` when the field is empty."""

    def __init__(
        self,
        value: Money | None = None,
        *,
        currency: str = "ILS",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._currency = currency
        self._value: Money | None = None
        self.setAccessibleName("amount")
        self.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.textEdited.connect(self._read)
        self.editingFinished.connect(self._tidy)
        self.set_value(value)

    # -- the value ---------------------------------------------------------

    def value(self) -> Money | None:
        """Exact agorot, or nothing. Never a float, at any point."""
        return self._value

    def set_value(self, value: Money | None) -> None:
        if value is not None and not isinstance(value, Money):
            raise TypeError(
                f"a money field holds Money, not {type(value).__name__}. "
                "A float here is the bug this whole widget exists to prevent."
            )
        self._value = value
        self.setText("" if value is None else value.format(currency=self._currency))
        self._mark(valid=True)

    @property
    def is_valid(self) -> bool:
        return bool(self.property("state") != "critical")

    # -- reading what was typed -------------------------------------------

    def _read(self, text: str) -> None:
        cleaned = to_latin_digits(text).strip()
        if not cleaned:
            self._value = None
            self._mark(valid=True)
            self.value_changed.emit(None)
            return
        if not grouping_is_coherent(cleaned):
            self._mark(valid=False)
            return
        try:
            parsed = Money.parse(cleaned)
        except MoneyError:
            self._mark(valid=False)
            return
        self._value = parsed
        self._mark(valid=True)
        self.value_changed.emit(parsed)

    def _tidy(self) -> None:
        """Rewrite what was typed in the application's own format.

        Only once the user has finished: reformatting under a moving cursor
        is how a field fights the person using it.
        """
        if self._value is not None and self.is_valid:
            self.setText(self._value.format(currency=self._currency))

    def _mark(self, *, valid: bool) -> None:
        self.setProperty("state", None if valid else "critical")
        self.setToolTip("" if valid else "that is not an amount")
        style = self.style()
        style.unpolish(self)
        style.polish(self)


__all__ = [
    "DOWN",
    "ISOLATE_END",
    "ISOLATE_START",
    "UP",
    "MoneyField",
    "MoneyLabel",
    "grouping_is_coherent",
    "isolate",
    "to_latin_digits",
]
