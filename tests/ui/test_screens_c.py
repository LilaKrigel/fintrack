"""Tests for the Accounts, Alerts and Settings screens (work package S49).

The build plan asks for four things: reconcile cases, a passphrase
change round-trip, settings persistence, and alert dismissal. Three of
those are arrangement; one of them can lose a household's records.

**The passphrase test reads the data back.** "It did not raise" is not
the claim. The claim is that after a change the old passphrase opens
nothing and the new one gives back the same transaction, byte for
byte, so the test closes the database and reopens it twice.

**Reconcile is tested against a gap built by deleting a known row.**
The expected number is not copied out of the implementation: a row of
-250 is left out of the ledger and the screen is asked whether it says
-250, which is the amount somebody would go looking for.

**Settings persistence is a property over every setting there is.** A
test that listed five keys would stop covering the sixth the day
somebody adds it. This one walks `DEFAULTS`, writes a value that is
not the default, rebuilds the screen on the same store, and insists it
comes back - so a new setting is covered by it without anybody
remembering to say so.

The offscreen platform draws nothing, so everything is asked as a
number or a string: label text, accessible names, group counts.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QApplication

from fintrack.core.alerts import Alert, Kind, Severity
from fintrack.core.models import (
    Account,
    AccountKind,
    BalanceAssertion,
    Transaction,
)
from fintrack.core.money import Money
from fintrack.core.reconcile import Cause, CauseKind, Reconciliation
from fintrack.services.alert_service import AlertService
from fintrack.storage.crypto import KdfParams, WrongPassphraseError
from fintrack.storage.db import Database
from fintrack.storage.repositories import Repositories
from fintrack.ui.theme import ThemeManager
from fintrack.ui.views.accounts import (
    BALANCES,
    EXPLAINED,
    NEVER_CHECKED,
    OFF_BY,
    STALE_DAYS,
    WORTH_A_LOOK,
    AccountCard,
    AccountsError,
    AccountsView,
    ReconcilePanel,
    Standing,
    cause_sentence,
    standing_of,
)
from fintrack.ui.views.alerts import (
    ALL_CLEAR,
    DISMISS,
    HEADINGS,
    SNOOZE,
    AlertRow,
    AlertsView,
)
from fintrack.ui.views.overview import FIX_IT
from fintrack.ui.views.settings import (
    ADVISED_LENGTH,
    BACKUP_CADENCE,
    BACKUP_KEEP,
    CHANGED,
    DATE_BASIS,
    DEFAULTS,
    EMPTY,
    MISMATCH,
    SHORT_WARNING,
    THEME,
    WRONG,
    MemorySettings,
    PassphraseChange,
    Settings,
    SettingsError,
    SettingsView,
    change_passphrase,
)

FAST = KdfParams(time_cost=1, memory_cost=8, parallelism=1)
TODAY = date(2026, 3, 15)
M = Money.parse
PASS = "a passphrase long enough"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def ui(qapp: QApplication) -> Iterator[QApplication]:
    """A themed application, put back as it was afterwards so one
    screen's theme does not leak into the next."""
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
def bundle(tmp_path: Path) -> Path:
    return tmp_path / "C.fintrack"


@pytest.fixture
def database(bundle: Path) -> Iterator[Database]:
    db, _ = Database.create(bundle, PASS, params=FAST)
    yield db
    if not db.is_closed:
        db.close()


@pytest.fixture
def repos(database: Database) -> Repositories:
    return Repositories(database)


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


_COUNTER = {"n": 0}


def a_row(account: Account, *, day: int = 2, amount: str = "-100") -> Transaction:
    _COUNTER["n"] += 1
    assert account.id is not None
    when = date(2026, 3, day)
    return Transaction(
        account_id=account.id,
        purchase_date=when,
        charge_date=when,
        amount=M(amount),
        merchant_raw="Shop",
        identity_hash=f"c{_COUNTER['n']}".ljust(16, "0"),
    )


def an_alert(
    severity: Severity,
    cause: str,
    *,
    kind: Kind = Kind.BUDGET_WARNING,
    amount: str | None = None,
) -> Alert:
    return Alert(
        kind=kind,
        severity=severity,
        cause=cause,
        title=f"Something about {cause}",
        explanation=f"Because of {cause}.",
        action="Look at it",
        amount=None if amount is None else M(amount),
    )


class _Source:
    """Stands in for a `Sweep`: the view only passes it to the service,
    and this lets a test say exactly which alerts come back."""

    def __init__(self, alerts: list[Alert]) -> None:
        self.alerts = alerts


class _Service(AlertService):
    """The real service, with the sweep replaced by a fixed list.

    Subclassed rather than mocked so that dismissal, snoozing and the
    expiry rule are the real ones - those are what this screen is
    being tested on.
    """

    def current(self, source: Any, *, today: date) -> Any:
        return self.filter(source.alerts, today=today)


# ---------------------------------------------------------------------------
# Standing: what a card says
# ---------------------------------------------------------------------------


def test_an_unchecked_account_says_so(bank: Account) -> None:
    standing = Standing(bank, M("5000"), None, None)
    assert standing.sentence(TODAY) == NEVER_CHECKED
    assert not standing.is_checked
    assert not standing.balances


def test_a_checked_account_that_agrees_says_when(bank: Account) -> None:
    standing = Standing(bank, M("5000"), date(2026, 3, 1), Money.zero())
    assert standing.balances
    assert standing.sentence(TODAY) == f"{BALANCES} at 2026-03-01"


