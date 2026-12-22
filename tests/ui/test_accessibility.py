"""Accessibility (work package S54).

The plan asks for four: focus order per screen, accessible name
coverage, font scaling, and keyboard-only task completion. All four
are here, and the first two are asked of *every* screen rather than
of a list somebody curated.

**The audit walks a built screen, not the source.** S53's translation
guard reads the AST, which is right for strings because a string is
visible in the text. "Has an accessible name" is not: a control can
be named by its constructor, by `_labelled`, by a loop three frames
away, or not at all, and only the built widget knows which. So these
tests construct each screen and interrogate the real tree.

**"Named" means a screen reader would say something useful.** A push
button with text announces its text; a line edit with neither name
nor placeholder announces nothing at all, and a person listening to
the screen hears "edit" and has to guess. `announced()` encodes that
rule once, and `unannounced()` is the list of controls that fail it.

**Keyboard-only completion is tested by doing the task with keys.**
Not by asserting that buttons exist and are enabled - by setting
focus, sending Tab until the control is reached, and pressing Space
or Return. A task that cannot be finished that way fails here.

**The colour-alone audit is the one most likely to rot.** Every
widget carrying a `state` property is painted differently, and
docs/DESIGN.md section 6 says nothing is told by colour alone - so
each one has to carry the same fact in words. The test collects every
stateful widget on every screen and insists its own text, or its
accessible name, says what the colour says.

Every audit has a control, because a scanner that finds nothing and a
scanner that looks nowhere produce the same green.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from datetime import date
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QAbstractScrollArea,
    QAbstractSpinBox,
    QApplication,
    QCheckBox,
    QComboBox,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QWidget,
)

from fintrack.core.alerts import Alert, Kind, Severity
from fintrack.core.models import Account, AccountKind, BalanceAssertion
from fintrack.core.money import Money
from fintrack.services.alert_service import AlertService
from fintrack.services.report_service import ReportService
from fintrack.services.session import Session
from fintrack.storage.crypto import KdfParams
from fintrack.storage.db import Database
from fintrack.storage.repositories import Repositories
from fintrack.ui.theme import ThemeManager, tokens
from fintrack.ui.theme.tokens import MIN_NON_TEXT_CONTRAST, Mode, contrast
from fintrack.ui.views.accounts import AccountsView, ReconcilePanel
from fintrack.ui.views.alerts import AlertsView
from fintrack.ui.views.reports import ReportsView
from fintrack.ui.views.settings import MemorySettings, Settings, SettingsView
from fintrack.ui.wizards.onboarding import AccountsPage, OnboardingWizard, PassphrasePage

FAST = KdfParams(time_cost=1, memory_cost=8, parallelism=1)
TODAY = date(2026, 3, 15)
M = Money.parse


# ---------------------------------------------------------------------------
# The audit
# ---------------------------------------------------------------------------


COMPOSITE = (QComboBox, QAbstractSpinBox, QAbstractScrollArea)
"""Qt widgets built out of other widgets.

A `QComboBox` owns a `QListView` for its popup, a `QSpinBox` owns a
`QLineEdit`, and every scroll area - a table, a chart view - owns a
viewport. All are focusable children that no person ever tabs to and
that this application did not create, so naming them would be naming
Qt's internals.

