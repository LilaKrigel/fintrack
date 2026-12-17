"""Where the money went: income to categories to savings.

docs/DESIGN.md section 7 asks for a flow diagram and QtCharts has no such
form, so this one paints itself. That makes two things this module has to
do that the other forms get from Qt.

**The geometry is computed, not only painted.** `node_rects` and `ribbons`
return what will be drawn, so the proportions can be checked as numbers -
which matters because the platform the tests run on cannot always draw at
all, and because "the ribbon is as wide as the amount" is the only claim a
flow diagram makes.

**The columns come from the graph.** A node nobody pays into is a source,
and everything else sits one column to the right of whatever pays it, so
income lands on the left and savings on the right without anybody saying
so. A cycle has no such ordering and is refused rather than drawn in some
arbitrary order.

The panel around it is the ordinary one: the same title, the same table
view, the same colours by entity.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any, Final

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QPainter, QPainterPath, QPaintEvent
from PySide6.QtWidgets import QWidget

from fintrack.core.money import Money
from fintrack.ui.charts import marks
from fintrack.ui.charts.base import ChartPanel
from fintrack.ui.charts.data import ChartData, ChartDataError, Series, plot_value
from fintrack.ui.theme import tokens

NODE_WIDTH: Final = tokens.Space.SM
"""How wide a column's block is. The ribbons carry the quantity; the block
is only something for them to arrive at."""

COLUMN_GAP: Final = tokens.Space.XXL
"""Room between columns for a ribbon to bend in."""

NODE_GAP: Final = tokens.Space.S
"""Between two nodes in the same column."""

RIBBON_OPACITY: Final = 0.45
"""A ribbon is a fill over other fills, so it is translucent - but not so
faint that a thin one disappears."""


class FlowError(ValueError):
    """A flow that cannot be laid out honestly."""


@dataclass(frozen=True, slots=True)
class Flow:
    """One movement: this much, from here to there."""

    source: str
    target: str
    amount: Money

    def __post_init__(self) -> None:
        if self.source == self.target:
            raise FlowError(f"{self.source} cannot flow into itself")
        if not isinstance(self.amount, Money):
            raise FlowError("a flow is an amount of Money")
        if self.amount.is_negative:
            raise FlowError(
                f"{self.source} to {self.target} is negative: a flow runs the other way round "
                "rather than backwards"
            )


@dataclass(frozen=True, slots=True)
class Node:
    """One block: an entity, how much passes through it, and its column."""

    key: str
    name: str
    amount: Money
    column: int


def columns_for(flows: Sequence[Flow]) -> dict[str, int]:
    """How far right each node sits: one past whatever pays into it."""
    names = {flow.source for flow in flows} | {flow.target for flow in flows}
    column = dict.fromkeys(names, 0)
    for _ in range(len(names)):
        moved = False
        for flow in flows:
            wanted = column[flow.source] + 1
            if column[flow.target] < wanted:
                column[flow.target] = wanted
                moved = True
        if not moved:
            return column
    raise FlowError("these flows run in a circle, so there is no left and no right")


def nodes_for(flows: Sequence[Flow], names: dict[str, str] | None = None) -> tuple[Node, ...]:
    """Every node, with the larger of what goes in and what comes out.

    The larger rather than the sum: a category that receives 500 and spends
    nothing is 500 wide, and one that receives 500 and passes 500 on is
    also 500 wide, not 1,000.
    """
    if not flows:
        return ()
    column = columns_for(flows)
    shown = names or {}
    incoming: dict[str, Money] = {}
    outgoing: dict[str, Money] = {}
    for flow in flows:
        outgoing[flow.source] = outgoing.get(flow.source, Money.zero()) + flow.amount
        incoming[flow.target] = incoming.get(flow.target, Money.zero()) + flow.amount
    return tuple(
        Node(
            key=key,
            name=shown.get(key, key),
            amount=max(incoming.get(key, Money.zero()), outgoing.get(key, Money.zero())),
            column=place,
        )
        for key, place in sorted(column.items(), key=lambda pair: (pair[1], pair[0]))
    )


@dataclass(frozen=True, slots=True)
class Ribbon:
    """One flow, as it will be drawn."""

    flow: Flow
    path: QPainterPath
    thickness: float


class FlowCanvas(QWidget):
    """The painted part. Everything it draws, it can also be asked for."""

    def __init__(
        self,
        flows: Sequence[Flow] = (),
        nodes: Sequence[Node] = (),
        *,
        mode: tokens.Mode = tokens.Mode.LIGHT,
        color_of: Any = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._flows = list(flows)
        self._nodes = list(nodes)
        self._mode = mode
        self._color_of = color_of
        self.setMinimumHeight(tokens.ROW_HEIGHT * 4)

    def set_flows(self, flows: Sequence[Flow], nodes: Sequence[Node]) -> None:
        self._flows = list(flows)
        self._nodes = list(nodes)
        self.update()

    def set_mode(self, mode: tokens.Mode) -> None:
        self._mode = mode
        self.update()

    # -- the geometry ------------------------------------------------------

    @property
    def nodes(self) -> tuple[Node, ...]:
        return tuple(self._nodes)

    def node_rects(self) -> dict[str, QRectF]:
        """Where each block goes, in this widget's coordinates.

        Every column is scaled to the same total, so a column that holds
        all of the money is as tall as the one it came from - which is the
        claim the picture makes and has to keep.
        """
        if not self._nodes:
            return {}
        columns = sorted({node.column for node in self._nodes})
        width = max(float(self.width()), 1.0)
        height = max(float(self.height()), 1.0)
        span = (width - NODE_WIDTH) / max(len(columns) - 1, 1) if len(columns) > 1 else 0.0

        biggest = max(
            sum(node.amount.agorot for node in self._nodes if node.column == column)
            for column in columns
        )
        rects: dict[str, QRectF] = {}
        for column in columns:
            here = [node for node in self._nodes if node.column == column]
            gaps = NODE_GAP * max(len(here) - 1, 0)
            usable = max(height - gaps, 1.0)
            top = 0.0
            for node in here:
                share = node.amount.agorot / biggest if biggest else 0.0
                tall = usable * share
                left = column * span if len(columns) > 1 else 0.0
                rects[node.key] = QRectF(left, top, float(NODE_WIDTH), tall)
                top += tall + NODE_GAP
        return rects

    def ribbons(self) -> list[Ribbon]:
        """Each flow as a path, as thick as its share of its source."""
        rects = self.node_rects()
        if not rects:
            return []
        out_used: dict[str, float] = {}
        in_used: dict[str, float] = {}
        totals_out: dict[str, int] = {}
        totals_in: dict[str, int] = {}
        for flow in self._flows:
            totals_out[flow.source] = totals_out.get(flow.source, 0) + flow.amount.agorot
            totals_in[flow.target] = totals_in.get(flow.target, 0) + flow.amount.agorot

        drawn: list[Ribbon] = []
        for flow in self._flows:
            source, target = rects[flow.source], rects[flow.target]
            out_share = flow.amount.agorot / max(totals_out[flow.source], 1)
            in_share = flow.amount.agorot / max(totals_in[flow.target], 1)
            thick_out = source.height() * out_share
            thick_in = target.height() * in_share

            start = source.top() + out_used.get(flow.source, 0.0)
            end = target.top() + in_used.get(flow.target, 0.0)
            out_used[flow.source] = out_used.get(flow.source, 0.0) + thick_out
            in_used[flow.target] = in_used.get(flow.target, 0.0) + thick_in

            left = source.right()
            right = target.left()
            middle = (left + right) / 2
            path = QPainterPath(QPointF(left, start))
            path.cubicTo(QPointF(middle, start), QPointF(middle, end), QPointF(right, end))
            path.lineTo(QPointF(right, end + thick_in))
            path.cubicTo(
                QPointF(middle, end + thick_in),
                QPointF(middle, start + thick_out),
                QPointF(left, start + thick_out),
            )
            path.closeSubpath()
            drawn.append(Ribbon(flow, path, min(thick_out, thick_in)))
        return drawn

    # -- painting ----------------------------------------------------------

    def paintEvent(self, event: QPaintEvent) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        rects = self.node_rects()

        for ribbon in self.ribbons():
            colour = marks.qcolor(self._colour(ribbon.flow.source))
            colour.setAlphaF(RIBBON_OPACITY)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(colour)
            painter.drawPath(ribbon.path)

        painter.setPen(marks.surface_pen(self._mode))
        for node in self._nodes:
            painter.setBrush(marks.qcolor(self._colour(node.key)))
            painter.drawRoundedRect(rects[node.key], marks.BAR_RADIUS, marks.BAR_RADIUS)
        painter.end()

    def _colour(self, key: str) -> tokens.Color:
        if self._color_of is None:
            return tokens.palette(self._mode).axis
        colour: tokens.Color = self._color_of(key)
        return colour


class FlowDiagram(ChartPanel):
    """Income to categories to savings, with the usual panel around it."""

    def __init__(
        self,
        title: str,
        flows: Sequence[Flow],
        *,
        names: dict[str, str] | None = None,
        mode: tokens.Mode = tokens.Mode.LIGHT,
        parent: QWidget | None = None,
    ) -> None:
        self._flows = list(flows)
        self._names = dict(names or {})
        self._nodes = nodes_for(self._flows, self._names)
        super().__init__(title, self._as_chart_data(), mode=mode, parent=parent)

    def _as_chart_data(self) -> ChartData:
        """The same numbers in the shape the panel and its table expect."""
        return ChartData(
            labels=tuple(f"{flow.source} to {flow.target}" for flow in self._flows),
            series=(
                Series(
                    key="flow",
                    name="Amount",
                    values=tuple(flow.amount for flow in self._flows),
                ),
            )
            if self._flows
            else (),
        )

    def set_flows(self, flows: Iterable[Flow]) -> None:
        self._flows = list(flows)
        self._nodes = nodes_for(self._flows, self._names)
        self.set_data(self._as_chart_data())

    @property
    def flows(self) -> tuple[Flow, ...]:
        return tuple(self._flows)

    @property
    def nodes(self) -> tuple[Node, ...]:
        return self._nodes

    def _build_canvas(self) -> QWidget:
        self.flow_canvas = FlowCanvas(color_of=self._node_colour)
        return self.flow_canvas

    def _draw(self) -> None:
        self.flow_canvas.set_mode(self.mode)
        self.flow_canvas.set_flows(self._flows, self._nodes)

    def _node_colour(self, key: str) -> tokens.Color:
        return self.assignment.color_of(key, self.mode)

    def _check(self, data: ChartData) -> None:
        """A flow diagram's entities are its nodes, not its series.

        The panel's own check gives every series a slot, which for this
        form would hand slot 1 - the first colour - to the one synthetic
        series the table is built from, and push income to slot 2. Found by
        a test. So the nodes are what take slots here, and the eight-slot
        limit applies to them: a ninth node is refused with the same
        sentence a ninth category is.
        """
        for node in self._nodes:
            self.assignment.slot_of(node.key)

    def table_headers(self) -> list[str]:
        return ["From", "To", "Amount"]

    def table_rows(self) -> list[list[str]]:
        return [
            [
                self._names.get(flow.source, flow.source),
                self._names.get(flow.target, flow.target),
                flow.amount.format(currency=self.data.currency),
            ]
            for flow in self._flows
        ]

    def table_sort_keys(self) -> list[list[Any]]:
        return [[flow.source, flow.target, flow.amount.agorot] for flow in self._flows]

    def tooltip_for(self, series_index: int, point_index: int) -> str:
        flow = self._flows[point_index]
        amount = flow.amount.format(currency=self.data.currency)
        source = self._names.get(flow.source, flow.source)
        target = self._names.get(flow.target, flow.target)
        return f"{source} to {target} - {amount}"


def scaled(amount: Money, height: float, whole: Money) -> float:
    """What part of the frame an amount takes up. Exact until the last step."""
    if whole.is_zero:
        raise ChartDataError("nothing flows, so nothing has a share of it")
    return height * plot_value(amount) / plot_value(whole)


__all__ = [
    "COLUMN_GAP",
    "NODE_GAP",
    "NODE_WIDTH",
    "RIBBON_OPACITY",
    "Flow",
    "FlowCanvas",
    "FlowDiagram",
    "FlowError",
    "Node",
    "Ribbon",
    "columns_for",
    "nodes_for",
    "scaled",
]
