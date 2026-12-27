"""The accounts screen: a card each, and the panel that checks one.

An account card shows the balance and the last time anybody checked
it against a statement, because an unreconciled balance is a number
the application believes and nobody has confirmed - and three months
of those is how a ledger quietly stops being true.

**The reconcile panel reports the gap and stops.** S18 works out what
is missing and offers candidate causes; this shows them in the words
S18 chose and never adjusts anything. A reconciliation that could
write a balancing entry would be a reconciliation that always
balances, which is worth nothing.

**A cause is a candidate, and the screen says so.** S18 distinguishes
"this would explain it" from "this is worth looking at", and that
distinction survives onto the screen: a cause that accounts for the
whole gap is offered as an answer and one that does not is offered as
somewhere to look.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Final

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from fintrack.core.models import Account, BalanceAssertion
from fintrack.core.money import Money
from fintrack.core.reconcile import Cause, Reconciliation, reconcile_series
from fintrack.storage.repositories import Repositories, TransactionFilter
from fintrack.ui.figures import Drill
from fintrack.ui.i18n import names, tr
from fintrack.ui.theme import tokens
from fintrack.ui.views.overview import EMPTY_GLYPH, Drillable, clear_layout
from fintrack.ui.widgets import EmptyState, MoneyLabel

ADD_AN_ACCOUNT: Final = "Add an account"

NEVER_CHECKED: Final = "Not yet checked against a statement"
BALANCES: Final = "balances"
OFF_BY: Final = "off by"
EXPLAINED: Final = "this would explain it"
WORTH_A_LOOK: Final = "worth a look"
STALE_DAYS: Final = 45
"""How long a balance may go unconfirmed before the card says so. A
month and a half: longer than one statement cycle, shorter than two."""

ROW_CAP: Final = 100_000


class AccountsError(ValueError):
    """An accounts screen that cannot be built as asked."""


# ---------------------------------------------------------------------------
# One account
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Standing:
    """What a card says about one account, worked out without Qt."""

    account: Account
    balance: Money
    checked_on: date | None
    gap: Money | None

    @property
    def is_checked(self) -> bool:
        return self.checked_on is not None

    @property
    def balances(self) -> bool:
        return self.gap is not None and self.gap.is_zero

    def is_stale(self, today: date, *, days: int = STALE_DAYS) -> bool:
        """Whether nobody has confirmed this balance lately.

        An unconfirmed balance is a number the application believes
        and nobody has checked, and three months of those is how a
        ledger quietly stops being true.
        """
        if self.checked_on is None:
            return True
        return (today - self.checked_on).days > days

    def sentence(self, today: date) -> str:
        if self.checked_on is None:
            return tr(NEVER_CHECKED)
        if self.gap is not None and not self.gap.is_zero:
            return f"{tr(OFF_BY)} {abs(self.gap).format()}"
        return f"{tr(BALANCES)} at {self.checked_on.isoformat()}"


def standing_of(
    repos: Repositories, account: Account, *, rows: Sequence[object] | None = None
) -> Standing:
    """One account's balance and the last statement it was checked against."""
    if account.id is None:
        raise AccountsError("an unsaved account has no standing")
    balance = repos.accounts.balance(account.id)
    assertions = repos.accounts.assertions(account.id)
    if not assertions:
        return Standing(account, balance, None, None)

    # The gap is `statement - (opening balance + every charge up to the
    # statement date)`, which is one SUM in SQL. This used to load every
    # transaction of the account and hand them to `reconcile_series`,
    # which is the same arithmetic done in Python over a hundred thousand
    # rows: S56 measured the accounts screen at 112ms against a 100ms
    # target, and that was one account. The candidate causes still need
    # the rows, and `ReconcilePanel` still loads them - but only when
    # somebody asks to check an account, rather than on every card every
    # time the screen is drawn.
    latest = max(assertions, key=lambda item: item.as_of)
    computed = repos.accounts.balance(account.id, as_of=latest.as_of)
    return Standing(account, balance, latest.as_of, latest.balance - computed)