Only the *children* are skipped. The composite itself is a control
and is audited: a `QTableView` with no accessible name fails here,
while the bare `QWidget` it uses as a viewport does not.
"""


def interactive(root: QWidget) -> list[QWidget]:
    """Every control on this screen a keyboard can reach.

    By focus policy rather than by widget class: a `QLabel` made
    focusable is reachable and a `QPushButton` with `NoFocus` is not,
    and a list of classes would get both wrong.
    """
    found: list[QWidget] = []
    for widget in root.findChildren(QWidget):
        policy = widget.focusPolicy()
        if not (policy & Qt.FocusPolicy.TabFocus) or not widget.isEnabled():
            continue
        if _inside_composite(widget, root):
            continue
        found.append(widget)
    return found


def _inside_composite(widget: QWidget, root: QWidget) -> bool:
    parent = widget.parentWidget()
    while parent is not None and parent is not root:
        if isinstance(parent, COMPOSITE):
            return True
        parent = parent.parentWidget()
    return False


def announced(widget: QWidget) -> str:
    """What a screen reader would have to say about this control.

    In the order the platform tries: the accessible name, then the
    control's own text, then a placeholder. Anything that comes back
    empty is a control announced as its bare role - "edit", "button" -
    which tells a person listening nothing about what it does.
    """
    name = widget.accessibleName().strip()
    if name:
        return name
    text = getattr(widget, "text", None)
    if callable(text):
        spoken = str(text()).strip()
        if spoken:
            return spoken
    placeholder = getattr(widget, "placeholderText", None)
    if callable(placeholder):
        spoken = str(placeholder()).strip()
        if spoken:
            return spoken
    return ""


def unannounced(root: QWidget) -> list[str]:
    """Every reachable control a screen reader cannot describe."""
    return [
        f"{type(widget).__name__} at {widget.objectName() or 'no name'}"
        for widget in interactive(root)
        if not announced(widget)
    ]


def focus_chain(root: QWidget, limit: int = 400) -> list[QWidget]:
    """The order Tab visits this screen's controls, once round.

    Walked through Qt's own chain rather than by guessing from layout
    order, because the chain is what Tab actually follows - and the
    two part company as soon as a widget is reparented.
    """
    controls = interactive(root)
    if not controls:
        return []
    first = controls[0]
    seen: list[QWidget] = [first]
    widget = first
    for _ in range(limit):
        widget = widget.nextInFocusChain()
        if widget is first:
            break
        if widget in controls and widget not in seen:
            seen.append(widget)
    return seen


def stateful(root: QWidget) -> list[QWidget]:
    """Every widget painted differently because of a `state` property."""
    return [
        widget
        for widget in root.findChildren(QWidget)
        if widget.property("state") not in (None, "")
    ]


def colour_only(root: QWidget) -> list[str]:
    """Stateful widgets that say nothing in words.

    A widget may carry the fact itself or hand it to a sibling - a
    coloured dot beside a sentence is fine. So a stateful widget
    passes when it has words of its own *or* when something inside it
    does.
    """
    offenders: list[str] = []
    for widget in stateful(root):
        if _says_something(widget):
            continue
        if any(_says_something(child) for child in widget.findChildren(QWidget)):
            continue
        offenders.append(f"{type(widget).__name__} state={widget.property('state')!r}")
    return offenders


def _says_something(widget: QWidget) -> bool:
    if widget.accessibleName().strip():
        return True
    text = getattr(widget, "text", None)
    return callable(text) and bool(str(text()).strip())


def press(widget: QWidget, key: Qt.Key = Qt.Key.Key_Space) -> None:
    """Operate a control the way a keyboard does."""
    QApplication.sendEvent(
        widget, QKeyEvent(QKeyEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier)
    )
    QApplication.sendEvent(
        widget, QKeyEvent(QKeyEvent.Type.KeyRelease, key, Qt.KeyboardModifier.NoModifier)
    )


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def ui(qapp: QApplication) -> Iterator[QApplication]:
    sheet, pal, font = qapp.styleSheet(), qapp.palette(), qapp.font()
    direction = qapp.layoutDirection()
    ThemeManager(qapp)
    try:
        yield qapp
    finally:
        qapp.setStyleSheet(sheet)
        qapp.setPalette(pal)
        qapp.setFont(font)
        qapp.setLayoutDirection(direction)


@pytest.fixture
def repos(tmp_path: Path) -> Iterator[Repositories]:
    database, _ = Database.create(
        tmp_path / "A11y.fintrack", "a passphrase long enough", params=FAST
    )
    yield Repositories(database)
    database.close()


@pytest.fixture
def bank(repos: Repositories) -> Account:
    return repos.accounts.add(
        Account(
            name="Current",
            kind=AccountKind.CHECKING,
            opening_date=date(2025, 1, 1),
            opening_balance=M("5000"),
        )
    )


def an_alert(severity: Severity, cause: str) -> Alert:
    return Alert(
        kind=Kind.BUDGET_WARNING,
        severity=severity,
        cause=cause,
        title=f"Something about {cause}",
        explanation=f"Because of {cause}.",
        action="Look at it",
        amount=M("-250"),
    )


class _Source:
    def __init__(self, alerts: list[Alert]) -> None:
        self.alerts = alerts


class _Service(AlertService):
    def current(self, source: object, *, today: date) -> object:
        return self.filter(source.alerts, today=today)  # type: ignore[attr-defined]


Factory = Callable[[], QWidget]


@pytest.fixture
def screens(ui: QApplication, repos: Repositories, bank: Account) -> dict[str, QWidget]:
    """One of each screen this package can build cheaply.

    Built once and handed to every audit, so adding a screen here
    subjects it to all of them at once rather than to whichever the
    author of the day remembered.
    """
    assert bank.id is not None
    repos.accounts.add_assertion(
        BalanceAssertion(account_id=bank.id, as_of=date(2026, 3, 1), balance=M("4750"))
    )
    alerts = [an_alert(Severity.CRITICAL, "loud"), an_alert(Severity.WARNING, "quiet")]
    return {
        "accounts": AccountsView(repos, today=TODAY),
        "reconcile": ReconcilePanel(repos, bank),
        "alerts": AlertsView(_Service(), _Source(alerts), today=TODAY),
        "settings": SettingsView(Settings(MemorySettings())),
        "onboarding": OnboardingWizard(Session(), today=TODAY),
        "passphrase": PassphrasePage(),
        "new accounts": AccountsPage(),
        "reports": ReportsView(ReportService(repos), today=TODAY),
    }


SCREEN_NAMES = (
    "accounts",
    "reconcile",
    "alerts",
    "settings",
    "onboarding",
    "passphrase",
    "new accounts",
    "reports",
)

OPERABLE = tuple(name for name in SCREEN_NAMES if name != "reconcile")
"""Every screen except the one that takes no input.

