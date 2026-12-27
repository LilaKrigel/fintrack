"""Tests for the chart wrappers (work package S46).

The build plan asks for four: palette assignment by entity and stable
under filtering, the dual-axis guard, the scatter three-series cap, and
both themes. Two of them needed deciding what would actually count.

**The dual-axis guard is tested by writing a form that breaks it.** Reading
the axes of the six forms as they are today proves those six are right
now; it says nothing about the seventh form somebody adds in S48. So there
is a form in this file whose only job is to attach a second value axis,
and the guard has to refuse to build it.

**"Stable under filtering" is tested through two charts, not one call.**
The claim is that hiding a category does not repaint the others, so the
test builds a chart of five entities, builds another of three of them
through the same assignment, and compares the colours Qt actually ended up
holding - not the slots the assignment handed out.

Everything a mark cannot be asked about on this platform is asked about as
a number instead: the flow diagram returns its geometry, the crosshair
returns its column, and the tooltip returns its text. The offscreen
platform draws nothing, and a test that needed pixels would be a test that
only ran on somebody's desk.
"""

from __future__ import annotations

from collections.abc import Iterator
from itertools import pairwise
from typing import cast

import pytest
from PySide6.QtCharts import (
    QAbstractBarSeries,
    QAreaSeries,
    QBarSet,
    QScatterSeries,
    QValueAxis,
    QXYSeries,
)
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication

from fintrack.core.money import Money
from fintrack.ui.charts import marks
from fintrack.ui.charts.base import (
    DIRECT_LABELS_UPTO,
    LEGEND_FROM,
    NOTHING_YET,
    SHOW_CHART,
    SHOW_TABLE,
    ChartPanel,
    QtChartPanel,
)
from fintrack.ui.charts.data import (
    OTHER_KEY,
    OTHER_NAME,
    ChartData,
    ChartDataError,
    Series,
    fold_other,
    plot_value,
)
from fintrack.ui.charts.flow import (
    Flow,
    FlowDiagram,
    FlowError,
    columns_for,
    nodes_for,
)
from fintrack.ui.charts.forms import (
    MAX_TICK_LABELS,
    AreaChart,
    BarChart,
    GroupedBarChart,
    LineChart,
    ScatterChart,
    StackedBarChart,
    nice_step,
    thinned,
    value_axis,
)
from fintrack.ui.charts.palette import (
    MAX_SERIES,
    SCATTER_SERIES_LIMIT,
    PaletteError,
    SlotAssignment,
    for_scatter,
)
from fintrack.ui.theme import ThemeManager
from fintrack.ui.theme.tokens import Mode, palette, series_color
from fintrack.ui.widgets.table import SORT_KEY

M = Money.parse

FORMS: list[type[QtChartPanel]] = [
    BarChart,
    GroupedBarChart,
    StackedBarChart,
    LineChart,
    AreaChart,
    ScatterChart,
]
"""Every QtCharts form. Anything true of all of them is parametrised, so a
seventh form added later inherits the whole list by being added here."""

MONTHS = ("Jan", "Feb", "Mar")


def bars_of(chart: QtChartPanel) -> list[QBarSet]:
    """The bar sets of a bar form.

    `series()` is typed as the abstract base, so every read of a real mark
    needs a cast. One helper per kind of mark keeps the casts here instead
    of in thirty assertions.
    """
    series = cast(QAbstractBarSeries, chart._chart.series()[0])
    return list(series.barSets())


def line_of(chart: QtChartPanel) -> QXYSeries:
    return cast(QXYSeries, chart._chart.series()[0])


def area_of(chart: QtChartPanel) -> QAreaSeries:
    return cast(QAreaSeries, chart._chart.series()[0])


def a_series(key: str, name: str, *amounts: str) -> Series:
    return Series(key=key, name=name, values=tuple(M(amount) for amount in amounts))


def two_series() -> ChartData:
    return ChartData(
        MONTHS,
        (
            a_series("c1", "Groceries", "-120", "-200.50", "-80"),
            a_series("c2", "Transport", "-40", "-60", "-55.25"),
        ),
    )


def one_series() -> ChartData:
    return ChartData(MONTHS, (a_series("c1", "Groceries", "-120", "-200.50", "-80"),))


