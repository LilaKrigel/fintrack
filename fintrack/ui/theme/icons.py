"""The navigation icons, drawn rather than installed.

Nine marks for nine screens. They are drawn with `QPainter` on a 24-unit
grid instead of loaded from an icon font or a set of SVG files, and that is
a decision worth defending rather than an expedient.

**Why not a character.** The sidebar used single Unicode shapes - `■`, `≡`,
`◐` - and on Windows seven of the nine came out of Segoe UI as faint grey
outlines while `⚠` and `⚙` were substituted from Segoe UI Emoji and arrived
in full colour at a different size. One list, two typefaces, two colour
models, and no way to fix it from this side: font fallback is the system's
decision and a variation selector does not override it when the primary
family has no glyph at all.

**Why not SVG files.** They would have to be found at runtime, which means
either a path that works in the source tree and not in the PyInstaller
build, or a resource system. Paths in code are the one form that cannot go
missing, and the whole set is small enough to read in one sitting.

**Why they follow the palette.** A pixmap is painted with a colour and keeps
it, so an icon drawn once in the light theme's ink stays that colour in the
dark one. Each icon is therefore built twice - the current ink for the
normal state, the accent for the screen you are on - and rebuilt when the
application palette changes. `Qt` picks between the two itself: a checkable
button draws `QIcon.State.On` when it is checked.

The grid is 24 units because every coordinate below then lands on a whole
number, and the stroke is 1.8 units because 2 looks heavy beside 13 px text
and 1.5 disappears at 100% scaling.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Final

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap

GRID: Final = 24.0
"""The coordinate space every drawing below is written in."""

STROKE: Final = 2.0
"""Two units of twenty-four. At the size below that is 1.7 device pixels,
which antialiases to a solid line; 1.8 was 1.5 and came out grey."""

ICON_SIZE: Final = 20
"""How large a navigation icon is drawn, in logical pixels. Larger than the
18 px it started at because a 24-unit drawing shrunk to 18 loses its
interior detail - the gap in the dial, the band on the card - to rounding."""


class IconError(KeyError):
    """No drawing is registered under that name."""


# ---------------------------------------------------------------------------
# The drawings
# ---------------------------------------------------------------------------


def _overview(painter: QPainter) -> None:
    """Four tiles: a dashboard, seen from above."""
    for x, y, w, h in ((3, 3, 8, 10), (13, 3, 8, 6), (3, 15, 8, 6), (13, 11, 8, 10)):
        painter.drawRoundedRect(QRectF(x, y, w, h), 1.5, 1.5)


def _transactions(painter: QPainter) -> None:
    """Three ruled rows, each with its date in the margin: a ledger."""
    for y in (6.5, 12.0, 17.5):
        painter.drawLine(QPointF(3, y), QPointF(5, y))
        painter.drawLine(QPointF(8, y), QPointF(21, y))


def _budget(painter: QPainter) -> None:
    """A dial with most of it spent."""
    painter.drawEllipse(QRectF(4, 4, 16, 16))
    heavy = QPen(painter.pen())
    heavy.setWidthF(STROKE * 2.2)
    painter.save()
    painter.setPen(heavy)
    # Qt counts sixteenths of a degree, anticlockwise from three o'clock.
    painter.drawArc(QRectF(4, 4, 16, 16), 90 * 16, -235 * 16)
    painter.restore()


def _calendar(painter: QPainter) -> None:
    """A month block with its two hangers and a ruled head."""
    painter.drawRoundedRect(QRectF(3, 5, 18, 16), 2, 2)
    painter.drawLine(QPointF(3, 10), QPointF(21, 10))
    painter.drawLine(QPointF(8, 2.5), QPointF(8, 6.5))
    painter.drawLine(QPointF(16, 2.5), QPointF(16, 6.5))


def _reports(painter: QPainter) -> None:
    """Three bars on a baseline."""
    painter.drawLine(QPointF(3, 20.5), QPointF(21, 20.5))
    for x, top in ((6, 12), (11.5, 7), (17, 14)):
        painter.drawLine(QPointF(x, top), QPointF(x, 20.5))


def _accounts(painter: QPainter) -> None:
    """A card, with the band a card has."""
    painter.drawRoundedRect(QRectF(2.5, 5.5, 19, 13), 2, 2)
    painter.drawLine(QPointF(2.5, 10), QPointF(21.5, 10))
    painter.drawLine(QPointF(6, 14.5), QPointF(11, 14.5))


def _net_worth(painter: QPainter) -> None:
    """A line going up, with the head that says which way."""
    path = QPainterPath(QPointF(3, 17.5))
    for point in (QPointF(9, 11.5), QPointF(13, 15), QPointF(20.5, 5.5)):
        path.lineTo(point)
    painter.drawPath(path)
    painter.drawLine(QPointF(20.5, 5.5), QPointF(14.5, 5.5))
    painter.drawLine(QPointF(20.5, 5.5), QPointF(20.5, 11.5))


def _alerts(painter: QPainter) -> None:
    """A warning triangle, drawn rather than borrowed from an emoji font.

    Narrower than the full 2-to-22 the other drawings use: a mitred corner
    puts ink half a stroke outside the path, and at the base of a triangle
    that is further still, so a triangle drawn to the same bounds as a
    rectangle reaches the edge of the canvas when the rectangle does not.
    """
    path = QPainterPath(QPointF(12, 3.5))
    path.lineTo(QPointF(20.5, 20))
    path.lineTo(QPointF(3.5, 20))
    path.closeSubpath()
    painter.drawPath(path)
    painter.drawLine(QPointF(12, 9), QPointF(12, 14))
    painter.drawLine(QPointF(12, 17.3), QPointF(12, 17.4))


def _settings(painter: QPainter) -> None:
    """Three sliders.

    Sliders rather than a cogwheel: a cog needs eight teeth to read as one,
    and eight teeth on an 18 px grid is a smudge. Sliders say "the things
    you can change" at any size.
    """
    knobs = ((16.0, 6.0), (8.0, 12.0), (17.0, 18.0))
    for x, y in knobs:
        painter.drawLine(QPointF(3, y), QPointF(x - 3, y))
        painter.drawLine(QPointF(x + 3, y), QPointF(21, y))
        painter.drawEllipse(QPointF(x, y), 2.4, 2.4)


DRAWINGS: Final[dict[str, Callable[[QPainter], None]]] = {
    "Overview": _overview,
    "Transactions": _transactions,
    "Budget": _budget,
    "Calendar": _calendar,
    "Reports": _reports,
    "Accounts": _accounts,
    "Net worth": _net_worth,
    "Alerts": _alerts,
    "Settings": _settings,
}
"""Keyed by `Screen`'s value, which is the English name of the screen.

