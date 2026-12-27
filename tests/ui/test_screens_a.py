"""Tests for the Overview, Budget and Calendar screens (work package S47).

The build plan asks for four: figures match core, drill-through, envelope
mode assignment, and a flagged negative day. Two of them needed deciding
what would actually count.

**"Every figure matches the core calculation" is tested as one property
over all three screens.** Every clickable element carries the amount it
shows and the filter that finds the rows behind it, and where the amount
is a sum of ledger rows it says so. So one test walks every element of
every screen, asks the database what that filter finds, and insists the
two are the same number. An element added to any of these screens later
is covered by it without anybody remembering to add a test - and an
element whose figure and drill-through drifted apart fails immediately.

Figures that are not sums - safe to spend, a projected balance, what is
left of an envelope - are excluded from that property by saying so in the
data, and each has its own test of its own formula. That is deliberate:
the alternative is a property test with three exceptions buried in it,
which is a property test nobody trusts.

**The negative day is checked in all three channels.** docs/DESIGN.md
section 6 allows nothing to be said by colour alone, so the test asserts
the icon, the accessible name and the `critical` state - and a day that
is merely a large spend but stays positive is checked for not having any
of them.

The offscreen platform draws nothing, so everything is asked as a number:
the cells return their days, the chart returns its data, and the running
balance is compared against the same figure `cash_balance` gives.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date, timedelta
from itertools import pairwise
from pathlib import Path
from typing import Any, cast

import pytest
from PySide6.QtCharts import QAbstractBarSeries
from PySide6.QtCore import Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication, QScrollArea, QWidget

from fintrack.core.dates import Period, add_months
from fintrack.core.models import (
    Account,
    AccountKind,
    Budget,
    BudgetPeriod,
    Category,
    CategoryKind,
    Transaction,
)
from fintrack.core.money import Money
from fintrack.storage.crypto import KdfParams
from fintrack.storage.db import Database
from fintrack.storage.repositories import Repositories, TransactionFilter
from fintrack.ui import figures
from fintrack.ui.charts.base import QtChartPanel
from fintrack.ui.figures import (
    BOUND_BY_BALANCE,
    BOUND_BY_BUDGET,
    CASH_BASIS,
    NOTHING_BUDGETED,
    SEVERITIES,
    SPENDING_BASIS,
    SUNDAY,
    UNCATEGORISED,
    Assignment,
    Attention,
    Drill,
    Envelope,
    FigureError,
    budget_rows,
    calendar_days,
    cash_balance,
    category_drills,
    coming_up,
    elapsed_fraction,
    hero_figures,
    human_day,
    month_rows,
    net_worth_at,
    net_worth_months,
    rollover_into,
    spending_filter,
    spent_in,
    weekday_names,
    weeks_of,
)
from fintrack.ui.help import explanation_for
from fintrack.ui.shell.navigation import Screen
from fintrack.ui.theme import ThemeManager, tokens
from fintrack.ui.theme.tokens import Mode as ThemeMode
from fintrack.ui.views import budget as budget_module
from fintrack.ui.views.budget import NO_CAP, OVER_BY, BudgetView
from fintrack.ui.views.calendar import (
    ITEMS_PER_CELL,
    MORE_ITEMS,
    NEGATIVE_GLYPH,
    CalendarView,
    DayCell,
)
from fintrack.ui.views.overview import (
    ALL_CLEAR,
    CATEGORY_LIMIT,
    FIX_IT,
    LOOK_AHEAD_DAYS,
    NEEDS_ATTENTION,
    Drillable,
    OverviewView,
)
from fintrack.ui.widgets import Eliding, MoneyLabel

FAST = KdfParams(time_cost=1, memory_cost=8, parallelism=1)
TODAY = date(2026, 3, 15)
MARCH = Period.of_month(2026, 3)
M = Money.parse


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def repos(tmp_path: Path) -> Iterator[Repositories]:
    database, _ = Database.create(tmp_path / "S.fintrack", "pass", params=FAST)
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


@pytest.fixture
def card(repos: Repositories) -> Account:
    return repos.accounts.add(
        Account(
            name="Visa",
            kind=AccountKind.CARD,
            opening_date=date(2025, 1, 1),
            charge_day=10,
        )
    )


@pytest.fixture
def food(repos: Repositories) -> Category:
    return repos.categories.add(Category(name="Groceries", kind=CategoryKind.EXPENSE))


@pytest.fixture
def travel(repos: Repositories) -> Category:
    return repos.categories.add(Category(name="Transport", kind=CategoryKind.EXPENSE))


_COUNTER = {"n": 0}


def a_row(
    account: Account,
    *,
    day: int = 2,
    month: int = 3,
    year: int = 2026,
    amount: str = "-100",
    merchant: str = "Shop",
    category: Category | None = None,
    charge_day: int | None = None,
    charge: date | None = None,
) -> Transaction:
    """One row. `charge_day` moves the charge within the month; `charge`
    puts it anywhere, which is what an Israeli card actually does - a
    November purchase billed on the 10th of December."""
    _COUNTER["n"] += 1
    assert account.id is not None
    when = date(year, month, day)
    if charge is None:
        charge = when if charge_day is None else date(year, month, charge_day)
    return Transaction(
        account_id=account.id,
        purchase_date=when,
        charge_date=charge,
        amount=M(amount),
        merchant_raw=merchant,
        identity_hash=f"h{_COUNTER['n']}".ljust(16, "0"),
        category_id=None if category is None else category.id,
    )


@pytest.fixture
def ledger(
    repos: Repositories, bank: Account, card: Account, food: Category, travel: Category
) -> None:
    """A March with income, two categories, an uncategorised rent and a
    tax bill large enough to take the balance under."""
    rows = [
        a_row(bank, day=2, amount="-820.40", merchant="Shufersal", category=food),
        a_row(bank, day=4, amount="-120.00", merchant="Rav Kav", category=travel),
        a_row(bank, day=5, amount="9500.00", merchant="Salary"),
        a_row(bank, day=9, amount="-4800.00", merchant="Rent"),
        a_row(bank, day=9, amount="-60.00", merchant="Water"),
        a_row(bank, day=18, amount="-9000.00", merchant="Tax"),
        a_row(card, day=20, amount="-240.00", merchant="Cafe", category=food),
    ]
    for row in rows:
        repos.transactions.add(row)


@pytest.fixture
def budgets(repos: Repositories, food: Category, travel: Category) -> None:
    assert food.id is not None and travel.id is not None
    repos.budgets.add(
        Budget(
            category_id=food.id,
            period=BudgetPeriod.MONTH,
            period_start=date(2026, 3, 1),
            amount=M("1000"),
        )
    )
    repos.budgets.add(
        Budget(
            category_id=travel.id,
            period=BudgetPeriod.MONTH,
            period_start=date(2026, 3, 1),
            amount=M("300"),
        )
    )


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
def overview(ui: QApplication, repos: Repositories, ledger: None, budgets: None) -> OverviewView:
    return OverviewView(repos, today=TODAY, attention=[a_warning(), a_crisis()])


@pytest.fixture
def budget_view(ui: QApplication, repos: Repositories, ledger: None, budgets: None) -> BudgetView:
    return BudgetView(repos, today=TODAY)


@pytest.fixture
def calendar(ui: QApplication, repos: Repositories, ledger: None) -> CalendarView:
    """The calendar as it opens: every account, on the purchase date."""
    return CalendarView(repos, today=TODAY)


@pytest.fixture
def cash_calendar(ui: QApplication, repos: Repositories, ledger: None) -> CalendarView:
    """The same month read the other way: cash accounts, on the charge
    date, under a running balance.

    A separate fixture rather than an argument to the first, because the
    two calendars answer different questions and the tests below are
    about one or the other, never about whichever happens to be the
    default. The running balance, the negative-day flag and the closing
    figure only exist on this one.
    """
    return CalendarView(repos, today=TODAY, basis=CASH_BASIS)


def make_transfer(repos: Repositories, out_id: int, in_id: int) -> None:
    """Join two rows as the two legs of one transfer.

    There is no transfer repository yet - S30 owns that - and the column
    has a foreign key, so the row is written here rather than invented.
    """
    cursor = repos.connection.execute(
        "INSERT INTO transfer (out_txn_id, in_txn_id) VALUES (?, ?)", (out_id, in_id)
    )
    transfer_id = int(cursor.lastrowid)
    for transaction_id in (out_id, in_id):
        repos.transactions.update(
            replace(repos.transactions.get(transaction_id), transfer_id=transfer_id)
        )


def a_warning() -> Attention:
    return Attention(
        "subscription",
        "warning",
        "Netflix went up 10.00 a month",
        amount=M("-10"),
        filters=spending_filter(MARCH),
    )


def a_crisis() -> Attention:
    return Attention(
        "reconcile",
        "critical",
        "Leumi is off by 240.00",
        action="Reconcile",
        filters=spending_filter(MARCH),
    )


def bar_series(chart: QtChartPanel) -> QAbstractBarSeries:
    """The one bar series of a bar form.

    `series()` is typed as the abstract base, so reading a real mark
    needs a cast; the cast lives here rather than in every assertion.
    """
    return cast("QAbstractBarSeries", chart._chart.series()[0])


def caught(signal: Any) -> list[Any]:
    """Collect what a signal emits.

    Not `seen.append` directly: a signal with no arguments would call it
    with none and `list.append` wants exactly one, which fails as a
    `TypeError` in a Qt slot and shows up as a test that saw nothing.
    """
    seen: list[Any] = []
    signal.connect(lambda *args: seen.append(args[0] if len(args) == 1 else args))
    return seen


def press(widget: Any, key: Qt.Key) -> None:
    widget.keyPressEvent(QKeyEvent(QKeyEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier))


# ---------------------------------------------------------------------------
# The arithmetic, with no window
# ---------------------------------------------------------------------------


def test_spending_excludes_income_and_transfers(repos: Repositories, ledger: None) -> None:
    filters = spending_filter(MARCH)
    assert filters.include_transfers is False
    assert filters.amount_max == figures.OUTGOING_MAX
    assert spent_in(repos, MARCH).amount == M("-15040.40")


def test_income_is_the_positive_rows(repos: Repositories, ledger: None) -> None:
    assert figures.earned_in(repos, MARCH).amount == M("9500")


def test_a_transfer_is_not_spending_but_it_does_move_the_balance(
    repos: Repositories, bank: Account
) -> None:
    """The two filters disagree about a transfer on purpose: it is not
    money spent, and it is certainly money that left the account."""
    savings = repos.accounts.add(
        Account(name="Savings", kind=AccountKind.SAVINGS, opening_date=date(2025, 1, 1))
    )
    out = repos.transactions.add(a_row(bank, day=6, amount="-1000", merchant="To savings"))
    into = repos.transactions.add(a_row(savings, day=6, amount="1000", merchant="From current"))
    assert out.id is not None and into.id is not None
    make_transfer(repos, out.id, into.id)

    assert spent_in(repos, MARCH).amount.is_zero
    sixth = next(day for day in calendar_days(repos, MARCH) if day.on == date(2026, 3, 6))
    assert len(sixth.items) == 2
    assert sixth.movement.is_zero, "both legs are cash accounts, so they cancel"
    assert calendar_days(repos, MARCH)[-1].closing == cash_balance(repos, MARCH.end)


def test_a_transfer_out_of_the_cash_accounts_moves_the_balance(
    repos: Repositories, bank: Account, card: Account
) -> None:
    out = repos.transactions.add(a_row(bank, day=6, amount="-1000", merchant="Pay the card"))
    into = repos.transactions.add(a_row(card, day=6, amount="1000", merchant="From current"))
    assert out.id is not None and into.id is not None
    make_transfer(repos, out.id, into.id)

    sixth = next(day for day in calendar_days(repos, MARCH) if day.on == date(2026, 3, 6))
    assert sixth.movement == M("-1000")
    assert sixth.closing == M("4000")


def test_spending_uses_the_purchase_date_and_cash_the_charge_date() -> None:
    assert figures.spending_filter(MARCH).date_basis == "purchase"
    assert figures.movement_filter(MARCH).date_basis == "charge"


def test_a_card_purchase_lands_in_the_month_it_is_charged(
    repos: Repositories, card: Account, food: Category
) -> None:
    repos.transactions.add(
        a_row(card, day=28, month=2, amount="-500", merchant="Late", charge_day=28)
    )
    february = Period.of_month(2026, 2)
    assert spent_in(repos, february).amount == M("-500")
    assert spent_in(repos, MARCH).amount.is_zero


def test_cash_balance_covers_the_cash_accounts_only(
    repos: Repositories, bank: Account, card: Account, ledger: None
) -> None:
    assert bank.id is not None
    assert figures.cash_account_ids(repos) == (bank.id,)
    assert cash_balance(repos, MARCH.end) == repos.accounts.balance(bank.id, as_of=MARCH.end)


def test_a_card_only_ledger_puts_its_charge_on_the_cash_calendar(
    repos: Repositories, card: Account
) -> None:
    """**The bug a user reported, both halves of it.**

    They switched the calendar to "when it leaves my account" and saw
    no credit card charges at all, under a balance at the end of the
    month of zero. Their only account is a card, `cash_account_ids`
    answered with an empty tuple, and a calendar over no accounts draws
    an empty month and never moves its balance off nothing.

    Both halves are asserted here, because fixing the first without
    the second would be a calendar that lists the charges above a
    running total that ignores them.
    """
    for day in (4, 17):
        repos.transactions.add(
            a_row(card, day=day, month=2, amount="-500", charge=date(2026, 3, 2))
        )

    days = calendar_days(repos, MARCH)

    charged = [day for day in days if day.has_items]
    assert [day.on for day in charged] == [date(2026, 3, 2)], "the charge day is missing"
    assert charged[0].movement == M("-1000")
    assert days[-1].closing == M("-1000"), "the month still ends on zero"
    assert charged[0].goes_negative


def test_a_ledger_with_a_bank_account_still_leaves_the_card_out(
    repos: Repositories, bank: Account, card: Account
) -> None:
    """The control, and the limit of the fix above.

    A card's purchases are not cash leaving a bank account; the
    monthly debit is, and that debit is a row of the bank's own which
    S30 does not create yet. So the fallback is only a fallback - a
    ledger that has somewhere for such a row to live is read strictly,
    and the open gap stays open rather than being papered over with a
    number that would be counted twice the day S30 lands.
    """
    assert bank.id is not None
    repos.transactions.add(a_row(card, day=4, amount="-500", charge=date(2026, 3, 2)))

    assert figures.cash_account_ids(repos) == (bank.id,)
    assert all(not day.has_items for day in calendar_days(repos, MARCH))


def test_net_worth_subtracts_what_is_owed(
    repos: Repositories, bank: Account, card: Account, ledger: None
) -> None:
    assert bank.id is not None and card.id is not None
    expected = repos.accounts.balance(bank.id, as_of=MARCH.end) + repos.accounts.balance(
        card.id, as_of=MARCH.end
    )
    assert net_worth_at(repos, MARCH.end) == expected
    assert net_worth_at(repos, MARCH.end) < cash_balance(repos, MARCH.end)


def test_net_worth_history_is_one_point_per_month(repos: Repositories, ledger: None) -> None:
    history = net_worth_months(repos, months=12, ending=TODAY)
    assert len(history) == 12
    assert history[-1][0] == MARCH.end
    assert [when for when, _ in history] == sorted(when for when, _ in history)


def test_a_history_of_no_months_is_refused(repos: Repositories) -> None:
    with pytest.raises(FigureError, match="at least one month"):
        net_worth_months(repos, months=0, ending=TODAY)


@pytest.mark.parametrize(
    ("today", "expected"),
    [
        (date(2026, 2, 1), 0.0),
        (date(2026, 3, 1), 1 / 31),
        (date(2026, 3, 31), 1.0),
        (date(2026, 4, 30), 1.0),
    ],
)
def test_the_target_tick_follows_the_month(today: date, expected: float) -> None:
    assert elapsed_fraction(MARCH, today) == pytest.approx(expected)


def test_a_figure_knows_its_own_magnitude() -> None:
    drill = Drill("Spent", M("-120"))
    assert drill.magnitude == M("120")
    assert not drill.is_drillable


def test_month_rows_refuses_rather_than_truncating(
    repos: Repositories, bank: Account, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A calendar that dropped rows would show a balance that was wrong
    and looked fine, so the cap raises."""
    for day in range(1, 13):
        repos.transactions.add(a_row(bank, day=day, amount="-1"))
    monkeypatch.setattr(figures, "PAGE", 2)
    monkeypatch.setattr(figures, "ROW_CAP", 4)
    with pytest.raises(FigureError, match="more than 4 transactions"):
        list(month_rows(repos, figures.movement_filter(MARCH)))