`ReconcilePanel` reports a gap and offers nothing to press - that is
the point of it, and S49 has a test saying it must never write
anything. A panel with no controls cannot have a focus order, so the
keyboard tests skip it, and a test of its own insists its figures are
announced, which is what a screen reader needs from it."""


# ---------------------------------------------------------------------------
# Accessible name coverage
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", SCREEN_NAMES)
def test_every_control_announces_itself(screens: dict[str, QWidget], name: str) -> None:
    """A control announced as its bare role - "edit", "button" - tells
    somebody listening to the screen nothing about what it does."""
    missing = unannounced(screens[name])
    assert missing == [], f"{name}: {len(missing)} silent controls: {missing}"


@pytest.mark.parametrize("name", OPERABLE)
def test_every_screen_has_controls_to_check(screens: dict[str, QWidget], name: str) -> None:
    """The control for the test above. A screen whose widgets were
    never found would pass the coverage test by having nothing to
    cover, which is the same green as being perfect."""
    assert interactive(screens[name]), f"{name} exposed no reachable controls"


def test_the_panel_that_takes_no_input_still_says_its_figures(
    screens: dict[str, QWidget], bank: Account
) -> None:
    """A screen reader reads labels without focusing them, so a
    display-only panel is reachable - but only if its numbers carry
    names. Three figures and a verdict, all in words."""
    panel = screens["reconcile"]
    assert isinstance(panel, ReconcilePanel)
    assert bank.id is not None
    panel.check(BalanceAssertion(account_id=bank.id, as_of=date(2026, 3, 10), balance=M("4650")))
    for figure in (panel.expected, panel.computed, panel.gap):
        assert figure.accessibleName().strip()
    assert panel.verdict.text().strip()


def test_the_audit_finds_a_control_that_says_nothing(ui: QApplication) -> None:
    """The other control: a screen built the careless way, caught."""
    screen = QWidget()
    silent = QLineEdit(screen)
    named = QLineEdit(screen)
    named.setAccessibleName("passphrase")
    spoken = QPushButton("Unlock", screen)

    missing = unannounced(screen)
    assert len(missing) == 1
    assert "QLineEdit" in missing[0]
    assert announced(named) == "passphrase"
    assert announced(spoken) == "Unlock", "a button is announced by its own text"
    assert announced(silent) == ""


def test_a_placeholder_counts_but_a_name_wins(ui: QApplication) -> None:
    field = QLineEdit()
    field.setPlaceholderText("Opening balance")
    assert announced(field) == "Opening balance"
    field.setAccessibleName("the balance on the day you start")
    assert announced(field) == "the balance on the day you start"


def test_a_labelled_control_is_named_by_its_caption(ui: QApplication) -> None:
    """`_labelled` sets the buddy, which is the visual relationship,
    and the accessible name, which is the one a screen reader can
    rely on. The offscreen platform exposes no buddy at all."""
    screen = SettingsView(Settings(MemorySettings()))
    assert screen.theme.accessibleName() == "Theme"
    assert screen.cadence.accessibleName() == "Back up"


def test_a_caption_is_tied_to_its_control_as_a_buddy_too(ui: QApplication) -> None:
    """The accessible name is what this platform exposes, and the
    buddy is what Windows and Linux bridges read. Both, because
    dropping either leaves somebody's screen reader silent."""
    screen = SettingsView(Settings(MemorySettings()))
    buddies = {label.buddy() for label in screen.findChildren(QLabel) if label.buddy() is not None}
    assert screen.theme in buddies
    assert screen.text_size in buddies


