"""Tests for fintrack.ui.theme (work package S39).

The build plan's three are here: the hex-literal guard, both themes producing
valid QSS, and a theme switch that leaves nothing of the previous theme
behind.

**The guard has a control.** A test that scans the interface for hard-coded
colours and finds none is indistinguishable from a scanner that is broken, and
today `fintrack/ui` is almost empty, so it would find none either way. The
detector is therefore run against a sample that definitely offends, and has to
catch every offence in it.

**"Valid QSS" is not a regex.** Qt silently skips a property it does not
understand, so a stylesheet can be 70% applied and look almost right. These
tests install a Qt message handler and fail on any warning Qt emits while
parsing - and that check has a control too, because a message handler that is
never called proves nothing on its own.
"""

from __future__ import annotations

import ast
import re
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import QtMsgType, qInstallMessageHandler
from PySide6.QtGui import QFont, QFontDatabase, QFontMetrics, QIcon, QPalette, QPixmap
from PySide6.QtWidgets import QApplication, QFrame, QLabel, QVBoxLayout, QWidget

from fintrack.ui.shell.navigation import Navigator, Screen
from fintrack.ui.shell.sidebar import Sidebar
from fintrack.ui.theme import (
    FontChoice,
    ThemeManager,
    choose_fonts,
    icons,
    qfont,
    qpalette,
    tokens,
)
from fintrack.ui.theme import qss as qss_module
from fintrack.ui.theme.tokens import Mode, Space, TokenError

UI_ROOT = Path(__file__).resolve().parents[2] / "fintrack" / "ui"
THEME_PACKAGE = UI_ROOT / "theme"


# ---------------------------------------------------------------------------
# No colour or pixel value outside this package
# ---------------------------------------------------------------------------

_HEX = re.compile(r"#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?\b")
_PX = re.compile(r"\b\d+px\b")


def _docstring_nodes(tree: ast.Module) -> set[int]:
    """The ids of string constants that are docstrings.

    A docstring naming a colour is prose, not a hard-coded value, and a guard
    that cannot tell the two apart is a guard people switch off.
    """
    found: set[int] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        first = node.body[0] if node.body else None
        if (
            isinstance(first, ast.Expr)
            and isinstance(first.value, ast.Constant)
            and isinstance(first.value.value, str)
        ):
            found.add(id(first.value))
    return found


def offences(source: str, where: str = "<sample>") -> list[str]:
    """Every hard-coded colour, pixel size or inline stylesheet in this file.

    Three ways a value leaks into a screen, and the third one has no hex in
    it at all: a widget calling `setStyleSheet` with a literal can write
    `background: red` and dodge any search for `#`.
    """
    tree = ast.parse(source)
    skip = _docstring_nodes(tree)
    found: list[str] = []

    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "setStyleSheet"
            and any(isinstance(arg, ast.Constant | ast.JoinedStr) for arg in node.args)
        ):
            found.append(f"{where}:{node.lineno}: a stylesheet written in place")

        if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
            continue
        if id(node) in skip:
            continue
        for match in _HEX.findall(node.value):
            found.append(f"{where}:{node.lineno}: the colour {match}")
        for match in _PX.findall(node.value):
            found.append(f"{where}:{node.lineno}: the size {match}")
    return found


OFFENDING = '''
"""A docstring may say #257de0 and 16px, because it is prose."""
from PySide6.QtWidgets import QLabel


def build() -> QLabel:
    label = QLabel()
    label.setStyleSheet("color: #ff0000;")
    label.setStyleSheet("padding: 7px;")
    return label
'''

INNOCENT = '''
"""A screen built the way the design system asks."""
from PySide6.QtWidgets import QLabel

from fintrack.ui.theme import tokens


def build() -> QLabel:
    label = QLabel()
    label.setProperty("role", "h1")
    label.setContentsMargins(tokens.Space.M, tokens.Space.S, tokens.Space.M, tokens.Space.S)
    return label
'''


def test_the_guard_catches_a_file_that_offends() -> None:
    """The control. Without it, a broken scanner and a clean interface look
    exactly the same from here."""
    found = offences(OFFENDING)
    assert len(found) == 4, found
    assert any("#ff0000" in line for line in found)
    assert any("7px" in line for line in found)
    assert sum("written in place" in line for line in found) == 2
    assert not any("257de0" in line for line in found)  # the docstring is prose


def test_the_guard_passes_a_file_built_from_tokens() -> None:
    assert offences(INNOCENT) == []


def test_no_colour_or_pixel_value_exists_in_the_interface_outside_this_package() -> None:
    """**The build plan's acceptance criterion.**

    A hex typed into a screen is invisible to a theme switch, so the first
    dark-mode bug is a white card on a black page that nobody can find.
    """
    scanned = 0
    found: list[str] = []
    for path in sorted(UI_ROOT.rglob("*.py")):
        if THEME_PACKAGE in path.parents or path == THEME_PACKAGE:
            continue
        scanned += 1
        found.extend(offences(path.read_text(encoding="utf-8"), str(path.relative_to(UI_ROOT))))
    assert scanned > 0, "the scan found no files, which means it is not scanning"
    assert found == []


