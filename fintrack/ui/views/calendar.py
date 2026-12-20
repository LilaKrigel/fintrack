"""What is due and what arrives, day by day, with the balance underneath.

docs/DESIGN.md section 8: a month grid, each day showing its items and the
running projected balance under the date, days that would go negative
marked with the `critical` colour **and** an icon, and a sidebar of the
month's items.

**The week starts on Sunday.** This application's first locale is Israel,
where it does. `figures.weeks_of` takes the first weekday rather than
assuming, so the day this changes it is one argument.

**Empty cells are empty, not borrowed.** A grid that filled its corners
with 30 November and 1 January would have to put a running balance under
those dates too, computed from a different month's arithmetic. The
padding is blank.

**A negative day is marked three ways.** The colour is the third channel,
never the first: the cell carries a warning glyph, its accessible name
says the balance goes negative, and the `critical` token colours it -
docs/DESIGN.md section 6, and `critical` is one of the two status colours
that does not clear contrast on the light surface by itself.

**The running balance is cash, on the charge date.** A card purchase is
not cash leaving an account; the monthly debit that is cash leaving is a
row S30 has not created yet, so a card's charge day is not on this grid.
That is recorded as an open gap rather than faked.
"""

from __future__ import annotations

from datetime import date
from typing import Final

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from fintrack.core.dates import Period, add_months
from fintrack.core.money import Money
from fintrack.storage.repositories import Repositories
from fintrack.ui.i18n import tr
from fintrack.ui.theme import tokens
from fintrack.ui.views.figures import (
    Day,
    Drill,
    calendar_days,
    human_day,
    weekday_names,
    weeks_of,
)
from fintrack.ui.views.overview import Drillable, clear_layout
from fintrack.ui.widgets import EmptyState, MoneyLabel

THIS_MONTH: Final = "What is due this month"
NOTHING_DUE: Final = "Nothing is dated in this month."
GOES_NEGATIVE: Final = "goes negative"
PREVIOUS: Final = "Previous month"
NEXT: Final = "Next month"
TODAY: Final = "Today"

NEGATIVE_GLYPH: Final = chr(0x26A0)
EMPTY_GLYPH: Final = chr(0x25A6)

MORE_ITEMS: Final = "+{count} more"
ITEMS_PER_CELL: Final = 3
"""How many items a cell names before it counts the rest. A cell is the
height of a row in a six-row grid, and a fourth line is what makes the
grid scroll instead of fitting on the screen."""


