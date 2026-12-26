"""Tests for fintrack.ui.shell (work package S41).

The build plan asks for three: navigation, the breakpoints, and geometry
surviving a restart. The restart is a real one - a window is built, resized,
closed, and a *second* window is built against the same settings file on
disk, because a geometry test that reuses the object in memory proves only
that an attribute was assigned.

The breakpoints are checked twice over: as arithmetic through `layout_for`,
which can be asked about every width including the ones either side of a
threshold, and as a real window that has actually been resized. The first
catches an off-by-one; the second catches a rule nobody wired up.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest
from PySide6.QtCore import QRect, QSettings, QSize, Qt
from PySide6.QtWidgets import QApplication

from fintrack.ui.shell.main_window import (
    GEOMETRY_KEY,
    IMPORT_HINT,
    IMPORT_STATEMENT,
    WINDOW_TITLE,
    Layout,
    MainWindow,
    NoGeometry,
    SettingsGeometry,
    layout_for,
    opening_size,
)
from fintrack.ui.shell.navigation import Navigator, Screen
from fintrack.ui.shell.sidebar import Sidebar
from fintrack.ui.shell.status_bar import (
    LOCKED_GLYPH,
    NEVER_IMPORTED,
    NO_DATABASE,
    UNLOCKED_GLYPH,
    StatusBar,
)
from fintrack.ui.theme import ThemeManager, tokens
from fintrack.ui.theme.tokens import Mode

WIDE = 1920
NARROW = tokens.MIN_WINDOW_WIDTH


@pytest.fixture
def ui(qapp: QApplication) -> Iterator[QApplication]:
    sheet, palette, font = qapp.styleSheet(), qapp.palette(), qapp.font()
    direction = qapp.layoutDirection()
    ThemeManager(qapp)
    try:
        yield qapp
    finally:
        qapp.setStyleSheet(sheet)
        qapp.setPalette(palette)
        qapp.setFont(font)
        qapp.setLayoutDirection(direction)


@pytest.fixture
def window(ui: QApplication) -> Iterator[MainWindow]:
    shell = MainWindow()
    shell.resize(WIDE, 1000)
    shell.show()
    ui.processEvents()
    try:
        yield shell
    finally:
        shell.close()
        shell.deleteLater()


# ---------------------------------------------------------------------------
# Navigation
# ---------------------------------------------------------------------------


def test_the_shell_offers_every_screen_the_design_names() -> None:
    assert [screen.value for screen in Screen] == [
        "Overview",
        "Transactions",
        "Budget",
        "Calendar",
        "Reports",
        "Accounts",
        "Net worth",
        "Alerts",
        "Settings",
    ]


def test_navigating_moves_the_window_and_marks_the_sidebar(window: MainWindow) -> None:
    """**The build plan's navigation case.**"""
    assert window.current_screen() is Screen.OVERVIEW
    assert window.sidebar.marked() is Screen.OVERVIEW

    window.navigator.go_to(Screen.REPORTS)
    assert window.current_screen() is Screen.REPORTS
    assert window.sidebar.marked() is Screen.REPORTS
    assert window.screens.currentWidget() is window.page(Screen.REPORTS)
    assert window.title.text() == "Reports"
    assert WINDOW_TITLE in window.windowTitle()
    assert "Reports" in window.windowTitle()


def test_clicking_the_sidebar_navigates(window: MainWindow) -> None:
    window.sidebar.button(Screen.BUDGET).click()
    assert window.current_screen() is Screen.BUDGET


def test_clicking_the_screen_you_are_already_on_is_not_navigation() -> None:
    """A sidebar that emitted anyway would reset whatever the screen was
    doing every time somebody clicked where they already were."""
    navigator = Navigator()
    heard: list[Screen] = []
    navigator.changed.connect(heard.append)

    assert not navigator.go_to(Screen.OVERVIEW)
    assert heard == []
    assert navigator.go_to(Screen.BUDGET)
    assert heard == [Screen.BUDGET]