def test_the_theme_package_is_where_the_values_actually_are() -> None:
    """The other half of the claim: the tokens are not merely absent from the
    screens, they are present here."""
    declared = offences((THEME_PACKAGE / "tokens.py").read_text(encoding="utf-8"))
    assert len(declared) > 20


# ---------------------------------------------------------------------------
# The tokens themselves
# ---------------------------------------------------------------------------


def test_every_colour_in_both_palettes_is_a_real_colour() -> None:
    for mode in Mode:
        palette = tokens.palette(mode)
        for value in (
            palette.page,
            palette.surface,
            palette.ink,
            palette.ink_secondary,
            palette.hairline,
            palette.axis,
            palette.accent,
            *palette.series,
        ):
            assert tokens.parse_color(value) == value


def test_a_colour_has_to_be_six_digits_and_a_hash() -> None:
    assert tokens.parse_color("#AABBCC") == "#aabbcc"
    for bad in ("#abc", "red", "257de0", "#gggggg", "#aabbccdd", ""):
        with pytest.raises(TokenError):
            tokens.parse_color(bad)


def test_dark_is_a_chosen_set_of_values_not_an_inversion() -> None:
    """Every role differs between the two themes, and none of them is the
    arithmetic opposite of the other - which is what would show up if someone
    replaced the dark palette with a computed one."""
    light, dark = tokens.LIGHT, tokens.DARK
    for role in ("page", "surface", "ink", "ink_secondary", "hairline", "axis", "accent"):
        assert getattr(light, role) != getattr(dark, role), role

    def inverted(value: str) -> str:
        return "#" + "".join(f"{255 - int(value[i : i + 2], 16):02x}" for i in (1, 3, 5))

    assert inverted(light.surface) != dark.surface
    assert inverted(light.ink) != dark.ink


def test_there_are_eight_series_slots_and_there_is_no_ninth() -> None:
    """A generated ninth colour would put two categories in indistinguishable
    shades with nothing on screen to say which was which."""
    assert tokens.MAX_SERIES == 8
    for mode in Mode:
        assert len(tokens.palette(mode).series) == 8
        assert tokens.series_color(mode, 1) == tokens.palette(mode).series[0]
        assert tokens.series_color(mode, 8) == tokens.palette(mode).series[7]
        with pytest.raises(TokenError, match="does not exist"):
            tokens.series_color(mode, 9)
        with pytest.raises(TokenError):
            tokens.series_color(mode, 0)


def test_a_series_slot_is_never_reused_within_a_theme() -> None:
    for mode in Mode:
        series = tokens.palette(mode).series
        assert len(set(series)) == len(series)


def test_the_accent_is_the_first_series_colour() -> None:
    """Not a coincidence worth preserving by accident: an accent that fought
    the first series would be worse than one that matches it."""
    for mode in Mode:
        assert tokens.palette(mode).accent == tokens.series_color(mode, 1)


def test_status_colours_are_reserved_and_the_same_in_both_themes() -> None:
    status = tokens.STATUS
    assert len({status.good, status.warning, status.serious, status.critical}) == 4
    # `good` is deliberately the dark theme's series green; that overlap is in
    # the source design. Nothing else may collide with a series slot.
    reserved = {status.warning, status.serious, status.critical}
    for mode in Mode:
        assert reserved.isdisjoint(set(tokens.palette(mode).series))


def test_the_spacing_scale_has_nothing_in_between() -> None:
    assert [int(value) for value in Space] == [4, 8, 12, 16, 24, 32, 48]


def test_the_type_scale_matches_the_design_document() -> None:
    assert (tokens.Text.DISPLAY.size_px, tokens.Text.DISPLAY.weight) == (28, 600)
    assert (tokens.Text.BODY.size_px, tokens.Text.BODY.weight) == (14, 400)
    assert (tokens.Text.CAPTION.size_px, tokens.Text.CAPTION.weight) == (12, 400)


def test_a_column_of_money_is_tabular_and_a_hero_number_is_not() -> None:
    """A column that does not line up on the decimal point cannot be read
    down; a standalone number is read, not compared."""
    assert tokens.Text.MONEY.tabular
    assert tokens.Text.MONEY_LABEL.tabular
    assert not tokens.Text.DISPLAY.tabular
    assert not tokens.Text.BODY.tabular


def test_the_sidebar_cannot_collapse_below_a_window_that_cannot_exist() -> None:
    assert tokens.SIDEBAR_COLLAPSE_BELOW == tokens.MIN_WINDOW_WIDTH
    assert tokens.DETAIL_OVERLAY_BELOW > tokens.MIN_WINDOW_WIDTH
    assert tokens.SIDEBAR_COLLAPSED_WIDTH < tokens.SIDEBAR_WIDTH


