"""Charts that cannot be drawn wrongly (work package S46).

docs/DESIGN.md section 7 is a list of rules, and a list of rules is only as
good as the thing that applies it. So the rules are the API here rather
than a style guide beside it:

* **One value axis.** Counted after every redraw of every form, including
  the forms nobody has written yet. There is no parameter, no method and no
  public `QChart` to attach a second to.
* **Colour by entity, in fixed order, never cycled.** A `SlotAssignment`
  remembers which entity holds which slot and refuses the ninth, naming
  both ways out - fold into "Other", or show small multiples.
* **Three series where marks sit adjacent.** `ScatterChart` lowers the
  limit rather than trusting a reader to remember it.
* **A table view on every chart**, built by the panel from the same
  `ChartData` the marks are, so it cannot be forgotten by one form.
* **Text never wears a series colour**, which is why labels take their
  brush from the ink tokens in one place.

Every number of pixels comes from `ui/theme/tokens.py` by way of
`marks.py`. Nothing here writes a colour.
"""

from fintrack.ui.charts.base import (
    DIRECT_LABELS_UPTO,
    LEGEND_FROM,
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
    labelled,
    plot_value,
)
from fintrack.ui.charts.flow import Flow, FlowCanvas, FlowDiagram, FlowError, Node, nodes_for
from fintrack.ui.charts.forms import (
    AreaChart,
    BarChart,
    GroupedBarChart,
    LineChart,
    ScatterChart,
    StackedBarChart,
)
from fintrack.ui.charts.palette import (
    MAX_SERIES,
    SCATTER_SERIES_LIMIT,
    PaletteError,
    SlotAssignment,
    for_scatter,
)
from fintrack.ui.charts.table_model import ChartTableModel

__all__ = [
    "DIRECT_LABELS_UPTO",
    "LEGEND_FROM",
    "MAX_SERIES",
    "OTHER_KEY",
    "OTHER_NAME",
    "SCATTER_SERIES_LIMIT",
    "SHOW_CHART",
    "SHOW_TABLE",
    "AreaChart",
    "BarChart",
    "ChartData",
    "ChartDataError",
    "ChartPanel",
    "ChartTableModel",
    "Flow",
    "FlowCanvas",
    "FlowDiagram",
    "FlowError",
    "GroupedBarChart",
    "LineChart",
    "Node",
    "PaletteError",
    "QtChartPanel",
    "ScatterChart",
    "Series",
    "SlotAssignment",
    "StackedBarChart",
    "fold_other",
    "for_scatter",
    "labelled",
    "nodes_for",
    "plot_value",
]
