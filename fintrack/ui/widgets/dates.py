"""Choosing the span of time a screen is about.

The presets are the whole point. "Last 3 months" is one click and is what
somebody actually wants; assembling it from two date fields is six
interactions and an opportunity to be off by a day at each end. The custom
range is still there, behind a hairline at the bottom, for the times it is
genuinely needed.

**Nothing here reads the clock.** `today` is an argument, all the way down,
so "last 3 months" means the same thing in a test in March as it does in a
test in December - and so the one case that breaks naive month arithmetic,
the 31st, can be written down as a test rather than waited for.
"""

from __future__ import annotations

from datetime import date
from enum import StrEnum
from typing import Final

from PySide6.QtCore import QDate, Signal
from PySide6.QtWidgets import (
    QDateEdit,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from fintrack.core.dates import Period, add_months
from fintrack.ui.i18n import names, tr
from fintrack.ui.theme import tokens

CHECK: Final = chr(0x2713)
"""The tick beside the chosen row. A glyph rather than a 16 px icon because
this package has no icon set yet; `tokens.CHECK_SIZE` is the slot it moves
into when there is one. What matters today is that the selection is marked
by something other than colour."""

PAD: Final = chr(0x2007)
"""FIGURE SPACE, the width of a digit. Holds the check's place on the rows
that do not have one, so the labels line up."""


def _to_date(value: QDate) -> date:
    """A QDate as a Python date. Spelled out because `toPython` is typed
    as returning an object, and a date that is secretly something else is
    the kind of thing that surfaces a year later."""
    return date(value.year(), value.month(), value.day())


def _qdate(value: date) -> QDate:
    """Spelled out rather than relying on QDate accepting a Python date,
    which is a PySide convenience and not part of the Qt API."""
    return QDate(value.year, value.month, value.day)


class Preset(StrEnum):
    """The spans worth one click, in the order they are offered."""

    THIS_MONTH = "This month"
    LAST_MONTH = "Last month"
    LAST_3 = "Last 3 months"
    LAST_6 = "Last 6 months"
    LAST_12 = "Last 12 months"
    THIS_YEAR = "This year"

    def period(self, today: date) -> Period:
        """What this preset means on a given day.

        `Period.last_months` counts whole months and includes the one `today`
        is in, so "last 3 months" on the 5th of March is January to March
        entire - not the 5th of December to the 5th of March. A report over
        part of a month compared against whole ones is the kind of wrong that
        looks plausible.

        "Last month" needs no guard against the 31st, though it looks as
        though it should: `add_months` works out the month arithmetically and
        clamps only the day, so a month back from 31 March is 28 February and
        never the 3rd of March. Only the month is read here anyway.
        """
        if self is Preset.THIS_MONTH:
            return Period.of_month(today.year, today.month)
        if self is Preset.LAST_MONTH:
            previous = add_months(today, -1)
            return Period.of_month(previous.year, previous.month)
        if self is Preset.THIS_YEAR:
            return Period.of_year(today.year)
        months = {Preset.LAST_3: 3, Preset.LAST_6: 6, Preset.LAST_12: 12}[self]
        return Period.last_months(months, ending=today)


class DateRangePicker(QWidget):
    """The presets, a tick beside the chosen one, and a custom range below."""

    range_changed = Signal(object)
    """The new `Period`."""

    def __init__(
        self,
        *,
        today: date,
        preset: Preset = Preset.THIS_MONTH,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._today = today
        self._preset: Preset | None = preset
        self._period = preset.period(today)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(tokens.Space.S, tokens.Space.S, tokens.Space.S, tokens.Space.S)
        layout.setSpacing(tokens.Space.XS)

        self._buttons: dict[Preset, QPushButton] = {}
        for option in Preset:
            # No text here: `_refresh` below sets it, with or without
            # the selected marker, and a name given twice is a name two
            # places can disagree about. No mutation of a constructor
            # argument that is overwritten before anybody sees it could
            # be told apart, which is how S56 found this.
            button = QPushButton()
            button.setProperty("variant", "quiet")
            button.setCheckable(True)
            button.setAccessibleName(option.value)
            button.clicked.connect(lambda _=False, chosen=option: self.choose(chosen))
            layout.addWidget(button)
            self._buttons[option] = button

        rule = QFrame()
        rule.setProperty("role", "separator")
        rule.setFrameShape(QFrame.Shape.HLine)
        layout.addWidget(rule)

        footer = QHBoxLayout()
        footer.setSpacing(tokens.Space.S)
        self._from = QDateEdit(_qdate(self._period.start))
        self._to = QDateEdit(_qdate(self._period.end))
        for field, name in ((self._from, "from"), (self._to, "to")):
            field.setCalendarPopup(True)
            field.setAccessibleName(name)
            field.dateChanged.connect(self._custom_changed)
        footer.addWidget(QLabel(tr("From")))
        footer.addWidget(self._from)
        footer.addWidget(QLabel(tr("To")))
        footer.addWidget(self._to)
        layout.addLayout(footer)

        self._mark()

    # -- what is chosen ----------------------------------------------------

    def period(self) -> Period:
        return self._period

    def preset(self) -> Preset | None:
        """The preset in force, or None once the range has been edited by
        hand. A custom range that still claimed to be "last 3 months" would
        make the tick a lie."""
        return self._preset

    def choose(self, preset: Preset) -> None:
        self._preset = preset
        self._set_period(preset.period(self._today))

    def set_custom(self, start: date, end: date) -> None:
        self._preset = None
        self._set_period(Period(start, end))

    # -- internals ---------------------------------------------------------

    def _set_period(self, period: Period) -> None:
        self._period = period
        for field, value in ((self._from, period.start), (self._to, period.end)):
            field.blockSignals(True)
            field.setDate(_qdate(value))
            field.blockSignals(False)
        self._mark()
        self.range_changed.emit(period)

    def _custom_changed(self) -> None:
        start = _to_date(self._from.date())
        end = _to_date(self._to.date())
        if end < start:
            # Refuse rather than swap: swapping would hide a mistyped year,
            # and a report over the wrong decade looks like a bug in the data.
            self._to.blockSignals(True)
            self._to.setDate(_qdate(start))
            self._to.blockSignals(False)
            end = start
        self.set_custom(start, end)

    def _mark(self) -> None:
        """The 16 px check beside the chosen row, and nowhere else."""
        for option, button in self._buttons.items():
            chosen = option is self._preset
            button.setChecked(chosen)
            marker = CHECK if chosen else PAD
            button.setText(f"{marker} {names.preset(option.value)}".strip())


__all__ = ["CHECK", "PAD", "DateRangePicker", "Preset"]
