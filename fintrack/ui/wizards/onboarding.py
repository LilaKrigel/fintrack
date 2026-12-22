"""The first run: four steps from an empty disk to a populated Overview.

docs/DESIGN.md section 8 names the four - set a passphrase, add
accounts, import a statement, see a report - and the goal on line 29
is "first run to first useful report without reading documentation".
The shape of this module is an attempt to make that goal checkable
rather than aspirational.

**The steps are an enum and the transitions are pure functions.** The
same decision S43 made, for the same reason: a wizard whose flow
lives in button handlers is one where "the statement step is skipped
when there are no accounts" can only be verified by clicking, and
only along the paths somebody thought to click. `path_through` gives
the whole route from two arguments, so every route has a test.

**This wizard crosses a line the import wizard never does.** S43
writes nothing until its last step and cancelling leaves the ledger
untouched. Here, step one *creates a database*, and nothing after it
can un-create one. So the point of no return is named - `Step.writes`
is true for `PASSPHRASE` alone - and the acknowledgement that guards
it is a checkbox rather than a paragraph.

**The no-recovery warning must be acknowledged, not merely shown.** A
sentence somebody scrolled past is not informed consent, and this is
the one mistake in the whole application that cannot be undone,
apologised for or worked around: there is no key escrow, so a lost
passphrase is a lost household ledger. `PassphrasePage.is_ready` is
false until the box is ticked, and no amount of valid typing makes it
true.

**Both later steps are skippable and the wizard still finishes.** A
person who wants to look around first should not have to invent an
account to get out of the wizard, and one who skips everything lands
on an Overview that teaches rather than a wizard that nags.

**"Under ten minutes without documentation" is tested as a budget.**
Ten minutes is not assertable, but the thing that makes a first run
long is countable: how many fields must be filled and how many
decisions made before the application is usable. `REQUIRED_OF_A_NEW_USER`
states that number and a test holds it, so a fifth mandatory step
cannot be added without somebody deciding to raise it.

Known seams, recorded rather than papered over:

* Creating a database derives a key, which takes a second or two, so
  it runs on S42's `CreateWorker` rather than a copy. Importing one
  view's worker into a wizard is a smaller wrong than two workers
  that can disagree about what creating a database means.
* The statement step hands off to S43's wizard rather than embedding
  it. The handoff is a signal: this package does not own that one and
  may not change its files.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from pathlib import Path
from typing import Final

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from fintrack.core.models import Account, AccountKind
from fintrack.core.money import Money, MoneyError
from fintrack.services.session import Session
from fintrack.ui.i18n import names, tr
from fintrack.ui.theme import tokens
from fintrack.ui.views.settings import ADVISED_LENGTH, MISMATCH, SHORT_WARNING
from fintrack.ui.views.unlock import NO_RECOVERY_WARNING, WRITE_IT_DOWN

REMEMBER_HERE: Final = "Open without asking on this computer"
REMEMBER_MEANS: Final = (
    "Anyone using this Windows account can then open your finances without the "
    "password. The file stays encrypted everywhere else."
)

ACKNOWLEDGE: Final = "I understand that a lost password cannot be recovered"
"""Ticked, not read. This is the one mistake in the application that
cannot be undone, apologised for or worked around."""

KEPT_IT: Final = "I have written the recovery key down"

REQUIRED_OF_A_NEW_USER: Final = 3
"""How many things a person must supply before the application is
usable: a passphrase, its confirmation, and the acknowledgement.