def many_series(count: int) -> ChartData:
    return ChartData(
        MONTHS,
        tuple(
            a_series(f"c{index}", f"Category {index}", "-10", "-20", "-30")
            for index in range(1, count + 1)
        ),
    )


@pytest.fixture
def ui(qapp: QApplication) -> Iterator[QApplication]:
    sheet, pal, font = qapp.styleSheet(), qapp.palette(), qapp.font()
    direction = qapp.layoutDirection()
    ThemeManager(qapp)
    try:
        yield qapp
    finally:
        qapp.setStyleSheet(sheet)
        qapp.setPalette(pal)
        qapp.setFont(font)
        qapp.setLayoutDirection(direction)


# ---------------------------------------------------------------------------
# The data, with no window anywhere near it
# ---------------------------------------------------------------------------


def test_a_series_holds_money_and_nothing_else() -> None:
    with pytest.raises(ChartDataError, match="float"):
        Series(key="c1", name="Groceries", values=(12.5,))  # type: ignore[arg-type]


def test_a_series_needs_a_key_and_a_name() -> None:
    with pytest.raises(ChartDataError, match="needs a key"):
        Series(key="", name="Groceries", values=())
    with pytest.raises(ChartDataError, match="read"):
        Series(key="c1", name="", values=())


def test_two_series_cannot_share_an_entity() -> None:
    with pytest.raises(ChartDataError, match="share a key"):
        ChartData(MONTHS, (a_series("c1", "A", "1", "2", "3"), a_series("c1", "B", "1", "2", "3")))


def test_a_series_must_have_a_value_for_every_label() -> None:
    with pytest.raises(ChartDataError, match="2 values"):
        ChartData(MONTHS, (a_series("c1", "A", "1", "2"),))


def test_the_axis_always_covers_zero() -> None:
    """A bar grows from the baseline, so an axis that skipped it would make
    a small difference look like a large one."""
    data = ChartData(MONTHS, (a_series("c1", "A", "100", "110", "120"),))
    low, high = data.span
    assert low == Money.zero()
    assert high == M("120")


def test_a_stacked_span_adds_the_columns_up() -> None:
    assert two_series().stacked_span[0] == M("-260.50")


def test_the_only_float_is_the_coordinate() -> None:
    amount = M("-200.50")
    assert plot_value(amount) == pytest.approx(-200.5)
    assert amount == M("-200.50")


def test_folding_keeps_the_largest_and_sums_the_rest() -> None:
    data = many_series(10)
    folded = fold_other(data.series)
    assert len(folded) == MAX_SERIES
    assert folded[-1].key == OTHER_KEY
    assert folded[-1].name == OTHER_NAME


def test_folding_sums_exactly() -> None:
    series = (
        a_series("a", "A", "-100", "-100", "-100"),
        a_series("b", "B", "-1.01", "-2.02", "-3.03"),
        a_series("c", "C", "-0.99", "-0.98", "-0.97"),
    )
    folded = fold_other(series, limit=2)
    assert folded[-1].values == (M("-2.00"), M("-3.00"), M("-4.00"))
    before = sum((item.total for item in series), Money.zero())
    after = sum((item.total for item in folded), Money.zero())
    assert before == after


def test_folding_does_not_reshuffle_the_survivors() -> None:
    """A fold must not repaint the series that survived it."""
    series = (
        a_series("small", "Small", "-1"),
        a_series("middle", "Middle", "-50"),
        a_series("big", "Big", "-100"),
        a_series("tiny", "Tiny", "-0.50"),
    )
    folded = fold_other(series, limit=3)
    assert [item.key for item in folded] == ["middle", "big", OTHER_KEY]


def test_folding_what_already_fits_changes_nothing() -> None:
    series = many_series(3).series
    assert fold_other(series) == series


def test_folding_into_one_is_not_folding() -> None:
    with pytest.raises(ChartDataError, match="nothing to fold into"):
        fold_other(many_series(4).series, limit=1)


# ---------------------------------------------------------------------------
# Colour follows the entity
# ---------------------------------------------------------------------------


def test_slots_go_in_the_order_the_entities_were_first_seen() -> None:
    assignment = SlotAssignment(["groceries", "transport", "rent"])
    assert [assignment.slot_of(key) for key in ("groceries", "transport", "rent")] == [1, 2, 3]


def test_asking_twice_gives_the_same_slot() -> None:
    assignment = SlotAssignment()
    assert assignment.slot_of("groceries") == assignment.slot_of("groceries") == 1