def test_a_gap_is_reported_as_a_magnitude(bank: Account) -> None:
    """The sign says which way round the error is, which is for the
    reconcile panel. A card says how far out it is."""
    standing = Standing(bank, M("5000"), date(2026, 3, 1), M("-250"))
    assert not standing.balances
    assert standing.sentence(TODAY) == f"{OFF_BY} {M('250').format()}"


def test_an_account_nobody_ever_checked_is_stale(bank: Account) -> None:
    assert Standing(bank, M("5000"), None, None).is_stale(TODAY)


@pytest.mark.parametrize(
    ("days", "stale"),
    [(STALE_DAYS - 1, False), (STALE_DAYS, False), (STALE_DAYS + 1, True)],
)
def test_staleness_turns_over_the_day_after_the_limit(
    bank: Account, days: int, stale: bool
) -> None:
    """The boundary, both sides and on it. `STALE_DAYS` exactly is not
    yet stale: a limit of 45 that fires at 45 is a limit of 44."""
    standing = Standing(bank, M("5000"), TODAY - timedelta(days=days), Money.zero())
    assert standing.is_stale(TODAY) is stale


# ---------------------------------------------------------------------------
# standing_of: the card against a real database
# ---------------------------------------------------------------------------


def test_an_account_with_no_statement_has_no_gap(repos: Repositories, bank: Account) -> None:
    repos.transactions.add(a_row(bank))
    standing = standing_of(repos, bank)
    assert standing.checked_on is None
    assert standing.gap is None
    assert standing.balance == M("4900")


def test_a_statement_that_agrees_leaves_no_gap(repos: Repositories, bank: Account) -> None:
    assert bank.id is not None
    repos.transactions.add(a_row(bank, day=2, amount="-100"))
    repos.accounts.add_assertion(
        BalanceAssertion(account_id=bank.id, as_of=date(2026, 3, 10), balance=M("4900"))
    )
    standing = standing_of(repos, bank)
    assert standing.checked_on == date(2026, 3, 10)
    assert standing.gap == Money.zero()


def test_a_missing_row_shows_up_as_exactly_that_amount(repos: Repositories, bank: Account) -> None:
    """The gap is built by leaving a row out, and the number asserted
    is the row's own amount - not a figure copied out of the code."""
    assert bank.id is not None
    repos.transactions.add(a_row(bank, day=2, amount="-100"))
    # The statement saw a second charge of -250 that never reached the ledger.
    repos.accounts.add_assertion(
        BalanceAssertion(account_id=bank.id, as_of=date(2026, 3, 10), balance=M("4650"))
    )
    assert standing_of(repos, bank).gap == M("-250")


def test_the_latest_statement_is_the_one_a_card_reports(repos: Repositories, bank: Account) -> None:
    """Two statements, the older one broken. A card reports the newest,
    because that is the one a person is looking at."""
    assert bank.id is not None
    repos.transactions.add(a_row(bank, day=2, amount="-100"))
    repos.accounts.add_assertion(
        BalanceAssertion(account_id=bank.id, as_of=date(2026, 1, 31), balance=M("4000"))
    )
    repos.accounts.add_assertion(
        BalanceAssertion(account_id=bank.id, as_of=date(2026, 3, 10), balance=M("4900"))
    )
    standing = standing_of(repos, bank)
    assert standing.checked_on == date(2026, 3, 10)
    assert standing.gap == Money.zero()


def _link_as_transfer(repos: Repositories, out_id: int, in_id: int) -> None:
    """Mark two rows as the two legs of one movement.

    Written as SQL because S24 matches transfers but no repository
    writes the table yet. The screen's behaviour depends on the link
    being there, so the test puts it there rather than asserting on
    the filter object and calling that a test.
    """
    connection = repos.connection
    connection.execute(
        "INSERT INTO transfer (out_txn_id, in_txn_id, confirmed) VALUES (?, ?, 1)",
        (out_id, in_id),
    )
    transfer_id = connection.execute("SELECT MAX(id) AS id FROM transfer").fetchone()["id"]
    connection.execute(
        "UPDATE txn SET transfer_id = ? WHERE id IN (?, ?)", (transfer_id, out_id, in_id)
    )


def test_a_transfer_out_still_counts_against_the_statement(
    repos: Repositories, bank: Account
) -> None:
    """Money moved to a savings account has left the current account,
    and the bank's statement says so.

    Reports leave transfers out because they are neither income nor
    spending. A reconciliation that copied that habit would report a
    gap the size of every transfer the household made.
    """
    assert bank.id is not None
    savings = repos.accounts.add(
        Account(name="Savings", kind=AccountKind.SAVINGS, opening_date=date(2025, 1, 1))
    )
    assert savings.id is not None
    out = repos.transactions.add(a_row(bank, day=2, amount="-1000"))
    moved = a_row(bank, day=2, amount="1000")
    coming_in = repos.transactions.add(
        Transaction(
            account_id=savings.id,
            purchase_date=moved.purchase_date,
            charge_date=moved.charge_date,
            amount=M("1000"),
            merchant_raw="Transfer",
            identity_hash=moved.identity_hash,
        )
    )
    assert out.id is not None and coming_in.id is not None
    _link_as_transfer(repos, out.id, coming_in.id)

    repos.accounts.add_assertion(
        BalanceAssertion(account_id=bank.id, as_of=date(2026, 3, 10), balance=M("4000"))
    )
    assert standing_of(repos, bank).gap == Money.zero()


