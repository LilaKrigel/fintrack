"""Every colour, size and weight the interface is allowed to use.

This file is the only place in `fintrack/ui` where a colour or a pixel value
may be written down, and `tests/ui/test_theme.py` enforces it. The reason is
not neatness. A hex code typed into a screen is invisible to a theme switch,
so the first dark-mode bug is a white card on a black page that nobody can
find; and a `padding: 7px` typed into one widget is how an interface stops
looking like one thing.

Everything here comes from docs/DESIGN.md sections 6 and 7. Where this file
disagrees with that document, the document is right and this file is a bug.

**Dark mode is a selected set of values, not an inversion.** Both palettes are
written out in full, and the series colours in particular were validated
against the surfaces they sit on - the light eight against `#ffffff`, the dark
eight against `#191919`. Inverting or lightening one to get the other would
quietly break that.

Nothing here imports Qt. These are values; turning them into a stylesheet is
`qss.py`, and applying one to a running application is `__init__.py`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import IntEnum, StrEnum
from typing import Final, NewType

Color = NewType("Color", str)
"""A `#rrggbb` string. A distinct type so that a function taking a colour
cannot be handed a font family by mistake."""

_HEX = re.compile(r"^#[0-9a-f]{6}$")


class TokenError(ValueError):
    """A value that is not a token this design system can use."""


def parse_color(text: str) -> Color:
    """Read a colour, lowercased, or refuse it.

    Six digits and a hash, always. Three-digit shorthand and named colours are
    refused rather than normalised: a palette that accepts two spellings of
    the same colour ends up holding both.
    """
    cleaned = text.strip().lower()
    if not _HEX.match(cleaned):
        raise TokenError(f"{text!r} is not a #rrggbb colour")
    return Color(cleaned)


# ---------------------------------------------------------------------------
# Space, shape and motion
# ---------------------------------------------------------------------------


class Space(IntEnum):
    """The spacing scale. Nothing in between, which is the whole point.

    Seven values are enough for any layout, and a gap of 7 or 14 somewhere is
    what makes an interface look assembled rather than designed.
    """

    XS = 4
    S = 8
    SM = 12
    M = 16
    L = 24
    XL = 32
    XXL = 48


class Radius(IntEnum):
    CONTROL = 6
    CARD = 10
    CHIP = 999
    """Larger than any chip will ever be tall, which is how a stylesheet asks
    for a capsule without knowing the height."""


HAIRLINE: Final = 1
"""Every border in the application. There is no second border width."""

FOCUS_RING: Final = 2
"""docs/DESIGN.md section 10: focus is always visible, and the ring has to
clear contrast on both surfaces, so it is drawn in the accent colour."""

CHECK_SIZE: Final = 16

# No `QComboBox::drop-down` or `::down-arrow` rule anywhere in `qss.py`,
# and that is deliberate. Qt stops drawing a combo box's own arrow the
# moment either sub-control is styled, and this package has no icon set
# to put one back with - a stylesheet is generated text and an image
# would have to be a compiled resource. The border-triangle trick that
# works in a browser does not work here: Qt draws the sub-control's box,
# so `width: 0` with three borders renders a small grey square.
#
# The rule that used to be here set `border: none` on the drop-down, and
# the result was that every dropdown in the application looked exactly
# like a read-only text box. Nobody noticed until somebody tried to use
# the import wizard and could not tell that "Which account?" was a
# question they were allowed to answer. `test_theme.py` guards it.
#
# A spin box has the same problem and takes the opposite fix, which is
# worth saying here because the two rules look contradictory in
# `qss.py`. A combo box keeps its arrow as long as nothing styles the
# sub-control, so the answer there is to write no rule. A spin box
# loses its arrows to the `border` on the *field* - bisected: a rule
# with `background-color` and `color` keeps them, adding `border`
# removes them - and no rule about the sub-control can bring them
# back without an image. So the buttons are given `width: 0` instead
# of being left as the two bare vertical strokes they render as
# otherwise. A `QDateEdit` is unaffected and keeps its chevron, which
# is why no rule mentions one.
TOAST_SECONDS: Final = 8
"""Long enough to read an undo offer and reach for it."""


@dataclass(frozen=True, slots=True)
class Shadow:
    """The one elevation in the design system, for dialogs and popovers only.

    Not expressible in Qt stylesheets - `box-shadow` is not part of the subset
    Qt implements, and emitting it would produce a parse warning and no
    shadow. A widget applies this with `QGraphicsDropShadowEffect`.
    """

    blur: int
    offset_y: int
    color: Color
    opacity: int
    """Percent. Applied to `color` by whoever builds the effect."""


ELEVATION: Final = Shadow(blur=24, offset_y=4, color=Color("#000000"), opacity=18)


# ---------------------------------------------------------------------------
# Type
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TextStyle:
    """One row of the type scale.

    Sizes are pixels, not points. Points would make the scale depend on the
    screen's reported DPI, and a dense table is the first thing to break
    when that number is wrong.

    `tabular` asks for tabular figures, where every digit is the same width.
    A column of amounts that is not tabular does not line up on the decimal
    point, and a column of amounts that does not line up cannot be scanned.
    """

    size_px: int
    weight: int
    tabular: bool = False


class Text:
    """The type scale from docs/DESIGN.md section 6. One family, no display
    face; the roles differ by size and weight only."""

    DISPLAY: Final = TextStyle(28, 600)
    """The one hero number on a screen. Proportional figures deliberately:
    a standalone number is read, not compared down a column."""

    H1: Final = TextStyle(20, 600)
    H2: Final = TextStyle(16, 600)
    BODY: Final = TextStyle(14, 400)
    LABEL: Final = TextStyle(13, 500)
    CAPTION: Final = TextStyle(12, 400)

    MONEY: Final = TextStyle(14, 400, tabular=True)
    """Body size, but for a column that has to align: amounts in tables, axis
    ticks, anything read vertically."""

    MONEY_LABEL: Final = TextStyle(13, 500, tabular=True)


NORMAL_SCALE: Final = 1.0
MIN_SCALE: Final = 0.875
MAX_SCALE: Final = 1.75
"""How far the type scale may be stretched.