def test_a_ninth_entity_is_refused_and_both_ways_out_are_named() -> None:
    assignment = SlotAssignment([f"c{index}" for index in range(MAX_SERIES)])
    with pytest.raises(PaletteError) as refusal:
        assignment.slot_of("one more")
    assert "fold_other" in str(refusal.value)
    assert "small multiples" in str(refusal.value)


def test_the_slot_is_the_same_in_both_themes_and_the_colour_is_not() -> None:
    assignment = SlotAssignment(["groceries"])
    assert assignment.color_of("groceries", Mode.LIGHT) == series_color(Mode.LIGHT, 1)
    assert assignment.color_of("groceries", Mode.DARK) == series_color(Mode.DARK, 1)
    assert assignment.color_of("groceries", Mode.LIGHT) != assignment.color_of(
        "groceries", Mode.DARK
    )


def test_a_scatter_assignment_stops_at_three() -> None:
    assignment = for_scatter(["a", "b", "c"])
    assert assignment.limit == SCATTER_SERIES_LIMIT
    with pytest.raises(PaletteError, match="3 colours"):
        assignment.slot_of("d")


def test_an_assignment_says_whether_more_will_fit() -> None:
    assignment = SlotAssignment([f"c{index}" for index in range(6)])
    assert assignment.fits(["c1", "new"])
    assert not assignment.fits(["one", "two", "three"])


def test_colour_follows_the_entity_through_a_filter(ui: QApplication) -> None:
    """The claim from docs/DESIGN.md section 7, read back off the marks.

    Five categories are charted, then three of them. Nothing the reader can
    see about Transport may change because Groceries was filtered out.
    """
    assignment = SlotAssignment()
    everything = many_series(5)
    wide = GroupedBarChart("All", everything, assignment=assignment)
    before = {series_set.label(): series_set.color() for series_set in bars_of(wide)}

    some = ChartData(MONTHS, (everything.series[1], everything.series[3], everything.series[4]))
    narrow = GroupedBarChart("Some", some, assignment=assignment)
    after = {series_set.label(): series_set.color() for series_set in bars_of(narrow)}

    assert set(after) < set(before)
    for name, colour in after.items():
        assert colour == before[name], f"{name} was repainted by a filter"


def test_a_ninth_series_cannot_be_charted_at_all(ui: QApplication) -> None:
    with pytest.raises(PaletteError, match="fold_other"):
        GroupedBarChart("Nine", many_series(MAX_SERIES + 1))


def test_folding_is_what_makes_a_ninth_category_drawable(ui: QApplication) -> None:
    data = many_series(MAX_SERIES + 1)
    folded = ChartData(data.labels, fold_other(data.series))
    chart = GroupedBarChart("Folded", folded)
    assert len(bars_of(chart)) == MAX_SERIES


def test_scatter_stops_at_three_series(ui: QApplication) -> None:
    """docs/DESIGN.md section 7: past three, two marks sitting next to each
    other cannot be told apart, so the form facets instead."""
    assert ScatterChart.SERIES_LIMIT == SCATTER_SERIES_LIMIT
    ScatterChart("Three", many_series(3))
    with pytest.raises(PaletteError, match="at most 3 series"):
        ScatterChart("Four", many_series(4))


def test_the_other_forms_are_not_capped_at_three(ui: QApplication) -> None:
    for form in FORMS:
        if form is ScatterChart:
            continue
        assert form.SERIES_LIMIT == MAX_SERIES
        form("Five", many_series(5))


# ---------------------------------------------------------------------------
# One value axis
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("form", FORMS)
def test_every_form_has_exactly_one_value_axis(ui: QApplication, form: type[QtChartPanel]) -> None:
    chart = form("Axes", two_series())
    assert chart.value_axis_count == 1
    assert len(chart.chart_axes) == 2  # one value axis, one of categories


class _TwoAxisChart(LineChart):
    """A form that breaks the rule, so that the guard can be seen working."""

    def _build_plot(self) -> None:
        super()._build_plot()
        self._chart.addAxis(QValueAxis(), Qt.AlignmentFlag.AlignRight)


def test_a_form_that_adds_a_second_value_axis_cannot_be_built(ui: QApplication) -> None:
    with pytest.raises(ValueError, match="one value axis"):
        _TwoAxisChart("Two scales", two_series())