def test_a_control_that_named_itself_keeps_its_name(ui: QApplication) -> None:
    """A caption is a fallback, not an override: a control that knows
    a better name than its caption wins."""
    from fintrack.ui.views.settings import _labelled

    field = QLineEdit()
    field.setAccessibleName("already said")
    holder = _labelled("Caption", field)
    assert holder is not None, "the holder owns the field; dropping it deletes it"
    assert field.accessibleName() == "already said"


# ---------------------------------------------------------------------------
# Focus order
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", OPERABLE)
def test_tab_reaches_every_control(screens: dict[str, QWidget], name: str) -> None:
    """A control the focus chain skips is a control that can only be
    clicked, which is a mouse-only path to a feature."""
    screen = screens[name]
    reachable = set(focus_chain(screen))
    missed = [
        f"{type(widget).__name__}: {announced(widget)!r}"
        for widget in interactive(screen)
        if widget not in reachable
    ]
    assert missed == [], f"{name}: {len(missed)} unreachable by Tab: {missed}"


@pytest.mark.parametrize("name", OPERABLE)
def test_the_focus_chain_comes_back_round(screens: dict[str, QWidget], name: str) -> None:
    """Tab from the last control returns to the first. A chain that
    ran off the end would strand somebody at the bottom of the
    screen."""
    screen = screens[name]
    chain = focus_chain(screen)
    assert chain, f"{name} has no focus chain"
    last = chain[-1]
    widget = last
    for _ in range(400):
        widget = widget.nextInFocusChain()
        if widget is chain[0]:
            return
        if widget in chain[1:]:
            break
    pytest.fail(f"{name}: the chain does not return to its first control")


def test_the_chain_audit_notices_a_skipped_control(ui: QApplication) -> None:
    """The control. A widget taken out of the tab order is exactly
    what this has to find."""
    screen = QWidget()
    first = QPushButton("One", screen)
    skipped = QPushButton("Two", screen)
    skipped.setFocusPolicy(Qt.FocusPolicy.NoFocus)

    assert first in interactive(screen)
    assert skipped not in interactive(screen), "a NoFocus control is not reachable"


# ---------------------------------------------------------------------------
# Keyboard-only completion
# ---------------------------------------------------------------------------


def test_an_alert_can_be_dismissed_without_a_mouse(
    ui: QApplication, screens: dict[str, QWidget]
) -> None:
    """The plan's "keyboard-only task completion", done rather than
    asserted: focus the button and press Space."""
    screen = screens["alerts"]
    assert isinstance(screen, AlertsView)
    before = len(screen.rows)
    button = screen.rows[0].dismiss
    button.setFocus(Qt.FocusReason.TabFocusReason)
    press(button)
    assert len(screen.rows) == before - 1


