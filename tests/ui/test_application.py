"""The program, started and used.

**This is the only test in the repository that assembles the application.**
Every other UI test builds one widget against repositories it made itself,
which is how three thousand nine hundred tests passed over a window whose
nine screens were all placeholders. A part tested alone proves the part.
Nothing proved the seams, and the seams were empty.

So the assertions here are deliberately about joins rather than about
behaviour: that the screen mounted for `Screen.ACCOUNTS` is an
`AccountsView` and not an `EmptyState`, that the signal eight screens emit
arrives somewhere, that locking does not leave a widget holding a closed
database. Each of those is uninteresting on its own and each of them was
false before this package.

The window is held in a local in every test. A `QWidget` with no Python
reference is collected and taken down with its children, and a test that
reaches for `window.page(...)` after that reads a deleted object.
"""

from __future__ import annotations

import csv
from collections.abc import Callable, Iterator
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QSettings, Signal
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from fintrack.core.models import Account, AccountKind, Transaction
from fintrack.core.money import Money
from fintrack.core.starter import EATING_OUT, GROCERIES, HEALTH
from fintrack.ingest.sniff import FileFormat
from fintrack.ingest.templates import ColumnMap, SignConvention, Template
from fintrack.services.categorise_service import seed_starter_data
from fintrack.services.import_service import ImportService
from fintrack.services.session import LockReason, Session
from fintrack.storage.crypto import KdfParams
from fintrack.storage.db import Database
from fintrack.storage.repositories import Repositories, TransactionFilter
from fintrack.storage.secrets import MemorySecrets
from fintrack.ui.shell.application import NOTHING_TO_IMPORT_INTO, ApplicationWindow
from fintrack.ui.shell.assembly import last_import_at
from fintrack.ui.shell.navigation import Screen
from fintrack.ui.shell.preferences import QtSettings
from fintrack.ui.theme import ThemeManager
from fintrack.ui.theme.tokens import Mode
from fintrack.ui.views.accounts import AccountsView
from fintrack.ui.views.alerts import AlertsView
from fintrack.ui.views.budget import BudgetView
from fintrack.ui.views.calendar import CalendarView
from fintrack.ui.views.networth import NetWorthView
from fintrack.ui.views.overview import OverviewView
from fintrack.ui.views.reports import ReportsView
from fintrack.ui.views.settings import FONT_SCALE, THEME, SettingsView
from fintrack.ui.views.transactions import TransactionsView
from fintrack.ui.widgets import EmptyState
from fintrack.ui.wizards.onboarding import OnboardingWizard

FAST = KdfParams(time_cost=1, memory_cost=8, parallelism=1)
PASSPHRASE = "correct horse battery staple"
TODAY = date(2026, 3, 15)

EXPECTED = {
    Screen.OVERVIEW: OverviewView,
    Screen.TRANSACTIONS: TransactionsView,
    Screen.BUDGET: BudgetView,
    Screen.CALENDAR: CalendarView,
    Screen.REPORTS: ReportsView,
    Screen.ACCOUNTS: AccountsView,
    Screen.NET_WORTH: NetWorthView,
    Screen.ALERTS: AlertsView,
    Screen.SETTINGS: SettingsView,
}


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


class Remembered:
    """A `PathStore` holding one path, with nothing on disk behind it."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path

    def read(self) -> str | None:
        return str(self.path) if self.path is not None else None

    def write(self, path: str) -> None:
        self.path = Path(path)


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


@pytest.fixture
def statement(tmp_path: Path) -> Path:
    path = tmp_path / "card.csv"
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["תאריך", "תאריך חיוב", "שם בית העסק", "סכום"])
        for index in range(40):
            when = (TODAY - timedelta(days=index)).strftime("%d/%m/%Y")
            writer.writerow([when, when, f"Shop {index % 7}", f"-{20 + index}.00"])
    return path


TEMPLATE = Template(
    id="test-card",
    name="Test card",
    columns=ColumnMap(purchase_date=0, charge_date=1, merchant=2, amount=3),
    date_format="%d/%m/%Y",
    file_format=FileFormat.CSV,
    header_row=0,
    sign=SignConvention.SIGNED,
    header_signature=("תאריך", "תאריך חיוב", "שם בית העסק", "סכום"),
)


@pytest.fixture
def database_path(tmp_path: Path) -> Path:
    """A real encrypted database with one account in it."""
    path = tmp_path / "Household.fintrack"
    database, _ = Database.create(path, PASSPHRASE, params=FAST)
    repos = Repositories(database)
    repos.accounts.add(Account(name="Visa", kind=AccountKind.CARD, opening_date=date(2026, 1, 1)))
    database.close()
    return path


@pytest.fixture
def session() -> Iterator[Session]:
    live = Session()
    try:
        yield live
    finally:
        live.lock(LockReason.SHUTDOWN)


@pytest.fixture
def window(ui: QApplication, session: Session, database_path: Path) -> Iterator[ApplicationWindow]:
    built = ApplicationWindow(
        session,
        path_store=Remembered(database_path),
        create_params=FAST,
        today=TODAY,
    )
    try:
        yield built
    finally:
        built.close()
        built.deleteLater()


def unlocked(window: ApplicationWindow, path: Path) -> ApplicationWindow:
    """Unlock on the UI thread. The worker is S42's and is tested there."""
    window.session.unlock(path, PASSPHRASE)
    window.on_unlocked()
    return window


# ---------------------------------------------------------------------------
# Before anything is open
# ---------------------------------------------------------------------------