def test_a_second_axis_does_not_survive_a_redraw(ui: QApplication) -> None:
    """A redraw builds the axes from nothing rather than adding to them.

    So an axis attached from outside is gone at the next theme switch or
    change of data, and the guard has nothing left to catch - which is the
    right order for those two to happen in.
    """
    chart = LineChart("Axes", two_series())
    chart._chart.addAxis(QValueAxis(), Qt.AlignmentFlag.AlignRight)
    assert chart.value_axis_count == 2
    chart.set_mode(Mode.DARK)
    assert chart.value_axis_count == 1


def test_there_is_no_public_way_to_add_an_axis(ui: QApplication) -> None:
    """The acceptance criterion is about the API, not about today's forms."""
    chart = LineChart("Axes", two_series())
    public = sorted(
        name
        for name in dir(chart)
        if ("axis" in name.lower() or "axes" in name.lower()) and name[0] != "_"
    )
    assert public == ["chart_axes", "value_axis_count"]


# ---------------------------------------------------------------------------
# The table view
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("form", FORMS)
def test_every_chart_has_a_table_of_the_same_numbers(
    ui: QApplication, form: type[QtChartPanel]
) -> None:
    data = two_series()
    chart = form("Table", data)
    model = chart.table.source_model()
    assert model is not None
    assert model.rowCount() == len(data.labels)
    assert model.columnCount() == data.count + 1

    shown = {
        model.index(row, column).data()
        for row in range(model.rowCount())
        for column in range(1, model.columnCount())
    }
    expected = {
        value.format(currency=data.currency) for item in chart.data.series for value in item.values
    }
    assert shown == expected


def test_the_table_sorts_money_by_its_amount(ui: QApplication) -> None:
    chart = LineChart("Table", one_series())
    model = chart.table.source_model()
    assert model is not None
    keys = [model.index(row, 1).data(SORT_KEY) for row in range(model.rowCount())]
    assert keys == [-12000, -20050, -8000]


@pytest.mark.parametrize("form", FORMS)
def test_the_toggle_swaps_the_chart_for_the_table(
    ui: QApplication, form: type[QtChartPanel]
) -> None:
    chart = form("Toggle", two_series())
    # Read into names: mypy narrows a property at the expression, and would
    # then call everything after the first assertion unreachable.
    showing = [chart.is_table_shown]
    labels = [chart.toggle.text()]

    chart.toggle.click()
    showing.append(chart.is_table_shown)
    labels.append(chart.toggle.text())

    chart.toggle.click()
    showing.append(chart.is_table_shown)
    labels.append(chart.toggle.text())

    assert showing == [False, True, False]
    assert labels == [SHOW_TABLE, SHOW_CHART, SHOW_TABLE]


def test_nothing_to_chart_says_so_rather_than_showing_an_empty_frame(ui: QApplication) -> None:
    chart = BarChart("Empty", ChartData((), ()))
    assert chart.stack.currentWidget() is chart.empty
    assert chart.empty.sentence() == NOTHING_YET
    assert chart.value_axis_count == 0

    chart.show_table(True)
    assert chart.is_table_shown


def test_an_empty_chart_fills_up_when_the_data_arrives(ui: QApplication) -> None:
    chart = BarChart("Empty", ChartData((), ()))
    chart.set_data(two_series())
    assert chart.stack.currentWidget() is chart.canvas
    assert chart.value_axis_count == 1


# ---------------------------------------------------------------------------
# Legend and direct labels
# ---------------------------------------------------------------------------


def test_one_series_needs_no_legend_because_the_title_names_it(ui: QApplication) -> None:
    chart = LineChart("Groceries", one_series())
    assert not chart.legend_is_visible
    assert not chart._chart.legend().isVisible()
    assert chart.direct_labels() == ()


def test_two_series_get_a_legend_and_their_names_on_the_marks(ui: QApplication) -> None:
    chart = LineChart("Spending", two_series())
    assert chart.legend_is_visible
    assert chart._chart.legend().isVisible()
    assert chart.direct_labels() == ("Groceries", "Transport")
    assert [item.text() for item in chart.direct_label_items()] == ["Groceries", "Transport"]


def test_five_series_keep_the_legend_and_lose_the_direct_labels(ui: QApplication) -> None:
    chart = LineChart("Spending", many_series(DIRECT_LABELS_UPTO + 1))
    assert chart.legend_is_visible
    assert chart.direct_labels() == ()
    assert chart.direct_label_items() == ()