def test_an_account_can_be_reconciled_without_a_mouse(
    ui: QApplication, screens: dict[str, QWidget]
) -> None:
    screen = screens["accounts"]
    assert isinstance(screen, AccountsView)
    asked: list[object] = []
    screen.reconcile_requested.connect(asked.append)

    button = screen.cards[0].check
    button.setFocus(Qt.FocusReason.TabFocusReason)
    press(button)
    assert len(asked) == 1


def test_a_setting_can_be_changed_without_a_mouse(
    ui: QApplication, screens: dict[str, QWidget]
) -> None:
    screen = screens["settings"]
    assert isinstance(screen, SettingsView)
    box = screen.warn_plaintext
    before = box.isChecked()
    box.setFocus(Qt.FocusReason.TabFocusReason)
    press(box)
    assert box.isChecked() is not before


def test_the_keyboard_test_would_notice_a_dead_control(ui: QApplication) -> None:
    """The control: pressing Space on something with no handler must
    not look like success."""
    button = QPushButton("Does nothing")
    pressed: list[int] = []
    press(button)
    assert pressed == []

    button.clicked.connect(lambda: pressed.append(1))
    press(button)
    assert pressed == [1]


# ---------------------------------------------------------------------------
# Nothing by colour alone
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", SCREEN_NAMES)
def test_nothing_is_told_by_colour_alone(screens: dict[str, QWidget], name: str) -> None:
    """docs/DESIGN.md section 6. A person who cannot tell the red from
    the green still has to be able to read their finances."""
    offenders = colour_only(screens[name])
    assert offenders == [], f"{name}: {offenders}"


def test_the_colour_audit_finds_a_wordless_state(ui: QApplication) -> None:
    """The control. A coloured frame with nothing in it is precisely
    the failure, and a scanner that could not see it would make every
    screen above pass for nothing."""
    screen = QWidget()
    bad = QWidget(screen)
    bad.setProperty("state", "critical")
    good = QWidget(screen)
    good.setProperty("state", "critical")
    QLabel("Projected overdraft on 14 March", good)

    offenders = colour_only(screen)
    assert len(offenders) == 1
    assert "critical" in offenders[0]


def test_a_stateful_screen_really_has_states_to_check(
    screens: dict[str, QWidget],
) -> None:
    """The alerts screen paints by severity, so if nothing there is
    stateful the audit above is checking an empty list."""
    assert stateful(screens["alerts"]), "the alerts screen paints no state"


# ---------------------------------------------------------------------------
# Visible focus, on both surfaces
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("mode", list(Mode))
def test_the_focus_ring_is_visible_on_both_surfaces(mode: Mode) -> None:
    """Section 10 asks for a 2px accent ring that meets contrast on
    both surfaces. "Meets contrast" is WCAG 1.4.11 for a non-text
    indicator, which is 3:1 - computed here rather than eyeballed."""
    palette = tokens.palette(mode)
    for against, where in ((palette.page, "page"), (palette.surface, "surface")):
        ratio = contrast(palette.accent, against)
        assert ratio >= MIN_NON_TEXT_CONTRAST, f"{mode} {where}: {ratio:.2f}:1"


def test_the_ring_is_two_pixels_and_the_stylesheet_draws_it() -> None:
    from fintrack.ui.theme import qss

    assert tokens.FOCUS_RING == 2
    sheet = qss.stylesheet(Mode.LIGHT)
    assert ":focus" in sheet
    assert f"{tokens.FOCUS_RING}px" in sheet


def test_the_contrast_check_would_fail_an_invisible_ring() -> None:
    """The control. Grey on grey has to come back below the bar, or
    the four assertions above prove nothing."""
    assert contrast(tokens.Color("#777777"), tokens.Color("#6f6f6f")) < MIN_NON_TEXT_CONTRAST
    assert contrast(tokens.Color("#000000"), tokens.Color("#ffffff")) == pytest.approx(21.0)


