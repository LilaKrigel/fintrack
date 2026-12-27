"""The screen that answers "am I alright?" in under five seconds.

docs/DESIGN.md section 8 draws it: three hero figures, then the list of
things that need a decision, then the month by category beside what is
coming up, then net worth. The alert list is second rather than first in
the drawing and first in importance, so it sits directly under the
figures - it is the only part of this screen that asks for an action.

**Everything here is clickable through to its transactions**, which is
half of this package's acceptance criterion, so clicking is not something
each element arranges for itself. `Drillable` is the one widget that
carries a figure and the rows behind it; it is focusable and answers the
keyboard as well as the mouse, because docs/DESIGN.md section 9 allows no
mouse-only path to anything. The Budget and Calendar screens import it
from here: three screens of S47 share one clickable primitive, and when
S40's `ui/widgets/` is next opened that is where it belongs.

**The bars drill through, and that needed a subclass.** `ChartPanel` from
S46 emits `hovered` and nothing else, so a chart cannot tell anybody it
was clicked. `_CategoryBars` adds that by overriding `_build_plot` - the
extension point every form already uses - and connecting the bar series'
own `clicked`. Its table rows are wired to the same signal, so the
keyboard reaches every bar. S48 will want this on every report chart,
and a `clicked` signal on `ChartPanel` is the right home for it.

**The numbers come from `figures.py`, never from a layout method.** This
module arranges widgets; what each one says is worked out somewhere a
test can read it without a window.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, timedelta
from typing import Any, Final, cast

from PySide6.QtCharts import QAbstractBarSeries
from PySide6.QtCore import QModelIndex, Qt, Signal
from PySide6.QtGui import QKeyEvent, QMouseEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from fintrack.core.dates import Period
from fintrack.core.money import Money
from fintrack.storage.repositories import Repositories
from fintrack.ui.charts.data import ChartData, Series
from fintrack.ui.charts.forms import AreaChart, BarChart
from fintrack.ui.figures import (
    Attention,
    Drill,
    Hero,
    by_severity,
    category_drills,
    coming_up,
    elapsed_fraction,
    hero_figures,
    human_day,
    net_worth_months,
)
from fintrack.ui.i18n import tr
from fintrack.ui.theme import tokens
from fintrack.ui.theme.tokens import Mode
from fintrack.ui.widgets import EmptyState, MoneyLabel, ProgressMeter, StatTile
from fintrack.ui.widgets.scroller import scrolling

OVERVIEW_REGION: Final = "Overview"

NEEDS_ATTENTION: Final = "Needs your attention"
ALL_CLEAR: Final = "Nothing needs your attention."
ALL_ALERTS: Final = "All alerts"

BY_CATEGORY: Final = "This month by category"

COMING_UP: Final = "Coming up"
NOTHING_COMING: Final = "Nothing is due in the next two weeks."

NET_WORTH: Final = "Net worth"
NET_WORTH_KEY: Final = "net_worth"
SPENT_KEY: Final = "spent"
OPEN_NET_WORTH: Final = "See the balance sheet"

LOOK_AHEAD_DAYS: Final = 14
"""How far "Coming up" looks. Two weeks is the span a person can still do
something about, and a month of it would be the Calendar screen."""

HISTORY_MONTHS: Final = 12
COMING_UP_LIMIT: Final = 5
CATEGORY_LIMIT: Final = 8
"""Eight is the palette's limit as well, so the bars never need folding."""

FIX_IT: Final = "Take me there"
"""What the first button on an alert does.

It used to be labelled with the alert's own advice, so the button read
"Move money to this category or cut back" - which is good counsel and a
bad button. A label should say what pressing it does, and what pressing
it does is open the screen where the alert can be settled. The advice is
still on screen; it is a line of text now, which is what it always was.
"""

OK_GLYPH: Final = chr(0x2713)
EMPTY_GLYPH: Final = chr(0x25A1)


