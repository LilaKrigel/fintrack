"""Tests for the Reports and Net worth screens (work package S48).

The build plan asks for three: report correctness per type, an export
round-trip, and empty-period handling.

**"Every report total equals its drill-down" is tested as one property
over all six groupings.** The screen asks S34 for a report, and the
test asks the same database the same question by a different route -
summing the rows the table shows - and insists the two agree. A
grouping added later is covered by it without anybody remembering.

**The export is the table, and that is asserted as an identity.**
`ReportView.rows()` is what the export signal carries and what the
table model holds, so the test reads both and compares them cell by
cell rather than comparing two renderings that could drift.

**An empty period is a screen, not a blank.** The chart, the table and
the rows all go quiet together and the empty state appears, and the
test checks all four, because an empty state that appears *beside* a
drawn chart is the same bug as one that never appears.

The offscreen platform draws nothing, so everything is asked as a
number: the table model returns its cells, the rows return their
drills, and the balance sheet returns its sides.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QVBoxLayout

from fintrack.core.dates import Period
from fintrack.core.installments import Charge, Plan, infer_plan
from fintrack.core.models import (
    Account,
    AccountKind,
    Category,
    CategoryKind,
    Transaction,
)
from fintrack.core.money import Money
from fintrack.core.networth import INSTALLMENTS
from fintrack.core.reports import CHARGE, PURCHASE, GroupBy, build
from fintrack.services.report_service import ReportService, Request
from fintrack.storage.crypto import KdfParams
from fintrack.storage.db import Database
from fintrack.storage.repositories import Repositories
from fintrack.ui.theme import ThemeManager
from fintrack.ui.views.networth import (
    ALL_ROWS,
    HISTORY_MONTHS,
    NetWorthError,
    NetWorthView,
    PlainRow,
    SheetRow,
    drill_for,
    history_data,
)
from fintrack.ui.views.overview import Drillable
from fintrack.ui.views.reports import (
    HEADERS,
    OVERLAP_WARNING,
    ReportRow,
    ReportsView,
    Row,
    View,
    chart_data,
    rows_of,
    totals_match,
)

FAST = KdfParams(time_cost=1, memory_cost=8, parallelism=1)
TODAY = date(2026, 3, 15)
MARCH = Period.of_month(2026, 3)
M = Money.parse


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def ui(qapp: QApplication) -> Iterator[QApplication]:
    """The same fixture S47 uses: a themed application, put back as it
    was afterwards so one screen's theme does not leak into the next."""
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
def repos(tmp_path: Path) -> Iterator[Repositories]:
    database, _ = Database.create(tmp_path / "B.fintrack", "pass", params=FAST)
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
        Account(name="Visa", kind=AccountKind.CARD, opening_date=date(2025, 1, 1))
    )


@pytest.fixture
def food(repos: Repositories) -> Category:
    return repos.categories.add(Category(name="Groceries", kind=CategoryKind.EXPENSE))


@pytest.fixture
def travel(repos: Repositories) -> Category:
    return repos.categories.add(Category(name="Transport", kind=CategoryKind.EXPENSE))


_COUNTER = {"n": 0}

_BANK = Account(name="Current", kind=AccountKind.CHECKING, opening_date=date(2025, 1, 1), id=1)
"""A stand-in for tests that build rows without a database."""


def a_row(
    account: Account,
    *,
    day: int = 2,
    month: int = 3,
    amount: str = "-100",
    merchant: str = "Shop",
    category: Category | None = None,
    charge_day: int | None = None,
    charge_month: int | None = None,
    tags: tuple[str, ...] = (),
) -> Transaction:
    _COUNTER["n"] += 1
    assert account.id is not None
    when = date(2026, month, day)
    charged = date(2026, charge_month or month, charge_day or day)
    return Transaction(
        account_id=account.id,
        purchase_date=when,
        charge_date=charged,
        amount=M(amount),
        merchant_raw=merchant,
        identity_hash=f"b{_COUNTER['n']}".ljust(16, "0"),
        category_id=None if category is None else category.id,
        tags=frozenset(tags),
    )


