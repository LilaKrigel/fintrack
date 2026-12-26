"""The whole program: a locked window that becomes an application.

Until this module every screen in FinTrack existed and none of them was
reachable. The shell drew nine placeholders, the screens were built and
tested one package at a time against repositories a test had made, and
nothing ever introduced them to each other. The window opened on an
`EmptyState` and there was no way, from inside it, to make a database.

**So the one thing this file is responsible for is the seam, and the one
test that matters starts the program rather than a widget.** Every screen
here already has its own tests; what none of them could catch is a
constructor called with the wrong argument, a signal nobody connected, or
a view that is never built at all. Those are not bugs inside a part. They
are bugs in the spaces between parts, and the only thing that finds them
is putting the parts together and using it.

**A locked window is the same window.** The gate is a stack: the shell on
one side, the unlock plane on the other. Not a separate dialog, because
the window's size, position and theme belong to the application and not
to whether a database happens to be open, and a modal unlock dialog over
a window still showing somebody's spending is a lock with the door open.

**Screens are built on unlock and destroyed on lock.** A view holds
`Repositories`, which holds the database, and a locked session has closed
it. Keeping the screens alive across a lock would leave nine widgets each
holding a handle to a closed connection, every one of them a query away
from an exception - and would leave the last screenful of somebody's
transactions on display behind the lock plane.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from contextlib import suppress
from datetime import date
from pathlib import Path
from typing import Any, Final

from PySide6.QtCore import QCoreApplication, QSettings
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QMessageBox,
    QStackedWidget,
    QWidget,
)

from fintrack.core.dates import month_start
from fintrack.core.models import Account, Budget, BudgetPeriod, Split, Transaction
from fintrack.core.money import Money
from fintrack.services.alert_service import AlertService
from fintrack.services.categorise_service import (
    FilingResult,
    categorise_unfiled,
    seed_starter_data,
)
from fintrack.services.import_service import ImportService
from fintrack.services.report_service import ReportService
from fintrack.services.session import LockReason, Session
from fintrack.services.transactions import TransactionService
from fintrack.services.transfer_service import link_transfers, unlink
from fintrack.storage import backup
from fintrack.storage.exporter import (
    ExportError,
    dump,
    read_json,
    restore_into,
    write_json,
    write_pdf,
    write_table_csv,
    write_xlsx,
)
from fintrack.storage.repositories import RepositoryError, TransactionFilter
from fintrack.storage.secrets import NoSecrets, SecretStore
from fintrack.ui.i18n import tr
from fintrack.ui.shell.assembly import attention_from, last_import_at, sweep_for
from fintrack.ui.shell.main_window import MainWindow
from fintrack.ui.shell.navigation import Screen
from fintrack.ui.theme import ThemeManager
from fintrack.ui.theme.tokens import Mode
from fintrack.ui.views.accounts import AccountsView, ReconcilePanel
from fintrack.ui.views.alerts import AlertsView
from fintrack.ui.views.budget import BudgetView
from fintrack.ui.views.calendar import CalendarView
from fintrack.ui.views.dialogs.account_editor import AccountDialog
from fintrack.ui.views.dialogs.category_picker import CategoryPicker
from fintrack.ui.views.dialogs.split_editor import SplitEditor
from fintrack.ui.views.dialogs.tag_picker import TagPicker
from fintrack.ui.views.networth import NetWorthView
from fintrack.ui.views.overview import OverviewView
from fintrack.ui.views.reports import ReportsView
from fintrack.ui.views.settings import (
    BACKUP_FOLDER,
    FONT_SCALE,
    THEME,
    WARN_PLAINTEXT,
    Settings,
    SettingsView,
)
from fintrack.ui.views.transactions import TransactionsView
from fintrack.ui.views.unlock import (
    AutoLock,
    CreateWorker,
    PathStore,
    SystemLockWatcher,
    UnlockView,
)
from fintrack.ui.wizards.import_wizard import ImportWizard
from fintrack.ui.wizards.onboarding import OnboardingWizard

SUFFIX: Final = ".fintrack"
DATABASE_FILES: Final = "FinTrack database"
CREATE_TITLE: Final = "Create a FinTrack database"


def file_filter() -> str:
    """The file dialog's filter line.

    Assembled rather than written out, so that what goes to a
    translator is three words and not a glob pattern. A translated
    `*.fintrack` would be a file dialog that matches nothing.
    """
    return f"{tr(DATABASE_FILES)} (*{SUFFIX})"


NOTHING_TO_IMPORT_INTO: Final = (
    "Every transaction has to belong to an account, and there are none yet. Add one now?"
)
ACCOUNT_ADDED: Final = "Added"
SOME_ACCOUNTS: Final = "{} accounts"

SPLIT_ONE_AT_A_TIME: Final = "Choose one transaction to split. A split divides one amount."
FILED_SOME: Final = "{filed} categorised, {left} still need you"
FILED_ALL: Final = "{filed} categorised"
FILED_NONE: Final = "Nothing left to categorise automatically"
BACKUP_FAILED: Final = "The backup could not be written."
BACKED_UP: Final = "Backed up to"
EXPORT_TITLE: Final = "Export the report"
EXPORT_IS_PLAIN: Final = (
    "An exported file is not encrypted. Anybody who opens it can read it. Export anyway?"
)
EXPORT_FAILED: Final = "The report could not be written."
PDF_DROPS_HEBREW: Final = (
    "A PDF cannot show Hebrew: the fonts every reader is guaranteed to have "
    "cannot encode it, so Hebrew names will appear as question marks. "
    "CSV and XLSX keep them. Write the PDF anyway?"
)
"""Said before the file is written rather than discovered after.

