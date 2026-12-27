"""The layer between a database and the values the screens take.

`core/alerts.py` has rules and `storage/` has rows, and for most of this
project's life nothing joined them: `Sweep` was a dataclass that only
tests ever filled in, and the Alerts screen was tested against one typed
by hand. The screens were right and the rules were right and the
application showed nine placeholders.

So these tests are about the join, and they are mostly about *which*
field: a `BudgetRow` and a `CapRow` are nearly the same object seen from
two directions, and an adapter that reads `budgeted` where it meant
`allowance`, or an alert's title where it meant its explanation, is
wrong in a way no screen test and no rule test can see. Each assertion
below is one of those confusions, written down.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from fintrack.core.alerts import Alert, Kind, Severity
from fintrack.core.dates import Period
from fintrack.core.models import (
    Account,
    AccountKind,
    BalanceAssertion,
    Budget,
    BudgetPeriod,
    Category,
    CategoryKind,
    ImportBatch,
    Transaction,
)
from fintrack.core.money import Money
from fintrack.storage.crypto import KdfParams
from fintrack.storage.db import Database
from fintrack.storage.repositories import Repositories
from fintrack.ui.shell.assembly import (
    LOOKBACK_DAYS,
    attention_from,
    caps_for,
    last_import_at,
    recent,
    reconciliations_for,
    sweep_for,
)

FAST = KdfParams(time_cost=1, memory_cost=8, parallelism=1)
PASSPHRASE = "correct horse battery staple"
TODAY = date(2026, 3, 15)
MONTH = Period.containing(TODAY, "month")


@pytest.fixture
def repos(tmp_path: Path) -> Iterator[Repositories]:
    database, _ = Database.create(tmp_path / "A.fintrack", PASSPHRASE, params=FAST)
    try:
        yield Repositories(database)
    finally:
        database.close()


def an_account(repos: Repositories, name: str = "Visa") -> Account:
    account = repos.accounts.add(
        Account(name=name, kind=AccountKind.CARD, opening_date=date(2026, 1, 1))
    )
    assert account.id is not None
    return account


def a_category(repos: Repositories, name: str = "Groceries") -> Category:
    category = repos.categories.add(Category(name=name, kind=CategoryKind.EXPENSE))
    assert category.id is not None
    return category


def a_charge(
    repos: Repositories,
    account: Account,
    *,
    shekels: str,
    when: date,
    category_id: int | None = None,
    merchant: str = "Shop",
) -> Transaction:
    assert account.id is not None
    return repos.transactions.add(
        Transaction(
            account_id=account.id,
            purchase_date=when,
            charge_date=when,
            amount=Money.parse(shekels),
            merchant_raw=merchant,
            category_id=category_id,
            identity_hash=f"{merchant}{when}{shekels}".ljust(16, "0")[:32],
        )
    )


# ---------------------------------------------------------------------------
# The window a sweep reads
# ---------------------------------------------------------------------------


def test_the_window_reaches_back_months_not_days(repos: Repositories) -> None:
    """Duplicate and unusual-spend detection compare a charge against
    the ones around it, so a window of a day or two would find nothing
    and report a clean ledger."""
    account = an_account(repos)
    a_charge(repos, account, shekels="-40.00", when=TODAY - timedelta(days=90))
    a_charge(repos, account, shekels="-41.00", when=TODAY - timedelta(days=2))

    assert len(recent(repos, today=TODAY)) == 2
    assert LOOKBACK_DAYS >= 90, "a window shorter than a quarter loses the comparisons"


def test_the_window_has_an_end(repos: Repositories) -> None:
    """The control. A sweep that read the whole ledger would run on
    every visit to the Alerts screen, and S56 measured what loading
    everything does to a screen that is drawn often."""
    account = an_account(repos)
    a_charge(repos, account, shekels="-40.00", when=TODAY - timedelta(days=LOOKBACK_DAYS + 30))
    a_charge(repos, account, shekels="-41.00", when=TODAY - timedelta(days=2))

    rows = recent(repos, today=TODAY)
    assert len(rows) == 1
    assert rows[0].amount == Money.parse("-41.00")


# ---------------------------------------------------------------------------
# Budgets, in the shape the rules read
# ---------------------------------------------------------------------------


def test_a_cap_carries_the_allowance_and_not_the_bare_budget(repos: Repositories) -> None:
    """`allowance` is the cap plus whatever last month left behind;
    `budgeted` is the cap alone. Reading the second would warn a
    household that rolled money forward that they were over a budget
    they were inside."""
    account = an_account(repos)
    category = a_category(repos)
    assert category.id is not None
    repos.budgets.add(
        Budget(
            category_id=category.id,
            period=BudgetPeriod.MONTH,
            period_start=MONTH.start,
            amount=Money.parse("1000.00"),
        )
    )
    a_charge(repos, account, shekels="-250.00", when=TODAY, category_id=category.id)

    rows = caps_for(repos, MONTH, today=TODAY)
    assert len(rows) == 1
    row = rows[0]
    assert row.allowed == Money.parse("1000.00")
    assert row.spent == Money.parse("250.00"), (
        "spending is negative in the ledger and a cap is compared against its magnitude"
    )
    assert row.remaining == Money.parse("750.00")


def test_a_cap_knows_what_day_it_is(repos: Repositories) -> None:
    """`CapRow.pace` falls back to the end of the period when no day is
    given, so an adapter that dropped `today` would say every budget
    was on course until the month was over."""
    account = an_account(repos)
    category = a_category(repos)
    assert category.id is not None
    repos.budgets.add(
        Budget(
            category_id=category.id,
            period=BudgetPeriod.MONTH,
            period_start=MONTH.start,
            amount=Money.parse("1000.00"),
        )
    )
    a_charge(repos, account, shekels="-900.00", when=MONTH.start, category_id=category.id)

    row = caps_for(repos, MONTH, today=TODAY)[0]
    assert row.today == TODAY
    assert row.pace.will_overrun, "900 of 1000 by the middle of the month is a projected overrun"


def test_a_category_with_no_budget_is_not_a_cap(repos: Repositories) -> None:
    """`budget_alerts` skips a row whose cap is zero, so passing them
    through changes no alert - but it does make the sweep carry a row
    per category in the ledger for nothing."""
    account = an_account(repos)
    category = a_category(repos)
    assert category.id is not None
    a_charge(repos, account, shekels="-250.00", when=TODAY, category_id=category.id)

    assert caps_for(repos, MONTH, today=TODAY) == []


# ---------------------------------------------------------------------------
# Reconciliation
# ---------------------------------------------------------------------------


def test_an_account_with_no_statement_balance_is_not_reconciled(repos: Repositories) -> None:
    """Comparing a ledger against nothing and reporting that it agrees
    is worse than saying nothing."""
    an_account(repos)
    assert reconciliations_for(repos) == []


def test_a_statement_that_disagrees_comes_back(repos: Repositories) -> None:
    account = an_account(repos)
    assert account.id is not None
    a_charge(repos, account, shekels="-100.00", when=date(2026, 2, 10))
    repos.accounts.add_assertion(
        BalanceAssertion(
            account_id=account.id, as_of=date(2026, 2, 28), balance=Money.parse("-250.00")
        )
    )

    results = reconciliations_for(repos)
    assert len(results) == 1
    assert not results[0].is_clean


def test_the_rows_reach_the_reconciler_oldest_first(repos: Repositories) -> None:
    """`reconcile_series` walks the assertions in order and attributes
    each difference to the window since the previous one. Handed the
    rows newest first, it would put the gap in the wrong window and
    name the wrong fortnight."""
    account = an_account(repos)
    assert account.id is not None
    for day, amount in ((date(2026, 1, 10), "-100.00"), (date(2026, 2, 10), "-50.00")):
        a_charge(repos, account, shekels=amount, when=day)
    for day, balance in ((date(2026, 1, 31), "-100.00"), (date(2026, 2, 28), "-150.00")):
        repos.accounts.add_assertion(
            BalanceAssertion(account_id=account.id, as_of=day, balance=Money.parse(balance))
        )

    results = reconciliations_for(repos)
    assert [result.as_of for result in results] == [date(2026, 1, 31), date(2026, 2, 28)]
    assert all(result.is_clean for result in results), (
        "a ledger that matches both statements has no gap in either window"
    )


# ---------------------------------------------------------------------------
# The whole sweep
# ---------------------------------------------------------------------------


def test_a_sweep_over_an_empty_database_is_empty_rather_than_broken(
    repos: Repositories,
) -> None:
    """This is what the Alerts screen is built against on a first run."""
    source = sweep_for(repos, today=TODAY)
    assert source.caps == []
    assert source.transactions == []
    assert source.reconciliations == []


def test_a_sweep_gathers_what_the_rules_need(repos: Repositories) -> None:
    account = an_account(repos)
    category = a_category(repos)
    assert category.id is not None
    repos.budgets.add(
        Budget(
            category_id=category.id,
            period=BudgetPeriod.MONTH,
            period_start=MONTH.start,
            amount=Money.parse("100.00"),
        )
    )
    a_charge(repos, account, shekels="-150.00", when=TODAY, category_id=category.id)

    source = sweep_for(repos, today=TODAY)
    assert len(source.caps) == 1
    assert source.caps[0].is_over
    assert len(source.transactions) == 1
    assert source.recurring is not None


# ---------------------------------------------------------------------------
# Alerts, in the shape the Overview takes
# ---------------------------------------------------------------------------


def an_alert(
    severity: Severity = Severity.SERIOUS,
    *,
    title: str = "Groceries is over budget",
    explanation: str = "250.00 more than the 1,000.00 set for March",
    action: str = "Move money to this category",
) -> Alert:
    return Alert(
        kind=Kind.BUDGET_EXCEEDED,
        severity=severity,
        cause="budget:2026-03-01:1",
        title=title,
        explanation=explanation,
        action=action,
        amount=Money.parse("250.00"),
    )


def test_the_overview_shows_the_title_and_keeps_the_explanation() -> None:
    """The row's one line of prose is the alert's title, not its body.

    It was the other way round, on the reasoning that the figures are
    what a person can act on and a column of "X is over budget" says
    nothing. Both halves of that turned out to be wrong on screen. An
    explanation is written to follow a title and borrows its subject,
    so standing alone it loses the thing it is about: the Overview
    listed "250.00 more than the 1,000.00 set for March" three times
    over, for three different categories, with none of them named. And
    the figure was never missing - the row has a column for the amount
    beside the sentence, which is where it already was.

    The explanation is kept as `detail` and becomes the row's tooltip,
    so nothing has been dropped.
    """
    shown = attention_from([an_alert()])
    assert len(shown) == 1
    assert shown[0].sentence == "Groceries is over budget"
    assert shown[0].detail == "250.00 more than the 1,000.00 set for March"


def test_the_action_is_carried_across() -> None:
    """Every row has a button on it, and the alert says what the
    button should do. Dropping it leaves the default "Review" on
    everything, which is a screen of identical buttons."""
    assert attention_from([an_alert()])[0].action == "Move money to this category"


def test_an_information_alert_is_not_an_attention() -> None:
    """The Overview's list is headed "needs attention" and its three
    severities are the loud ones. `Attention` refuses any other value,
    so passing one through is not a judgement call - it raises."""
    quiet = an_alert(Severity.INFORMATION)
    assert attention_from([quiet]) == []


def test_the_loud_alerts_do_come_through() -> None:
    """The control for the test above: a filter that dropped
    everything would satisfy it."""
    loud = [an_alert(level) for level in (Severity.WARNING, Severity.SERIOUS, Severity.CRITICAL)]
    assert len(attention_from(loud)) == 3


# ---------------------------------------------------------------------------
# The status line
# ---------------------------------------------------------------------------


def test_a_ledger_nobody_has_fed_says_nothing(repos: Repositories) -> None:
    assert last_import_at(repos) is None


def test_the_status_line_shows_the_newest_import(repos: Repositories) -> None:
    """Oldest-first would answer a question about freshness with the
    date of the first file somebody ever imported, and it would never
    change again."""
    for day in (date(2026, 1, 5), date(2026, 3, 1), date(2026, 2, 2)):
        batch = repos.imports.add(
            ImportBatch(
                file_name=f"{day}.csv",
                file_hash=f"hash-{day}",
                imported_at=datetime(day.year, day.month, day.day, 9, 0),
            )
        )
        assert batch.id is not None
        repos.imports.mark_committed(batch.id, 10)

    assert last_import_at(repos) == date(2026, 3, 1)


def test_an_import_that_was_never_committed_does_not_count(repos: Repositories) -> None:
    """A batch is written when a preview starts and marked committed
    when the rows land. Counting the uncommitted ones would date the
    ledger from an import somebody cancelled."""
    batch = repos.imports.add(
        ImportBatch(
            file_name="cancelled.csv",
            file_hash="hash-cancelled",
            imported_at=datetime(2026, 3, 10, 9, 0),
        )
    )
    assert batch.id is not None

    committed = repos.imports.add(
        ImportBatch(
            file_name="real.csv",
            file_hash="hash-real",
            imported_at=datetime(2026, 1, 4, 9, 0),
        )
    )
    assert committed.id is not None
    repos.imports.mark_committed(committed.id, 5)

    assert last_import_at(repos) == date(2026, 1, 4)