def test_the_panel_counts_a_transfer_too(
    ui: QApplication, repos: Repositories, bank: Account
) -> None:
    assert bank.id is not None
    savings = repos.accounts.add(
        Account(name="Savings", kind=AccountKind.SAVINGS, opening_date=date(2025, 1, 1))
    )
    assert savings.id is not None
    out = repos.transactions.add(a_row(bank, day=2, amount="-1000"))
    coming_in = repos.transactions.add(
        Transaction(
            account_id=savings.id,
            purchase_date=date(2026, 3, 2),
            charge_date=date(2026, 3, 2),
            amount=M("1000"),
            merchant_raw="Transfer",
            identity_hash="tin".ljust(16, "0"),
        )
    )
    assert out.id is not None and coming_in.id is not None
    _link_as_transfer(repos, out.id, coming_in.id)

    panel = ReconcilePanel(repos, bank)
    result = panel.check(
        BalanceAssertion(account_id=bank.id, as_of=date(2026, 3, 10), balance=M("4000"))
    )
    assert result.counted == 1
    assert result.gap == Money.zero()


def test_an_unsaved_account_has_no_standing(repos: Repositories) -> None:
    unsaved = Account(name="Nowhere", kind=AccountKind.CHECKING, opening_date=date(2025, 1, 1))
    with pytest.raises(AccountsError):
        standing_of(repos, unsaved)


# ---------------------------------------------------------------------------
# Causes
# ---------------------------------------------------------------------------


def test_a_cause_that_explains_the_gap_says_so() -> None:
    cause = Cause(
        kind=CauseKind.SUSPECTED_DUPLICATE,
        explanation="Two charges of 250 on the same day",
        accounts_for_gap=True,
    )
    assert cause_sentence(cause) == f"Two charges of 250 on the same day ({EXPLAINED})"


def test_a_cause_that_only_narrows_it_says_something_weaker() -> None:
    """The distinction S18 draws has to survive onto the screen: a
    panel that printed both the same way would make the person sort."""
    cause = Cause(
        kind=CauseKind.MISSING_RANGE,
        explanation="Something between 1 and 10 March",
        accounts_for_gap=False,
    )
    assert cause_sentence(cause).endswith(f"({WORTH_A_LOOK})")
    assert EXPLAINED not in cause_sentence(cause)


# ---------------------------------------------------------------------------
# The reconcile panel
# ---------------------------------------------------------------------------


def test_the_panel_reports_the_correct_gap(
    ui: QApplication, repos: Repositories, bank: Account
) -> None:
    """The headline of the work package: a statement is checked and the
    difference on screen is the missing row."""
    assert bank.id is not None
    repos.transactions.add(a_row(bank, day=2, amount="-100"))
    panel = ReconcilePanel(repos, bank)
    result = panel.check(
        BalanceAssertion(account_id=bank.id, as_of=date(2026, 3, 10), balance=M("4650"))
    )

    assert result.expected == M("4650")
    assert result.computed == M("4900")
    assert result.gap == M("-250")
    assert panel.result is result


def test_the_panel_says_how_many_rows_it_counted_when_it_balances(
    ui: QApplication, repos: Repositories, bank: Account
) -> None:
    assert bank.id is not None
    repos.transactions.add(a_row(bank, day=2, amount="-100"))
    repos.transactions.add(a_row(bank, day=4, amount="-50"))
    panel = ReconcilePanel(repos, bank)
    panel.check(BalanceAssertion(account_id=bank.id, as_of=date(2026, 3, 10), balance=M("4850")))
    assert "2 transactions" in panel.verdict.text()


def test_the_panel_blames_the_earlier_statement_when_nothing_is_new(
    ui: QApplication, repos: Repositories, bank: Account
) -> None:
    """One missing row in January must not be reported as a problem
    with every statement for the rest of the year."""
    assert bank.id is not None
    repos.accounts.add_assertion(
        BalanceAssertion(account_id=bank.id, as_of=date(2026, 1, 31), balance=M("4750"))
    )
    panel = ReconcilePanel(repos, bank)
    result = panel.check(
        BalanceAssertion(account_id=bank.id, as_of=date(2026, 3, 10), balance=M("4750"))
    )
    assert result.is_inherited
    assert "already there" in panel.verdict.text()


def test_the_panel_shows_the_causes_it_was_given(
    ui: QApplication, repos: Repositories, bank: Account
) -> None:
    assert bank.id is not None
    first = a_row(bank, day=2, amount="-250")
    second = a_row(bank, day=2, amount="-250")
    repos.transactions.add(first)
    repos.transactions.add(second)
    panel = ReconcilePanel(repos, bank)
    result = panel.check(
        BalanceAssertion(account_id=bank.id, as_of=date(2026, 3, 10), balance=M("4750"))
    )
    assert result.causes, "a repeated charge is what S18 offers a cause for"
    assert panel.causes_panel.isVisibleTo(panel)
    assert panel.causes_layout.count() == len(result.causes)