def test_a_palette_without_eight_slots_cannot_be_built() -> None:
    with pytest.raises(TokenError, match="series slots"):
        tokens.Palette(
            page=tokens.LIGHT.page,
            surface=tokens.LIGHT.surface,
            ink=tokens.LIGHT.ink,
            ink_secondary=tokens.LIGHT.ink_secondary,
            hairline=tokens.LIGHT.hairline,
            axis=tokens.LIGHT.axis,
            accent=tokens.LIGHT.accent,
            series=tokens.LIGHT.series[:3],
        )


# ---------------------------------------------------------------------------
# The stylesheet
# ---------------------------------------------------------------------------


@pytest.fixture
def qt_messages() -> Iterator[list[str]]:
    """Everything Qt says while this test runs.

    Qt skips a stylesheet property it does not understand without raising, so
    a warning here is the only sign that part of a theme was thrown away.
    """
    collected: list[str] = []

    def handler(level: QtMsgType, context: object, message: str) -> None:
        collected.append(f"{level.name}: {message}")

    previous = qInstallMessageHandler(handler)
    try:
        yield collected
    finally:
        qInstallMessageHandler(previous)


@pytest.fixture
def clean_app(qapp: QApplication) -> Iterator[QApplication]:
    """Hand back the application exactly as it was found."""
    sheet, palette, font = qapp.styleSheet(), qapp.palette(), qapp.font()
    try:
        yield qapp
    finally:
        qapp.setStyleSheet(sheet)
        qapp.setPalette(palette)
        qapp.setFont(font)


@pytest.mark.parametrize("mode", list(Mode))
def test_a_theme_compiles_to_a_stylesheet_qt_accepts(
    mode: Mode, clean_app: QApplication, qt_messages: list[str]
) -> None:
    """**The build plan's validity case.**

    Applied to a widget rather than to the application, because that is the
    call that reports a parse failure - see the control below.
    """
    widget = QWidget()
    widget.setStyleSheet(qss_module.stylesheet(mode))
    clean_app.processEvents()
    assert qt_messages == []


def test_qt_really_does_complain_about_a_stylesheet_it_cannot_parse(
    clean_app: QApplication, qt_messages: list[str]
) -> None:
    """The control for the test above, and it changed that test.

    `QApplication.setStyleSheet` never complains about anything - not about an
    unterminated rule, not about a selector of three exclamation marks, not
    about prose. Only the widget-level call reports a parse failure, so the
    test above had to move to a widget; as written against the application it
    could not have failed.
    """
    widget = QWidget()
    widget.setStyleSheet("QWidget { color: ")
    clean_app.processEvents()
    assert qt_messages, "Qt accepted a stylesheet that does not parse"


@pytest.mark.parametrize("mode", list(Mode))
def test_the_theme_reaches_the_pixels(mode: Mode, clean_app: QApplication) -> None:
    """The check that a parse warning cannot give: the colours arrive.

    A stylesheet can parse cleanly and still apply to nothing, if a selector
    names a class no widget has. So this renders a real window and reads the
    page colour back out of the image.
    """
    theme = ThemeManager(clean_app, mode)
    host = QWidget()
    layout = QVBoxLayout(host)
    title = QLabel("Overview")
    title.setProperty("role", "h1")
    layout.addWidget(title)
    host.resize(200, 100)
    host.show()
    clean_app.processEvents()

    rendered = host.grab().toImage()
    assert rendered.pixelColor(2, 2).name() == tokens.palette(mode).page
    assert title.font().pixelSize() == tokens.Text.H1.size_px
    assert theme.mode is mode


@pytest.mark.parametrize("mode", list(Mode))
def test_a_card_paints_a_surface_and_a_plain_widget_does_not(
    mode: Mode, clean_app: QApplication
) -> None:
    """The second half of the test above, and the one that was missing.

    "A stylesheet can parse cleanly and still apply to nothing, if a
    selector names a class no widget has" - which is exactly what happened
    to `role="card"`. The rule names `QFrame`, a QSS type selector does not
    match a base class, and an unstyled `QWidget` does not paint a
    stylesheet background at all. Four widgets set the property on a
    `QWidget` and drew the page colour for three work packages.

    The plain widget is the control. Without it this test would pass on a
    rule that painted everything.
    """
    ThemeManager(clean_app, mode)
    palette = tokens.palette(mode)
    host = QWidget()
    host.resize(300, 200)

    card = QFrame(host)
    card.setProperty("role", "card")
    card.setGeometry(0, 0, 140, 80)

    impostor = QWidget(host)
    impostor.setProperty("role", "card")
    impostor.setGeometry(150, 0, 140, 80)

    host.show()
    clean_app.processEvents()
    rendered = host.grab().toImage()

    assert rendered.pixelColor(70, 40).name() == palette.surface
    assert rendered.pixelColor(220, 40).name() == palette.page
    assert palette.surface != palette.page, "this test cannot tell them apart otherwise"