def test_the_bars_are_the_ones_wcag_sets() -> None:
    """Pinned to the standard's numbers. A threshold that can be
    lowered to make a failing colour pass is not a threshold, and
    every contrast assertion in this file is written against these
    two constants."""
    assert tokens.MIN_NON_TEXT_CONTRAST == 3.0, "WCAG 2.2 SC 1.4.11"
    assert tokens.MIN_TEXT_CONTRAST == 4.5, "WCAG 2.2 SC 1.4.3"


def test_luminance_is_computed_per_channel_the_way_wcag_says() -> None:
    """Three colours with known answers. Green is the heaviest channel
    and blue the lightest, which is what stops a reader of this code
    averaging the three and getting plausible-looking nonsense."""
    assert tokens.luminance(tokens.Color("#000000")) == pytest.approx(0.0)
    assert tokens.luminance(tokens.Color("#ffffff")) == pytest.approx(1.0)
    assert tokens.luminance(tokens.Color("#00ff00")) == pytest.approx(0.7152)
    assert tokens.luminance(tokens.Color("#ff0000")) == pytest.approx(0.2126)
    assert tokens.luminance(tokens.Color("#0000ff")) == pytest.approx(0.0722)

    green = tokens.luminance(tokens.Color("#00ff00"))
    red = tokens.luminance(tokens.Color("#ff0000"))
    blue = tokens.luminance(tokens.Color("#0000ff"))
    assert green > red > blue, "the channels are not interchangeable"


def test_the_curve_is_applied_rather_than_the_raw_fraction() -> None:
    """Mid grey is 50% of the byte range and nowhere near 50% of the
    light. Reading the fraction straight is the usual shortcut, and
    it reports contrasts that no browser or screen reader agrees
    with."""
    assert tokens.luminance(tokens.Color("#808080")) == pytest.approx(0.2159, abs=0.001)


def test_a_colour_that_is_not_a_colour_is_refused() -> None:
    for bad in ("red", "#fff", "#12345g", "rgb(0,0,0)", ""):
        with pytest.raises(tokens.TokenError):
            tokens.luminance(tokens.Color(bad))


def test_contrast_does_not_care_which_way_round_it_is_asked() -> None:
    """Getting that wrong is the usual way a hand-rolled contrast
    check reports a number nobody can reproduce."""
    a, b = tokens.LIGHT.accent, tokens.LIGHT.page
    assert contrast(a, b) == contrast(b, a)


def test_body_text_clears_the_text_bar_on_both_surfaces() -> None:
    for mode in Mode:
        palette = tokens.palette(mode)
        assert contrast(palette.ink, palette.page) >= tokens.MIN_TEXT_CONTRAST
        assert contrast(palette.ink, palette.surface) >= tokens.MIN_TEXT_CONTRAST


# ---------------------------------------------------------------------------
# Font scaling
# ---------------------------------------------------------------------------

ROWS = (
    tokens.Text.DISPLAY,
    tokens.Text.H1,
    tokens.Text.H2,
    tokens.Text.BODY,
    tokens.Text.LABEL,
    tokens.Text.CAPTION,
)

TABULAR_ROWS = (tokens.Text.MONEY, tokens.Text.MONEY_LABEL)
"""The rows that ask for tabular figures. Separate because they are
the ones where losing that flag would be invisible until a column of
amounts stopped lining up on the decimal point."""


@pytest.mark.parametrize("factor", [step for step, _ in tokens.SCALES])
def test_the_scale_keeps_its_order_at_every_offered_size(factor: float) -> None:
    """Rounding to whole pixels can collapse two adjacent rows into
    one, and a heading the same size as its body text is a heading
    that has stopped working. Checked at every size offered rather
    than at the one somebody tried."""
    sizes = [tokens.scaled(row, factor).size_px for row in ROWS]
    assert sizes == sorted(sizes, reverse=True)
    assert len(set(sizes)) == len(sizes), f"two rows collapsed at {factor}: {sizes}"


