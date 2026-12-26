"""Letting a tall panel scroll instead of being crushed.

**The bug this exists to prevent.** Given a column of widgets that
wants more height than it has been allotted, and no way to scroll, Qt
does not clip the overflow and it does not grow a scrollbar. It
divides the space it has between the children - and it will go below
their own `minimumSizeHint` to do it. The result is not a cut-off
screen, which somebody would recognise as a bug. It is a full screen
of overlapping captions above fields two pixels tall, which looks
like a rendering fault in the theme, or in Qt, or in the graphics
driver. The settings screen looked exactly like that on any display
shorter than about 1250 pixels, which includes the 1366x768 laptop
`docs/DESIGN.md` names as the floor this application supports.

**Why a helper rather than four lines at each call site.** There are
four of them now, and the four lines are not the obvious four. A
`QScrollArea` without `setWidgetResizable(True)` leaves its content at
its size hint and pins it to the top-left, so a screen that fits
perfectly well arrives in a narrow ribbon down the left-hand side
with grey beside it. One without `NoFrame` draws a sunken border that
nothing else in this interface has. One without the horizontal policy
scrolls sideways as well, which no screen here ever wants: the width
is the window's to decide and the content reflows into it.

`tests/ui/test_accessibility.py::test_a_screen_either_fits_or_scrolls`
is the test that holds the rule for every screen at once.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QScrollArea, QWidget

__all__ = ["scrolling"]


def scrolling(content: QWidget, *, name: str, sideways: bool = False) -> QScrollArea:
    """`content`, in a scroll area that looks like no scroll area.

    The area takes ownership of `content`, so the caller hands over a
    widget it has finished building and keeps references to whatever
    is inside it - those go on working, because nothing is reparented
    except the content widget itself.

    `name` is required rather than optional. A `QScrollArea` is a tab
    stop by default, so an unnamed one is a stop a screen reader
    announces as "scroll area" and nothing else - which is why
    `test_every_control_announces_itself` fails the moment one is
    added without a name. The stop is worth keeping: a region that
    scrolls should be reachable from the keyboard on its own, not only
    by tabbing to something inside it and hoping the view follows.

    `sideways` lets the content keep a width the viewport cannot give
    it. Off by default, and deliberately: a panel of rows that scrolls
    horizontally is a panel whose text has stopped wrapping, which is
    nearly always a layout mistake rather than an intention. The one
    place it is an intention is the calendar grid, where seven columns
    each have to be wide enough for a whole amount - an amount may be
    absent, but it may never be partial, and a cut number still looks
    like data.
    """
    area = QScrollArea()
    area.setAccessibleName(name)
    area.setWidget(content)
    # Without this the content keeps its size hint forever and sits in
    # the top-left corner of the viewport rather than filling it.
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setHorizontalScrollBarPolicy(
        Qt.ScrollBarPolicy.ScrollBarAsNeeded if sideways else Qt.ScrollBarPolicy.ScrollBarAlwaysOff
    )
    area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    # The viewport is a plain child widget and would otherwise take the
    # default window colour, which is not the colour of the page it is
    # sitting on.
    area.viewport().setAutoFillBackground(False)
    area.setObjectName("scroller")
    return area