@pytest.mark.parametrize("mode", list(Mode))
def test_a_stylesheet_is_well_formed_before_qt_ever_sees_it(mode: Mode) -> None:
    sheet = qss_module.stylesheet(mode)
    assert sheet.count("{") == sheet.count("}") > 20
    assert "None" not in sheet
    assert "{}" not in sheet
    for line in sheet.splitlines():
        stripped = line.strip()
        if stripped and not stripped.endswith(("{", "}")):
            assert stripped.endswith(";"), stripped


@pytest.mark.parametrize("mode", list(Mode))
def test_a_stylesheet_wears_only_the_colours_of_its_own_theme(mode: Mode) -> None:
    """The leak that a theme switch cannot fix, because it was compiled in."""
    sheet = qss_module.stylesheet(mode)
    mine = tokens.palette(mode)
    theirs = tokens.palette(mode.other)

    shared = {mine.page, mine.surface, mine.ink, mine.ink_secondary, mine.hairline, mine.axis}
    strangers = {
        theirs.page,
        theirs.surface,
        theirs.ink,
        theirs.ink_secondary,
        theirs.hairline,
        theirs.axis,
        theirs.accent,
    } - shared
    assert strangers
    for colour in strangers:
        assert colour not in sheet, colour
    assert mine.accent in sheet
    assert mine.surface in sheet


def test_the_stylesheet_does_not_ask_qt_for_a_shadow_it_cannot_draw() -> None:
    """`box-shadow` is not in Qt's subset of CSS. Emitting it would cost a
    parse warning and produce no shadow, so the one elevation in the system is
    a token a widget applies as a graphics effect."""
    for mode in Mode:
        assert "box-shadow" not in qss_module.stylesheet(mode)
    assert tokens.ELEVATION.blur > 0


def test_the_family_is_not_written_into_the_stylesheet() -> None:
    """Hebrew fallback is a list of families, and that is `QFont.setFamilies`
    rather than anything a stylesheet declaration does reliably."""
    for mode in Mode:
        assert "font-family" not in qss_module.stylesheet(mode)
        assert "font-size" in qss_module.stylesheet(mode)


# ---------------------------------------------------------------------------
# Switching
# ---------------------------------------------------------------------------


def test_switching_themes_leaves_nothing_of_the_one_before(clean_app: QApplication) -> None:
    """**The build plan's leak case.**

    Back to where it started, byte for byte. A switch that appended instead of
    replacing would still look right wherever the new rules happened to match
    the old selectors exactly, and wrong everywhere else.
    """
    theme = ThemeManager(clean_app, Mode.LIGHT)
    light = clean_app.styleSheet()

    theme.apply(Mode.DARK)
    dark = clean_app.styleSheet()
    assert dark != light
    assert len(dark) == len(light)  # the same rules, different values

    theme.apply(Mode.LIGHT)
    assert clean_app.styleSheet() == light
    # The dark page, not the dark surface: `#191919` is the dark surface and
    # also the light theme's ink, so it is in both sheets by design.
    assert tokens.DARK.page not in clean_app.styleSheet()
    assert tokens.DARK.surface == tokens.LIGHT.ink


def test_the_switch_moves_the_application_palette_too(clean_app: QApplication) -> None:
    """A stylesheet does not reach everything Qt draws, so a theme that only
    sets the stylesheet leaves parts of the interface in the previous one."""
    theme = ThemeManager(clean_app, Mode.LIGHT)
    light = clean_app.palette().color(QPalette.ColorRole.Window).name()
    theme.apply(Mode.DARK)
    dark = clean_app.palette().color(QPalette.ColorRole.Window).name()

    assert light == tokens.LIGHT.page
    assert dark == tokens.DARK.page


def test_toggling_reports_and_returns(clean_app: QApplication) -> None:
    theme = ThemeManager(clean_app, Mode.LIGHT)
    assert theme.toggle() is Mode.DARK
    assert theme.mode is Mode.DARK
    assert theme.palette is tokens.DARK
    assert theme.toggle() is Mode.LIGHT


def test_anything_that_paints_itself_is_told_the_colours_moved(
    clean_app: QApplication, qtbot: object
) -> None:
    """A chart paints its own series colours, so a stylesheet swap does not
    reach it. The signal is how it finds out."""
    theme = ThemeManager(clean_app, Mode.LIGHT)
    heard: list[str] = []
    theme.changed.connect(heard.append)
    theme.apply(Mode.DARK)
    assert heard == ["dark"]


# ---------------------------------------------------------------------------
# Fonts
# ---------------------------------------------------------------------------

HEBREW_FAMILIES = {"Segoe UI", "Arial", "Tahoma", "Noto Sans Hebrew", "DejaVu Sans", "Alef"}


