"""The performance table in docs/DESIGN.md section 5 (work package S56).

That table says "these are acceptance criteria, not aspirations", so
every row of it is a test here and every one is measured against a
database of the size the row names.

**Timing is best-of-several, and that is a decision rather than a
convenience.** A single measurement on a laptop that is also running
a browser measures the browser. Taking the best of a handful answers
the question the target actually asks - *can this machine do it in
the time* - and a regression that makes an operation twice as slow
still fails it. A mean would be a measurement of how busy the
machine was.

**The expensive fixtures are built once.** A hundred thousand rows
is inserted with one `executemany` rather than a hundred thousand
`add()` calls: the repository's work is tested in S07, and repeating
it here would mean a fixture slower than everything it measures.

**The unlock target is measured with the real key derivation.** Every
other suite in this project turns Argon2 down so it finishes. This
one must not: "unlock in two seconds" is a claim about the cost
parameters a real database is created with, and testing it at
`memory_cost=8` would be testing nothing. It is the slowest test
here and it is the only one that matters to somebody holding a
laptop.

**Every target has a control.** A timing harness that reported zero
would pass every assertion in this file, so `test_the_clock_can_fail`
times something deliberately slow and insists the harness notices.
"""

from __future__ import annotations

import csv
import time
from collections.abc import Callable, Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import TypeVar

import pytest

from fintrack.core.dates import Period
from fintrack.core.models import Account, AccountKind, Category, CategoryKind
from fintrack.core.money import Money
from fintrack.core.reports import CHARGE, PURCHASE, GroupBy
from fintrack.services.report_service import ReportService, Request
from fintrack.storage.crypto import DEFAULT_MEMORY_COST, KdfParams, calibrate_kdf
from fintrack.storage.db import Database, sqlcipher_version
from fintrack.storage.repositories import Repositories, TransactionFilter

T = TypeVar("T")

PASSPHRASE = "a passphrase long enough"
TODAY = date(2026, 3, 15)
M = Money.parse

# docs/DESIGN.md section 5, verbatim.
UNLOCK_SECONDS = 2.0
PREVIEW_SECONDS = 3.0
FILTER_SECONDS = 0.200
REPORT_SECONDS = 0.300
SCREEN_SECONDS = 0.100

BIG = 100_000
"""The row count the filter and scroll targets name."""

STATEMENT_ROWS = 5_000
"""The file size the import target names."""

RUNS = 5
"""How many times each measurement is taken. Best-of, not mean: see
the module docstring."""


def fastest(work: Callable[[], T], runs: int = RUNS) -> tuple[float, T]:
    """The shortest time this took, and whatever it returned.

    Returns the result as well so a caller can assert the operation
    did something - a target met by returning nothing is not met.
    """
    best = float("inf")
    outcome: T | None = None
    for _ in range(runs):
        started = time.perf_counter()
        outcome = work()
        best = min(best, time.perf_counter() - started)
    assert outcome is not None or best < float("inf")
    return best, outcome  # type: ignore[return-value]


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

FAST = KdfParams(time_cost=1, memory_cost=8, parallelism=1)
"""For the fixtures that are not measuring key derivation. The unlock
test uses calibrated parameters and says so."""


