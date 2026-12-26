"""Every screen can say what it is.

**The defect this was written for.** The net-worth sheet showed a
negative amount under "What you owe", and the person reading it
concluded the program was broken. It was not: a card that has been
overpaid owes you, the minus is the honest way to write that, and the
net worth above it was correct. But nothing on the screen said so, and
a convention nobody states is indistinguishable from a bug.

So these tests ask two things. That every screen has an explanation at
all - a tenth screen must not be able to ship without one - and that
the explanation reaches the dialog for the screen a person is actually
looking at, rather than the one they were on before.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import ClassVar

import pytest
from PySide6.QtWidgets import QApplication, QDialog, QWidget

from fintrack.core.models import Account, AccountKind
from fintrack.services.session import LockReason, Session
from fintrack.storage.crypto import KdfParams
from fintrack.storage.db import Database
from fintrack.storage.repositories import Repositories
from fintrack.ui import help as help_module
from fintrack.ui.help import (
    ABOUT_THIS_SCREEN,
    EXPLANATIONS,
    HelpDialog,
    explanation_for,
)
from fintrack.ui.i18n import tr
from fintrack.ui.shell import main_window as main_window_module
from fintrack.ui.shell.application import ApplicationWindow
from fintrack.ui.shell.navigation import Screen
from fintrack.ui.theme import ThemeManager

FAST = KdfParams(time_cost=1, memory_cost=8, parallelism=1)
TODAY = date(2026, 3, 15)
PASSPHRASE = "a passphrase for the tests"


# ---------------------------------------------------------------------------
# The words themselves, which need no window
# ---------------------------------------------------------------------------


def test_every_screen_has_an_explanation() -> None:
    """A tenth screen cannot ship without one.

    The sidebar is built from `Screen`, so a member added there appears
    in the interface whether or not anybody wrote a sentence about it.
    """
    assert set(EXPLANATIONS) == set(Screen)


@pytest.mark.parametrize("screen", list(Screen), ids=lambda s: s.value)
def test_an_explanation_is_a_summary_and_three_points(screen: Screen) -> None:
    lines = EXPLANATIONS[screen]
    assert len(lines) == 4
    for line in lines:
        assert line == line.strip()
        assert line.endswith((".", "?"))


def test_no_two_screens_are_given_the_same_explanation() -> None:
    """Copy-paste is the realistic way nine explanations become eight."""
    summaries = [lines[0] for lines in EXPLANATIONS.values()]
    assert len(set(summaries)) == len(summaries)


def test_the_net_worth_explanation_covers_the_sign_that_caused_this() -> None:
    """The one sentence this whole file exists for.

    Pinned by meaning rather than by wording: the point is that a
    reader of the liabilities panel is told a negative number there is
    a credit, however that ends up being phrased.
    """
    words = " ".join(EXPLANATIONS[Screen.NET_WORTH]).lower()
    assert "negative" in words
    assert "overpaid" in words or "owes you" in words


def test_explanation_for_translates_every_line(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(help_module, "tr", lambda source: f"<{source}>")
    lines = explanation_for(Screen.BUDGET)
    assert all(line.startswith("<") and line.endswith(">") for line in lines)


# ---------------------------------------------------------------------------
# The dialog
# ---------------------------------------------------------------------------


@pytest.fixture
def ui(qapp: QApplication) -> Iterator[QApplication]:
    sheet, palette, font = qapp.styleSheet(), qapp.palette(), qapp.font()
    ThemeManager(qapp)
    try:
        yield qapp
    finally:
        qapp.setStyleSheet(sheet)
        qapp.setPalette(palette)
        qapp.setFont(font)


def test_the_dialog_shows_the_screen_it_was_given(ui: QApplication) -> None:
    dialog = HelpDialog(Screen.NET_WORTH)
    try:
        assert dialog.summary.text() == tr(EXPLANATIONS[Screen.NET_WORTH][0])
        assert len(dialog.points) == 3
        assert tr(ABOUT_THIS_SCREEN) in dialog.windowTitle()
        assert tr(Screen.NET_WORTH.value) in dialog.windowTitle()
    finally:
        dialog.deleteLater()


def test_the_dialog_names_itself_for_a_screen_reader(ui: QApplication) -> None:
    dialog = HelpDialog(Screen.ALERTS)
    try:
        assert dialog.accessibleName() == dialog.windowTitle()
    finally:
        dialog.deleteLater()


def test_a_point_can_be_selected_and_copied(ui: QApplication) -> None:
    """A sentence somebody wants to paste into a search box."""
    dialog = HelpDialog(Screen.CALENDAR)
    try:
        assert all(point.textInteractionFlags() for point in dialog.points)
    finally:
        dialog.deleteLater()


# ---------------------------------------------------------------------------
# The button, in the assembled window
# ---------------------------------------------------------------------------


@pytest.fixture
def database_path(tmp_path: Path) -> Path:
    path = tmp_path / "Household.fintrack"
    database, _ = Database.create(path, PASSPHRASE, params=FAST)
    repos = Repositories(database)
    repos.accounts.add(Account(name="Visa", kind=AccountKind.CARD, opening_date=date(2026, 1, 1)))
    database.close()
    return path


class Remembered:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path

    def read(self) -> str | None:
        return str(self.path) if self.path is not None else None

    def write(self, path: str) -> None:
        self.path = Path(path)


@pytest.fixture
def opened(ui: QApplication, database_path: Path) -> Iterator[ApplicationWindow]:
    session = Session()
    window = ApplicationWindow(
        session, path_store=Remembered(database_path), create_params=FAST, today=TODAY
    )
    session.unlock(database_path, PASSPHRASE)
    window.on_unlocked()
    window.resize(1400, 900)
    window.show()
    ui.processEvents()
    try:
        yield window
    finally:
        window.close()
        window.deleteLater()
        session.lock(LockReason.SHUTDOWN)


class Recorder(QDialog):
    """Stands in for the real dialog so that pressing the button returns.

    `exec()` on the real one blocks until somebody closes it, which in
    a test means for ever.
    """

    opened_for: ClassVar[list[Screen]] = []

    def __init__(self, screen: Screen, *, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        Recorder.opened_for.append(screen)

    def exec(self) -> int:
        return 0


@pytest.fixture
def recorded(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[Screen]]:
    Recorder.opened_for = []
    monkeypatch.setattr(main_window_module, "HelpDialog", Recorder)
    yield Recorder.opened_for
    Recorder.opened_for = []


def test_the_button_explains_the_screen_that_is_showing(
    opened: ApplicationWindow, recorded: list[Screen]
) -> None:
    opened.navigator.go_to(Screen.NET_WORTH)
    opened.info_button.click()
    assert recorded == [Screen.NET_WORTH]


def test_the_button_follows_the_screen(opened: ApplicationWindow, recorded: list[Screen]) -> None:
    """Not the screen somebody was on two screens ago."""
    opened.navigator.go_to(Screen.CALENDAR)
    opened.info_button.click()
    opened.navigator.go_to(Screen.REPORTS)
    opened.info_button.click()
    assert recorded == [Screen.CALENDAR, Screen.REPORTS]


def test_the_button_is_offered_on_every_screen(
    opened: ApplicationWindow, recorded: list[Screen]
) -> None:
    """Nine screens, nine explanations, and no screen where it hides."""
    for screen in Screen:
        opened.navigator.go_to(screen)
        assert opened.info_button.isVisible()
    assert recorded == []