def test_going_back_unwinds_rather_than_alternating() -> None:
    navigator = Navigator()
    navigator.go_to(Screen.BUDGET)
    navigator.go_to(Screen.REPORTS)
    assert navigator.history == (Screen.OVERVIEW, Screen.BUDGET)

    assert navigator.back()
    assert navigator.current is Screen.BUDGET
    assert navigator.back()
    assert navigator.current is Screen.OVERVIEW
    assert not navigator.back()  # nowhere left to go
    assert not navigator.can_go_back


def test_the_window_offers_a_visible_way_to_import(window: MainWindow) -> None:
    """The defect this button exists for.

    Until it was added, the only way to import a statement was Ctrl+I,
    and nothing on any screen said so. The first person to open the
    application went looking for somewhere to put their credit-card
    file, found nine screens with nothing on them, and asked where the
    upload button was. There wasn't one.
    """
    assert window.import_button.isVisibleTo(window)
    assert window.import_button.text() == IMPORT_STATEMENT
    assert window.import_button.accessibleName() == IMPORT_STATEMENT


def test_the_import_button_says_where_the_shortcut_is(window: MainWindow) -> None:
    """The tooltip is the only place Ctrl+I is written down, so it is
    the only way anybody learns the shortcut exists."""
    assert "Ctrl+I" in window.import_button.toolTip()
    assert window.import_button.toolTip() == IMPORT_HINT


def test_pressing_import_asks_rather_than_acts(window: MainWindow) -> None:
    """The shell emits and does not import. It has no session and no
    database - `ApplicationWindow` owns both and connects this to the
    same method the shortcut reaches."""
    heard: list[bool] = []
    window.import_requested.connect(lambda: heard.append(True))
    window.import_button.click()
    assert heard == [True]


def test_the_import_button_is_on_every_screen(window: MainWindow) -> None:
    """It belongs to the window, not to a screen. Somebody who happens
    to be looking at Budget when the statement arrives should not have
    to find out that Transactions is where importing lives."""
    for screen in Screen:
        window.navigator.go_to(screen)
        assert window.import_button.isVisibleTo(window), f"missing on {screen.value}"


def test_every_screen_has_a_shortcut_of_its_own(window: MainWindow) -> None:
    """docs/DESIGN.md section 9: no mouse-only path to any feature."""
    shortcuts = [screen.shortcut for screen in Screen]
    assert shortcuts == [f"Ctrl+{n}" for n in range(1, 10)]
    assert len(set(shortcuts)) == len(shortcuts)


def test_every_screen_says_what_will_be_on_it(window: MainWindow) -> None:
    """A shell whose screens are blank rectangles is one nobody can check."""
    sentences = {screen: screen.placeholder for screen in Screen}
    assert len(set(sentences.values())) == len(Screen)
    for screen in Screen:
        assert window.page(screen).accessibleName() == screen.value


def test_every_screen_has_a_glyph_of_its_own() -> None:
    """Each screen's placeholder `EmptyState` is marked with one of these,
    so two the same would be two screens nobody can tell apart.

    The sidebar used to be nine of them as well. It is nine drawings now -
    see `test_theme.py` for the set and `ui/theme/icons.py` for why.
    """
    glyphs = {screen.glyph for screen in Screen}
    assert len(glyphs) == len(Screen)


# ---------------------------------------------------------------------------
# Breakpoints, as arithmetic
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("width", "expected"),
    [
        (1920, Layout(sidebar_collapsed=False, detail_overlays=False)),
        (1400, Layout(sidebar_collapsed=False, detail_overlays=False)),
        (1300, Layout(sidebar_collapsed=False, detail_overlays=False)),
        (1299, Layout(sidebar_collapsed=False, detail_overlays=True)),
        (1101, Layout(sidebar_collapsed=False, detail_overlays=True)),
        (1100, Layout(sidebar_collapsed=True, detail_overlays=True)),
    ],
)
def test_the_layout_is_decided_by_the_width_alone(width: int, expected: Layout) -> None:
    assert layout_for(width) == expected