def test_opening_a_database_writes_down_where_it_was(
    ui: QApplication, session: Session, database_path: Path
) -> None:
    """The bug that asked somebody to create a database every morning.

    Only `UnlockView` wrote the path down, and only when somebody
    unlocked. A database made in the onboarding wizard is created and
    opened in one step and never unlocks, so its path was never
    recorded - and the next launch, finding nothing remembered, decided
    this was a first run and offered the wizard again.
    """
    store = Remembered(None)
    window = ApplicationWindow(session, path_store=store, today=TODAY)
    try:
        assert store.read() is None, "nothing is remembered before anything is opened"
        unlocked(window, database_path)
        assert store.read() == str(database_path)
    finally:
        window.close()
        window.deleteLater()


def test_the_next_run_offers_to_unlock_rather_than_to_create(
    ui: QApplication, session: Session, database_path: Path
) -> None:
    """The other half, and the half the user actually sees.

    Writing the path down is only worth anything if the next run reads
    it and takes the other branch. A second window over the same store
    must show the unlock card, not the wizard.
    """
    store = Remembered(None)
    first = ApplicationWindow(session, path_store=store, today=TODAY)
    try:
        unlocked(first, database_path)
    finally:
        first.close()
        first.deleteLater()

    second = ApplicationWindow(Session(), path_store=store, today=TODAY)
    try:
        assert second.gate.currentWidget() is second.unlock_view, (
            "a second run with a remembered database still offered the wizard"
        )
        assert second.onboarding is None
    finally:
        second.close()
        second.deleteLater()


def test_locking_after_creating_offers_the_database_just_made(
    ui: QApplication, session: Session, database_path: Path
) -> None:
    """The same gap, one step later.

    `UnlockView` learns the path when somebody unlocks through it.
    Nothing taught it the path of a database made in the wizard, so
    pressing Ctrl+L straight after onboarding put up an unlock card
    with no database behind it.
    """
    window = ApplicationWindow(session, path_store=Remembered(None), today=TODAY)
    try:
        unlocked(window, database_path)
        window.lock()
        assert window.unlock_view.path == database_path
    finally:
        window.close()
        window.deleteLater()


def test_a_first_run_still_gets_the_wizard(ui: QApplication, session: Session) -> None:
    """The control. A store that remembers everything would pass the
    two tests above and send a genuinely new user to an unlock card
    for a database that does not exist."""
    window = ApplicationWindow(session, path_store=Remembered(None), today=TODAY)
    try:
        assert window.onboarding is not None
        assert window.gate.currentWidget() is not window.unlock_view
    finally:
        window.close()
        window.deleteLater()


def test_the_window_starts_locked(window: ApplicationWindow) -> None:
    """A window that opened on somebody's spending and asked for the
    passphrase afterwards would be a lock on an open door."""
    assert window.session.is_locked
    assert not window.is_showing_screens
    assert window.gate.currentWidget() is window.unlock_view
    assert window.status.is_locked


def test_every_screen_is_a_placeholder_while_locked(window: ApplicationWindow) -> None:
    for screen in Screen:
        assert isinstance(window.page(screen), EmptyState), screen


def test_a_first_run_is_offered_the_wizard(ui: QApplication, session: Session) -> None:
    """Nothing remembered and nothing open: there is no passphrase to
    ask for, and asking for one would be a dead end with no way out of
    it but a link somebody has to notice."""
    first = ApplicationWindow(session, path_store=Remembered(None), today=TODAY)
    try:
        assert isinstance(first.gate.currentWidget(), OnboardingWizard)
        assert first.onboarding is not None
    finally:
        first.close()
        first.deleteLater()


def test_a_remembered_database_is_asked_for_rather_than_replaced(
    window: ApplicationWindow, database_path: Path
) -> None:
    """The counterpart. Somebody who has a database wants to open it,
    and a wizard offering to create a second one on every start would
    be how a household ends up with two."""
    assert window.onboarding is None
    assert window.unlock_view.path == database_path


# ---------------------------------------------------------------------------
# Unlocking
# ---------------------------------------------------------------------------


def test_unlocking_builds_every_screen(window: ApplicationWindow, database_path: Path) -> None:
    """The assertion this whole package exists for.

    Nine screens were built, tested and shipped, and the window showed
    nine `EmptyState` widgets instead. Nothing was wrong with any of
    them; nothing had ever put them in.
    """
    unlocked(window, database_path)
    assert window.is_mounted
    assert window.is_showing_screens
    for screen, expected in EXPECTED.items():
        assert isinstance(window.page(screen), expected), f"{screen} is {type(window.page(screen))}"


def test_a_mounted_screen_keeps_its_name(window: ApplicationWindow, database_path: Path) -> None:
    """The placeholders carried an accessible name and the real screens
    have to carry the same one, or the sidebar and the screen reader
    stop agreeing the moment there is a database."""
    unlocked(window, database_path)
    for screen in Screen:
        assert window.page(screen).accessibleName() == screen.value


def test_the_status_bar_says_which_file_is_open(
    window: ApplicationWindow, database_path: Path
) -> None:
    unlocked(window, database_path)
    assert not window.status.is_locked
    assert database_path.name in window.status.summary()
    assert str(database_path.parent) not in window.status.summary(), (
        "the status bar shows a file name and never a path through somebody's home folder"
    )


def test_navigation_still_works_over_the_real_screens(
    window: ApplicationWindow, database_path: Path
) -> None:
    unlocked(window, database_path)
    window.navigator.go_to(Screen.REPORTS)
    assert window.screens.currentWidget() is window.page(Screen.REPORTS)
    assert isinstance(window.screens.currentWidget(), ReportsView)


# ---------------------------------------------------------------------------
# Locking
# ---------------------------------------------------------------------------


def test_locking_takes_the_screens_down(window: ApplicationWindow, database_path: Path) -> None:
    """Not only hides them. A view holds `Repositories`, which holds a
    database the lock has closed, and a screen left mounted is a widget
    one Qt repaint away from querying a closed connection."""
    unlocked(window, database_path)
    window.lock()

    assert window.session.is_locked
    assert not window.is_mounted
    assert not window.is_showing_screens
    for screen in Screen:
        assert isinstance(window.page(screen), EmptyState), screen