def test_the_legend_appears_at_two_series_exactly(ui: QApplication) -> None:
    assert LEGEND_FROM == 2
    assert not LineChart("One", many_series(1)).legend_is_visible
    assert LineChart("Two", many_series(2)).legend_is_visible


def test_a_stack_keeps_its_legend_and_never_labels_its_segments(ui: QApplication) -> None:
    """The one exception: a segment is as tall as its share and the short
    ones cannot hold a word."""
    chart = StackedBarChart("Assets", two_series())
    assert chart.legend_is_visible
    assert chart.direct_labels() == ()


def test_a_label_never_wears_the_colour_it_is_labelling(ui: QApplication) -> None:
    """docs/DESIGN.md section 7. A reader who cannot separate two hues is
    not helped by a name written in one of them."""
    chart = LineChart("Spending", two_series())
    ink = marks.ink_color(Mode.LIGHT)
    series_colours = [QColor(str(chart.color_of(item))) for item in chart.data.series]
    for item in chart.direct_label_items():
        assert item.brush().color() == ink
        assert item.brush().color() not in series_colours


def test_the_legend_text_is_ink_too(ui: QApplication) -> None:
    chart = LineChart("Spending", two_series())
    assert chart._chart.legend().labelColor() == marks.secondary_color(Mode.LIGHT)


# ---------------------------------------------------------------------------
# Both themes
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("mode", [Mode.LIGHT, Mode.DARK])
@pytest.mark.parametrize("form", FORMS)
def test_every_form_paints_itself_in_either_theme(ui: QApplication, form: type, mode: Mode) -> None:
    chart = form("Theme", two_series(), mode=mode)
    assert chart.mode is mode
    assert chart._chart.backgroundBrush().color() == QColor(str(palette(mode).surface))
    assert chart.color_of(chart.data.series[0]) == series_color(mode, 1)


def test_switching_the_theme_repaints_the_marks_without_moving_the_slots(
    ui: QApplication,
) -> None:
    """A chart paints its own series colours, so a stylesheet switch alone
    would leave it in the theme before it."""
    chart = GroupedBarChart("Theme", two_series())
    light = [series_set.color() for series_set in bars_of(chart)]
    assert light[0] == QColor(str(series_color(Mode.LIGHT, 1)))

    chart.set_mode(Mode.DARK)
    dark = [series_set.color() for series_set in bars_of(chart)]
    assert dark[0] == QColor(str(series_color(Mode.DARK, 1)))
    assert dark[1] == QColor(str(series_color(Mode.DARK, 2)))
    assert chart.assignment.slot_of("c1") == 1


def test_the_axes_recede_in_both_themes(ui: QApplication) -> None:
    for mode in (Mode.LIGHT, Mode.DARK):
        chart = LineChart("Theme", one_series(), mode=mode)
        for axis in chart.chart_axes:
            assert axis.labelsColor() == marks.secondary_color(mode)
            assert axis.linePen().color() == QColor(str(palette(mode).axis))


def test_only_the_value_axis_carries_a_grid(ui: QApplication) -> None:
    chart = LineChart("Grid", one_series())
    for axis in chart.chart_axes:
        assert axis.isGridLineVisible() is isinstance(axis, QValueAxis)


# ---------------------------------------------------------------------------
# Marks
# ---------------------------------------------------------------------------


def test_a_line_is_two_pixels_of_its_own_colour(ui: QApplication) -> None:
    chart = LineChart("Marks", one_series())
    pen = line_of(chart).pen()
    assert pen.width() == marks.LINE_WIDTH == 2
    assert pen.color() == QColor(str(series_color(Mode.LIGHT, 1)))


def test_a_marker_is_big_enough_to_hit(ui: QApplication) -> None:
    chart = ScatterChart("Marks", one_series())
    assert cast(QScatterSeries, chart._chart.series()[0]).markerSize() >= 8
    assert marks.MARKER_SIZE >= 8


def test_an_area_is_filled_behind_its_own_line(ui: QApplication) -> None:
    chart = AreaChart("Net worth", one_series())
    area = area_of(chart)
    assert area.brush().color().alphaF() < 1.0
    assert area.pen().color() == QColor(str(series_color(Mode.LIGHT, 1)))


