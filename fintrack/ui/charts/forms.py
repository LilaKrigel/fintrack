"""The forms from docs/DESIGN.md section 7, one class each.

Each one is the same panel with a different `_build_plot`: the chrome, the
axes, the legend rule, the table and the single-axis guard are the base's,
so a form is only the marks it draws. That is the point of the package -
there is no route to a chart that skips the rules, because a form cannot
make a chart, only fill one in.

**Which form answers which question** is section 7's own table, and it is
repeated in each docstring rather than left in the document, because the
wrong form chosen confidently is the failure these wrappers cannot catch.

**Scatter is here although the build list does not name it**, because the
plan's test list asks for the three-series cap and a cap nothing applies is
a number in a file. It is the one form that lowers `SERIES_LIMIT`.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any, Final

from PySide6.QtCharts import (
    QAbstractBarSeries,
    QAreaSeries,
    QBarCategoryAxis,
    QBarSeries,
    QBarSet,
    QHorizontalBarSeries,
    QLineSeries,
    QScatterSeries,
    QStackedBarSeries,
    QValueAxis,
)
from PySide6.QtCore import QPointF, Qt
from PySide6.QtWidgets import QGraphicsLineItem

from fintrack.core.money import Money
from fintrack.ui.charts import marks
from fintrack.ui.charts.base import QtChartPanel
from fintrack.ui.charts.data import ChartData, Series, plot_value
from fintrack.ui.charts.palette import SCATTER_SERIES_LIMIT

AREA_OPACITY: Final = 0.18
"""An area is a line with its own fill behind it: light enough that the
grid and a second series are still readable through it."""

HEADROOM: Final = 1.05
"""Five percent above the largest value, so the tallest mark is not welded
to the top of the frame."""

WANTED_TICKS: Final = 5
"""Roughly how many gaps to divide a value axis into. Rounding to a step
a person recognises moves the real number either side of this, which is
the point: the count is a target and the step is the requirement."""

NICE_STEPS: Final = (1.0, 2.0, 2.5, 5.0, 10.0)
"""The multiples of a power of ten that a person counts in. Everything a
reader does with an axis - halving it by eye, placing a bar against it,
reading a value off the grid - needs the gap between two ticks to be a
number they can hold, and 3,806 is not one of those."""

MAX_TICK_LABELS: Final = 12
"""How many labels a category axis may draw before it starts skipping.