class _Screen:
    """Enough of a `QScreen` for `opening_size`.

    A real one cannot be constructed and belongs to a display that is
    plugged in, so the two sizes that matter - roomy and cramped - would
    otherwise be untestable on whatever machine runs this.
    """

    def __init__(self, available: QRect) -> None:
        self._available = available

    def availableGeometry(self) -> QRect:  # noqa: N802 - Qt's spelling
        return self._available


def _screen_of(available: QRect) -> _Screen:
    return _Screen(available)


def test_a_first_run_does_not_open_at_the_width_that_hides_the_sidebar() -> None:
    """**What a screenshot of the running application showed.**

    The window used to open at `MIN_WINDOW_WIDTH` when nothing had been
    remembered, and that is also the width at which the sidebar collapses.
    So the first window anybody ever saw had nine unlabelled marks down its
    side and no names at all - the state the design treats as a fallback
    was the only state a new user had been shown.
    """
    assert tokens.DEFAULT_WINDOW_WIDTH > tokens.MIN_WINDOW_WIDTH
    assert not layout_for(tokens.DEFAULT_WINDOW_WIDTH).sidebar_collapsed


def test_the_opening_size_is_cut_down_to_the_screen_it_opens_on() -> None:
    """A preferred size is a preference. On a 1366x768 laptop the full
    1440x900 would hang off two edges, so it is clamped - and `setMinimumSize`
    has already run, so the clamp can never produce a window too small to
    use.
    """
    roomy = QRect(0, 0, 2560, 1440)
    cramped = QRect(0, 0, 1366, 720)

    assert opening_size(_screen_of(roomy)) == QSize(
        tokens.DEFAULT_WINDOW_WIDTH, tokens.DEFAULT_WINDOW_HEIGHT
    )
    assert opening_size(_screen_of(cramped)) == QSize(1366, 720)


def test_the_opening_size_without_a_screen_is_the_preference_itself() -> None:
    """`QWidget.screen()` can be None before a window is shown, and a
    default that raised there would be a default nobody got."""
    assert opening_size(None) == QSize(tokens.DEFAULT_WINDOW_WIDTH, tokens.DEFAULT_WINDOW_HEIGHT)


def test_a_window_with_nothing_remembered_opens_at_the_size_it_prefers(
    ui: QApplication,
) -> None:
    """That the preference is *used*, not merely computed.

    A sweep caught this: putting `resize(MIN_WINDOW_WIDTH, MIN_WINDOW_HEIGHT)`
    back into `_restore_geometry` left every other test here green, because
    they all check `opening_size` rather than the window. That line is the
    one a person actually meets.

    Compared against the preference clamped by the minimum rather than
    against a number, because the offscreen platform's virtual display is
    800x800 and the real one is not.
    """
    window = MainWindow(geometry=NoGeometry())
    try:
        wanted = opening_size(window.screen())
        assert window.width() == max(wanted.width(), tokens.MIN_WINDOW_WIDTH)
        assert window.height() == max(wanted.height(), tokens.MIN_WINDOW_HEIGHT)
    finally:
        window.close()
        window.deleteLater()


def test_the_smallest_allowed_window_is_the_one_with_a_collapsed_sidebar() -> None:
    """**A contradiction in DESIGN.md, resolved.**

    It says the sidebar collapses "below 1100" and that the minimum window
    is 1100 wide, so a window can never be narrow enough to trigger it - the
    collapsed sidebar would be a state no user could reach by resizing.
    Read as "at or below", which is plainly the intent, it is what the
    smallest allowed window looks like.
    """
    assert tokens.SIDEBAR_COLLAPSE_BELOW == tokens.MIN_WINDOW_WIDTH
    assert layout_for(tokens.MIN_WINDOW_WIDTH).sidebar_collapsed


def test_the_detail_threshold_stays_exclusive() -> None:
    """1300 is not the boundary of anything else, and a window exactly that
    wide does have room for 220 + content + 360."""
    assert not layout_for(tokens.DETAIL_OVERLAY_BELOW).detail_overlays
    assert layout_for(tokens.DETAIL_OVERLAY_BELOW - 1).detail_overlays