def test_no_chart_draws_a_border_round_itself(ui: QApplication) -> None:
    """Section 7: no chart borders. QtCharts draws none by default, so this
    pins the outcome rather than the call - and fails if that default ever
    moves underneath us."""
    for form in FORMS:
        chart = form("Chrome", two_series())
        assert chart._chart.backgroundPen().style() is Qt.PenStyle.NoPen


def test_a_chart_of_nothing_but_zeroes_still_has_an_axis(ui: QApplication) -> None:
    """An empty month is a real month. Without headroom its axis would have
    no width at all, and Qt would stack every tick in one place."""
    data = ChartData(MONTHS, (a_series("c1", "Spend", "0", "0", "0"),))
    chart = LineChart("Quiet month", data)
    axis = next(a for a in chart.chart_axes if isinstance(a, QValueAxis))
    assert axis.max() > axis.min()


# ---------------------------------------------------------------------------
# Hover
# ---------------------------------------------------------------------------


def test_hovering_a_line_says_which_column_and_how_much(ui: QApplication) -> None:
    chart = LineChart("Hover", one_series())
    chart.resize(600, 300)
    heard: list[str] = []
    chart.hovered.connect(heard.append)

    line_of(chart).hovered.emit(QPointF(1.0, -200.5), True)
    assert chart.crosshair_index == 1
    assert chart.crosshair_is_visible
    assert chart.tooltip == "Groceries - Feb - -₪200.50"
    assert heard == [chart.tooltip]


def test_the_crosshair_goes_away_with_the_pointer(ui: QApplication) -> None:
    chart = LineChart("Hover", one_series())
    chart.resize(600, 300)
    line_of(chart).hovered.emit(QPointF(1.0, -200.5), True)
    line_of(chart).hovered.emit(QPointF(1.0, -200.5), False)
    assert chart.crosshair_index is None
    assert not chart.crosshair_is_visible
    assert chart.tooltip == ""


def test_hovering_a_bar_names_that_bar_and_draws_no_crosshair(ui: QApplication) -> None:
    """Section 7: a crosshair on line and area, a per-mark tooltip on bars.
    A bar is its own column, so a rule through it says nothing new."""
    chart = GroupedBarChart("Hover", two_series())
    bars_of(chart)[1].hovered.emit(True, 2)
    assert chart.tooltip == "Transport - Mar - -₪55.25"
    assert not hasattr(chart, "crosshair_index")


def test_a_tooltip_is_formatted_from_the_amount_and_not_from_the_plot(
    ui: QApplication,
) -> None:
    """The coordinate is a float; the tooltip is not read back from it."""
    data = ChartData(("Jan",), (a_series("c1", "Rounding", "-0.07"),))
    chart = LineChart("Hover", data)
    assert chart.tooltip_for(0, 0).endswith("-₪0.07")


def test_the_tooltip_reaches_the_canvas_as_well_as_the_signal(ui: QApplication) -> None:
    chart = LineChart("Hover", one_series())
    line_of(chart).hovered.emit(QPointF(0.0, -120.0), True)
    assert chart.canvas.toolTip() == chart.tooltip


# ---------------------------------------------------------------------------
# The bar chart's order
# ---------------------------------------------------------------------------


def test_bars_are_sorted_by_size_and_the_table_agrees(ui: QApplication) -> None:
    data = ChartData(("Rent", "Coffee", "Food"), (a_series("c1", "Spend", "-4000", "-30", "-900"),))
    chart = BarChart("By category", data)
    assert chart.data.labels == ("Rent", "Food", "Coffee")
    assert [row[0] for row in chart.table_rows()] == ["Rent", "Food", "Coffee"]


def test_bars_can_be_left_in_the_order_they_came_in(ui: QApplication) -> None:
    data = ChartData(("Rent", "Coffee", "Food"), (a_series("c1", "Spend", "-4000", "-30", "-900"),))
    chart = BarChart("By category", data, sorted_by_value=False)
    assert chart.data.labels == ("Rent", "Coffee", "Food")


def test_sorting_does_not_shuffle_the_values_away_from_their_labels(
    ui: QApplication,
) -> None:
    data = ChartData(("Rent", "Coffee", "Food"), (a_series("c1", "Spend", "-4000", "-30", "-900"),))
    chart = BarChart("By category", data)
    rows = {row[0]: row[1] for row in chart.table_rows()}
    assert rows["Coffee"] == M("-30").format()
    assert rows["Rent"] == M("-4000").format()