Two years of monthly net worth is twenty-four labels in the width of a
chart, and Qt does not drop any of them: it shortens each one until they
fit, so an axis of months came out as `Apr...`, `Ma...`, `Jun...`. Every
label unreadable is worse than every other label missing."""


def thinned(labels: Sequence[str]) -> list[str]:
    """`labels`, with the ones there is no room for blanked out.

    Blanked rather than removed. A category axis places a mark per
    entry, so dropping entries would move the marks; an empty string
    leaves the position and takes away only the text.

    The first and the last matter most - they say what the chart covers
    - so the stride is counted back from the end.
    """
    if len(labels) <= MAX_TICK_LABELS:
        return list(labels)
    stride = -(-len(labels) // MAX_TICK_LABELS)
    last = len(labels) - 1
    return [name if (last - index) % stride == 0 else "" for index, name in enumerate(labels)]


def nice_step(span: float, wanted: int = WANTED_TICKS) -> float:
    """A step of about `span / wanted` that a person would have chosen.

    The raw quotient is almost never round. Rounding it up to 1, 2, 2.5,
    5 or 10 times a power of ten is the standard way out, and it is what
    makes an axis read 0, 25,000, 50,000 rather than 0, 24,860, 49,721.
    """
    if span <= 0 or wanted < 1:
        return 1.0
    rough = span / wanted
    power = 10.0 ** math.floor(math.log10(rough))
    for step in NICE_STEPS:
        if rough <= step * power:
            return step * power
    return 10.0 * power


def value_axis(low: Money, high: Money) -> QValueAxis:
    """One value axis, with room above the tallest mark and round ticks.

    A span of nothing - every amount zero, or one label with no spread -
    would be a range of zero width, which Qt draws as an axis with every
    tick in the same place. One unit of headroom is given instead, so an
    empty month looks like an empty month rather than a broken chart.

    **The ends are rounded out to the step.** Left to itself Qt divides
    whatever range it is handed into equal parts, so a five percent
    headroom on a real total produced ticks at 3,806 and 7,613 - numbers
    that are correct, mean nothing, and make the grid behind them
    useless for reading a value off. Rounding the ends outwards keeps
    every mark inside the frame.
    """
    axis = QValueAxis()
    bottom, top = plot_value(low) * HEADROOM, plot_value(high) * HEADROOM
    if bottom == top:
        top = bottom + 1.0
    step = nice_step(top - bottom)
    bottom = math.floor(bottom / step) * step
    top = math.ceil(top / step) * step
    axis.setRange(bottom, top)
    axis.setTickType(QValueAxis.TickType.TicksFixed)
    axis.setTickCount(round((top - bottom) / step) + 1)
    axis.setLabelFormat("%.0f")
    return axis


def category_axis(labels: Sequence[str]) -> QBarCategoryAxis:
    axis = QBarCategoryAxis()
    axis.append(thinned(labels))
    return axis


class _CategoryForm(QtChartPanel):
    """Shared axis work: labels on one axis, amounts on the other."""

    horizontal: bool = False
    """True when the bars run across and the labels go down the side."""

    stacked: bool = False
    """True when the segments add up, so the axis has to cover the stack."""

    def _axes(self) -> tuple[QBarCategoryAxis, QValueAxis]:
        low, high = self.data.stacked_span if self.stacked else self.data.span
        return category_axis(self.data.labels), value_axis(low, high)

    def _attach(
        self, series: QAbstractBarSeries, labels: QBarCategoryAxis, amounts: QValueAxis
    ) -> None:
        """One category axis and one value axis - and never a second of either."""
        if self.horizontal:
            self._chart.addAxis(amounts, Qt.AlignmentFlag.AlignBottom)
            self._chart.addAxis(labels, Qt.AlignmentFlag.AlignLeft)
        else:
            self._chart.addAxis(labels, Qt.AlignmentFlag.AlignBottom)
            self._chart.addAxis(amounts, Qt.AlignmentFlag.AlignLeft)
        series.attachAxis(labels)
        series.attachAxis(amounts)

    def _bar_set(self, series: Series, index: int) -> QBarSet:
        bars = QBarSet(series.name)
        bars.append([plot_value(value) for value in series.values])
        bars.setColor(marks.qcolor(self.color_of(series)))
        bars.setBorderColor(marks.qcolor(self.color_of(series)))
        bars.setLabelColor(marks.ink_color(self.mode))
        bars.hovered.connect(
            lambda entered, point, position=index: self._hover(position, point, entered=entered)
        )
        return bars


class BarChart(_CategoryForm):
    """Horizontal bars, sorted by value: "how much, by category, this month".

    Horizontal because the labels are category names, which are words, and
    words read along a line rather than rotated under a tick.

    **Sorted by size, not by name.** Section 7 pairs this form with its
    order, because the question it answers is "what were the big ones" and
    an alphabetical answer makes the reader do the sorting. The order is
    applied to the data, so the table view is in the same order as the
    bars; `sorted_by_value=False` leaves whatever order it was given, for a
    screen whose categories already have a meaningful one.
    """

    horizontal = True

    def __init__(self, *args: Any, sorted_by_value: bool = True, **kwargs: Any) -> None:
        self.sorted_by_value = sorted_by_value
        super().__init__(*args, **kwargs)

    def _prepare(self, data: ChartData) -> ChartData:
        if not self.sorted_by_value or data.is_empty:
            return data
        order = sorted(
            range(len(data.labels)),
            key=lambda index: (-abs(data.column_total(index)).agorot, data.labels[index]),
        )
        return ChartData(
            labels=tuple(data.labels[index] for index in order),
            series=tuple(
                Series(
                    key=item.key,
                    name=item.name,
                    values=tuple(item.values[index] for index in order),
                )
                for item in data.series
            ),
            currency=data.currency,
        )

    def _build_plot(self) -> None:
        bars = QHorizontalBarSeries()
        bars.setBarWidth(self._bar_width())
        for index, series in enumerate(self.data.series):
            bars.append(self._bar_set(series, index))
        bars.setLabelsVisible(False)
        self._chart.addSeries(bars)
        labels, amounts = self._axes()
        self._attach(bars, labels, amounts)

    @staticmethod
    def _bar_width() -> float:
        """Leaves the surface showing between adjacent bars (section 7)."""
        return 0.75


class GroupedBarChart(_CategoryForm):
    """Grouped bars: "income vs spending over months"."""

    def _build_plot(self) -> None:
        bars = QBarSeries()
        bars.setBarWidth(0.8)
        for index, series in enumerate(self.data.series):
            bars.append(self._bar_set(series, index))
        bars.setLabelsVisible(False)
        self._chart.addSeries(bars)
        labels, amounts = self._axes()
        self._attach(bars, labels, amounts)


class StackedBarChart(_CategoryForm):
    """Stacked bars: "assets vs liabilities", two stacks that add up."""

    stacked = True

    def _build_plot(self) -> None:
        bars = QStackedBarSeries()
        bars.setBarWidth(0.6)
        for index, series in enumerate(self.data.series):
            bars.append(self._bar_set(series, index))
        bars.setLabelsVisible(False)
        self._chart.addSeries(bars)
        labels, amounts = self._axes()
        self._attach(bars, labels, amounts)

    def direct_labels(self) -> tuple[str, ...]:
        """None, however few series there are.

        A segment is as tall as its share, and the short ones cannot hold a
        word. The legend carries the names instead - which is the one place
        the direct-label rule is set aside, and it is set aside here rather
        than by every screen that draws a stack.
        """
        return ()


class _PointForm(QtChartPanel):
    """Shared work for the forms drawn along a line of points.

    These are the two forms section 7 gives a crosshair as well as a
    tooltip: a value read off a line needs the column it belongs to said
    out loud, where a bar is its own column.
    """

    crosshair_index: int | None = None
    """Which column the crosshair stands on, or nothing when the pointer is
    away. Kept as the index and not only as a drawn line, so that the hover
    layer can be read without a mouse and without a window on screen."""

    def _axes(self) -> tuple[QBarCategoryAxis, QValueAxis]:
        low, high = self.data.span
        return category_axis(self.data.labels), value_axis(low, high)

    def _line_for(self, series: Series, index: int) -> QLineSeries:
        line = QLineSeries()
        line.setName(series.name)
        for position, value in enumerate(series.values):
            line.append(float(position), plot_value(value))
        line.setPen(marks.mark_pen(self.color_of(series)))
        line.hovered.connect(
            lambda point, state, position=index: self._hover_point(position, point.x(), state)
        )
        return line

    def _hover_point(self, series_index: int, x: float, entered: bool) -> None:
        point_index = max(0, min(len(self.data.labels) - 1, round(x)))
        self.crosshair_index = point_index if entered else None
        self._move_crosshair()
        self._hover(series_index, point_index, entered=entered)

    def _move_crosshair(self) -> None:
        """Stand the rule on the hovered column, or take it away."""
        line = self._crosshair_item()
        if self.crosshair_index is None:
            line.setVisible(False)
            return
        area = self._chart.plotArea()
        at = self._chart.mapToPosition(QPointF(float(self.crosshair_index), 0.0))
        line.setLine(at.x(), area.top(), at.x(), area.bottom())
        line.setVisible(True)

    def _crosshair_item(self) -> QGraphicsLineItem:
        existing = getattr(self, "_crosshair", None)
        if existing is None:
            existing = self._chart.scene().addLine(0.0, 0.0, 0.0, 0.0, marks.axis_pen(self.mode))
            existing.setParentItem(self._chart)
            existing.setVisible(False)
            self._crosshair = existing
        existing.setPen(marks.axis_pen(self.mode))
        return existing

    @property
    def crosshair_is_visible(self) -> bool:
        line = getattr(self, "_crosshair", None)
        return bool(line is not None and line.isVisible())


class LineChart(_PointForm):
    """One line per entity: "spending in one category over time"."""

    def _build_plot(self) -> None:
        labels, amounts = self._axes()
        self._chart.addAxis(labels, Qt.AlignmentFlag.AlignBottom)
        self._chart.addAxis(amounts, Qt.AlignmentFlag.AlignLeft)
        for index, series in enumerate(self.data.series):
            line = self._line_for(series, index)
            self._chart.addSeries(line)
            line.attachAxis(labels)
            line.attachAxis(amounts)


class AreaChart(_PointForm):
    """A filled line: "net worth over time", one series."""

    def _build_plot(self) -> None:
        labels, amounts = self._axes()
        self._chart.addAxis(labels, Qt.AlignmentFlag.AlignBottom)
        self._chart.addAxis(amounts, Qt.AlignmentFlag.AlignLeft)
        for index, series in enumerate(self.data.series):
            upper = self._line_for(series, index)
            area = QAreaSeries(upper)
            # `QAreaSeries` does not take ownership of the series it is
            # given, so without this the upper line is owned by a Python
            # local that goes out of scope at the end of this loop - and
            # the area is left pointing at freed memory, which is an
            # access violation the first time Qt processes an event
            # rather than an exception. Nothing in S46 processed events,
            # so the first screen to use this chart is what found it.
            upper.setParent(area)
            area.setName(series.name)
            colour = marks.qcolor(self.color_of(series))
            area.setPen(marks.mark_pen(self.color_of(series)))
            fill = marks.qcolor(self.color_of(series))
            fill.setAlphaF(AREA_OPACITY)
            area.setBrush(fill)
            area.setBorderColor(colour)
            self._chart.addSeries(area)
            area.attachAxis(labels)
            area.attachAxis(amounts)


class ScatterChart(_PointForm):
    """Points, capped at three series.

    docs/DESIGN.md section 7: in a form where any two marks can sit
    adjacent, the palette cannot clear the all-pairs separation floor past
    three, so a fourth series facets instead of being drawn in a colour
    somebody cannot tell from its neighbour.
    """

    SERIES_LIMIT = SCATTER_SERIES_LIMIT

    def _build_plot(self) -> None:
        labels, amounts = self._axes()
        self._chart.addAxis(labels, Qt.AlignmentFlag.AlignBottom)
        self._chart.addAxis(amounts, Qt.AlignmentFlag.AlignLeft)
        for index, series in enumerate(self.data.series):
            points = QScatterSeries()
            points.setName(series.name)
            points.setMarkerSize(marks.MARKER_SIZE)
            points.setColor(marks.qcolor(self.color_of(series)))
            points.setBorderColor(marks.qcolor(self.color_of(series)))
            for position, value in enumerate(series.values):
                points.append(float(position), plot_value(value))
            points.hovered.connect(
                lambda point, state, position=index: self._hover_point(position, point.x(), state)
            )
            self._chart.addSeries(points)
            points.attachAxis(labels)
            points.attachAxis(amounts)


__all__ = [
    "AREA_OPACITY",
    "HEADROOM",
    "MAX_TICK_LABELS",
    "NICE_STEPS",
    "WANTED_TICKS",
    "AreaChart",
    "BarChart",
    "GroupedBarChart",
    "LineChart",
    "ScatterChart",
    "StackedBarChart",
    "category_axis",
    "nice_step",
    "thinned",
    "value_axis",
]