def test_month_rows_pages_through_everything(
    repos: Repositories, bank: Account, monkeypatch: pytest.MonkeyPatch
) -> None:
    for day in range(1, 13):
        repos.transactions.add(a_row(bank, day=day, amount="-1"))
    monkeypatch.setattr(figures, "PAGE", 2)
    assert len(list(month_rows(repos, figures.movement_filter(MARCH)))) == 12


# ---------------------------------------------------------------------------
# The three hero figures
# ---------------------------------------------------------------------------


def test_the_hero_figures_are_the_three_the_design_asks_for(
    repos: Repositories, ledger: None, budgets: None
) -> None:
    hero = hero_figures(repos, MARCH, TODAY)
    assert [figure.label for figure in hero.figures] == [
        "Safe to spend",
        "End of month",
        "Spent this month",
    ]


def test_spent_this_month_is_the_sum_of_its_own_rows(
    repos: Repositories, ledger: None, budgets: None
) -> None:
    hero = hero_figures(repos, MARCH, TODAY)
    assert hero.spent.sums_its_rows
    assert hero.spent.amount == repos.transactions.total(hero.spent.filters)


def test_safe_to_spend_is_bounded_by_the_budget_when_the_money_is_there(
    repos: Repositories, bank: Account, food: Category
) -> None:
    assert food.id is not None
    repos.budgets.add(
        Budget(
            category_id=food.id,
            period=BudgetPeriod.MONTH,
            period_start=date(2026, 3, 1),
            amount=M("1000"),
        )
    )
    repos.transactions.add(a_row(bank, day=2, amount="-400", category=food))
    hero = hero_figures(repos, MARCH, TODAY)
    assert hero.bound_by == BOUND_BY_BUDGET
    assert hero.safe_to_spend.amount == M("600")


