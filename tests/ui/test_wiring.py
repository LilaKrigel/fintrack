"""Every control does something, and nothing emits into the void.

**Why this file exists.** Every interface defect found in this project
by hand has been the same shape: a part that was built, and tested on
its own, and never connected to anything. Nine screens that existed
only as placeholders. Eight `drill_through` signals with no receiver.
A `setting_changed` nobody listened to, so changing the theme did
nothing until a restart. A transactions screen with no `refresh`, so
imports did not appear. An import wizard reachable only by a keyboard
shortcut nothing mentioned. A database path written down in one branch
of two, so every launch offered to create another database.

Unit tests cannot see any of that. Each part passed its own tests the
whole time, because the defect is never *in* a part - it is in the gap
between two of them, and a test that builds one part in isolation
builds the gap along with it.

So this file builds the assembled application and asks two questions
that no single-screen test can ask:

1. Does every control a person can press have anything listening?
2. Does every signal this project declares have anything listening?

Both are asked of Qt itself, through `isSignalConnected`, rather than
of the source - a `connect` call in a branch that never runs is not a
connection, and the source cannot tell the difference.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest
from PySide6.QtCore import QMetaMethod, QObject, Signal
from PySide6.QtWidgets import QAbstractButton, QApplication, QScrollArea, QWidget

from fintrack.core.models import Account, AccountKind
from fintrack.services.session import LockReason, Session
from fintrack.storage.crypto import KdfParams
from fintrack.storage.db import Database
from fintrack.storage.repositories import Repositories
from fintrack.ui.shell.application import ApplicationWindow
from fintrack.ui.shell.navigation import Screen
from fintrack.ui.theme import ThemeManager

FAST = KdfParams(time_cost=1, memory_cost=8, parallelism=1)
TODAY = date(2026, 3, 15)
PASSPHRASE = "a passphrase for the tests"

SOURCE = Path(__file__).resolve().parents[2] / "fintrack"


# ---------------------------------------------------------------------------
# Asking Qt what is connected
# ---------------------------------------------------------------------------


def signals_of(obj: QObject) -> dict[str, QMetaMethod]:
    """Every signal on this object, by name, from Qt's own metaobject.

    Qt's metaobject rather than the Python class, because that is what
    `isSignalConnected` takes and because it sees inherited signals the
    class body does not mention.
    """
    meta = obj.metaObject()
    found: dict[str, QMetaMethod] = {}
    for index in range(meta.methodCount()):
        method = meta.method(index)
        if method.methodType() == QMetaMethod.MethodType.Signal:
            found.setdefault(bytes(method.name()).decode(), method)
    return found


def is_connected(obj: QObject, name: str) -> bool:
    method = signals_of(obj).get(name)
    return method is not None and obj.isSignalConnected(method)


def declared_signals(obj: QObject) -> list[str]:
    """The signals this project declared on this object's own classes.

    Qt's metaobject lists `destroyed`, `objectNameChanged` and every
    other inherited signal, and nothing is wrong with those having no
    receiver. What matters is a signal somebody here wrote down on
    purpose, which is a statement that something should be listening.
    """
    names: list[str] = []
    for klass in type(obj).__mro__:
        if not getattr(klass, "__module__", "").startswith("fintrack"):
            continue
        for attribute, value in vars(klass).items():
            if isinstance(value, Signal):
                names.append(attribute)
    return names


def describe(widget: QWidget) -> str:
    text = widget.text() if isinstance(widget, QAbstractButton) else ""
    label = text or widget.accessibleName() or widget.objectName() or "unnamed"
    return f"{type(widget).__name__}({label!r})"


# ---------------------------------------------------------------------------
# Fixtures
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
    """The whole application, unlocked, with every screen mounted.

    Not a screen built on its own - the point of this file is the
    wiring between screens, and a screen built by a test is a screen
    the shell never touched.
    """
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


# ---------------------------------------------------------------------------
# Every button does something
# ---------------------------------------------------------------------------

BUTTONS_THAT_ARE_NOT_PRESSED = {
    # A radio or tab in a QButtonGroup reports through the group, not
    # through its own `clicked` - the group is what the screen listens
    # to, so the member buttons are legitimately unconnected.
    "grouped",
}


def unconnected_buttons(root: QWidget) -> list[str]:
    """Buttons with nothing listening to `clicked` or `toggled`.

    A button that nothing hears is not a cosmetic problem. It is a
    control that invites a person to press it and then does nothing,
    which is worse than not offering it: they conclude the application
    is broken, and they are right.
    """
    offenders: list[str] = []
    for button in root.findChildren(QAbstractButton):
        if not button.isEnabled():
            continue
        if button.group() is not None:
            continue
        if is_connected(button, "clicked") or is_connected(button, "toggled"):
            continue
        if is_connected(button, "pressed") or is_connected(button, "stateChanged"):
            continue
        offenders.append(describe(button))
    return offenders


def test_every_button_on_every_screen_does_something(opened: ApplicationWindow) -> None:
    """Walked screen by screen, because the stack only builds the page
    it is showing until it is asked for another."""
    missing: dict[str, list[str]] = {}
    for screen in Screen:
        opened.navigator.go_to(screen)
        QApplication.processEvents()
        page = opened.page(screen)
        if page is None:
            continue
        dead = unconnected_buttons(page)
        if dead:
            missing[screen.value] = dead
    assert missing == {}, f"buttons that do nothing when pressed: {missing}"


def test_every_button_on_the_window_itself_does_something(opened: ApplicationWindow) -> None:
    """The chrome, not the pages: the sidebar, the status bar and the
    heading row. The import button lived here and was added only after
    somebody could not find any way to import a statement."""
    chrome = [
        widget
        for widget in opened.findChildren(QAbstractButton)
        if not any(
            widget.isAncestorOf(widget) and page is not None and page.isAncestorOf(widget)
            for page in (opened.page(screen) for screen in Screen)
        )
    ]
    dead = [
        describe(b)
        for b in chrome
        if b.isEnabled()
        and b.group() is None
        and not (is_connected(b, "clicked") or is_connected(b, "toggled"))
    ]
    assert dead == [], f"window chrome with dead buttons: {dead}"


# ---------------------------------------------------------------------------
# Every signal this project declares has a listener
# ---------------------------------------------------------------------------

ANNOUNCEMENTS: dict[str, str] = {
    "selection_changed": "says what is selected; the detail pane that cares is inside the view",
    "mode_changed": "says which budget mode is showing; nothing outside the screen acts on it",
    "assignment_changed": "says a budget figure moved; the screen has already written it",
    "month_changed": "says which month the calendar shows; the screen redraws itself",
    "report_changed": "says the report was rebuilt; `export_requested` is the one that asks",
    "changed": "AlertsView says its list was rebuilt; the shell rebuilds it on refresh anyway",
    "checked": "ReconcilePanel says what it found; the figure is on the panel already",
    "undone": "a Toast says its undo was pressed; the undo callable it was given does the work",
    "step_changed": "the import wizard says which page it is on; it drives its own buttons",
}
"""Signals that state a fact rather than ask for something, and why
each is allowed to go unheard.