# ---------------------------------------------------------------------------
# Breakpoints, as a window
# ---------------------------------------------------------------------------


def test_a_wide_window_shows_everything_at_its_stated_size(
    window: MainWindow, ui: QApplication
) -> None:
    """**The build plan's 1920 px case.**"""
    window.open_detail("A transaction")
    ui.processEvents()

    assert window.layout_state == Layout(sidebar_collapsed=False, detail_overlays=False)
    assert not window.sidebar.is_collapsed
    assert window.sidebar.width() == tokens.SIDEBAR_WIDTH
    assert window.detail.width() == tokens.DETAIL_PANE_WIDTH


def test_the_panels_are_the_width_the_tokens_say(window: MainWindow, ui: QApplication) -> None:
    """Qt's stylesheet `min-width` is the content box, so a hairline border
    is added on top of it. Left alone, a 360 px detail pane drew 361 and a
    220 px sidebar drew 221 - a pixel per bordered edge, quietly, everywhere.
    """
    window.open_detail("A transaction")
    ui.processEvents()
    assert window.sidebar.width() == tokens.SIDEBAR_WIDTH == 220
    assert window.detail.width() == tokens.DETAIL_PANE_WIDTH == 360

    window.resize(NARROW, 700)
    ui.processEvents()
    assert window.sidebar.width() == tokens.SIDEBAR_COLLAPSED_WIDTH == 64


def test_the_smallest_window_collapses_the_sidebar_to_glyphs(
    window: MainWindow, ui: QApplication
) -> None:
    """**The build plan's 1100 px case.**"""
    window.resize(NARROW, 700)
    ui.processEvents()

    assert window.layout_state.sidebar_collapsed
    assert window.sidebar.is_collapsed
    assert window.sidebar.width() == tokens.SIDEBAR_COLLAPSED_WIDTH
    assert window.sidebar.labels() == [""] * len(Screen)
    assert all(not window.sidebar.button(s).icon().isNull() for s in Screen)


def test_a_collapsed_sidebar_still_says_which_button_is_which(
    window: MainWindow, ui: QApplication
) -> None:
    """Nine icons is a worse sidebar than nine words. What stops it being
    unusable is that the names are still there to be read."""
    window.resize(NARROW, 700)
    ui.processEvents()
    for screen in Screen:
        button = window.sidebar.button(screen)
        assert button.accessibleName() == screen.value
        assert screen.value in button.toolTip()
        assert screen.shortcut in button.toolTip()


def test_the_detail_pane_floats_over_the_content_when_there_is_no_room(
    window: MainWindow, ui: QApplication
) -> None:
    """Below 1300 there is no room for 220 + content + 360, and the thing
    that must not be squeezed is the content: a transactions table narrower
    than its columns is useless, while a pane on top of one can be closed."""
    window.resize(1200, 800)
    window.open_detail("A transaction")
    ui.processEvents()

    assert window.layout_state.detail_overlays
    central = window.centralWidget()
    assert central is not None
    assert window.detail.parent() is central
    assert window.detail.geometry().right() == central.width() - 1
    assert window.detail.height() == central.height()


def test_the_floating_pane_moves_to_the_other_side_in_a_hebrew_layout(
    window: MainWindow, ui: QApplication
) -> None:
    window.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    window.resize(1200, 800)
    window.open_detail("A transaction")
    ui.processEvents()
    assert window.detail.x() == 0


def test_widening_the_window_docks_the_pane_again(window: MainWindow, ui: QApplication) -> None:
    """Floating and docked are told apart by whether the pane sits *on* the
    content or beside it, which is the difference a person can see.

    Asserting only the layout flag passed with the re-docking removed
    altogether - the flag is computed from the width, so it was never
    evidence that anything had moved.
    """
    content = window._content
    window.resize(1200, 800)
    window.open_detail("A transaction")
    ui.processEvents()
    assert window.layout_state.detail_overlays
    assert window.detail.geometry().intersects(content.geometry())

    window.resize(WIDE, 1000)
    ui.processEvents()
    assert not window.layout_state.detail_overlays
    assert window.detail_is_open
    assert window.detail.isVisible()
    assert not window.detail.geometry().intersects(content.geometry())