Not a measurement of ten minutes - nothing here can measure that. It
is the countable thing underneath it, held by a test so that a fifth
mandatory step cannot arrive without somebody deciding to raise this
number."""

KINDS: Final = (
    AccountKind.CHECKING,
    AccountKind.CARD,
    AccountKind.SAVINGS,
    AccountKind.CASH,
    AccountKind.LOAN,
    AccountKind.INVESTMENT,
    AccountKind.PENSION,
    AccountKind.PROPERTY,
    AccountKind.OTHER,
)
"""Every kind, in the order a household meets them rather than
alphabetically or however the enum happens to be written. A current
account and a credit card are what nearly everybody starts with."""


class OnboardingError(ValueError):
    """A first run that cannot proceed as asked."""


# ---------------------------------------------------------------------------
# Where the user is, and where they go next
# ---------------------------------------------------------------------------


class Step(StrEnum):
    PASSPHRASE = "password"
    RECOVERY = "recovery"
    ACCOUNTS = "accounts"
    STATEMENT = "statement"
    DONE = "done"

    @property
    def writes(self) -> bool:
        """True for the step that cannot be taken back.

        Only `PASSPHRASE`: it creates the database. The accounts step
        writes rows, but a row can be deleted and a database that
        exists cannot be made not to have existed.
        """
        return self is Step.PASSPHRASE

    @property
    def is_optional(self) -> bool:
        """Whether a person can pass through without supplying anything.

        Both of the later steps are. Somebody who wants to look around
        first should not have to invent an account to get out of a
        wizard.
        """
        return self in (Step.ACCOUNTS, Step.STATEMENT)


TITLES: Final[dict[Step, str]] = {
    Step.PASSPHRASE: "Choose a password",
    Step.RECOVERY: "Your recovery key",
    Step.ACCOUNTS: "Add your accounts",
    Step.STATEMENT: "Import a statement",
    Step.DONE: "You are set up",
}
"""What the heading says on each step. A plain table so that the
audit in `ui/i18n/audit.py` can see the words: built with `.update()`
it was invisible to it, and "Choose a password" was the one string
on the first screen of a Hebrew first run still in English."""


def step_after_passphrase(*, recovery_key: str | None) -> Step:
    """Where a created database lands.

    A database made without a recovery key has nothing to show, and a
    page that said "here is your recovery key: none" would teach
    somebody that the key does not matter.
    """
    return Step.RECOVERY if recovery_key else Step.ACCOUNTS


def step_after_accounts(*, accounts: int) -> Step:
    """Whether there is anywhere to import into.

    Offering to import a statement with no account to put it in is
    offering a dead end, and a first run is exactly when a person has
    no way of knowing why the button does nothing.
    """
    return Step.STATEMENT if accounts > 0 else Step.DONE


def path_through(*, recovery_key: bool = True, accounts: int = 0) -> tuple[Step, ...]:
    """The pages somebody will see, from the two things that change it.

    One function rather than a transition per page, so that "what
    happens if somebody skips everything" is a question with an
    answer that can be read rather than clicked.

    `DONE` is not in it. It is where the wizard stops being, not a
    page, and counting it would make a two-page first run announce
    itself as three.
    """
    route: list[Step] = [Step.PASSPHRASE]
    if step_after_passphrase(recovery_key="key" if recovery_key else None) is Step.RECOVERY:
        route.append(Step.RECOVERY)
    route.append(Step.ACCOUNTS)
    if step_after_accounts(accounts=accounts) is Step.STATEMENT:
        route.append(Step.STATEMENT)
    return tuple(route)


# ---------------------------------------------------------------------------
# An account somebody is part-way through typing
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class AccountDraft:
    """One row of the accounts step, before it is an `Account`.

    A separate type from `Account` because half-typed is a state the
    model refuses to be in, and refusing it on every keystroke is how
    a form ends up shouting at somebody who is still typing.
    """

    name: str = ""
    kind: AccountKind = AccountKind.CHECKING
    balance: str = ""
    opening_date: date | None = None

    @property
    def is_blank(self) -> bool:
        """An untouched row, which is skipped rather than complained about."""
        return not self.name.strip() and not self.balance.strip()

    @property
    def problem(self) -> str | None:
        """What stops this becoming an account, or None.

        A blank row has no problem: it is not an account yet and
        saying so would mean every form opened with an error on it.
        """
        if self.is_blank:
            return None
        if not self.name.strip():
            return "an account needs a name"
        if self.balance.strip():
            try:
                Money.parse(self.balance)
            except MoneyError:
                return f"{self.balance!r} is not an amount"
        return None

    @property
    def is_ready(self) -> bool:
        return not self.is_blank and self.problem is None

    def to_account(self, *, today: date) -> Account:
        """The account this draft describes.

        `today` is passed in rather than read, because an opening date
        that depends on when the test runs is an opening date that
        makes a balance mean something different each day.
        """
        problem = self.problem
        if problem is not None:
            raise OnboardingError(problem)
        if self.is_blank:
            raise OnboardingError("a blank row is not an account")
        return Account(
            name=self.name.strip(),
            kind=self.kind,
            opening_date=self.opening_date or today,
            opening_balance=Money.parse(self.balance) if self.balance.strip() else Money.zero(),
        )


def accounts_from(drafts: Sequence[AccountDraft], *, today: date) -> list[Account]:
    """Every row somebody actually filled in.

    Blank rows are dropped rather than refused: a form with three
    empty rows on it is a form inviting three accounts, not demanding
    them.
    """
    return [draft.to_account(today=today) for draft in drafts if not draft.is_blank]


def first_problem(drafts: Sequence[AccountDraft]) -> str | None:
    for draft in drafts:
        problem = draft.problem
        if problem is not None:
            return problem
    return None


# ---------------------------------------------------------------------------
# Step one: the passphrase
# ---------------------------------------------------------------------------


class PassphrasePage(QWidget):
    """The only irreversible step, and the only one with a checkbox."""

    ready_changed = Signal(bool)

    def __init__(self, *, can_remember: bool = False, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._can_remember = can_remember
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(tokens.Space.S)

        self.lead = QLabel(
            tr(
                "Everything stays on this computer, encrypted with this password. "
                "Nothing is sent anywhere."
            )
        )
        self.lead.setProperty("role", "body")
        self.lead.setWordWrap(True)
        column.addWidget(self.lead)

        self.passphrase = QLineEdit()
        self.confirmation = QLineEdit()
        for field, label in (
            (self.passphrase, tr("Password")),
            (self.confirmation, tr("Password again")),
        ):
            field.setEchoMode(QLineEdit.EchoMode.Password)
            field.textChanged.connect(self._changed)
            column.addWidget(_labelled(label, field))

        self.hint = QLabel(
            tr("{} characters or more is a good target. Longer beats cleverer.").format(
                ADVISED_LENGTH
            )
        )
        self.hint.setProperty("role", "caption")
        self.hint.setWordWrap(True)
        column.addWidget(self.hint)

        self.warning = QLabel(tr(NO_RECOVERY_WARNING))
        self.warning.setProperty("role", "body")
        self.warning.setProperty("state", "critical")
        self.warning.setWordWrap(True)
        column.addWidget(self.warning)

        self.acknowledged = QCheckBox(tr(ACKNOWLEDGE))
        self.acknowledged.toggled.connect(self._changed)
        column.addWidget(self.acknowledged)

        # Offered here as well as on the unlock screen, because this is
        # where somebody decides how long a password to live with. Below
        # the acknowledgement on purpose: the sentence above it is about
        # losing the password for ever, and this box is the answer to
        # "then I will choose a short one".
        self.remember_here = QCheckBox(tr(REMEMBER_HERE))
        self.remember_here.setToolTip(tr(REMEMBER_MEANS))
        self.remember_here.setVisible(can_remember)
        column.addWidget(self.remember_here)

        self.problem = QLabel()
        self.problem.setProperty("role", "caption")
        self.problem.setWordWrap(True)
        column.addWidget(self.problem)

        # Advice, in warning colour, under the thing it is about.
        # A separate label from `problem` because the two are
        # different kinds of message and can both be true at once:
        # "that is short" and "those do not match".
        self.caution = QLabel()
        self.caution.setProperty("role", "caption")
        self.caution.setWordWrap(True)
        self.caution.setVisible(False)
        column.addWidget(self.caution)
        column.addStretch(1)

    @property
    def typed(self) -> str:
        return self.passphrase.text()

    @property
    def wants_remembering(self) -> bool:
        """Whether to leave the password on this computer.

        False whenever the offer was not made, so a caller never has to
        ask twice whether this machine can keep a secret.
        """
        return self._can_remember and self.remember_here.isChecked()

    def what_is_wrong(self) -> str | None:
        """Why this cannot be submitted yet, in the order a person
        would hit the problems."""
        if not self.passphrase.text():
            return None
        if self.confirmation.text() and self.passphrase.text() != self.confirmation.text():
            return MISMATCH
        return None

    def what_to_say(self) -> str | None:
        """A word about a short password, which is not a refusal.

        Separate from `what_is_wrong` on purpose: one of them stops
        the button working and the other does not, and a single
        method returning a string for both would be one `if` away
        from the length becoming a rule again.
        """
        typed = self.passphrase.text()
        if typed and len(typed) < ADVISED_LENGTH:
            return SHORT_WARNING.format(least=ADVISED_LENGTH)
        return None

    @property
    def is_ready(self) -> bool:
        """Typed, confirmed and acknowledged.

        The acknowledgement is part of the condition rather than a
        separate gate, so there is no path where valid typing alone
        gets somebody past the warning.
        """
        return (
            bool(self.passphrase.text())
            and self.passphrase.text() == self.confirmation.text()
            and self.acknowledged.isChecked()
        )

    def _changed(self) -> None:
        self.problem.setText(self.what_is_wrong() or "")
        self._say_caution(self.what_to_say())
        self.ready_changed.emit(self.is_ready)

    def _say_caution(self, text: str | None) -> None:
        """Put the warning colour on only while there are words in it.

        Setting `state="warning"` once in `__init__` left an empty
        label permanently declaring a warning, which is a widget whose
        entire content is a colour - the thing `docs/DESIGN.md` section
        6 forbids and `test_nothing_is_told_by_colour_alone` caught.
        The state arrives and leaves with the sentence, and the label
        is hidden in between so it takes no room either.
        """
        self.caution.setText(text or "")
        self.caution.setAccessibleName(text or "")
        self.caution.setProperty("state", "warning" if text else None)
        self.caution.setVisible(bool(text))
        style = self.caution.style()
        style.unpolish(self.caution)
        style.polish(self.caution)

    def forget(self) -> None:
        """Drop the passphrase once it has been used.

        A page holding it is a copy of it sitting in memory for as
        long as the window lives, which is the same reason S42's
        workers clear theirs.
        """
        self.passphrase.clear()
        self.confirmation.clear()


# ---------------------------------------------------------------------------
# Step one and a half: the recovery key
# ---------------------------------------------------------------------------


class RecoveryPage(QWidget):
    """The key, once, with a box to say it has been written down."""

    ready_changed = Signal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._key = ""

        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(tokens.Space.S)

        self.lead = QLabel(tr(WRITE_IT_DOWN))
        self.lead.setProperty("role", "body")
        self.lead.setWordWrap(True)
        column.addWidget(self.lead)

        self.key = QLabel()
        self.key.setProperty("role", "display")
        self.key.setWordWrap(True)
        self.key.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        column.addWidget(self.key)

        self.kept = QCheckBox(tr(KEPT_IT))
        self.kept.toggled.connect(lambda checked: self.ready_changed.emit(bool(checked)))
        column.addWidget(self.kept)
        column.addStretch(1)

    def show_key(self, key: str) -> None:
        if not key:
            raise OnboardingError("there is no recovery key to show")
        self._key = key
        self.key.setText(key)
        self.key.setAccessibleName(tr("Recovery key: {}").format(key))

    @property
    def shown(self) -> str:
        return self._key

    @property
    def is_ready(self) -> bool:
        return self.kept.isChecked()


# ---------------------------------------------------------------------------
# Step two: accounts
# ---------------------------------------------------------------------------


class AccountRow(QFrame):
    """One account being typed."""

    changed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("role", "row")

        row = QHBoxLayout(self)
        row.setContentsMargins(*(tokens.Space.S,) * 4)
        row.setSpacing(tokens.Space.S)

        self.name = QLineEdit()
        self.name.setPlaceholderText(tr("Name"))
        self.name.textChanged.connect(lambda _text: self.changed.emit())
        row.addWidget(self.name, 2)

        self.kind = QComboBox()
        for kind in KINDS:
            self.kind.addItem(names.account_kind(kind), kind.value)
        self.kind.currentIndexChanged.connect(lambda _index: self.changed.emit())
        self.kind.setAccessibleName(tr("Kind of account"))
        row.addWidget(self.kind, 1)

        self.balance = QLineEdit()
        self.balance.setPlaceholderText(tr("Opening balance"))
        self.balance.textChanged.connect(lambda _text: self.changed.emit())
        row.addWidget(self.balance, 1)

    @property
    def draft(self) -> AccountDraft:
        return AccountDraft(
            name=self.name.text(),
            kind=AccountKind(self.kind.currentData()),
            balance=self.balance.text(),
        )


class AccountsPage(QWidget):
    """As many rows as somebody wants, and skipping is one of them."""

    ready_changed = Signal(bool)

    def __init__(self, *, rows: int = 2, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.rows: list[AccountRow] = []

        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(tokens.Space.S)

        self.lead = QLabel(
            tr(
                "An opening balance is what the account held on the day you start "
                "tracking it. It can be left blank and set later."
            )
        )
        self.lead.setProperty("role", "body")
        self.lead.setWordWrap(True)
        column.addWidget(self.lead)

        self.rows_layout = QVBoxLayout()
        self.rows_layout.setSpacing(tokens.Space.XS)
        column.addLayout(self.rows_layout)

        self.add = QPushButton(tr("Add another"))
        self.add.clicked.connect(self.add_row)
        column.addWidget(self.add)

        self.problem = QLabel()
        self.problem.setProperty("role", "caption")
        self.problem.setWordWrap(True)
        column.addWidget(self.problem)
        column.addStretch(1)

        for _ in range(rows):
            self.add_row()

    def add_row(self) -> AccountRow:
        row = AccountRow()
        row.changed.connect(self._changed)
        self.rows_layout.addWidget(row)
        self.rows.append(row)
        self._changed()
        return row

    @property
    def drafts(self) -> list[AccountDraft]:
        return [row.draft for row in self.rows]

    def accounts(self, *, today: date) -> list[Account]:
        return accounts_from(self.drafts, today=today)

    @property
    def ready_count(self) -> int:
        """How many rows would become accounts right now.

        Counted rather than built, because the route label is redrawn
        on every keystroke and `accounts` refuses a half-typed row -
        which is a correct thing for it to do and a useless thing to
        do while somebody is still typing the name.
        """
        return sum(1 for draft in self.drafts if draft.is_ready)

    @property
    def is_ready(self) -> bool:
        """Nothing half-typed. An empty page is ready: this step is
        optional, and a wizard that refuses to let somebody past an
        empty optional step is a wizard that lied about it."""
        return first_problem(self.drafts) is None

    def _changed(self) -> None:
        self.problem.setText(first_problem(self.drafts) or "")
        self.ready_changed.emit(self.is_ready)


# ---------------------------------------------------------------------------
# Step three: a statement
# ---------------------------------------------------------------------------


class StatementPage(QWidget):
    """An offer and a way past it."""

    import_requested = Signal()
    ready_changed = Signal(bool)
    """Never emitted with False - this page is always passable. It
    exists so that every page answers the same two questions, and the
    wizard needs no `hasattr` to ask them."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.imported = 0

        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(tokens.Space.S)

        self.lead = QLabel(
            tr(
                "Download a statement from your bank or card as CSV or Excel and "
                "open it here. Nothing is written until you have seen what it found."
            )
        )
        self.lead.setProperty("role", "body")
        self.lead.setWordWrap(True)
        column.addWidget(self.lead)

        self.start = QPushButton(tr("Choose a statement"))
        self.start.setProperty("variant", "primary")
        self.start.clicked.connect(self.import_requested.emit)
        column.addWidget(self.start)

        self.outcome = QLabel()
        self.outcome.setProperty("role", "caption")
        self.outcome.setWordWrap(True)
        column.addWidget(self.outcome)
        column.addStretch(1)

    def record(self, rows: int) -> None:
        """What the import wizard came back with."""
        self.imported = rows
        self.outcome.setText(tr("{} transactions imported.").format(rows) if rows else "")
        self.ready_changed.emit(True)

    @property
    def is_ready(self) -> bool:
        return True


