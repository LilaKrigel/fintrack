"""What the screens need that no single repository holds.

Every screen in this application was built against the shape of its own
input: the Alerts screen takes a `Sweep`, the Overview takes a sequence of
`Attention`. Both of those are values the core defines and the storage
layer has never heard of, and until this module nothing in the program
turned one into the other. They were filled in by hand, in tests, which is
why every screen passed its tests and none of them had ever been shown a
real database.

So this is the seam, and it is deliberately a separate file rather than a
method on anything. Gathering is not drawing: the rules in `core/alerts.py`
are worth reading on their own, the queries that feed them are worth
reading on their own, and a screen that did both would be the only place
either could be checked.

**It lives beside the shell rather than in `services/` because of the
layering rule.** `budget_rows` and the other repository-to-core helpers are
already in `ui/figures.py`, and a service may not import from `ui`.
Putting a second assembler underneath them would mean two places that turn
a database into figures, which is worse than one in a slightly odd spot.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, timedelta
from typing import Final

from fintrack.core.alerts import Alert, Sweep
from fintrack.core.budget import CapRow
from fintrack.core.dates import Period
from fintrack.core.models import Transaction
from fintrack.core.reconcile import Reconciliation, reconcile_series
from fintrack.core.recurring import Found, find_recurring
from fintrack.storage.repositories import Repositories, TransactionFilter
from fintrack.ui.figures import SEVERITIES, Attention, budget_rows

LOOKBACK_DAYS: Final = 180
"""How far back a sweep reads the ledger.

Duplicate and unusual-spend detection both compare a charge against the
ones around it, so they need history - but not all of it. A sweep over a
hundred thousand rows would run on every visit to the Alerts screen, and
S56 measured what loading the whole ledger does to a screen that is drawn
often. Six months is enough for every rule that looks backwards: the
longest window any of them uses is `UNUSUAL_HISTORY`, and the duplicate
window is days.
"""

SWEEP_ROW_CAP: Final = 20_000
"""A bound on the window above, for the household that imports daily.

Reached only by a ledger with more than a hundred charges a day for six
months. If it is ever hit the sweep is reading the most recent rows, which
are the ones the rules are about.
"""


def recent(repos: Repositories, *, today: date, days: int = LOOKBACK_DAYS) -> list[Transaction]:
    """The charges a sweep reasons over, newest first."""
    window = Period(today - timedelta(days=days), today)
    return repos.transactions.page(
        TransactionFilter(period=window, date_basis="charge"),
        limit=SWEEP_ROW_CAP,
    )


def caps_for(repos: Repositories, period: Period, *, today: date) -> list[CapRow]:
    """The budget rows, in the shape the budget rules read.

    `BudgetRow` is what the screens use and `CapRow` is what the rules
    use, and they are nearly the same object seen from two directions.
    The one field that does not cross is `transactions`: a `CapRow` can
    carry the rows behind its figure so that `adds_up` can check itself,
    and `budget_rows` has already reduced them to a total. Left empty
    rather than re-queried per category, because no alert rule reads it -
    `adds_up` is for the screen that shows the rows, and this is for the
    rules that only compare two numbers.
    """
    return [
        CapRow(
            category_id=row.category_id,
            name=row.name,
            allowed=row.allowance,
            spent=row.spent.magnitude,
            period=period,
            today=today,
        )
        for row in budget_rows(repos, period)
        if row.has_budget
    ]


def reconciliations_for(repos: Repositories) -> list[Reconciliation]:
    """Every account's statement balances, checked against the ledger.

    Only accounts that have an assertion: reconciling an account nobody
    has ever given a statement balance for would compare the ledger
    against nothing and report that it agrees.
    """
    results: list[Reconciliation] = []
    for account in repos.accounts.list_all():
        if account.id is None:
            continue
        assertions = repos.accounts.assertions(account.id)
        if not assertions:
            continue
        rows = repos.transactions.page(
            TransactionFilter(account_ids=(account.id,)),
            limit=SWEEP_ROW_CAP,
            descending=False,
        )
        results.extend(reconcile_series(account=account, transactions=rows, assertions=assertions))
    return results


def recurring_for(repos: Repositories, *, today: date) -> Found:
    """The repeating charges, found over the same window as the rest."""
    return find_recurring(recent(repos, today=today))


def sweep_for(repos: Repositories, *, today: date) -> Sweep:
    """Everything the alert rules run over, gathered from one database.

    Two of the seven fields are left empty, and both are gaps rather
    than decisions:

    `unparsed` would say how many rows an import could not read, and
    `import_batch` has no column for it. The number exists during an
    import and is thrown away when the batch is written, so the alert
    that tells somebody their totals are quietly wrong cannot fire. It
    needs a migration, not a query.

    `forecast` and `safe` would feed the "you run out before payday"
    alert. `core/forecast.py` builds one from expected items - card
    debits, subscriptions, income - and nothing assembles those from a
    database either. The screens use `cash_balance` instead, which is
    the balance a ledger already implies rather than a projection, so
    there is no forecast in the program to hand over.
    """
    period = Period.containing(today, "month")
    rows = recent(repos, today=today)
    return Sweep(
        caps=caps_for(repos, period, today=today),
        transactions=rows,
        recurring=find_recurring(rows),
        reconciliations=reconciliations_for(repos),
    )


def attention_from(alerts: Sequence[Alert]) -> list[Attention]:
    """The alerts the Overview shows, in the shape it shows them.

    **Information-level alerts are dropped.** The Overview's list is
    headed "needs attention" and its severities are the three loud ones;
    an alert that says a category is on course to overrun is worth a
    line on the Alerts screen and is not worth a place on the one screen
    somebody looks at every day. The count under the heading is the
    length of this list, so it says what it shows.

    **The sentence is the alert's title, not its explanation.** An
    explanation is written to follow a title and leans on it for its
    subject, so on its own it loses the thing it is about: the Overview
    listed "₪2,379.00 more than the ₪2,500.00 set for March 2026" with
    no mention of groceries, three times over, for three different
    categories. The explanation becomes the row's tooltip, where it
    still answers "more than what?" for anyone who asks.
    """
    return [
        Attention(
            kind=str(alert.kind),
            severity=str(alert.severity),
            sentence=alert.title,
            detail=alert.explanation,
            action=alert.action,
            amount=alert.amount,
        )
        for alert in alerts
        if str(alert.severity) in SEVERITIES
    ]


def last_import_at(repos: Repositories) -> date | None:
    """When the ledger was last added to, for the status bar."""
    committed = [batch for batch in repos.imports.list_all() if batch.committed]
    if not committed:
        return None
    return max(batch.imported_at for batch in committed).date()


__all__ = [
    "LOOKBACK_DAYS",
    "SWEEP_ROW_CAP",
    "attention_from",
    "caps_for",
    "last_import_at",
    "recent",
    "reconciliations_for",
    "recurring_for",
    "sweep_for",
]