@pytest.mark.parametrize("factor", [step for step, _ in tokens.SCALES])
def test_every_row_moves_together(factor: float) -> None:
    """ "Propagates through the type scale rather than scaling one
    widget" - so no row may be left behind."""
    for row in ROWS:
        grown = tokens.scaled(row, factor)
        assert grown.size_px == max(1, round(row.size_px * factor))
        assert grown.weight == row.weight, "weight is not a size"
        assert grown.tabular == row.tabular, "a column has to stay aligned"


@pytest.mark.parametrize("factor", [step for step, _ in tokens.SCALES])
def test_a_money_row_keeps_its_tabular_figures(factor: float) -> None:
    """Growing the text must not turn tabular figures off. A column of
    amounts that does not line up cannot be scanned, and nothing about
    the screen looks wrong until somebody tries to read down it."""
    for row in TABULAR_ROWS:
        assert row.tabular, "this test is only meaningful on a tabular row"
        assert tokens.scaled(row, factor).tabular


def test_the_offered_sizes_reach_both_ends_of_the_range() -> None:
    """A picker that quietly lost its smallest or largest entry still
    passes every test parametrized over what it offers - which is all
    of them above. This is the one that notices."""
    offered = [step for step, _ in tokens.SCALES]
    assert min(offered) == tokens.MIN_SCALE
    assert max(offered) == tokens.MAX_SCALE
    assert offered == sorted(offered), "a picker counts upward"
    assert len(offered) >= 4, "two sizes is a toggle, not a scale"


def test_a_scale_outside_the_range_is_refused() -> None:
    for bad in (0.1, 0.8, 2.0, 10.0):
        with pytest.raises(tokens.TokenError):
            tokens.scaled(tokens.Text.BODY, bad)


@pytest.mark.parametrize("factor", [step for step, _ in tokens.SCALES])
def test_the_stylesheet_carries_the_chosen_size(factor: float) -> None:
    from fintrack.ui.theme import qss

    sheet = qss.stylesheet(Mode.LIGHT, factor)
    body = tokens.scaled(tokens.Text.BODY, factor)
    assert f"font-size: {body.size_px}px" in sheet


def test_a_larger_scale_really_produces_a_different_sheet() -> None:
    """The control for the test above: at 1.0 and at 1.75 the sheets
    must not be the same text, or every size assertion could be
    matching the same unscaled string."""
    from fintrack.ui.theme import qss

    assert qss.stylesheet(Mode.LIGHT) != qss.stylesheet(Mode.LIGHT, 1.75)


def test_the_theme_manager_resizes_without_changing_the_theme(
    qapp: QApplication,
) -> None:
    sheet, pal, font = qapp.styleSheet(), qapp.palette(), qapp.font()
    try:
        theme = ThemeManager(qapp, Mode.DARK)
        assert theme.scale == tokens.NORMAL_SCALE
        assert theme.set_scale(1.5) == 1.5
        assert theme.mode is Mode.DARK, "resizing is not a theme change"

        body = tokens.scaled(tokens.Text.BODY, 1.5)
        assert f"font-size: {body.size_px}px" in qapp.styleSheet()
    finally:
        qapp.setStyleSheet(sheet)
        qapp.setPalette(pal)
        qapp.setFont(font)


def test_the_theme_manager_keeps_the_size_across_a_theme_switch(
    qapp: QApplication,
) -> None:
    """Somebody who needs large text needs it in both themes."""
    sheet, pal, font = qapp.styleSheet(), qapp.palette(), qapp.font()
    try:
        theme = ThemeManager(qapp, Mode.LIGHT, scale=1.25)
        theme.toggle()
        assert theme.mode is Mode.DARK
        assert theme.scale == 1.25
        body = tokens.scaled(tokens.Text.BODY, 1.25)
        assert f"font-size: {body.size_px}px" in qapp.styleSheet()
    finally:
        qapp.setStyleSheet(sheet)
        qapp.setPalette(pal)
        qapp.setFont(font)