class Drillable(QFrame):
    """A card or row that can be clicked through to the rows behind it.

    Focusable and answerable by the keyboard, because every figure on
    these three screens is a way into the transactions screen and a
    mouse-only way in is no way in for somebody using a keyboard.
    """

    clicked = Signal()
    activated = Signal(object)
    """The `TransactionFilter` behind this figure. Not emitted when there
    is nothing to show: a card with no rows behind it is still clickable,
    it just does not pretend to drill."""

    def __init__(
        self,
        drill: Drill | None = None,
        *,
        role: str = "card",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setProperty("role", role)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._drill = drill
        if drill is not None:
            self.setAccessibleName(f"{drill.label}: {drill.amount.format()}")

    @property
    def drill(self) -> Drill | None:
        return self._drill

    def set_drill(self, drill: Drill) -> None:
        self._drill = drill
        self.setAccessibleName(f"{drill.label}: {drill.amount.format()}")

    def activate(self) -> None:
        self.clicked.emit()
        if self._drill is not None and self._drill.is_drillable:
            self.activated.emit(self._drill.filters)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() is Qt.MouseButton.LeftButton:
            self.activate()
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.activate()
            event.accept()
            return
        super().keyPressEvent(event)


class _HeroTile(Drillable):
    """One large number, what it means, and optionally how far through."""

    def __init__(
        self,
        drill: Drill,
        value: Money,
        *,
        meter: tuple[Money, Money, float] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(drill, parent=parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(tokens.Space.XS)

        self.tile = StatTile(drill.label, value)
        layout.addWidget(self.tile)

        self.caption = QLabel(drill.caption)
        self.caption.setProperty("role", "caption")
        layout.addWidget(self.caption)

        self.meter: ProgressMeter | None = None
        if meter is not None:
            spent, budget, target = meter
            self.meter = ProgressMeter(spent, budget, target_fraction=target)
            layout.addWidget(self.meter)

        self.setAccessibleName(f"{drill.label}: {value.format()}, {drill.caption}")


class _AttentionRow(Drillable):
    """One thing that needs a decision, and the button that settles it."""

    chosen = Signal(object)

    def __init__(self, item: Attention, parent: QWidget | None = None) -> None:
        super().__init__(
            Drill(item.sentence, item.amount or Money.zero(), item.filters, sums_its_rows=False),
            role="surface",
            parent=parent,
        )
        self._item = item

        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(tokens.Space.S)

        glyph = QLabel(item.glyph)
        glyph.setProperty("state", item.severity)
        row.addWidget(glyph)

        self.sentence = QLabel(item.sentence)
        self.sentence.setProperty("role", "body")
        self.sentence.setToolTip(item.detail)
        row.addWidget(self.sentence, 1)

        if item.amount is not None:
            # A size, not a move. See `MoneyLabel.as_magnitude`.
            row.addWidget(MoneyLabel(item.amount, as_magnitude=True))

        # The advice is the tooltip and the button says where it goes.
        # As a label it read "Move money to this category or cut back",
        # which is sound advice and does not describe pressing it.
        self.action = QPushButton(tr(FIX_IT))
        self.action.setProperty("variant", "quiet")
        self.action.setToolTip(item.action)
        self.action.setAccessibleName(f"{item.action}: {item.sentence}")
        self.action.clicked.connect(lambda: self.chosen.emit(self._item))
        row.addWidget(self.action)

        # The severity is in the glyph and in the accessible name as well as
        # in the colour: docs/DESIGN.md section 6 allows no status told by
        # colour alone, and "serious" and "warning" are the two that fail
        # contrast on the light surface by design.
        self.setAccessibleName(f"{item.severity}: {item.sentence}. {item.detail}".strip())

    @property
    def item(self) -> Attention:
        return self._item


class _CategoryBars(BarChart):
    """A bar chart that says which bar was clicked.

    S46's panel is deliberately closed - no public `QChart`, no way to
    attach an axis - and it emits `hovered` but never `clicked`. This adds
    the one signal a drillable chart needs, through `_build_plot`, which
    is the hook every form already overrides. The table rows are wired to
    the same signal so the bars are reachable without a mouse.
    """

    bar_chosen = Signal(int)

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        kwargs.setdefault("sorted_by_value", False)
        super().__init__(*args, **kwargs)
        self.table.activated.connect(self._table_row)

    def _build_plot(self) -> None:
        super()._build_plot()
        for series in self._chart.series():
            bars = cast("QAbstractBarSeries", series)
            bars.clicked.connect(lambda index, _bars: self.bar_chosen.emit(index))

    def _table_row(self, index: QModelIndex) -> None:
        self.bar_chosen.emit(self.table.source_index(index).row())


def clear_layout(layout: QLayout) -> None:
    """Empty a layout and delete what was in it.

    Shared with the other two screens of S47: all three rebuild a list of
    rows when the data changes, and a layout that is refilled without
    being emptied grows a second copy of itself every refresh."""
    while layout.count():
        item = layout.takeAt(0)
        widget = None if item is None else item.widget()
        if widget is not None:
            # `setParent(None)` and nothing else. Adding `deleteLater`
            # destroys the C++ object while Python still holds the
            # wrapper, and the next time Qt processes events it walks
            # into freed memory - which on this platform is a hard crash
            # rather than an exception. Ownership comes back to Python
            # here, so the widget goes when the last reference does.
            widget.setParent(None)


class OverviewView(QWidget):
    """The dashboard: three figures, the alerts, the month, net worth."""

    drill_through = Signal(object)
    """A `TransactionFilter`. The shell takes this to the transactions
    screen, which is what "clickable through to its transactions" means."""

    attention_chosen = Signal(object)
    """An `Attention` whose action button was pressed."""

    alerts_requested = Signal()
    net_worth_requested = Signal()

    def __init__(
        self,
        repos: Repositories,
        *,
        today: date | None = None,
        attention: Sequence[Attention] = (),
        mode: Mode = Mode.LIGHT,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._repos = repos
        self._today = today if today is not None else date.today()
        self._attention = list(attention)
        self._mode = mode
        self._period = Period.containing(self._today, "month")
        self._category_drills: list[Drill] = []
        self._hero: Hero | None = None

        # Three hero tiles, the attention card, two charts side by side
        # and the net worth chart come to about 860 pixels, and a
        # 1366x768 laptop has 618 for them. Without the scroll area Qt
        # divided what there was between them and went below their own
        # minimums: the tile headings were sliced through the middle,
        # the figures under them vanished entirely, and both charts
        # flattened to a line. It looked like a broken renderer rather
        # than a screen that did not fit. This is the first screen
        # anybody sees.
        content = QWidget()
        column = QVBoxLayout(content)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(tokens.Space.M)

        self.hero_row = QHBoxLayout()
        self.hero_row.setSpacing(tokens.Space.M)
        column.addLayout(self.hero_row)

        column.addWidget(self._build_attention())

        middle = QHBoxLayout()
        middle.setSpacing(tokens.Space.M)
        middle.addWidget(self._build_categories(), 1)
        middle.addWidget(self._build_coming_up(), 1)
        column.addLayout(middle, 1)

        column.addWidget(self._build_net_worth(), 1)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scrolling(content, name=tr(OVERVIEW_REGION)))

        self.refresh()

    # -- the skeleton ------------------------------------------------------

    def _build_attention(self) -> QWidget:
        card = QFrame()
        card.setProperty("role", "card")
        box = QVBoxLayout(card)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(tokens.Space.S)

        head = QHBoxLayout()
        self.attention_title = QLabel(tr(NEEDS_ATTENTION))
        self.attention_title.setProperty("role", "h2")
        head.addWidget(self.attention_title)
        head.addStretch(1)
        self.all_alerts = QPushButton(tr(ALL_ALERTS))
        self.all_alerts.setProperty("variant", "quiet")
        self.all_alerts.clicked.connect(self.alerts_requested.emit)
        head.addWidget(self.all_alerts)
        box.addLayout(head)

        self.attention_rows = QVBoxLayout()
        self.attention_rows.setSpacing(tokens.Space.XS)
        box.addLayout(self.attention_rows)

        self.attention_empty = EmptyState(OK_GLYPH, tr(ALL_CLEAR))
        box.addWidget(self.attention_empty)
        return card

    def _build_categories(self) -> QWidget:
        self.category_card = Drillable(role="card")
        box = QVBoxLayout(self.category_card)
        box.setContentsMargins(0, 0, 0, 0)

        self.bars = _CategoryBars(tr(BY_CATEGORY), ChartData((), ()), mode=self._mode)
        self.bars.bar_chosen.connect(self._bar_chosen)
        box.addWidget(self.bars)
        return self.category_card

    def _build_coming_up(self) -> QWidget:
        card = QFrame()
        card.setProperty("role", "card")
        box = QVBoxLayout(card)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(tokens.Space.S)

        title = QLabel(tr(COMING_UP))
        title.setProperty("role", "h2")
        box.addWidget(title)

        self.coming_rows = QVBoxLayout()
        self.coming_rows.setSpacing(tokens.Space.XS)
        box.addLayout(self.coming_rows)
        box.addStretch(1)

        self.coming_empty = EmptyState(EMPTY_GLYPH, tr(NOTHING_COMING))
        box.addWidget(self.coming_empty)
        return card

    def _build_net_worth(self) -> QWidget:
        card = QFrame()
        card.setProperty("role", "card")
        box = QVBoxLayout(card)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(tokens.Space.S)

        head = QHBoxLayout()
        title = QLabel(tr(NET_WORTH))
        title.setProperty("role", "h2")
        head.addWidget(title)
        head.addStretch(1)
        self.net_worth_now = MoneyLabel(Money.zero())
        head.addWidget(self.net_worth_now)
        self.open_net_worth = QPushButton(tr(OPEN_NET_WORTH))
        self.open_net_worth.setProperty("variant", "quiet")
        self.open_net_worth.clicked.connect(self.net_worth_requested.emit)
        head.addWidget(self.open_net_worth)
        box.addLayout(head)

        self.net_worth_chart = AreaChart(tr(NET_WORTH), ChartData((), ()), mode=self._mode)
        box.addWidget(self.net_worth_chart, 1)
        return card

    # -- filling it in -----------------------------------------------------

    def refresh(self) -> None:
        """Read everything again. Called on open and after an import."""
        self._fill_hero()
        self._fill_attention()
        self._fill_categories()
        self._fill_coming_up()
        self._fill_net_worth()

    @property
    def period(self) -> Period:
        return self._period

    @property
    def hero(self) -> Hero:
        if self._hero is None:  # pragma: no cover - refresh runs in __init__
            raise RuntimeError("the hero figures have not been read yet")
        return self._hero

    def _fill_hero(self) -> None:
        hero = hero_figures(self._repos, self._period, self._today)
        self._hero = hero
        clear_layout(self.hero_row)

        tiles = [
            _HeroTile(hero.safe_to_spend, hero.safe_to_spend.amount),
            _HeroTile(hero.end_of_month, hero.end_of_month.amount),
            _HeroTile(
                hero.spent,
                hero.spent.magnitude,
                meter=(
                    (
                        hero.spent.magnitude,
                        hero.budgeted,
                        elapsed_fraction(self._period, self._today),
                    )
                    # No meter without a budget: a bar of "spent against
                    # nothing" is full at the first shekel and says only
                    # that nobody has set a budget, which the caption says
                    # in words instead.
                    if not hero.budgeted.is_zero
                    else None
                ),
            ),
        ]
        for tile in tiles:
            tile.activated.connect(self.drill_through.emit)
            self.hero_row.addWidget(tile, 1)
        self.tiles = tiles

    def _fill_attention(self) -> None:
        clear_layout(self.attention_rows)
        items = by_severity(self._attention)
        self.attention_title.setText(
            tr(NEEDS_ATTENTION) if not items else f"{tr(NEEDS_ATTENTION)} ({len(items)})"
        )
        self.attention_empty.setVisible(not items)
        self.rows: list[_AttentionRow] = []
        for item in items:
            row = _AttentionRow(item)
            row.activated.connect(self.drill_through.emit)
            row.chosen.connect(self.attention_chosen.emit)
            self.attention_rows.addWidget(row)
            self.rows.append(row)

    def set_attention(self, items: Sequence[Attention]) -> None:
        self._attention = list(items)
        self._fill_attention()

    def _fill_categories(self) -> None:
        drills = category_drills(self._repos, self._period, limit=CATEGORY_LIMIT)
        self._category_drills = drills
        self.bars.set_data(
            ChartData(
                labels=tuple(drill.label for drill in drills),
                series=(
                    (
                        Series(
                            key=SPENT_KEY,
                            name=tr(BY_CATEGORY),
                            values=tuple(drill.magnitude for drill in drills),
                        ),
                    )
                    if drills
                    else ()
                ),
            )
        )
        # The card as a whole drills to the month: a bar goes to its own
        # category, and the surface around the bars goes to all of them.
        self.category_card.set_drill(self.hero.spent)

    def _bar_chosen(self, index: int) -> None:
        if 0 <= index < len(self._category_drills):
            filters = self._category_drills[index].filters
            if filters is not None:
                self.drill_through.emit(filters)

    def _fill_coming_up(self) -> None:
        clear_layout(self.coming_rows)
        items = coming_up(
            self._repos,
            after=self._today,
            until=self._today + timedelta(days=LOOK_AHEAD_DAYS),
            limit=COMING_UP_LIMIT,
        )
        self.coming_empty.setVisible(not items)
        self.upcoming: list[Drillable] = []
        for when, drill in items:
            row = Drillable(drill, role="surface")
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 0, 0, 0)
            line.setSpacing(tokens.Space.S)
            when_label = QLabel(human_day(when))
            when_label.setProperty("role", "caption")
            line.addWidget(when_label)
            name = QLabel(drill.label)
            name.setProperty("role", "body")
            line.addWidget(name, 1)
            line.addWidget(MoneyLabel(drill.amount))
            row.activated.connect(self.drill_through.emit)
            self.coming_rows.addWidget(row)
            self.upcoming.append(row)

    def _fill_net_worth(self) -> None:
        history = net_worth_months(self._repos, months=HISTORY_MONTHS, ending=self._today)
        self.net_worth_now.set_amount(history[-1][1])
        self.net_worth_chart.set_data(
            ChartData(
                labels=tuple(human_day(when) for when, _ in history),
                series=(
                    Series(
                        key=NET_WORTH_KEY,
                        name=tr(NET_WORTH),
                        values=tuple(amount for _, amount in history),
                    ),
                ),
            )
        )

    # -- the theme ---------------------------------------------------------

    def set_mode(self, mode: Mode) -> None:
        """A chart paints its own series colours, so it is told directly."""
        self._mode = mode
        self.bars.set_mode(mode)
        self.net_worth_chart.set_mode(mode)

    # -- what a test reads -------------------------------------------------

    def drillables(self) -> list[Drillable]:
        """Every element on this screen that goes somewhere.

        Collected rather than listed, so an element added later is covered
        by the test that every figure equals the rows behind it.
        """
        return [*self.tiles, *self.rows, *self.upcoming, self.category_card]


__all__ = [
    "ALL_ALERTS",
    "ALL_CLEAR",
    "BY_CATEGORY",
    "CATEGORY_LIMIT",
    "COMING_UP",
    "COMING_UP_LIMIT",
    "FIX_IT",
    "HISTORY_MONTHS",
    "LOOK_AHEAD_DAYS",
    "NEEDS_ATTENTION",
    "NET_WORTH",
    "NOTHING_COMING",
    "OPEN_NET_WORTH",
    "Drillable",
    "OverviewView",
    "clear_layout",
]