@pytest.fixture
def ledger(
    repos: Repositories, bank: Account, card: Account, food: Category, travel: Category
) -> None:
    """A March with two categories, two merchants, two accounts, a
    tagged row and one card purchase charged in April."""
    rows = [
        a_row(bank, day=2, amount="-820.40", merchant="Shufersal", category=food),
        a_row(bank, day=4, amount="-120.00", merchant="Rav Kav", category=travel),
        a_row(bank, day=5, amount="9500.00", merchant="Salary"),
        a_row(bank, day=9, amount="-4800.00", merchant="Rent"),
        a_row(card, day=20, month=2, amount="-640.00", merchant="Petrol"),
        a_row(
            card,
            day=20,
            amount="-240.00",
            merchant="Cafe",
            category=food,
            charge_day=10,
            charge_month=4,
            tags=("work", "trip"),
        ),
    ]
    for row in rows:
        repos.transactions.add(row)


@pytest.fixture
def service(repos: Repositories) -> ReportService:
    return ReportService(repos)


@pytest.fixture
def screen(ui: QApplication, service: ReportService, ledger: None) -> ReportsView:
    view = ReportsView(service, today=TODAY)
    view.dates.set_custom(MARCH.start, MARCH.end)
    return view


# ---------------------------------------------------------------------------
# Report correctness, every type
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("how", list(GroupBy))
def test_every_total_equals_the_rows_behind_it(
    ui: QApplication, service: ReportService, ledger: None, how: GroupBy
) -> None:
    """The acceptance criterion, over all six groupings at once."""
    view = ReportsView(service, today=TODAY)
    view.dates.set_custom(MARCH.start, MARCH.end)
    view.grouping.setCurrentIndex(_index_of(view, how))

    report = view.report
    assert report is not None
    assert totals_match(report)

    from_rows = sum((row.amount for row in rows_of(report)), Money.zero())
    assert report.total == from_rows


@pytest.mark.parametrize("how", list(GroupBy))
def test_the_table_and_the_rows_are_the_same_list(
    ui: QApplication, service: ReportService, ledger: None, how: GroupBy
) -> None:
    """One report drawn twice, not two queries drawn once each."""
    view = ReportsView(service, today=TODAY)
    view.grouping.setCurrentIndex(_index_of(view, how))
    view.dates.set_custom(MARCH.start, MARCH.end)

    model = view.table.source_model()
    assert model is not None
    assert model.rowCount() == len(view.rows_shown)
    for position, row in enumerate(view.rows_shown):
        assert model.index(position, 0).data() == row.line.label


def _index_of(view: ReportsView, how: GroupBy) -> int:
    """Found by equality, not identity.

    Qt flattens a `StrEnum` through `QVariant`, so `itemData` hands
    back a plain string - the same trap the view itself has to work
    around in `request`."""
    for index in range(view.grouping.count()):
        if view.grouping.itemData(index) == how:
            return index
    raise AssertionError(f"no grouping for {how}")


def test_a_category_report(screen: ReportsView) -> None:
    report = screen.report
    assert report is not None
    labels = {line.label: line.amount for line in report.lines}

    # By purchase date, which is the default: the cafe was bought on
    # 20 March even though the card is debited in April.
    assert labels["Groceries"] == M("-820.40") + M("-240")
    assert labels["Transport"] == M("-120")
    assert labels["Uncategorised"] == M("9500") + M("-4800")


def test_the_total_on_screen_is_the_report_total(screen: ReportsView) -> None:
    report = screen.report
    assert report is not None
    assert screen.total.amount() == report.total


def test_changing_the_grouping_replaces_the_rows(screen: ReportsView) -> None:
    """An old report left on screen beside a new title is worse than a
    blank one: it looks like an answer."""
    before = [row.line.label for row in screen.rows_shown]
    screen.grouping.setCurrentIndex(_index_of(screen, GroupBy.MERCHANT))
    after = [row.line.label for row in screen.rows_shown]

    assert before != after
    assert after == [line.label for line in screen.report.lines]
    assert "Groceries" not in after

    # The widgets have to go too, not just the list that tracks them:
    # an old row left in the layout beside a new title is an answer to
    # a question nobody asked.
    assert _rows_in_layout(screen) == len(after)


def _rows_in_layout(view: ReportsView) -> int:
    found = 0
    for index in range(view.rows_layout.count()):
        item = view.rows_layout.itemAt(index)
        if item is not None and isinstance(item.widget(), ReportRow):
            found += 1
    return found