def test_the_panel_shows_each_side_the_right_way_round(
    ui: QApplication, repos: Repositories, bank: Account
) -> None:
    """Two numbers on two lines, and swapping them would turn "the
    statement is lower" into "the statement is higher" while every
    total still added up."""
    assert bank.id is not None
    repos.transactions.add(a_row(bank, day=2, amount="-100"))
    panel = ReconcilePanel(repos, bank)
    panel.check(BalanceAssertion(account_id=bank.id, as_of=date(2026, 3, 10), balance=M("4650")))

    assert panel.expected.amount() == M("4650")
    assert panel.computed.amount() == M("4900")
    assert panel.gap.amount() == M("-250")


def test_checking_twice_does_not_pile_the_causes_up(
    ui: QApplication, repos: Repositories, bank: Account
) -> None:
    """A panel is used again on the next statement, and a list that
    was appended to rather than rebuilt would show last month's
    candidates under this month's gap."""
    assert bank.id is not None
    repos.transactions.add(a_row(bank, day=2, amount="-250"))
    repos.transactions.add(a_row(bank, day=2, amount="-250"))
    panel = ReconcilePanel(repos, bank)
    statement = BalanceAssertion(account_id=bank.id, as_of=date(2026, 3, 10), balance=M("4750"))
    first = panel.check(statement)
    assert panel.causes_layout.count() == len(first.causes)
    panel.check(statement)
    assert panel.causes_layout.count() == len(first.causes)


def test_a_panel_with_nothing_to_explain_shows_no_causes(
    ui: QApplication, repos: Repositories, bank: Account
) -> None:
    assert bank.id is not None
    repos.transactions.add(a_row(bank, day=2, amount="-100"))
    panel = ReconcilePanel(repos, bank)
    panel.check(BalanceAssertion(account_id=bank.id, as_of=date(2026, 3, 10), balance=M("4900")))
    assert not panel.causes_panel.isVisibleTo(panel)


def test_the_panel_never_writes_anything(
    ui: QApplication, repos: Repositories, bank: Account
) -> None:
    """A reconciliation that could write a balancing entry would be a
    reconciliation that always balances, which is worth nothing."""
    assert bank.id is not None
    repos.transactions.add(a_row(bank, day=2, amount="-100"))
    before = repos.accounts.balance(bank.id)
    assertions_before = len(repos.accounts.assertions(bank.id))

    panel = ReconcilePanel(repos, bank)
    panel.check(BalanceAssertion(account_id=bank.id, as_of=date(2026, 3, 10), balance=M("4650")))

    assert repos.accounts.balance(bank.id) == before
    assert len(repos.accounts.assertions(bank.id)) == assertions_before


def test_the_panel_announces_what_it_checked(
    ui: QApplication, repos: Repositories, bank: Account
) -> None:
    assert bank.id is not None
    panel = ReconcilePanel(repos, bank)
    seen: list[Reconciliation] = []
    panel.checked.connect(seen.append)
    result = panel.check(
        BalanceAssertion(account_id=bank.id, as_of=date(2026, 3, 10), balance=M("5000"))
    )
    assert seen == [result]


def test_an_unsaved_account_cannot_be_reconciled(ui: QApplication, repos: Repositories) -> None:
    unsaved = Account(name="Nowhere", kind=AccountKind.CHECKING, opening_date=date(2025, 1, 1))
    with pytest.raises(AccountsError):
        ReconcilePanel(repos, unsaved)


# ---------------------------------------------------------------------------
# The accounts screen
# ---------------------------------------------------------------------------


def test_an_empty_screen_offers_the_way_out(ui: QApplication, repos: Repositories) -> None:
    screen = AccountsView(repos, today=TODAY)
    assert screen.cards == []
    assert screen.empty.isVisibleTo(screen)


def test_a_card_per_account(ui: QApplication, repos: Repositories, bank: Account) -> None:
    repos.accounts.add(Account(name="Visa", kind=AccountKind.CARD, opening_date=date(2025, 1, 1)))
    screen = AccountsView(repos, today=TODAY)
    assert [card.standing.account.name for card in screen.cards] == ["Current", "Visa"]
    assert not screen.empty.isVisibleTo(screen)


def test_a_card_carries_its_state_in_words_not_only_colour(
    ui: QApplication, repos: Repositories, bank: Account
) -> None:
    """Section 6 of docs/DESIGN.md: nothing is told by colour alone,
    and a screen reader has no colour at all."""
    screen = AccountsView(repos, today=TODAY)
    card = screen.cards[0]
    assert NEVER_CHECKED in card.accessibleName()
    assert card.state.property("state") == "warning"


def test_a_freshly_checked_card_is_not_flagged(
    ui: QApplication, repos: Repositories, bank: Account
) -> None:
    assert bank.id is not None
    repos.accounts.add_assertion(
        BalanceAssertion(account_id=bank.id, as_of=TODAY, balance=M("5000"))
    )
    screen = AccountsView(repos, today=TODAY)
    assert screen.cards[0].state.property("state") is None


def test_the_screen_lists_what_nobody_has_checked(
    ui: QApplication, repos: Repositories, bank: Account
) -> None:
    assert bank.id is not None
    repos.accounts.add(Account(name="Visa", kind=AccountKind.CARD, opening_date=date(2025, 1, 1)))
    repos.accounts.add_assertion(
        BalanceAssertion(account_id=bank.id, as_of=TODAY, balance=M("5000"))
    )
    screen = AccountsView(repos, today=TODAY)
    assert [item.account.name for item in screen.stale()] == ["Visa"]