By name rather than by the enum, so that `ui/theme` does not have to import
`ui/shell` to draw a picture. The sidebar asks for the icon it wants and a
test checks that every screen can be served.
"""


# ---------------------------------------------------------------------------
# Turning one into something Qt can draw
# ---------------------------------------------------------------------------


def pixmap(name: str, colour: str, *, size: int = ICON_SIZE, ratio: float = 1.0) -> QPixmap:
    """One icon, in one colour, at one size.

    `ratio` is the display's device pixel ratio. Painting at `size` and
    letting Qt scale up is how an icon ends up soft on a 125% display, which
    is the common case on Windows and the one this project is built for.
    """
    try:
        draw = DRAWINGS[name]
    except KeyError:
        raise IconError(f"no icon is drawn for {name!r}") from None

    canvas = QPixmap(round(size * ratio), round(size * ratio))
    canvas.setDevicePixelRatio(ratio)
    canvas.fill(QColor(0, 0, 0, 0))

    painter = QPainter(canvas)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        # `size`, not `size * ratio`. A painter on a pixmap that carries a
        # device pixel ratio already works in logical units and multiplies
        # by the ratio itself, so scaling by it here scaled twice: at 125%
        # the 24-unit grid landed on a 20-unit canvas and every drawing
        # lost its right-hand quarter. It looked like a design choice.
        painter.scale(size / GRID, size / GRID)
        pen = QPen(QColor(colour))
        pen.setWidthF(STROKE)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        draw(painter)
    finally:
        painter.end()
    return canvas


def screen_icon(
    name: str, *, ink: str, accent: str, size: int = ICON_SIZE, ratio: float = 1.0
) -> QIcon:
    """The icon for one screen, in both the colours it is ever drawn in.

    `Off` is the ink, `On` is the accent, and Qt chooses between them by the
    button's checked state. Doing it this way rather than repainting on
    every toggle means the marked screen's icon changes colour with its
    label, in one step, with nothing to keep in sync.
    """
    icon = QIcon()
    icon.addPixmap(pixmap(name, ink, size=size, ratio=ratio), QIcon.Mode.Normal, QIcon.State.Off)
    icon.addPixmap(pixmap(name, accent, size=size, ratio=ratio), QIcon.Mode.Normal, QIcon.State.On)
    return icon


__all__ = ["DRAWINGS", "GRID", "ICON_SIZE", "STROKE", "IconError", "pixmap", "screen_icon"]