def test_safe_to_spend_is_bounded_by_the_balance_when_it_is_not(
    repos: Repositories, bank: Account, food: Category
) -> None:
    """A budget with no money behind it is not money that is safe to spend."""
    assert food.id is not None
    repos.budgets.add(
        Budget(
            category_id=food.id,
            period=BudgetPeriod.MONTH,
            period_start=date(2026, 3, 1),
            amount=M("1000"),
        )
    )
    # The rent is not in any budget, so the budget still says 1,000 is
    # free; the account says 200. Only one of those is money.
    repos.transactions.add(a_row(bank, day=2, amount="-4800", merchant="Rent"))
    hero = hero_figures(repos, MARCH, TODAY)
    assert hero.bound_by == BOUND_BY_BALANCE
    assert hero.safe_to_spend.amount == M("200")
    assert hero.safe_to_spend.amount == cash_balance(repos, MARCH.end)
    assert "your balance, not your budget" in hero.safe_to_spend.caption


def test_safe_to_spend_never_goes_below_zero(
    repos: Repositories, ledger: None, budgets: None
) -> None:
    hero = hero_figures(repos, MARCH, TODAY)
    assert hero.safe_to_spend.amount.is_zero
    assert not hero.safe_to_spend.sums_its_rows


def test_safe_to_spend_says_when_the_period_ends(
    repos: Repositories, ledger: None, budgets: None
) -> None:
    hero = hero_figures(repos, MARCH, TODAY)
    assert hero.safe_to_spend.caption.startswith(f"until {human_day(date(2026, 4, 1))}")


def test_the_projected_balance_is_the_cash_balance_at_the_end(
    repos: Repositories, ledger: None, budgets: None
) -> None:
    hero = hero_figures(repos, MARCH, TODAY)
    assert hero.end_of_month.amount == cash_balance(repos, MARCH.end)
    assert not hero.end_of_month.sums_its_rows


def test_the_spend_tile_says_so_when_nothing_is_budgeted(repos: Repositories, ledger: None) -> None:
    hero = hero_figures(repos, MARCH, TODAY)
    assert hero.budgeted.is_zero
    assert hero.spent.caption == NOTHING_BUDGETED


# ---------------------------------------------------------------------------
# Budgets: caps, rollover and the order of the rows
# ---------------------------------------------------------------------------


def test_a_row_appears_for_a_budget_and_for_a_spend(
    repos: Repositories, ledger: None, budgets: None
) -> None:
    names = {row.name for row in budget_rows(repos, MARCH)}
    assert names == {"Groceries", "Transport"}


def test_a_category_with_a_budget_and_no_spending_still_has_a_row(
    repos: Repositories, food: Category
) -> None:
    assert food.id is not None
    repos.budgets.add(
        Budget(
            category_id=food.id,
            period=BudgetPeriod.MONTH,
            period_start=date(2026, 3, 1),
            amount=M("1000"),
        )
    )
    rows = budget_rows(repos, MARCH)
    assert [row.name for row in rows] == ["Groceries"]
    assert rows[0].spent.amount.is_zero
    assert rows[0].available == M("1000")


def test_the_tightest_row_is_first(repos: Repositories, ledger: None, budgets: None) -> None:
    rows = budget_rows(repos, MARCH)
    assert [row.name for row in rows] == ["Groceries", "Transport"]
    assert rows[0].available < rows[1].available
    # 820.40 at the supermarket and 240.00 on the card, which counts
    # against March because the purchase date is what a budget is about.
    assert rows[0].spent.magnitude == M("1060.40")
    assert rows[0].available == M("-60.40")


def test_the_order_is_by_what_is_left_and_not_by_name(repos: Repositories, bank: Account) -> None:
    """Named so that alphabetical and tightest-first disagree."""
    roomy = repos.categories.add(Category(name="Aardvarks", kind=CategoryKind.EXPENSE))
    tight = repos.categories.add(Category(name="Zebras", kind=CategoryKind.EXPENSE))
    for category, amount in ((roomy, "1000"), (tight, "100")):
        assert category.id is not None
        repos.budgets.add(
            Budget(
                category_id=category.id,
                period=BudgetPeriod.MONTH,
                period_start=date(2026, 3, 1),
                amount=M(amount),
            )
        )
    repos.transactions.add(a_row(bank, day=2, amount="-90", category=tight))
    assert [row.name for row in budget_rows(repos, MARCH)] == ["Zebras", "Aardvarks"]


def test_a_row_over_its_budget_says_so(repos: Repositories, bank: Account, food: Category) -> None:
    assert food.id is not None
    repos.budgets.add(
        Budget(
            category_id=food.id,
            period=BudgetPeriod.MONTH,
            period_start=date(2026, 3, 1),
            amount=M("100"),
        )
    )
    repos.transactions.add(a_row(bank, day=2, amount="-150", category=food))
    row = budget_rows(repos, MARCH)[0]
    assert row.is_over
    assert row.available == M("-50")


def test_rollover_carries_what_was_not_spent(
    repos: Repositories, bank: Account, food: Category
) -> None:
    assert food.id is not None
    for month in (1, 2, 3):
        repos.budgets.add(
            Budget(
                category_id=food.id,
                period=BudgetPeriod.MONTH,
                period_start=date(2026, month, 1),
                amount=M("1000"),
                rollover=True,
            )
        )
    repos.transactions.add(a_row(bank, month=1, day=5, amount="-400", category=food))
    repos.transactions.add(a_row(bank, month=2, day=5, amount="-900", category=food))
    # January left 600, February added 1000 and spent 900, so 700 comes in.
    assert rollover_into(repos, food.id, MARCH) == M("700")


def test_rollover_carries_a_deficit_too(repos: Repositories, bank: Account, food: Category) -> None:
    assert food.id is not None
    for month in (2, 3):
        repos.budgets.add(
            Budget(
                category_id=food.id,
                period=BudgetPeriod.MONTH,
                period_start=date(2026, month, 1),
                amount=M("1000"),
                rollover=True,
            )
        )
    repos.transactions.add(a_row(bank, month=2, day=5, amount="-1400", category=food))
    assert rollover_into(repos, food.id, MARCH) == M("-400")


def test_editing_a_past_month_changes_every_month_after_it(
    repos: Repositories, bank: Account, food: Category
) -> None:
    """S28's acceptance criterion in miniature: nothing is cached, so a
    change in month one is visible in month three."""
    assert food.id is not None
    for month in (1, 2, 3):
        repos.budgets.add(
            Budget(
                category_id=food.id,
                period=BudgetPeriod.MONTH,
                period_start=date(2026, month, 1),
                amount=M("1000"),
                rollover=True,
            )
        )
    before = rollover_into(repos, food.id, MARCH)
    repos.transactions.add(a_row(bank, month=1, day=5, amount="-250", category=food))
    assert rollover_into(repos, food.id, MARCH) == before - M("250")


def test_the_chain_stops_at_a_month_that_does_not_roll_over(
    repos: Repositories, bank: Account, food: Category
) -> None:
    assert food.id is not None
    repos.budgets.add(
        Budget(
            category_id=food.id,
            period=BudgetPeriod.MONTH,
            period_start=date(2026, 1, 1),
            amount=M("1000"),
            rollover=True,
        )
    )
    repos.budgets.add(
        Budget(
            category_id=food.id,
            period=BudgetPeriod.MONTH,
            period_start=date(2026, 2, 1),
            amount=M("1000"),
            rollover=False,
        )
    )
    assert rollover_into(repos, food.id, MARCH).is_zero


def test_the_chain_is_bounded(repos: Repositories, food: Category) -> None:
    assert food.id is not None
    start = add_months(date(2026, 3, 1), -40)
    for step in range(40):
        repos.budgets.add(
            Budget(
                category_id=food.id,
                period=BudgetPeriod.MONTH,
                period_start=add_months(start, step),
                amount=M("10"),
                rollover=True,
            )
        )
    assert rollover_into(repos, food.id, MARCH, limit=3) == M("30")