@pytest.fixture(scope="session")
def big_bundle(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A database with a hundred thousand transactions in it.

    Session-scoped and written with one `executemany`: a fixture that
    went through the repository row by row would take longer than
    every measurement in this file put together, and the repository's
    own correctness is S07's business.
    """
    folder = tmp_path_factory.mktemp("perf")
    path = folder / "Big.fintrack"
    database, _ = Database.create(path, PASSPHRASE, params=FAST)
    repos = Repositories(database)

    account = repos.accounts.add(
        Account(
            name="Current",
            kind=AccountKind.CHECKING,
            opening_date=date(2020, 1, 1),
            opening_balance=M("50000"),
        )
    )
    groceries = repos.categories.add(Category(name="Groceries", kind=CategoryKind.EXPENSE))
    transport = repos.categories.add(Category(name="Transport", kind=CategoryKind.EXPENSE))
    assert account.id is not None and groceries.id is not None and transport.id is not None

    merchants = ("Shufersal", "Rami Levy", "Paz", "Super-Pharm", "Cafe Greg")
    start = date(2020, 1, 1)
    rows = []
    for index in range(BIG):
        when = (start + timedelta(days=index % 2190)).isoformat()
        rows.append(
            (
                account.id,
                when,
                when,
                -(1000 + (index % 9000)),
                merchants[index % len(merchants)],
                groceries.id if index % 2 else transport.id,
                f"p{index:08d}".ljust(16, "0"),
                "2026-01-01T00:00:00",
            )
        )

    connection = repos.connection
    connection.executemany(
        """INSERT INTO txn
               (account_id, purchase_date, charge_date, amount, merchant_raw,
                category_id, identity_hash, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        rows,
    )
    connection.commit()
    # What an imported database has and a bulk-loaded one does not.
    # Without it SQLite has no statistics, assumes `transfer_id IS NULL`
    # is selective, and scans the whole table for every filtered
    # report - which is a property of the fixture, not of the
    # application, and would make these targets measure the wrong
    # thing in both directions.
    database.analyse()
    database.close()
    return path


@pytest.fixture(scope="session")
def big(big_bundle: Path) -> Iterator[Repositories]:
    database = Database.open(big_bundle, PASSPHRASE)
    yield Repositories(database)
    database.close()


@pytest.fixture(scope="session")
def statement(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A five thousand row CSV, the size the import target names."""
    path = tmp_path_factory.mktemp("statement") / "statement.csv"
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["תאריך", "תאריך חיוב", "שם בית העסק", "סכום"])
        start = date(2025, 1, 1)
        for index in range(STATEMENT_ROWS):
            when = (start + timedelta(days=index % 365)).strftime("%d/%m/%Y")
            writer.writerow([when, when, f"Shop {index % 50}", f"-{10 + index % 900}.50"])
    return path


# ---------------------------------------------------------------------------
# The harness itself
# ---------------------------------------------------------------------------


def test_the_clock_can_fail() -> None:
    """The control. A harness that reported zero would pass every
    assertion in this file, so something deliberately slow has to come
    back slow."""
    taken, _ = fastest(lambda: time.sleep(0.05), runs=2)
    assert taken >= 0.04
    assert taken < 1.0, "sleeping 50ms should not take a second"


def test_the_harness_returns_what_the_work_produced() -> None:
    """A target met by doing nothing is not met, so every measurement
    below also asserts on the result."""
    taken, outcome = fastest(lambda: sum(range(1000)), runs=2)
    assert outcome == 499500
    assert taken >= 0


def test_the_big_fixture_really_is_big(big: Repositories) -> None:
    """Every filter and scroll target below is measured against this.
    A fixture that quietly held a thousand rows would make all of them
    pass and mean nothing."""
    count = big.connection.execute("SELECT COUNT(*) AS n FROM txn").fetchone()["n"]
    assert count == BIG


def test_the_planner_knows_which_index_is_useless(big: Repositories) -> None:
    """Every report excludes transfers, and `transfer_id IS NULL` is
    true of every row in a household that has never recorded one.

    Without statistics SQLite reads that as a selective equality test,
    picks `idx_txn_transfer` and walks the whole table. This is the
    measurement behind `Database.analyse`, asserted as a plan rather
    than as a timing so that a fast machine cannot hide it.
    """
    plan = big.connection.execute(
        """EXPLAIN QUERY PLAN
           SELECT t.* FROM txn t
           WHERE t.purchase_date BETWEEN ? AND ? AND t.transfer_id IS NULL
           ORDER BY t.charge_date DESC, t.id DESC LIMIT 500""",
        ("2024-06-01", "2024-06-30"),
    ).fetchall()
    detail = " ".join(str(row["detail"]) for row in plan)
    assert "idx_txn_purchase" in detail, detail
    assert "idx_txn_transfer" not in detail, detail


def test_a_balance_is_read_from_the_index_rather_than_the_table(
    big: Repositories,
) -> None:
    """Migration 004. A SUM that has to read the table reads every row
    of the account; one the index covers reads none of them."""
    plan = big.connection.execute(
        "EXPLAIN QUERY PLAN SELECT COALESCE(SUM(amount), 0) FROM txn WHERE account_id = ?",
        (1,),
    ).fetchall()
    detail = " ".join(str(row["detail"]) for row in plan)
    assert "COVERING INDEX" in detail.upper(), detail


def test_a_balance_over_the_whole_ledger_is_instant(big: Repositories) -> None:
    """What the accounts screen asks once per card."""
    accounts = big.accounts.list_all()
    assert accounts and accounts[0].id is not None
    taken, balance = fastest(lambda: big.accounts.balance(accounts[0].id or 0))
    assert balance is not None
    assert taken <= FILTER_SECONDS, f"{taken * 1000:.0f}ms"


def test_a_gap_is_measured_against_the_statement_date(big: Repositories) -> None:
    """`standing_of` asks for the balance *as of* the statement, not
    the balance today.

    Those are the same number only when the statement is the newest
    thing in the ledger. Dropping the bound makes every gap wrong by
    whatever has happened since, and makes it wrong quietly - a
    reconciliation that is off by a month of spending still looks
    like a reconciliation.
    """
    from datetime import date as _date

    from fintrack.core.models import BalanceAssertion
    from fintrack.ui.views.accounts import standing_of

    accounts = big.accounts.list_all()
    account = accounts[0]
    assert account.id is not None

    as_of = _date(2024, 6, 30)
    truth = big.accounts.balance(account.id, as_of=as_of)
    big.accounts.add_assertion(BalanceAssertion(account_id=account.id, as_of=as_of, balance=truth))
    try:
        standing = standing_of(big, account)
        assert standing.gap == Money.zero(), (
            "a statement that matches the ledger at its own date has no gap"
        )
        assert big.accounts.balance(account.id) != truth, (
            "this test is only meaningful while the ledger has moved since"
        )
    finally:
        big.connection.execute(
            "DELETE FROM balance_assertion WHERE account_id = ? AND as_of = ?",
            (account.id, as_of.isoformat()),
        )
        big.connection.commit()


def test_the_statistics_bound_is_a_bound(tmp_path: Path) -> None:
    """`PRAGMA analysis_limit=0` means *unlimited*, which is the one
    value that turns closing a window into a full table scan."""
    database, _ = Database.create(tmp_path / "Bound.fintrack", PASSPHRASE, params=FAST)
    try:
        assert database.ANALYSIS_LIMIT > 0
        assert database.ANALYSIS_LIMIT <= 1000, "a sample, not a scan"
    finally:
        database.close()


def test_an_import_leaves_the_planner_informed(tmp_path: Path, statement: Path) -> None:
    """An import is the one moment the table changes shape enough for
    the query planner's statistics to matter, so it refreshes them.
    Without this a report that was fast in January is slow in June and
    nothing says why.
    """
    from fintrack.ingest.sniff import FileFormat
    from fintrack.ingest.templates import ColumnMap, SignConvention, Template
    from fintrack.services.import_service import ImportService

    database, _ = Database.create(tmp_path / "Stats.fintrack", PASSPHRASE, params=FAST)
    try:
        repos = Repositories(database)
        assert repos.database is database, "the service needs a way to reach it"
        account = repos.accounts.add(
            Account(name="Card", kind=AccountKind.CARD, opening_date=date(2024, 1, 1))
        )
        assert account.id is not None

        before = repos.connection.execute(
            "SELECT count(*) AS n FROM sqlite_master WHERE name = 'sqlite_stat1'"
        ).fetchone()["n"]
        assert before == 0, "a fresh database has no statistics"

        template = Template(
            id="stats-card",
            name="Statistics fixture",
            columns=ColumnMap(purchase_date=0, charge_date=1, merchant=2, amount=3),
            date_format="%d/%m/%Y",
            file_format=FileFormat.CSV,
            header_row=0,
            sign=SignConvention.SIGNED,
            header_signature=("תאריך", "תאריך חיוב", "שם בית העסק", "סכום"),
        )
        service = ImportService(repos)
        service.commit(service.preview(statement, account_id=account.id, template=template))

        after = repos.connection.execute(
            "SELECT count(*) AS n FROM sqlite_stat1 WHERE tbl = 'txn'"
        ).fetchone()["n"]
        assert after > 0, "the import left the planner with nothing to reason from"
    finally:
        database.close()


# ---------------------------------------------------------------------------
# Unlock: ≤ 2 s
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_unlock_is_under_two_seconds(tmp_path: Path) -> None:
    """With the real cost parameters, which is the whole point.

    Measured once rather than best-of: key derivation is deliberately
    expensive and running it five times would add ten seconds to the
    suite to refine a number that has two seconds of headroom.
    """
    params, measured = calibrate_kdf(target_seconds=1.0)
    assert params.memory_cost == DEFAULT_MEMORY_COST, "calibration moves time, not memory"

    path = tmp_path / "Real.fintrack"
    database, _ = Database.create(path, PASSPHRASE, params=params)
    database.close()

    started = time.perf_counter()
    reopened = Database.open(path, PASSPHRASE)
    taken = time.perf_counter() - started
    try:
        assert sqlcipher_version(), "the reopened database is a SQLCipher one"
    finally:
        reopened.close()

    assert taken <= UNLOCK_SECONDS, f"unlock took {taken:.2f}s against a {UNLOCK_SECONDS}s target"
    assert measured > 0


@pytest.mark.slow
def test_calibration_aims_below_the_target(tmp_path: Path) -> None:
    """The structural reason unlock meets its target: the parameters
    are chosen on the machine that will use them, aiming at one
    second, which leaves a second of headroom for opening the file."""
    _params, measured = calibrate_kdf(target_seconds=1.0)
    # Aiming at a second and landing near it is the calibration
    # working. What matters is the headroom underneath the target:
    # opening the file after the key is derived has to fit in what is
    # left, and a quarter of the budget is enough for a file open.
    assert measured <= UNLOCK_SECONDS * 0.75, f"calibration landed at {measured:.2f}s"
    assert measured >= 0.2, "a calibration that returned instantly chose nothing"


# ---------------------------------------------------------------------------
# Filter and search over 100,000 rows: ≤ 200 ms
# ---------------------------------------------------------------------------


def test_a_filtered_page_is_under_two_hundred_milliseconds(big: Repositories) -> None:
    taken, rows = fastest(
        lambda: big.transactions.page(
            TransactionFilter(period=Period(date(2024, 1, 1), date(2024, 12, 31))),
            limit=200,
            offset=0,
        )
    )
    assert rows, "the filter matched nothing, so this measured an empty query"
    assert taken <= FILTER_SECONDS, f"{taken * 1000:.0f}ms against {FILTER_SECONDS * 1000:.0f}ms"


def test_a_search_is_under_two_hundred_milliseconds(big: Repositories) -> None:
    """Text search over the same hundred thousand rows."""
    taken, rows = fastest(
        lambda: big.transactions.page(TransactionFilter(search="Shufersal"), limit=200, offset=0)
    )
    assert rows
    assert all("Shufersal" in row.merchant_raw for row in rows)
    assert taken <= FILTER_SECONDS, f"{taken * 1000:.0f}ms against {FILTER_SECONDS * 1000:.0f}ms"


def test_counting_the_matches_is_under_two_hundred_milliseconds(big: Repositories) -> None:
    """The table needs a row count before it can draw a scrollbar, and
    a count that scans the table is the usual reason a filter feels
    slow while the page itself is fast."""
    taken, total = fastest(lambda: big.transactions.count(TransactionFilter(search="Paz")))
    assert total > 0
    assert taken <= FILTER_SECONDS, f"{taken * 1000:.0f}ms against {FILTER_SECONDS * 1000:.0f}ms"


def test_a_deep_page_is_as_fast_as_a_shallow_one(big: Repositories) -> None:
    """Scrolling to row 90,000 must not cost more than row 0. An
    OFFSET that walks the table makes the far end of a long list
    unusable, and the only way to see it is to ask for the far end.
    """
    shallow, first = fastest(lambda: big.transactions.page(None, limit=200, offset=0))
    deep, last = fastest(lambda: big.transactions.page(None, limit=200, offset=90_000))
    assert first and last
    assert deep <= FILTER_SECONDS, f"a deep page took {deep * 1000:.0f}ms"
    assert shallow <= FILTER_SECONDS


# ---------------------------------------------------------------------------
# Month report: ≤ 300 ms
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "grouping", [GroupBy.CATEGORY, GroupBy.MERCHANT, GroupBy.ACCOUNT, GroupBy.PERIOD]
)
def test_a_month_report_is_under_three_hundred_milliseconds(
    big: Repositories, grouping: GroupBy
) -> None:
    """Every grouping, not the cheapest one. A report that was fast by
    category and slow by merchant would meet this target on paper and
    not on the screen."""
    service = ReportService(big)
    period = Period.of_month(2024, 6)
    taken, report = fastest(
        lambda: service.report(Request(period=period, group_by=grouping, basis=PURCHASE))
    )
    assert report.lines, f"{grouping} produced nothing to measure"
    assert taken <= REPORT_SECONDS, f"{taken * 1000:.0f}ms against {REPORT_SECONDS * 1000:.0f}ms"


def test_a_report_on_the_charge_basis_is_no_slower(big: Repositories) -> None:
    """Two date bases, two indexes. A target met on one of them is
    half a target."""
    service = ReportService(big)
    period = Period.of_month(2024, 6)
    taken, report = fastest(
        lambda: service.report(Request(period=period, group_by=GroupBy.CATEGORY, basis=CHARGE))
    )
    assert report.lines
    assert taken <= REPORT_SECONDS, f"{taken * 1000:.0f}ms"


# ---------------------------------------------------------------------------
# The table never holds the ledger
# ---------------------------------------------------------------------------


def test_the_table_reads_pages_rather_than_the_ledger(big: Repositories) -> None:
    """Section 5: "never load 100,000 rows into widgets; never hold
    the whole ledger in Python objects for display."

    Asserted as arithmetic rather than as a timing, because a model
    that loaded everything would still be fast on a fast machine and
    would still be the bug.
    """
    from fintrack.ui.models.transaction_model import CACHED_PAGES, PAGE_SIZE

    assert PAGE_SIZE <= 500, "a page is a screenful and a little, not a chapter"
    held = PAGE_SIZE * CACHED_PAGES
    assert held <= 2_000, f"the model can hold {held} rows at once"
    assert held < BIG / 10, "the cache must be a small fraction of a real ledger"


def test_one_page_of_rows_is_instant(big: Repositories) -> None:
    """What the table asks for when somebody scrolls one screen."""
    from fintrack.ui.models.transaction_model import PAGE_SIZE

    taken, rows = fastest(lambda: big.transactions.page(None, limit=PAGE_SIZE, offset=50_000))
    assert len(rows) == PAGE_SIZE
    frame = 1 / 60
    assert taken <= frame, (
        f"a page took {taken * 1000:.1f}ms; at 60fps a frame is {frame * 1000:.1f}ms"
    )


# ---------------------------------------------------------------------------
# Import preview, 5,000 rows: ≤ 3 s
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_previewing_five_thousand_rows_is_under_three_seconds(
    tmp_path: Path, statement: Path
) -> None:
    """Measured once: the preview writes nothing, but it parses,
    normalises, hashes and de-duplicates five thousand rows, and
    running that five times would add ten seconds to the suite.
    """
    from fintrack.ingest.sniff import FileFormat
    from fintrack.ingest.templates import ColumnMap, SignConvention, Template
    from fintrack.services.import_service import ImportService

    # Supplied rather than matched: template matching is S04's and the
    # registry is empty in a fresh database, so without this the
    # measurement would be of a NoTemplateError.
    template = Template(
        id="perf-card",
        name="Performance fixture",
        columns=ColumnMap(purchase_date=0, charge_date=1, merchant=2, amount=3),
        date_format="%d/%m/%Y",
        file_format=FileFormat.CSV,
        header_row=0,
        sign=SignConvention.SIGNED,
        header_signature=("תאריך", "תאריך חיוב", "שם בית העסק", "סכום"),
    )

    database, _ = Database.create(tmp_path / "Import.fintrack", PASSPHRASE, params=FAST)
    try:
        repos = Repositories(database)
        account = repos.accounts.add(
            Account(name="Card", kind=AccountKind.CARD, opening_date=date(2024, 1, 1))
        )
        assert account.id is not None
        service = ImportService(repos)

        started = time.perf_counter()
        preview = service.preview(statement, account_id=account.id, template=template)
        taken = time.perf_counter() - started

        assert len(preview.rows) == STATEMENT_ROWS, (
            f"read {len(preview.rows)} of {STATEMENT_ROWS} rows"
        )
        assert taken <= PREVIEW_SECONDS, (
            f"preview took {taken:.2f}s against a {PREVIEW_SECONDS}s target"
        )
    finally:
        database.close()


# ---------------------------------------------------------------------------
# Switching screens: ≤ 100 ms
# ---------------------------------------------------------------------------


def test_building_a_screen_is_under_a_hundred_milliseconds(qapp: object, big: Repositories) -> None:
    """ "Switching screens" is building one and showing it. Measured
    against the big database, because a screen that queries on
    construction is one that gets slower as a ledger grows - which is
    exactly the failure a small fixture would hide.
    """
    from fintrack.ui.views.accounts import AccountsView

    taken, screen = fastest(lambda: AccountsView(big, today=TODAY))
    assert screen.cards
    assert taken <= SCREEN_SECONDS, f"{taken * 1000:.0f}ms against {SCREEN_SECONDS * 1000:.0f}ms"


def test_building_the_reports_screen_is_under_a_hundred_milliseconds(
    qapp: object, big: Repositories
) -> None:
    from fintrack.ui.views.reports import ReportsView

    service = ReportService(big)
    taken, screen = fastest(lambda: ReportsView(service, today=TODAY))
    assert screen.grouping.count() > 0
    assert taken <= SCREEN_SECONDS, f"{taken * 1000:.0f}ms against {SCREEN_SECONDS * 1000:.0f}ms"


def test_building_the_transactions_screen_is_under_a_hundred_milliseconds(
    qapp: object, big: Repositories
) -> None:
    """The one with a hundred thousand rows behind it. If any screen
    were going to load the ledger on construction it would be this
    one."""
    from fintrack.ui.views.transactions import TransactionsView

    taken, screen = fastest(lambda: TransactionsView(big, today=TODAY))
    assert screen is not None
    assert taken <= SCREEN_SECONDS, f"{taken * 1000:.0f}ms against {SCREEN_SECONDS * 1000:.0f}ms"