Up to 1.75 rather than further because the window has a minimum size
(`MIN_WINDOW_WIDTH`) and past that point a table row stops fitting its
own figures - which is a worse outcome for somebody who needs large text
than a scale that stops.
"""

SCALES: Final[tuple[tuple[float, str], ...]] = (
    (0.875, "Small"),
    (1.0, "Normal"),
    (1.25, "Large"),
    (1.5, "Larger"),
    (1.75, "Largest"),
)
"""The steps a person is offered. Multiples rather than point sizes: a
person choosing "larger" is not choosing 17px, and offering them a number
invites them to pick one the scale was never checked at."""


def check_scale(factor: float) -> float:
    """A scale factor, or an explanation of why it is not one."""
    if not MIN_SCALE <= factor <= MAX_SCALE:
        raise TokenError(f"a font scale is between {MIN_SCALE} and {MAX_SCALE}, got {factor}")
    return factor


def scaled(style: TextStyle, factor: float = NORMAL_SCALE) -> TextStyle:
    """One row of the type scale at a chosen size.

    Weight and tabular figures are untouched: making large text bolder
    as well would change the hierarchy at the same moment somebody is
    trying to read it, and a column of amounts has to stay aligned at
    every size.

    docs/DESIGN.md section 10 asks for the size to propagate *through
    the scale* rather than to scale one widget, which is what this
    enables - every size the stylesheet emits goes through here, so
    there is no path by which one label is left behind at 14px.
    """
    return TextStyle(
        size_px=max(1, round(style.size_px * check_scale(factor))),
        weight=style.weight,
        tabular=style.tabular,
    )


# ---------------------------------------------------------------------------
# Contrast
# ---------------------------------------------------------------------------

MIN_NON_TEXT_CONTRAST: Final = 3.0
"""WCAG 2.2 success criterion 1.4.11, which is the one the focus ring has
to meet. Text has a higher bar; a ring, a border and an icon have this one."""

MIN_TEXT_CONTRAST: Final = 4.5
"""Criterion 1.4.3 for body text."""


def _channel(value: int) -> float:
    fraction = value / 255
    return fraction / 12.92 if fraction <= 0.04045 else ((fraction + 0.055) / 1.055) ** 2.4


def luminance(color: Color) -> float:
    """Relative luminance, as WCAG defines it.

    Written out rather than taken from a library because it is nine
    lines and the alternative is a dependency in a project whose whole
    claim is that it has almost none.
    """
    if not _HEX.match(color):
        raise TokenError(f"{color!r} is not a #rrggbb colour")
    red, green, blue = (int(color[index : index + 2], 16) for index in (1, 3, 5))
    return 0.2126 * _channel(red) + 0.7152 * _channel(green) + 0.0722 * _channel(blue)


def contrast(first: Color, second: Color) -> float:
    """The contrast ratio between two colours, from 1 to 21.

    Symmetric, so a caller does not have to know which is the
    background - getting that the wrong way round is the usual way a
    hand-rolled contrast check reports a number nobody can reproduce.
    """
    lighter, darker = sorted((luminance(first), luminance(second)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


FONT_STACKS: Final = {
    "win32": ("Tahoma", "Segoe UI", "Arial"),  # see CURRENCY_LEGIBLE
    "darwin": ("SF Pro Text", "Helvetica Neue", "Arial Hebrew", "Arial"),
    "linux": ("Noto Sans", "Noto Sans Hebrew", "DejaVu Sans", "Liberation Sans"),
}
"""Preferred families per platform, best first.