`write_pdf` records this limit in its own docstring, which is the right
place for a reader of the code and no place at all for somebody
exporting a year of Israeli merchant names."""

REPORT_FILTERS: Final = "CSV (*.csv);;Excel (*.xlsx);;PDF (*.pdf)"
REPORT_WRITERS: Final[dict[str, Callable[..., Path]]] = {
    ".csv": write_table_csv,
    ".xlsx": write_xlsx,
    ".pdf": write_pdf,
}
"""Chosen by the extension the person typed or picked, falling back to
CSV - the format that keeps Hebrew and that every tool opens."""
EXPORTED: Final = "Exported to"
REMEMBERING_TURNED_OFF: Final = (
    "The password changed, so this computer no longer opens it without asking."
)
CREATE_FAILED: Final = "The database could not be created."
EVERYTHING_FILTER: Final = "JSON (*.json)"
EVERYTHING_WARNING: Final = (
    "This writes your whole ledger as plain, unencrypted JSON. Anyone who "
    "opens the file can read every transaction in it. Write it anyway?"
)
EVERYTHING_EXPORTED: Final = "Everything exported to"
EVERYTHING_FAILED: Final = "The export could not be written."
RESTORE_WARNING: Final = (
    "This adds everything in the file to the ledger you have open. It does "
    "not replace it, and rows that are already here will be here twice. "
    "Import anyway?"
)
RESTORED: Final = "Imported from"
RESTORE_FAILED: Final = "The file could not be imported."


class ApplicationWindow(MainWindow):
    """The shell, plus a session, plus the screens the session allows."""

    def __init__(
        self,
        session: Session,
        *,
        geometry: Any = None,
        settings: Settings | None = None,
        theme: ThemeManager | None = None,
        path_store: PathStore | None = None,
        secrets: SecretStore | None = None,
        create_params: Any = None,
        today: date | None = None,
        ask_where_to_create: Callable[[], str | None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(geometry=geometry, parent=parent)
        self.session = session
        self.settings = settings if settings is not None else Settings()
        self.theme = theme
        self.secrets: SecretStore = secrets if secrets is not None else NoSecrets()
        self._today = today
        self._create_params = create_params
        self._ask_where = ask_where_to_create or self._browse_for_new
        self._worker: CreateWorker | None = None
        self._mounted = False

        # `takeCentralWidget` rather than letting `setCentralWidget` replace
        # it: the replaced widget is deleted, and this one is going straight
        # back in as the first page of the gate.
        shell = self.takeCentralWidget()
        if shell is None:  # pragma: no cover - MainWindow always sets one
            raise RuntimeError("the shell has no central widget to put behind a lock")
        self._shell = shell
        self.gate = QStackedWidget()
        self.gate.addWidget(shell)

        self._path_store = path_store
        self.unlock_view = UnlockView(
            session,
            store=path_store,
            secrets=self.secrets,
            ask_where_to_create=self._ask_where,
            create_params=create_params,
        )
        self.unlock_view.unlocked.connect(self.on_unlocked)
        self.gate.addWidget(self.unlock_view)

        self.onboarding: OnboardingWizard | None = None
        self.setCentralWidget(self.gate)

        self.auto_lock = AutoLock(session, parent=self)
        self.auto_lock.locked.connect(self._on_locked)

        # Sleep and screen lock. `SystemLockWatcher` was written,
        # exported and never once built, so the two events the design
        # calls out by name - the computer going to sleep, and Windows
        # locking the screen - left an unlocked database on screen for
        # whoever walked past next. `install` needs a real window
        # handle and is therefore called from `watch_the_computer`,
        # once the window has been shown.
        self.system_lock = SystemLockWatcher(parent=self)
        self.system_lock.system_locked.connect(self.auto_lock.lock_now)

        QShortcut(QKeySequence("Ctrl+L"), self, self.lock)
        QShortcut(QKeySequence("Ctrl+I"), self, self.import_statements)
        self.import_requested.connect(self.import_statements)
        self.auto_categorise_requested.connect(self.categorise_everything)

        self._show_gate()

    # -- which of the three things the window is showing --------------------

    @property
    def is_showing_screens(self) -> bool:
        return self.gate.currentWidget() is self._shell

    @property
    def is_mounted(self) -> bool:
        """Whether the real screens are in place, rather than placeholders."""
        return self._mounted

    def _show_gate(self) -> None:
        """Show whichever way in this run needs.

        A first run gets the wizard and a later one gets the unlock card.
        "First" means no database has ever been opened on this machine,
        not that none exists: somebody restoring a backup onto a new
        computer has a database and should be asked for a passphrase,
        and the wizard would offer to make a second one.
        """
        if self.unlock_view.path is None and self.session.path is None:
            self.show_onboarding()
        else:
            self.gate.setCurrentWidget(self.unlock_view)
            # Once, here, at the start of the run. `_on_locked` does not
            # call it: see `UnlockView.try_remembered`.
            self.unlock_view.try_remembered()

    def show_onboarding(self) -> OnboardingWizard:
        wizard = OnboardingWizard(
            self.session, today=self._today, can_remember=self.secrets.is_available
        )
        wizard.create_requested.connect(self._create_from_wizard)
        wizard.import_requested.connect(self._import_from_wizard)
        wizard.finished.connect(self._finish_onboarding)
        self.onboarding = wizard
        self.gate.addWidget(wizard)
        self.gate.setCurrentWidget(wizard)
        return wizard

    def _finish_onboarding(self) -> None:
        self.on_unlocked()
        if self.onboarding is not None:
            self.gate.removeWidget(self.onboarding)
            self.onboarding.deleteLater()
            self.onboarding = None

    # -- making a database from the wizard ---------------------------------

    def _browse_for_new(self) -> str | None:
        chosen, _ = QFileDialog.getSaveFileName(
            self, tr(CREATE_TITLE), str(Path.home()), file_filter()
        )
        return chosen or None

    def _create_from_wizard(self, passphrase: str) -> None:
        """Derive the key off the UI thread, then tell the wizard.

        The wizard emits the passphrase rather than acting on it for
        exactly this reason: Argon2id at the real cost takes a second or
        two, and a wizard that froze at the first thing a new user ever
        does would be the first impression this application makes.
        """
        where = self._ask_where()
        if not where:
            return
        path = Path(where)
        if path.suffix != SUFFIX:
            path = path.with_suffix(SUFFIX)

        worker = CreateWorker(self.session, path, passphrase, params=self._create_params)
        worker.created.connect(lambda key: self._created(key, path))
        worker.failed.connect(self._creation_failed)
        self._worker = worker
        worker.start()

    def _created(self, recovery_key: str | None, path: Path) -> None:
        """The database exists. Seal the password first, then move on.

        Before `database_created`, which is what makes the wizard drop
        the password: after that call there is nothing left to seal.
        """
        if self.onboarding is None:
            return
        if self.onboarding.wants_remembering:
            self.secrets.remember(path, self.onboarding.passphrase_page.typed)
        self.onboarding.database_created(recovery_key, path)

    def _creation_failed(self, error: object) -> None:
        QMessageBox.warning(self, "FinTrack", f"{tr(CREATE_FAILED)} {error}")

    def _import_from_wizard(self) -> None:
        rows = self.import_statements()
        if self.onboarding is not None:
            self.onboarding.statement_imported(rows)

    # -- unlocking and locking ---------------------------------------------

    def on_unlocked(self) -> None:
        """A session has a database. Build the screens over it."""
        self.mount_screens()
        self.gate.setCurrentWidget(self._shell)
        path = self.session.path
        self._write_down(path)
        self.status.set_database(path.name if path is not None else None)
        self.status.set_locked(locked=False)
        self.status.set_last_import(last_import_at(self.session.repositories))
        self.auto_lock.start()
        # Whatever was left unfiled last time, filed now, without being
        # asked. It seeds nothing: a ledger with no rules yet has never
        # been categorised and opening it is not the moment to start
        # writing categories into somebody's database. It is the moment
        # to finish a job that was already begun.
        if self.session.repositories.rules.list_all():
            filed = self._categorise_pass(quiet=True)
            if filed is not None and filed.filed:
                self.refresh_screens()

    def _write_down(self, path: Path | None) -> None:
        """Record which database this was, so the next run offers it.

        **The bug this fixes.** `UnlockView` wrote the path down when
        somebody unlocked, and that was the only place it was written.
        A database made in the onboarding wizard never goes through an
        unlock - it is created and opened in one step - so its path was
        never recorded. The next launch found nothing remembered,
        decided this was a first run, and offered to create a database
        all over again. Somebody could make a database every day for a
        week and be asked to make another one every morning.

        Here rather than in `_created` because this is the one place
        every way of opening a database passes through: the wizard, the
        unlock card, "open another", and restoring from a backup. A fix
        in the creation handler alone would have left the next
        route in waiting to break the same way.
        """
        if path is None or self._path_store is None:
            return
        self._path_store.write(str(path))
        # So a lock, straight after creating, offers this database
        # rather than an empty card.
        self.unlock_view.set_path(path)

    def watch_the_computer(self, application: QCoreApplication) -> bool:
        """Start noticing sleep and screen lock. Returns whether it took.

        Separate from the constructor because registering for session
        notifications needs a window handle, and a window has none
        until it has been shown. `main.py` calls this next to
        `auto_lock.watch`, which is the same shape of thing.
        """
        return self.system_lock.install(application, self)

    def lock(self) -> None:
        """Put the window back behind the passphrase, by hand."""
        self.auto_lock.lock_now(LockReason.USER)

    def _on_locked(self, reason: object) -> None:
        self.unmount_screens()
        self.auto_lock.stop()
        self.status.set_database(None)
        self.status.set_last_import(None)
        self.status.set_locked(locked=True)
        # No `unlock_view.set_path` here. The view already holds the path
        # it unlocked, `Session` keeps its own through a lock, and the two
        # cannot disagree - every way of changing one changes the other.
        # It was a line no mutation could make fail, so it is gone.
        self.gate.setCurrentWidget(self.unlock_view)

    # -- the screens --------------------------------------------------------

    def mount_screens(self) -> None:
        """Build every screen against the open database.

        All nine at once rather than on first visit. The expensive part
        of a screen is its first query, and doing those behind the
        progress bar somebody is already watching is better than a
        quarter-second stall the first time they click each sidebar
        entry. S56's budget for drawing a screen is 100 ms and these
        are measured against it.
        """
        repos = self.session.repositories
        today = self._today
        day = today if today is not None else date.today()
        mode = Mode.LIGHT

        service = AlertService()
        source = sweep_for(repos, today=day)
        shown = service.current(source, today=day)

        overview = OverviewView(
            repos, today=today, attention=attention_from(shown.alerts), mode=mode
        )
        overview.alerts_requested.connect(lambda: self.navigator.go_to(Screen.ALERTS))
        overview.net_worth_requested.connect(lambda: self.navigator.go_to(Screen.NET_WORTH))

        transactions = TransactionsView(repos, today=today)
        # Three ways in, one method. The heading row's button, this
        # screen's empty state and Ctrl+I all call `import_statements`,
        # so none of them can quietly stop working while the others
        # carry on - `test_application.py` presses each and asserts the
        # same wizard opens.
        transactions.import_requested.connect(self.import_statements)
        budget = BudgetView(repos, today=today)
        calendar = CalendarView(repos, today=today)
        reports = ReportsView(ReportService(repos), today=today, mode=mode)
        accounts = AccountsView(repos, today=today)
        net_worth = NetWorthView(repos, today=today, mode=mode)
        alerts = AlertsView(service, source, today=today)
        settings = SettingsView(
            self.settings,
            database=self.session.database,
            secrets=self.secrets,
            database_path=self.session.path,
        )
        settings.setting_changed.connect(self.apply_setting)
        settings.backup_requested.connect(self.back_up_now)
        settings.everything_export_requested.connect(self.export_everything)
        settings.everything_import_requested.connect(self.import_everything)

        # Every one of these was a control that did nothing. The signals
        # existed, the screens emitted them, the dialogs and panels on
        # the other end were written and tested - and nothing joined the
        # two, so pressing "Check" on an account, or the action on an
        # alert, or Categorise in the detail pane, or the tag and split
        # shortcuts, moved nothing on screen. `tests/ui/test_wiring.py`
        # asks Qt itself whether anything is listening, screen by
        # screen, so this cannot happen again quietly.
        overview.attention_chosen.connect(lambda _alert: self.navigator.go_to(Screen.ALERTS))
        alerts.acted.connect(self.act_on_alert)
        accounts.reconcile_requested.connect(self.reconcile_account)
        accounts.add_requested.connect(self.add_account)
        budget.budget_set.connect(self.set_budget)
        transactions.categorise_requested.connect(self.categorise)
        transactions.tag_requested.connect(self.tag)
        transactions.split_requested.connect(self.split)
        transactions.action_done.connect(self._say_what_happened)
        reports.export_requested.connect(self.export_report)
        settings.passphrase_changed.connect(self._password_changed)

        pages: tuple[tuple[Screen, QWidget], ...] = (
            (Screen.OVERVIEW, overview),
            (Screen.TRANSACTIONS, transactions),
            (Screen.BUDGET, budget),
            (Screen.CALENDAR, calendar),
            (Screen.REPORTS, reports),
            (Screen.ACCOUNTS, accounts),
            (Screen.NET_WORTH, net_worth),
            (Screen.ALERTS, alerts),
            (Screen.SETTINGS, settings),
        )
        for screen, widget in pages:
            drill = getattr(widget, "drill_through", None)
            if drill is not None:
                drill.connect(self.drill_to_transactions)
            self.set_page(screen, widget)
        self._mounted = True

    # -- acting on what a screen asked for ---------------------------------

    WHERE_TO_FIX: Final[dict[str, Screen]] = {
        "budget_warning": Screen.BUDGET,
        "budget_exceeded": Screen.BUDGET,
        "projected_overrun": Screen.BUDGET,
        "duplicate_charge": Screen.TRANSACTIONS,
        "price_rise": Screen.TRANSACTIONS,
        "unusual_amount": Screen.TRANSACTIONS,
        "unparsed_rows": Screen.TRANSACTIONS,
        "missing_payment": Screen.CALENDAR,
        "projected_negative": Screen.CALENDAR,
        "reconciliation_gap": Screen.ACCOUNTS,
    }
    """Which screen can do something about each kind of alert.

    An alert says what is wrong and offers an action; the action has
    to arrive somewhere a person can act. Keyed on the string value
    rather than the `Kind` member because Qt flattens a `StrEnum`
    through `QVariant` and hands back a plain `str`.
    """

    def act_on_alert(self, alert: object) -> None:
        """Take somebody to where the alert can be dealt with."""
        kind = str(getattr(alert, "kind", ""))
        self.navigator.go_to(self.WHERE_TO_FIX.get(kind, Screen.TRANSACTIONS))

    def add_account(self) -> int:
        """Ask for a new account and write it. Returns how many were added.

        The shell owns this rather than the Accounts screen, because
        writing an account is a change to the database and a screen
        that writes is a screen that has to know about sessions,
        locks and refreshes.
        """
        if self.session.is_locked:
            return 0
        dialog = AccountDialog(today=self._today, parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return 0
        repos = self.session.repositories
        added = dialog.accounts()
        for account in added:
            repos.accounts.add(account)
        if added:
            self.refresh_screens()
            named = added[0].name if len(added) == 1 else tr(SOME_ACCOUNTS).format(len(added))
            self.show_toast(f"{tr(ACCOUNT_ADDED)} {named}")
        return len(added)

    def reconcile_account(self, account: object) -> None:
        """Show what the statement says against what the ledger says.

        `ReconcilePanel` was written, exported and never once built:
        the "Check" button on an account card emitted and nothing
        received, so the whole reconciliation screen existed only in
        its own tests.
        """
        if self.session.is_locked or not isinstance(account, Account):
            return
        panel = ReconcilePanel(self.session.repositories, account)
        self.show_in_detail(account.name, panel)

    def categorise(self, ids: object) -> None:
        """Put a category on the chosen rows, in one undoable batch."""
        chosen = self._rows(ids)
        if not chosen:
            return
        repos = self.session.repositories
        # A ledger starts with no categories and nothing else in the
        # application makes one, so this dialog used to open on an empty
        # list - a picker with nothing to pick. Seeding here rather than
        # on unlock keeps it a thing the user asked for by opening the
        # dialog, instead of a write that happens to their database
        # because they opened the program.
        seed_starter_data(repos)
        picker = CategoryPicker(
            repos.categories.list_all(), selection=chosen, repos=repos, parent=self
        )
        picker.chosen.connect(lambda choice: self._write_category(choice))
        picker.exec()

    def _write_category(self, choice: object) -> None:
        repos = self.session.repositories
        result = TransactionService(repos).categorise(
            list(getattr(choice, "ids", ())), getattr(choice, "category_id", None)
        )
        self._say_what_happened(result)
        self.refresh_screens()

    def categorise_everything(self) -> None:
        """Seed the categories if there are none, then file what can be filed.

        **The link that was missing.** S20 built a rules engine and S21
        a categoriser over it, and the build plan recorded the same gap
        under both: nothing calls this yet. This is the call. Until it
        existed, every imported row read "Uncategorised" for good and
        the Budget and Reports screens had nothing to group by.

        This is the button's handler, and the one that always says what
        happened - including when the answer is "nothing", which is the
        only honest reply to somebody who just pressed a button.
        """
        self._categorise_pass(quiet=False)
        if self._mounted:
            self.refresh_screens()

    def _categorise_pass(self, *, quiet: bool) -> FilingResult | None:
        """One automatic pass: seed if needed, file what can be filed.

        **Three callers, one of which is a button.** The other two are
        the import, which runs it on the rows it has just written, and
        the unlock, which runs it on whatever was left unfiled last
        time. Categorising is not a thing the user should have to
        remember to do; the button is for running it again, not for
        making it happen at all.

        `quiet` is about silence, never about secrecy. A pass that
        files nothing says so when a person asked for it and keeps
        still when it ran by itself on an unlock - but a pass that
        files something always shows its count and its Undo, whoever
        started it. Rows the user filed by hand are not touched, every
        decision records the layer that made it, and the whole pass is
        in the audit log.
        """
        if self.session.is_locked:
            return None
        repos = self.session.repositories
        seed_starter_data(repos)
        result = categorise_unfiled(repos)

        if result.filed:
            sentence = tr(FILED_ALL) if not result.left_alone else tr(FILED_SOME)
            service = TransactionService(repos)
            batches = result.batch_ids
            self.show_toast(
                sentence.format(filed=result.filed, left=result.left_alone),
                undo=lambda: self._undo_batches(service, batches),
            )
        elif not quiet:
            self.show_toast(tr(FILED_NONE))

        # No refresh here. Every caller either refreshes already - the
        # import does, for rows this pass had nothing to do with - or
        # knows better than this function whether anything is on screen
        # to refresh. Doing it here as well rebuilt nine screens twice
        # for one import, which a test caught by counting.
        return result

    def _undo_batches(self, service: TransactionService, batch_ids: Sequence[str]) -> None:
        """Put a whole automatic pass back.

        One pass writes one batch per category, so undoing it is several
        batches rather than one. They go back in reverse order for the
        same reason any stack does - it costs nothing and it is the only
        order that is right if they ever stop being independent.
        """
        for batch_id in reversed(list(batch_ids)):
            service.undo(batch_id)
        self.refresh_screens()

    def set_budget(self, category_id: int, amount: object) -> None:
        """Write one category's budget for the month on screen.

        **This is the write that was missing.** `BudgetRepository.add`
        existed, `figures.budget_rows` read it back, and the screen drew
        the result - but nothing in the application ever called `add`,
        so the only budgets that could appear were ones a test or an
        imported backup had put there. Typing in the field moved a
        number on screen and nothing else, and it was gone on the next
        refresh.

        `INSERT OR REPLACE` against the table's
        `UNIQUE (category_id, period_type, period_start)` means editing
        the same category twice updates one row rather than growing a
        pile of them.

        A negative budget is refused by `Budget.__post_init__`; rather
        than show a dialog for a typo, the row is left as it was and the
        screen refreshed, which puts the old figure back in the field.
        """
        if self.session.is_locked or not isinstance(amount, Money):
            return
        repos = self.session.repositories
        start = month_start(date.today() if self._today is None else self._today)
        existing = {
            budget.category_id: budget
            for budget in repos.budgets.for_period(BudgetPeriod.MONTH, start)
        }
        try:
            repos.budgets.add(
                Budget(
                    category_id=category_id,
                    period=BudgetPeriod.MONTH,
                    period_start=start,
                    amount=amount,
                    # Kept, because rollover is set elsewhere and writing
                    # a budget is not a statement about it.
                    rollover=category_id in existing and existing[category_id].rollover,
                )
            )
        except (ValueError, RepositoryError):
            self.refresh_screens()
            return
        self.refresh_screens()

    def tag(self, ids: object) -> None:
        """Add or take off a tag across the chosen rows."""
        chosen = self._rows(ids)
        if not chosen:
            return
        repos = self.session.repositories
        picker = TagPicker(repos.tags.list_all(), selection_size=len(chosen), parent=self)
        numbers = [row.id for row in chosen if row.id is not None]
        service = TransactionService(repos)
        picker.applied.connect(lambda name: self._after(service.tag(numbers, name)))
        picker.removed.connect(lambda name: self._after(service.untag(numbers, name)))
        picker.exec()

    def split(self, ids: object) -> None:
        """Divide one transaction between categories.

        One, not many: a split is a statement about a particular
        amount, and there is no sensible way to divide four different
        amounts by one set of parts.
        """
        chosen = self._rows(ids)
        if len(chosen) != 1:
            QMessageBox.information(self, "FinTrack", tr(SPLIT_ONE_AT_A_TIME))
            return
        repos = self.session.repositories
        row = chosen[0]
        editor = SplitEditor(row, repos.categories.list_all(), parent=self)
        editor.saved.connect(lambda parts: self._write_splits(row, parts))
        editor.cleared.connect(lambda: self._write_splits(row, ()))
        editor.exec()

    def _write_splits(self, row: Transaction, parts: Sequence[Split]) -> None:
        if row.id is None:
            return
        self.session.repositories.transactions.set_splits(row.id, list(parts))
        self.refresh_screens()

    def export_report(self, rows: object) -> Path | None:
        """Write the report on screen to a CSV file.

        **`ReportsView._export` has only ever emitted.** Its whole body
        is one `emit`, and nothing received it, so the Export button
        was connected to a method that did nothing - which the button
        audit cannot see, because the button *is* connected. Only
        asking who listens to the signal finds it.

        **It writes through `storage/exporter.py` now, and it did not
        before.** That module was built with CSV, XLSX and PDF writers
        and 939 lines of tests, and nothing in the application ever
        imported it: this method held its own four-line `csv.writer`
        instead, so the README's "CSV, XLSX and PDF" was true of the
        code and false of the product. The writers were not missing,
        they were unreachable - the same defect as the rules engine
        and the categoriser before them.

        The format follows the extension the person picks in the save
        dialog, because that is the control they are already using to
        say where it goes. PDF is offered last and deliberately: the
        base-14 fonts a reader is guaranteed to have cannot encode
        Hebrew, so an Israeli merchant name comes out as question
        marks. `write_pdf` says so in its own docstring; the warning
        here is for the person about to do it.
        """
        if not isinstance(rows, (list, tuple)):
            return None
        table = [[str(cell) for cell in row] for row in rows if isinstance(row, (list, tuple))]
        if not table:
            return None
        if bool(self.settings.get(WARN_PLAINTEXT)):
            answer = QMessageBox.question(
                self,
                "FinTrack",
                tr(EXPORT_IS_PLAIN),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return None
        start = self.session.path.parent if self.session.path is not None else Path.home()
        where, _ = QFileDialog.getSaveFileName(
            self, tr(EXPORT_TITLE), str(start / "report.csv"), REPORT_FILTERS
        )
        if not where:
            return None
        path = Path(where)
        writer = REPORT_WRITERS.get(path.suffix.lower(), write_table_csv)
        if writer is write_pdf:
            answer = QMessageBox.question(
                self,
                "FinTrack",
                tr(PDF_DROPS_HEBREW),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return None
        try:
            writer(path, table)
        except (OSError, ExportError) as error:
            QMessageBox.warning(self, "FinTrack", f"{tr(EXPORT_FAILED)} {error}")
            return None
        self.show_toast(f"{tr(EXPORTED)} {path.name}")
        return path

    def _password_changed(self) -> None:
        """Drop a remembered password that is no longer the password.

        The sealed blob is the old one the instant the password
        changes, so "Open without asking on this computer" would fail
        on the next launch and quietly turn itself off. Saying so now,
        while the person is still on the screen where they changed it,
        is the difference between a setting that was switched off and
        a setting that looks broken.
        """
        path = self.session.path
        if path is None or not self.secrets.is_available:
            return
        if self.secrets.remembers(path):
            self.secrets.forget(path)
            self.show_toast(tr(REMEMBERING_TURNED_OFF))

    def back_up_now(self) -> None:
        """Write a backup where the settings say, now.

        The "Back up now" button emitted and nothing listened, so the
        one control in the application that protects somebody against
        losing everything did nothing at all when pressed.
        """
        path = self.session.path
        if path is None:
            return
        into = str(self.settings.get(BACKUP_FOLDER) or "").strip()
        folder = Path(into) if into else path.parent
        try:
            folder.mkdir(parents=True, exist_ok=True)
            written = backup.create(path, folder)
        except (OSError, backup.BackupError) as error:
            QMessageBox.warning(self, "FinTrack", f"{tr(BACKUP_FAILED)} {error}")
            return
        self.show_toast(f"{tr(BACKED_UP)} {written.name}")

    def export_everything(self) -> None:
        """Write the whole ledger as plain JSON, after saying what that means.

        `storage/exporter.py` has been able to do this since S50 and nothing
        ever called it, so the README's "if this project is abandoned
        tomorrow, nothing is trapped" was a promise the application could not
        keep. A backup is not the same promise: it is the encrypted file, and
        it opens with this program and no other.
        """
        if self.session.is_locked:
            return
        answer = QMessageBox.question(
            self,
            "FinTrack",
            tr(EVERYTHING_WARNING),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer is not QMessageBox.StandardButton.Yes:
            return
        name, _ = QFileDialog.getSaveFileName(
            self, tr("Export everything"), "fintrack-export.json", EVERYTHING_FILTER
        )
        if not name:
            return
        path = Path(name)
        if not path.suffix:
            path = path.with_suffix(".json")
        try:
            written = write_json(path, dump(self.session.repositories))
        except (OSError, ExportError) as error:
            QMessageBox.warning(self, "FinTrack", f"{tr(EVERYTHING_FAILED)} {error}")
            return
        self.show_toast(f"{tr(EVERYTHING_EXPORTED)} {written.name}")

    def import_everything(self) -> None:
        """Read a JSON export into the open ledger, additively.

        **It adds; it does not replace.** `restore_into` writes rows into
        whatever is already there, so importing the same file twice gives two
        copies - unlike a statement import, which de-duplicates. That is the
        honest behaviour for a restore into a ledger somebody has been using,
        and it is the thing they have to be told before and not after.
        """
        if self.session.is_locked:
            return
        name, _ = QFileDialog.getOpenFileName(
            self, tr("Import a JSON export"), "", EVERYTHING_FILTER
        )
        if not name:
            return
        answer = QMessageBox.question(
            self,
            "FinTrack",
            tr(RESTORE_WARNING),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer is not QMessageBox.StandardButton.Yes:
            return
        try:
            counts = restore_into(self.session.repositories, read_json(Path(name)))
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "FinTrack", f"{tr(RESTORE_FAILED)} {error}")
            return
        written = counts.get("transactions", 0)
        self.show_toast(f"{tr(RESTORED)} {Path(name).name}: {written}")
        self.refresh_screens()

    def _rows(self, ids: object) -> list[Transaction]:
        """The chosen transactions, or none if the session is locked."""
        if self.session.is_locked or not isinstance(ids, (list, tuple, set)):
            return []
        repos = self.session.repositories
        found: list[Transaction] = []
        for number in ids:
            if isinstance(number, int):
                found.append(repos.transactions.get(number))
        return found

    def _after(self, result: object) -> None:
        self._say_what_happened(result)
        self.refresh_screens()

    def _say_what_happened(self, result: object) -> None:
        """Announce a bulk action, which until now announced itself to
        nobody: `action_done` was emitted after every categorise, tag
        and delete and there was no receiver, so a person pressing
        Delete on forty rows got no confirmation that anything had
        happened."""
        # `message` is a method on `BulkResult`, not an attribute. This
        # read it with `getattr` and checked `isinstance(..., str)`,
        # which a bound method is not - so the guard was always false
        # and the toast this function exists to show never appeared.
        # The docstring above describes a fix that stopped one layer
        # short of working.
        speak = getattr(result, "message", None)
        message = speak() if callable(speak) else speak
        if isinstance(message, str) and message:
            self.show_toast(message)

    def apply_setting(self, key: str, value: object) -> None:
        """Make a changed preference visible at once.

        The Settings screen writes the value and says what changed; it
        does not reach into the application to apply it, which is
        right - a screen that restyled the window would be a screen
        that had to know about the window. But nothing was listening,
        so choosing dark mode saved "dark" and left the window white
        until it was restarted, and the setting looked broken rather
        than unwired.

        Only the two that are visible immediately. The rest are read
        where they are used, and applying them here would be a second
        place that decides what a setting means.
        """
        if self.theme is None:
            return
        if key == THEME:
            self.theme.apply(Mode(str(value)))
        elif key == FONT_SCALE:
            self.theme.set_scale(float(str(value)))

    def unmount_screens(self) -> None:
        for screen in Screen:
            self.set_page(screen, None)
        self._mounted = False

    def drill_to_transactions(self, filters: object) -> None:
        """Every screen's drill-through lands in the same place.

        The filter is applied before the screen is shown rather than
        after, so the table is never drawn once with everything in it
        and again with the selection.
        """
        page = self.page(Screen.TRANSACTIONS)
        if isinstance(page, TransactionsView) and isinstance(filters, TransactionFilter):
            page.show_filters(filters)
        self.navigator.go_to(Screen.TRANSACTIONS)

    def refresh_screens(self) -> None:
        """Read the database again on every screen that can.

        Called after an import, which is the one thing that changes
        every figure in the application at once.
        """
        for screen in Screen:
            refresh = getattr(self.page(screen), "refresh", None)
            if callable(refresh):
                refresh()

    # -- importing ----------------------------------------------------------

    def import_statements(self) -> int:
        """Run the import wizard. Returns how many rows were written."""
        if self.session.is_locked:
            return 0
        repos = self.session.repositories
        accounts: Sequence[Account] = repos.accounts.list_all()
        if not accounts:
            # It used to say "Add an account before importing" and stop
            # there, which told somebody to do a thing without saying
            # where - and there was nowhere, because nothing outside
            # the onboarding wizard could add an account at all. Now it
            # offers, and the offer works.
            answer = QMessageBox.question(
                self,
                "FinTrack",
                tr(NOTHING_TO_IMPORT_INTO),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return 0
            if not self.add_account():
                return 0
            accounts = repos.accounts.list_all()

        wizard = ImportWizard(ImportService(repos), accounts=accounts, parent=self)
        written: list[int] = []
        wizard.finished_importing.connect(lambda outcome: written.append(outcome.imported))
        wizard.exec()

        rows = written[0] if written else 0
        if rows:
            self.status.set_last_import(last_import_at(repos))
            # The rows exist; categorising them is not a second errand
            # for the user to remember. This is the one caller that
            # seeds, because an import is the first moment a ledger
            # certainly wants categories - there is now something to
            # put in them.
            self._categorise_pass(quiet=True)
            self._link_transfers()
            if self._mounted:
                self.refresh_screens()
        return rows

    def _link_transfers(self) -> None:
        """Pair the movements between the user's own accounts.

        Run here rather than inside the import because a transfer's two legs
        usually arrive in two different files: the debit in the bank
        statement, the credit in the savings export. Matching the ledger
        after each import is what finds the pair whenever the second half
        turns up.

        Quiet when it finds nothing, which is every import for a household
        with one account. It says so only when it has done something, and it
        says how many it would not do on its own - those stay exactly as
        they were until somebody says.
        """
        if self.session.is_locked:
            return
        # An import that worked must not report failure because the pass that
        # runs after it did not: the rows are written either way, and the
        # transfers can be found again on the next one.
        with suppress(Exception):
            repos = self.session.repositories
            result = link_transfers(repos)
            if result.changed_anything:
                ids = result.linked_ids
                self.show_toast(
                    result.summary(),
                    undo=lambda: self._undo_transfers(ids),
                )

    def _undo_transfers(self, transfer_ids: tuple[int, ...]) -> None:
        if self.session.is_locked:
            return
        unlink(self.session.repositories, transfer_ids)
        self.refresh_screens()

    # -- shutting down ------------------------------------------------------

    def closeEvent(self, event: object) -> None:
        """Save the geometry, then close the database.

        In that order, because `save_geometry` writes to a settings file
        and closing the database runs `PRAGMA optimize`, and a failure in
        the second should not cost the first.
        """
        super().closeEvent(event)
        if not self.session.is_locked:
            self.session.lock(LockReason.USER)


def build_window(
    *,
    organisation: str,
    application: str,
    session: Session | None = None,
    theme: ThemeManager | None = None,
    today: date | None = None,
) -> ApplicationWindow:
    """The window `main` shows, with its real stores attached."""
    from PySide6.QtCore import QStandardPaths

    from fintrack.storage.secrets import store_in
    from fintrack.ui.shell.main_window import SettingsGeometry
    from fintrack.ui.shell.preferences import QtSettings
    from fintrack.ui.views.unlock import SettingsPath

    settings = QSettings(organisation, application)
    data_folder = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation)
    return ApplicationWindow(
        session if session is not None else Session(),
        geometry=SettingsGeometry(settings),
        settings=Settings(QtSettings(settings)),
        theme=theme,
        path_store=SettingsPath(settings),
        secrets=store_in(Path(data_folder) if data_folder else None),
        today=today,
    )


__all__ = [
    "CREATE_FAILED",
    "CREATE_TITLE",
    "DATABASE_FILES",
    "NOTHING_TO_IMPORT_INTO",
    "SUFFIX",
    "ApplicationWindow",
    "build_window",
    "file_filter",
]
