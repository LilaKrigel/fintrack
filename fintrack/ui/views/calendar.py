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

**Two calendars, and a switch between them.** "When it leaves my
account" is a cash-flow calendar: the accounts that hold cash, each row
on the day the money goes, under a balance carried forward. "When I
bought it" is a spending calendar: every account including cards, each
row on the day of the purchase, each day showing its own total and no
balance carried between days.

The second one exists because the first was useless to the person it was
built for. Their only account is a credit card, so the cash calendar had
nothing to draw - correctly, because a card purchase is not cash leaving
an account - and a screen that is right and blank still does not answer
the question somebody opened it with.

**And then the first one was useless too, for the same reason.** They
switched to "when it leaves my account", saw no charges at all and a
balance of zero at the end of the month, and said so. Being right about
accounting is not worth a screen that cannot answer "when does this
leave me". So `cash_account_ids` now falls back to every account when
there is no cash account: a card-only ledger reads its own rows as the
money leaving, charge-dated, and the balance falls on the day the card
is charged and by what it is charged. A ledger that holds a bank
account is still read strictly, and for that one the card's monthly
debit is still a row S30 has not created - an open gap rather than
something faked.

**The balance is only drawn on the basis that has one.** On the spending
basis a day shows what was spent that day, not a running total, and no
day is flagged as going negative. Carrying a balance across purchase
dates would be arithmetic about money that has not moved.
"""

from __future__ import annotations

from datetime import date
from typing import Final

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QFont, QFontMetrics, QShowEvent
from PySide6.QtWidgets import (
    QButtonGroup,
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
from fintrack.storage.repositories import DateBasis, Repositories
from fintrack.ui.figures import (
    CASH_BASIS,
    SPENDING_BASIS,
    Day,
    DayItem,
    Drill,
    calendar_days,
    human_day,
    weekday_names,
    weeks_of,
)
from fintrack.ui.i18n import tr
from fintrack.ui.theme import tokens
from fintrack.ui.views.overview import Drillable, clear_layout
from fintrack.ui.widgets import Eliding, EmptyState, MoneyLabel
from fintrack.ui.widgets.scroller import scrolling

THE_MONTH: Final = "The month"
"""The name of the grid's scroll area. A `QScrollArea` is a tab stop,
and an unnamed one is announced as "scroll area" and nothing else."""

THIS_MONTH: Final = "What is due this month"
THIS_MONTH_SPENT: Final = "What you bought this month"
NOTHING_DUE: Final = "Nothing is dated in this month."
NOTHING_BOUGHT: Final = "Nothing was bought in this month."

WHEN_BOUGHT: Final = "When I bought it"
WHEN_CHARGED: Final = "When it leaves my account"
BASIS_CHOICE: Final = "Which date to show each item on"

CLOSING_BALANCE: Final = "Balance at the end of the month"
MONTH_TOTAL: Final = "Spent this month"
GOES_NEGATIVE: Final = "goes negative"
PREVIOUS: Final = "Previous month"
NEXT: Final = "Next month"
TODAY: Final = "Today"

NEGATIVE_GLYPH: Final = chr(0x26A0)
EMPTY_GLYPH: Final = chr(0x25A6)

MORE_ITEMS: Final = "+{count} more"
ITEMS_PER_CELL: Final = 3

NAME_FLOOR_CHARS: Final = 12
"""How many characters of a merchant name a day cell keeps room for.

