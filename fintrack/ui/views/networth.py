"""The net worth screen: a balance sheet you can click into, and its history.

S35 does the arithmetic. This shows it in the shape a balance sheet has
always had - what you own above what you owe, and the difference
underneath - and makes every line a way into the transactions behind it.

**The two sides are separate columns on purpose.** A single list sorted
by size would put the mortgage between the flat and the savings, and a
person scanning for "how much do I actually owe" would have to read
every row. Assets on the left, liabilities on the right, the difference
across the bottom: the layout is the explanation.

**A card is a liability whatever its balance says.** That is S35's rule
and this screen does not second-guess it, which is why an account in
credit still appears on the right-hand side with a negative figure
rather than quietly moving across. A balance sheet that reshuffles
itself as balances cross zero is unreadable.

**The instalment line is on the sheet, not in a footnote.** Money owed
on a sofa in four payments is money owed, and it is the line most
likely to be forgotten by the person looking at the screen - which is
exactly why it belongs in the column rather than beside it.

**Nothing here is clickable that cannot be drilled.** The instalment
line and the net worth figure are not sums of ledger rows in a period,
so they say so, the same way S47's derived figures do. A row that
offered a drill-through to the wrong list would be worse than one that
offered none.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import Final

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from fintrack.core.dates import Period
from fintrack.core.installments import Plan, plans_from_transactions
from fintrack.core.models import Transaction
from fintrack.core.money import Money
from fintrack.core.networth import (
    INSTALLMENTS,
    BalanceSheet,
    Holding,
    Point,
    balance_sheet,
    change_over,
    history,
)
from fintrack.storage.repositories import Repositories, TransactionFilter
from fintrack.ui.charts.data import ChartData, Series
from fintrack.ui.charts.forms import AreaChart
from fintrack.ui.figures import Drill
from fintrack.ui.i18n import tr
from fintrack.ui.theme import tokens
from fintrack.ui.theme.tokens import Mode
from fintrack.ui.views.overview import Drillable, clear_layout
from fintrack.ui.widgets import Eliding, EmptyState, MoneyLabel, StatTile

ASSETS: Final = "What you own"
LIABILITIES: Final = "What you owe"
CHANGE_OVER: Final = "change over this period"

NET_WORTH: Final = "Net worth"
HISTORY_MONTHS: Final = 24
"""Two years. Long enough to show a trend and short enough that a
monthly sample is still a readable number of points."""

ALL_ROWS: Final = TransactionFilter(include_transfers=True)
"""Every row the accounts ever saw. Transfers included, because a
balance is what the account holds and money moved in from savings is
in it - excluding transfers is right for *spending* and wrong here."""

ROW_CAP: Final = 100_000
"""A balance is the whole history of an account, so this screen asks
for everything. The cap is a guard against a runaway query rather than
a limit anybody should meet."""


class NetWorthError(ValueError):
    """A net worth screen that cannot be built as asked."""


# ---------------------------------------------------------------------------
# One line of the sheet
# ---------------------------------------------------------------------------


def drill_for(holding: Holding, as_of: date) -> Drill:
    """The rows behind one account's balance.

    The whole of the account's history up to the day, because that is
    what the balance is: a balance is not a period's spending and a
    filter over this month would show a list that does not add up to
    the figure above it. `sums_its_rows` is false for the same reason
    - the opening balance is in the figure and not in the rows.
    """
    return Drill(
        label=holding.name,
        amount=holding.balance,
        filters=TransactionFilter(
            account_ids=(holding.account_id,),
            period=Period(date(1970, 1, 1), as_of),
            date_basis="charge",
        ),
        caption=holding.kind.value.replace("_", " "),
        sums_its_rows=False,
    )


class SheetRow(Drillable):
    """One account on the sheet."""

    def __init__(self, holding: Holding, as_of: date, parent: QWidget | None = None) -> None:
        super().__init__(drill_for(holding, as_of), role="row", parent=parent)
        self.holding = holding

        row = QHBoxLayout(self)
        row.setContentsMargins(tokens.Space.S, tokens.Space.XS, tokens.Space.S, tokens.Space.XS)
        row.setSpacing(tokens.Space.S)

        # `Eliding`, not `QLabel`. A plain label asks for its natural
        # width, and at 560px - narrower than the 1366px floor in
        # docs/DESIGN.md, but a width a real window reaches - an account
        # whose name is long enough squeezed the amount below its own
        # hint. A squeezed QLabel does not elide, it cuts, and in a
        # right-to-left row it cuts on the digit side: `+₪5,638.50`
        # became `+₪5,63`, which is still a number and still plausible.
        # Of the two the name is the one that may give way, and it says
        # so with an ellipsis.
        self.name = Eliding(holding.name)
        self.name.setProperty("role", "body")
        row.addWidget(self.name, 1)

        shown = holding.liability_value if holding.is_liability else holding.asset_value
        # Which side of the sheet a row is on is the column it sits in,
        # not an arrow. Left to its default this drew `↑` beside every
        # asset and every debt alike, in green, which says a mortgage is
        # going well. See `MoneyLabel.as_magnitude`.
        self.amount = MoneyLabel(shown, as_magnitude=True)
        row.addWidget(self.amount)


class PlainRow(QFrame):
    """A line with nothing behind it to click into.

    The instalments, which are not an account and have no transactions
    of their own in the period - a drill-through here would open a
    list that does not add up to the number beside it.
    """

    def __init__(self, label: str, amount: Money, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("role", "row")

        row = QHBoxLayout(self)
        row.setContentsMargins(tokens.Space.S, tokens.Space.XS, tokens.Space.S, tokens.Space.XS)
        row.setSpacing(tokens.Space.S)

        self.name = Eliding(label)
        self.name.setProperty("role", "body")
        row.addWidget(self.name, 1)

        self.amount = MoneyLabel(amount, as_magnitude=True)
        row.addWidget(self.amount)
        self.setAccessibleName(f"{label}: {amount.format()}")


# ---------------------------------------------------------------------------
# The history chart
# ---------------------------------------------------------------------------


def history_data(points: Sequence[Point]) -> ChartData:
    """Net worth over time, as something an area chart can draw.

    No early return for an empty history: a series of no values beside
    no labels is already an empty `ChartData`, so the check was
    indistinguishable from no check.
    """
    return ChartData(
        labels=tuple(point.when.strftime("%b %y") for point in points),
        series=(
            Series(
                key="net_worth",
                name=tr(NET_WORTH),
                values=tuple(point.net_worth for point in points),
            ),
        ),
    )


# ---------------------------------------------------------------------------
# The screen
# ---------------------------------------------------------------------------


class NetWorthView(QWidget):
    """What you own, what you owe, the difference, and how it moved."""

    drill_through = Signal(object)

    def __init__(
        self,
        repos: Repositories,
        *,
        today: date | None = None,
        plans: Sequence[Plan] | None = None,
        months: int = HISTORY_MONTHS,
        mode: Mode = Mode.LIGHT,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        if months < 1:
            raise NetWorthError("a history needs at least one month")
        self._repos = repos
        self._today = today if today is not None else date.today()
        self._plans: list[Plan] | None = None if plans is None else list(plans)
        """The deals on the balance sheet, or `None` to rebuild them.

        `None` is what the running application passes: a payments deal is
        never stored, it is inferred from the charges each time, so the only
        honest source is the ledger that `refresh` has just read. Passing a
        sequence instead pins the plans, which is what a test that wants one
        sofa and nothing else does.
        """
        self._months = months
        self._mode = mode
        self._sheet: BalanceSheet | None = None
        self._points: list[Point] = []
        self.rows_shown: list[SheetRow] = []

        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(tokens.Space.M)

        self.headline_row = QVBoxLayout()
        self.headline_row.setContentsMargins(0, 0, 0, 0)
        self.headline: StatTile = StatTile(tr(NET_WORTH), Money.zero())
        self.headline_row.addWidget(self.headline)
        column.addLayout(self.headline_row)

        sides = QHBoxLayout()
        sides.setSpacing(tokens.Space.M)
        self.assets_panel, self.assets_layout, self.assets_total = self._build_side(tr(ASSETS))
        self.liabilities_panel, self.liabilities_layout, self.liabilities_total = self._build_side(
            tr(LIABILITIES)
        )
        sides.addWidget(self.assets_panel, 1)
        sides.addWidget(self.liabilities_panel, 1)
        column.addLayout(sides, 1)

        column.addWidget(self._build_history(), 1)

        self.empty = EmptyState(
            "[]",
            tr("No accounts yet. Add one, or import a statement, and this fills in."),
        )
        self.empty.setVisible(False)
        column.addWidget(self.empty)

        self.refresh()

    def _build_side(self, title: str) -> tuple[QFrame, QVBoxLayout, MoneyLabel]:
        panel = QFrame()
        panel.setProperty("role", "card")
        column = QVBoxLayout(panel)
        column.setContentsMargins(*(tokens.Space.M,) * 4)
        column.setSpacing(tokens.Space.XS)

        heading = QLabel(title)
        heading.setProperty("role", "h2")
        column.addWidget(heading)

        rows = QVBoxLayout()
        rows.setSpacing(0)
        column.addLayout(rows, 1)

        footer = QHBoxLayout()
        # Eliding for the same reason as the rows above it: this caption
        # takes the stretch, so it is what squeezes the total beside it
        # when the panel is half of a narrow window.
        label = Eliding(tr("Total"))
        label.setProperty("role", "caption")
        footer.addWidget(label, 1)
        # The side's total is a level like the rows it sums, so it
        # carries no arrow either: "what you owe" went up is not news
        # the arrow is allowed to call good.
        total = MoneyLabel(Money.zero(), as_magnitude=True)
        footer.addWidget(total)
        column.addLayout(footer)
        return panel, rows, total

    def _build_history(self) -> QWidget:
        panel = QFrame()
        panel.setProperty("role", "card")
        column = QVBoxLayout(panel)
        column.setContentsMargins(*(tokens.Space.M,) * 4)
        column.setSpacing(tokens.Space.S)

        header = QHBoxLayout()
        # The heading elides for the same reason an account name does:
        # it takes the stretch, so at a narrow width it is what pushes
        # the figure beside it below its own hint. A shortened "Over
        # time" costs nothing; a shortened number is a wrong number.
        heading = Eliding(tr("Over time"))
        heading.setProperty("role", "h2")
        header.addWidget(heading, 1)

        # Named, because this is the one figure on the screen that *is*
        # a movement. Unlabelled beside "Over time" it read as another
        # balance, and a balance and a change in it are the two numbers
        # a person most needs told apart.
        self.change_label = QLabel(tr(CHANGE_OVER))
        self.change_label.setProperty("role", "caption")
        header.addWidget(self.change_label)
        self.change = MoneyLabel(Money.zero())
        header.addWidget(self.change)
        column.addLayout(header)

        self.chart = AreaChart(tr(NET_WORTH), ChartData((), ()), mode=self._mode)
        column.addWidget(self.chart, 1)
        return panel

    # -- the figures -------------------------------------------------------

    @property
    def sheet(self) -> BalanceSheet | None:
        return self._sheet

    @property
    def points(self) -> list[Point]:
        return list(self._points)

    def refresh(self) -> None:
        accounts = self._repos.accounts.list_all(include_closed=True)
        rows = self._all_transactions()
        plans = self._plans if self._plans is not None else plans_from_transactions(rows)
        sheet = balance_sheet(accounts, rows, self._today, plans=plans)
        self._sheet = sheet

        period = Period.last_months(self._months, ending=self._today)
        self._points = history(accounts, rows, period, plans=plans)

        self._draw(sheet)

    def _all_transactions(self) -> list[Transaction]:
        """Every row, because a balance is the whole history of an account.

        A period filter here would give a balance that is not a
        balance: the opening figure plus a month of movements is not
        what the account holds.
        """
        return self._repos.transactions.page(ALL_ROWS, limit=ROW_CAP, offset=0)

    def _draw(self, sheet: BalanceSheet) -> None:
        # `StatTile` has no setter for its figure - S40 built it to be
        # made with one - so the headline is rebuilt, which is what
        # Overview does with its own tiles for the same reason.
        clear_layout(self.headline_row)
        self.headline = StatTile(tr(NET_WORTH), sheet.net_worth)
        self.headline_row.addWidget(self.headline)
        self.assets_total.set_amount(sheet.assets)
        self.liabilities_total.set_amount(sheet.liabilities)

        clear_layout(self.assets_layout)
        clear_layout(self.liabilities_layout)
        self.rows_shown = []

        for holding in sheet.side(liabilities=False):
            self.assets_layout.addWidget(self._row(holding))
        for holding in sheet.side(liabilities=True):
            self.liabilities_layout.addWidget(self._row(holding))
        if not sheet.installments.is_zero:
            self.liabilities_layout.addWidget(PlainRow(INSTALLMENTS, sheet.installments))

        self.assets_layout.addStretch(1)
        self.liabilities_layout.addStretch(1)

        self.chart.set_data(history_data(self._points))
        self.change.set_amount(change_over(self._points))

        self.empty.setVisible(not sheet.holdings)

    def _row(self, holding: Holding) -> SheetRow:
        row = SheetRow(holding, self._today)
        row.activated.connect(self.drill_through.emit)
        self.rows_shown.append(row)
        return row


__all__ = [
    "ALL_ROWS",
    "ASSETS",
    "CHANGE_OVER",
    "HISTORY_MONTHS",
    "LIABILITIES",
    "NET_WORTH",
    "ROW_CAP",
    "NetWorthError",
    "NetWorthView",
    "PlainRow",
    "SheetRow",
    "drill_for",
    "history_data",
]