# ---------------------------------------------------------------------------
# The wizard
# ---------------------------------------------------------------------------


Page = PassphrasePage | RecoveryPage | AccountsPage | StatementPage
"""Any of the four. Every one answers `is_ready` and emits
`ready_changed`, which is the whole of what the wizard asks of a
page - written as a union rather than a protocol so that mypy checks
both halves rather than taking the widget's word for it."""


class OnboardingWizard(QWidget):
    """Four steps, of which one cannot be taken back."""

    create_requested = Signal(str)
    """The passphrase, for a caller to pass to S42's `CreateWorker`.

    Emitted rather than acted on, because deriving a key takes a
    second or two and a wizard that did it on the UI thread would
    look broken at the one moment a new user has nothing else to
    judge it by.
    """

    import_requested = Signal()
    finished = Signal()

    def __init__(
        self,
        session: Session,
        *,
        today: date | None = None,
        can_remember: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._session = session
        self._can_remember = can_remember
        self._today = today if today is not None else date.today()
        self._step = Step.PASSPHRASE
        self._created: Path | None = None

        column = QVBoxLayout(self)
        column.setContentsMargins(*(tokens.Space.L,) * 4)
        column.setSpacing(tokens.Space.M)

        self.title = QLabel(tr(TITLES[Step.PASSPHRASE]))
        self.title.setProperty("role", "title")
        column.addWidget(self.title)

        self.progress = QLabel()
        self.progress.setProperty("role", "caption")
        column.addWidget(self.progress)

        self.pages = QStackedWidget()
        self.passphrase_page = PassphrasePage(can_remember=can_remember)
        self.recovery_page = RecoveryPage()
        self.accounts_page = AccountsPage()
        self.statement_page = StatementPage()
        self._page_for: dict[Step, Page] = {
            Step.PASSPHRASE: self.passphrase_page,
            Step.RECOVERY: self.recovery_page,
            Step.ACCOUNTS: self.accounts_page,
            Step.STATEMENT: self.statement_page,
        }
        for page in self._page_for.values():
            self.pages.addWidget(page)
            page.ready_changed.connect(self._refresh)
        self.statement_page.import_requested.connect(self.import_requested.emit)
        column.addWidget(self.pages, 1)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.skip = QPushButton(tr("Skip this step"))
        self.skip.clicked.connect(self.go_next)
        buttons.addWidget(self.skip)

        self.next = QPushButton(tr("Continue"))
        self.next.setProperty("variant", "primary")
        self.next.clicked.connect(self.go_next)
        buttons.addWidget(self.next)
        column.addLayout(buttons)

        self._refresh()

    # -- where we are ------------------------------------------------------

    @property
    def step(self) -> Step:
        return self._step

    @property
    def wants_remembering(self) -> bool:
        """What the passphrase page was told, kept readable after that
        page has forgotten the password itself."""
        return self.passphrase_page.wants_remembering

    @property
    def current_page(self) -> Page:
        """The page for the step we are on, not whatever the stack is
        showing: the two agree, and asking the one that cannot be
        `None` saves pretending about it."""
        return self._page_for.get(self._step, self.passphrase_page)

    @property
    def can_continue(self) -> bool:
        return self.current_page.is_ready

    @property
    def route(self) -> tuple[Step, ...]:
        """The pages this run will have, given what has happened so far.

        Recomputed rather than fixed at the start, because whether
        there is a statement step depends on whether anybody typed an
        account - which they are doing while the label is on screen.
        """
        return path_through(
            recovery_key=bool(self.recovery_page.shown),
            accounts=self.accounts_page.ready_count,
        )

    @property
    def is_on_last_step(self) -> bool:
        route = self.route
        return bool(route) and self._step == route[-1]

    def _refresh(self) -> None:
        self.title.setText(tr(TITLES[self._step]))
        route = self.route
        if self._step in route:
            self.progress.setText(
                tr("Step {} of {}").format(route.index(self._step) + 1, len(route))
            )
        self.next.setEnabled(self.can_continue)
        self.skip.setVisible(self._step.is_optional and not self.is_on_last_step)
        self.next.setText(tr("Finish" if self.is_on_last_step else "Continue"))

    # -- moving ------------------------------------------------------------

    def go_next(self) -> Step:
        """Take the step the current page allows, and say where we are."""
        if self._step is Step.PASSPHRASE:
            if not self.passphrase_page.is_ready:
                raise OnboardingError("the passphrase step is not complete")
            self.create_requested.emit(self.passphrase_page.typed)
            return self._step

        if self._step is Step.RECOVERY:
            if not self.recovery_page.is_ready:
                raise OnboardingError("the recovery key has not been acknowledged")
            return self._go_to(Step.ACCOUNTS)

        if self._step is Step.ACCOUNTS:
            self._save_accounts()
            return self._go_to(step_after_accounts(accounts=self._account_count()))

        if self._step is Step.STATEMENT:
            return self._go_to(Step.DONE)

        return self._step

    def database_created(self, recovery_key: str | None, path: Path | None = None) -> Step:
        """What a caller calls when S42's worker has finished.

        The passphrase is dropped here rather than when the page is
        left, because until this moment it is still needed.
        """
        self._created = path
        self.passphrase_page.forget()
        if recovery_key:
            self.recovery_page.show_key(recovery_key)
        return self._go_to(step_after_passphrase(recovery_key=recovery_key))

    def _go_to(self, step: Step) -> Step:
        self._step = step
        if step is Step.DONE:
            self._refresh()
            self.finished.emit()
            return step
        self.pages.setCurrentWidget(self._page_for[step])
        self._refresh()
        return step

    # -- doing ------------------------------------------------------------

    def _account_count(self) -> int:
        """How many accounts exist, read from the database.

        There is always one by the time this is asked: the accounts
        step is only reachable through `database_created`. The branch
        that used to cover a locked session was defensive code for a
        state this wizard cannot be in, and no mutation of it could
        be told apart, so it is gone.
        """
        return len(self._session.repositories.accounts.list_all(include_closed=True))

    def _save_accounts(self) -> list[Account]:
        """Write the rows somebody filled in, once.

        Called on the way out of the step rather than on every
        keystroke, so a half-typed name never reaches the database and
        going back and forward does not create the same account twice.
        """
        wanted = self.accounts_page.accounts(today=self._today)
        repositories = self._session.repositories
        existing = {account.name for account in repositories.accounts.list_all(include_closed=True)}
        return [
            repositories.accounts.add(account) for account in wanted if account.name not in existing
        ]

    def statement_imported(self, rows: int) -> None:
        self.statement_page.record(rows)
        self._refresh()


def _labelled(text: str, widget: QWidget) -> QWidget:
    holder = QWidget()
    column = QVBoxLayout(holder)
    column.setContentsMargins(0, 0, 0, 0)
    column.setSpacing(tokens.Space.XS)
    caption = QLabel(text)
    caption.setProperty("role", "caption")
    caption.setBuddy(widget)
    if not widget.accessibleName():
        # The buddy is the visual relationship; this is the one a
        # screen reader can rely on. Only when the control has not
        # already named itself - a control that knows better wins.
        widget.setAccessibleName(text)
    column.addWidget(caption)
    column.addWidget(widget)
    return holder


__all__ = [
    "ACKNOWLEDGE",
    "KEPT_IT",
    "KINDS",
    "REMEMBER_HERE",
    "REMEMBER_MEANS",
    "REQUIRED_OF_A_NEW_USER",
    "TITLES",
    "AccountDraft",
    "AccountRow",
    "AccountsPage",
    "OnboardingError",
    "OnboardingWizard",
    "PassphrasePage",
    "RecoveryPage",
    "StatementPage",
    "Step",
    "accounts_from",
    "first_problem",
    "path_through",
    "step_after_accounts",
    "step_after_passphrase",
]