def test_a_card_drills_into_its_own_account(
    ui: QApplication, repos: Repositories, bank: Account
) -> None:
    screen = AccountsView(repos, today=TODAY)
    card = screen.cards[0]
    assert card.drill is not None
    assert card.drill.filters is not None
    assert card.drill.filters.account_ids == (bank.id,)

    seen: list[object] = []
    screen.drill_through.connect(seen.append)
    card.activated.emit(card.drill.filters)
    assert seen == [card.drill.filters]


def test_a_card_does_not_claim_to_sum_its_rows(
    ui: QApplication, repos: Repositories, bank: Account
) -> None:
    """A balance is the opening balance plus the rows, so it is not the
    sum of what the drill-down shows - and S47's invariant would fail
    on it if it said otherwise."""
    screen = AccountsView(repos, today=TODAY)
    card: AccountCard = screen.cards[0]
    assert card.drill is not None
    assert not card.drill.sums_its_rows


def test_asking_to_check_an_account_passes_the_account_on(
    ui: QApplication, repos: Repositories, bank: Account
) -> None:
    screen = AccountsView(repos, today=TODAY)
    seen: list[object] = []
    screen.reconcile_requested.connect(seen.append)
    screen.cards[0].check.click()
    assert [item.name for item in seen] == ["Current"]


def test_a_closed_account_still_gets_a_card(
    ui: QApplication, repos: Repositories, bank: Account
) -> None:
    """A closed account can still hold a balance and can certainly
    still be wrong, and one that vanished off the screen is one
    nobody will ever reconcile."""
    repos.accounts.add(
        Account(
            name="Old savings",
            kind=AccountKind.SAVINGS,
            opening_date=date(2025, 1, 1),
            is_closed=True,
        )
    )
    screen = AccountsView(repos, today=TODAY)
    assert [card.standing.account.name for card in screen.cards] == ["Current", "Old savings"]


def test_refreshing_shows_a_newly_added_account(
    ui: QApplication, repos: Repositories, bank: Account
) -> None:
    screen = AccountsView(repos, today=TODAY)
    repos.accounts.add(Account(name="Visa", kind=AccountKind.CARD, opening_date=date(2025, 1, 1)))
    screen.refresh()
    assert len(screen.cards) == 2
    # The layout as well as the list: a refresh that rebuilt the list
    # but left the old widgets in place would show four cards and
    # report two.
    assert screen.cards_layout.count() == 3, "two cards and the stretch"


# ---------------------------------------------------------------------------
# The alerts screen
# ---------------------------------------------------------------------------


def test_alerts_are_grouped_loudest_first(ui: QApplication) -> None:
    source = _Source(
        [
            an_alert(Severity.INFORMATION, "quiet"),
            an_alert(Severity.CRITICAL, "loud"),
            an_alert(Severity.WARNING, "middling"),
        ]
    )
    screen = AlertsView(_Service(), source, today=TODAY)
    assert [group.severity for group in screen.groups] == [
        Severity.CRITICAL,
        Severity.WARNING,
        Severity.INFORMATION,
    ]


def test_a_group_with_nothing_in_it_is_not_drawn(ui: QApplication) -> None:
    screen = AlertsView(_Service(), _Source([an_alert(Severity.WARNING, "one")]), today=TODAY)
    assert [group.severity for group in screen.groups] == [Severity.WARNING]


def test_a_heading_says_when_to_act_and_how_many(ui: QApplication) -> None:
    """Named by when a person should act rather than by how the badge
    feels: "critical" tells somebody how the application feels."""
    source = _Source([an_alert(Severity.CRITICAL, f"c{n}") for n in range(3)])
    screen = AlertsView(_Service(), source, today=TODAY)
    assert screen.groups[0].heading.text() == f"{HEADINGS[Severity.CRITICAL]} (3)"


def test_a_row_carries_its_severity_as_a_word(ui: QApplication) -> None:
    screen = AlertsView(_Service(), _Source([an_alert(Severity.SERIOUS, "one")]), today=TODAY)
    row = screen.rows[0]
    assert Severity.SERIOUS.value in row.accessibleName()
    assert row.property("state") == "serious"


def test_a_row_shows_an_amount_when_there_is_one(ui: QApplication) -> None:
    with_amount = an_alert(Severity.WARNING, "a", amount="-250")
    without = an_alert(Severity.WARNING, "b")
    screen = AlertsView(_Service(), _Source([with_amount, without]), today=TODAY)
    found = {row.alert.cause: row.amount for row in screen.rows}
    assert found["a"] is not None
    assert found["b"] is None


def test_every_row_offers_the_action_the_alert_named(ui: QApplication) -> None:
    """A warning without something to press is a worry rather than a
    warning - and the thing to press says what pressing it does.

    The alert's own `action` is advice: "Move money to this category
    or cut back". It was the button's label, which made the button a
    sentence of counsel rather than a control, and made three
    identical pieces of advice look like three different buttons. It
    is a line of text on the row now, and the button says where it
    goes. See `overview.FIX_IT`.
    """
    screen = AlertsView(_Service(), _Source([an_alert(Severity.WARNING, "one")]), today=TODAY)
    row = screen.rows[0]
    assert row.action.text() == FIX_IT
    assert row.advice.text() == "Look at it"
    assert "Look at it" in row.action.accessibleName()
    assert row.snooze.text() == SNOOZE
    assert row.dismiss.text() == DISMISS