def test_locking_clears_the_status_bar(window: ApplicationWindow, database_path: Path) -> None:
    """The file name goes too. Which database somebody keeps their money
    in is not a secret, but it is on screen while they are away from the
    desk, which is the one moment the lock is for."""
    unlocked(window, database_path)
    window.lock()
    assert window.status.is_locked
    assert database_path.name not in window.status.summary()


def test_the_unlock_card_offers_the_file_that_was_locked(
    window: ApplicationWindow, database_path: Path
) -> None:
    unlocked(window, database_path)
    window.lock()
    assert window.unlock_view.path == database_path


def test_unlocking_again_rebuilds_the_screens(
    window: ApplicationWindow, database_path: Path
) -> None:
    """Lock, unlock, and the application is whole again. The first
    version of `set_page` deleted the placeholder it replaced and kept
    the stale entry, so the second unlock mounted screens into a stack
    that no longer held them."""
    unlocked(window, database_path)
    window.lock()
    unlocked(window, database_path)
    assert window.is_mounted
    for screen, expected in EXPECTED.items():
        assert isinstance(window.page(screen), expected), screen


def test_locking_an_already_locked_window_is_quiet(window: ApplicationWindow) -> None:
    """Two things lock this session - the idle timer and the person -
    and neither can know whether the other got there first."""
    window.lock()
    assert window.session.is_locked
    assert not window.is_mounted


# ---------------------------------------------------------------------------
# Drill-through: the signal eight screens emit
# ---------------------------------------------------------------------------


def test_a_drill_through_lands_on_the_transactions_screen(
    window: ApplicationWindow, database_path: Path
) -> None:
    """Every screen with a figure on it emits a `TransactionFilter` when
    the figure is clicked. Before this package the receiving screen had
    no method that took one, so all eight signals were connected to
    nothing at all and clicking a figure did nothing."""
    unlocked(window, database_path)
    window.navigator.go_to(Screen.ACCOUNTS)

    filters = TransactionFilter(search="Shop 1")
    window.drill_to_transactions(filters)

    assert window.current_screen() is Screen.TRANSACTIONS
    table = window.page(Screen.TRANSACTIONS)
    assert isinstance(table, TransactionsView)
    assert table.build_filters().search == "Shop 1", "the bar has to say what the table is showing"


def test_every_screen_that_drills_is_connected(
    window: ApplicationWindow, database_path: Path
) -> None:
    """Over the real screens rather than a list written by hand: a
    screen that grows a `drill_through` later should not need anybody
    to remember this."""
    unlocked(window, database_path)
    emitters = [
        screen
        for screen in Screen
        if getattr(window.page(screen), "drill_through", None) is not None
    ]
    assert emitters, "no screen emits a drill-through, which cannot be right"
    for screen in emitters:
        window.navigator.go_to(screen)
        window.page(screen).drill_through.emit(TransactionFilter())
        assert window.current_screen() is Screen.TRANSACTIONS, f"{screen} goes nowhere"


def test_the_overview_can_reach_the_screens_it_points_at(
    window: ApplicationWindow, database_path: Path
) -> None:
    unlocked(window, database_path)
    overview = window.page(Screen.OVERVIEW)
    assert isinstance(overview, OverviewView)

    overview.alerts_requested.emit()
    assert window.current_screen() is Screen.ALERTS

    overview.net_worth_requested.emit()
    assert window.current_screen() is Screen.NET_WORTH


# ---------------------------------------------------------------------------
# An import, reaching the screens
# ---------------------------------------------------------------------------


def test_imported_rows_reach_the_transactions_screen(
    window: ApplicationWindow, database_path: Path, statement: Path
) -> None:
    """The journey the user guide describes, end to end.

    The wizard is skipped because it is modal and is tested in
    `test_import_wizard.py`; what is tested here is the part that
    belongs to nobody else - that a commit followed by a refresh
    changes what the screens show.
    """
    unlocked(window, database_path)
    table = window.page(Screen.TRANSACTIONS)
    assert isinstance(table, TransactionsView)
    assert table.model.rowCount() == 0

    repos = window.session.repositories
    account = repos.accounts.list_all()[0]
    assert account.id is not None
    service = ImportService(repos)
    service.commit(service.preview(statement, account_id=account.id, template=TEMPLATE))

    window.refresh_screens()
    assert table.model.rowCount() > 0, "an import nobody can see is an import that failed"


def test_an_import_updates_the_status_line(
    window: ApplicationWindow, database_path: Path, statement: Path
) -> None:
    """A stale ledger is this application's quiet failure, and this line
    is the only thing that says when it was last fed."""
    unlocked(window, database_path)
    assert "Nothing imported yet" in window.status.summary()

    repos = window.session.repositories
    account = repos.accounts.list_all()[0]
    assert account.id is not None
    service = ImportService(repos)
    service.commit(service.preview(statement, account_id=account.id, template=TEMPLATE))
    window.status.set_last_import(last_import_at(repos))

    assert "Last import" in window.status.summary()