class DayCell(Drillable):
    """One day: its number, what happens, and the balance afterwards."""

    def __init__(self, day: Day, *, is_today: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(
            Drill(human_day(day.on), day.movement, day.filters),
            role="surface",
            parent=parent,
        )
        self._day = day

        box = QVBoxLayout(self)
        box.setContentsMargins(tokens.Space.XS, tokens.Space.XS, tokens.Space.XS, tokens.Space.XS)
        box.setSpacing(0)

        head = QHBoxLayout()
        head.setSpacing(tokens.Space.XS)
        self.number = QLabel(str(day.on.day))
        self.number.setProperty("role", "label")
        head.addWidget(self.number)
        head.addStretch(1)
        self.flag = QLabel(tr(NEGATIVE_GLYPH if day.goes_negative else ""))
        self.flag.setProperty("state", "critical" if day.goes_negative else None)
        head.addWidget(self.flag)
        box.addLayout(head)

        self.balance = MoneyLabel(day.closing, show_direction=False)
        self.balance.setProperty("role", "caption")
        if day.goes_negative:
            self.balance.setProperty("state", "critical")
        box.addWidget(self.balance)

        for item in day.items[:ITEMS_PER_CELL]:
            line = QLabel(f"{item.name} {item.amount.format()}")
            line.setProperty("role", "caption")
            box.addWidget(line)
        extra = len(day.items) - ITEMS_PER_CELL
        if extra > 0:
            more = QLabel(tr(MORE_ITEMS).format(count=extra))
            more.setProperty("role", "caption")
            box.addWidget(more)
        box.addStretch(1)

        if is_today:
            self.setProperty("state", "good")

        self.setAccessibleName(self._spoken(is_today=is_today))

    @property
    def day(self) -> Day:
        return self._day

    @property
    def is_flagged(self) -> bool:
        """Marked as a day the balance goes negative."""
        return bool(self.flag.text())

    def _spoken(self, *, is_today: bool) -> str:
        parts = [human_day(self._day.on)]
        if is_today:
            parts.append(tr(TODAY).lower())
        parts.append(f"balance {self._day.closing.format()}")
        if self._day.goes_negative:
            parts.append(tr(GOES_NEGATIVE))
        if self._day.items:
            parts.append(f"{len(self._day.items)} items")
        return ", ".join(parts)


class CalendarView(QWidget):
    """A month of days, and the month's items beside them."""

    drill_through = Signal(object)
    month_changed = Signal(object)
    """The `Period` now shown."""

    def __init__(
        self,
        repos: Repositories,
        *,
        today: date | None = None,
        month: date | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._repos = repos
        self._today = today if today is not None else date.today()
        start = month if month is not None else self._today
        self._period = Period.containing(start, "month")
        self._days: list[Day] = []

        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(tokens.Space.M)
        column.addLayout(self._build_header())

        body = QHBoxLayout()
        body.setSpacing(tokens.Space.M)
        body.addWidget(self._build_grid(), 3)
        body.addWidget(self._build_sidebar(), 1)
        column.addLayout(body, 1)

        self.refresh()

    # -- the skeleton ------------------------------------------------------

    def _build_header(self) -> QHBoxLayout:
        line = QHBoxLayout()
        line.setSpacing(tokens.Space.S)

        self.previous = QPushButton(chr(0x2039))
        self.previous.setProperty("variant", "quiet")
        self.previous.setAccessibleName(tr(PREVIOUS))
        self.previous.clicked.connect(lambda: self.step(-1))
        line.addWidget(self.previous)

        self.title = QLabel()
        self.title.setProperty("role", "h2")
        line.addWidget(self.title)

        self.next = QPushButton(chr(0x203A))
        self.next.setProperty("variant", "quiet")
        self.next.setAccessibleName(tr(NEXT))
        self.next.clicked.connect(lambda: self.step(1))
        line.addWidget(self.next)
        line.addStretch(1)

        self.closing = MoneyLabel(Money.zero(), show_direction=False)
        line.addWidget(self.closing)
        return line

    def _build_grid(self) -> QWidget:
        card = QFrame()
        card.setProperty("role", "card")
        self.grid = QGridLayout(card)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(tokens.HAIRLINE * 2)
        for column, name in enumerate(weekday_names()):
            label = QLabel(name)
            label.setProperty("role", "caption")
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.grid.addWidget(label, 0, column)
        return card

    def _build_sidebar(self) -> QWidget:
        card = QFrame()
        card.setProperty("role", "card")
        box = QVBoxLayout(card)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(tokens.Space.S)

        title = QLabel(tr(THIS_MONTH))
        title.setProperty("role", "h2")
        box.addWidget(title)

        self.sidebar_rows = QVBoxLayout()
        self.sidebar_rows.setSpacing(tokens.Space.XS)
        box.addLayout(self.sidebar_rows)
        box.addStretch(1)

        self.sidebar_empty = EmptyState(EMPTY_GLYPH, tr(NOTHING_DUE))
        box.addWidget(self.sidebar_empty)
        return card

    # -- filling it in -----------------------------------------------------

    def refresh(self) -> None:
        self._days = calendar_days(self._repos, self._period)
        self.title.setText(str(self._period))
        self.closing.set_amount(self._days[-1].closing if self._days else Money.zero())
        self._fill_grid()
        self._fill_sidebar()

    def _fill_grid(self) -> None:
        for index in reversed(range(self.grid.count())):
            item = self.grid.itemAt(index)
            widget = None if item is None else item.widget()
            if isinstance(widget, DayCell):
                self.grid.removeWidget(widget)
                widget.setParent(None)

        by_date = {day.on: day for day in self._days}
        self.cells: list[DayCell] = []
        for row, week in enumerate(weeks_of(self._period), start=1):
            for column, on in enumerate(week):
                if on is None:
                    continue
                cell = DayCell(by_date[on], is_today=on == self._today)
                cell.activated.connect(self.drill_through.emit)
                self.grid.addWidget(cell, row, column)
                self.cells.append(cell)

    def _fill_sidebar(self) -> None:
        clear_layout(self.sidebar_rows)
        self.items: list[Drillable] = []
        for day in self._days:
            for item in day.items:
                row = Drillable(
                    Drill(item.name, item.amount, day.filters, sums_its_rows=False),
                    role="surface",
                )
                line = QHBoxLayout(row)
                line.setContentsMargins(0, 0, 0, 0)
                line.setSpacing(tokens.Space.S)
                when = QLabel(human_day(day.on))
                when.setProperty("role", "caption")
                line.addWidget(when)
                name = QLabel(item.name)
                name.setProperty("role", "body")
                line.addWidget(name, 1)
                line.addWidget(MoneyLabel(item.amount))
                row.activated.connect(self.drill_through.emit)
                self.sidebar_rows.addWidget(row)
                self.items.append(row)
        self.sidebar_empty.setVisible(not self.items)

    # -- moving about ------------------------------------------------------

    @property
    def period(self) -> Period:
        return self._period

    @property
    def days(self) -> list[Day]:
        return list(self._days)

    def step(self, months: int) -> None:
        self.show_month(add_months(self._period.start, months))

    def show_month(self, month: date) -> None:
        period = Period.containing(month, "month")
        if period == self._period:
            return
        self._period = period
        self.refresh()
        self.month_changed.emit(period)

    # -- what a test reads -------------------------------------------------

    def flagged_cells(self) -> list[DayCell]:
        return [cell for cell in self.cells if cell.is_flagged]

    def drillables(self) -> list[Drillable]:
        return [*self.cells, *self.items]


__all__ = [
    "EMPTY_GLYPH",
    "GOES_NEGATIVE",
    "ITEMS_PER_CELL",
    "MORE_ITEMS",
    "NEGATIVE_GLYPH",
    "NEXT",
    "NOTHING_DUE",
    "PREVIOUS",
    "THIS_MONTH",
    "CalendarView",
    "DayCell",
]