def test_pressing_the_action_passes_the_alert_on(ui: QApplication) -> None:
    alert = an_alert(Severity.WARNING, "one")
    screen = AlertsView(_Service(), _Source([alert]), today=TODAY)
    seen: list[Alert] = []
    screen.acted.connect(seen.append)
    screen.rows[0].action.click()
    assert seen == [alert]


def test_dismissing_an_alert_takes_it_off_the_screen(ui: QApplication) -> None:
    source = _Source([an_alert(Severity.WARNING, "stays"), an_alert(Severity.WARNING, "goes")])
    screen = AlertsView(_Service(), source, today=TODAY)
    row = next(item for item in screen.rows if item.alert.cause == "goes")
    row.dismiss.click()
    assert [item.alert.cause for item in screen.rows] == ["stays"]


def test_a_dismissed_alert_does_not_come_back(ui: QApplication) -> None:
    """The sweep still finds it; the service remembers that it was
    dealt with. A refresh is the test of which of the two is in charge."""
    source = _Source([an_alert(Severity.WARNING, "goes")])
    screen = AlertsView(_Service(), source, today=TODAY)
    screen.rows[0].dismiss.click()
    screen.refresh()
    assert screen.rows == []
    assert screen.empty.isVisibleTo(screen)


def test_a_dismissal_is_not_a_long_snooze(ui: QApplication) -> None:
    """The two look identical on the day they are pressed. A year
    later they do not, and that is the only place the difference
    between them can be seen."""
    service = _Service()
    source = _Source([an_alert(Severity.WARNING, "gone")])
    screen = AlertsView(service, source, today=TODAY)
    screen.rows[0].dismiss.click()

    much_later = AlertsView(service, source, today=TODAY + timedelta(days=365))
    assert much_later.rows == []


def test_a_snoozed_alert_comes_back_later(ui: QApplication) -> None:
    """The difference between snooze and dismiss is a date, and the
    only way to test a date is to ask again on a later one."""
    service = _Service()
    source = _Source([an_alert(Severity.WARNING, "later")])
    screen = AlertsView(service, source, today=TODAY)
    screen.rows[0].snooze.click()
    assert screen.rows == []

    returned = AlertsView(service, source, today=TODAY + timedelta(days=30))
    assert [row.alert.cause for row in returned.rows] == ["later"]


def test_dismissal_is_announced_so_a_badge_can_follow(ui: QApplication) -> None:
    screen = AlertsView(_Service(), _Source([an_alert(Severity.WARNING, "one")]), today=TODAY)
    changes: list[int] = []
    screen.changed.connect(lambda: changes.append(1))
    screen.rows[0].dismiss.click()
    assert changes == [1]


def test_the_badge_is_the_loudest_thing_still_showing(ui: QApplication) -> None:
    source = _Source([an_alert(Severity.CRITICAL, "loud"), an_alert(Severity.WARNING, "quiet")])
    screen = AlertsView(_Service(), source, today=TODAY)
    assert screen.badge is Severity.CRITICAL

    next(row for row in screen.rows if row.alert.cause == "loud").dismiss.click()
    assert screen.badge is Severity.WARNING


def test_nothing_to_say_is_said_plainly(ui: QApplication) -> None:
    screen = AlertsView(_Service(), _Source([]), today=TODAY)
    assert screen.rows == []
    assert screen.empty.isVisibleTo(screen)
    assert ALL_CLEAR in screen.empty.sentence()


def test_a_screen_with_alerts_hides_the_empty_state(ui: QApplication) -> None:
    screen = AlertsView(_Service(), _Source([an_alert(Severity.WARNING, "one")]), today=TODAY)
    assert not screen.empty.isVisibleTo(screen)


def test_one_row_per_alert_and_no_duplicates(ui: QApplication) -> None:
    """A refresh clears the layout before it rebuilds. A screen that
    forgot to would show every alert twice after one dismissal."""
    source = _Source([an_alert(Severity.WARNING, f"w{n}") for n in range(4)])
    screen = AlertsView(_Service(), source, today=TODAY)
    screen.refresh()
    screen.refresh()
    assert len(screen.rows) == 4
    assert screen.groups_layout.count() == 2, "one group and the stretch"


def test_an_alert_row_stands_on_its_own(ui: QApplication) -> None:
    """Built outside the screen, because a row that only works inside
    one is a row that cannot be reused on the overview."""
    alert = an_alert(Severity.CRITICAL, "one", amount="-1200")
    row = AlertRow(alert)
    assert row.title.text() == alert.title
    assert row.explanation.text() == alert.explanation
    assert row.amount is not None


# ---------------------------------------------------------------------------
# Settings: reading and writing
# ---------------------------------------------------------------------------


def test_an_unset_setting_reads_as_its_default() -> None:
    settings = Settings(MemorySettings())
    for key, default in DEFAULTS.items():
        assert settings.get(key) == default


def test_an_unknown_key_is_an_error_not_a_default() -> None:
    """A typo would otherwise read as "not set" and take the default
    for ever, which is the kind of bug nobody finds."""
    settings = Settings(MemorySettings())
    with pytest.raises(SettingsError):
        settings.get("appearance/them")
    with pytest.raises(SettingsError):
        settings.set("appearance/them", "dark")