def test_the_allowance_is_the_cap_plus_what_came_forward(
    repos: Repositories, bank: Account, food: Category
) -> None:
    assert food.id is not None
    for month in (2, 3):
        repos.budgets.add(
            Budget(
                category_id=food.id,
                period=BudgetPeriod.MONTH,
                period_start=date(2026, month, 1),
                amount=M("1000"),
                rollover=True,
            )
        )
    row = budget_rows(repos, MARCH)[0]
    assert row.carried_in == M("1000")
    assert row.allowance == M("2000")
    assert row.budgeted == M("1000")


# ---------------------------------------------------------------------------
# Envelope assignment
# ---------------------------------------------------------------------------


def test_assigned_plus_unassigned_is_always_the_income() -> None:
    assignment = Assignment(
        M("10000"), (Envelope(1, "Groceries", M("2000")), Envelope(2, "Rent", M("4800")))
    )
    assert assignment.assigned + assignment.unassigned == assignment.income


def test_an_assignment_that_reaches_zero_is_balanced() -> None:
    assignment = Assignment(M("1000"), (Envelope(1, "Groceries", M("1000")),))
    assert assignment.is_balanced
    assert assignment.state == "good"
    assert assignment.sentence == "Every shekel is assigned."


def test_an_assignment_with_something_left_says_how_much() -> None:
    assignment = Assignment(M("1000"), (Envelope(1, "Groceries", M("400")),))
    assert assignment.unassigned == M("600")
    assert assignment.state == "warning"
    assert "600" in assignment.sentence


def test_assigning_more_than_came_in_is_critical() -> None:
    assignment = Assignment(M("1000"), (Envelope(1, "Groceries", M("1400")),))
    assert assignment.unassigned == M("-400")
    assert assignment.state == "critical"
    assert "more is assigned than came in" in assignment.sentence


def test_changing_one_envelope_moves_the_remainder() -> None:
    assignment = Assignment(
        M("1000"), (Envelope(1, "Groceries", M("400")), Envelope(2, "Transport", M("100")))
    )
    changed = assignment.with_assignment(1, M("900"))
    assert changed.assigned == M("1000")
    assert changed.is_balanced
    assert assignment.unassigned == M("500"), "the original is untouched"


def test_assigning_to_a_category_with_no_envelope_is_refused() -> None:
    with pytest.raises(FigureError, match="no envelope"):
        Assignment(M("1000")).with_assignment(7, M("10"))


def test_the_envelope_header_starts_from_the_caps(
    repos: Repositories, ledger: None, budgets: None
) -> None:
    rows = budget_rows(repos, MARCH)
    assignment = figures.assignment_for(repos, MARCH, rows)
    assert assignment.income == M("9500")
    assert assignment.assigned == M("1300")


# ---------------------------------------------------------------------------
# The calendar
# ---------------------------------------------------------------------------


def test_the_last_closing_balance_is_the_balance_at_the_end(
    repos: Repositories, ledger: None
) -> None:
    """S32's acceptance criterion: the running balance has to agree with
    the figure the rest of the application would give for that day."""
    days = calendar_days(repos, MARCH)
    assert days[-1].closing == cash_balance(repos, MARCH.end)


def test_the_first_opening_balance_is_the_day_before(repos: Repositories, ledger: None) -> None:
    days = calendar_days(repos, MARCH)
    assert days[0].opening == cash_balance(repos, MARCH.start - timedelta(days=1))


def test_the_opening_balance_is_before_the_first_day_not_after_it(
    repos: Repositories, bank: Account
) -> None:
    repos.transactions.add(a_row(bank, day=1, amount="-100", merchant="First"))
    days = calendar_days(repos, MARCH)
    assert days[0].opening == M("5000")
    assert days[0].closing == M("4900")


def test_each_day_opens_where_the_last_one_closed(repos: Repositories, ledger: None) -> None:
    days = calendar_days(repos, MARCH)
    for earlier, later in pairwise(days):
        assert later.opening == earlier.closing


def test_several_items_on_one_day_are_all_there(repos: Repositories, ledger: None) -> None:
    ninth = next(day for day in calendar_days(repos, MARCH) if day.on == date(2026, 3, 9))
    assert len(ninth.items) == 2
    assert ninth.movement == M("-4860")


def test_a_day_that_goes_negative_is_flagged(repos: Repositories, ledger: None) -> None:
    days = {day.on: day for day in calendar_days(repos, MARCH)}
    assert not days[date(2026, 3, 17)].goes_negative
    assert days[date(2026, 3, 18)].goes_negative


def test_a_card_charge_is_not_cash_leaving(
    repos: Repositories, card: Account, ledger: None
) -> None:
    """The twentieth has a card purchase on it and no cash movement."""
    twentieth = next(day for day in calendar_days(repos, MARCH) if day.on == date(2026, 3, 20))
    assert twentieth.items == ()
    assert twentieth.movement.is_zero


def test_every_day_of_the_month_has_a_cell(repos: Repositories, ledger: None) -> None:
    assert len(calendar_days(repos, MARCH)) == 31


@pytest.mark.parametrize(("year", "month"), [(2026, 2), (2026, 3), (2026, 4), (2024, 2)])
def test_the_grid_holds_the_month_and_nothing_else(year: int, month: int) -> None:
    period = Period.of_month(year, month)
    weeks = weeks_of(period)
    assert all(len(week) == 7 for week in weeks)
    filled = [cell for week in weeks for cell in week if cell is not None]
    assert filled == list(period.iter_days())


def test_the_week_starts_on_sunday() -> None:
    weeks = weeks_of(Period.of_month(2026, 4))
    first = weeks[0]
    assert first.index(date(2026, 4, 1)) == (date(2026, 4, 1).weekday() - SUNDAY) % 7
    assert weekday_names()[0] == "Sun"


def test_a_month_starting_on_sunday_has_no_padding() -> None:
    weeks = weeks_of(Period.of_month(2026, 3))
    assert date(2026, 3, 1).weekday() == SUNDAY
    assert weeks[0][0] == date(2026, 3, 1)


def test_coming_up_looks_forward_only(repos: Repositories, ledger: None) -> None:
    items = coming_up(repos, after=TODAY, until=TODAY + timedelta(days=LOOK_AHEAD_DAYS))
    assert [when for when, _ in items] == [date(2026, 3, 18)]


def test_a_coming_up_row_does_not_claim_to_be_its_whole_day(
    repos: Repositories, bank: Account, ledger: None
) -> None:
    """Its amount is one transaction and its filter is the day around it,
    so it must not say the two are the same number."""
    repos.transactions.add(a_row(bank, day=18, amount="-30", merchant="Phone"))
    items = coming_up(repos, after=TODAY, until=TODAY + timedelta(days=LOOK_AHEAD_DAYS))
    assert len(items) == 2
    for _, drill in items:
        assert not drill.sums_its_rows
        assert drill.filters is not None
        assert drill.amount != repos.transactions.total(drill.filters)


def test_coming_up_is_empty_when_the_window_is_backwards(repos: Repositories, ledger: None) -> None:
    assert coming_up(repos, after=TODAY, until=TODAY - timedelta(days=1)) == []


# ---------------------------------------------------------------------------
# Attention
# ---------------------------------------------------------------------------


def test_attention_is_sorted_loudest_first() -> None:
    items = figures.by_severity([a_warning(), a_crisis()])
    assert [item.severity for item in items] == ["critical", "warning"]


def test_an_unknown_severity_is_refused() -> None:
    with pytest.raises(FigureError, match="severity must be"):
        Attention("odd", "mildly worrying", "hm")


def test_every_severity_has_a_glyph() -> None:
    for severity in SEVERITIES:
        assert Attention("k", severity, "s").glyph


def test_attention_groups_by_kind_keeping_the_loudest_first() -> None:
    """The kinds are named so that loudest-first and alphabetical give
    different answers - otherwise the test passes either way."""
    items = [
        Attention("anomaly", "warning", "Unusual amount at the chemist"),
        Attention("zz_reconcile", "critical", "Leumi is off"),
        Attention("anomaly", "critical", "Unusual amount at the garage"),
    ]
    grouped = figures.grouped_by_kind(items)
    assert [kind for kind, _ in grouped] == ["zz_reconcile", "anomaly"]
    assert [item.severity for item in dict(grouped)["anomaly"]] == ["critical", "warning"]


# ---------------------------------------------------------------------------
# Every figure matches the rows behind it - the property
# ---------------------------------------------------------------------------


def every_drillable(
    overview: OverviewView, budget_view: BudgetView, calendar: CalendarView
) -> list[Drillable]:
    return [*overview.drillables(), *budget_view.drillables(), *calendar.drillables()]


def test_every_summed_figure_equals_its_own_drill_through(
    repos: Repositories,
    overview: OverviewView,
    budget_view: BudgetView,
    calendar: CalendarView,
) -> None:
    """The acceptance criterion, as one assertion over all three screens.

    An element added later is covered without anybody remembering: it is
    collected by `drillables()`, and if its figure and its filter ever
    disagree this fails.
    """
    checked = 0
    for element in every_drillable(overview, budget_view, calendar):
        drill = element.drill
        if drill is None or not drill.sums_its_rows or drill.filters is None:
            continue
        assert drill.amount == repos.transactions.total(drill.filters), drill.label
        checked += 1
    assert checked >= 10, "the property is only worth as much as the elements it covers"


