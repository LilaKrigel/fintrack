"""The reports screen: a filter, a chart, a table, and a way out of it.

S34 does the adding up and this screen does nothing to the numbers. It
chooses which question to ask, draws the answer twice - as a chart and
as a table - and hands the rows to whoever is exporting them. Every
figure on it comes from one `Report`, which is what lets the screen
promise that the chart, the table and the export are the same numbers.

**The table is not a second rendering of the chart.** It is built from
the report's lines, and the chart is built from the same lines, so a
reader toggling between them is looking at one list laid out two ways.
A screen that fed a chart from one query and a table from another is
how two halves of a page come to disagree.

**An export is the table.** `ReportView.rows()` returns exactly what is
on screen, headers and all, and the export signal carries that - not a
filter for somebody else to re-run. "Exports reproduce what is on
screen" is only a promise if the thing exported is the thing shown.

**An empty period says so rather than drawing nothing.** A chart with
no bars and a table with no rows look like a broken screen; an empty
state with the period in it looks like an answer.

**The drill-through is the same contract as S47's.** Every line is a
`Drillable` carrying the filter that finds its rows, so clicking a
figure on this screen and clicking one on Overview go to the same
place by the same route.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from typing import Final

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from fintrack.core.dates import Period
from fintrack.core.money import Money
from fintrack.core.reports import CHARGE, PURCHASE, Basis, GroupBy, Line, Report
from fintrack.services.report_service import ReportService, Request
from fintrack.storage.repositories import TransactionFilter
from fintrack.ui.charts.data import OTHER_NAME, ChartData, Series
from fintrack.ui.charts.forms import BarChart
from fintrack.ui.charts.table_model import ChartTableModel
from fintrack.ui.figures import Drill
from fintrack.ui.i18n import tr
from fintrack.ui.theme import tokens, unpainted
from fintrack.ui.theme.tokens import Mode
from fintrack.ui.views.overview import Drillable, clear_layout
from fintrack.ui.widgets import DataTable, DateRangePicker, EmptyState, MoneyLabel
from fintrack.ui.widgets.scroller import scrolling

CHART: Final = "chart"
TABLE: Final = "table"

GROUPINGS: Final[tuple[tuple[GroupBy, str], ...]] = (
    (GroupBy.CATEGORY, "By category"),
    (GroupBy.MERCHANT, "By merchant"),
    (GroupBy.TAG, "By tag"),
    (GroupBy.ACCOUNT, "By account"),
    (GroupBy.PROFILE, "By person"),
    (GroupBy.PERIOD, "By month"),
)

BASES: Final[tuple[tuple[Basis, str], ...]] = (
    (PURCHASE, "When it was bought"),
    (CHARGE, "When it was charged"),
)

HEADERS: Final = ("Name", "Amount", "Transactions")
"""The table's columns, and therefore the export's."""


def headers() -> tuple[str, ...]:
    """The column names in the language the interface is in.

    A function rather than a translated constant: the catalogue is
    chosen after this module is imported, so a constant would be
    frozen in English on every run.
    """
    return tuple(tr(name) for name in HEADERS)


OVERLAP_WARNING: Final = (
    "Rows carrying more than one tag are counted under each, so these lines "
    "come to more than the ledger."
)


class ReportError(ValueError):
    """A report screen that cannot be built as asked."""


class View(StrEnum):
    """Which way the same lines are being looked at.

    The values are identifiers, not words. S53's retrofit wrapped them
    in `tr` and nothing noticed, because in English the translation of
    "chart" is "chart" - but the member's value is what a saved view
    preference is written as, so in Hebrew this enum would have had
    different values than the ones already on disk. S56 found it by
    rendering the screen in Hebrew. `tests/ui/test_rtl.py` now refuses
    a `tr` anywhere in an enum body.
    """

    CHART = CHART
    TABLE = TABLE


# ---------------------------------------------------------------------------
# What a report looks like as rows
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Row:
    """One line of the table, which is also one line of the export."""

    name: str
    amount: Money
    count: int

    def as_text(self) -> tuple[str, str, str]:
        """The row as a person reads it, which is what an export holds."""
        return (self.name, self.amount.format(), str(self.count))

    def sort_keys(self) -> tuple[str, int, int]:
        """What each column sorts by.

        The amount sorts by its agorot and not by the string, or
        1,000.00 would come between 100.00 and 20.00 - which is the
        commonest way a money table lies about its own order.
        """
        return (self.name, self.amount.agorot, self.count)


def rows_of(report: Report) -> list[Row]:
    return [Row(line.label, line.amount, line.count) for line in report.lines]


def chart_data(report: Report, *, limit: int = tokens.MAX_SERIES) -> ChartData:
    """The report as something a chart can draw.

    Magnitudes, because a bar chart of spending reads better upright
    and the sign is already in the table beside it. Folded to the
    chart's limit so that a month with forty merchants is a chart
    rather than a thicket.
    """
    lines = report.lines[:limit]
    rest = report.lines[limit:]
    values = [abs(line.amount) for line in lines]
    labels = [line.label for line in lines]
    if rest:
        values.append(sum((abs(line.amount) for line in rest), Money.zero()))
        labels.append(OTHER_NAME)
    # No early return for an empty report: a series of no values
    # beside no labels is already an empty `ChartData`, so the check
    # was indistinguishable from no check.
    return ChartData(
        labels=tuple(labels),
        series=(Series(key="amount", name="Amount", values=tuple(values)),),
    )


# ---------------------------------------------------------------------------
# One line on the screen
# ---------------------------------------------------------------------------


class ReportRow(Drillable):
    """One line of the report, clickable through to its transactions."""

    def __init__(self, line: Line, period: Period, parent: QWidget | None = None) -> None:
        super().__init__(_drill_for(line, period), role="row", parent=parent)
        self.line = line

        row = QHBoxLayout(self)
        row.setContentsMargins(tokens.Space.S, tokens.Space.XS, tokens.Space.S, tokens.Space.XS)
        row.setSpacing(tokens.Space.S)

        self.name = QLabel(line.label)
        self.name.setProperty("role", "body")
        row.addWidget(self.name, 1)

        self.count = QLabel(f"{line.count}")
        self.count.setProperty("role", "caption")
        row.addWidget(self.count)

        self.amount = MoneyLabel(line.amount)
        row.addWidget(self.amount)


def _drill_for(line: Line, period: Period) -> Drill:
    """The rows behind a line, as a filter the transactions screen takes.

    Only a category line can be filtered precisely today: the filter
    knows category, account, merchant and tag ids, and this screen's
    other groupings key on a name or a month. Those lines say they are
    not drillable rather than offering a filter that would show the
    wrong list - which is the same rule S47 follows for a derived
    figure.
    """
    filters = None
    if line.key.isdigit():
        filters = TransactionFilter(category_ids=(int(line.key),), period=period)
    return Drill(
        label=line.label,
        amount=line.amount,
        filters=filters,
        caption=f"{line.count} transactions",
        sums_its_rows=filters is not None,
    )


# ---------------------------------------------------------------------------
# The screen
# ---------------------------------------------------------------------------


class ReportsView(QWidget):
    """Ask a question six ways, see the answer two ways, take it away."""

    drill_through = Signal(object)
    """A `TransactionFilter`, as on Overview."""

    export_requested = Signal(object)
    """The rows on screen, headers first. Not a filter: an export that
    re-ran the query could differ from what the person is looking at."""

    report_changed = Signal(object)

    def __init__(
        self,
        service: ReportService,
        *,
        today: date | None = None,
        mode: Mode = Mode.LIGHT,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._service = service
        self._today = today if today is not None else date.today()
        self._mode = mode
        # An empty report rather than `None`, so that `rows()` has one
        # path instead of two and the empty case is the same code as
        # every other case. `refresh()` replaces it before the screen
        # is shown.
        self._report: Report = Report(GroupBy.CATEGORY, PURCHASE)
        self.rows_shown: list[ReportRow] = []

        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(tokens.Space.M)

        body = QHBoxLayout()
        body.setSpacing(tokens.Space.M)
        body.addWidget(self._build_sidebar())
        body.addWidget(self._build_body(), 1)
        column.addLayout(body, 1)

        self.refresh()

    # -- the skeleton ------------------------------------------------------

    def _build_sidebar(self) -> QWidget:
        panel = QFrame()
        panel.setProperty("role", "card")

        column = QVBoxLayout(panel)
        column.setContentsMargins(*(tokens.Space.M,) * 4)
        column.setSpacing(tokens.Space.M)

        heading = QLabel(tr("Report"))
        heading.setProperty("role", "h2")
        column.addWidget(heading)

        self.grouping = QComboBox()
        for how, label in GROUPINGS:
            self.grouping.addItem(tr(label), how)
        self.grouping.currentIndexChanged.connect(lambda _index: self.refresh())
        column.addWidget(self._labelled(tr("Group by"), self.grouping))

        self.basis = QComboBox()
        for basis, label in BASES:
            self.basis.addItem(tr(label), basis)
        self.basis.currentIndexChanged.connect(lambda _index: self.refresh())
        column.addWidget(self._labelled(tr("Count the month"), self.basis))

        self.dates = DateRangePicker(today=self._today)
        self.dates.range_changed.connect(lambda _period: self.refresh())
        column.addWidget(self._labelled(tr("Period"), self.dates))

        self.export_button = QPushButton(tr("Export"))
        self.export_button.clicked.connect(self._export)
        column.addWidget(self.export_button)

        column.addStretch(1)

        # The sidebar scrolls, the report beside it does not. Wrapping
        # the whole screen would put the table and the chart inside a
        # scroll area too, and a table that scrolls its own rows inside
        # something that also scrolls is two scrollbars arguing. The
        # fixed width moves to the area because that is now the widget
        # the row beside it is laid out against.
        area = scrolling(panel, name=tr("Report"))
        area.setFixedWidth(tokens.DETAIL_PANE_WIDTH)
        return area

    def _labelled(self, text: str, widget: QWidget) -> QWidget:
        holder = unpainted(QWidget())
        column = QVBoxLayout(holder)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(tokens.Space.XS)
        caption = QLabel(text)
        caption.setProperty("role", "caption")
        caption.setBuddy(widget)
        if not widget.accessibleName():
            # The buddy is the visual relationship; this is the one a
            # screen reader can rely on. Only when the control has not
            # already named itself - a control that knows better wins.
            widget.setAccessibleName(text)
        column.addWidget(caption)
        column.addWidget(widget)
        return holder

    def _build_body(self) -> QWidget:
        panel = QFrame()
        panel.setProperty("role", "card")
        column = QVBoxLayout(panel)
        column.setContentsMargins(*(tokens.Space.M,) * 4)
        column.setSpacing(tokens.Space.S)

        header = QHBoxLayout()
        self.title = QLabel()
        self.title.setProperty("role", "h2")
        header.addWidget(self.title, 1)

        self.total = MoneyLabel(Money.zero())
        header.addWidget(self.total)
        column.addLayout(header)

        self.warning = QLabel(tr(OVERLAP_WARNING))
        self.warning.setProperty("role", "caption")
        self.warning.setWordWrap(True)
        self.warning.setVisible(False)
        column.addWidget(self.warning)

        self.toggle = QButtonGroup(self)
        toggles = QHBoxLayout()
        for index, (name, label) in enumerate(((CHART, tr("Chart")), (TABLE, tr("Table")))):
            button = QPushButton(label)
            button.setCheckable(True)
            button.setChecked(index == 0)
            button.setProperty("view", name)
            self.toggle.addButton(button, index)
            toggles.addWidget(button)
        toggles.addStretch(1)
        self.toggle.setExclusive(True)
        self.toggle.idClicked.connect(self._show_view)
        column.addLayout(toggles)

        self.pages = QStackedWidget()
        self.chart = BarChart(tr("Amount"), ChartData((), ()), mode=self._mode)
        # Every chart carries its own "Table" link, which is right on
        # the screens where the chart is the whole card. Here the screen
        # already has a Chart/Table pair above it, so the link was a
        # second control with the same word on it, four inches away,
        # switching to a different table.
        self.chart.toggle.hide()
        self.table = DataTable()
        self.table.setAccessibleName(tr("report"))
        self.rows_panel = QWidget()
        self.rows_layout = QVBoxLayout(self.rows_panel)
        self.rows_layout.setContentsMargins(0, 0, 0, 0)
        self.rows_layout.setSpacing(0)

        self.pages.addWidget(self.chart)
        self.pages.addWidget(self.rows_panel)
        column.addWidget(self.pages, 1)

        self.empty = EmptyState(
            "[]",
            tr("Nothing in this period. Try a wider range, or a different grouping."),
        )
        self.empty.setVisible(False)
        column.addWidget(self.empty)
        return panel

    # -- asking the question ----------------------------------------------

    @property
    def request(self) -> Request:
        """What the sidebar is currently asking.

        The grouping is rebuilt with `GroupBy(...)` rather than taken
        as it comes: Qt flattens a `StrEnum` through `QVariant`, so
        `currentData()` hands back a plain string. `core.reports`
        compares groupings with `is`, so a plain string matched
        nothing and fell through to the last branch - every report
        came out grouped by month while the title said otherwise.
        Converting here turns that into a `ValueError` at the one
        place the two type systems meet.
        """
        return Request(
            group_by=GroupBy(self.grouping.currentData()),
            basis=str(self.basis.currentData()),  # type: ignore[arg-type]
            period=self.dates.period(),
        )

    @property
    def report(self) -> Report:
        return self._report

    def refresh(self) -> None:
        request = self.request
        report = self._service.report(request)
        self._report = report
        self._draw(report)
        self.report_changed.emit(report)

    def _draw(self, report: Report) -> None:
        self.title.setText(_title_for(report))
        self.total.set_amount(report.total)
        self.warning.setVisible(not report.is_exclusive)
        self.total.setVisible(report.is_exclusive)

        self.chart.set_data(chart_data(report))
        found = rows_of(report)
        self.table.set_model(
            ChartTableModel(
                headers(),
                [row.as_text() for row in found],
                [row.sort_keys() for row in found],
                parent=self.table,
            )
        )

        clear_layout(self.rows_layout)
        self.rows_shown = []
        period = report.period if report.period is not None else self.dates.period()
        for line in report.lines:
            row = ReportRow(line, period)
            row.activated.connect(self.drill_through.emit)
            self.rows_layout.addWidget(row)
            self.rows_shown.append(row)
        self.rows_layout.addStretch(1)

        self.empty.setVisible(report.is_empty)
        self.pages.setVisible(not report.is_empty)

    # -- looking at the answer ---------------------------------------------

    def _show_view(self, index: int) -> None:
        self.pages.setCurrentIndex(index)

    def show_view(self, view: View) -> None:
        index = 0 if view is View.CHART else 1
        button = self.toggle.button(index)
        if button is not None:
            button.setChecked(True)
        self._show_view(index)

    @property
    def current_view(self) -> View:
        return View.CHART if self.pages.currentIndex() == 0 else View.TABLE

    # -- taking it away ----------------------------------------------------

    def rows(self) -> list[tuple[str, ...]]:
        """Exactly what the table shows, headers first.

        The same list the export carries, so "the export reproduces
        what is on screen" is true because they are the same object
        rather than because two code paths were kept in step.
        """
        return [headers(), *(row.as_text() for row in rows_of(self._report))]

    def _export(self) -> None:
        self.export_requested.emit(self.rows())


def _title_for(report: Report) -> str:
    label = tr(dict(GROUPINGS).get(report.group_by, report.group_by.value))
    if report.period is None:
        return label
    return f"{label}, {report.period}"


def totals_match(report: Report) -> bool:
    """Whether every figure on screen equals the rows behind it.

    S34's own check, surfaced here because the acceptance criterion of
    this package is about what the *screen* shows - and a screen that
    can ask the question can refuse to draw an answer it cannot
    justify.
    """
    return report.adds_up()


__all__ = [
    "BASES",
    "CHART",
    "GROUPINGS",
    "HEADERS",
    "OVERLAP_WARNING",
    "TABLE",
    "ReportError",
    "ReportRow",
    "ReportsView",
    "Row",
    "View",
    "chart_data",
    "headers",
    "rows_of",
    "totals_match",
]