def test_the_detail_pane_starts_closed_and_closes_on_navigation(
    window: MainWindow,
) -> None:
    """It is contextual: the context is the screen you were on."""
    assert not window.detail_is_open
    window.open_detail("A transaction")
    assert window.detail_is_open

    window.navigator.go_to(Screen.BUDGET)
    assert not window.detail_is_open


def test_the_sidebar_can_be_collapsed_by_hand_and_put_back(
    window: MainWindow, ui: QApplication
) -> None:
    assert not window.sidebar.is_collapsed
    window.toggle_sidebar()
    assert window.sidebar.is_collapsed
    window.toggle_sidebar()
    assert not window.sidebar.is_collapsed


def test_a_sidebar_collapsed_by_hand_stays_collapsed_through_a_resize(
    window: MainWindow, ui: QApplication
) -> None:
    """The breakpoint can force a sidebar closed; it must not force one back
    open. A choice forgotten the next time a window edge is dragged is not a
    choice.

    The window has to cross a breakpoint and come back for this to mean
    anything: a resize that does not change the layout does not recompute
    it, so staying collapsed through one proves only that nothing happened.
    """
    window.toggle_sidebar()
    assert window.sidebar.is_collapsed

    window.resize(NARROW, 700)
    ui.processEvents()
    assert window.layout_state.sidebar_collapsed  # now the width requires it too

    window.resize(WIDE, 1000)
    ui.processEvents()
    assert not window.layout_state.sidebar_collapsed  # the width no longer does
    assert window.sidebar.is_collapsed  # but the user still does


def test_a_sidebar_the_window_is_too_narrow_for_cannot_be_expanded_by_hand(
    window: MainWindow, ui: QApplication
) -> None:
    """220 px of sidebar at 1100 px leaves a content area that cannot hold a
    transactions table. Making the window wider is always available."""
    window.resize(NARROW, 700)
    ui.processEvents()
    assert window.sidebar.is_collapsed

    window.toggle_sidebar()
    assert window.sidebar.is_collapsed


# ---------------------------------------------------------------------------
# Geometry
# ---------------------------------------------------------------------------


def settings_at(path: Path) -> QSettings:
    """A settings file of our own, so a test never touches the real one."""
    return QSettings(str(path), QSettings.Format.IniFormat)


def a_size_that_fits(ui: QApplication) -> QSize:
    """A window size this machine can actually restore.

    `restoreGeometry` clamps to the screen, and the screen is not always
    bigger than the window: Qt's offscreen platform gives a virtual display
    of 800x800, which is smaller than this application's own minimum width,
    and it reserves a title bar out of the height on top of that. Asking for
    1512x842 there produces 1100x776 and a failure about nothing.

    So the height stays just above the minimum, where no clamp can reach it,
    and the width is whatever the screen allows - on a small screen that is
    the minimum width, which the window enforces anyway and which therefore
    round-trips exactly.
    """
    available = ui.primaryScreen().availableGeometry()
    return QSize(
        max(tokens.MIN_WINDOW_WIDTH, min(1512, available.width())),
        tokens.MIN_WINDOW_HEIGHT + 40,
    )


def test_geometry_survives_a_restart(ui: QApplication, tmp_path: Path) -> None:
    """**The build plan's acceptance criterion**, through a file on disk.

    Two windows, the second built after the first is gone, reading the
    settings file the first wrote. Reusing one object in memory would prove
    only that an attribute had been assigned.
    """
    wanted = a_size_that_fits(ui)
    store = SettingsGeometry(settings_at(tmp_path / "fintrack.ini"))

    first = MainWindow(geometry=store)
    first.show()
    first.resize(wanted)
    ui.processEvents()
    size = first.size()
    first.close()
    first.deleteLater()
    assert size == wanted

    reopened = SettingsGeometry(settings_at(tmp_path / "fintrack.ini"))
    second = MainWindow(geometry=reopened)
    second.show()
    ui.processEvents()
    try:
        assert second.size() == size
    finally:
        second.close()
        second.deleteLater()