def test_a_refused_key_is_not_written_on_the_way_out() -> None:
    """Refused before the store is touched, not after: a typo that
    left a key behind would survive into the next version, where it
    might become real and carry a value nobody chose."""
    store = MemorySettings()
    with pytest.raises(SettingsError):
        Settings(store).set("appearance/them", "dark")
    assert tuple(store.keys()) == ()


def test_a_write_is_read_back_rather_than_echoed() -> None:
    """A store that refused a value must not leave the screen showing
    it, so `set` returns what the store now holds."""

    class Stubborn(MemorySettings):
        def set(self, key: str, value: Any) -> None:
            return None

    settings = Settings(Stubborn())
    assert settings.set(THEME, "dark") == DEFAULTS[THEME]


def test_every_setting_survives_a_write_and_a_fresh_read() -> None:
    """A property over `DEFAULTS` rather than a list of five keys, so
    a setting added later is covered without anybody remembering."""
    store = MemorySettings()
    written = {key: _not_the_default(key) for key in DEFAULTS}
    first = Settings(store)
    for key, value in written.items():
        first.set(key, value)

    second = Settings(store)
    assert second.as_dict() == written


def _not_the_default(key: str) -> Any:
    """Something valid for this setting that is not what it starts as.

    A test that wrote the default back would pass on a store that
    dropped every write.
    """
    default = DEFAULTS[key]
    if isinstance(default, bool):
        return not default
    if isinstance(default, int):
        return default + 1
    return f"{default}-changed"


# ---------------------------------------------------------------------------
# Settings: the screen
# ---------------------------------------------------------------------------


def test_the_screen_opens_on_what_is_stored(ui: QApplication) -> None:
    store = MemorySettings({THEME: "dark", DATE_BASIS: "charge"})
    screen = SettingsView(Settings(store))
    assert screen.theme.currentData() == "dark"
    assert screen.basis.currentData() == "charge"


def test_changing_a_control_writes_it_through(ui: QApplication) -> None:
    store = MemorySettings()
    screen = SettingsView(Settings(store))
    screen.basis.setCurrentIndex(1)
    assert store.get(DATE_BASIS) == "charge"


def test_a_change_is_announced_with_what_was_stored(ui: QApplication) -> None:
    screen = SettingsView(Settings(MemorySettings()))
    seen: list[tuple[str, Any]] = []
    screen.setting_changed.connect(lambda key, value: seen.append((key, value)))
    screen.warn_plaintext.setChecked(False)
    assert seen == [("export/warn_plaintext", False)]


def test_how_many_backups_to_keep_is_a_setting_with_a_control(
    ui: QApplication,
) -> None:
    """A setting nobody can reach is not a setting. This one decides
    how far back a household can recover from, so it needs a control
    rather than a line in a defaults table."""
    store = MemorySettings()
    screen = SettingsView(Settings(store))
    assert screen.keep.value() == DEFAULTS[BACKUP_KEEP]
    screen.keep.setValue(12)
    assert store.get(BACKUP_KEEP) == 12


def test_settings_survive_the_screen_being_rebuilt(ui: QApplication) -> None:
    """Which is what persistence means to a person: close it, open it,
    find it as you left it."""
    store = MemorySettings()
    first = SettingsView(Settings(store))
    first.basis.setCurrentIndex(1)
    first.cadence.setCurrentIndex(_index_of(first.cadence, "monthly"))
    first.warn_plaintext.setChecked(False)

    second = SettingsView(Settings(store))
    assert second.basis.currentData() == "charge"
    assert second.cadence.currentData() == "monthly"
    assert not second.warn_plaintext.isChecked()
    assert store.get(BACKUP_CADENCE) == "monthly"


def _index_of(box: Any, value: str) -> int:
    for index in range(box.count()):
        if box.itemData(index) == value:
            return index
    raise AssertionError(f"{value!r} is not an option")


def test_a_stored_value_is_a_plain_string_not_an_enum(ui: QApplication) -> None:
    """Qt flattens a `StrEnum` through `QVariant`, which is the trap
    S48 hit. What the store holds has to be comparable to what a later
    run reads back out of it."""
    store = MemorySettings()
    screen = SettingsView(Settings(store))
    screen.theme.setCurrentIndex(_index_of(screen.theme, "dark"))
    assert store.get(THEME) == "dark"
    assert type(store.get(THEME)) is str


def test_a_value_the_screen_does_not_offer_falls_back_to_the_first(
    ui: QApplication,
) -> None:
    """A settings file written by a later version can name a theme
    this one has never heard of. Showing the first entry is wrong in
    a small way; refusing to open the screen is wrong in a large one.
    """
    screen = SettingsView(Settings(MemorySettings({THEME: "solarised"})))
    assert screen.theme.currentIndex() == 0
    assert screen.theme.currentData() == "light"


def test_the_backup_warning_is_on_screen_before_anything_is_changed(
    ui: QApplication,
) -> None:
    """Afterwards is too late: a person who changed their passphrase
    because they think it was seen has not protected last month's
    backup."""
    screen = SettingsView(Settings(MemorySettings()))
    assert "Backups taken before this change" in screen.warning.text()


def test_asking_to_back_up_now_is_passed_on(ui: QApplication) -> None:
    screen = SettingsView(Settings(MemorySettings()))
    asked: list[int] = []
    screen.backup_requested.connect(lambda: asked.append(1))
    screen.now.click()
    assert asked == [1]