class AccountCard(Drillable):
    """One account: what it holds, and whether anybody has checked."""

    reconcile_requested = Signal(object)

    def __init__(self, standing: Standing, today: date, parent: QWidget | None = None) -> None:
        account = standing.account
        assert account.id is not None
        super().__init__(
            Drill(
                label=account.name,
                amount=standing.balance,
                filters=TransactionFilter(account_ids=(account.id,)),
                caption=names.account_kind(account.kind),
                sums_its_rows=False,
            ),
            parent=parent,
        )
        self.standing = standing

        column = QVBoxLayout(self)
        column.setContentsMargins(*(tokens.Space.M,) * 4)
        column.setSpacing(tokens.Space.XS)

        header = QHBoxLayout()
        header.setSpacing(tokens.Space.S)
        self.name = QLabel(account.name)
        self.name.setProperty("role", "h2")
        header.addWidget(self.name)

        # What kind of account it is, beside its name. The card already
        # worked this out for the drill-through caption and then did not
        # show it, so three cards read "Isracard", "Leumi current" and
        # "Savings" and left it to the names to say which was a credit
        # card - which the names do only for somebody who already banks
        # in Israel.
        self.kind = QLabel(names.account_kind(account.kind))
        self.kind.setProperty("role", "caption")
        header.addWidget(self.kind)
        header.addStretch(1)

        # A balance, not a movement: no arrow and no green. See
        # `MoneyLabel.as_magnitude`.
        self.amount = MoneyLabel(standing.balance, as_magnitude=True)
        header.addWidget(self.amount)
        column.addLayout(header)

        self.state = QLabel(standing.sentence(today))
        self.state.setProperty("role", "caption")
        if standing.is_stale(today):
            # A state as well as a colour, because docs/DESIGN.md
            # section 6 forbids saying anything by colour alone.
            self.state.setProperty("state", "warning")
        column.addWidget(self.state)

        # Its own width, on the leading edge. Stretched across the card
        # it was the largest thing on the screen, which put a secondary
        # action - one most people take once a month - above the balance
        # the screen exists to show.
        self.check = QPushButton(tr("Check against a statement"))
        self.check.clicked.connect(lambda: self.reconcile_requested.emit(standing.account))
        column.addWidget(self.check, alignment=Qt.AlignmentFlag.AlignLeft)

        self.setAccessibleName(
            f"{account.name}: {standing.balance.format()}, {standing.sentence(today)}"
        )


# ---------------------------------------------------------------------------
# The reconcile panel
# ---------------------------------------------------------------------------


def cause_sentence(cause: Cause) -> str:
    """One candidate, with how much weight to give it.

    S18 already distinguishes "this would explain it" from "this is
    worth looking at", and that distinction is the useful part - a
    screen that printed every candidate the same way would make the
    person do the sorting.
    """
    weight = tr(EXPLAINED) if cause.accounts_for_gap else tr(WORTH_A_LOOK)
    return f"{cause.explanation} ({weight})"


