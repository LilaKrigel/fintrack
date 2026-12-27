"""The panel every chart is: a title, a canvas, the same numbers as a table.

S46 asks for an API that makes a wrong chart impossible
rather than a style guide that asks nicely. Three rules are enforced here,
in the one place every form passes through:

**One value axis, checked after every redraw.** `_guard_axes` counts them
once the form has finished building and raises if there is more than one.
A test that only read the axes of the forms as they are today would pass
for a form added next year with two; this runs on every rebuild of every
chart, including the ones S47 and S48 have not written yet.

**Colour by entity, never cycled.** The panel takes a `SlotAssignment`,
which remembers which entity has which slot and refuses a ninth. A form
cannot assign its own colours: it is handed one per series.

**The table view is not optional.** It is built from the same `ChartData`,
by the same panel, for every form - so "every chart has a working table
view" cannot be true of five forms and forgotten in the sixth.

The legend and direct-label rules are here too, because they are counting
rules and every form counts the same way: a legend for two or more series,
direct labels as well for four or fewer, and neither for one - the title
names it.
"""

from __future__ import annotations

from typing import Any, Final

from PySide6.QtCharts import QChart, QChartView, QValueAxis
from PySide6.QtCore import QMargins, Qt, Signal
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from fintrack.ui.charts import marks
from fintrack.ui.charts.data import ChartData, Series
from fintrack.ui.charts.palette import MAX_SERIES, PaletteError, SlotAssignment
from fintrack.ui.charts.table_model import ChartTableModel
from fintrack.ui.i18n import tr
from fintrack.ui.theme import tokens, unpainted
from fintrack.ui.theme.tokens import Mode
from fintrack.ui.widgets import DataTable, EmptyState

SHOW_TABLE: Final = "Table"
SHOW_CHART: Final = "Chart"
EMPTY_GLYPH: Final = chr(0x1F4CA)
"""Built from its code point rather than pasted in, like every other glyph
in this interface: the characters are confusable in a source file."""

NOTHING_YET: Final = "There is nothing in this period to chart."

LEGEND_FROM: Final = 2
"""A legend appears at two series. One series is named by the title."""

DIRECT_LABELS_UPTO: Final = 4
"""At four or fewer, the series are also labelled on the marks themselves."""

TOO_MANY_AXES: Final = (
    "a chart has one value axis and this one has {count}. Two scales in one frame "
    "is the chart mistake docs/DESIGN.md section 7 names first: use two charts, "
    "or index both series to a common base"
)