def test_importing_into_a_database_with_no_accounts_offers_to_add_one(
    ui: QApplication, session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Rather than opening a wizard whose first page cannot be filled in.

    Every transaction belongs to an account, so an import with nowhere
    to put the rows is a dead end, and the wizard would only reveal that
    on its last step. It used to say so and stop, which named a thing to
    do without saying where - so now it asks, and this is the person
    saying no.

    **The patch has to name the call the code makes.** This test used to
    patch `QMessageBox.information`, and when the dead end became a
    question that patch stopped intercepting anything. A real modal
    dialog then opened inside the test process and waited for a click
    that was never coming: the whole suite hung here, four runs in a
    row, and on this platform the hang arrived as an access violation
    rather than as a stall anybody could read.
    """
    path = tmp_path / "Empty.fintrack"
    database, _ = Database.create(path, PASSPHRASE, params=FAST)
    database.close()

    asked: list[str] = []

    def decline(parent: object, title: str, text: str, buttons: object) -> object:
        asked.append(text)
        return QMessageBox.StandardButton.No

    monkeypatch.setattr("fintrack.ui.shell.application.QMessageBox.question", decline)

    window = ApplicationWindow(session, path_store=Remembered(path), today=TODAY)
    try:
        unlocked(window, path)
        assert window.import_statements() == 0
        assert asked == [NOTHING_TO_IMPORT_INTO]
    finally:
        window.close()
        window.deleteLater()


def test_no_screen_opens_a_dialog_this_file_has_not_patched(
    ui: QApplication, session: Session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The control for the test above, and for every test like it.

    A monkeypatch that names a function the code no longer calls fails
    silently in the worst way available: the test still passes its
    earlier assertions, and the unpatched dialog blocks the process.
    So this asks the question directly - with every dialog entry point
    made to raise, does the no-accounts path still reach only the one
    this file knows about?
    """
    path = tmp_path / "Empty.fintrack"
    database, _ = Database.create(path, PASSPHRASE, params=FAST)
    database.close()

    def refuse(name: str) -> Callable[..., object]:
        def opened(*args: object, **kwargs: object) -> object:
            raise AssertionError(f"QMessageBox.{name} opened a real dialog in a test")

        return opened

    for name in ("information", "warning", "critical", "about"):
        monkeypatch.setattr(f"fintrack.ui.shell.application.QMessageBox.{name}", refuse(name))
    monkeypatch.setattr(
        "fintrack.ui.shell.application.QMessageBox.question",
        lambda *args, **kwargs: QMessageBox.StandardButton.No,
    )

    window = ApplicationWindow(session, path_store=Remembered(path), today=TODAY)
    try:
        unlocked(window, path)
        assert window.import_statements() == 0
    finally:
        window.close()
        window.deleteLater()


def test_all_three_ways_in_reach_the_same_import(
    window: ApplicationWindow, database_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The heading row's button, the empty screen's button and Ctrl+I.

    Three affordances and one method, so that none of them can quietly
    stop working while the others carry on. For most of this project's
    life there was only the shortcut, and nothing on screen said so -
    which is the same as there being no way to import at all.
    """
    unlocked(window, database_path)
    calls: list[bool] = []
    monkeypatch.setattr(type(window), "import_statements", lambda self: (calls.append(True), 0)[1])

    window.import_button.click()
    assert calls == [True], "the heading row's button does nothing"

    table = window.page(Screen.TRANSACTIONS)
    assert isinstance(table, TransactionsView)
    assert table.empty.button is not None, "the empty transactions screen offers no way in"
    table.empty.button.click()
    assert calls == [True, True], "the empty screen's button does nothing"

    window.import_statements()
    assert calls == [True, True, True]


def test_importing_while_locked_does_nothing(window: ApplicationWindow) -> None:
    """Ctrl+I is a shortcut on the window, and the window exists while
    the session is locked. Reaching for `repositories` there raises."""
    assert window.session.is_locked
    assert window.import_statements() == 0


# ---------------------------------------------------------------------------
# Refreshing
# ---------------------------------------------------------------------------


def test_a_refresh_reaches_every_screen_that_has_one(
    window: ApplicationWindow, database_path: Path
) -> None:
    """An import changes every figure in the application at once, so the
    refresh is not the Transactions screen's alone."""
    unlocked(window, database_path)
    refreshable = [
        screen for screen in Screen if callable(getattr(window.page(screen), "refresh", None))
    ]
    assert len(refreshable) >= 4, refreshable
    window.refresh_screens()  # must not raise on any of them


def test_a_refresh_while_locked_does_not_reach_a_closed_database(
    window: ApplicationWindow, database_path: Path
) -> None:
    """The placeholders have no `refresh`, which is what makes this
    safe - and is worth a test, because it is safe by accident of their
    shape rather than by a guard anybody wrote."""
    unlocked(window, database_path)
    window.lock()
    window.refresh_screens()  # must not raise


# ---------------------------------------------------------------------------
# Preferences, and the signal that was going nowhere
# ---------------------------------------------------------------------------


def test_choosing_a_theme_changes_the_window(
    ui: QApplication, session: Session, database_path: Path
) -> None:
    """The Settings screen writes the value and announces it; applying
    it is the application's job. Nothing was listening, so dark mode
    saved "dark" and left the window white until it was restarted -
    which looks exactly like a setting that does not work."""
    theme = ThemeManager(ui)
    window = ApplicationWindow(
        session, path_store=Remembered(database_path), theme=theme, today=TODAY
    )
    try:
        unlocked(window, database_path)
        screen = window.page(Screen.SETTINGS)
        assert isinstance(screen, SettingsView)

        screen.setting_changed.emit(THEME, Mode.DARK.value)
        assert theme.mode is Mode.DARK

        screen.setting_changed.emit(FONT_SCALE, 1.25)
        assert theme.scale == pytest.approx(1.25)
    finally:
        window.close()
        window.deleteLater()


def test_a_setting_with_no_look_to_it_is_left_alone(
    ui: QApplication, session: Session, database_path: Path
) -> None:
    """Only the two preferences that are visible at once are applied
    here. The rest are read where they are used, and a second place
    that decided what a setting meant would be a second place for the
    two to disagree."""
    theme = ThemeManager(ui)
    before = (theme.mode, theme.scale)
    window = ApplicationWindow(
        session, path_store=Remembered(database_path), theme=theme, today=TODAY
    )
    try:
        window.apply_setting("locale/first_weekday", 3)
        assert (theme.mode, theme.scale) == before
    finally:
        window.close()
        window.deleteLater()


def test_a_window_with_no_theme_ignores_a_setting(window: ApplicationWindow) -> None:
    """The default `ApplicationWindow` has no `ThemeManager` - a test
    builds dozens of windows and styling the whole application from
    each one would leak between them."""
    assert window.theme is None
    window.apply_setting(THEME, Mode.DARK.value)  # must not raise


def test_a_preference_survives_being_written_and_read(tmp_path: Path) -> None:
    """`QSettings` hands back strings on some platforms, so the store
    puts the type back from the default it was asked with. A font scale
    that came back as `"1.25"` would be multiplied into a crash."""
    settings = QSettings(str(tmp_path / "prefs.ini"), QSettings.Format.IniFormat)
    store = QtSettings(settings)

    store.set(FONT_SCALE, 1.25)
    store.set(THEME, "dark")
    store.set("backup/warn_plaintext", True)

    assert store.get(FONT_SCALE, 1.0) == pytest.approx(1.25)
    assert store.get(THEME, "light") == "dark"
    assert store.get("backup/warn_plaintext", False) is True
    assert store.get("nothing/here", "fallback") == "fallback"


def test_preferences_keep_out_of_the_other_keys(tmp_path: Path) -> None:
    """The geometry and the remembered database path live in the same
    file and are not preferences. A `keys()` that returned them would
    put them in front of `Settings`, which raises on a key it does not
    know."""
    settings = QSettings(str(tmp_path / "prefs.ini"), QSettings.Format.IniFormat)
    settings.setValue("window/geometry", b"...")
    store = QtSettings(settings)
    store.set(THEME, "dark")

    assert tuple(store.keys()) == (THEME,)


def test_a_preference_that_cannot_be_read_as_its_type_falls_back(tmp_path: Path) -> None:
    """A settings file somebody edited by hand, or one written by an
    older version. Refusing to start would be a worse answer than the
    default."""
    settings = QSettings(str(tmp_path / "prefs.ini"), QSettings.Format.IniFormat)
    store = QtSettings(settings)
    store.set(FONT_SCALE, "enormous")
    assert store.get(FONT_SCALE, 1.0) == pytest.approx(1.0)


# ---------------------------------------------------------------------------
# A password left on this computer
# ---------------------------------------------------------------------------


def remembering(
    session: Session, database_path: Path, *, sealed: bool
) -> tuple[ApplicationWindow, MemorySecrets]:
    """A window whose machine can keep a secret, and perhaps has."""
    secrets = MemorySecrets()
    if sealed:
        secrets.remember(database_path, PASSPHRASE)
    window = ApplicationWindow(
        session,
        path_store=Remembered(database_path),
        secrets=secrets,
        create_params=FAST,
        today=TODAY,
    )
    return window, secrets


def test_a_remembered_password_opens_the_window_by_itself(
    qtbot: object, ui: QApplication, session: Session, database_path: Path
) -> None:
    """The whole point of the feature. Nothing is typed and the
    Overview is on screen."""
    window, _ = remembering(session, database_path, sealed=True)
    try:
        qtbot.waitUntil(lambda: window.is_showing_screens, timeout=30000)  # type: ignore[attr-defined]
        assert not window.session.is_locked
        assert window.is_mounted
        assert not window.status.is_locked
    finally:
        window.close()
        window.deleteLater()


def test_nothing_remembered_means_the_card_waits(
    ui: QApplication, session: Session, database_path: Path
) -> None:
    """The control. Without this the test above would pass on a window
    that unlocked for any reason at all."""
    window, _ = remembering(session, database_path, sealed=False)
    try:
        assert window.unlock_view.try_remembered() is False
        assert window.session.is_locked
        assert not window.is_showing_screens
    finally:
        window.close()
        window.deleteLater()


def test_locking_still_asks_even_when_the_password_is_remembered(
    qtbot: object, ui: QApplication, session: Session, database_path: Path
) -> None:
    """**The decision this feature turns on.**

    Remembering is about not typing the password every morning. It is
    not about leaving the database open while somebody is away from
    their desk - so the automatic unlock happens when the application
    starts and never again. A lock that undid itself a moment later
    would be a lock that does nothing, and the idle timer, the screen
    lock and Ctrl+L would all become decoration.
    """
    window, secrets = remembering(session, database_path, sealed=True)
    try:
        qtbot.waitUntil(lambda: window.is_showing_screens, timeout=30000)  # type: ignore[attr-defined]
        window.lock()

        assert window.session.is_locked
        assert not window.is_showing_screens
        assert not window.is_mounted
        assert secrets.remembers(database_path), (
            "locking must not throw the remembered password away - "
            "the next start still opens by itself"
        )
    finally:
        window.close()
        window.deleteLater()


def test_the_box_is_offered_only_where_it_can_work(
    ui: QApplication, session: Session, database_path: Path
) -> None:
    """A checkbox that cannot do anything is worse than no checkbox."""
    offered, _ = remembering(session, database_path, sealed=False)
    plain = ApplicationWindow(session, path_store=Remembered(database_path), today=TODAY)
    try:
        assert offered.unlock_view.remember.isVisibleTo(offered.unlock_view)
        assert not plain.unlock_view.remember.isVisibleTo(plain.unlock_view)
    finally:
        for window in (offered, plain):
            window.close()
            window.deleteLater()


def test_a_stale_blob_is_thrown_away_rather_than_retried(
    qtbot: object, ui: QApplication, session: Session, database_path: Path
) -> None:
    """The password was changed from another copy of the application,
    or this path holds a different database now. Retrying it every
    start would spend a second of Argon2 each morning to fail."""
    secrets = MemorySecrets()
    secrets.remember(database_path, "this is not the password")
    window = ApplicationWindow(
        session, path_store=Remembered(database_path), secrets=secrets, today=TODAY
    )
    try:
        assert window.unlock_view.try_remembered() is True
        qtbot.waitUntil(  # type: ignore[attr-defined]
            lambda: not secrets.remembers(database_path), timeout=30000
        )
        assert window.session.is_locked
        assert not window.unlock_view.remember.isChecked()
    finally:
        window.close()
        window.deleteLater()


def test_unticking_the_box_takes_the_password_off_this_computer(
    qtbot: object, ui: QApplication, session: Session, database_path: Path
) -> None:
    """Unticking and unlocking is the way back out from the unlock
    screen. A box that could be turned on and not off would be a
    one-way door."""
    window, secrets = remembering(session, database_path, sealed=True)
    try:
        qtbot.waitUntil(lambda: window.is_showing_screens, timeout=30000)  # type: ignore[attr-defined]
        window.lock()

        view = window.unlock_view
        view.remember.setChecked(False)
        view.passphrase.setText(PASSPHRASE)
        with qtbot.waitSignal(view.unlocked, timeout=30000):  # type: ignore[attr-defined]
            view.submit()

        assert not secrets.remembers(database_path)
    finally:
        window.close()
        window.deleteLater()


# ---------------------------------------------------------------------------
# Turning it on and off from Settings
# ---------------------------------------------------------------------------


def test_settings_can_forget_the_password(
    qtbot: object, ui: QApplication, session: Session, database_path: Path
) -> None:
    window, secrets = remembering(session, database_path, sealed=True)
    try:
        qtbot.waitUntil(lambda: window.is_showing_screens, timeout=30000)  # type: ignore[attr-defined]
        screen = window.page(Screen.SETTINGS)
        assert isinstance(screen, SettingsView)
        assert screen.remember_here.isChecked(), "the box has to show what is actually true"

        screen.remember_here.setChecked(False)
        assert not secrets.remembers(database_path)
    finally:
        window.close()
        window.deleteLater()


def test_settings_will_not_remember_without_the_password(
    qtbot: object, ui: QApplication, session: Session, database_path: Path
) -> None:
    """`Session` drops the password once the database is open, which is
    right, so this screen has to ask. A box that ticked itself and
    stored nothing would be the worst of the three states."""
    window, secrets = remembering(session, database_path, sealed=False)
    try:
        window.session.unlock(database_path, PASSPHRASE)
        window.on_unlocked()
        screen = window.page(Screen.SETTINGS)
        assert isinstance(screen, SettingsView)

        screen.current.setText("not the password")
        screen.remember_here.setChecked(True)

        assert not secrets.remembers(database_path)
        assert not screen.remember_here.isChecked(), "the box goes back to the truth"
    finally:
        window.close()
        window.deleteLater()


def test_settings_remembers_when_the_password_is_right(
    ui: QApplication, session: Session, database_path: Path
) -> None:
    window, secrets = remembering(session, database_path, sealed=False)
    try:
        window.session.unlock(database_path, PASSPHRASE)
        window.on_unlocked()
        screen = window.page(Screen.SETTINGS)
        assert isinstance(screen, SettingsView)

        screen.current.setText(PASSPHRASE)
        screen.remember_here.setChecked(True)

        assert secrets.recall(database_path) == PASSPHRASE
        assert screen.current.text() == "", "the password does not stay in a field afterwards"
    finally:
        window.close()
        window.deleteLater()


def test_the_settings_control_is_hidden_where_it_cannot_work(
    ui: QApplication, session: Session, database_path: Path
) -> None:
    window = ApplicationWindow(session, path_store=Remembered(database_path), today=TODAY)
    try:
        window.session.unlock(database_path, PASSPHRASE)
        window.on_unlocked()
        screen = window.page(Screen.SETTINGS)
        assert isinstance(screen, SettingsView)
        assert not screen.remember_here.isVisibleTo(screen)
    finally:
        window.close()
        window.deleteLater()


# ---------------------------------------------------------------------------
# The joins that a screen test cannot see
# ---------------------------------------------------------------------------


def test_mounting_leaves_the_screen_you_were_on_showing(
    window: ApplicationWindow, database_path: Path
) -> None:
    """Replacing a page means inserting one and removing another, and a
    stack whose current widget is removed picks a new one by itself. The
    screen you are looking at must survive that - otherwise unlocking
    lands somewhere nobody chose."""
    unlocked(window, database_path)
    assert window.current_screen() is Screen.OVERVIEW
    assert window.screens.currentWidget() is window.page(Screen.OVERVIEW)


def test_mounting_keeps_the_screen_you_navigated_to(
    window: ApplicationWindow, database_path: Path
) -> None:
    """The same thing where the answer is not the default. Locking and
    unlocking from the Reports screen comes back to Reports."""
    unlocked(window, database_path)
    window.navigator.go_to(Screen.REPORTS)
    window.lock()
    unlocked(window, database_path)
    assert window.screens.currentWidget() is window.page(Screen.REPORTS)


def test_a_refresh_does_not_widen_the_filter_you_set(
    window: ApplicationWindow, database_path: Path, statement: Path
) -> None:
    """An import re-reads the account and category lists, because it can
    introduce either. Rebuilding those lists resets the combo boxes, so
    the selection has to be put back - or every import quietly drops the
    filter somebody was working with and shows them the whole ledger."""
    unlocked(window, database_path)
    table = window.page(Screen.TRANSACTIONS)
    assert isinstance(table, TransactionsView)

    account = window.session.repositories.accounts.list_all()[0]
    table.account_combo.setCurrentIndex(table.account_combo.findData(account.id))
    assert table.build_filters().account_ids == (account.id,)

    table.refresh()
    assert table.build_filters().account_ids == (account.id,), (
        "the filter bar must say the same thing after a refresh as before one"
    )


class _FakeWizard(QDialog):
    """An import wizard that writes nothing and closes at once.

    The real one is modal and is tested in `test_import_wizard.py`. What
    is tested here is only what the shell does with the answer.
    """

    finished_importing = Signal(object)
    step_changed = Signal(object)

    def __init__(self, service: object, *, accounts: object, parent: object = None) -> None:
        super().__init__(parent)  # type: ignore[arg-type]
        self.service = service
        self.accounts = accounts

    def exec(self) -> int:  # type: ignore[override]
        self.finished_importing.emit(
            SimpleNamespace(imported=7, duplicates=0, unreadable=0, held_back=0, batches=())
        )
        return 0


def test_a_finished_import_refreshes_the_screens(
    window: ApplicationWindow, database_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Rows reaching the database is half of it. Every figure in the
    application is read from that database, so an import that did not
    tell the screens would leave the Overview showing last week's
    month until the window was reopened."""
    unlocked(window, database_path)
    monkeypatch.setattr("fintrack.ui.shell.application.ImportWizard", _FakeWizard)

    refreshed: list[int] = []
    monkeypatch.setattr(
        type(window), "refresh_screens", lambda self: refreshed.append(1), raising=True
    )

    assert window.import_statements() == 7
    assert refreshed == [1], "the screens were never told"


def test_an_import_that_wrote_nothing_does_not_refresh(
    window: ApplicationWindow, database_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The control. A cancelled import changes no figure, and
    rebuilding nine screens for it would be a visible stutter after
    pressing Cancel."""
    unlocked(window, database_path)

    class _Cancelled(_FakeWizard):
        def exec(self) -> int:  # type: ignore[override]
            self.finished_importing.emit(
                SimpleNamespace(imported=0, duplicates=0, unreadable=0, held_back=0, batches=())
            )
            return 0

    monkeypatch.setattr("fintrack.ui.shell.application.ImportWizard", _Cancelled)
    refreshed: list[int] = []
    monkeypatch.setattr(
        type(window), "refresh_screens", lambda self: refreshed.append(1), raising=True
    )

    assert window.import_statements() == 0
    assert refreshed == []


# ---------------------------------------------------------------------------
# Categorising, which nothing used to do
# ---------------------------------------------------------------------------


def ledger_of(window: ApplicationWindow, path: Path) -> Repositories:
    """Unlocked, with its repositories to hand."""
    return unlocked(window, path).session.repositories


def a_card_row(repos: Repositories, merchant: str, amount: str = "-120.00") -> None:
    account = repos.accounts.list_all()[0]
    assert account.id is not None
    when = date(2026, 12, 1 + repos.transactions.count() % 27)
    repos.transactions.add(
        Transaction(
            account_id=account.id,
            purchase_date=when,
            charge_date=when,
            amount=Money.parse(amount),
            merchant_raw=merchant,
            identity_hash=f"cat{repos.transactions.count():05d}".ljust(16, "q"),
        )
    )


def test_the_categorise_button_is_connected_to_something(
    window: ApplicationWindow, database_path: Path
) -> None:
    """**The failure this is here for.** Three things in this project
    were built, exported and never reached: `ReconcilePanel`, the "Save
    view" button and the whole of S45's dialogs. A button wired to
    nothing looks exactly like a button wired to something until
    somebody presses it.
    """
    unlocked(window, database_path)
    window.navigator.go_to(Screen.TRANSACTIONS)

    pressed: list[bool] = []
    window.auto_categorise_requested.connect(lambda: pressed.append(True))
    window.categorise_button.click()

    assert pressed == [True], "the button emitted nothing"


def test_the_categorise_button_appears_where_the_rows_are(
    window: ApplicationWindow, database_path: Path
) -> None:
    """On Transactions and nowhere else.

    It sits in the heading row beside Import, which every screen shows,
    so without this it would offer to categorise from the Settings
    page. Import is everywhere because a statement can be imported from
    anywhere; this one is about rows.
    """
    unlocked(window, database_path)

    window.navigator.go_to(Screen.TRANSACTIONS)
    assert window.categorise_button.isVisibleTo(window)

    window.navigator.go_to(Screen.SETTINGS)
    assert not window.categorise_button.isVisibleTo(window)


def test_pressing_it_gives_an_empty_ledger_its_categories_and_files_the_rows(
    window: ApplicationWindow, database_path: Path
) -> None:
    """End to end, over the Hebrew a real statement carries.

    A database starts with no categories at all and no screen could
    make one, so this is also the only route by which a category comes
    to exist.
    """
    repos = ledger_of(window, database_path)
    assert repos.categories.list_all() == []
    for merchant in ("שופרסל דיל רחובות", "סופר פארם הרצל", "ארומה סניף ראשון"):
        a_card_row(repos, merchant)

    window.categorise_everything()

    assert repos.categories.list_all(), "no categories were created"
    names = {c.id: c.name for c in repos.categories.list_all()}
    filed = {
        row.merchant_raw: names.get(row.category_id)
        for row in repos.transactions.page(None, limit=20)
    }
    assert filed == {
        "שופרסל דיל רחובות": GROCERIES,
        "סופר פארם הרצל": HEALTH,
        "ארומה סניף ראשון": EATING_OUT,
    }


def test_an_automatic_pass_can_be_undone(window: ApplicationWindow, database_path: Path) -> None:
    """One press put a category on every row; one Undo takes them off.

    The pass writes one batch per category rather than one per row, and
    the toast's Undo has to reverse all of them - a first version that
    undid only the last batch would look like it worked on a ledger
    whose rows all went to the same place.
    """
    repos = ledger_of(window, database_path)
    for merchant in ("שופרסל דיל רחובות", "ארומה סניף ראשון", "פנגו חניה"):
        a_card_row(repos, merchant)

    window.categorise_everything()
    assert all(row.category_id is not None for row in repos.transactions.page(None, limit=20))

    assert window.toasts, "an automatic pass said nothing about itself"
    toast = window.toasts[-1]
    assert toast.has_undo, "an automatic pass must offer to undo itself"
    toast._undo_button.click()  # type: ignore[union-attr]

    assert all(row.category_id is None for row in repos.transactions.page(None, limit=20))


def test_an_import_categorises_the_rows_it_just_wrote(
    window: ApplicationWindow, database_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """**Categorising is not a second errand.**

    The button came first and for a while it was the only caller, which
    made filing a thing the user had to remember after every import.
    The import is where rows appear, so it is where they are placed.
    """
    repos = ledger_of(window, database_path)

    class _Writing(_FakeWizard):
        def exec(self) -> int:  # type: ignore[override]
            for merchant in ("שופרסל דיל רחובות", "ארומה סניף ראשון"):
                a_card_row(repos, merchant)
            self.finished_importing.emit(
                SimpleNamespace(imported=2, duplicates=0, unreadable=0, held_back=0, batches=())
            )
            return 0

    monkeypatch.setattr("fintrack.ui.shell.application.ImportWizard", _Writing)

    assert window.import_statements() == 2

    names = {c.id: c.name for c in repos.categories.list_all()}
    filed = {
        row.merchant_raw: names.get(row.category_id)
        for row in repos.transactions.page(None, limit=20)
    }
    assert filed == {"שופרסל דיל רחובות": GROCERIES, "ארומה סניף ראשון": EATING_OUT}


def test_unlocking_files_whatever_was_left_unfiled(
    window: ApplicationWindow, database_path: Path
) -> None:
    """A ledger that already has rules finishes the job on open.

    Rows can be left unfiled by an import that ran before the rules
    existed, or by a merchant the categoriser has since learned. Asking
    the user to press a button to pick them up would make the button
    the feature; it is meant to be the second way of doing this, not
    the only one.
    """
    repos = ledger_of(window, database_path)
    seed_starter_data(repos)
    a_card_row(repos, "שופרסל דיל רחובות")

    window.on_unlocked()

    row = repos.transactions.page(None, limit=1)[0]
    assert row.category_id is not None, "an unlock left a row the rules could place"


def test_unlocking_a_ledger_that_was_never_seeded_writes_nothing(
    window: ApplicationWindow, database_path: Path
) -> None:
    """The control, and the line this draws is deliberate.

    Opening a database is not consent to have nineteen categories
    written into it. The unlock pass finishes a job that was begun; it
    does not begin one. Seeding belongs to the two moments the user
    asked for something - an import, or the button.
    """
    repos = ledger_of(window, database_path)
    a_card_row(repos, "שופרסל דיל רחובות")

    window.on_unlocked()

    assert repos.categories.list_all() == [], "an unlock seeded a database by itself"
    assert repos.transactions.page(None, limit=1)[0].category_id is None


def test_a_pass_nobody_asked_for_keeps_quiet_when_it_files_nothing(
    window: ApplicationWindow, database_path: Path
) -> None:
    """Silence, never secrecy.

    A pass that files something always shows its count and its Undo,
    whoever started it. A pass that files nothing says so to the person
    who pressed the button and says nothing on an unlock, because a
    toast reading "nothing to categorise" on every open is noise about
    a non-event.
    """
    repos = ledger_of(window, database_path)
    seed_starter_data(repos)

    window._categorise_pass(quiet=True)
    assert not window.toasts

    window._categorise_pass(quiet=False)
    assert window.toasts, "the button said nothing at all"


def test_a_bulk_action_actually_says_what_it_did(
    window: ApplicationWindow, database_path: Path
) -> None:
    """**`message` is a method, and the guard tested it as a string.**

    `_say_what_happened` read `getattr(result, "message")` and went on
    only `if isinstance(message, str)`. A bound method is not a string,
    so the condition was never true and the toast never appeared -
    under a docstring describing the fix for exactly that complaint.
    Nothing caught it because no test asserted the toast, only that the
    rows changed.
    """
    repos = ledger_of(window, database_path)
    a_card_row(repos, "שופרסל דיל רחובות")
    row = repos.transactions.page(None, limit=1)[0]
    assert row.id is not None

    seed_starter_data(repos)
    groceries = next(c for c in repos.categories.list_all() if c.name == GROCERIES)
    window._write_category(SimpleNamespace(ids=[row.id], category_id=groceries.id))

    assert window.toasts, "a bulk action produced no toast at all"


def test_going_back_from_a_drill_lands_on_the_month_you_left(
    window: ApplicationWindow, ui: QApplication, database_path: Path
) -> None:
    """The claim the Back button's design rests on, asserted rather than assumed.

    The first draft of that button's rationale said the calendar was
    redrawn from today when you returned to it, and that was simply
    untrue: `CalendarView` keeps its period across a visit elsewhere,
    and so does every other screen. What a drill-through actually
    costs is the route - five screens land on the same filtered table
    and none of them says which one you came from. If this test ever
    fails, returning really has lost the user's place and the button
    is not enough on its own.
    """
    unlocked(window, database_path)
    ui.processEvents()
    window.navigator.go_to(Screen.CALENDAR)
    calendar = window.page(Screen.CALENDAR)
    assert isinstance(calendar, CalendarView)
    calendar.step(-3)
    three_months_back = calendar.period

    window.drill_to_transactions(TransactionFilter(period=three_months_back))
    ui.processEvents()
    assert window.current_screen() is Screen.TRANSACTIONS

    assert window.go_back()
    ui.processEvents()

    assert window.current_screen() is Screen.CALENDAR
    assert calendar.period == three_months_back