def hebrew(family: str) -> bool:
    return family in HEBREW_FAMILIES


def test_the_preferred_family_is_used_when_it_is_installed() -> None:
    choice = choose_fonts(
        {"Tahoma", "Segoe UI", "Comic Sans MS"}, covers_hebrew=hebrew, platform="win32"
    )
    assert choice.primary == "Tahoma"
    assert choice.covers_hebrew
    assert choice.families[-1] == tokens.GENERIC_FALLBACK


def test_a_family_that_is_not_installed_is_not_asked_for() -> None:
    choice = choose_fonts({"Arial"}, covers_hebrew=hebrew, platform="win32")
    assert "Tahoma" not in choice.families
    assert choice.primary == "Arial"


def test_the_chosen_family_can_draw_a_shekel_people_can_read(
    qapp: QApplication,
) -> None:
    """**The reason Windows leads with Tahoma and not with Segoe UI.**

    Nearly every number this application prints carries a shekel sign,
    and Segoe UI draws U+20AA at about half the width of a digit. At the
    12 to 14 pixels the type scale uses, that condensed glyph fills in:
    amounts on all nine screens were drawn as a solid block followed by
    a number, which reads as a font that failed to load.

    Nothing catches this on its own. `QFont` falls through its family
    list glyph by glyph, but only when a family cannot draw a character
    at all - and Segoe UI *can* draw a shekel. So the stack has to be
    chosen for it, and the choice has to be checked, because the next
    person to reach for the modern system face will have no way of
    knowing what is wrong with it.

    Measured rather than asserted by name, so the check survives a
    change of family and says something true about the new one.
    """
    installed = set(QFontDatabase.families())
    stack = [family for family in tokens.FONT_STACKS[sys.platform] if family in installed]
    if not stack:
        pytest.skip("none of this platform's preferred families is installed here")

    font = QFont()
    font.setFamilies([stack[0]])
    font.setPixelSize(tokens.Text.MONEY.size_px)
    metrics = QFontMetrics(font)
    digit = metrics.horizontalAdvance("0")
    shekel = metrics.horizontalAdvance(tokens.SHEKEL)
    assert shekel >= digit * tokens.CURRENCY_LEGIBLE, (
        f"{stack[0]} draws a shekel {shekel}px wide beside a {digit}px digit; "
        "at this size that glyph renders as a filled block"
    )


def test_a_hebrew_capable_family_is_added_when_the_stack_has_none() -> None:
    """The requirement in the build plan, and the case that matters: an
    interface half of whose text is Hebrew must not render it as boxes."""
    choice = choose_fonts(
        {"Comic Sans MS", "Noto Sans Hebrew", "Alef"}, covers_hebrew=hebrew, platform="win32"
    )
    assert choice.covers_hebrew
    assert "Alef" in choice.families  # sorted, so the same family every run


def test_a_machine_with_no_hebrew_font_at_all_says_so_rather_than_pretending() -> None:
    choice = choose_fonts({"Comic Sans MS"}, covers_hebrew=hebrew, platform="win32")
    assert not choice.covers_hebrew
    assert choice.families == (tokens.GENERIC_FALLBACK,)


def test_an_unknown_platform_still_gets_a_stack() -> None:
    choice = choose_fonts({"DejaVu Sans"}, covers_hebrew=hebrew, platform="freebsd14")
    assert choice.primary == "DejaVu Sans"
    assert choice.covers_hebrew


def test_an_empty_font_database_does_not_cost_the_platform_stack() -> None:
    """Qt's offscreen plugin on Windows lists no families at all - not a short
    list, zero - and nothing resolves. Filtering the preferred stack against
    that would leave the application asking for a generic sans and nothing
    else, on a machine that has Segoe UI installed and working.

    Found by CI: both Windows jobs failed on the commit that added this file,
    while both Linux jobs passed, because the Linux offscreen plugin still
    goes through fontconfig.
    """
    choice = choose_fonts(set(), covers_hebrew=hebrew, platform="win32")
    assert choice.families == ("Tahoma", "Segoe UI", "Arial", tokens.GENERIC_FALLBACK)
    assert not choice.verified
    assert not choice.covers_hebrew  # not checked, which is not the same as no


def test_a_missing_hebrew_font_and_an_unanswered_database_are_told_apart() -> None:
    """One is worth telling the user about and the other is not."""
    no_hebrew = choose_fonts({"Comic Sans MS"}, covers_hebrew=hebrew, platform="win32")
    no_answer = choose_fonts(set(), covers_hebrew=hebrew, platform="win32")

    assert no_hebrew.verified and not no_hebrew.covers_hebrew
    assert not no_answer.verified and not no_answer.covers_hebrew


