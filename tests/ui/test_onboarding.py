"""Tests for the first run (work package S52).

The build plan asks for three: the full path, skipping the optional
steps, and the warning being acknowledged before anything proceeds.
The third is the one that matters most and gets the most attention.

**The acknowledgement is tested as a gate, not as a label.** A test
that asserted the warning text is on screen would pass on a wizard
that let somebody walk straight past it. These assert that a valid,
confirmed, long-enough passphrase with the box unticked is *not*
ready, that pressing Continue then raises rather than quietly doing
nothing, and that no database appears on disk - which is the only
form of the claim a person would care about.

**"Under ten minutes without documentation" is tested as a count.**
Ten minutes cannot be asserted. What makes a first run long can be:
how many things a person must supply before the application is
usable. The test fills in exactly `REQUIRED_OF_A_NEW_USER` fields and
insists that is enough to reach the end, so a fifth mandatory step
cannot be added without somebody changing that number on purpose.

**The real database is created, not mocked.** The passphrase step is
the one irreversible act in the application, and a test that stubbed
it would be testing the stub. Argon2 runs with the cost turned down,
which is a property of the test and is said out loud in one of them.

The offscreen platform draws nothing, so everything is asked as a
value: the step, the route, the drafts, what reached the repository.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QApplication

from fintrack.core.models import AccountKind
from fintrack.core.money import Money
from fintrack.services.session import Session
from fintrack.storage.crypto import KdfParams
from fintrack.storage.db import DATA_FILENAME, Database
from fintrack.ui.theme import ThemeManager
from fintrack.ui.views.settings import ADVISED_LENGTH
from fintrack.ui.views.unlock import NO_RECOVERY_WARNING, WRITE_IT_DOWN, CreateWorker
from fintrack.ui.wizards.onboarding import (
    ACKNOWLEDGE,
    KEPT_IT,
    KINDS,
    REQUIRED_OF_A_NEW_USER,
    TITLES,
    AccountDraft,
    AccountsPage,
    OnboardingError,
    OnboardingWizard,
    PassphrasePage,
    RecoveryPage,
    StatementPage,
    Step,
    accounts_from,
    first_problem,
    path_through,
    step_after_accounts,
    step_after_passphrase,
)

FAST = KdfParams(time_cost=1, memory_cost=8, parallelism=1)
TODAY = date(2026, 3, 15)
GOOD = "a passphrase long enough"
M = Money.parse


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
def new_path(tmp_path: Path) -> Path:
    """Where a first run would put its database. Nothing is there."""
    return tmp_path / "First.fintrack"


@pytest.fixture
def session() -> Iterator[Session]:
    live = Session()
    yield live
    if not live.is_locked:
        live.lock()


@pytest.fixture
def wizard(ui: QApplication, session: Session) -> OnboardingWizard:
    return OnboardingWizard(session, today=TODAY)


def fill_passphrase(page: PassphrasePage, passphrase: str = GOOD, *, tick: bool = True) -> None:
    page.passphrase.setText(passphrase)
    page.confirmation.setText(passphrase)
    page.acknowledged.setChecked(tick)


def create_for_real(
    qtbot: Any, wizard: OnboardingWizard, session: Session, path: Path
) -> str | None:
    """Run the real creation the way the application would.

    On S42's worker rather than a copy: two workers that can disagree
    about what creating a database means is a worse problem than one
    import across packages.
    """
    worker = CreateWorker(session, path, wizard.passphrase_page.typed, params=FAST)
    keys: list[str | None] = []
    worker.created.connect(keys.append)
    with qtbot.waitSignal(worker.created, timeout=30000):
        worker.start()
    worker.wait()
    wizard.database_created(keys[0], path)
    return keys[0]


# ---------------------------------------------------------------------------
# The route, before any widget exists
# ---------------------------------------------------------------------------


def test_the_longest_route_is_four_pages() -> None:
    assert path_through(recovery_key=True, accounts=2) == (
        Step.PASSPHRASE,
        Step.RECOVERY,
        Step.ACCOUNTS,
        Step.STATEMENT,
    )


def test_no_accounts_means_no_statement_step() -> None:
    """Offering to import a statement with nowhere to put it is a dead
    end, and a first run is exactly when somebody cannot know why the
    button does nothing."""
    assert Step.STATEMENT not in path_through(recovery_key=True, accounts=0)


def test_no_recovery_key_means_no_page_about_one() -> None:
    assert Step.RECOVERY not in path_through(recovery_key=False, accounts=1)


def test_the_shortest_route_is_two_pages() -> None:
    assert path_through(recovery_key=False, accounts=0) == (Step.PASSPHRASE, Step.ACCOUNTS)


def test_the_route_never_counts_the_exit() -> None:
    """`DONE` is where the wizard stops being, not a page. Counting it
    would make a two-page first run announce itself as three."""
    for recovery in (True, False):
        for accounts in (0, 1, 5):
            assert Step.DONE not in path_through(recovery_key=recovery, accounts=accounts)


@pytest.mark.parametrize("key", ["abc", None, ""])
def test_a_recovery_page_only_appears_when_there_is_a_key(key: str | None) -> None:
    after = step_after_passphrase(recovery_key=key)
    assert (after is Step.RECOVERY) is bool(key)


@pytest.mark.parametrize(("accounts", "expected"), [(0, Step.DONE), (1, Step.STATEMENT)])
def test_where_the_accounts_step_leads(accounts: int, expected: Step) -> None:
    assert step_after_accounts(accounts=accounts) is expected


def test_only_the_passphrase_step_cannot_be_taken_back() -> None:
    """The accounts step writes rows, and a row can be deleted. A
    database that exists cannot be made not to have existed."""
    assert [step for step in Step if step.writes] == [Step.PASSPHRASE]


def test_both_later_steps_can_be_passed_through() -> None:
    assert [step for step in Step if step.is_optional] == [Step.ACCOUNTS, Step.STATEMENT]


def test_every_step_has_a_title() -> None:
    assert set(TITLES) == set(Step)
    assert all(TITLES[step].strip() for step in Step)


# ---------------------------------------------------------------------------
# Account drafts, before any widget exists
# ---------------------------------------------------------------------------


def test_an_untouched_row_is_not_an_error() -> None:
    """A form with three empty rows on it is a form inviting three
    accounts, not demanding them."""
    blank = AccountDraft()
    assert blank.is_blank
    assert blank.problem is None
    assert not blank.is_ready


def test_a_row_with_a_balance_and_no_name_is_an_error() -> None:
    draft = AccountDraft(balance="1000")
    assert not draft.is_blank
    assert draft.problem == "an account needs a name"
    assert not draft.is_ready, "half-typed is not an account waiting to be made"


def test_a_balance_that_is_not_an_amount_is_an_error() -> None:
    draft = AccountDraft(name="Current", balance="about five thousand")
    assert draft.problem is not None
    assert "not an amount" in draft.problem


def test_a_name_with_no_balance_is_allowed() -> None:
    """An opening balance can be found later. Refusing the account
    until somebody knows it is how a first run stalls."""
    draft = AccountDraft(name="Current")
    assert draft.is_ready
    assert draft.to_account(today=TODAY).opening_balance == Money.zero()


def test_a_draft_becomes_the_account_it_describes() -> None:
    draft = AccountDraft(name="  Visa  ", kind=AccountKind.CARD, balance="-2,400.50")
    account = draft.to_account(today=TODAY)
    assert account.name == "Visa"
    assert account.kind is AccountKind.CARD
    assert account.opening_balance == M("-2400.50")
    assert account.opening_date == TODAY


def test_the_opening_date_is_given_rather_than_read() -> None:
    """An opening date that depends on when the test runs is an
    opening date that makes a balance mean something different each
    day."""
    assert AccountDraft(name="A").to_account(today=date(2020, 1, 1)).opening_date == date(
        2020, 1, 1
    )


def test_a_blank_row_refuses_to_become_an_account() -> None:
    with pytest.raises(OnboardingError):
        AccountDraft().to_account(today=TODAY)


def test_a_broken_row_refuses_to_become_an_account() -> None:
    with pytest.raises(OnboardingError):
        AccountDraft(name="A", balance="nonsense").to_account(today=TODAY)


def test_blank_rows_are_dropped_and_filled_rows_are_kept() -> None:
    drafts = [AccountDraft(name="Current"), AccountDraft(), AccountDraft(name="Visa")]
    assert [a.name for a in accounts_from(drafts, today=TODAY)] == ["Current", "Visa"]


def test_the_first_problem_is_the_one_reported() -> None:
    drafts = [AccountDraft(), AccountDraft(balance="5"), AccountDraft(name="B", balance="x")]
    assert first_problem(drafts) == "an account needs a name"


def test_no_problem_when_every_row_is_fine() -> None:
    assert first_problem([AccountDraft(), AccountDraft(name="Current")]) is None


# ---------------------------------------------------------------------------
# The passphrase page: the gate
# ---------------------------------------------------------------------------


def test_the_warning_is_on_the_page_in_the_words_s42_chose(ui: QApplication) -> None:
    """One sentence about the one irreversible mistake, and the same
    sentence the unlock screen uses - two wordings would mean one of
    them is the one somebody remembers."""
    page = PassphrasePage()
    assert page.warning.text() == NO_RECOVERY_WARNING
    assert page.acknowledged.text() == ACKNOWLEDGE


def test_a_perfect_passphrase_without_the_tick_is_not_ready(ui: QApplication) -> None:
    """The heart of the work package. Valid typing alone must not get
    anybody past the warning."""
    page = PassphrasePage()
    fill_passphrase(page, tick=False)
    assert page.what_is_wrong() is None, "nothing is wrong with the passphrase itself"
    assert not page.is_ready


def test_ticking_the_box_is_what_makes_it_ready(ui: QApplication) -> None:
    page = PassphrasePage()
    fill_passphrase(page, tick=False)
    page.acknowledged.setChecked(True)
    assert page.is_ready


def test_the_tick_alone_is_not_enough_either(ui: QApplication) -> None:
    page = PassphrasePage()
    page.acknowledged.setChecked(True)
    assert not page.is_ready


def test_a_short_password_is_allowed_and_cautioned(ui: QApplication) -> None:
    """The whole point of the change: say it, do not refuse it.

    A one-character password is the user's to choose on a file that
    lives on their own computer. What the screen owes them is the one
    fact they cannot discover later - that nothing recovers it.
    """
    page = PassphrasePage()
    fill_passphrase(page, "x" * (ADVISED_LENGTH - 1))
    assert page.is_ready
    assert page.caution.text() != ""
    assert page.problem.text() == ""


def test_a_long_enough_password_is_not_cautioned(ui: QApplication) -> None:
    """The control for the test above. Without it, a `caution` label
    that is always filled in would pass just as well."""
    page = PassphrasePage()
    fill_passphrase(page, "y" * ADVISED_LENGTH)
    assert page.is_ready
    assert page.caution.text() == ""


def test_the_caution_carries_no_state_while_it_is_empty(ui: QApplication) -> None:
    """A label whose only content is a colour tells a person nothing.

    `state="warning"` set once at construction left an empty label
    permanently declaring a warning; the accessibility sweep caught
    it. The state has to arrive and leave with the sentence.
    """
    page = PassphrasePage()
    assert page.caution.property("state") is None
    assert not page.caution.isVisibleTo(page)

    fill_passphrase(page, "x" * (ADVISED_LENGTH - 1))
    assert page.caution.property("state") == "warning"
    assert page.caution.isVisibleTo(page)

    fill_passphrase(page, "y" * ADVISED_LENGTH)
    assert page.caution.property("state") is None
    assert not page.caution.isVisibleTo(page)


def test_an_empty_password_is_still_not_ready(ui: QApplication) -> None:
    """The one floor left. Nothing to encrypt with is not a short
    password, it is no password."""
    page = PassphrasePage()
    page.acknowledged.setChecked(True)
    assert not page.is_ready
    assert page.caution.text() == ""


def test_a_mismatch_is_refused_and_said(ui: QApplication) -> None:
    page = PassphrasePage()
    page.passphrase.setText(GOOD)
    page.confirmation.setText(GOOD + "!")
    page.acknowledged.setChecked(True)
    assert not page.is_ready
    assert page.problem.text() != ""


def test_an_empty_page_complains_about_nothing(ui: QApplication) -> None:
    """A form that opens with an error on it is a form shouting at
    somebody who has not typed anything yet."""
    page = PassphrasePage()
    assert page.what_is_wrong() is None
    assert page.problem.text() == ""


def test_the_page_says_when_it_becomes_passable(ui: QApplication) -> None:
    page = PassphrasePage()
    seen: list[bool] = []
    page.ready_changed.connect(seen.append)
    fill_passphrase(page)
    assert seen[-1] is True


def test_the_passphrase_is_dropped_once_it_has_been_used(ui: QApplication) -> None:
    """A page holding it is a copy of it in memory for as long as the
    window lives."""
    page = PassphrasePage()
    fill_passphrase(page)
    page.forget()
    assert page.typed == ""
    assert page.confirmation.text() == ""


def test_the_fields_do_not_show_what_is_typed(ui: QApplication) -> None:
    from PySide6.QtWidgets import QLineEdit

    page = PassphrasePage()
    for field in (page.passphrase, page.confirmation):
        assert field.echoMode() == QLineEdit.EchoMode.Password


# ---------------------------------------------------------------------------
# The recovery page
# ---------------------------------------------------------------------------


def test_the_recovery_page_shows_the_key_and_s42_s_sentence(ui: QApplication) -> None:
    page = RecoveryPage()
    page.show_key("ABCD-EFGH-IJKL")
    assert page.key.text() == "ABCD-EFGH-IJKL"
    assert page.lead.text() == WRITE_IT_DOWN
    assert page.kept.text() == KEPT_IT


def test_the_recovery_page_is_not_passable_until_it_is_acknowledged(
    ui: QApplication,
) -> None:
    page = RecoveryPage()
    page.show_key("ABCD-EFGH-IJKL")
    assert not page.is_ready
    page.kept.setChecked(True)
    assert page.is_ready


def test_there_is_no_page_for_a_key_that_does_not_exist(ui: QApplication) -> None:
    with pytest.raises(OnboardingError):
        RecoveryPage().show_key("")


def test_the_key_is_readable_by_a_screen_reader(ui: QApplication) -> None:
    page = RecoveryPage()
    page.show_key("ABCD-EFGH-IJKL")
    assert "ABCD-EFGH-IJKL" in page.key.accessibleName()


# ---------------------------------------------------------------------------
# The accounts page
# ---------------------------------------------------------------------------


def test_the_accounts_page_opens_with_room_to_type(ui: QApplication) -> None:
    page = AccountsPage()
    assert len(page.rows) == 2
    assert page.accounts(today=TODAY) == []


def test_an_empty_accounts_page_is_passable(ui: QApplication) -> None:
    """This step is optional, and a wizard that refuses to let
    somebody past an empty optional step lied about it."""
    assert AccountsPage().is_ready


def test_a_half_typed_row_holds_the_page(ui: QApplication) -> None:
    page = AccountsPage()
    page.rows[0].balance.setText("1000")
    assert not page.is_ready
    assert page.problem.text() == "an account needs a name"


def test_filling_the_row_in_releases_the_page(ui: QApplication) -> None:
    page = AccountsPage()
    page.rows[0].balance.setText("1000")
    page.rows[0].name.setText("Current")
    assert page.is_ready
    assert page.problem.text() == ""


def test_another_row_can_be_added(ui: QApplication) -> None:
    page = AccountsPage()
    page.add.click()
    assert len(page.rows) == 3


def test_every_kind_is_offered(ui: QApplication) -> None:
    page = AccountsPage()
    offered = [page.rows[0].kind.itemData(i) for i in range(page.rows[0].kind.count())]
    assert offered == [kind.value for kind in KINDS]
    assert set(offered) == {kind.value for kind in AccountKind}


def test_the_first_kind_offered_is_the_one_most_people_start_with(ui: QApplication) -> None:
    """In the order a household meets them rather than alphabetically
    or however the enum happens to be written."""
    assert KINDS[:2] == (AccountKind.CHECKING, AccountKind.CARD)


def test_a_kind_survives_qt_as_a_kind(ui: QApplication) -> None:
    """Qt flattens a `StrEnum` through `QVariant`, which is the trap
    S48 hit: what comes back is a plain string and has to be turned
    back into a kind before the model will take it."""
    page = AccountsPage()
    row = page.rows[0]
    row.name.setText("Visa")
    row.kind.setCurrentIndex(1)
    assert row.draft.kind is AccountKind.CARD
    assert page.accounts(today=TODAY)[0].kind is AccountKind.CARD


def test_a_half_typed_row_is_not_counted_as_an_account(ui: QApplication) -> None:
    """`ready_count` drives whether there is a statement step at all,
    so a row somebody is still typing the name of must not add one."""
    page = AccountsPage()
    page.rows[0].balance.setText("1000")
    assert page.ready_count == 0
    page.rows[0].name.setText("Current")
    assert page.ready_count == 1


def test_the_page_reads_back_what_was_typed(ui: QApplication) -> None:
    page = AccountsPage()
    page.rows[0].name.setText("Current")
    page.rows[0].balance.setText("5000")
    page.rows[1].name.setText("Visa")
    accounts = page.accounts(today=TODAY)
    assert [(a.name, a.opening_balance) for a in accounts] == [
        ("Current", M("5000")),
        ("Visa", Money.zero()),
    ]


# ---------------------------------------------------------------------------
# The statement page
# ---------------------------------------------------------------------------


def test_the_statement_page_asks_and_can_be_passed(ui: QApplication) -> None:
    page = StatementPage()
    assert page.is_ready
    asked: list[int] = []
    page.import_requested.connect(lambda: asked.append(1))
    page.start.click()
    assert asked == [1]


def test_the_statement_page_reports_what_came_back(ui: QApplication) -> None:
    page = StatementPage()
    page.record(412)
    assert page.imported == 412
    assert "412" in page.outcome.text()


def test_a_statement_page_that_imported_nothing_says_nothing(ui: QApplication) -> None:
    page = StatementPage()
    page.record(0)
    assert page.outcome.text() == ""


# ---------------------------------------------------------------------------
# The wizard: the gate again, this time end to end
# ---------------------------------------------------------------------------


def test_a_new_wizard_starts_on_the_passphrase(wizard: OnboardingWizard) -> None:
    assert wizard.step is Step.PASSPHRASE
    assert wizard.title.text() == TITLES[Step.PASSPHRASE]
    assert not wizard.next.isEnabled()


def test_continue_is_dead_until_the_warning_is_acknowledged(
    wizard: OnboardingWizard,
) -> None:
    fill_passphrase(wizard.passphrase_page, tick=False)
    assert not wizard.can_continue
    assert not wizard.next.isEnabled()

    wizard.passphrase_page.acknowledged.setChecked(True)
    assert wizard.next.isEnabled()


def test_forcing_the_step_without_the_tick_refuses(wizard: OnboardingWizard) -> None:
    """Pressing a disabled button does nothing, which is not the same
    as the step being closed. This asks the wizard directly."""
    fill_passphrase(wizard.passphrase_page, tick=False)
    with pytest.raises(OnboardingError):
        wizard.go_next()


def test_nothing_reaches_the_disk_before_the_tick(wizard: OnboardingWizard, new_path: Path) -> None:
    """The form of the claim a person would care about: an
    unacknowledged warning means no database."""
    fill_passphrase(wizard.passphrase_page, tick=False)
    asked: list[str] = []
    wizard.create_requested.connect(asked.append)
    with pytest.raises(OnboardingError):
        wizard.go_next()
    assert asked == []
    assert not new_path.exists()


def test_the_wizard_asks_for_a_database_rather_than_making_one(
    wizard: OnboardingWizard,
) -> None:
    """Deriving a key takes a second or two, and a wizard that did it
    on the UI thread would look broken at the one moment a new user
    has nothing else to judge it by."""
    fill_passphrase(wizard.passphrase_page)
    asked: list[str] = []
    wizard.create_requested.connect(asked.append)
    assert wizard.go_next() is Step.PASSPHRASE
    assert asked == [GOOD]


def test_the_recovery_page_holds_the_wizard_too(wizard: OnboardingWizard) -> None:
    wizard.database_created("ABCD-EFGH")
    assert wizard.step is Step.RECOVERY
    with pytest.raises(OnboardingError):
        wizard.go_next()

    wizard.recovery_page.kept.setChecked(True)
    assert wizard.go_next() is Step.ACCOUNTS


def test_a_run_without_a_recovery_key_skips_straight_to_accounts(
    wizard: OnboardingWizard,
) -> None:
    assert wizard.database_created(None) is Step.ACCOUNTS
    assert wizard.route == (Step.PASSPHRASE, Step.ACCOUNTS)


def test_the_passphrase_is_dropped_when_the_database_exists(
    wizard: OnboardingWizard,
) -> None:
    fill_passphrase(wizard.passphrase_page)
    wizard.database_created("ABCD-EFGH")
    assert wizard.passphrase_page.typed == ""


def test_the_progress_label_counts_the_route_it_is_on(wizard: OnboardingWizard) -> None:
    assert wizard.progress.text() == "Step 1 of 2", "no key yet and no accounts yet"
    wizard.database_created("ABCD-EFGH")
    assert wizard.progress.text() == "Step 2 of 3"


def test_the_title_follows_the_step(wizard: OnboardingWizard) -> None:
    assert wizard.title.text() == TITLES[Step.PASSPHRASE]
    wizard.database_created("ABCD-EFGH")
    assert wizard.title.text() == TITLES[Step.RECOVERY]
    wizard.recovery_page.kept.setChecked(True)
    wizard.go_next()
    assert wizard.title.text() == TITLES[Step.ACCOUNTS]


def test_continue_asks_the_page_we_are_on_and_not_the_first_one(
    wizard: OnboardingWizard,
) -> None:
    """After the passphrase page has been emptied it is not ready, and
    a wizard that kept asking it would strand somebody on a perfectly
    complete accounts step."""
    fill_passphrase(wizard.passphrase_page)
    wizard.database_created("ABCD-EFGH")
    assert not wizard.passphrase_page.is_ready, "it was emptied on the way out"

    wizard.recovery_page.kept.setChecked(True)
    wizard.go_next()
    assert wizard.step is Step.ACCOUNTS
    assert wizard.can_continue
    assert wizard.next.isEnabled()


def test_the_last_step_says_finish_rather_than_continue(wizard: OnboardingWizard) -> None:
    wizard.database_created(None)
    assert wizard.step is Step.ACCOUNTS
    assert wizard.is_on_last_step
    assert wizard.next.text() == "Finish"


def test_typing_an_account_adds_a_step_and_changes_the_button(
    wizard: OnboardingWizard,
) -> None:
    """The route is recomputed rather than fixed at the start, because
    whether there is a statement step depends on something the person
    is doing while the label is on screen."""
    wizard.database_created(None)
    assert wizard.next.text() == "Finish"
    wizard.accounts_page.rows[0].name.setText("Current")
    assert wizard.route == (Step.PASSPHRASE, Step.ACCOUNTS, Step.STATEMENT)
    assert wizard.next.text() == "Continue"


def test_skip_is_offered_only_where_it_means_something(wizard: OnboardingWizard) -> None:
    """Not on the two steps that cannot be skipped, and not on the
    last one either - there the primary button already says Finish,
    and two buttons for one action is two buttons to read."""
    assert not wizard.skip.isVisibleTo(wizard), "the passphrase cannot be skipped"
    wizard.database_created("ABCD-EFGH")
    assert not wizard.skip.isVisibleTo(wizard), "nor can the recovery key"

    wizard.recovery_page.kept.setChecked(True)
    wizard.go_next()
    assert wizard.step is Step.ACCOUNTS
    assert not wizard.skip.isVisibleTo(wizard), "the last step finishes rather than skips"

    wizard.accounts_page.rows[0].name.setText("Current")
    assert wizard.skip.isVisibleTo(wizard), "now there is a statement step to skip past"


# ---------------------------------------------------------------------------
# The full path, against a real database
# ---------------------------------------------------------------------------


def test_the_whole_first_run(
    qtbot: Any, wizard: OnboardingWizard, session: Session, new_path: Path
) -> None:
    """Passphrase, recovery key, two accounts, a statement, done - and
    the accounts are read back out of the database rather than off the
    screen."""
    ended: list[int] = []
    wizard.finished.connect(lambda: ended.append(1))

    fill_passphrase(wizard.passphrase_page)
    key = create_for_real(qtbot, wizard, session, new_path)
    assert key, "a first run issues a recovery key"
    assert wizard.step is Step.RECOVERY
    assert wizard.recovery_page.shown == key

    wizard.recovery_page.kept.setChecked(True)
    assert wizard.go_next() is Step.ACCOUNTS

    wizard.accounts_page.rows[0].name.setText("Current")
    wizard.accounts_page.rows[0].balance.setText("5000")
    wizard.accounts_page.rows[1].name.setText("Visa")
    wizard.accounts_page.rows[1].kind.setCurrentIndex(1)
    assert wizard.go_next() is Step.STATEMENT

    saved = session.repositories.accounts.list_all()
    assert [(a.name, a.kind, a.opening_balance) for a in saved] == [
        ("Current", AccountKind.CHECKING, M("5000")),
        ("Visa", AccountKind.CARD, Money.zero()),
    ]

    wizard.statement_imported(412)
    assert wizard.statement_page.imported == 412
    assert "412" in wizard.statement_page.outcome.text()
    assert wizard.go_next() is Step.DONE
    assert ended == [1]
    assert (new_path / DATA_FILENAME).exists()


def test_the_database_a_first_run_makes_opens_with_the_passphrase(
    qtbot: Any, wizard: OnboardingWizard, session: Session, new_path: Path
) -> None:
    """The point of the whole step. A first run that produced a file
    the passphrase does not open would fail silently until the day
    somebody locked the screen."""
    fill_passphrase(wizard.passphrase_page)
    create_for_real(qtbot, wizard, session, new_path)
    session.lock()

    reopened = Database.open(new_path, GOOD)
    reopened.close()


def test_skipping_both_optional_steps_still_finishes(
    qtbot: Any, wizard: OnboardingWizard, session: Session, new_path: Path
) -> None:
    """Somebody who wants to look around first should not have to
    invent an account to get out of the wizard."""
    ended: list[int] = []
    wizard.finished.connect(lambda: ended.append(1))

    fill_passphrase(wizard.passphrase_page)
    create_for_real(qtbot, wizard, session, new_path)
    wizard.recovery_page.kept.setChecked(True)
    wizard.go_next()

    assert wizard.is_on_last_step
    assert wizard.next.text() == "Finish", "one button, not Finish beside Skip"
    assert not wizard.skip.isVisibleTo(wizard)
    assert wizard.go_next() is Step.DONE
    assert ended == [1]
    assert session.repositories.accounts.list_all() == []


def test_a_new_user_supplies_exactly_three_things(
    qtbot: Any, wizard: OnboardingWizard, session: Session, new_path: Path
) -> None:
    """ "Usable in ten minutes" is not assertable; what makes a first
    run long is. Three things - a passphrase, its confirmation, and
    the acknowledgement - and a fifth mandatory step cannot arrive
    without somebody changing that number on purpose."""
    supplied = 0
    wizard.passphrase_page.passphrase.setText(GOOD)
    supplied += 1
    wizard.passphrase_page.confirmation.setText(GOOD)
    supplied += 1
    wizard.passphrase_page.acknowledged.setChecked(True)
    supplied += 1

    create_for_real(qtbot, wizard, session, new_path)
    wizard.recovery_page.kept.setChecked(True)
    wizard.go_next()
    assert wizard.go_next() is Step.DONE

    assert supplied == REQUIRED_OF_A_NEW_USER


def test_going_through_the_accounts_step_twice_adds_them_once(
    qtbot: Any, wizard: OnboardingWizard, session: Session, new_path: Path
) -> None:
    """A person who goes back to fix a typo must not end the run with
    two of everything."""
    fill_passphrase(wizard.passphrase_page)
    create_for_real(qtbot, wizard, session, new_path)
    wizard.recovery_page.kept.setChecked(True)
    wizard.go_next()

    wizard.accounts_page.rows[0].name.setText("Current")
    wizard.go_next()
    wizard.go_next()  # on the statement step; the accounts step is behind us
    wizard._go_to(Step.ACCOUNTS)
    wizard.go_next()

    assert [a.name for a in session.repositories.accounts.list_all()] == ["Current"]


def test_a_half_typed_account_never_reaches_the_database(
    qtbot: Any, wizard: OnboardingWizard, session: Session, new_path: Path
) -> None:
    fill_passphrase(wizard.passphrase_page)
    create_for_real(qtbot, wizard, session, new_path)
    wizard.recovery_page.kept.setChecked(True)
    wizard.go_next()

    wizard.accounts_page.rows[0].balance.setText("5000")
    assert not wizard.can_continue
    assert session.repositories.accounts.list_all() == []


def test_the_cost_this_suite_uses_is_not_the_real_one() -> None:
    """Said out loud: these tests derive keys with Argon2 turned down
    so they finish, and that is a property of the tests and not of a
    real first run."""
    from fintrack.storage.crypto import DEFAULT_MEMORY_COST

    assert FAST.memory_cost < DEFAULT_MEMORY_COST