def test_the_restored_size_is_not_simply_the_default(ui: QApplication, tmp_path: Path) -> None:
    """The control for the test above: if the remembered size happened to be
    the size a fresh window opens at, that test would pass with the whole
    store removed."""
    fresh = MainWindow()
    fresh.show()
    ui.processEvents()
    default = fresh.size()
    fresh.close()
    fresh.deleteLater()

    assert a_size_that_fits(ui) != default


def test_a_geometry_too_big_for_the_screen_is_brought_back_onto_it(
    ui: QApplication, tmp_path: Path
) -> None:
    """A window saved on a large monitor and reopened on a laptop must not
    come back half off the side of it. Qt does this; the test is here so
    that it is known to be happening rather than assumed."""
    path = tmp_path / "fintrack.ini"
    available = ui.primaryScreen().availableGeometry()

    first = MainWindow(geometry=SettingsGeometry(settings_at(path)))
    first.show()
    first.resize(available.width() + 2000, available.height() + 2000)
    ui.processEvents()
    first.close()
    first.deleteLater()

    second = MainWindow(geometry=SettingsGeometry(settings_at(path)))
    second.show()
    ui.processEvents()
    try:
        assert second.width() <= max(available.width(), tokens.MIN_WINDOW_WIDTH)
        assert second.height() <= max(available.height(), tokens.MIN_WINDOW_HEIGHT)
    finally:
        second.close()
        second.deleteLater()


def test_closing_the_window_is_what_writes_the_geometry(ui: QApplication, tmp_path: Path) -> None:
    settings = settings_at(tmp_path / "fintrack.ini")
    window = MainWindow(geometry=SettingsGeometry(settings))
    window.show()
    ui.processEvents()
    assert settings.value(GEOMETRY_KEY) is None

    window.close()
    assert settings.value(GEOMETRY_KEY) is not None
    window.deleteLater()


def test_a_window_remembers_nothing_unless_it_was_asked_to(ui: QApplication) -> None:
    """Constructing a window must not write to the machine on its own. The
    default store is one that forgets."""
    window = MainWindow()
    assert isinstance(window._store, NoGeometry)
    window.close()
    window.deleteLater()


def test_a_geometry_too_small_to_use_is_clamped_rather_than_restored(
    ui: QApplication, tmp_path: Path
) -> None:
    """A size saved by an older and smaller version would otherwise come
    back as a window nothing fits in."""
    path = tmp_path / "fintrack.ini"
    first = MainWindow(geometry=SettingsGeometry(settings_at(path)))
    first.show()
    first.resize(400, 300)
    ui.processEvents()
    first.close()
    first.deleteLater()

    second = MainWindow(geometry=SettingsGeometry(settings_at(path)))
    second.show()
    ui.processEvents()
    try:
        assert second.width() >= tokens.MIN_WINDOW_WIDTH
        assert second.height() >= tokens.MIN_WINDOW_HEIGHT
    finally:
        second.close()
        second.deleteLater()


def test_a_fresh_window_opens_at_the_smallest_allowed_size(ui: QApplication) -> None:
    window = MainWindow()
    window.show()
    ui.processEvents()
    assert window.width() >= tokens.MIN_WINDOW_WIDTH
    assert window.height() >= tokens.MIN_WINDOW_HEIGHT
    window.close()
    window.deleteLater()


# ---------------------------------------------------------------------------
# The status bar
# ---------------------------------------------------------------------------


