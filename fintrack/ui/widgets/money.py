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
from typing import Final, Literal

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import QLabel, QLineEdit, QSizePolicy, QWidget

from fintrack.core.money import Money, MoneyError
from fintrack.ui.i18n import ISOLATE_END, ISOLATE_START, isolate, tr

# S41 wrote its own isolate before there was an `i18n` package. S53
# made that package the one place the rule lives, so these are the
# same objects rather than a second copy able to drift from the first
# - and `isolate` there refuses to wrap twice, which this one did not.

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

    **`as_magnitude` is for an amount that has no direction**, and the
    default is wrong often enough to need the option. An arrow, an
    explicit `+` and a green tint together say "this went up, and that is
    good news". That is true of income and of a change in a balance. It is
    not true of a size: an alert saying a category is ₪2,379 over budget
    was drawn as `↑ +₪2,379.00` in green, which is the picture of a
    windfall; a balance sheet drew `↑` beside every asset *and* every debt
    it listed, including the mortgage. A magnitude gets no arrow, no
    forced sign and no status colour - a negative still shows its minus,
    because that is the number and not a direction.
    """

    def __init__(
        self,
        amount: Money | None = None,
        *,
        currency: str = "ILS",
        show_direction: bool = True,
        as_magnitude: bool = False,
        as_of: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._currency = currency
        self._show_direction = show_direction and not as_magnitude
        self._as_magnitude = as_magnitude
        self.setProperty("role", "money")
        # Never narrower than the number it holds. A shrunk `QLabel`
        # does not elide, it cuts, and in a right-to-left row the cut
        # lands on the left - so -₪326.13 was drawn as "13" beside a
        # merchant name that had taken the width. A truncated amount is
        # worse than no amount: it is a different number and it still
        # looks like data.
        #
        # **This line is belt-and-braces, and the sweep says so.**
        # Changing it to `Preferred` - which does let Qt shrink a label
        # below its own hint - was not detectable on any of the nine
        # screens at 1100, 760 or 560 pixels, the last of these already
        # narrower than the 1366px floor in docs/DESIGN.md. What
        # actually saves the figure is that the name beside it is an
        # `Eliding` with an `Ignored` horizontal policy, so the name
        # yields to nothing and the amount is never asked to give way.
        # The line stays because "the amount is the incompressible one"
        # is the rule, and a future row that pairs this widget with
        # something less generous should not have to rediscover it. It
        # is a second control in the sweep rather than an untested claim.
        self.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Preferred)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.set_amount(amount, as_of=as_of)

    def set_amount(self, amount: Money | None, *, as_of: str | None = None) -> None:
        self._amount = amount
        if amount is None:
            self.setText("")
            self.setAccessibleName(tr("no amount"))
            self.setProperty("state", None)
        else:
            self.setText(isolate(self._rendered(amount)))
            self.setAccessibleName(amount.format(currency=self._currency))
            good = amount.is_positive and not self._as_magnitude
            self.setProperty("state", "good" if good else None)
        self.setToolTip(tr("as of {}").format(as_of) if as_of else "")
        self._repolish()

    def amount(self) -> Money | None:
        return self._amount

    def _rendered(self, amount: Money) -> str:
        sign: Literal["auto", "always"] = "auto" if self._as_magnitude or not amount else "always"
        body = amount.format(currency=self._currency, sign=sign)
        if not self._show_direction or amount.is_zero:
            return body
        return f"{UP if amount.is_positive else DOWN} {body}"

    def _repolish(self) -> None:
        """Qt re-reads a dynamic property only when asked to."""
        style = self.style()
        style.unpolish(self)
        style.polish(self)
        self._claim_its_width()

    def changeEvent(self, event: QEvent) -> None:
        """The type scale is a setting, so the width is not fixed once."""
        super().changeEvent(event)
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self._claim_its_width()

    def _claim_its_width(self) -> None:
        """Refuse to be drawn narrower than the number in this label.

        A `Minimum` size policy says the hint *is* the minimum, and for
        most of this application that was enough. It was not enough in a
        crowded row: a header carrying two arrows, a month, two buttons
        and a named amount handed this label 139 pixels of the 140 it
        asked for, and one pixel is the difference between `+₪5,908.80`
        and `+₪5,908.8` - which reads as a real amount and is not one.

        So the minimum is set outright rather than implied. Every place
        that has run into this - a day cell, a balance-sheet row, this
        header - fixed it locally by letting the text beside the figure
        elide, and each of those is right and none of them is the rule.
        The rule is that an amount is the incompressible thing on its
        row, and it belongs here, once, where every amount in the
        program inherits it. What gives way instead is whatever is
        elastic beside it; where nothing is, the layout grows and its
        container scrolls.
        """
        self.setMinimumWidth(self.sizeHint().width())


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
        self.setAccessibleName(tr("amount"))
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
        self.setText(tr("" if value is None else value.format(currency=self._currency)))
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
        self.setToolTip(tr("" if valid else "that is not an amount"))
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