def test_this_machine_can_draw_hebrew(qapp: QApplication) -> None:
    """Not a unit test of anything: a check that the machine running the
    suite could show a Hebrew statement at all.

    Skipped where there is no font database to ask, which is every Windows
    run under the offscreen platform. The machine is not the subject when it
    cannot answer the question.
    """
    from fintrack.ui.theme import load_fonts

    if not QFontDatabase.families():
        pytest.skip(f"the {qapp.platformName()} platform lists no fonts to choose between")

    choice = load_fonts(qapp)
    assert isinstance(choice, FontChoice)
    assert choice.verified
    assert choice.covers_hebrew, choice.families


def test_a_money_font_has_tabular_figures_and_a_hero_number_does_not(
    qapp: QApplication,
) -> None:
    families = ("Arial", tokens.GENERIC_FALLBACK)
    money = qfont(tokens.Text.MONEY, families)
    hero = qfont(tokens.Text.DISPLAY, families)

    assert money.pixelSize() == tokens.Text.MONEY.size_px
    assert hero.pixelSize() == 28
    assert hero.weight() == QFont.Weight(600)
    assert money.featureTags() == [QFont.Tag("tnum")]
    assert hero.featureTags() == []


def test_the_font_carries_the_whole_fallback_list(qapp: QApplication) -> None:
    font = qfont(tokens.Text.BODY, ("Segoe UI", "Alef", tokens.GENERIC_FALLBACK))
    assert font.families() == ["Segoe UI", "Alef", tokens.GENERIC_FALLBACK]


def test_disabled_text_is_readable_in_both_themes(qapp: QApplication) -> None:
    """Qt's own default for disabled text is a grey chosen for a light theme,
    and it disappears on a dark one."""
    for mode in Mode:
        palette = qpalette(tokens.palette(mode))
        disabled = palette.color(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text).name()
        assert disabled == tokens.palette(mode).ink_secondary


def test_a_combo_box_still_shows_that_it_is_one() -> None:
    """Qt draws a combo box's arrow itself, and stops the moment either
    `::drop-down` or `::down-arrow` is styled.

    This stylesheet has no image to put one back with - it is generated
    text, and an image would have to be a resource compiled into the
    package - so styling either sub-control leaves a control that looks
    exactly like a read-only text box. That shipped: the import wizard
    asked "Which account?" in what appeared to be a disabled field, and
    the first person to use it could not tell it was a question.

    The rule is conditional rather than a ban, so that a later package
    may style the arrow if it brings an image for one.
    """
    for mode in Mode:
        sheet = qss_module.stylesheet(mode)
        styled = "QComboBox::drop-down" in sheet or "QComboBox::down-arrow" in sheet
        if styled:
            assert "image:" in sheet, (
                f"{mode}: a styled combo sub-control needs an arrow image, "
                "or the control has no arrow at all"
            )


def test_a_spin_box_shows_no_half_drawn_buttons() -> None:
    """The other half of the combo-box problem, with the other answer.

    `border` on the field strips a spin box's arrows - bisected in a
    render: `background-color` and `color` keep them, adding `border`
    does not. Unlike the combo box there is no version of the rule
    that brings them back without an image, so the buttons are given
    no width. Left alone they draw as two bare vertical strokes beside
    the number, which reads as a broken glyph rather than a control,
    and that is what shipped on the backup setting.
    """
    for mode in Mode:
        sheet = qss_module.stylesheet(mode)
        assert "QSpinBox::up-button" in sheet, (
            f"{mode}: nothing hides the spin-box buttons, so they will draw "
            "as two strokes with no arrows between them"
        )
        rule = sheet.split("QSpinBox::up-button", 1)[1].split("}", 1)[0]
        assert "width: 0" in rule, f"{mode}: the buttons are styled but still take space"


def test_the_border_triangle_trick_is_not_used_for_the_arrow() -> None:
    """The control for the test above, and the reason it is worded that way.

    `width: 0` with three borders draws a triangle in a browser. Qt
    renders the sub-control's own box instead, so the same declarations
    produce a small grey square - which is how this was nearly "fixed"
    a second time.
    """
    sheet = qss_module.stylesheet(Mode.LIGHT)
    assert "border-left: 4px solid transparent" not in sheet


# ---------------------------------------------------------------------------
# The navigation icons
# ---------------------------------------------------------------------------


def _ink_columns(pixmap: QPixmap) -> set[int]:
    """Which columns of a rendered icon have anything drawn in them."""
    image = pixmap.toImage()
    return {
        x
        for x in range(image.width())
        for y in range(image.height())
        if image.pixelColor(x, y).alpha() > 0
    }


def _ink_rows(pixmap: QPixmap) -> set[int]:
    image = pixmap.toImage()
    return {
        y
        for y in range(image.height())
        for x in range(image.width())
        if image.pixelColor(x, y).alpha() > 0
    }


def test_every_screen_has_an_icon_drawn_for_it(qapp: QApplication) -> None:
    """Keyed by the screen's name, so a screen renamed without its drawing
    renamed is a sidebar with one blank button - and nothing else would
    say so."""
    assert {screen.value for screen in Screen} == set(icons.DRAWINGS)