class ChartPanel(QWidget):
    """Title, canvas, table, and the toggle between the last two."""

    hovered = Signal(str)
    """The text a mark is explaining itself with. Emitted rather than only
    shown, so that what the tooltip says can be read without a mouse."""

    SERIES_LIMIT: int = MAX_SERIES
    """Forms where any two marks can sit adjacent lower this to three."""

    def __init__(
        self,
        title: str,
        data: ChartData,
        *,
        assignment: SlotAssignment | None = None,
        mode: Mode = Mode.LIGHT,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._title = title
        self._mode = mode
        self._assignment = assignment or SlotAssignment(limit=self.SERIES_LIMIT)
        self._tooltip = ""
        self._data = ChartData((), ())

        # A chart sits inside a card and paints its own canvas; the
        # widget around it should not paint anything. Left alone Qt
        # hands it the system background, which came out as a grey
        # strip behind the chart's title - the same band that was
        # running behind every heading on Settings and Accounts.
        unpainted(self)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(tokens.Space.S)
        layout.addLayout(self._header())

        self.stack = QStackedWidget()
        self.canvas = self._build_canvas()
        self.canvas.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.table = DataTable()
        self.table.setAccessibleName(tr("{}, as a table").format(title))
        self.empty = EmptyState(EMPTY_GLYPH, tr(NOTHING_YET))
        for page in (self.canvas, self.table, self.empty):
            self.stack.addWidget(page)
        layout.addWidget(self.stack, 1)

        self.set_data(data)

    # -- building ----------------------------------------------------------

    def _header(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(tokens.Space.S)

        self.title_label = QLabel(self._title)
        self.title_label.setProperty("role", "h2")
        self.title_label.setAccessibleName(self._title)
        row.addWidget(self.title_label)
        row.addStretch(1)

        self.toggle = QPushButton(tr(SHOW_TABLE))
        self.toggle.setCheckable(True)
        self.toggle.setProperty("variant", "quiet")
        self.toggle.setAccessibleName(tr("show {} as a table").format(self._title))
        self.toggle.toggled.connect(self.show_table)
        row.addWidget(self.toggle)
        return row

    def _build_canvas(self) -> QWidget:
        raise NotImplementedError

    def _draw(self) -> None:
        """Put `self.data` on the canvas. Every form's own work."""
        raise NotImplementedError

    # -- the data ----------------------------------------------------------

    @property
    def data(self) -> ChartData:
        return self._data

    @property
    def mode(self) -> Mode:
        return self._mode

    @property
    def assignment(self) -> SlotAssignment:
        return self._assignment

    def set_data(self, data: ChartData) -> None:
        """Replace what is drawn, and rebuild the table from the same numbers."""
        data = self._prepare(data)
        self._check(data)
        self._data = data
        self._draw()
        self._guard_axes()
        self._rebuild_table()
        self._show_right_page()

    def set_mode(self, mode: Mode) -> None:
        """Repaint for the other theme.

        A chart paints its own series colours, so a stylesheet switch leaves
        it in the theme before it - which is why `ThemeManager.changed`
        exists. The slots do not move; only the hex behind them does.
        """
        self._mode = mode
        self._draw()
        self._guard_axes()

    def _prepare(self, data: ChartData) -> ChartData:
        """A form's chance to reorder what it was given.

        Whatever comes out of here is what the table shows as well, so a
        form that sorts its bars cannot end up disagreeing with its own
        table about which row is which.
        """
        return data

    def _check(self, data: ChartData) -> None:
        """Whether this can be drawn at all.

        Only the count. The slots themselves are taken as each series is
        painted, through `color_of` - assigning them here as well made no
        difference any test could see, because the paint order and the data
        order are the same list, and code a mutation cannot distinguish is
        code that should not be here.
        """
        if len(data.series) > self.SERIES_LIMIT:
            raise PaletteError(
                f"{type(self).__name__} draws at most {self.SERIES_LIMIT} series and was given "
                f"{len(data.series)}. Fold the smallest into Other with `fold_other`, "
                "or show small multiples"
            )

    def color_of(self, series: Series) -> tokens.Color:
        return self._assignment.color_of(series.key, self._mode)

    # -- the rules every form shares --------------------------------------

    @property
    def legend_is_visible(self) -> bool:
        return self._data.count >= LEGEND_FROM

    def direct_labels(self) -> tuple[str, ...]:
        """The series named on the marks themselves.

        Not at five or more, where the labels would collide with each other
        and with the data; not at one, where the title has already said it.
        """
        if not LEGEND_FROM <= self._data.count <= DIRECT_LABELS_UPTO:
            return ()
        return tuple(item.name for item in self._data.series)

    def _guard_axes(self) -> None:
        """One value axis. Counted after the form has finished building."""
        count = self.value_axis_count
        if count > 1:
            raise ValueError(TOO_MANY_AXES.format(count=count))

    @property
    def value_axis_count(self) -> int:
        return 0

    # -- the tooltip -------------------------------------------------------

    def tooltip_for(self, series_index: int, point_index: int) -> str:
        """What one mark says about itself, formatted from the `Money`."""
        series = self._data.series[series_index]
        label = self._data.labels[point_index]
        amount = series.values[point_index].format(currency=self._data.currency)
        return f"{series.name} - {label} - {amount}"

    @property
    def tooltip(self) -> str:
        return self._tooltip

    def _hover(self, series_index: int, point_index: int, *, entered: bool) -> None:
        self._tooltip = self.tooltip_for(series_index, point_index) if entered else ""
        self.canvas.setToolTip(self._tooltip)
        self.hovered.emit(self._tooltip)

    # -- the table ---------------------------------------------------------

    def table_headers(self) -> list[str]:
        return ["", *[item.name for item in self._data.series]]

    def table_rows(self) -> list[list[str]]:
        return [
            [
                label,
                *[
                    item.values[index].format(currency=self._data.currency)
                    for item in self._data.series
                ],
            ]
            for index, label in enumerate(self._data.labels)
        ]

    def table_sort_keys(self) -> list[list[Any]]:
        return [
            [label, *[item.values[index].agorot for item in self._data.series]]
            for index, label in enumerate(self._data.labels)
        ]

    def _rebuild_table(self) -> None:
        self.table.set_model(
            ChartTableModel(self.table_headers(), self.table_rows(), self.table_sort_keys())
        )

    def show_table(self, showing: bool = True) -> None:
        """The accessibility fallback, and how a number gets checked."""
        if self.toggle.isChecked() != showing:
            self.toggle.setChecked(showing)
        self.toggle.setText(tr(SHOW_CHART) if showing else tr(SHOW_TABLE))
        self._show_right_page()

    @property
    def is_table_shown(self) -> bool:
        return self.stack.currentWidget() is self.table

    def _show_right_page(self) -> None:
        if self.toggle.isChecked():
            self.stack.setCurrentWidget(self.table)
        elif self._data.is_empty:
            self.stack.setCurrentWidget(self.empty)
        else:
            self.stack.setCurrentWidget(self.canvas)


class QtChartPanel(ChartPanel):
    """A panel whose canvas is QtCharts, with the chrome rules applied once."""

    def _build_canvas(self) -> QWidget:
        self._chart = QChart()
        self._labels: list[Any] = []
        self._chart.setMargins(QMargins(0, 0, 0, 0))
        self._chart.layout().setContentsMargins(0, 0, 0, 0)
        self._chart.setBackgroundRoundness(0)
        self._chart.setAnimationOptions(QChart.AnimationOption.NoAnimation)
        self._chart.legend().setAlignment(Qt.AlignmentFlag.AlignBottom)
        self._chart.legend().setShowToolTips(False)

        view = QChartView(self._chart)
        view.setRenderHint(QPainter.RenderHint.Antialiasing)
        view.setFrameShape(QFrame.Shape.NoFrame)
        view.setAccessibleName(self._title)
        self.view = view
        return view

    # -- drawing -----------------------------------------------------------

    def _draw(self) -> None:
        self._chart.removeAllSeries()
        for axis in list(self._chart.axes()):
            self._chart.removeAxis(axis)
        for item in self._labels:
            self._chart.scene().removeItem(item)
        self._labels = []

        self._chart.setBackgroundBrush(marks.fill_brush(tokens.palette(self._mode).surface))
        self._chart.setPlotAreaBackgroundVisible(False)
        # No border: section 7 says a chart has none, and QChart already
        # draws none. Setting `NoPen` here changed nothing a test could
        # tell, so the rule is kept as a test of the outcome instead - and
        # that test is what fails if the default ever moves.

        legend = self._chart.legend()
        legend.setVisible(self.legend_is_visible)
        legend.setLabelColor(marks.secondary_color(self._mode))

        if self._data.is_empty:
            return
        self._build_plot()
        self._style_axes()
        self._place_direct_labels()

    def _build_plot(self) -> None:
        """Add the series and attach them to the axes. Each form's own."""
        raise NotImplementedError

    def _style_axes(self) -> None:
        for axis in self._chart.axes():
            axis.setLabelsColor(marks.secondary_color(self._mode))
            axis.setTitleBrush(marks.secondary_color(self._mode))
            axis.setLinePen(marks.axis_pen(self._mode))
            axis.setGridLinePen(marks.grid_pen(self._mode))
            # The grid belongs to the value axis only: a vertical rule per
            # category is a line per bar, which is a frame around the data
            # rather than a scale behind it.
            axis.setGridLineVisible(isinstance(axis, QValueAxis))
            axis.setMinorGridLineVisible(False)
            axis.setShadesVisible(False)

    def _place_direct_labels(self) -> None:
        """The series name beside its mark, in ink and never in its colour.

        docs/DESIGN.md section 7: "Text never wears a series colour. Values
        and labels stay in the text inks; the coloured mark beside them
        carries identity." A chart read by somebody who cannot separate two
        hues still has to be readable, and a label in the hue it is
        distinguishing is no help at all.
        """
        wanted = self.direct_labels()
        if not wanted:
            return
        for name in wanted:
            item = self._chart.scene().addSimpleText(name)
            item.setBrush(marks.ink_brush(self._mode))
            item.setParentItem(self._chart)
            self._labels.append(item)

    def direct_label_items(self) -> tuple[Any, ...]:
        return tuple(self._labels)

    @property
    def value_axis_count(self) -> int:
        return len([axis for axis in self._chart.axes() if isinstance(axis, QValueAxis)])

    @property
    def chart_axes(self) -> tuple[Any, ...]:
        """Read-only. There is deliberately no way to add one."""
        return tuple(self._chart.axes())


__all__ = [
    "DIRECT_LABELS_UPTO",
    "EMPTY_GLYPH",
    "LEGEND_FROM",
    "NOTHING_YET",
    "SHOW_CHART",
    "SHOW_TABLE",
    "TOO_MANY_AXES",
    "ChartPanel",
    "QtChartPanel",
]
