"""How a mark is drawn: the numbers from docs/DESIGN.md section 7.

Every one is derived from a token rather than typed as a pixel count, for
the reason S39 exists: a number written into a screen is invisible to a
theme and to anyone changing the system later. The mark specs are not in
`ui/theme/tokens.py` because that file belongs to S39 and this package may
not edit it (CONTRIBUTING.md); they are derived here, named, and the one
place a chart reads them from.

**Nothing in a chart wears a series colour except a mark.** `ink_pen` and
`secondary_pen` are what every label, tick and axis title uses, so a value
and its name stay readable whatever the series beside them is doing.
"""

from __future__ import annotations

from typing import Final

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor, QPen

from fintrack.ui.theme import tokens
from fintrack.ui.theme.tokens import Color, Mode

LINE_WIDTH: Final = tokens.HAIRLINE * 2
"""2 px lines. Thin enough to read several at once, thick enough to see."""

MARKER_SIZE: Final = tokens.Space.S
"""8 px markers - the floor in section 7, and a usable hit target."""

BAR_RADIUS: Final = tokens.Space.XS
"""4 px rounded ends on a bar, anchored to the baseline. QtCharts draws
square bars, so this is applied by the form that paints its own."""

GAP: Final = tokens.HAIRLINE * 2
"""2 px of the surface between stacked segments and between adjacent bars,
so that two fills never share an edge."""

GRID_WIDTH: Final = tokens.HAIRLINE
AXIS_WIDTH: Final = tokens.HAIRLINE


def qcolor(color: Color) -> QColor:
    return QColor(str(color))


def mark_pen(color: Color) -> QPen:
    """The pen a line or an outline is drawn with."""
    pen = QPen(qcolor(color))
    pen.setWidth(LINE_WIDTH)
    pen.setCosmetic(True)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    return pen


def surface_pen(mode: Mode) -> QPen:
    """The gap between two fills, drawn as a stroke in the surface colour."""
    pen = QPen(qcolor(tokens.palette(mode).surface))
    pen.setWidth(GAP)
    pen.setCosmetic(True)
    return pen


def grid_pen(mode: Mode) -> QPen:
    pen = QPen(qcolor(tokens.palette(mode).hairline))
    pen.setWidth(GRID_WIDTH)
    pen.setCosmetic(True)
    return pen


def axis_pen(mode: Mode) -> QPen:
    pen = QPen(qcolor(tokens.palette(mode).axis))
    pen.setWidth(AXIS_WIDTH)
    pen.setCosmetic(True)
    return pen


def ink_color(mode: Mode) -> QColor:
    return qcolor(tokens.palette(mode).ink)


def secondary_color(mode: Mode) -> QColor:
    """Ticks, axis titles, anything that must recede."""
    return qcolor(tokens.palette(mode).ink_secondary)


def ink_brush(mode: Mode) -> QBrush:
    return QBrush(ink_color(mode))


def fill_brush(color: Color) -> QBrush:
    return QBrush(qcolor(color))


__all__ = [
    "AXIS_WIDTH",
    "BAR_RADIUS",
    "GAP",
    "GRID_WIDTH",
    "LINE_WIDTH",
    "MARKER_SIZE",
    "axis_pen",
    "fill_brush",
    "grid_pen",
    "ink_brush",
    "ink_color",
    "mark_pen",
    "qcolor",
    "secondary_color",
    "surface_pen",
]