def test_every_element_can_be_drilled_through(
    overview: OverviewView, budget_view: BudgetView, calendar: CalendarView
) -> None:
    for element in every_drillable(overview, budget_view, calendar):
        assert element.drill is not None
        assert element.drill.is_drillable


def test_an_alert_with_no_rows_behind_it_does_not_pretend(
    ui: QApplication, repos: Repositories, ledger: None
) -> None:
    """S33 will raise alerts that are not about particular rows - a
    backup that has not run, a template that stopped matching. The row
    is still clickable; it just does not claim to drill."""
    quiet = Attention("backup", "warning", "No backup for 30 days")
    screen = OverviewView(repos, today=TODAY, attention=[quiet])
    seen = caught(screen.drill_through)
    screen.rows[0].activate()
    assert seen == []


def test_every_element_is_reachable_by_the_keyboard(
    overview: OverviewView, budget_view: BudgetView, calendar: CalendarView
) -> None:
    """docs/DESIGN.md section 9: no mouse-only path to anything."""
    for element in every_drillable(overview, budget_view, calendar):
        assert element.focusPolicy() == Qt.FocusPolicy.StrongFocus


def test_every_element_says_what_it_is(
    overview: OverviewView, budget_view: BudgetView, calendar: CalendarView
) -> None:
    for element in every_drillable(overview, budget_view, calendar):
        assert element.accessibleName()


@pytest.mark.parametrize("key", [Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space])
def test_the_keyboard_drills_through(overview: OverviewView, key: Qt.Key) -> None:
    seen = caught(overview.drill_through)
    press(overview.tiles[0], key)
    assert len(seen) == 1
    assert isinstance(seen[0], TransactionFilter)


def test_another_key_does_not_drill_through(overview: OverviewView) -> None:
    seen = caught(overview.drill_through)
    press(overview.tiles[0], Qt.Key.Key_A)
    assert seen == []


def test_a_click_drills_through(overview: OverviewView) -> None:
    seen = caught(overview.drill_through)
    overview.tiles[2].activate()
    assert seen == [overview.hero.spent.filters]


def test_an_element_with_nothing_behind_it_does_not_pretend(ui: QApplication) -> None:
    element = Drillable(Drill("Nothing", Money.zero()))
    filters = caught(element.activated)
    clicks = caught(element.clicked)
    element.activate()
    assert filters == []
    assert len(clicks) == 1


# ---------------------------------------------------------------------------
# The Overview screen
# ---------------------------------------------------------------------------


def test_the_overview_shows_three_hero_tiles(overview: OverviewView) -> None:
    assert len(overview.tiles) == 3
    assert overview.tiles[0].tile.value() == overview.hero.safe_to_spend.amount


def test_the_spend_tile_carries_a_meter_with_a_target(overview: OverviewView) -> None:
    meter = overview.tiles[2].meter
    assert meter is not None
    assert meter.percent == round(overview.hero.spent.magnitude.percent_of(overview.hero.budgeted))


def test_no_meter_without_a_budget(ui: QApplication, repos: Repositories, ledger: None) -> None:
    screen = OverviewView(repos, today=TODAY)
    assert screen.tiles[2].meter is None


def test_the_attention_list_counts_itself(overview: OverviewView) -> None:
    assert overview.attention_title.text() == f"{NEEDS_ATTENTION} (2)"
    assert [row.item.severity for row in overview.rows] == ["critical", "warning"]


def test_an_empty_attention_list_says_so(
    ui: QApplication, repos: Repositories, ledger: None
) -> None:
    screen = OverviewView(repos, today=TODAY)
    assert screen.rows == []
    assert screen.attention_empty.sentence() == ALL_CLEAR
    assert screen.attention_title.text() == NEEDS_ATTENTION


def test_an_attention_row_offers_its_action(overview: OverviewView) -> None:
    seen = caught(overview.attention_chosen)
    row = overview.rows[0]
    # The label says what pressing it does; the advice it used to carry
    # is the tooltip and the accessible name. See `overview.FIX_IT`.
    assert row.action.text() == FIX_IT
    assert row.action.toolTip() == "Reconcile"
    assert "Reconcile" in row.action.accessibleName()
    row.action.click()
    assert seen == [row.item]


def test_an_attention_row_is_not_told_by_colour_alone(overview: OverviewView) -> None:
    row = overview.rows[0]
    assert row.property("state") is None
    assert row.findChild(type(row.sentence)) is not None
    assert row.item.severity in row.accessibleName()
    assert row.item.glyph


def test_replacing_the_attention_list_redraws_it(overview: OverviewView) -> None:
    overview.set_attention([a_warning()])
    assert len(overview.rows) == 1
    assert overview.attention_title.text() == f"{NEEDS_ATTENTION} (1)"


def test_the_category_bars_include_what_is_uncategorised(overview: OverviewView) -> None:
    assert overview.bars.data.labels[0] == UNCATEGORISED


def test_the_category_bars_are_biggest_first(overview: OverviewView) -> None:
    values = overview.bars.data.series[0].values
    assert list(values) == sorted(values, reverse=True)


def test_the_bars_are_capped_at_the_palette(
    ui: QApplication, repos: Repositories, bank: Account
) -> None:
    for index in range(CATEGORY_LIMIT + 3):
        category = repos.categories.add(Category(name=f"Cat {index}", kind=CategoryKind.EXPENSE))
        repos.transactions.add(a_row(bank, day=2, amount=f"-{index + 1}00", category=category))
    screen = OverviewView(repos, today=TODAY)
    assert len(screen.bars.data.labels) == CATEGORY_LIMIT


def test_clicking_a_bar_drills_into_that_category(overview: OverviewView) -> None:
    """Through the chart's own signal, not through the panel's plumbing:
    S46's panel has no `clicked`, and this is the subclass that adds it."""
    seen = caught(overview.drill_through)
    series = bar_series(overview.bars)
    series.clicked.emit(1, series.barSets()[0])
    assert seen == [overview._category_drills[1].filters]


def test_the_last_bar_drills_like_any_other(overview: OverviewView) -> None:
    """The boundary of the guard, which an index in the middle never
    reaches."""
    seen = caught(overview.drill_through)
    last = len(overview._category_drills) - 1
    overview.bars.bar_chosen.emit(last)
    assert seen == [overview._category_drills[last].filters]


def test_a_bar_outside_the_data_drills_nowhere(overview: OverviewView) -> None:
    seen = caught(overview.drill_through)
    overview.bars.bar_chosen.emit(99)
    assert seen == []


def test_the_table_reaches_the_same_bars(overview: OverviewView) -> None:
    """The keyboard path: the chart's table rows drill like its bars."""
    seen = caught(overview.drill_through)
    table = overview.bars.table
    overview.bars.table.activated.emit(table.model().index(0, 0))
    assert seen == [overview._category_drills[0].filters]


def test_the_chart_still_has_one_value_axis(overview: OverviewView) -> None:
    assert overview.bars.value_axis_count == 1
    assert overview.net_worth_chart.value_axis_count == 1


def test_every_chart_keeps_its_table_view(overview: OverviewView) -> None:
    for chart in (overview.bars, overview.net_worth_chart):
        chart.show_table(True)
        assert chart.is_table_shown


def test_coming_up_lists_what_is_due(overview: OverviewView) -> None:
    assert len(overview.upcoming) == 1
    drill = overview.upcoming[0].drill
    assert drill is not None
    assert drill.label == "Tax"


def test_an_empty_coming_up_says_so(ui: QApplication, repos: Repositories, bank: Account) -> None:
    screen = OverviewView(repos, today=TODAY)
    assert screen.upcoming == []
    assert screen.coming_empty.isVisibleTo(screen)


def test_the_net_worth_card_shows_the_latest_figure(
    overview: OverviewView, repos: Repositories
) -> None:
    assert overview.net_worth_now.amount() == net_worth_at(repos, MARCH.end)


def test_the_net_worth_card_asks_for_its_screen(overview: OverviewView) -> None:
    seen = caught(overview.net_worth_requested)
    overview.open_net_worth.click()
    assert len(seen) == 1


def test_the_attention_card_asks_for_the_alerts_screen(overview: OverviewView) -> None:
    seen = caught(overview.alerts_requested)
    overview.all_alerts.click()
    assert len(seen) == 1


def test_the_overview_repaints_for_the_other_theme(overview: OverviewView) -> None:
    """A chart paints its own series colours, so a stylesheet swap is not
    enough - `ThemeManager.changed` exists for exactly this."""
    before = bar_series(overview.bars).barSets()[0].color()
    overview.set_mode(ThemeMode.DARK)
    assert overview.bars.mode is ThemeMode.DARK
    assert bar_series(overview.bars).barSets()[0].color() != before