def test_no_two_screens_are_drawn_the_same(qapp: QApplication) -> None:
    """Nine buttons that look alike are nine buttons nobody can tell apart,
    and in the collapsed rail the drawing is all there is."""
    rendered = {name: icons.pixmap(name, "#000000", size=48).toImage() for name in icons.DRAWINGS}
    for name, image in rendered.items():
        matches = [other for other, same in rendered.items() if same == image]
        assert matches == [name], f"{name} is drawn the same as {matches}"


@pytest.mark.parametrize("ratio", [1.0, 1.25, 1.5, 2.0])
def test_an_icon_is_not_clipped_at_any_display_scale(qapp: QApplication, ratio: float) -> None:
    """**The defect this test was written for.**

    A `QPainter` on a pixmap that carries a device pixel ratio already
    works in logical units and applies the ratio itself. Scaling by the
    ratio as well scaled twice, so on a 125% display - the common Windows
    case, and the one this was found on - a 24-unit drawing was laid onto a
    20-unit canvas and every icon lost its right-hand quarter. The calendar
    had no right edge, the card no right edge, the dashboard two tiles
    instead of four. It read as a style.

    Clipping is checked rather than size, and as a fact about the pixels: no
    drawing goes past unit 22 of 24, so none of them may put ink in the last
    row or column of their canvas. One that was cut off ends exactly there,
    because that is where the cut is.
    """
    for name in icons.DRAWINGS:
        rendered = icons.pixmap(name, "#000000", size=icons.ICON_SIZE, ratio=ratio)
        last = round(icons.ICON_SIZE * ratio) - 1
        assert rendered.width() == last + 1
        assert max(_ink_columns(rendered)) < last, (
            f"{name} at {ratio}x paints into its last column, so it was cut off"
        )
        assert max(_ink_rows(rendered)) < last, (
            f"{name} at {ratio}x paints into its last row, so it was cut off"
        )


@pytest.mark.parametrize("ratio", [1.25, 1.5, 2.0])
def test_an_icon_covers_the_same_ground_whatever_the_scale(
    qapp: QApplication, ratio: float
) -> None:
    """The control for the test above, and the stronger claim.

    "Nothing in the last column" would also pass for an icon drawn half
    size in the corner. This says the drawing occupies the same fraction of
    its canvas at 125%, 150% and 200% as it does at 100% - which is what
    scaling correctly means, and what scaling twice broke.
    """
    for name in icons.DRAWINGS:
        plain = icons.pixmap(name, "#000000", size=icons.ICON_SIZE, ratio=1.0)
        scaled = icons.pixmap(name, "#000000", size=icons.ICON_SIZE, ratio=ratio)
        for measure in (_ink_columns, _ink_rows):
            reach = max(measure(plain)) / plain.width()
            same = max(measure(scaled)) / scaled.width()
            assert abs(reach - same) < 0.06, (
                f"{name} reaches {reach:.2f} of its box at 1x and {same:.2f} at {ratio}x"
            )


def test_the_screen_you_are_on_gets_its_icon_in_the_accent(qapp: QApplication) -> None:
    """Qt draws `State.On` for a checked button, so the marked screen's
    icon changes colour with its label rather than being repainted by hand
    on every click."""
    icon = icons.screen_icon("Budget", ink="#1f2933", accent="#2d7ff9", size=32)
    off = icon.pixmap(32, QIcon.Mode.Normal, QIcon.State.Off).toImage()
    on = icon.pixmap(32, QIcon.Mode.Normal, QIcon.State.On).toImage()
    assert off != on


def test_an_icon_nobody_drew_is_an_error_rather_than_a_blank(qapp: QApplication) -> None:
    """A missing drawing has to be loud. Returning an empty pixmap would
    put an invisible button in the sidebar and nothing would fail."""
    with pytest.raises(icons.IconError, match="Nonesuch"):
        icons.pixmap("Nonesuch", "#000000")


def test_the_sidebar_redraws_its_icons_when_the_theme_moves(
    clean_app: QApplication,
) -> None:
    """A pixmap is painted with a colour and keeps it. Without this the
    sidebar would still be wearing the light theme's ink on a dark page -
    the one thing a stylesheet switch cannot repaint for you.
    """
    bar = Sidebar(Navigator())
    light = bar.button(Screen.BUDGET).icon().pixmap(24).toImage()

    ThemeManager(clean_app, Mode.DARK)
    # Twice: one turn delivers the posted `PaletteChange`, the next runs
    # the repaint it queued. See the test below for why it is queued.
    clean_app.processEvents()
    clean_app.processEvents()

    dark = bar.button(Screen.BUDGET).icon().pixmap(24).toImage()
    assert light != dark