def test_a_merchant_report(screen: ReportsView) -> None:
    screen.grouping.setCurrentIndex(_index_of(screen, GroupBy.MERCHANT))
    report = screen.report
    assert report is not None
    assert {line.label for line in report.lines} == {
        "Shufersal",
        "Rav Kav",
        "Salary",
        "Rent",
        "Cafe",
    }


def test_a_tag_report_from_the_database_sees_no_tags_yet(
    ui: QApplication, service: ReportService, ledger: None
) -> None:
    """Stated rather than hidden. `TransactionRepository.page` does not
    load tags - it says so, and loading them would be a query per row -
    so a tag report over service-fetched rows is all `untagged`. The
    screen is right; the pipeline below it is not finished, and the gap
    is recorded against S07 in the build log."""
    view = ReportsView(service, today=TODAY)
    view.grouping.setCurrentIndex(_index_of(view, GroupBy.TAG))
    view.dates.set_custom(date(2026, 3, 1), date(2026, 4, 30))

    report = view.report
    assert report is not None
    assert {line.label for line in report.lines} == {"untagged"}


def test_a_report_whose_lines_overlap_hides_its_total(
    ui: QApplication,
    service: ReportService,
    ledger: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A row carrying two tags is counted under each, so the total is
    hidden and the reason is printed instead of a wrong number.

    The report is handed to the view directly, because what is under
    test is the screen's reaction to an overlapping report and not the
    database's ability to produce one."""
    tagged = [
        a_row(_BANK, day=2, amount="-400", merchant="Castro", tags=("work", "trip")),
    ]
    overlapping = build(tagged, GroupBy.TAG)
    assert not overlapping.is_exclusive

    monkeypatch.setattr(service, "report", lambda _request: overlapping)
    view = ReportsView(service, today=TODAY)

    assert view.warning.isVisibleTo(view)
    assert not view.total.isVisibleTo(view)
    assert view.warning.text() == OVERLAP_WARNING


def test_a_category_report_shows_its_total(screen: ReportsView) -> None:
    assert screen.total.isVisibleTo(screen)
    assert not screen.warning.isVisibleTo(screen)


def test_the_date_basis_changes_the_answer(screen: ReportsView) -> None:
    """The cafe is bought in March and charged in April."""
    screen.basis.setCurrentIndex(_basis_index(screen, PURCHASE))
    bought = screen.report
    screen.basis.setCurrentIndex(_basis_index(screen, CHARGE))
    charged = screen.report

    assert bought is not None
    assert charged is not None
    assert bought.total - charged.total == M("-240")


def _basis_index(view: ReportsView, basis: str) -> int:
    for index in range(view.basis.count()):
        if view.basis.itemData(index) == basis:
            return index
    raise AssertionError(f"no basis for {basis}")


def test_changing_the_period_asks_again(screen: ReportsView) -> None:
    before = screen.report
    screen.dates.set_custom(date(2026, 1, 1), date(2026, 1, 31))
    after = screen.report

    assert before is not None
    assert after is not None
    assert before.total != after.total
    assert after.is_empty


def test_the_request_carries_the_whole_question(screen: ReportsView) -> None:
    asked = screen.request
    assert isinstance(asked, Request)
    assert asked.period is not None
    assert (asked.period.start, asked.period.end) == (MARCH.start, MARCH.end)
    assert asked.group_by is GroupBy.CATEGORY
    assert asked.basis == PURCHASE


# ---------------------------------------------------------------------------
# Drilling through
# ---------------------------------------------------------------------------


def test_a_category_line_drills_to_its_rows(screen: ReportsView) -> None:
    seen: list[object] = []
    screen.drill_through.connect(seen.append)

    row = next(item for item in screen.rows_shown if item.line.label == "Groceries")
    row.activate()

    assert len(seen) == 1
    found = seen[0]
    assert getattr(found, "category_ids", None) is not None


def test_a_line_with_no_precise_filter_does_not_pretend(
    ui: QApplication, service: ReportService, ledger: None
) -> None:
    """A merchant line keys on text, and the filter takes ids. Offering
    one anyway would open a list that is not what the figure counted."""
    view = ReportsView(service, today=TODAY)
    view.grouping.setCurrentIndex(_index_of(view, GroupBy.MERCHANT))
    view.dates.set_custom(MARCH.start, MARCH.end)

    seen: list[object] = []
    view.drill_through.connect(seen.append)
    view.rows_shown[0].activate()

    assert seen == []
    drill = view.rows_shown[0].drill
    assert drill is not None
    assert not drill.is_drillable
    assert not drill.sums_its_rows


def test_every_row_is_reachable_by_keyboard(screen: ReportsView) -> None:
    assert screen.rows_shown
    for row in screen.rows_shown:
        assert row.focusPolicy().name == "StrongFocus"
        assert row.accessibleName()


def test_a_row_shows_what_it_counted(screen: ReportsView) -> None:
    row = next(item for item in screen.rows_shown if item.line.label == "Groceries")
    assert row.count.text() == "2", "the supermarket and the cafe"
    assert row.amount.amount() == M("-820.40") + M("-240")


# ---------------------------------------------------------------------------
# The chart and the table
# ---------------------------------------------------------------------------


def test_the_chart_draws_the_same_lines(screen: ReportsView) -> None:
    report = screen.report
    assert report is not None
    data = chart_data(report)

    assert data.labels == tuple(line.label for line in report.lines)
    assert data.series[0].values == tuple(abs(line.amount) for line in report.lines)


def test_a_long_report_is_folded_for_the_chart() -> None:
    """Forty merchants is a thicket, not a chart."""
    from fintrack.core.reports import Line, Report

    lines = tuple(
        Line(key=str(index), label=f"L{index}", amount=M(f"-{index + 1}")) for index in range(20)
    )
    data = chart_data(Report(GroupBy.CATEGORY, PURCHASE, lines), limit=5)

    assert len(data.labels) == 6
    assert data.labels[-1] == "Other"
    assert data.series[0].values[-1] == sum((abs(line.amount) for line in lines[5:]), Money.zero())


def test_the_two_views_are_the_same_report(screen: ReportsView) -> None:
    seen = [screen.current_view]
    screen.show_view(View.TABLE)
    seen.append(screen.current_view)
    screen.show_view(View.CHART)
    seen.append(screen.current_view)

    assert seen == [View.CHART, View.TABLE, View.CHART]
    assert screen.pages.currentIndex() == 0


def test_the_table_sorts_money_by_its_amount(screen: ReportsView) -> None:
    """Sorting the strings would put 1,000.00 between 100.00 and
    20.00, which is the commonest way a money table lies."""
    rows = rows_of(screen.report) if screen.report else []
    keys = [row.sort_keys()[1] for row in rows]
    assert keys == [row.amount.agorot for row in rows]


def test_a_row_reads_as_text_the_way_it_is_shown() -> None:
    row = Row("Groceries", M("-820.40"), 3)
    name, amount, count = row.as_text()
    assert name == "Groceries"
    assert "820.40" in amount
    assert count == "3"


# ---------------------------------------------------------------------------
# The export
# ---------------------------------------------------------------------------


def test_the_export_is_what_is_on_screen(screen: ReportsView) -> None:
    """Asserted as an identity: the signal carries the same list the
    table was built from, not a filter to be re-run."""
    seen: list[object] = []
    screen.export_requested.connect(seen.append)
    screen.export_button.click()

    assert len(seen) == 1
    exported = seen[0]
    assert exported == screen.rows()


def test_the_export_matches_the_table_cell_by_cell(screen: ReportsView) -> None:
    exported = screen.rows()
    model = screen.table.source_model()
    assert model is not None

    assert exported[0] == HEADERS
    assert len(exported) == model.rowCount() + 1
    for position, row in enumerate(exported[1:]):
        for column, cell in enumerate(row):
            assert model.index(position, column).data() == cell


def test_an_export_of_an_empty_report_is_its_headers(
    ui: QApplication, service: ReportService
) -> None:
    """One path, not two: an empty report exports its headers because
    it has no rows, and not because of a branch that checks for it."""
    view = ReportsView(service, today=TODAY)
    assert view.report.is_empty
    assert view.rows() == [HEADERS]


def test_the_export_follows_the_grouping(screen: ReportsView) -> None:
    before = screen.rows()
    screen.grouping.setCurrentIndex(_index_of(screen, GroupBy.MERCHANT))
    after = screen.rows()
    assert before != after
    assert after[0] == HEADERS


# ---------------------------------------------------------------------------
# An empty period
# ---------------------------------------------------------------------------


def test_an_empty_period_says_so(screen: ReportsView) -> None:
    screen.dates.set_custom(date(2020, 1, 1), date(2020, 1, 31))
    report = screen.report

    assert report is not None
    assert report.is_empty
    assert screen.empty.isVisibleTo(screen)
    assert not screen.pages.isVisibleTo(screen)
    assert screen.rows_shown == []
    assert screen.rows() == [HEADERS]


def test_a_full_period_hides_the_empty_state(screen: ReportsView) -> None:
    assert not screen.empty.isVisibleTo(screen)
    assert screen.pages.isVisibleTo(screen)


def test_a_report_that_does_not_add_up_says_so(ui: QApplication) -> None:
    """The control for `totals_match`, which would otherwise be
    satisfied by `return True`."""
    from dataclasses import replace

    honest = build([a_row(_BANK, day=2, amount="-100", merchant="Shop")], GroupBy.MERCHANT)
    first, *rest = honest.lines
    lying = replace(honest, lines=(replace(first, amount=first.amount + M("1")), *rest))

    assert totals_match(honest)
    assert not totals_match(lying)


def test_an_empty_chart_is_empty_rather_than_wrong() -> None:
    from fintrack.core.reports import Report

    data = chart_data(Report(GroupBy.CATEGORY, PURCHASE))
    assert data.is_empty


# ---------------------------------------------------------------------------
# Net worth
# ---------------------------------------------------------------------------


@pytest.fixture
def sheet_screen(ui: QApplication, repos: Repositories, ledger: None) -> NetWorthView:
    return NetWorthView(repos, today=TODAY)


def test_the_sheet_separates_what_you_own_from_what_you_owe(
    sheet_screen: NetWorthView,
) -> None:
    sheet = sheet_screen.sheet
    assert sheet is not None
    assert {item.name for item in sheet.side(liabilities=False)} == {"Current"}
    assert {item.name for item in sheet.side(liabilities=True)} == {"Visa"}


def test_the_headline_is_assets_less_liabilities(sheet_screen: NetWorthView) -> None:
    sheet = sheet_screen.sheet
    assert sheet is not None
    assert sheet_screen.headline.value() == sheet.net_worth
    assert sheet.net_worth == sheet.assets - sheet.liabilities


def test_the_two_totals_are_on_the_screen(sheet_screen: NetWorthView) -> None:
    sheet = sheet_screen.sheet
    assert sheet is not None
    assert sheet_screen.assets_total.amount() == sheet.assets
    assert sheet_screen.liabilities_total.amount() == sheet.liabilities


def test_a_card_stays_on_the_right_hand_side(
    ui: QApplication, repos: Repositories, bank: Account, card: Account
) -> None:
    """Even in credit. A sheet that reshuffles itself as balances cross
    zero is unreadable."""
    repos.transactions.add(a_row(card, day=2, amount="300", merchant="Refund"))
    view = NetWorthView(repos, today=TODAY)
    sheet = view.sheet
    assert sheet is not None

    owing = sheet.side(liabilities=True)
    assert [item.name for item in owing] == ["Visa"]
    assert owing[0].liability_value == M("-300")


def test_every_account_row_drills_to_its_own_account(sheet_screen: NetWorthView) -> None:
    seen: list[object] = []
    sheet_screen.drill_through.connect(seen.append)

    assert sheet_screen.rows_shown
    sheet_screen.rows_shown[0].activate()
    assert len(seen) == 1
    assert getattr(seen[0], "account_ids", None) is not None


def test_a_balance_drill_does_not_claim_to_sum_its_rows(bank: Account) -> None:
    """The opening balance is in the figure and not in the rows."""
    from fintrack.core.networth import Holding

    assert bank.id is not None
    drill = drill_for(Holding(bank.id, bank.name, bank.kind, M("5000")), TODAY)
    assert drill.is_drillable
    assert not drill.sums_its_rows


def test_a_balance_drill_opens_the_whole_history_of_one_account(
    bank: Account,
) -> None:
    """Not this month: a month of movements beside an opening balance
    is a list that does not come to the figure above it. And by charge
    date, because that is when the balance moved."""
    from fintrack.core.networth import Holding

    assert bank.id is not None
    drill = drill_for(Holding(bank.id, bank.name, bank.kind, M("5000")), TODAY)
    filters = drill.filters
    assert filters is not None

    assert filters.account_ids == (bank.id,)
    assert filters.date_basis == "charge"
    assert filters.period is not None
    assert filters.period.start.year < 2000
    assert filters.period.end == TODAY


def test_the_instalments_are_a_line_on_the_sheet(
    ui: QApplication, repos: Repositories, bank: Account, card: Account
) -> None:
    view = NetWorthView(repos, today=TODAY, plans=[_a_sofa(card)])
    sheet = view.sheet
    assert sheet is not None

    assert sheet.installments == M("1000")
    assert (INSTALLMENTS, M("-1000")) in sheet.lines
    assert len(_plain_rows(view)) == 1


def test_the_instalment_line_cannot_be_drilled(
    ui: QApplication, repos: Repositories, bank: Account, card: Account
) -> None:
    """It is not an account and has no rows of its own in the period."""
    view = NetWorthView(repos, today=TODAY, plans=[_a_sofa(card)])
    plain = _plain_rows(view)
    assert len(plain) == 1
    assert not isinstance(plain[0], SheetRow)
    assert not isinstance(plain[0], Drillable)


def test_a_payments_deal_in_the_ledger_reaches_the_sheet_on_its_own(
    ui: QApplication, repos: Repositories, bank: Account, card: Account
) -> None:
    """Nothing in the application ever passed `plans`, so a household
    paying for a sofa over four months saw no debt at all - the screen
    defaulted to an empty sequence and every test filled it in by hand.
    The charges are in the ledger; the sheet reads them."""
    for index in range(2):
        repos.transactions.add(
            a_row(
                card,
                day=10,
                month=2 + index,
                amount="-500.00",
                merchant=f"\u05e1\u05e4\u05d4 \u05ea\u05e9\u05dc\u05d5\u05dd {index + 1} \u05de\u05ea\u05d5\u05da 4",
            )
        )

    view = NetWorthView(repos, today=TODAY)
    sheet = view.sheet

    assert sheet is not None
    assert sheet.installments == M("1000")


def test_plans_passed_in_still_win(
    ui: QApplication, repos: Repositories, bank: Account, card: Account
) -> None:
    """A test that wants one sofa and nothing else says so, and the
    ledger is not consulted."""
    repos.transactions.add(
        a_row(
            card,
            day=10,
            month=2,
            amount="-99.00",
            merchant="\u05ea\u05e9\u05dc\u05d5\u05dd 1 \u05de\u05ea\u05d5\u05da 3",
        )
    )

    view = NetWorthView(repos, today=TODAY, plans=[_a_sofa(card)])
    sheet = view.sheet

    assert sheet is not None
    assert sheet.installments == M("1000")


def test_a_ledger_with_no_deals_owes_nothing(
    ui: QApplication, repos: Repositories, bank: Account, card: Account, ledger: None
) -> None:
    view = NetWorthView(repos, today=TODAY)
    sheet = view.sheet

    assert sheet is not None
    assert sheet.installments == M("0")


def _plain_rows(view: NetWorthView) -> list[PlainRow]:
    """The liability rows that are not accounts."""
    found: list[PlainRow] = []
    for index in range(view.liabilities_layout.count()):
        item = view.liabilities_layout.itemAt(index)
        widget = item.widget() if item is not None else None
        if isinstance(widget, PlainRow):
            found.append(widget)
    return found


def _a_sofa(card: Account) -> Plan:
    assert card.id is not None
    charges = [
        Charge(
            transaction_id=900 + index,
            account_id=card.id,
            merchant_key="FURNITURE",
            charge_date=date(2026, 2 + index, 10),
            purchase_date=date(2026, 2, 2),
            amount=M("-500"),
            number=index + 1,
            total=4,
        )
        for index in range(2)
    ]
    return infer_plan(charges)


def test_the_filter_behind_a_balance_takes_every_row() -> None:
    """A balance is what the account holds, and money moved in from
    savings is in it. Excluding transfers is right for spending and
    wrong here."""
    assert ALL_ROWS.include_transfers
    assert ALL_ROWS.period is None


def test_a_closed_account_is_still_on_the_sheet(
    ui: QApplication, repos: Repositories, bank: Account
) -> None:
    """A card cancelled in February is where February's money went."""
    repos.accounts.add(
        Account(
            name="Old card",
            kind=AccountKind.CARD,
            opening_date=date(2025, 1, 1),
            opening_balance=M("-300"),
            is_closed=True,
        )
    )
    view = NetWorthView(repos, today=TODAY)
    sheet = view.sheet
    assert sheet is not None
    assert "Old card" in {item.name for item in sheet.side(liabilities=True)}


def test_each_side_of_the_screen_holds_its_own_rows(
    sheet_screen: NetWorthView,
) -> None:
    """Assets on the left and liabilities on the right, in the layout
    and not only in the sheet."""
    assert [row.holding.name for row in _rows_in(sheet_screen.assets_layout)] == ["Current"]
    assert [row.holding.name for row in _rows_in(sheet_screen.liabilities_layout)] == ["Visa"]


def test_a_liability_row_shows_what_is_owed(sheet_screen: NetWorthView) -> None:
    """Positive, because the column is headed "what you owe" and a
    minus sign under that heading is a double negative."""
    owed = _rows_in(sheet_screen.liabilities_layout)[0]
    assert owed.holding.balance == M("-640")
    assert owed.amount.amount() == M("640")


def test_an_asset_row_shows_what_is_held(sheet_screen: NetWorthView) -> None:
    held = _rows_in(sheet_screen.assets_layout)[0]
    shown = held.amount.amount()
    assert shown == held.holding.balance
    assert shown is not None
    assert shown.is_positive


def test_a_plain_row_says_what_it_is(ui: QApplication) -> None:
    row = PlainRow(INSTALLMENTS, M("1000"))
    assert INSTALLMENTS in row.accessibleName()
    assert "1,000.00" in row.accessibleName()


def test_no_plans_means_no_instalment_row(sheet_screen: NetWorthView) -> None:
    sheet = sheet_screen.sheet
    assert sheet is not None
    assert sheet.installments == M("0")
    assert _plain_rows(sheet_screen) == []


def test_refreshing_replaces_the_rows_rather_than_adding_to_them(
    sheet_screen: NetWorthView,
) -> None:
    before = len(_rows_in(sheet_screen.assets_layout))
    sheet_screen.refresh()
    assert len(_rows_in(sheet_screen.assets_layout)) == before


def _rows_in(layout: QVBoxLayout) -> list[SheetRow]:
    found: list[SheetRow] = []
    for index in range(layout.count()):
        item = layout.itemAt(index)
        widget = item.widget() if item is not None else None
        if isinstance(widget, SheetRow):
            found.append(widget)
    return found


def test_the_history_runs_to_today(sheet_screen: NetWorthView) -> None:
    points = sheet_screen.points
    assert len(points) == HISTORY_MONTHS
    assert points[-1].when >= TODAY.replace(day=1)


def test_the_history_chart_draws_the_net_worth(sheet_screen: NetWorthView) -> None:
    """Not the assets. The card is owed on from February, so the two
    lines differ and plotting the wrong one shows."""
    data = history_data(sheet_screen.points)
    assert len(data.labels) == len(sheet_screen.points)
    assert data.series[0].values == tuple(point.net_worth for point in sheet_screen.points)
    assert any(point.net_worth != point.assets for point in sheet_screen.points), (
        "the two are not the same line in this fixture"
    )


def test_an_empty_history_draws_nothing() -> None:
    assert history_data([]).is_empty


def test_a_screen_with_no_accounts_says_so(ui: QApplication, repos: Repositories) -> None:
    view = NetWorthView(repos, today=TODAY)
    sheet = view.sheet
    assert sheet is not None
    assert sheet.holdings == ()
    assert view.empty.isVisibleTo(view)


def test_a_history_of_no_months_is_refused(ui: QApplication, repos: Repositories) -> None:
    with pytest.raises(NetWorthError, match="at least one month"):
        NetWorthView(repos, today=TODAY, months=0)


def test_the_sheet_can_be_asked_again(
    sheet_screen: NetWorthView, repos: Repositories, bank: Account
) -> None:
    before = sheet_screen.sheet
    assert before is not None
    repos.transactions.add(a_row(bank, day=14, amount="-1000", merchant="Vet"))
    sheet_screen.refresh()
    after = sheet_screen.sheet
    assert after is not None
    assert after.net_worth == before.net_worth - M("1000")