def test_refreshing_does_not_duplicate_anything(overview: OverviewView) -> None:
    """Counted in the layouts, not in the lists the screen keeps: a
    rebuild that forgot to empty them would leave the old widgets on
    screen while the lists looked perfectly tidy."""
    overview.refresh()
    overview.refresh()
    assert len(overview.tiles) == 3
    assert len(overview.rows) == 2
    assert len(overview.upcoming) == 1
    assert overview.hero_row.count() == 3
    assert overview.attention_rows.count() == 2
    assert overview.coming_rows.count() == 1


# ---------------------------------------------------------------------------
# The Budget screen
# ---------------------------------------------------------------------------


def test_the_budget_screen_has_a_row_per_category(budget_view: BudgetView) -> None:
    assert [row.row.name for row in budget_view.rows] == ["Groceries", "Transport"]


def test_a_budget_row_carries_a_meter_with_the_month_as_its_target(
    budget_view: BudgetView,
) -> None:
    meter = budget_view.rows[0].meter
    assert meter is not None
    assert meter.tick_x() is not None


def test_a_row_without_a_budget_has_no_meter(
    ui: QApplication, repos: Repositories, bank: Account, food: Category
) -> None:
    repos.transactions.add(a_row(bank, day=2, amount="-150", category=food))
    screen = BudgetView(repos, today=TODAY)
    assert screen.rows[0].meter is None
    assert screen.rows[0].remaining.text() == NO_CAP


def test_a_row_over_its_budget_is_marked(
    ui: QApplication, repos: Repositories, bank: Account, food: Category
) -> None:
    assert food.id is not None
    repos.budgets.add(
        Budget(
            category_id=food.id,
            period=BudgetPeriod.MONTH,
            period_start=date(2026, 3, 1),
            amount=M("100"),
        )
    )
    repos.transactions.add(a_row(bank, day=2, amount="-150", category=food))
    screen = BudgetView(repos, today=TODAY)
    row = screen.rows[0]
    assert row.remaining.text() == OVER_BY.format(amount=M("50").format())
    assert row.remaining.property("state") == "critical"


def test_the_carried_amount_is_shown_beside_the_cap_not_inside_it(
    ui: QApplication, repos: Repositories, food: Category
) -> None:
    assert food.id is not None
    for month in (2, 3):
        repos.budgets.add(
            Budget(
                category_id=food.id,
                period=BudgetPeriod.MONTH,
                period_start=date(2026, month, 1),
                amount=M("1000"),
                rollover=True,
            )
        )
    screen = BudgetView(repos, today=TODAY)
    row = screen.rows[0]
    assert "1,000" in row.carried.text()
    assert row.row.budgeted == M("1000")


def test_the_budget_screen_starts_in_caps_mode(budget_view: BudgetView) -> None:
    """Caps, and the strip that belongs to envelope mode stays away.

    The amount is typeable here too, which this used to assert the
    opposite of. Caps is the mode the screen opens in, so a read-only
    budget column meant the default view of the screen offered no way
    to set a budget at all - under an empty state telling the reader to
    set one. The modes differ in what they add up to, not in whether a
    number can be typed.
    """
    assert budget_view.mode is budget_module.Mode.CAPS
    assert not budget_view.strip.isVisibleTo(budget_view)
    assert budget_view.rows[0].field is not None


def test_envelope_mode_shows_the_strip_and_the_fields(budget_view: BudgetView) -> None:
    budget_view.set_mode(budget_module.Mode.ENVELOPE)
    assert budget_view.strip.isVisibleTo(budget_view)
    assert all(row.field is not None for row in budget_view.rows)


def test_the_mode_combo_moves_the_screen(budget_view: BudgetView) -> None:
    seen = caught(budget_view.mode_changed)
    budget_view.mode_box.setCurrentIndex(
        list(budget_module.Mode).index(budget_module.Mode.ENVELOPE)
    )
    assert budget_view.mode is budget_module.Mode.ENVELOPE
    assert seen == [budget_module.Mode.ENVELOPE]


def test_the_combo_stores_a_string_and_gets_the_mode_back(budget_view: BudgetView) -> None:
    """Qt flattens a `StrEnum` through a `QVariant`, so the value goes in
    and the enum is rebuilt on the way out."""
    assert budget_view.mode_box.itemData(0) == budget_module.Mode.CAPS.value
    assert isinstance(budget_view.mode_box.itemData(0), str)


def test_choosing_the_same_mode_changes_nothing(budget_view: BudgetView) -> None:
    seen = caught(budget_view.mode_changed)
    budget_view.set_mode(budget_module.Mode.CAPS)
    assert seen == []


def test_typing_an_assignment_moves_the_remainder(budget_view: BudgetView) -> None:
    budget_view.set_mode(budget_module.Mode.ENVELOPE)
    seen = caught(budget_view.assignment_changed)
    before = budget_view.assignment.unassigned
    row = budget_view.rows[0]
    field = row.field
    assert field is not None
    field.setText("500")
    field.textEdited.emit("500")
    assert budget_view.assignment.unassigned == before - (M("500") - row.row.budgeted)
    assert len(seen) == 1
    assert budget_view.strip.unassigned.amount() == budget_view.assignment.unassigned


def test_the_strip_says_what_is_left(budget_view: BudgetView) -> None:
    budget_view.set_mode(budget_module.Mode.ENVELOPE)
    assert budget_view.strip.sentence.text() == budget_view.assignment.sentence
    assert budget_view.strip.sentence.property("state") == "warning"


def test_switching_modes_keeps_the_caps(budget_view: BudgetView) -> None:
    budget_view.set_mode(budget_module.Mode.ENVELOPE)
    assert budget_view.assignment.assigned == M("1300")


def test_the_budget_screen_says_when_there_is_nothing(
    ui: QApplication, repos: Repositories
) -> None:
    screen = BudgetView(repos, today=TODAY)
    assert screen.rows == []
    assert screen.empty.isVisibleTo(screen)


def test_goals_are_named_as_missing_rather_than_left_out() -> None:
    """Still named, no longer a card of its own.

    The Budget screen used to carry a titled card reading "Sinking
    funds and goals arrive with the goals engine." It was honest and it
    was a third of the screen, given over to a feature that does not
    exist, under a list of the budgets that do - so the emptiest thing
    on the screen was the most prominent. The sentence moved into the
    screen's own explanation, where somebody asking what this screen
    does is told what it does not do as part of the answer.
    """
    budget = explanation_for(Screen.BUDGET)
    assert any("no sinking funds or savings goals yet" in line for line in budget)
    assert not hasattr(budget_module, "GOALS_LATER")


# ---------------------------------------------------------------------------
# The Calendar screen
# ---------------------------------------------------------------------------


def test_the_calendar_has_a_cell_for_every_day(calendar: CalendarView) -> None:
    assert len(calendar.cells) == 31
    assert {cell.day.on for cell in calendar.cells} == set(MARCH.iter_days())


def test_a_cell_shows_the_running_balance(calendar: CalendarView) -> None:
    cell = next(cell for cell in calendar.cells if cell.day.on == date(2026, 3, 9))
    assert cell.balance.amount() == cell.day.closing


def test_a_negative_day_is_marked_in_three_ways(cash_calendar: CalendarView) -> None:
    """Colour is the third channel, never the first (section 6)."""
    cell = next(cell for cell in cash_calendar.cells if cell.day.on == date(2026, 3, 18))
    assert cell.flag.text() == NEGATIVE_GLYPH
    assert cell.flag.property("state") == "critical"
    assert cell.balance.property("state") == "critical"
    assert "goes negative" in cell.accessibleName()


def test_a_day_that_stays_positive_is_not_marked(cash_calendar: CalendarView) -> None:
    cell = next(cell for cell in cash_calendar.cells if cell.day.on == date(2026, 3, 9))
    assert cell.flag.text() == ""
    assert cell.flag.property("state") is None
    assert "goes negative" not in cell.accessibleName()


def test_the_flagged_days_are_the_days_that_go_negative(
    cash_calendar: CalendarView, repos: Repositories
) -> None:
    expected = {
        day.on for day in calendar_days(repos, MARCH, basis=CASH_BASIS) if day.goes_negative
    }
    assert {cell.day.on for cell in cash_calendar.flagged_cells()} == expected
    assert expected


def test_a_crowded_cell_counts_what_it_cannot_show(
    ui: QApplication, repos: Repositories, bank: Account
) -> None:
    for index in range(ITEMS_PER_CELL + 2):
        repos.transactions.add(a_row(bank, day=3, amount="-10", merchant=f"Shop {index}"))
    screen = CalendarView(repos, today=TODAY)
    cell = next(cell for cell in screen.cells if cell.day.on == date(2026, 3, 3))
    labels = [child.text() for child in cell.findChildren(type(cell.number))]
    assert MORE_ITEMS.format(count=2) in labels