Every list is chosen so that something in it draws Hebrew: Segoe UI, Arial and
Tahoma all cover it on Windows, and the Linux list names the Noto and DejaVu
families that Hebrew-capable distributions ship. Qt falls through the list
glyph by glyph, so a family that covers Latin but not Hebrew does not have to
be excluded - it just has to be followed by one that does.
"""

SHEKEL: Final = "\u20aa"
"""The currency sign this application prints beside nearly every number."""

CURRENCY_LEGIBLE: Final = 0.9
"""How wide a family's shekel has to be, as a fraction of a digit.

**Windows leads with Tahoma rather than Segoe UI, and this is why.**
Segoe UI is the modern system face and was the obvious first choice, but
it draws U+20AA at about half the width of a digit - a condensed glyph
that at 12 to 14 pixels, which is every size this interface sets text
at, fills in and renders as a solid block. Every amount on nine screens
read as a box followed by a number, and in an Israeli-first finance
application that looks like a missing font rather than a currency.

Qt's per-glyph fallback does not help. A family is passed over only when
it cannot draw a character at all, and Segoe UI can draw this one - it
just draws it badly, which no mechanism detects.

Tahoma leads instead: it draws a full-width shekel, its Hebrew is the
best of the three, and it was already in this list as the Hebrew
fallback. Segoe UI stays behind it for anything Tahoma lacks. The
threshold is a shade under 1.0 so that a family whose shekel merely sits
a little tighter than its digits is not failed for it.
"""

GENERIC_FALLBACK: Final = "sans-serif"
"""Last in every stack. Whatever the platform thinks a sans-serif is will at
least render something."""


# ---------------------------------------------------------------------------
# Colour
# ---------------------------------------------------------------------------


class Mode(StrEnum):
    LIGHT = "light"
    DARK = "dark"

    @property
    def other(self) -> Mode:
        return Mode.DARK if self is Mode.LIGHT else Mode.LIGHT


@dataclass(frozen=True, slots=True)
class Palette:
    """The surfaces and inks of one theme, from docs/DESIGN.md section 6."""

    page: Color
    """The plane everything sits on."""

    surface: Color
    """Cards, tables, charts - anything raised off the page."""

    ink: Color
    ink_secondary: Color
    hairline: Color
    axis: Color
    """Chart baselines and axis lines: heavier than a hairline, lighter than
    secondary ink, so the data stays the loudest thing in the frame."""

    accent: Color
    """Selection, focus and the primary action. The same hue as series slot 1,
    because an accent that fought the first series would be worse."""

    series: tuple[Color, ...]
    """The eight categorical slots, in fixed order."""

    def __post_init__(self) -> None:
        if len(self.series) != MAX_SERIES:
            raise TokenError(f"a palette has {MAX_SERIES} series slots, got {len(self.series)}")


@dataclass(frozen=True, slots=True)
class StatusColors:
    """Reserved. Never used as a series colour, and never used alone.

    On the light surface `warning` and `serious` sit below 3:1 contrast by
    design, so anything wearing one ships with an icon and a text label as
    well (docs/DESIGN.md section 6). A user who cannot tell the red from the
    green still has to be able to read their finances.
    """

    good: Color
    warning: Color
    serious: Color
    critical: Color


MAX_SERIES: Final = 8
"""Eight categorical slots, and there is no ninth. A ninth category folds into
"Other" or the chart becomes small multiples - generating a colour would put
two indistinguishable series side by side."""

SCATTER_SERIES_LIMIT: Final = 3
"""Forms where any two series can sit adjacent are capped at slots 1-3. Beyond
three the palette cannot clear the all-pairs separation floor, so those forms
facet instead (docs/DESIGN.md section 7)."""

STATUS: Final = StatusColors(
    good=Color("#0aac23"),
    warning=Color("#fbb315"),
    serious=Color("#f18a59"),
    critical=Color("#dc3c3d"),
)
"""One set for both themes, as specified. `good` is also the dark theme's
series green; that overlap is in the source design and is not an accident."""

LIGHT: Final = Palette(
    page=Color("#f9f9f9"),
    surface=Color("#ffffff"),
    ink=Color("#191919"),
    ink_secondary=Color("#666666"),
    hairline=Color("#e7e7e7"),
    axis=Color("#c2c2c2"),
    accent=Color("#257de0"),
    series=(
        Color("#257de0"),  # blue
        Color("#f47230"),  # orange
        Color("#00b894"),  # aqua
        Color("#f2a600"),  # yellow
        Color("#ee7fac"),  # magenta
        Color("#008a17"),  # green
        Color("#6a4ce2"),  # violet
        Color("#ec4647"),  # red
    ),
)

DARK: Final = Palette(
    page=Color("#0b0b0b"),
    surface=Color("#191919"),
    ink=Color("#efefef"),
    ink_secondary=Color("#9c9c9c"),
    hairline=Color("#303030"),
    axis=Color("#474747"),
    accent=Color("#338ced"),
    series=(
        Color("#338ced"),
        Color("#e76624"),
        Color("#00a888"),
        Color("#d28e05"),
        Color("#e24d8b"),
        Color("#0aac23"),
        Color("#9887ef"),
        Color("#eb6263"),
    ),
)

PALETTES: Final = {Mode.LIGHT: LIGHT, Mode.DARK: DARK}


def palette(mode: Mode) -> Palette:
    return PALETTES[mode]


def series_color(mode: Mode, slot: int) -> Color:
    """The colour of one categorical series, counting from 1.

    Raises past the eighth rather than wrapping around. Wrapping is the bug
    this guard exists for: slot 9 would come back as slot 1's blue, and a
    chart would show two different categories in the same colour with nothing
    to say which was which.
    """
    if not 1 <= slot <= MAX_SERIES:
        raise TokenError(
            f"series slot {slot} does not exist: there are {MAX_SERIES}, and a ninth category "
            f"folds into Other or the chart becomes small multiples"
        )
    return palette(mode).series[slot - 1]


# ---------------------------------------------------------------------------
# Layout
# ---------------------------------------------------------------------------


SIDEBAR_WIDTH: Final = 220
SIDEBAR_COLLAPSED_WIDTH: Final = 64
DETAIL_PANE_WIDTH: Final = 360

MIN_WINDOW_WIDTH: Final = 1100
MIN_WINDOW_HEIGHT: Final = 700

DEFAULT_WINDOW_WIDTH: Final = 1440
DEFAULT_WINDOW_HEIGHT: Final = 900
"""How big the window opens when nothing has been remembered yet.