**The distinction this file turns on.** A *request* - `acted`,
`backup_requested`, `export_requested`, `reconcile_requested` - is a
control saying "somebody do this". With nothing listening it is a
control that does nothing when pressed, which is the defect that put
a dead "Back up now" button and an Export button that exported
nothing into a finished application. An *announcement* states
something that has already happened; nobody is obliged to care.

Every entry here could equally be deleted as unused, and that is the
house habit for code a mutation cannot distinguish. They are kept
because each is asserted by its own screen's tests as part of that
screen's interface, and because the cost of being wrong is opposite
in the two directions: an announcement nobody wants is a few unused
lines, and a deleted signal somebody did want is a feature that
silently stops working.
"""


def test_every_signal_a_screen_emits_is_heard(opened: ApplicationWindow) -> None:
    """The test that would have caught `drill_through`.

    Eight screens emitted a `TransactionFilter` when a figure was
    clicked and nothing anywhere received one, so clicking a figure
    did nothing on every screen at once. Each screen's own tests
    passed: they asserted the signal was emitted, which it was.
    """
    unheard: dict[str, list[str]] = {}
    for screen in Screen:
        opened.navigator.go_to(screen)
        QApplication.processEvents()
        page = opened.page(screen)
        if page is None:
            continue
        silent = [
            name
            for name in declared_signals(page)
            if name not in ANNOUNCEMENTS and not is_connected(page, name)
        ]
        if silent:
            unheard[screen.value] = silent
    assert unheard == {}, f"signals nothing listens to: {unheard}"


# ---------------------------------------------------------------------------
# Every signal in the source is connected somewhere in the source
# ---------------------------------------------------------------------------


def signal_declarations() -> dict[str, list[str]]:
    """Every `name = Signal(...)` under `fintrack/`, by name.

    The static half. The runtime test above can only see a screen the
    shell builds; this one sees every signal in the package, including
    those on widgets a screen creates only in a branch.
    """
    found: dict[str, list[str]] = {}
    for path in sorted(SOURCE.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Assign) or len(node.targets) != 1:
                continue
            target = node.targets[0]
            value = node.value
            if not isinstance(target, ast.Name) or not isinstance(value, ast.Call):
                continue
            callee = value.func
            name = callee.id if isinstance(callee, ast.Name) else getattr(callee, "attr", "")
            if name == "Signal":
                found.setdefault(target.id, []).append(str(path.relative_to(SOURCE.parent)))
    return found


def connected_names() -> set[str]:
    """Every `<something>.NAME.connect(...)` under `fintrack/`."""
    names: set[str] = set()
    for path in sorted(SOURCE.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            callee = node.func
            if not isinstance(callee, ast.Attribute) or callee.attr != "connect":
                continue
            owner = callee.value
            if isinstance(owner, ast.Attribute):
                names.add(owner.attr)
        # `getattr(page, "drill_through", None)` followed by
        # `drill.connect(...)` is a connection, and the first version
        # of this read it as an orphan - it only looked for
        # `something.NAME.connect`. The shell connects that way on
        # purpose, because not every screen has the signal.
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if not isinstance(node.func, ast.Name) or node.func.id != "getattr":
                continue
            if len(node.args) >= 2 and isinstance(node.args[1], ast.Constant):
                value = node.args[1].value
                if isinstance(value, str):
                    names.add(value)
    return names


def test_no_signal_in_the_package_is_declared_and_never_connected() -> None:
    """A signal with no `connect` anywhere is a wire with one end.

    Static and coarse - it matches on the attribute name, so a signal
    connected on a different class with the same name counts. That is
    deliberate: this is a net under the runtime test above, and a net
    that cries wolf gets holes cut in it.
    """
    declared = signal_declarations()
    connected = connected_names()
    orphans = {
        name: where
        for name, where in declared.items()
        if name not in connected and name not in ANNOUNCEMENTS
    }
    assert orphans == {}, f"signals declared and never connected: {orphans}"


# ---------------------------------------------------------------------------
# The wiring does the thing, not merely exist
# ---------------------------------------------------------------------------


def test_back_up_now_writes_a_backup(
    opened: ApplicationWindow, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The button that protects somebody against losing everything.

    It emitted `backup_requested` and nothing listened, so the one
    control in the application whose whole job is to make a copy made
    no copy at all.
    """
    into = tmp_path / "backups"
    opened.settings.set("backup/folder", str(into))
    opened.back_up_now()
    written = list(into.glob("*"))
    assert written, "pressing Back up now wrote nothing"