def test_today_is_marked(calendar: CalendarView) -> None:
    cell = next(cell for cell in calendar.cells if cell.day.on == TODAY)
    assert cell.property("state") == "good"
    assert "today" in cell.accessibleName()


def test_the_sidebar_lists_the_month(calendar: CalendarView, repos: Repositories) -> None:
    expected = sum(len(day.items) for day in calendar_days(repos, MARCH, basis=calendar.basis))
    assert len(calendar.items) == expected


def test_an_empty_month_says_so(ui: QApplication, repos: Repositories, bank: Account) -> None:
    screen = CalendarView(repos, today=TODAY)
    assert screen.items == []
    assert screen.sidebar_empty.isVisibleTo(screen)


def test_stepping_moves_a_month(calendar: CalendarView) -> None:
    seen = caught(calendar.month_changed)
    calendar.step(1)
    assert calendar.period == Period.of_month(2026, 4)
    assert len(calendar.cells) == 30
    assert seen == [calendar.period]


def test_stepping_back_over_a_year_boundary(calendar: CalendarView) -> None:
    calendar.show_month(date(2026, 1, 15))
    calendar.step(-1)
    assert calendar.period == Period.of_month(2025, 12)


def test_showing_the_same_month_changes_nothing(calendar: CalendarView) -> None:
    seen = caught(calendar.month_changed)
    calendar.show_month(date(2026, 3, 1))
    assert seen == []


def test_moving_month_does_not_leave_old_cells_behind(calendar: CalendarView) -> None:
    """Counted in the grid, not in the list: the list is replaced either
    way, and the cells that stay behind stay on screen."""
    calendar.step(1)
    calendar.step(-1)
    assert len(calendar.cells) == 31
    assert len({cell.day.on for cell in calendar.cells}) == 31
    assert len(calendar.findChildren(DayCell)) == 31


def test_the_header_shows_the_closing_balance(
    cash_calendar: CalendarView, repos: Repositories
) -> None:
    assert cash_calendar.closing.amount() == cash_balance(repos, MARCH.end)


# ---------------------------------------------------------------------------
# The two calendars, and the switch between them
# ---------------------------------------------------------------------------


def test_the_calendar_opens_on_the_day_things_were_bought(calendar: CalendarView) -> None:
    """Not on the day the money leaves.

    The cash basis is the more rigorous question and it was the only one
    the screen could ask. For somebody whose one account is a credit
    card it has no answer - no cash leaves a current account they do not
    have - so the screen they opened most often was the one screen that
    was always blank.
    """
    assert calendar.basis == SPENDING_BASIS


def test_the_two_calendars_do_not_show_the_same_thing(
    calendar: CalendarView, cash_calendar: CalendarView
) -> None:
    """The control for every test that pins a basis.

    Two fixtures that happened to agree would make each of those tests
    pass for the wrong reason.

    **What this does not show.** It passes because the two bases read
    different *accounts* - the card is in one and not the other - and it
    went on passing when the line that chooses the *date* was mutated to
    use the charge date on both. A ledger whose rows all have the two
    dates on the same day cannot tell those apart, and every row in this
    one does. `test_a_card_purchase_is_shown_on_the_day_it_was_bought`
    is the test that pulls the two dates apart; this one stays as the
    cheap check that the fixtures differ at all.
    """
    spent = {(day.on, len(day.items)) for day in calendar.days if day.has_items}
    charged = {(day.on, len(day.items)) for day in cash_calendar.days if day.has_items}
    assert spent != charged


def test_no_day_goes_negative_on_the_spending_basis(calendar: CalendarView) -> None:
    """Because no balance is carried across purchase dates.

    A purchase made today has not moved any money today. Carrying a
    total forward over those dates would mark days as overdrawn on the
    strength of arithmetic about money that is still in the account.
    """
    assert calendar.flagged_cells() == []
    assert all(not day.tracks_balance for day in calendar.days)


def test_a_day_on_the_spending_basis_shows_what_was_spent_on_it(
    calendar: CalendarView, repos: Repositories
) -> None:
    """And it is the day's own total, not a running one."""
    busiest = max(calendar.days, key=lambda day: len(day.items))
    assert busiest.has_items, "the ledger has nothing in it"
    cell = next(cell for cell in calendar.cells if cell.day.on == busiest.on)
    assert cell.balance.amount() == busiest.movement
    assert busiest.movement == repos.transactions.total(busiest.filters)


def test_a_day_with_nothing_on_it_shows_nothing(calendar: CalendarView) -> None:
    """Rather than a column of zeroes down the month.

    On the cash basis every day has a balance worth printing. On this
    one a day with no purchases has no number at all, and printing a
    zero would read as "you had nothing", which is a different claim.
    """
    empty = next(cell for cell in calendar.cells if not cell.day.has_items)
    assert not empty.balance.isVisibleTo(empty)


def test_the_month_figure_is_the_sum_of_the_days_it_shows(
    calendar: CalendarView, repos: Repositories
) -> None:
    """Not the last day's closing balance, which on this basis is just
    whatever happened on the 31st."""
    total = sum((day.movement for day in calendar.days), Money.zero())
    assert calendar.closing.amount() == total
    assert calendar.closing.amount() != calendar.days[-1].closing or total == Money.zero()


def test_the_switch_changes_the_calendar_and_says_which_one_is_on(
    calendar: CalendarView,
) -> None:
    before = [cell.day.on for cell in calendar.cells if cell.day.has_items]

    calendar.set_basis(CASH_BASIS)
    assert calendar.basis == CASH_BASIS
    assert [button.isChecked() for button in calendar.basis_choice.buttons()] == [False, True]
    assert [cell.day.on for cell in calendar.cells if cell.day.has_items] != before

    calendar.set_basis(SPENDING_BASIS)
    assert [button.isChecked() for button in calendar.basis_choice.buttons()] == [True, False]
    assert [cell.day.on for cell in calendar.cells if cell.day.has_items] == before


def test_pressing_the_switch_is_the_same_as_calling_it(calendar: CalendarView) -> None:
    """The buttons are wired, not decoration."""
    cash_button = calendar.basis_choice.buttons()[1]
    cash_button.click()
    assert calendar.basis == CASH_BASIS


def test_the_sidebar_says_which_question_it_is_answering(calendar: CalendarView) -> None:
    """ "What is due" and "what you bought" are different lists, and a
    heading that said the same for both would make the switch look
    broken when it was working."""
    bought = calendar.sidebar_title.text()
    calendar.set_basis(CASH_BASIS)
    assert calendar.sidebar_title.text() != bought
    assert calendar.closing_name.text()


def test_a_days_total_is_set_apart_from_the_purchases_under_it(
    calendar: CalendarView,
) -> None:
    """**The total and its parts cannot look the same.**

    A cell is a figure with its own components listed underneath, and
    both were `caption` - same size, same weight, same secondary grey.
    So a day reading -1,845.60 above -312.40 did not look like a total
    above a purchase; it looked like two purchases, the first of them
    one nobody recognised. The figure is a size up, a weight up and in
    full-strength ink now.

    Asserted against the type scale rather than against pixels, because
    the sizes move with the font-scale setting and the *order* is what
    has to hold at every step of it.
    """
    busiest = max(calendar.cells, key=lambda cell: len(cell.day.items))
    assert len(busiest.day.items) > 1, "a one-item day cannot show the difference"

    assert busiest.balance.property("role") == "money_label"
    assert {label.property("role") for label in busiest.findChildren(Eliding)} == {"caption"}

    total, part = tokens.Text.MONEY_LABEL, tokens.Text.CAPTION
    assert (total.weight, total.size_px) > (part.weight, part.size_px)


def test_a_cell_drills_into_its_own_day(calendar: CalendarView) -> None:
    seen = caught(calendar.drill_through)
    cell = next(cell for cell in calendar.cells if cell.day.on == date(2026, 3, 9))
    cell.activate()
    assert len(seen) == 1
    assert seen[0].period == Period(date(2026, 3, 9), date(2026, 3, 9))


def test_a_cell_drill_through_finds_exactly_its_items(
    calendar: CalendarView, repos: Repositories
) -> None:
    cell = next(cell for cell in calendar.cells if cell.day.on == date(2026, 3, 9))
    found = repos.transactions.page(cell.day.filters, limit=50)
    assert len(found) == len(cell.day.items)
    assert repos.transactions.total(cell.day.filters) == cell.day.movement


def test_the_calendar_covers_a_short_month(
    ui: QApplication, repos: Repositories, ledger: None
) -> None:
    screen = CalendarView(repos, today=TODAY, month=date(2026, 2, 10))
    assert len(screen.cells) == 28
    assert screen.period == Period.of_month(2026, 2)