Not the minimum, which is what it used to be. The minimum is *also* the
width at which the sidebar collapses to glyphs, so opening there meant
every first run showed nine unlabelled marks and nothing else: the one
state the design calls a fallback was the only one anybody had seen. A
default has to be a size the application looks right at, and the floor is
by definition not that size.

Clamped to the screen that is actually attached before it is used, so a
1366x768 laptop gets its own screen rather than a window hanging off it.
"""

DETAIL_OVERLAY_BELOW: Final = 1300
"""Narrower than this and the detail pane floats over the content instead of
taking a column from it."""

SIDEBAR_COLLAPSE_BELOW: Final = 1100
"""Narrower than this and the sidebar shows icons only. Equal to the minimum
window width, so the collapsed state is the floor rather than a state nobody
can reach."""

CONTROL_WIDTH: Final = 280
"""How wide a settings control is allowed to be.

A form control takes the width it is given, and a card on a wide window
gives it all of it - so Settings was a column of thousand-pixel boxes,
one of them a dropdown whose entire content was the word "Light". It
reads as a page that has not been laid out. The length of a control is
also a hint about what belongs in it, and a box the width of the window
says "write an essay" where the answer is one of three words.

Narrow enough that a label and its control group together by proximity,
wide enough for a date and for the longest option in any of the boxes.
"""

CONTROL_WIDTH_WIDE: Final = 520
"""For the controls that really do hold something long: a folder to back
up into, a passphrase. Still bounded, so the form keeps an edge."""

TEXT_MEASURE: Final = 680
"""How wide a paragraph is allowed to get.

A wrapped label takes the width it is given, and a card on a wide
window gives it all of it - so the note under the backup buttons ran
the full thousand pixels as a single line, which the eye has to track
back across to find the start of the next one. Typography has had an
answer to this for five hundred years and it is about this many
pixels: sixty to eighty characters at body size.
"""

ROW_HEIGHT: Final = 32
"""One table row. Dense enough to show a working month on one screen."""

HEADER_HEIGHT: Final = 36
STATUS_BAR_HEIGHT: Final = 28
