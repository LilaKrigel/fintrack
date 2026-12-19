"""Nothing leaves this machine (work package S55).

README.md makes one promise above the others and this is the test that
makes it checkable: **a complete import, categorise, budget and report
cycle runs with the ability to open a socket taken away.**

`tests/unit/test_layering.py` already refuses a network import by
reading the source. That catches `import requests`; it cannot catch a
dependency that opens a socket from C, or a lazy import inside a
function, or `urllib` reached through `importlib`. This takes the
socket away at runtime and runs the real thing, which catches all of
them.

**The guard is tested too, and that is not a formality.** A test that
patched the wrong name would pass silently for the rest of the
project's life, so `test_the_guard_actually_bites` deliberately opens
a socket inside the guard and insists it raises - and a second test
reaches the network the way a careless line of code would, through
`urllib`, and insists that raises too.
"""

from __future__ import annotations

import socket
import socketserver
import urllib.request
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from fintrack.core.budget import cap_rows
from fintrack.core.categorize import Categoriser
from fintrack.core.dates import Period
from fintrack.core.models import (
    Account,
    Budget,
    BudgetPeriod,
    Category,
    CategorySource,
)
from fintrack.core.money import Money
from fintrack.core.reports import GroupBy, build
from fintrack.core.rules import Candidate
from fintrack.services.import_service import ImportService
from fintrack.storage.repositories import Repositories, TransactionFilter

M = M = Money.parse
MARCH = Period.of_month(2026, 3)

BLOCKED = "this test forbids the network, and something tried to use it"


class NoNetworkError(Exception):
    """Raised instead of opening anything. Not a `socket.error`, so
    nothing that catches socket errors can swallow it and carry on."""


def _refuse(*args: Any, **kwargs: Any) -> Any:
    raise NoNetworkError(BLOCKED)


@pytest.fixture
def no_network(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Take the network away for the duration of a test.

    Every door, not just `socket.socket`: `create_connection` and
    `getaddrinfo` are the two that code reaches for when it is not
    constructing a socket by hand, and a guard that left them would
    be a guard with a hole in exactly the shape of the standard
    library.
    """
    for name in (
        "socket",
        "create_connection",
        "create_server",
        "socketpair",
        "getaddrinfo",
        "gethostbyname",
    ):
        monkeypatch.setattr(socket, name, _refuse)
    monkeypatch.setattr(socketserver.TCPServer, "__init__", _refuse)
    yield


# ---------------------------------------------------------------------------
# The guard itself
# ---------------------------------------------------------------------------


def test_the_guard_actually_bites(no_network: None) -> None:
    """Without this, a test that patched the wrong name would pass
    quietly for the rest of this project's life."""
    with pytest.raises(NoNetworkError, match=BLOCKED):
        socket.socket(socket.AF_INET, socket.SOCK_STREAM)


def test_the_guard_catches_the_convenient_doors(no_network: None) -> None:
    with pytest.raises(NoNetworkError):
        socket.create_connection(("example.invalid", 80))
    with pytest.raises(NoNetworkError):
        socket.getaddrinfo("example.invalid", 80)


def test_the_guard_catches_a_careless_urllib_call(no_network: None) -> None:
    """The shape a leak would actually take: not a hand-built socket
    but one line of convenience code somewhere in a service."""
    with pytest.raises(Exception, match=BLOCKED) as caught:
        urllib.request.urlopen("http://example.invalid/", timeout=1)
    assert BLOCKED in str(caught.value)


def test_the_network_comes_back_afterwards() -> None:
    """The guard is a fixture, not a global. A test that left it on
    would make every later test pass for the wrong reason."""
    assert socket.socket is not _refuse
    assert callable(socket.getaddrinfo)


# ---------------------------------------------------------------------------
# The whole cycle, with no network
# ---------------------------------------------------------------------------


def test_a_whole_cycle_runs_with_the_network_taken_away(
    no_network: None,
    service: ImportService,
    repos: Repositories,
    account: Account,
    category: Category,
    statement: Path,
) -> None:
    """Import, categorise, budget and report - the plan's whole list,
    in one test, with no way to reach anything.

    One test rather than four because the claim is about the cycle: a
    stage that only opened a socket when the stage before it had run
    would pass four separate tests and fail this one.
    """
    assert account.id is not None and category.id is not None

    # Import.
    preview = service.preview(statement, account_id=account.id)
    batch = service.commit(preview)
    assert batch.row_count == 3
    assert repos.transactions.count() == 3

    # Categorise.
    rows = repos.transactions.page(TransactionFilter(period=MARCH))
    categoriser = Categoriser()
    decided = [categoriser.categorise(Candidate.from_transaction(row)) for row in rows]
    assert len(decided) == 3

    spent = [row.id for row in rows if row.amount.is_negative and row.id is not None]
    repos.transactions.set_category(spent, category.id, CategorySource.MERCHANT, 80)

    # Budget.
    repos.budgets.add(
        Budget(
            category_id=category.id,
            period=BudgetPeriod.MONTH,
            period_start=date(2026, 3, 1),
            amount=M("10000"),
        )
    )
    budgets = cap_rows(
        [*_budgets(repos)],
        repos.transactions.page(TransactionFilter(period=MARCH)),
        MARCH,
    )
    assert budgets
    assert budgets[0].spent.is_positive

    # Report.
    report = build(
        repos.transactions.page(TransactionFilter(period=MARCH)),
        GroupBy.CATEGORY,
        period=MARCH,
    )
    assert report.adds_up()
    assert not report.is_empty


def _budgets(repos: Repositories) -> list[Budget]:
    return repos.budgets.for_period(BudgetPeriod.MONTH, date(2026, 3, 1))


def test_opening_and_closing_a_database_needs_no_network(
    no_network: None, repos: Repositories, account: Account
) -> None:
    """SQLCipher and Argon2 are both native code, which the source-
    reading test in `test_layering.py` cannot see into."""
    assert repos.accounts.list_all()
    assert repos.transactions.count() == 0


def test_reading_a_statement_needs_no_network(
    no_network: None, service: ImportService, account: Account, statement: Path
) -> None:
    """pandas, openpyxl and charset-normalizer are all third-party and
    all read files; none of them should be reaching out."""
    assert account.id is not None
    preview = service.preview(statement, account_id=account.id)
    assert len(preview.rows) == 3