Twelve is about "Shufersal D\u2026", which is enough to recognise a shop.
Without a floor the column is sized by the day's balance alone, so a
month of small amounts gives the names a narrower cell than a month of
large ones - the same screen, less readable, for no reason a person
could see."""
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

        # On the cash basis this is the balance after the day. On the
        # spending basis there is no balance to show - nothing has left
        # an account yet - so it is what was spent, and a day with
        # nothing on it shows nothing rather than a row of zeroes down
        # the month.
        # `as_magnitude`, so a balance in hand is not announced with a
        # `+`. Seven columns have to fit across a laptop and the balance
        # is the widest thing in a cell, so a character here is a
        # character in every column: with the plus signs the grid
        # overflowed by enough to push Saturday off the side. A day that
        # goes under still shows its minus, and the flag above it says
        # so a second time.
        self.balance = MoneyLabel(
            day.closing if day.tracks_balance else day.movement, as_magnitude=True
        )
        # Stronger than the lines under it, deliberately. This is the
        # day's figure and they are its parts, and at `caption` the two
        # were the same size, the same weight and the same grey - so the
        # total read as simply the first purchase of the day, and a cell
        # showing -1,845.60 above -312.40 looked like a day with a
        # purchase nobody recognised. `money_label` is a size up, a
        # weight up and full-strength ink against their secondary.
        self.balance.setProperty("role", "money_label")
        if day.goes_negative:
            self.balance.setProperty("state", "critical")
        self.balance.setVisible(day.tracks_balance or day.has_items)
        box.addWidget(self.balance)

        for item in day.items[:ITEMS_PER_CELL]:
            # The name, and only the name.
            #
            # This row used to carry the amount beside it, and the two
            # did not fit. A day cell is a seventh of the grid - about
            # 120 pixels on a laptop - and an amount that refuses to be
            # cut takes 75 of them, so the name was elided down to
            # `S…` and `R…`. Seven columns of single letters, and the
            # grid still overflowed far enough to push Saturday off the
            # side of the window.
            #
            # The amount was the wrong thing to keep here. Every item of
            # the month is listed with its amount in the panel beside
            # the grid, and the day's own total is the figure already at
            # the top of the cell. What the cell was missing was the one
            # thing the panel cannot show at a glance: which day it was
            # on. So the cell answers "what", the panel answers "how
            # much", and both are readable.
            box.addWidget(self._item_name(item))
        extra = len(day.items) - ITEMS_PER_CELL
        if extra > 0:
            more = QLabel(tr(MORE_ITEMS).format(count=extra))
            more.setProperty("role", "caption")
            box.addWidget(more)
        box.addStretch(1)

        if is_today:
            self.setProperty("state", "good")

        self.setAccessibleName(self._spoken(is_today=is_today))

    def sizeHint(self) -> QSize:
        """The width this cell would like: enough for a name people can read.

        A preference, not a floor. Seven of these have to fit beside the
        month's list, and when the window cannot give them all the room
        they would like, the names give way - they are the part with a
        tooltip behind them. The alternative, keeping the name floor as
        a hard minimum, cost a whole column: the grid overflowed by
        twenty pixels and Saturday went off the side of a screen that
        was two names' worth away from fitting.
        """
        hint = super().sizeHint()
        return QSize(max(hint.width(), self._name_width()), hint.height())

    def minimumSizeHint(self) -> QSize:
        """The width below which this cell would start lying.

        A `QLabel` squeezed below its own hint does not elide, it cuts,
        and in a right-to-left cell it cuts on the digit side, so
        `+\u20aa12,500.00` was drawn as `+\u20aa12,50`. Still a number,
        still plausible, and wrong by a factor of ten. No amount in
        here is ever given less room than it asked for.
        """
        hint = super().minimumSizeHint()
        return QSize(max(hint.width(), self._amount_width()), hint.height())

    def _chrome(self) -> int:
        """The margins and spacing around the content of this cell."""
        margins = self.contentsMargins()
        return margins.left() + margins.right() + tokens.Space.XS

    def _name_width(self) -> int:
        caption = tokens.scaled(tokens.Text.CAPTION, tokens.NORMAL_SCALE)
        font = QFont(self.font())
        font.setPixelSize(caption.size_px)
        room = QFontMetrics(font).horizontalAdvance("0" * NAME_FLOOR_CHARS)
        return room + self._chrome()

    def _amount_width(self) -> int:
        """What the widest amount in this cell needs, chrome included.

        The amounts are asked directly rather than read off the layout:
        the name beside one is an `Eliding` with an `Ignored` horizontal
        policy, so it contributes nothing to the hint - correctly,
        because it is the part that gives way - but the spacing and the
        margins around it still cost real pixels.
        """
        amounts = self.findChildren(MoneyLabel)
        widest = max((money.sizeHint().width() for money in amounts), default=0)
        return widest + self._chrome()

    @property
    def day(self) -> Day:
        return self._day

    @property
    def is_flagged(self) -> bool:
        """Marked as a day the balance goes negative."""
        return bool(self.flag.text())

    def _item_name(self, item: DayItem) -> QLabel:
        """One line in a cell: what it was.

        The tooltip carries the amount, so the figure is a hover away
        rather than gone.
        """
        name = Eliding(item.name, aside=item.amount.format())
        name.setProperty("role", "caption")
        return name

    def _spoken(self, *, is_today: bool) -> str:
        parts = [human_day(self._day.on)]
        if is_today:
            parts.append(tr(TODAY).lower())
        if self._day.tracks_balance:
            parts.append(f"balance {self._day.closing.format()}")
        elif self._day.has_items:
            parts.append(f"spent {self._day.movement.format()}")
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
        basis: DateBasis = SPENDING_BASIS,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._repos = repos
        self._today = today if today is not None else date.today()
        start = month if month is not None else self._today
        self._period = Period.containing(start, "month")
        self._basis: DateBasis = basis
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

        # The month's name and the caption beside the closing figure both
        # elide. This row carries five things - two arrows, the month, two
        # basis buttons and a named amount - and at 760px they do not all
        # fit. Something has to give, and of the five the only one that
        # may not is the number: a shortened month still says which month,
        # while a shortened amount says a different amount.
        #
        # `keeps_width` because the row ends in a stretch. An `Eliding`
        # with the default `Ignored` policy is given whatever the stretch
        # leaves, and a stretch leaves nothing: the month was drawn at
        # zero width, so the header read as two bare arrows with a gap
        # between them. It now asks for its full text and elides only
        # when the window really is too narrow.
        self.title = Eliding("", keeps_width=True)
        self.title.setProperty("role", "h2")
        line.addWidget(self.title)

        self.next = QPushButton(chr(0x203A))
        self.next.setProperty("variant", "quiet")
        self.next.setAccessibleName(tr(NEXT))
        self.next.clicked.connect(lambda: self.step(1))
        line.addWidget(self.next)
        line.addStretch(1)

        # Two checkable buttons in an exclusive group rather than a combo
        # box. There are two choices, both worth reading at a glance, and
        # a combo box hides the one you are not on behind a click.
        self.basis_choice = QButtonGroup(self)
        self.basis_choice.setExclusive(True)
        # `tr` on the constants here rather than on `label` below: the
        # audit in `test_rtl.py` reads the call site, and a constant that
        # reaches `tr` through a loop variable is one it cannot follow -
        # which is the same blind spot S54 found with table constants.
        for index, (label, which) in enumerate(
            ((tr(WHEN_BOUGHT), SPENDING_BASIS), (tr(WHEN_CHARGED), CASH_BASIS))
        ):
            button = QPushButton(label)
            button.setCheckable(True)
            button.setProperty("variant", "quiet")
            button.setChecked(which == self._basis)
            self.basis_choice.addButton(button, index)
            line.addWidget(button)
        self.basis_choice.idClicked.connect(
            lambda index: self.set_basis(SPENDING_BASIS if index == 0 else CASH_BASIS)
        )
        line.addSpacing(tokens.Space.M)

        # What the figure beside the month is changes with the basis, so
        # it is named rather than left as a bare number to be guessed at.
        self.closing_name = Eliding("")
        self.closing_name.setProperty("role", "caption")
        line.addWidget(self.closing_name)
        self.closing = MoneyLabel(Money.zero(), show_direction=False)
        line.addWidget(self.closing)
        return line

    def _build_grid(self) -> QWidget:
        """The month, in a grid that scrolls sideways when it has to.

        A day cell is a seventh of whatever the grid is given, and a
        seventh of a laptop beside the side panel is about 130 pixels -
        less than a five-figure amount needs. The cell used to take the
        shortfall out of the number: a `QLabel` squeezed below its own
        hint does not elide, it cuts, and in a right-to-left cell it
        cuts on the digit side, so `+₪12,500.00` was drawn as
        `+₪12,50`. Still a number, still plausible, and wrong by a
        factor of ten.

        So the columns keep the width their contents need - see
        `_fit_columns`, which measures rather than guesses, because the
        width depends on the font scale and on how large the month's
        amounts happen to be - and the grid scrolls when the window
        cannot give them that. Scrolling is the honest failure: the
        month is still all there, and nothing on screen is a lie.
        """
        # No `card` role on the grid itself. A card is a white surface
        # with a border and sixteen pixels of padding on each side, and
        # the day cells are already white surfaces with borders of their
        # own - so the card was a box drawn around a grid of boxes, and
        # the thirty-two pixels it took were thirty-two the seven
        # columns did not have. That was the difference between a month
        # that fits on a laptop and one with Saturday off the side.
        self.grid_card = QFrame()
        self.grid = QGridLayout(self.grid_card)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setSpacing(tokens.HAIRLINE * 2)
        for column, name in enumerate(weekday_names()):
            label = QLabel(name)
            label.setProperty("role", "caption")
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.grid.addWidget(label, 0, column)
        return scrolling(self.grid_card, name=tr(THE_MONTH), sideways=True)

    def _build_sidebar(self) -> QWidget:
        """The month's items, in a panel that scrolls.

        A busy month is a long list - a single Israeli card statement is
        twenty rows debited on one day - and this panel is as tall as the
        grid beside it and no taller. Without somewhere to scroll, Qt
        shares the height out among the rows and takes each one below its
        own minimum rather than clipping the column: nineteen rows in a
        panel with room for twelve became nineteen empty rounded
        rectangles, every label squeezed to nothing. That is what a
        screenshot of the running application showed, and it is the same
        failure the Overview and the Settings screen had.
        """
        card = QFrame()
        card.setProperty("role", "card")
        box = QVBoxLayout(card)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(tokens.Space.S)

        self.sidebar_title = QLabel()
        self.sidebar_title.setProperty("role", "h2")
        box.addWidget(self.sidebar_title)

        listed = QWidget()
        self.sidebar_rows = QVBoxLayout(listed)
        self.sidebar_rows.setContentsMargins(0, 0, 0, 0)
        self.sidebar_rows.setSpacing(tokens.Space.XS)
        box.addWidget(scrolling(listed, name=tr(THIS_MONTH)), 1)

        self.sidebar_empty = EmptyState(EMPTY_GLYPH, tr(NOTHING_DUE))
        box.addWidget(self.sidebar_empty)
        return card

    # -- filling it in -----------------------------------------------------

    def refresh(self) -> None:
        self._days = calendar_days(self._repos, self._period, basis=self._basis)
        self.title.setText(str(self._period))

        if self._basis == CASH_BASIS:
            # The balance after the last day of the month.
            figure = self._days[-1].closing if self._days else Money.zero()
            self.closing_name.setText(tr(CLOSING_BALANCE))
            self.sidebar_title.setText(tr(THIS_MONTH))
            self.sidebar_empty.set_sentence(tr(NOTHING_DUE))
        else:
            # Not the last day's closing: on this basis no balance is
            # carried, so the month's figure is the sum of its days.
            figure = sum((day.movement for day in self._days), Money.zero())
            self.closing_name.setText(tr(MONTH_TOTAL))
            self.sidebar_title.setText(tr(THIS_MONTH_SPENT))
            self.sidebar_empty.set_sentence(tr(NOTHING_BOUGHT))
        self.closing.set_amount(figure)

        self._fill_grid()
        self._fill_sidebar()

    @property
    def basis(self) -> DateBasis:
        """Which date each item is placed on."""
        return self._basis

    def set_basis(self, basis: DateBasis) -> None:
        """Switch between the spending calendar and the cash calendar."""
        if basis == self._basis:
            return
        self._basis = basis
        for index, button in enumerate(self.basis_choice.buttons()):
            button.setChecked((basis == SPENDING_BASIS) == (index == 0))
        self.refresh()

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
        self._fit_columns()

    def _fit_columns(self) -> None:
        """Give every column the width its widest cell asks for.

        Measured rather than written down as a constant. The width a
        cell needs depends on the font scale, which a person can take
        to 1.75, and on the size of the month's own amounts - a month
        whose largest row is ₪42.00 needs nothing like the room a
        salary needs. A constant would be wrong at both ends: too
        narrow at a large scale, and seven columns of wasted space the
        rest of the time.

        All seven get the same width, because a calendar whose Tuesdays
        are wider than its Wednesdays is not a calendar.

        What is set here is the floor - the width below which an amount
        would be cut. Above it every column stretches equally into
        whatever the window has, so the names get the room when there
        is room. See `DayCell.sizeHint`.
        """
        if not self.cells:
            return
        floor = max(cell.minimumSizeHint().width() for cell in self.cells)
        for column in range(len(weekday_names())):
            self.grid.setColumnMinimumWidth(column, floor)
            self.grid.setColumnStretch(column, 1)

    def showEvent(self, event: QShowEvent) -> None:
        """Measure again once the stylesheet has been applied.

        `_fill_grid` builds the cells and measures them in the same
        breath, and at that moment they are still wearing the default
        font: the theme's type scale arrives with the polish that
        follows. Measured then, a column came out narrower than the
        amounts it would end up drawing - which is the whole failure
        this is here to prevent, arriving by the back door.
        """
        super().showEvent(event)
        self._fit_columns()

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
                # A plain label on purpose. Letting the date elide too
                # was tried, and at a narrow width it vanished entirely -
                # a row saying only a name and a number, with nothing to
                # say which day. It is not needed: `MoneyLabel` claims
                # its own minimum width now, so the amount is safe
                # whatever sits beside it, and the name is the one part
                # here with anything to spare.
                when = QLabel(human_day(day.on))
                when.setProperty("role", "caption")
                line.addWidget(when)
                name = Eliding(item.name)
                name.setProperty("role", "body")
                line.addWidget(name, 1)
                line.addWidget(MoneyLabel(item.amount))
                row.activated.connect(self.drill_through.emit)
                self.sidebar_rows.addWidget(row)
                self.items.append(row)
        # After the rows, every time: `clear_layout` takes the previous
        # one out with them. Without it a short list is stretched down
        # the panel instead of sitting at the top of it.
        self.sidebar_rows.addStretch(1)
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
    "NAME_FLOOR_CHARS",
    "NEGATIVE_GLYPH",
    "NEXT",
    "NOTHING_DUE",
    "PREVIOUS",
    "THIS_MONTH",
    "CalendarView",
    "DayCell",
]