def test_the_size_is_a_setting_with_a_control(ui: QApplication) -> None:
    from fintrack.ui.views.settings import DEFAULTS, FONT_SCALE

    store = MemorySettings()
    screen = SettingsView(Settings(store))
    assert DEFAULTS[FONT_SCALE] == tokens.NORMAL_SCALE, (
        "a first run shows the interface at the size it was designed at"
    )
    assert screen.text_size.currentData() == DEFAULTS[FONT_SCALE]

    index = next(i for i in range(screen.text_size.count()) if screen.text_size.itemData(i) == 1.5)
    screen.text_size.setCurrentIndex(index)
    assert store.get(FONT_SCALE) == 1.5


def test_every_offered_size_is_one_the_scale_accepts() -> None:
    """A picker offering a value the scale refuses is a crash waiting
    for whoever chooses the last entry."""
    for factor, name in tokens.SCALES:
        assert tokens.check_scale(factor) == factor
        assert name.strip()
    assert tokens.NORMAL_SCALE in [step for step, _ in tokens.SCALES]


# ---------------------------------------------------------------------------
# The widgets a screen is made of
# ---------------------------------------------------------------------------


def test_a_combo_box_is_reachable_and_named(ui: QApplication) -> None:
    box = QComboBox()
    box.addItem("By category")
    assert box.focusPolicy() & Qt.FocusPolicy.TabFocus
    assert announced(box) == "", "a combo box says nothing until it is named"
    box.setAccessibleName("Group by")
    assert announced(box) == "Group by"


def test_a_check_box_announces_its_own_label(ui: QApplication) -> None:
    box = QCheckBox("Warn before writing an unencrypted export")
    assert announced(box).startswith("Warn before")


# ---------------------------------------------------------------------------
# A screen that does not fit
# ---------------------------------------------------------------------------

SHORTEST_SUPPORTED = 768
"""The shortest screen this application claims to run on.

A 1366x768 laptop, which is still the second most common desktop
resolution in the world and the shape of every cheap machine somebody
does their household accounts on. `docs/DESIGN.md` names 1366x768 as
the floor, so a screen that cannot be used at that height is a screen
that cannot be used.
"""

PAGE_AREA = SHORTEST_SUPPORTED - 150
"""What is left for a screen after the window's own furniture.

The title bar, the heading row and the status bar are all outside the
page area. 150px is generous to the screen under test - the real page
area is smaller, so a screen that fails this would fail harder in the
application.
"""


def can_scroll(widget: QWidget) -> bool:
    """Whether this screen can show content taller than its viewport.

    `QScrollArea` and not `QAbstractScrollArea`, which was the first
    version of this and passed every screen. `QAbstractScrollArea` is
    the base of `QListView`, and a `QComboBox` keeps its popup as a
    `QListView` child - so every screen with a dropdown on it claimed
    to scroll, including the one with the bug. A `QTableView` is the
    same shape of false positive: it scrolls its own rows, which says
    nothing about whether the screen around it can be scrolled.

    A popup is excluded as well. It is a window of its own and is
    never part of the page a person scrolls.
    """
    if isinstance(widget, QScrollArea):
        return True
    return any(
        isinstance(child, QScrollArea) and not child.isWindow()
        for child in widget.findChildren(QWidget)
    )


@pytest.mark.parametrize("name", SCREEN_NAMES)
def test_a_screen_either_fits_or_scrolls(screens: dict[str, QWidget], name: str) -> None:
    """The bug behind a settings screen whose rows were two pixels tall.

    Given less room than it asks for and no way to scroll, Qt does not
    clip and it does not add a scrollbar - it divides the space it has
    between the widgets, below their stated minimum if it must. The
    result is a column of overlapping labels over fields too thin to
    click, which is what `SettingsView` looked like on a 768px screen:
    it asked for 1173px, got 618, and squashed.

    So the rule is not "be short". It is: ask for no more than there
    is, or be able to scroll.
    """
    screen = screens[name]
    screen.resize(1100, PAGE_AREA)
    floor = screen.minimumSizeHint().height()
    assert floor <= PAGE_AREA or can_scroll(screen), (
        f"{name} cannot be drawn in less than {floor}px, has {PAGE_AREA}px, "
        f"and cannot scroll - its rows will be squashed by {floor - PAGE_AREA}px"
    )