def test_the_other_forms_keep_the_order_they_were_given(ui: QApplication) -> None:
    """Months are in an order already, and sorting them by size would be
    worse than useless."""
    chart = LineChart("Over time", two_series())
    assert chart.data.labels == MONTHS


# ---------------------------------------------------------------------------
# The flow diagram
# ---------------------------------------------------------------------------


def a_flow_set() -> list[Flow]:
    return [
        Flow("income", "groceries", M("1200")),
        Flow("income", "rent", M("4000")),
        Flow("income", "savings", M("800")),
        Flow("groceries", "savings", M("100")),
    ]


def test_a_flow_runs_forwards_and_not_into_itself() -> None:
    with pytest.raises(FlowError, match="into itself"):
        Flow("income", "income", M("100"))
    with pytest.raises(FlowError, match="other way round"):
        Flow("income", "rent", M("-100"))


def test_the_columns_come_out_of_the_graph() -> None:
    columns = columns_for(a_flow_set())
    assert columns["income"] == 0
    assert columns["rent"] == 1
    assert columns["savings"] == 2


def test_a_circle_of_flows_has_no_left_and_no_right() -> None:
    circle = [Flow("a", "b", M("1")), Flow("b", "c", M("1")), Flow("c", "a", M("1"))]
    with pytest.raises(FlowError, match="circle"):
        columns_for(circle)


def test_a_node_is_as_big_as_the_larger_of_what_goes_in_and_out() -> None:
    nodes = {node.key: node for node in nodes_for(a_flow_set())}
    assert nodes["income"].amount == M("6000")
    assert nodes["groceries"].amount == M("1200")  # 1200 in, 100 out, not 1300
    assert nodes["savings"].amount == M("900")


def test_the_blocks_are_as_tall_as_their_amounts(ui: QApplication) -> None:
    diagram = FlowDiagram("Where the money went", a_flow_set())
    diagram.flow_canvas.resize(400, 200)
    rects = diagram.flow_canvas.node_rects()
    assert rects["rent"].height() == pytest.approx(rects["groceries"].height() * 4000 / 1200, 0.01)
    assert rects["income"].x() < rects["rent"].x() < rects["savings"].x()


def test_a_ribbon_is_as_thick_as_its_share(ui: QApplication) -> None:
    diagram = FlowDiagram("Where the money went", a_flow_set())
    diagram.flow_canvas.resize(400, 200)
    ribbons = {(r.flow.source, r.flow.target): r for r in diagram.flow_canvas.ribbons()}
    assert len(ribbons) == len(a_flow_set())
    to_rent = ribbons[("income", "rent")].thickness
    to_groceries = ribbons[("income", "groceries")].thickness
    assert to_rent == pytest.approx(to_groceries * 4000 / 1200, 0.01)


def test_the_flow_diagram_has_a_table_like_every_other_chart(ui: QApplication) -> None:
    diagram = FlowDiagram("Where the money went", a_flow_set())
    assert diagram.table_headers() == ["From", "To", "Amount"]
    assert diagram.table_rows()[1] == ["income", "rent", M("4000").format()]
    diagram.toggle.click()
    assert diagram.is_table_shown


def test_a_flow_node_is_coloured_by_entity_and_a_ninth_is_refused(ui: QApplication) -> None:
    diagram = FlowDiagram("Where the money went", a_flow_set())
    assert diagram.assignment.color_of("income", Mode.LIGHT) == series_color(Mode.LIGHT, 1)

    crowd = [Flow("income", f"c{index}", M("10")) for index in range(MAX_SERIES)]
    with pytest.raises(PaletteError, match="small multiples"):
        FlowDiagram("Too many", crowd)


def test_the_flow_diagram_follows_the_theme(ui: QApplication) -> None:
    diagram = FlowDiagram("Where the money went", a_flow_set(), mode=Mode.DARK)
    assert diagram.mode is Mode.DARK
    assert diagram.assignment.color_of("income", Mode.DARK) == series_color(Mode.DARK, 1)
    diagram.set_mode(Mode.LIGHT)
    assert diagram.flow_canvas._mode is Mode.LIGHT