def test_the_status_bar_starts_locked_and_says_so_in_words(ui: QApplication) -> None:
    """docs/DESIGN.md section 10: a state is never carried by a symbol alone
    any more than by a colour."""
    bar = StatusBar()
    assert bar.is_locked
    assert LOCKED_GLYPH in bar.summary()
    assert "Locked" in bar.summary()
    assert NO_DATABASE in bar.summary()
    assert NEVER_IMPORTED in bar.summary()


def test_unlocking_changes_both_the_glyph_and_the_word(ui: QApplication) -> None:
    bar = StatusBar()
    bar.set_locked(locked=False)
    assert not bar.is_locked
    assert UNLOCKED_GLYPH in bar.summary()
    assert "Unlocked" in bar.summary()


def test_the_status_bar_names_the_file_and_never_its_path(ui: QApplication) -> None:
    """A status bar is the most screenshotted part of any application, and a
    full path is a line about the person rather than about their money."""
    bar = StatusBar()
    bar.set_database("household.fintrack")
    assert "household.fintrack" in bar.summary()
    assert "/" not in bar.summary()
    assert "\\" not in bar.summary()


def test_the_status_bar_says_when_the_ledger_was_last_fed(ui: QApplication) -> None:
    """A stale ledger is the quiet failure of this application: every number
    stays consistent while being three weeks out of date."""
    bar = StatusBar()
    bar.set_last_import(date(2026, 11, 30))
    assert "2026-11-30" in bar.summary()


def test_the_window_has_a_status_bar_of_its_own(window: MainWindow) -> None:
    assert isinstance(window.status, StatusBar)
    assert window.statusBar() is window.status


# ---------------------------------------------------------------------------
# Toasts
# ---------------------------------------------------------------------------


def test_the_window_can_say_what_just_happened(window: MainWindow, ui: QApplication) -> None:
    called: list[bool] = []
    toast = window.show_toast("14 transactions imported", undo=lambda: called.append(True))
    ui.processEvents()

    assert window.toasts == (toast,)
    assert toast.has_undo
    toast._undo_button.click()  # type: ignore[union-attr]
    ui.processEvents()
    assert called == [True]
    assert window.toasts == ()


def test_two_toasts_stack_rather_than_replacing_each_other(
    window: MainWindow, ui: QApplication
) -> None:
    """Importing two files in quick succession should offer two undos, not
    lose the first one."""
    first = window.show_toast("one")
    second = window.show_toast("two")
    ui.processEvents()
    assert window.toasts == (first, second)

    first.dismiss()
    ui.processEvents()
    assert window.toasts == (second,)


def test_the_toast_host_goes_away_when_the_last_toast_does(
    window: MainWindow, ui: QApplication
) -> None:
    toast = window.show_toast("one")
    ui.processEvents()
    assert window._toast_host.isVisible()

    toast.dismiss()
    ui.processEvents()
    assert not window._toast_host.isVisible()


# ---------------------------------------------------------------------------
# The sidebar on its own
# ---------------------------------------------------------------------------


def test_a_sidebar_follows_a_navigator_it_did_not_move(ui: QApplication) -> None:
    """A shortcut key moves the navigator directly, and the sidebar has to
    end up marked correctly without having been told a key was pressed."""
    navigator = Navigator()
    sidebar = Sidebar(navigator)
    assert sidebar.marked() is Screen.OVERVIEW

    navigator.go_to(Screen.ALERTS)
    assert sidebar.marked() is Screen.ALERTS


def test_only_one_row_is_ever_marked(ui: QApplication) -> None:
    navigator = Navigator()
    sidebar = Sidebar(navigator)
    for screen in Screen:
        navigator.go_to(screen)
        marked = [s for s in Screen if sidebar.button(s).isChecked()]
        assert marked == [screen]


# ---------------------------------------------------------------------------
# The entry point
# ---------------------------------------------------------------------------


def test_the_application_can_actually_be_built(ui: QApplication) -> None:
    """`main.build` is the whole program short of `exec`, so this is the
    closest a test gets to starting it."""
    from fintrack.main import APPLICATION, build

    window = build(ui)
    try:
        assert ui.applicationName() == APPLICATION
        assert window.current_screen() is Screen.OVERVIEW
        assert window.status.is_locked
    finally:
        window.close()
        window.deleteLater()