def test_a_card_purchase_is_shown_on_the_day_it_was_bought(
    ui: QApplication, repos: Repositories, bank: Account, card: Account
) -> None:
    """**The defect the switch was built for, with the two dates apart.**

    An Israeli card bills a month of purchases on one later day, often
    in the following month. Asked "what did I buy in March", the screen
    has to answer on the purchase date; asked "what leaves my account in
    March", it has to leave that purchase out entirely, because the
    money goes in April.

    The ledger the other calendar tests share cannot show this. Every
    row in it has its purchase and charge dates on the same day, so the
    line that chooses between them could be mutated to use the charge
    date always and nothing objected - the two calendars still differed,
    but only because one of them reads the card account and the other
    does not. This is the test that holds the date apart from the
    account: the cash calendar here *does* read a current account with a
    row in it, so an empty answer would not pass either.
    """
    repos.transactions.add(a_row(bank, day=4, amount="-120.00", merchant="Rav Kav"))
    repos.transactions.add(
        a_row(card, day=20, amount="-240.00", merchant="Cafe", charge=date(2026, 4, 10))
    )

    def placed(screen: CalendarView) -> set[tuple[date, str]]:
        return {(day.on, item.name) for day in screen.days for item in day.items}

    spending = CalendarView(repos, today=TODAY)
    assert placed(spending) == {
        (date(2026, 3, 4), "Rav Kav"),
        (date(2026, 3, 20), "Cafe"),
    }

    cash = CalendarView(repos, today=TODAY, basis=CASH_BASIS)
    assert placed(cash) == {(date(2026, 3, 4), "Rav Kav")}


def test_a_calendar_told_to_show_no_accounts_shows_nothing(
    repos: Repositories, ledger: None
) -> None:
    """`()` is "no accounts", not "do not narrow".

    The same rule `test_an_empty_selection_selects_nothing_rather_than_everything`
    holds at the repository, said again where the calendar chooses which
    accounts to read. Written against `calendar_days` rather than a
    screen because `()` is a value `calendar_days` must be able to
    receive from a caller that means it, and the one place where
    "no accounts" and "every account" have to stay distinguishable.
    """
    assert any(day.has_items for day in calendar_days(repos, MARCH)), "the ledger is empty"
    assert all(not day.has_items for day in calendar_days(repos, MARCH, account_ids=()))


def scroll_area_above(widget: QWidget) -> QScrollArea | None:
    node = widget.parentWidget()
    while node is not None:
        if isinstance(node, QScrollArea):
            return node
        node = node.parentWidget()
    return None


def test_the_grid_scrolls_sideways_rather_than_cutting_a_number(
    calendar: CalendarView,
) -> None:
    """**The month is seven columns wide whatever the window is.**

    A day cell used to be a seventh of whatever the grid was given, and
    a seventh of a laptop beside the side panel is about 130 pixels -
    less than a five-figure amount needs. The cell took the shortfall
    out of the figure, and a squeezed `QLabel` does not elide, it cuts:
    `+₪12,500.00` was drawn as `+₪12,50`.

    Now the columns keep the width their contents need and the grid
    scrolls when the window cannot give it to them. Scrolling is the
    honest failure - the month is all still there, and nothing on
    screen is a lie.
    """
    area = scroll_area_above(calendar.grid_card)

    assert area is not None, "the grid has nowhere to scroll"
    assert area.horizontalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAsNeeded
    assert area.accessibleName(), "a scroll area is a tab stop and has to announce itself"


def test_every_column_is_as_wide_as_the_widest_day(calendar: CalendarView) -> None:
    """All seven the same: a calendar whose Tuesdays are wider than its
    Wednesdays is not a calendar."""
    widths = {calendar.grid.columnMinimumWidth(column) for column in range(7)}

    assert len(widths) == 1
    assert widths.pop() > 0


def test_the_columns_are_measured_rather_than_assumed(
    ui: QApplication, repos: Repositories, ledger: None
) -> None:
    """A constant would be wrong at both ends.

    The room a cell needs depends on the font scale, which a person can
    take to 1.75, and on how large the month's own amounts happen to be.
    """
    calendar = CalendarView(repos, today=TODAY)
    needed = calendar.grid.columnMinimumWidth(0)

    assert needed >= max(
        money.sizeHint().width()
        for cell in calendar.cells
        for money in cell.findChildren(MoneyLabel)
    )


def inside_a_scroll_area(widget: QWidget) -> bool:
    """Whether anything above `widget` scrolls.

    The parent chain rather than `findChildren(QScrollArea)` on the
    page: a page can hold several, and "this screen has a scroll area
    somewhere" is true of the calendar whether or not the panel that
    grows is the one inside it.
    """
    node = widget.parentWidget()
    while node is not None:
        if isinstance(node, QScrollArea):
            return True
        node = node.parentWidget()
    return False


def test_the_panel_the_month_fills_is_the_one_that_scrolls(calendar: CalendarView) -> None:
    """**Not "the screen has a scroll area somewhere".**

    A single Israeli card statement is twenty rows debited on one day,
    and this panel is the only thing on the screen that grows with the
    ledger - the grid is always six rows of seven. The screen-wide check
    in `test_with_data.py` asks whether the page can scroll at all, and
    it passed with the panel's scroll area deleted, because it measured
    the page's minimum height and the page still fitted. What it could
    not see is that the rows below the fold had become unreachable.
    """
    listed = calendar.sidebar_rows.parentWidget()
    assert listed is not None
    assert inside_a_scroll_area(listed), (
        "the month panel grows with the ledger and has nowhere to scroll"
    )


def test_a_short_month_sits_at_the_top_of_the_panel(
    ui: QApplication, repos: Repositories, bank: Account
) -> None:
    """Two rows in a tall panel are two rows, not two tall rows.

    Without a stretch under them `QVBoxLayout` hands each row an equal
    share of the panel, so a quiet month drew two items 391 pixels high
    with their text floating in the middle. It reads as a rendering
    fault rather than as a short list.
    """
    repos.transactions.add(a_row(bank, day=3, amount="-120.00", merchant="Shufersal"))
    repos.transactions.add(a_row(bank, day=7, amount="-45.50", merchant="Rav Kav"))

    screen = CalendarView(repos, today=TODAY)
    screen.resize(1000, 900)
    screen.show()
    QApplication.processEvents()
    try:
        rows = [item for item in screen.items if item.isVisible()]
        assert len(rows) == 2, "the fixture should put two items in the month"
        for row in rows:
            assert row.height() <= row.sizeHint().height() + 1, (
                f"a row {row.sizeHint().height()}px tall was stretched to {row.height()}px"
            )
    finally:
        screen.close()


def test_a_long_name_in_the_month_panel_gives_way_to_its_amount(
    ui: QApplication, repos: Repositories, bank: Account
) -> None:
    """The name shortens with an ellipsis; the figure keeps its width.

    `QLabel` does not elide, it cuts, and in a right-to-left row the cut
    lands on the visual left - which is where the digits are. A long
    merchant name turned -1,234.56 into something still numeric and
    still plausible. The cells were fixed first and the panel was found
    to have the same fault only because the screen was rendered again
    in Hebrew and read.
    """
    repos.transactions.add(
        a_row(
            bank,
            day=5,
            amount="-1234.56",
            merchant="Supermarket Branch Number Seventeen Haifa South",
        )
    )
    screen = CalendarView(repos, today=TODAY)
    screen.resize(520, 700)
    screen.show()
    QApplication.processEvents()
    try:
        row = screen.items[0]
        name = row.findChild(Eliding)
        assert name is not None, "the month panel's merchant name cannot elide"
        assert name.is_shortened, "the name was not squeezed, so this proves nothing"
        assert name.text().endswith("\u2026")

        amount = row.findChild(MoneyLabel)
        assert amount is not None
        assert amount.width() >= amount.sizeHint().width(), (
            f"the amount is drawn {amount.sizeHint().width() - amount.width()}px short"
        )
    finally:
        screen.close()


# ---------------------------------------------------------------------------
# What the drill-through actually finds
# ---------------------------------------------------------------------------


def test_drilling_a_category_bar_finds_that_category(
    overview: OverviewView, repos: Repositories, food: Category
) -> None:
    drill = next(item for item in category_drills(repos, MARCH) if item.label == "Groceries")
    assert drill.filters is not None
    found = repos.transactions.page(drill.filters, limit=50)
    assert {row.category_id for row in found} == {food.id}


def test_drilling_the_uncategorised_bar_finds_the_uncategorised(
    repos: Repositories, ledger: None
) -> None:
    drill = next(item for item in category_drills(repos, MARCH) if item.label == UNCATEGORISED)
    assert drill.filters is not None
    assert drill.filters.only_uncategorised
    found = repos.transactions.page(drill.filters, limit=50)
    assert found and all(row.category_id is None for row in found)


def test_drilling_a_budget_row_finds_that_category_only(
    budget_view: BudgetView, repos: Repositories
) -> None:
    row = budget_view.rows[0]
    drill = row.drill
    assert drill is not None and drill.filters is not None
    found = repos.transactions.page(drill.filters, limit=50)
    assert {transaction.category_id for transaction in found} == {row.row.category_id}