# ---------------------------------------------------------------------------
# Changing the passphrase
# ---------------------------------------------------------------------------


def test_a_mismatched_confirmation_is_caught_before_anything_is_tried() -> None:
    change = PassphraseChange(PASS, "a new long passphrase", "a new long passphrsae")
    assert change.problem == MISMATCH
    assert not change.is_ready


def test_a_short_password_is_accepted_and_flagged_as_short() -> None:
    """`problem` stops the change; `is_short` only colours a sentence.

    Keeping them apart is the whole design: one `if` joining them is
    all it would take for the length to become a rule again.
    """
    short = "x" * (ADVISED_LENGTH - 1)
    change = PassphraseChange(PASS, short, short)
    assert change.problem is None
    assert change.is_ready
    assert change.is_short


def test_a_password_at_the_advised_length_is_not_flagged() -> None:
    """The control. Advice given to everybody is not advice."""
    exact = "y" * ADVISED_LENGTH
    change = PassphraseChange(PASS, exact, exact)
    assert change.is_ready
    assert not change.is_short


def test_an_empty_password_is_refused() -> None:
    """The floor that survived, and the reason `problem` still exists
    for length at all."""
    change = PassphraseChange(PASS, "", "")
    assert change.problem == EMPTY
    assert not change.is_ready
    assert not change.is_short


def test_the_short_warning_names_the_length_it_advises() -> None:
    """The sentence a person actually reads, formatted the way the
    screen formats it - a `{least}` left unfilled is a real defect
    that no other test here would see."""
    assert str(ADVISED_LENGTH) in SHORT_WARNING.format(least=ADVISED_LENGTH)
    assert "{" not in SHORT_WARNING.format(least=ADVISED_LENGTH)


def test_the_wrong_current_passphrase_changes_nothing(database: Database) -> None:
    change = PassphraseChange(
        "not the passphrase", "a new long passphrase", "a new long passphrase"
    )
    with pytest.raises(SettingsError, match=WRONG):
        change_passphrase(database, change)


def test_a_change_says_what_it_did_not_do(database: Database) -> None:
    new = "a new long passphrase"
    assert change_passphrase(database, PassphraseChange(PASS, new, new)) == CHANGED
    assert "old one" in CHANGED


def test_the_passphrase_change_round_trip(
    database: Database, repos: Repositories, bank: Account, bundle: Path
) -> None:
    """The one test in this file that can lose a household's records.

    Write, change, close, and reopen twice: the old passphrase must
    open nothing and the new one must give back the same row.
    """
    assert bank.id is not None
    repos.transactions.add(a_row(bank, day=2, amount="-100"))
    new = "a different long passphrase"

    change_passphrase(database, PassphraseChange(PASS, new, new))
    database.close()

    with pytest.raises(WrongPassphraseError):
        Database.open(bundle, PASS)

    reopened = Database.open(bundle, new)
    try:
        rows = Repositories(reopened).transactions.page(None)
        assert [row.amount for row in rows] == [M("-100")]
        assert [account.name for account in Repositories(reopened).accounts.list_all()] == [
            "Current"
        ]
    finally:
        reopened.close()


def test_the_screen_reports_a_refusal_without_clearing_what_was_typed(
    ui: QApplication, database: Database
) -> None:
    screen = SettingsView(Settings(MemorySettings()), database=database)
    screen.current.setText(PASS)
    screen.replacement.setText("a new long passphrase")
    screen.confirmation.setText("a different thing entirely")

    assert screen.apply_passphrase() is False
    assert screen.message == MISMATCH
    assert screen.current.text() == PASS, "retyping all three to fix one typo is a punishment"


def test_the_screen_clears_the_fields_once_it_has_worked(
    ui: QApplication, database: Database, bundle: Path
) -> None:
    new = "a new long passphrase"
    screen = SettingsView(Settings(MemorySettings()), database=database)
    screen.current.setText(PASS)
    screen.replacement.setText(new)
    screen.confirmation.setText(new)

    changed: list[int] = []
    screen.passphrase_changed.connect(lambda: changed.append(1))
    assert screen.apply_passphrase() is True

    assert screen.message == CHANGED
    assert screen.current.text() == ""
    assert screen.replacement.text() == ""
    assert changed == [1]

    database.close()
    reopened = Database.open(bundle, new)
    reopened.close()


def test_the_message_is_readable_by_a_screen_reader(ui: QApplication, database: Database) -> None:
    screen = SettingsView(Settings(MemorySettings()), database=database)
    screen.current.setText("wrong")
    screen.replacement.setText("a new long passphrase")
    screen.confirmation.setText("a new long passphrase")
    screen.apply_passphrase()
    assert screen.result.accessibleName() == WRONG


def test_the_passphrase_fields_do_not_show_what_is_typed(
    ui: QApplication, database: Database
) -> None:
    from PySide6.QtWidgets import QLineEdit

    screen = SettingsView(Settings(MemorySettings()), database=database)
    for field in (screen.current, screen.replacement, screen.confirmation):
        assert field.echoMode() == QLineEdit.EchoMode.Password


def test_a_screen_with_no_database_says_so_rather_than_crashing(ui: QApplication) -> None:
    screen = SettingsView(Settings(MemorySettings()))
    screen.replacement.setText("a new long passphrase")
    screen.confirmation.setText("a new long passphrase")
    assert screen.apply_passphrase() is False
    assert "no database" in screen.message