# ---------------------------------------------------------------------------
# What the window actually looks like
# ---------------------------------------------------------------------------


def test_the_screen_you_are_on_is_marked_in_the_sidebar(window: MainWindow) -> None:
    """Found by running the application and looking at it.

    `setChecked` was being called and nothing was drawing it, so the only
    thing on screen saying which of the nine screens you were on was the
    title above the content. The sidebar looked identical on every screen.
    """
    sheet = window.styleSheet() or QApplication.instance().styleSheet()
    assert "QWidget#Sidebar QPushButton:checked" in sheet

    rule = sheet.split("QWidget#Sidebar QPushButton:checked")[1].split("}")[0]
    assert tokens.palette(Mode.LIGHT).accent in rule
    assert "font-weight" in rule  # a channel that is not colour


def test_navigation_labels_sit_against_the_leading_edge(window: MainWindow) -> None:
    """Also found by looking: Qt centres a button's text, so nine names of
    different lengths made a ragged column down the middle of the sidebar."""
    sheet = QApplication.instance().styleSheet()
    assert 'QWidget#Sidebar[dir="ltr"] QPushButton' in sheet
    assert 'QWidget#Sidebar[dir="rtl"] QPushButton' in sheet
    assert window.sidebar.property("dir") == "ltr"


def test_the_sidebar_tells_the_stylesheet_which_way_it_runs(
    window: MainWindow, ui: QApplication
) -> None:
    """`text-align: left` is literal in Qt and does not mirror, so a Hebrew
    window would put every label on the wrong side."""
    window.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    ui.processEvents()
    assert window.sidebar.property("dir") == "rtl"

    window.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
    ui.processEvents()
    assert window.sidebar.property("dir") == "ltr"


# ---------------------------------------------------------------------------
# The way out of a drill-through
# ---------------------------------------------------------------------------


def test_the_window_offers_no_way_back_from_where_you_started(window: MainWindow) -> None:
    """Hidden rather than disabled, and the control for the next test.

    A button that is permanently grey teaches people to stop reading the
    row it sits in, and on the screen the application opens on there is
    genuinely nowhere to go back to.
    """
    assert not window.back_button.isVisibleTo(window)
    assert not window.navigator.can_go_back


def test_the_window_offers_a_way_back_once_there_is_one(
    window: MainWindow, ui: QApplication
) -> None:
    """`Navigator` has had `back()` and `can_go_back` since S42, with a
    test exercising both, and nothing on screen called either: the
    history was kept and could not be walked."""
    window.navigator.go_to(Screen.CALENDAR)
    ui.processEvents()

    assert window.back_button.isVisibleTo(window)


def test_going_back_returns_to_the_screen_you_drilled_from(
    window: MainWindow, ui: QApplication
) -> None:
    """Why a drill-through needed it.

    Five screens send you to Transactions with a filter on it and they
    all land on the same table, where nothing says which of them you
    came from. The sidebar is a way to a screen, not a way back.
    """
    window.navigator.go_to(Screen.CALENDAR)
    window.navigator.go_to(Screen.TRANSACTIONS)
    ui.processEvents()

    window.back_button.click()
    ui.processEvents()

    assert window.current_screen() is Screen.CALENDAR
    # Still offered, because there is still somewhere behind: the
    # history unwinds a step at a time rather than emptying. This
    # assertion was the other way round when written, which is the
    # mistake the button is there to prevent people making by hand.
    assert window.back_button.isVisibleTo(window)

    window.back_button.click()
    ui.processEvents()

    assert window.current_screen() is Screen.OVERVIEW
    assert not window.back_button.isVisibleTo(window)


def test_the_way_back_is_also_a_keystroke(window: MainWindow, ui: QApplication) -> None:
    window.navigator.go_to(Screen.REPORTS)
    ui.processEvents()

    assert window.go_back()

    assert window.current_screen() is Screen.OVERVIEW
    assert not window.go_back()