class ReconcilePanel(QWidget):
    """What a statement balance says, against what the ledger says."""

    checked = Signal(object)
    """The `Reconciliation` this panel is showing."""

    def __init__(
        self,
        repos: Repositories,
        account: Account,
        *,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        if account.id is None:
            raise AccountsError("an unsaved account cannot be reconciled")
        self._repos = repos
        self._account = account
        self._result: Reconciliation | None = None

        column = QVBoxLayout(self)
        column.setContentsMargins(*(tokens.Space.M,) * 4)
        column.setSpacing(tokens.Space.S)

        heading = QLabel(tr("Check {}").format(account.name))
        heading.setProperty("role", "h2")
        column.addWidget(heading)

        self.expected = MoneyLabel(Money.zero())
        self.computed = MoneyLabel(Money.zero())
        self.gap = MoneyLabel(Money.zero())
        for label, widget in (
            ("The statement says", self.expected),
            ("The ledger says", self.computed),
            ("Difference", self.gap),
        ):
            row = QHBoxLayout()
            caption = QLabel(label)
            caption.setProperty("role", "caption")
            row.addWidget(caption, 1)
            row.addWidget(widget)
            column.addLayout(row)

        self.verdict = QLabel()
        self.verdict.setProperty("role", "body")
        column.addWidget(self.verdict)

        self.causes_panel = QFrame()
        self.causes_panel.setProperty("role", "card")
        self.causes_layout = QVBoxLayout(self.causes_panel)
        self.causes_layout.setContentsMargins(*(tokens.Space.S,) * 4)
        self.causes_layout.setSpacing(tokens.Space.XS)
        column.addWidget(self.causes_panel)
        column.addStretch(1)

        self.causes_panel.setVisible(False)

    @property
    def result(self) -> Reconciliation | None:
        return self._result

    def check(self, assertion: BalanceAssertion) -> Reconciliation:
        """Reconcile against one statement balance and show the answer."""
        assert self._account.id is not None
        assertions = [*self._repos.accounts.assertions(self._account.id), assertion]
        rows = self._repos.transactions.page(
            TransactionFilter(account_ids=(self._account.id,), include_transfers=True),
            limit=ROW_CAP,
            offset=0,
        )
        results = reconcile_series(account=self._account, transactions=rows, assertions=assertions)
        found = next(item for item in results if item.as_of == assertion.as_of)
        self._show(found)
        self.checked.emit(found)
        return found

    def _show(self, result: Reconciliation) -> None:
        self._result = result
        self.expected.set_amount(result.expected)
        self.computed.set_amount(result.computed)
        self.gap.set_amount(result.gap)
        self.verdict.setText(_verdict(result))

        clear_layout(self.causes_layout)
        for cause in result.causes:
            label = QLabel(cause_sentence(cause))
            label.setProperty("role", "caption")
            label.setWordWrap(True)
            self.causes_layout.addWidget(label)
        self.causes_panel.setVisible(bool(result.causes))


def _verdict(result: Reconciliation) -> str:
    if result.is_clean:
        return f"This balances, over {result.counted} transactions."
    if result.is_inherited:
        return (
            "Nothing has gone wrong since the last statement. The difference "
            "was already there - check the earlier one."
        )
    return f"{abs(result.window_gap).format()} is unaccounted for in this window."


# ---------------------------------------------------------------------------
# The screen
# ---------------------------------------------------------------------------


class AccountsView(QWidget):
    """Every account, and the panel for checking one."""

    drill_through = Signal(object)
    reconcile_requested = Signal(object)
    add_requested = Signal()
    """Somebody wants a new account. The shell owns the dialog and the
    write; this screen only asks, because it has no service and no
    business deciding what a new account is."""

    def __init__(
        self,
        repos: Repositories,
        *,
        today: date | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._repos = repos
        self._today = today if today is not None else date.today()
        self.cards: list[AccountCard] = []

        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(tokens.Space.M)

        # Accounts could be added in the onboarding wizard and nowhere
        # else, so anybody who skipped that step, or opened a second
        # card later, had no way to add one ever again - on the screen
        # whose own empty state told them to.
        head = QHBoxLayout()
        head.addStretch(1)
        self.add_button = QPushButton(tr(ADD_AN_ACCOUNT))
        self.add_button.setProperty("variant", "primary")
        self.add_button.clicked.connect(self.add_requested.emit)
        head.addWidget(self.add_button)
        column.addLayout(head)

        self.cards_layout = QVBoxLayout()
        self.cards_layout.setSpacing(tokens.Space.S)
        column.addLayout(self.cards_layout, 1)

        self.empty = EmptyState(
            EMPTY_GLYPH,
            tr("No accounts yet. Add one, and import a statement into it."),
            action=tr(ADD_AN_ACCOUNT),
        )
        self.empty.triggered.connect(self.add_requested.emit)
        self.empty.setVisible(False)
        column.addWidget(self.empty)

        self.refresh()

    @property
    def standings(self) -> list[Standing]:
        return [card.standing for card in self.cards]

    def refresh(self) -> None:
        clear_layout(self.cards_layout)
        self.cards = []
        accounts = self._repos.accounts.list_all(include_closed=True)

        for account in accounts:
            card = AccountCard(standing_of(self._repos, account), self._today)
            card.activated.connect(self.drill_through.emit)
            card.reconcile_requested.connect(self.reconcile_requested.emit)
            self.cards_layout.addWidget(card)
            self.cards.append(card)
        self.cards_layout.addStretch(1)
        self.empty.setVisible(not accounts)

    def stale(self) -> list[Standing]:
        """The accounts nobody has checked lately, which is the list a
        person should be shown first."""
        return [item for item in self.standings if item.is_stale(self._today)]


__all__ = [
    "BALANCES",
    "EXPLAINED",
    "NEVER_CHECKED",
    "OFF_BY",
    "ROW_CAP",
    "STALE_DAYS",
    "WORTH_A_LOOK",
    "AccountCard",
    "AccountsError",
    "AccountsView",
    "ReconcilePanel",
    "Standing",
    "cause_sentence",
    "standing_of",
]
