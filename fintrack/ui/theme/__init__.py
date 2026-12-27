"""Applying the design system to a running application.

Three jobs, and they are the only places `ui/theme` touches Qt:

* **Fonts**, including a Hebrew-capable fallback. Half of this application's
  text is Hebrew, so a font stack that renders Latin beautifully and Hebrew as
  empty boxes is not a cosmetic problem.
* **The palette**, set on `QApplication` as well as in the stylesheet, because
  a stylesheet does not reach everything Qt draws.
* **The switch**, which replaces the stylesheet whole rather than adding to
  it, and tells anything that paints itself that the colours have moved.

The decision worth naming: the family is set on the application font and not
in the stylesheet. Hebrew fallback is a *list* - Qt walks it glyph by glyph
and takes the first family that can draw each character - and
`QFont.setFamilies` takes a list where a stylesheet declaration does not
reliably.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Collection
from dataclasses import dataclass

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPalette
from PySide6.QtWidgets import QApplication, QWidget

from fintrack.ui.theme import icons, qss, tokens
from fintrack.ui.theme.tokens import Mode, Palette, TextStyle

__all__ = [
    "FontChoice",
    "ThemeManager",
    "choose_fonts",
    "icons",
    "load_fonts",
    "qfont",
    "qpalette",
    "qss",
    "tokens",
    "unpainted",
]


@dataclass(frozen=True, slots=True)
class FontChoice:
    """The family list to hand Qt, and what is known about it."""

    families: tuple[str, ...]

    covers_hebrew: bool
    """A family in this list was confirmed to draw Hebrew."""

    verified: bool = True
    """False when the font database listed nothing at all, so neither the
    families nor their Hebrew coverage could be checked.

    Worth keeping apart from `covers_hebrew`: a machine with no Hebrew font is
    something to tell the user about, and a font database that did not answer
    is not. Treating the second as the first would put a warning in front of
    every user whose platform enumerates fonts lazily.
    """

    @property
    def primary(self) -> str:
        return self.families[0]


def choose_fonts(
    available: Collection[str],
    *,
    covers_hebrew: Callable[[str], bool],
    platform: str = sys.platform,
) -> FontChoice:
    """Build the font stack for this machine, Hebrew included.

    The per-platform preference list is tried first, keeping only families
    that are actually installed. If none of the survivors can draw Hebrew,
    one that can is appended - chosen by name so the result is the same on
    two runs of the same machine, because a font that changes between runs
    makes every comparison of two screenshots useless.

    **An empty font database is not a machine with no fonts.** Qt's offscreen
    platform plugin on Windows enumerates nothing whatsoever - zero families,
    and no family name resolves - so filtering the preferred stack against it
    would throw away Segoe UI and leave the application asking for a generic
    sans and nothing else. When the database answers with nothing, the whole
    platform stack is handed to Qt unfiltered: naming a family that turns out
    not to exist costs nothing, because Qt falls through to the next one.

    Takes the available families and the Hebrew test as arguments so the
    choosing can be tested without a font database, including the cases a
    real machine will not reproduce on demand: no preferred family installed,
    and no Hebrew-capable family at all.
    """
    installed = set(available)
    stack = tokens.FONT_STACKS.get(platform, tokens.FONT_STACKS["linux"])
    if not installed:
        return FontChoice(
            families=(*stack, tokens.GENERIC_FALLBACK),
            covers_hebrew=False,
            verified=False,
        )

    chosen = [family for family in stack if family in installed]

    hebrew_ready = any(covers_hebrew(family) for family in chosen)
    if not hebrew_ready:
        rescue = sorted(family for family in installed if covers_hebrew(family))
        if rescue:
            chosen.append(rescue[0])
            hebrew_ready = True

    chosen.append(tokens.GENERIC_FALLBACK)
    return FontChoice(families=tuple(chosen), covers_hebrew=hebrew_ready)


def _hebrew_capable(family: str) -> bool:
    return QFontDatabase.WritingSystem.Hebrew in QFontDatabase.writingSystems(family)


def qfont(style: TextStyle, families: tuple[str, ...]) -> QFont:
    """One row of the type scale as a `QFont`.

    `tabular` turns on the OpenType `tnum` feature, which makes every digit
    the same width. Without it a column of amounts does not line up on the
    decimal point and cannot be read down.
    """
    font = QFont()
    font.setFamilies(list(families))
    font.setPixelSize(style.size_px)
    font.setWeight(QFont.Weight(style.weight))
    if style.tabular:
        font.setFeature(QFont.Tag("tnum"), 1)
    return font


def unpainted(widget: QWidget) -> QWidget:
    """A container that groups other widgets and draws nothing itself.

    **A plain `QWidget` inside a styled one is not transparent.** Once a
    stylesheet is on the application, Qt gives a widget with no rule of
    its own the system background - so a bare `QWidget` used to hold a
    caption above a control was drawn as a grey band running the full
    width of the white card it sat in. Settings was four cards of those
    bands, and the same shape turned up wherever a screen grouped two
    widgets without wrapping them in a card.

    `WA_NoSystemBackground` is the fix rather than a stylesheet rule: a
    rule broad enough to catch every such container would also catch the
    combo boxes and fields inside them, and those have backgrounds they
    need. Returns the widget, so it can be wrapped at the point it is
    built.
    """
    widget.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
    return widget


def qpalette(palette: Palette) -> QPalette:
    """The theme as a `QPalette`, for everything the stylesheet does not reach.

    Qt draws some things - a native dialog, text selection inside a widget
    that has no rule of its own - from the palette rather than the stylesheet.
    Setting only the stylesheet leaves those in the previous theme's colours,
    which is exactly the half-switched interface the tests here exist to
    catch.
    """
    result = QPalette()
    role = QPalette.ColorRole
    for color_role, value in (
        (role.Window, palette.page),
        (role.WindowText, palette.ink),
        (role.Base, palette.surface),
        (role.AlternateBase, palette.page),
        (role.Text, palette.ink),
        (role.PlaceholderText, palette.ink_secondary),
        (role.Button, palette.surface),
        (role.ButtonText, palette.ink),
        (role.ToolTipBase, palette.surface),
        (role.ToolTipText, palette.ink),
        (role.Highlight, palette.accent),
        (role.HighlightedText, palette.surface),
        (role.Link, palette.accent),
    ):
        result.setColor(color_role, QColor(value))

    disabled = QPalette.ColorGroup.Disabled
    for color_role in (role.Text, role.ButtonText, role.WindowText):
        result.setColor(disabled, color_role, QColor(palette.ink_secondary))
    return result


def load_fonts(app: QApplication) -> FontChoice:
    """Pick the font stack for this machine and set it on the application."""
    choice = choose_fonts(QFontDatabase.families(), covers_hebrew=_hebrew_capable)
    app.setFont(qfont(tokens.Text.BODY, choice.families))
    return choice


class ThemeManager(QObject):
    """Holds the current theme and puts it on the application.

    `changed` exists for the things a stylesheet cannot repaint: a chart
    painting its own series colours, a widget that cached a brush. Everything
    styled by QSS is repainted by Qt when the stylesheet is replaced.
    """

    changed = Signal(str)

    def __init__(
        self,
        app: QApplication,
        mode: Mode = Mode.LIGHT,
        *,
        scale: float = tokens.NORMAL_SCALE,
    ) -> None:
        super().__init__(app)
        self._app = app
        self._mode = mode
        # `apply` validates and stores the scale; setting it here as
        # well was a line that could only agree with it.
        self._scale = tokens.NORMAL_SCALE
        self._fonts = load_fonts(app)
        self.apply(mode, scale=scale)

    @property
    def mode(self) -> Mode:
        return self._mode

    @property
    def scale(self) -> float:
        """How large the type is, as a multiple of the designed scale."""
        return self._scale

    @property
    def fonts(self) -> FontChoice:
        return self._fonts

    @property
    def palette(self) -> Palette:
        return tokens.palette(self._mode)

    def apply(self, mode: Mode, *, scale: float | None = None) -> None:
        """Replace the stylesheet, not add to it.

        The whole sheet is rebuilt from the new theme's tokens and set in one
        call, so nothing of the theme before it can survive the switch.
        Appending would leave the old rules in place, losing to the new ones
        only where the selectors happen to match exactly - which is how an
        interface ends up half in one theme and half in the other.
        """
        self._mode = mode
        if scale is not None:
            self._scale = tokens.check_scale(scale)
        self._app.setPalette(qpalette(tokens.palette(mode)))
        self._app.setStyleSheet(qss.stylesheet(mode, self._scale))
        self.changed.emit(str(mode))

    def set_scale(self, scale: float) -> float:
        """Resize the type without changing the theme.

        Through `apply` rather than by patching the sheet, because a
        second path that could emit a stylesheet is a second path that
        can disagree with the first about what the theme is.
        """
        self.apply(self._mode, scale=scale)
        return self._scale

    def toggle(self) -> Mode:
        """Switch to the other theme and report which one that is."""
        self.apply(self._mode.other)
        return self._mode