def test_exporting_a_report_writes_the_file(
    opened: ApplicationWindow, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`ReportsView._export` is one `emit` and nothing more, so until
    the shell listened, Export produced no file anywhere."""
    target = tmp_path / "report.csv"
    monkeypatch.setattr(
        "fintrack.ui.shell.application.QFileDialog.getSaveFileName",
        lambda *a, **k: (str(target), "CSV (*.csv)"),
    )
    opened.settings.set("export/warn_plaintext", False)
    written = opened.export_report([["Category", "Total"], ["Food", "100.00"]])
    assert written == target
    assert target.read_text(encoding="utf-8-sig").splitlines()[0] == "Category,Total"


def test_an_export_can_be_refused_before_it_is_written(
    opened: ApplicationWindow, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The control for the test above, and the reason the warning
    exists: an exported file is not encrypted, and somebody who says
    no must get no file."""
    from PySide6.QtWidgets import QMessageBox

    target = tmp_path / "nope.csv"
    monkeypatch.setattr(
        "fintrack.ui.shell.application.QFileDialog.getSaveFileName",
        lambda *a, **k: (str(target), "CSV (*.csv)"),
    )
    monkeypatch.setattr(
        "fintrack.ui.shell.application.QMessageBox.question",
        lambda *a, **k: QMessageBox.StandardButton.No,
    )
    opened.settings.set("export/warn_plaintext", True)
    assert opened.export_report([["Category", "Total"]]) is None
    assert not target.exists()


def test_exporting_everything_writes_json(
    opened: ApplicationWindow, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """README says "if this project is abandoned tomorrow, nothing is
    trapped". `storage/exporter.py` could write the whole ledger as JSON
    from the day it was written and no button called it, so the promise
    was one the application could not keep."""
    import json

    from PySide6.QtWidgets import QMessageBox

    target = tmp_path / "everything.json"
    monkeypatch.setattr(
        "fintrack.ui.shell.application.QFileDialog.getSaveFileName",
        lambda *a, **k: (str(target), "JSON (*.json)"),
    )
    monkeypatch.setattr(
        "fintrack.ui.shell.application.QMessageBox.question",
        lambda *a, **k: QMessageBox.StandardButton.Yes,
    )

    opened.export_everything()

    assert target.exists()
    payload = json.loads(target.read_text(encoding="utf-8"))
    assert "accounts" in payload


def test_an_export_of_everything_can_be_refused(
    opened: ApplicationWindow, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The file is plain, unencrypted JSON. Somebody who says no gets none."""
    from PySide6.QtWidgets import QMessageBox

    target = tmp_path / "nope.json"
    monkeypatch.setattr(
        "fintrack.ui.shell.application.QFileDialog.getSaveFileName",
        lambda *a, **k: (str(target), "JSON (*.json)"),
    )
    monkeypatch.setattr(
        "fintrack.ui.shell.application.QMessageBox.question",
        lambda *a, **k: QMessageBox.StandardButton.No,
    )

    opened.export_everything()

    assert not target.exists()


def test_what_was_exported_can_be_imported_again(
    opened: ApplicationWindow, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The way out and the way back in are the same file."""
    from PySide6.QtWidgets import QMessageBox

    target = tmp_path / "everything.json"
    monkeypatch.setattr(
        "fintrack.ui.shell.application.QFileDialog.getSaveFileName",
        lambda *a, **k: (str(target), "JSON (*.json)"),
    )
    monkeypatch.setattr(
        "fintrack.ui.shell.application.QFileDialog.getOpenFileName",
        lambda *a, **k: (str(target), "JSON (*.json)"),
    )
    monkeypatch.setattr(
        "fintrack.ui.shell.application.QMessageBox.question",
        lambda *a, **k: QMessageBox.StandardButton.Yes,
    )
    repos = opened.session.repositories
    before = repos.transactions.count()

    opened.export_everything()
    opened.import_everything()

    assert repos.transactions.count() >= before


def test_the_settings_buttons_are_connected(
    opened: ApplicationWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A signal with no receiver is the bug this whole file is about.

    Asserted by pressing the buttons rather than by counting receivers:
    a connection to the wrong slot counts the same as a connection to
    the right one.
    """
    from fintrack.ui.shell.navigation import Screen
    from fintrack.ui.views.settings import SettingsView

    screen = opened.page(Screen.SETTINGS)
    assert isinstance(screen, SettingsView)

    called: list[str] = []
    monkeypatch.setattr(type(opened), "export_everything", lambda self: called.append("export"))
    monkeypatch.setattr(type(opened), "import_everything", lambda self: called.append("import"))

    screen.export_everything.click()
    screen.import_everything.click()

    assert called == ["export", "import"]


def test_checking_an_account_puts_a_panel_in_the_detail_pane(
    opened: ApplicationWindow,
) -> None:
    """`ReconcilePanel` was written, exported and never built."""
    from fintrack.ui.views.accounts import ReconcilePanel

    repos = opened.session.repositories
    account = repos.accounts.list_all()[0]
    opened.reconcile_account(account)
    assert opened.detail_is_open
    assert opened.findChild(ReconcilePanel) is not None


def test_the_computer_locking_locks_the_session(opened: ApplicationWindow) -> None:
    """Sleep and screen lock. `SystemLockWatcher` existed and was never
    built, so the database stayed open on screen for whoever walked
    past while the machine was asleep."""
    from fintrack.services.session import LockReason

    assert not opened.session.is_locked
    opened.system_lock.system_locked.emit(LockReason.SCREEN_LOCKED)
    assert opened.session.is_locked


def test_saving_a_view_keeps_the_filters(
    opened: ApplicationWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Save view button was built, added to the bar, and never
    connected to the `save_current_view` written for it."""
    from fintrack.ui.views.transactions import TransactionsView

    monkeypatch.setattr(
        "fintrack.ui.views.transactions.QInputDialog.getText",
        lambda *a, **k: ("This month", True),
    )
    page = opened.page(Screen.TRANSACTIONS)
    assert isinstance(page, TransactionsView)
    page.save_view_button.click()
    assert [view.name for view in page.saved_views()] == ["This month"]


# ---------------------------------------------------------------------------
# Every screen fits in the window it is drawn in
# ---------------------------------------------------------------------------

PAGE_AREA = 768 - 150
"""What a 1366x768 laptop leaves a screen after the window's furniture.

`docs/DESIGN.md` names that resolution as the floor this application
supports. 150px for the title bar, the heading row and the status bar
is generous to the screen under test, so anything failing here fails
harder in the real window.
"""


def scrollable(root: QWidget) -> bool:
    """Whether this screen can show more than fits.

    `QScrollArea` specifically. `QAbstractScrollArea` is the base of
    `QListView`, and a `QComboBox` keeps its popup as one - the first
    version of this check used the base class and passed every screen,
    including the broken ones.
    """
    if isinstance(root, QScrollArea):
        return True
    return any(
        isinstance(child, QScrollArea) and not child.isWindow()
        for child in root.findChildren(QWidget)
    )


@pytest.mark.parametrize("screen", list(Screen), ids=lambda s: s.value)
def test_every_mounted_screen_fits_or_scrolls(opened: ApplicationWindow, screen: Screen) -> None:
    """The nine real screens, over a real database.

    The first version of this test lived in `test_accessibility.py`
    and ran against the screens that file can build cheaply - which
    does not include the Overview. So it passed while the Overview,
    the first screen anybody sees, was squashing every tile on it:
    the headings sliced through the middle, the figures missing
    altogether, the charts flattened to a line. Asking the assembled
    window is the only way to see all nine.
    """
    opened.navigator.go_to(screen)
    QApplication.processEvents()
    page = opened.page(screen)
    assert page is not None
    page.resize(1100, PAGE_AREA)
    floor = page.minimumSizeHint().height()
    assert floor <= PAGE_AREA or scrollable(page), (
        f"{screen.value} cannot be drawn in less than {floor}px, has {PAGE_AREA}px, "
        f"and cannot scroll - everything on it will be squashed by {floor - PAGE_AREA}px"
    )


# ---------------------------------------------------------------------------
# Adding an account after the first run
# ---------------------------------------------------------------------------


def test_an_account_can_be_added_after_onboarding(
    opened: ApplicationWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Accounts could be added in the wizard and nowhere else.

    Skip that step, or open a second card a year later, and there was
    no way to add one ever again - on a screen whose own empty state
    said "No accounts yet. Add one."
    """
    from PySide6.QtWidgets import QDialog

    from fintrack.ui.views.dialogs.account_editor import AccountDialog

    def fill_and_accept(self: AccountDialog) -> int:
        self.page.rows[0].name.setText("Second card")
        return int(QDialog.DialogCode.Accepted)

    monkeypatch.setattr(AccountDialog, "exec", fill_and_accept)
    before = len(opened.session.repositories.accounts.list_all())
    assert opened.add_account() == 1
    after = opened.session.repositories.accounts.list_all()
    assert len(after) == before + 1
    assert "Second card" in [account.name for account in after]


def test_a_cancelled_account_dialog_writes_nothing(
    opened: ApplicationWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The control. A dialog that wrote on Cancel would pass the test
    above just as well."""
    from PySide6.QtWidgets import QDialog

    from fintrack.ui.views.dialogs.account_editor import AccountDialog

    def fill_and_refuse(self: AccountDialog) -> int:
        self.page.rows[0].name.setText("Never saved")
        return int(QDialog.DialogCode.Rejected)

    monkeypatch.setattr(AccountDialog, "exec", fill_and_refuse)
    before = len(opened.session.repositories.accounts.list_all())
    assert opened.add_account() == 0
    assert len(opened.session.repositories.accounts.list_all()) == before


def test_importing_with_no_accounts_offers_to_make_one(
    ui: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The dead end: "Add an account before importing" and nothing else.

    It told somebody to do a thing without saying where, and there was
    nowhere - nothing outside the onboarding wizard could add an
    account. The message is a question now, and answering it works.
    """
    from PySide6.QtWidgets import QMessageBox

    from fintrack.services.session import Session
    from fintrack.storage.db import Database

    path = tmp_path / "Empty.fintrack"
    database, _ = Database.create(path, PASSPHRASE, params=FAST)
    database.close()

    asked: list[str] = []
    monkeypatch.setattr(
        "fintrack.ui.shell.application.QMessageBox.question",
        lambda parent, title, text, buttons: (
            asked.append(text),
            QMessageBox.StandardButton.No,
        )[1],
    )

    session = Session()
    window = ApplicationWindow(
        session, path_store=Remembered(path), create_params=FAST, today=TODAY
    )
    try:
        session.unlock(path, PASSPHRASE)
        window.on_unlocked()
        assert window.import_statements() == 0
        assert asked, "importing with no accounts asked nothing"
        assert asked[0].endswith("?"), f"still a dead end rather than an offer: {asked[0]!r}"
    finally:
        window.close()
        window.deleteLater()
        session.lock(LockReason.SHUTDOWN)


# ---------------------------------------------------------------------------
# Setting a budget, which nothing used to write
# ---------------------------------------------------------------------------


def test_setting_a_budget_reaches_the_database(opened: ApplicationWindow) -> None:
    """`BudgetRepository.add` existed and nothing in the application called it.

    `figures.budget_rows` read budgets back and the screen drew them, so
    the only budgets that could ever appear were ones a test or an
    imported backup had written. Typing in the field moved a number on
    screen and was gone at the next refresh.
    """
    from fintrack.core.models import BudgetPeriod, Category, CategoryKind
    from fintrack.core.money import Money

    repos = opened.session.repositories
    groceries = repos.categories.add(Category(name="Groceries", kind=CategoryKind.EXPENSE))
    assert groceries.id is not None

    opened.set_budget(groceries.id, Money.parse("1200"))

    held = repos.budgets.for_period(BudgetPeriod.MONTH, date(TODAY.year, TODAY.month, 1))
    assert [(b.category_id, b.amount) for b in held] == [(groceries.id, Money.parse("1200"))]


def test_setting_the_same_budget_twice_updates_one_row(opened: ApplicationWindow) -> None:
    """The table's UNIQUE constraint is what makes INSERT OR REPLACE an update."""
    from fintrack.core.models import BudgetPeriod, Category, CategoryKind
    from fintrack.core.money import Money

    repos = opened.session.repositories
    rent = repos.categories.add(Category(name="Rent", kind=CategoryKind.EXPENSE))
    assert rent.id is not None

    opened.set_budget(rent.id, Money.parse("4000"))
    opened.set_budget(rent.id, Money.parse("4500"))

    held = repos.budgets.for_period(BudgetPeriod.MONTH, date(TODAY.year, TODAY.month, 1))
    assert len(held) == 1
    assert held[0].amount == Money.parse("4500")


def test_a_negative_budget_is_refused_without_a_crash(opened: ApplicationWindow) -> None:
    """`Budget.__post_init__` raises; the screen must survive a typo."""
    from fintrack.core.models import BudgetPeriod, Category, CategoryKind
    from fintrack.core.money import Money

    repos = opened.session.repositories
    fun = repos.categories.add(Category(name="Fun", kind=CategoryKind.EXPENSE))
    assert fun.id is not None

    opened.set_budget(fun.id, Money.parse("-50"))

    assert repos.budgets.for_period(BudgetPeriod.MONTH, date(TODAY.year, TODAY.month, 1)) == []


def test_the_budget_screen_is_connected_to_that_write(opened: ApplicationWindow) -> None:
    """The signal, not just the method: a handler nothing emits into is
    the exact shape of defect this file exists to catch.

    Driven through the screen's own signal and checked in the database,
    rather than by replacing `set_budget` on the window - the connection
    was made to the bound method when the screen was built, so a stub
    put on the instance afterwards is never what Qt calls.
    """
    from fintrack.core.models import BudgetPeriod, Category, CategoryKind
    from fintrack.core.money import Money

    repos = opened.session.repositories
    travel = repos.categories.add(Category(name="Travel", kind=CategoryKind.EXPENSE))
    assert travel.id is not None

    screen = opened.page(Screen.BUDGET)
    screen.budget_set.emit(travel.id, Money.parse("250"))

    held = repos.budgets.for_period(BudgetPeriod.MONTH, date(TODAY.year, TODAY.month, 1))
    assert [(b.category_id, b.amount) for b in held] == [(travel.id, Money.parse("250"))]