def test_a_flow_diagram_with_no_flows_says_so(ui: QApplication) -> None:
    diagram = FlowDiagram("Where the money went", [])
    assert diagram.stack.currentWidget() is diagram.empty
    assert diagram.nodes == ()


def test_the_panel_is_the_same_panel_for_every_form(ui: QApplication) -> None:
    """Whatever the canvas is, the title, the toggle and the table are the
    panel's - which is what makes "every chart has a table view" true of a
    form nobody has written yet."""
    for chart in (LineChart("A", two_series()), FlowDiagram("B", a_flow_set())):
        assert isinstance(chart, ChartPanel)
        assert chart.toggle.text() == SHOW_TABLE
        assert chart.table.source_model() is not None


@pytest.mark.parametrize("form", FORMS)
def test_a_chart_survives_the_event_loop(ui: QApplication, form: type[QtChartPanel]) -> None:
    """Build it, let Qt run, and read it again.

    Every other test here builds a chart and asks it questions without
    Qt ever processing an event, and that is how `AreaChart` shipped
    holding a series Python owned and C++ had been handed: the first
    screen to put one in a window crashed on the first event, with an
    access violation rather than an exception. One event loop per form
    is what that cost, and it is cheap.
    """
    chart = form("Survives", two_series())
    ui.processEvents()
    chart.set_mode(Mode.DARK)
    ui.processEvents()
    assert chart.value_axis_count == 1
    assert chart.data.count == 2


# ---------------------------------------------------------------------------
# An axis a person can read a number off
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("span", "expected"),
    [
        (100.0, 20.0),
        (124_303.0, 25_000.0),
        (15_225.0, 5_000.0),
        (9.0, 2.0),
        (0.4, 0.1),
    ],
)
def test_a_step_is_a_number_somebody_would_have_chosen(span: float, expected: float) -> None:
    """1, 2, 2.5, 5 or 10 times a power of ten, and never 3,806."""
    assert nice_step(span) == pytest.approx(expected)


def test_a_span_of_nothing_still_gives_a_step() -> None:
    """Dividing by it comes next, so zero is not an answer."""
    assert nice_step(0.0) == 1.0
    assert nice_step(-5.0) == 1.0


def test_the_axis_ends_on_round_numbers_either_side(ui: QApplication) -> None:
    """**The failure this is here for.** Five percent of headroom on a
    real total gave Qt a range of 0 to 124,303, which it divided into
    equal parts: ticks at 3,806 and 7,613 and 11,419. Each one correct,
    none of them a number anybody can place a bar against.
    """
    axis = value_axis(Money.zero(), Money.parse("118384.00"))
    step = nice_step(axis.max() - axis.min())
    assert axis.min() % step == pytest.approx(0.0)
    assert axis.max() % step == pytest.approx(0.0)
    assert axis.tickCount() == round((axis.max() - axis.min()) / step) + 1


def test_the_axis_still_covers_the_tallest_mark(ui: QApplication) -> None:
    """Rounding the ends is only safe outwards. Rounding the top down
    would put the largest bar through the roof of the frame."""
    largest = Money.parse("118384.00")
    axis = value_axis(Money.zero(), largest)
    assert axis.max() >= float(largest.agorot) / 100


def test_a_flat_series_does_not_collapse_to_one_tick(ui: QApplication) -> None:
    same = Money.parse("500.00")
    axis = value_axis(same, same)
    assert axis.max() > axis.min()


def test_a_short_list_of_labels_is_left_alone() -> None:
    labels = tuple(f"{month}" for month in range(1, 7))
    assert thinned(labels) == list(labels)


def test_a_long_list_keeps_its_last_label_and_an_even_stride() -> None:
    """Twenty-four months in the width of a chart is twenty-four
    labels, and Qt does not drop any: it shortens every one until they
    fit, so the axis read `Apr...`, `Ma...`, `Jun...`. Blanking the ones
    there is no room for leaves the rest readable - and the marks where
    they were, because an empty string still takes its place."""
    labels = tuple(f"m{index}" for index in range(24))
    shown = thinned(labels)
    assert len(shown) == len(labels)
    assert shown[-1] == "m23"
    named = [index for index, text in enumerate(shown) if text]
    assert len(named) <= MAX_TICK_LABELS
    strides = {later - earlier for earlier, later in pairwise(named)}
    assert len(strides) == 1, f"labels are not evenly spaced: {named}"