def test_the_sidebar_repaints_after_the_palette_walk_and_not_during_it(
    clean_app: QApplication,
) -> None:
    """**The redraw above must be queued, not immediate.**

    `QApplication.setPalette` walks every live widget delivering
    `PaletteChange`. Answering it by setting an icon on nine buttons
    rewrites the widget tree while Qt is still iterating it, and that is
    not a flicker or a wasted repaint - it corrupts the heap. Four UI
    test modules in one process died with 0xC0000374 inside the next
    line of `ThemeManager.apply`, and the damaged heap made every later
    allocation slow enough to look like a hang.

    Nothing about the icons' appearance can catch that: with one sidebar
    and nothing else alive there is no tree worth corrupting, so the
    test above passes either way and so did a mutation sweep over it.
    What distinguishes the two is *which turn of the event loop* repaints
    - the one that delivers the palette change, or the one after it - so
    that is what this asserts.

    `PaletteChange` is posted rather than sent, which is why the crash
    landed on the line after `setPalette`: the events were delivered
    while `setStyleSheet` was itself walking the tree.
    """
    bar = Sidebar(Navigator())
    before = bar.button(Screen.BUDGET).icon().pixmap(24).toImage()

    clean_app.setPalette(qpalette(tokens.palette(Mode.DARK)))

    # One turn. This is where `PaletteChange` is delivered, so a handler
    # that repaints in place would have finished by now - and that is the
    # version that corrupted the heap.
    clean_app.processEvents()
    during = bar.button(Screen.BUDGET).icon().pixmap(24).toImage()
    assert during == before, "the icon was repainted inside the palette-change delivery"

    # The next turn. This is where the queued repaint belongs.
    clean_app.processEvents()
    after = bar.button(Screen.BUDGET).icon().pixmap(24).toImage()
    assert after != before, "the queued repaint never arrived"


def test_a_sidebar_that_is_gone_does_not_repaint_itself(
    clean_app: QApplication,
) -> None:
    """The control for the test above.

    Deferring the redraw puts a callback on the event loop, which is its
    own hazard: a sidebar deleted before the loop turns would be painted
    after its C++ object had gone. The timer is a child of the sidebar
    precisely so that it dies with it - this is the test that says so,
    because the failure mode it prevents is another native crash rather
    than an assertion.
    """
    bar = Sidebar(Navigator())
    clean_app.setPalette(qpalette(tokens.palette(Mode.DARK)))

    bar.deleteLater()
    del bar
    clean_app.processEvents()  # the delete and the queued repaint race here
    clean_app.processEvents()


# ---------------------------------------------------------------------------
# A role nothing styles
# ---------------------------------------------------------------------------

UI_SOURCE = Path(__file__).resolve().parents[2] / "fintrack" / "ui"

ASKS_FOR_A_ROLE = re.compile(r'"role",\s*"([a-z_0-9]+)"')

INERT_ROLES: frozenset[str] = frozenset()
"""Roles asked for that the stylesheet does not style. There are none.

This held `heading`, `row` and `title` for several work packages -
twelve call sites across `accounts.py`, `alerts.py`, `networth.py`,
`reports.py`, `settings.py` and `wizards/onboarding.py` asking for a
style that `qss.py` did not have. `setProperty` cannot fail: an unknown
role is not an error, it is a silent no-op, so a widget that asked to
be a heading was drawn as body text and nothing said so.

The UI sweep settled the design question the pin was waiting on, and
the effect was larger than "a heading is a bit small". An unstyled
`QFrame` under a styled ancestor is handed the window brush rather than
coming out transparent, so every alert and every holding was drawn as a
grey band across a white card. `heading` and `title` became rows of the
type scale that already existed (`h2` and `h1`); `row` got a rule of
its own, because a row needs a separator and a hover and neither is a
font size.

The constant stays, empty, so that a new unstyled role fails here with
the reasoning attached rather than failing nowhere at all.
"""


def test_every_role_a_widget_asks_for_is_one_the_stylesheet_styles(
    clean_app: QApplication,
) -> None:
    """`setProperty("role", ...)` is unchecked, so a typo is invisible.

    This is the trap the `money_label` role would have fallen into. The
    token for it had existed since the type scale was written and
    nothing was wired to it; adding `setProperty("role", "money_label")`
    without the matching rule in `qss.py` would have left the calendar's
    day totals looking exactly as they did before, with a test asserting
    the property and passing.
    """
    ThemeManager(clean_app, Mode.LIGHT)
    sheet = clean_app.styleSheet()
    assert sheet, "no stylesheet to audit"

    asked: set[str] = set()
    for source in UI_SOURCE.rglob("*.py"):
        asked.update(ASKS_FOR_A_ROLE.findall(source.read_text(encoding="utf-8")))
    assert len(asked) > 5, "the scan found almost no roles - has the spelling changed?"

    unstyled = {role for role in asked if f'role="{role}"' not in sheet}
    assert unstyled == INERT_ROLES, (
        f"roles asked for but not styled: {sorted(unstyled)}; "
        f"expected the known set {sorted(INERT_ROLES)}"
    )
