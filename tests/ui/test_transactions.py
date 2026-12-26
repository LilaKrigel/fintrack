"""Tests for the transactions screen (work package S44).

The build plan asks for four: performance against a seeded hundred-thousand
row database, filter correctness, a bulk action and its undo, and keyboard
navigation. The first and third are the ones that needed thought.

**Performance is measured, and the model is proved to be windowed.** A timing
assertion alone would pass on a model that had loaded all hundred thousand
rows into memory before the clock started, so the tests also count the page
queries the model runs: opening the table touches one page, and scrolling to
the last row touches one more. The slow path is measured too and named, so
that the one query in this screen that is not fast is a recorded number
rather than a surprise.

**Undo is checked by reading the rows back, not by trusting a return value.**
A bulk categorise says it changed forty rows; the test asks the database what
those forty rows now hold, undoes, and asks again. Tag undo is checked the
same way, and separately for being session-scoped, because that limitation is
real and a test that did not know about it would pass either way.

Seeding a hundred thousand rows takes about fifty seconds, so the big
fixture is module-scoped and the tests that need it are marked `slow` and
`performance`.
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication

from fintrack.core.dates import Period
from fintrack.core.models import (
    Account,
    AccountKind,
    Category,
    CategoryKind,
    CategorySource,
    Split,
    Tag,
    Transaction,
)
from fintrack.core.money import Money
from fintrack.services.transactions import BulkAction, BulkError, TransactionService
from fintrack.storage.crypto import KdfParams
from fintrack.storage.db import Database
from fintrack.storage.repositories import Repositories, SortBy, TransactionFilter
from fintrack.ui.models.transaction_model import (
    CACHED_PAGES,
    ID_ROLE,
    SORTABLE,
    UNCATEGORISED,
    Column,
    TransactionModel,
    date_range_of,
    total_of,
)
from fintrack.ui.theme import ThemeManager
from fintrack.ui.views.transaction_detail import (
    BY_HAND,
    NO_IMPORT,
    NO_NOTE,
    NO_TAGS,
    TransactionDetail,
    decision_for,
    why_this_category,
)
from fintrack.ui.views.transactions import (
    KEY_CATEGORISE,
    KEY_SPLIT,
    KEY_TAG,
    NOTHING_HERE,
    NOTHING_YET,
    UNCATEGORISED_ONLY,
    InMemoryViews,
    SavedView,
    TransactionsView,
)
from fintrack.ui.widgets import Decision

FAST = KdfParams(time_cost=1, memory_cost=8, parallelism=1)
TODAY = date(2026, 3, 15)

PAGE_BUDGET_MS = 60.0
"""A page query was measured at 4-6 ms. The budget is an order of magnitude
above that, because this runs on CI machines of unknown mood and the thing
being caught is a model that loads the table, not a slow afternoon."""

FILTER_BUDGET_MS = 200.0
"""S44's target: filtering returns in under 200 ms."""


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def repos(tmp_path: Path) -> Iterator[Repositories]:
    database, _ = Database.create(tmp_path / "T.fintrack", "pass", params=FAST)
    yield Repositories(database)
    database.close()


@pytest.fixture
def account(repos: Repositories) -> Account:
    return repos.accounts.add(
        Account(
            name="Current",
            kind=AccountKind.CHECKING,
            institution="Test Bank",
            opening_date=date(2026, 1, 1),
        )
    )


@pytest.fixture
def card(repos: Repositories) -> Account:
    return repos.accounts.add(
        Account(
            name="Visa",
            kind=AccountKind.CARD,
            institution="Test Card",
            opening_date=date(2026, 1, 1),
            charge_day=10,
        )
    )


@pytest.fixture
def groceries(repos: Repositories) -> Category:
    return repos.categories.add(Category(name="Groceries", kind=CategoryKind.EXPENSE))


@pytest.fixture
def transport(repos: Repositories) -> Category:
    return repos.categories.add(Category(name="Transport", kind=CategoryKind.EXPENSE))


def a_transaction(
    account: Account,
    *,
    when: date = date(2026, 3, 1),
    amount: str = "-14.00",
    merchant: str = "Coffee",
    identity: str = "a",
    category_id: int | None = None,
    source: CategorySource | None = None,
    confidence: int | None = None,
    note: str | None = None,
) -> Transaction:
    assert account.id is not None
    return Transaction(
        account_id=account.id,
        purchase_date=when,
        charge_date=when,
        amount=Money.parse(amount),
        merchant_raw=merchant,
        identity_hash=identity.ljust(16, "0"),
        category_id=category_id,
        category_source=source,
        confidence=confidence,
        note=note,
        source_row=3,
    )


@pytest.fixture
def ledger(repos: Repositories, account: Account, card: Account, groceries: Category) -> list[int]:
    """A small, deliberately varied ledger."""
    rows = [
        a_transaction(
            account, when=date(2026, 3, 1), amount="-14.00", merchant="Coffee", identity="a"
        ),
        a_transaction(
            account,
            when=date(2026, 3, 2),
            amount="-212.40",
            merchant="Market",
            identity="b",
            category_id=groceries.id,
            source=CategorySource.RULE,
            confidence=95,
        ),
        a_transaction(
            account, when=date(2026, 3, 3), amount="9500.00", merchant="Salary", identity="c"
        ),
        a_transaction(card, when=date(2026, 2, 20), amount="-55.00", merchant="Taxi", identity="d"),
        a_transaction(
            card, when=date(2026, 1, 5), amount="-1200.00", merchant="Flights", identity="e"
        ),
    ]
    stored = [repos.transactions.add(row) for row in rows]
    return [row.id for row in stored if row.id is not None]


@pytest.fixture
def ui(qapp: QApplication) -> Iterator[QApplication]:
    sheet, palette, font = qapp.styleSheet(), qapp.palette(), qapp.font()
    direction = qapp.layoutDirection()
    ThemeManager(qapp)
    try:
        yield qapp
    finally:
        qapp.setStyleSheet(sheet)
        qapp.setPalette(palette)
        qapp.setFont(font)
        qapp.setLayoutDirection(direction)


@pytest.fixture
def view(ui: QApplication, repos: Repositories, ledger: list[int]) -> Iterator[TransactionsView]:
    screen = TransactionsView(repos, today=TODAY)
    screen._set_period(None)
    screen.apply_filters()
    try:
        yield screen
    finally:
        # Taken down before the database closes under it. The model copes
        # with that happening - it has to, because locking the session does
        # exactly this - but a widget left alive across fixture teardown
        # would make every later test share it.
        screen.hide()
        screen.setParent(None)
        screen.deleteLater()
        ui.processEvents()


def fastest(call: Any, repeats: int = 3) -> float:
    """Milliseconds of the quickest run, which is the one least disturbed
    by whatever else the machine was doing."""
    best = float("inf")
    for _ in range(repeats):
        started = time.perf_counter()
        call()
        best = min(best, (time.perf_counter() - started) * 1000)
    return best


# ---------------------------------------------------------------------------
# The model is a window, not a copy
# ---------------------------------------------------------------------------


def test_a_locked_database_is_an_empty_table_not_a_crash(
    ui: QApplication, tmp_path: Path, account: Account
) -> None:
    """`data` runs inside Qt's event loop, where an exception is printed and
    the paint abandoned. Locking the session closes the database under a
    painted table, so the model has to answer rather than raise."""
    database, _ = Database.create(tmp_path / "L.fintrack", "pass", params=FAST)
    repositories = Repositories(database)
    opened = repositories.accounts.add(
        Account(
            name="Current",
            kind=AccountKind.CHECKING,
            institution="Bank",
            opening_date=date(2026, 1, 1),
        )
    )
    repositories.transactions.add(a_transaction(opened, identity="locked"))
    model = TransactionModel(repositories)
    assert model.rowCount() == 1

    database.close()

    assert model.data(model.index(0, Column.MERCHANT)) is None
    model.refresh()
    assert model.rowCount() == 0


def test_the_model_counts_without_reading(repos: Repositories, ledger: list[int]) -> None:
    model = TransactionModel(repos)

    assert model.rowCount() == len(ledger)
    assert model.queries == 0, "counting must not fetch a page"


def test_asking_for_a_cell_fetches_one_page(repos: Repositories, ledger: list[int]) -> None:
    model = TransactionModel(repos, page_size=2)

    model.data(model.index(0, Column.MERCHANT))
    model.data(model.index(1, Column.MERCHANT))

    assert model.queries == 1


def test_a_page_already_held_is_not_fetched_again(repos: Repositories, ledger: list[int]) -> None:
    model = TransactionModel(repos, page_size=2)
    model.data(model.index(0, Column.MERCHANT))

    for _ in range(50):
        model.data(model.index(0, Column.MERCHANT))

    assert model.queries == 1


def test_the_cache_lets_go_of_old_pages(repos: Repositories, ledger: list[int]) -> None:
    """Otherwise the model's memory grows with the size of the ledger, which
    is the thing a windowed model exists to avoid."""
    model = TransactionModel(repos, page_size=1, cached_pages=2)

    for row in range(len(ledger)):
        model.data(model.index(row, Column.MERCHANT))

    assert model.pages_held == 2


def test_the_model_never_holds_more_than_its_window(repos: Repositories, ledger: list[int]) -> None:
    """The number this class exists to keep small.

    A model that asked for two hundred rows and was handed a hundred
    thousand would answer every other question in this file correctly, and
    would have stopped being a windowed model.
    """
    model = TransactionModel(repos, page_size=2, cached_pages=2)

    model.row_at(0)

    assert model.rows_held <= 2, "one page held more rows than a page"

    for position in range(len(ledger)):
        model.row_at(position)

    assert model.rows_held <= 2 * 2


def test_a_page_of_no_rows_is_refused(repos: Repositories) -> None:
    with pytest.raises(ValueError, match="never fill the screen"):
        TransactionModel(repos, page_size=0)


def test_a_cache_of_no_pages_is_refused(repos: Repositories) -> None:
    with pytest.raises(ValueError, match="not a cache"):
        TransactionModel(repos, cached_pages=0)


def test_the_model_offers_no_sort_key(repos: Repositories, ledger: list[int]) -> None:
    """A proxy that found one would sort by reading every row, which for a
    windowed model means fetching the whole table."""
    model = TransactionModel(repos)
    from fintrack.ui.widgets.table import SORT_KEY

    assert model.data(model.index(0, Column.AMOUNT), SORT_KEY) is None


def test_sorting_re_queries_rather_than_rearranging(repos: Repositories, ledger: list[int]) -> None:
    model = TransactionModel(repos, page_size=100)
    model.data(model.index(0, Column.AMOUNT))
    before = model.queries

    model.set_sort(SortBy.AMOUNT, descending=False)
    smallest = model.transaction_at(0)

    assert model.queries == before + 1
    assert smallest is not None
    assert smallest.amount == Money.parse("-1200.00")


def test_sorting_to_the_same_order_changes_nothing(repos: Repositories, ledger: list[int]) -> None:
    """Checked as "the model did not reset", not as "it ran no query".

    A reset is what the user feels: the view forgets where it was scrolled
    to and jumps to the top. Counting queries misses that, because a reset
    which happens to fetch nothing still throws the scroll position away.
    """
    model = TransactionModel(repos)
    model.data(model.index(0, Column.AMOUNT))
    resets: list[int] = []
    model.modelReset.connect(lambda: resets.append(1))

    model.set_sort(model.sort_by, descending=model.descending)

    assert resets == []

    model.set_sort(SortBy.AMOUNT, descending=model.descending)

    assert resets == [1]


def test_the_row_at_a_position_is_the_row_at_that_position(
    repos: Repositories, ledger: list[int]
) -> None:
    """The arithmetic that turns a row number into a page and an offset.

    Checked against the repository's own ordering rather than a hard-coded
    list, so it tests the paging and not the fixture. With a page of two,
    row four is the first row of page two - and a model that fetched from
    offset zero every time, or fetched everything and indexed into it,
    would hand back row zero and look entirely plausible.
    """
    expected = repos.transactions.page(limit=100, sort_by=SortBy.DATE, descending=True)
    model = TransactionModel(repos, page_size=2)

    found = [model.transaction_at(position) for position in range(len(expected))]

    assert [row.id for row in found if row is not None] == [row.id for row in expected]


def test_tags_are_not_sortable() -> None:
    """A row has several and there is no single value to order on."""
    assert Column.TAGS not in SORTABLE


def test_both_date_columns_sort_by_the_filter_s_date_basis() -> None:
    assert SORTABLE[Column.PURCHASED] is SortBy.DATE
    assert SORTABLE[Column.CHARGED] is SortBy.DATE


# ---------------------------------------------------------------------------
# What the cells say
# ---------------------------------------------------------------------------


def test_an_uncategorised_row_says_so(repos: Repositories, ledger: list[int]) -> None:
    """Blank reads as a rendering fault; the word reads as a state, and it
    is one the user can act on."""
    model = TransactionModel(repos, sort_by=SortBy.DATE, descending=True)

    first = model.data(model.index(0, Column.CATEGORY))

    assert first == UNCATEGORISED


def test_a_categorised_row_names_its_category(
    repos: Repositories, ledger: list[int], groceries: Category
) -> None:
    model = TransactionModel(repos)
    found = {model.data(model.index(row, Column.CATEGORY)) for row in range(model.rowCount())}

    assert groceries.name in found


def test_the_category_tooltip_says_what_chose_it(repos: Repositories, ledger: list[int]) -> None:
    model = TransactionModel(repos)
    tips = [
        model.data(model.index(row, Column.CATEGORY), Qt.ItemDataRole.ToolTipRole)
        for row in range(model.rowCount())
    ]

    assert any(tip and "95% sure" in tip for tip in tips)


def test_an_amount_is_read_aloud_without_its_direction_marks(
    repos: Repositories, ledger: list[int]
) -> None:
    model = TransactionModel(repos)
    index = model.index(0, Column.AMOUNT)

    drawn = model.data(index, Qt.ItemDataRole.DisplayRole)
    spoken = model.data(index, Qt.ItemDataRole.AccessibleTextRole)

    assert drawn != spoken
    assert spoken.startswith(("-", chr(0x20AA), "+"))


def test_amounts_are_right_aligned_even_in_hebrew(repos: Repositories, ledger: list[int]) -> None:
    """A column of money is read down its decimal point. Mirroring it would
    put the agorot of one row under the shekels of the next."""
    model = TransactionModel(repos)

    alignment = model.data(model.index(0, Column.AMOUNT), Qt.ItemDataRole.TextAlignmentRole)

    assert alignment & int(Qt.AlignmentFlag.AlignRight)


def test_a_row_carries_its_id(repos: Repositories, ledger: list[int]) -> None:
    model = TransactionModel(repos)

    found = {model.data(model.index(row, 0), ID_ROLE) for row in range(model.rowCount())}

    assert found == set(ledger)


def test_tags_reach_the_table(repos: Repositories, ledger: list[int], account: Account) -> None:
    tag = repos.tags.add(Tag(name="work"))
    assert tag.id is not None
    repos.tags.attach(ledger[0], tag.id)
    model = TransactionModel(repos)

    shown = {model.data(model.index(row, Column.TAGS)) for row in range(model.rowCount())}

    assert "work" in shown


def test_the_total_of_a_selection_is_money(repos: Repositories, ledger: list[int]) -> None:
    rows = [repos.transactions.get(i) for i in ledger]

    assert isinstance(total_of(rows), Money)
    assert total_of([]) == Money.zero()


def test_the_span_of_a_selection(repos: Repositories, ledger: list[int]) -> None:
    rows = [repos.transactions.get(i) for i in ledger]

    assert date_range_of(rows) == (date(2026, 1, 5), date(2026, 3, 3))
    assert date_range_of([]) is None


# ---------------------------------------------------------------------------
# Filtering
# ---------------------------------------------------------------------------


def test_the_bar_starts_showing_everything(view: TransactionsView, ledger: list[int]) -> None:
    assert view.model.rowCount() == len(ledger)


def test_filtering_by_account(view: TransactionsView, card: Account) -> None:
    view.account_combo.setCurrentIndex(view.account_combo.findData(card.id))

    assert view.model.rowCount() == 2
    assert all(
        view.model.transaction_at(row).account_id == card.id for row in range(view.model.rowCount())
    )


def test_filtering_by_category(view: TransactionsView, groceries: Category) -> None:
    view.category_combo.setCurrentIndex(view.category_combo.findData(groceries.id))

    assert view.model.rowCount() == 1


def test_filtering_to_what_has_no_category(view: TransactionsView) -> None:
    view.category_combo.setCurrentIndex(view.category_combo.findData(UNCATEGORISED_ONLY))

    assert view.model.rowCount() == 4
    assert view.build_filters().only_uncategorised


def test_searching(view: TransactionsView) -> None:
    view.search.setText("Taxi")
    view.apply_filters()

    assert view.model.rowCount() == 1
    assert view.model.transaction_at(0).merchant_raw == "Taxi"


def test_searching_is_debounced(view: TransactionsView) -> None:
    """Typing a word should be one query, not one per letter."""
    before = view.model.rowCount()
    view.search.setText("Ta")
    view.search.setText("Tax")
    view.search.setText("Taxi")

    assert view.model.rowCount() == before, "the query ran before the user stopped typing"

    view.apply_filters()

    assert view.model.rowCount() == 1


def test_filtering_by_amount(view: TransactionsView) -> None:
    view.amount_min.set_value(Money.parse("-100.00"))
    view.apply_filters()

    assert view.model.rowCount() == 3


def test_filtering_by_period(view: TransactionsView) -> None:
    view._set_period(Period(date(2026, 3, 1), date(2026, 3, 31)))
    view.apply_filters()

    assert view.model.rowCount() == 3


def test_the_date_basis_reaches_the_filter(view: TransactionsView) -> None:
    view.basis_combo.setCurrentIndex(view.basis_combo.findData("purchase"))

    assert view.build_filters().date_basis == "purchase"


def test_filters_combine(view: TransactionsView, card: Account) -> None:
    view.account_combo.setCurrentIndex(view.account_combo.findData(card.id))
    view.search.setText("Taxi")
    view.apply_filters()

    assert view.model.rowCount() == 1


def test_an_empty_result_and_an_empty_ledger_say_different_things(
    view: TransactionsView, repos: Repositories, ledger: list[int]
) -> None:
    """docs/DESIGN.md section 9: empty states teach."""
    view.search.setText("nothing matches this")
    view.apply_filters()

    assert view.empty.isVisibleTo(view)
    assert view.empty.accessibleName() == NOTHING_HERE

    for transaction_id in ledger:
        repos.transactions.delete(transaction_id)
    view.apply_filters()

    assert view.empty.accessibleName() == NOTHING_YET


def test_the_footer_counts_what_is_shown(view: TransactionsView, ledger: list[int]) -> None:
    assert view.footer.text() == f"{len(ledger)} transactions"


def test_the_footer_totals_a_selection(view: TransactionsView) -> None:
    view.select_rows([0, 1])

    assert "2 selected" in view.footer.text()


# ---------------------------------------------------------------------------
# Sorting from the header
# ---------------------------------------------------------------------------


def test_the_view_does_not_let_the_proxy_sort(view: TransactionsView) -> None:
    """The guard that matters. If somebody turns the view's own sorting back
    on, a header click reads every row of the table."""
    assert not view.table.isSortingEnabled()


def test_clicking_a_header_re_queries_one_page(view: TransactionsView) -> None:
    view.model.data(view.model.index(0, Column.AMOUNT))
    before = view.model.queries

    view.sort_by_column(int(Column.AMOUNT))
    view.model.data(view.model.index(0, Column.AMOUNT))

    assert view.model.queries == before + 1
    assert view.model.sort_by is SortBy.AMOUNT


def test_clicking_the_same_header_twice_turns_the_order_round(
    view: TransactionsView,
) -> None:
    view.sort_by_column(int(Column.AMOUNT))
    first = view.model.descending

    view.sort_by_column(int(Column.AMOUNT))

    assert view.model.descending is not first


def test_clicking_the_tags_header_does_nothing(view: TransactionsView) -> None:
    """Sorted by amount first, on purpose. Starting from the default order
    would make "ignored" and "fell back to sorting by date" the same
    outcome, and the test could not tell them apart.
    """
    view.sort_by_column(int(Column.AMOUNT))
    assert view.model.sort_by is SortBy.AMOUNT

    view.sort_by_column(int(Column.TAGS))

    assert view.model.sort_by is SortBy.AMOUNT


# ---------------------------------------------------------------------------
# Bulk actions and undo
# ---------------------------------------------------------------------------


def test_categorising_many_rows_at_once(
    repos: Repositories, ledger: list[int], groceries: Category
) -> None:
    service = TransactionService(repos)

    result = service.categorise(ledger[:3], groceries.id)

    assert result.changed == 3
    assert result.message() == "3 transactions categorised"
    assert all(repos.transactions.get(i).category_id == groceries.id for i in ledger[:3])


def test_undoing_a_bulk_categorise_puts_every_row_back(
    repos: Repositories, ledger: list[int], groceries: Category, transport: Category
) -> None:
    """Read back from the database, not trusted from a return value."""
    service = TransactionService(repos)
    service.categorise(ledger[:3], groceries.id)
    result = service.categorise(ledger[:3], transport.id)

    service.undo(result.batch_id)

    assert [repos.transactions.get(i).category_id for i in ledger[:3]] == [groceries.id] * 3


def test_clearing_a_category_is_an_action_of_its_own(
    repos: Repositories, ledger: list[int], groceries: Category
) -> None:
    """A user who sees a wrong automatic category and wants it gone rather
    than replaced must be able to say so."""
    service = TransactionService(repos)
    service.categorise(ledger[:2], groceries.id)

    result = service.categorise(ledger[:2], None)

    assert result.changed == 2
    assert all(repos.transactions.get(i).category_id is None for i in ledger[:2])


def test_a_stale_id_does_not_lose_the_whole_action(
    repos: Repositories, ledger: list[int], groceries: Category
) -> None:
    """A selection can go stale between the click and the write. Doing
    thirty-nine of forty beats doing none."""
    service = TransactionService(repos)
    repos.transactions.delete(ledger[0])

    result = service.categorise(ledger[:3], groceries.id)

    assert result.changed == 2


def test_a_stale_id_does_not_spoil_the_undo(
    repos: Repositories, ledger: list[int], groceries: Category, transport: Category
) -> None:
    """The rows that were there must still go back. A snapshot of a row
    that had gone would record an empty before-state and undo to nothing."""
    service = TransactionService(repos)
    service.categorise(ledger[:3], groceries.id)
    repos.transactions.delete(ledger[0])
    result = service.categorise(ledger[:3], transport.id)

    service.undo(result.batch_id)

    assert [repos.transactions.get(i).category_id for i in ledger[1:3]] == [groceries.id] * 2


def test_one_transaction_is_not_plural(repos: Repositories, ledger: list[int]) -> None:
    service = TransactionService(repos)

    assert service.delete(ledger[:1]).message() == "1 transaction deleted"


def test_tagging_creates_the_tag_on_first_use(repos: Repositories, ledger: list[int]) -> None:
    service = TransactionService(repos)

    result = service.tag(ledger[:2], "holiday")

    assert result.changed == 2
    assert repos.tags.find_by_name("holiday") is not None
    assert "holiday" in repos.tags.names_for(ledger[0])


def test_tagging_a_row_that_already_has_it_changes_nothing(
    repos: Repositories, ledger: list[int]
) -> None:
    service = TransactionService(repos)
    service.tag(ledger[:2], "holiday")

    again = service.tag(ledger[:2], "holiday")

    assert again.changed == 0


def test_undoing_a_tag_removes_it(repos: Repositories, ledger: list[int]) -> None:
    service = TransactionService(repos)
    result = service.tag(ledger[:2], "holiday")

    service.undo(result.batch_id)

    assert "holiday" not in repos.tags.names_for(ledger[0])
    assert "holiday" not in repos.tags.names_for(ledger[1])


def test_undoing_an_untag_puts_it_back(repos: Repositories, ledger: list[int]) -> None:
    service = TransactionService(repos)
    service.tag(ledger[:2], "holiday")
    removed = service.untag(ledger[:2], "holiday")

    service.undo(removed.batch_id)

    assert "holiday" in repos.tags.names_for(ledger[0])


def test_untagging_something_never_tagged_is_not_an_error(
    repos: Repositories, ledger: list[int]
) -> None:
    service = TransactionService(repos)

    assert service.untag(ledger, "never-used").changed == 0


def test_a_tag_needs_a_name(repos: Repositories, ledger: list[int]) -> None:
    service = TransactionService(repos)

    with pytest.raises(BulkError, match="needs a name"):
        service.tag(ledger, "   ")


def test_tag_undo_is_session_scoped_and_says_so() -> None:
    """`transaction_tag` has a composite key and no `id`, and the audit log
    addresses every row as `WHERE id = ?`. Recording a tag change there
    would write an entry that looked undoable and failed when somebody
    tried it, so this action is honest about its scope instead."""
    assert not BulkAction.TAG.undo_is_durable
    assert not BulkAction.UNTAG.undo_is_durable
    assert BulkAction.CATEGORISE.undo_is_durable
    assert BulkAction.DELETE.undo_is_durable


def test_deleting_is_reversible(repos: Repositories, ledger: list[int]) -> None:
    service = TransactionService(repos)
    before = repos.transactions.count()

    result = service.delete(ledger[:2])

    assert repos.transactions.count() == before - 2

    service.undo(result.batch_id)

    assert repos.transactions.count() == before


def test_undoing_a_delete_brings_back_the_tags_and_splits(
    repos: Repositories, ledger: list[int], groceries: Category, transport: Category
) -> None:
    """The cascade takes them and the audit log never sees them. Without
    this, "undo" would return a transaction stripped of the work somebody
    had done to it."""
    service = TransactionService(repos)
    service.tag([ledger[0]], "holiday")
    repos.transactions.set_splits(
        ledger[0],
        (
            Split(category_id=groceries.id, amount=Money.parse("-10.00")),
            Split(category_id=transport.id, amount=Money.parse("-4.00")),
        ),
    )

    result = service.delete([ledger[0]])
    service.undo(result.batch_id)

    restored = repos.transactions.get(ledger[0])
    assert restored.tags == frozenset({"holiday"})
    assert len(restored.splits) == 2


def test_undoing_the_same_action_twice_is_refused(
    repos: Repositories, ledger: list[int], groceries: Category
) -> None:
    """Undoing an insert twice would not restore anything; it would add a
    second copy of the row."""
    from fintrack.storage.audit import UndoError

    service = TransactionService(repos)
    result = service.categorise(ledger[:2], groceries.id)
    service.undo(result.batch_id)

    with pytest.raises(UndoError):
        service.undo(result.batch_id)


def test_the_screen_refreshes_after_a_bulk_action(
    view: TransactionsView, ledger: list[int]
) -> None:
    view.select_rows([0, 1])
    before = view.model.rowCount()

    view.delete_selection()

    assert view.model.rowCount() == before - 2


def test_the_screen_announces_what_it_did(view: TransactionsView) -> None:
    seen: list[Any] = []
    view.action_done.connect(seen.append)
    view.select_rows([0])

    view.delete_selection()

    assert len(seen) == 1
    assert seen[0].action is BulkAction.DELETE


def test_deleting_nothing_does_nothing(view: TransactionsView) -> None:
    assert view.delete_selection() is None


def test_the_screen_can_undo_what_it_did(view: TransactionsView, ledger: list[int]) -> None:
    view.select_rows([0, 1])
    result = view.delete_selection()
    assert result is not None

    view.undo(result.batch_id)

    assert view.model.rowCount() == len(ledger)


# ---------------------------------------------------------------------------
# The keyboard map
# ---------------------------------------------------------------------------


def press(widget: Any, key: Qt.Key, text: str = "") -> None:
    QApplication.sendEvent(
        widget, QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier, text)
    )
    QApplication.sendEvent(
        widget, QKeyEvent(QEvent.Type.KeyRelease, key, Qt.KeyboardModifier.NoModifier, text)
    )


def test_the_keyboard_map_is_the_one_in_the_design() -> None:
    assert (KEY_CATEGORISE, KEY_TAG, KEY_SPLIT) == ("c", "t", "s")


def test_c_asks_to_categorise(view: TransactionsView, ui: QApplication) -> None:
    view.show()
    ui.processEvents()
    asked: list[Any] = []
    view.categorise_requested.connect(asked.append)
    view.select_rows([0])
    view.table.setFocus()

    press(view.table, Qt.Key.Key_C, "c")

    assert asked and len(asked[0]) == 1


def test_t_asks_to_tag(view: TransactionsView, ui: QApplication) -> None:
    view.show()
    ui.processEvents()
    asked: list[Any] = []
    view.tag_requested.connect(asked.append)
    view.select_rows([0])
    view.table.setFocus()

    press(view.table, Qt.Key.Key_T, "t")

    assert asked


def test_s_asks_to_split(view: TransactionsView, ui: QApplication) -> None:
    view.show()
    ui.processEvents()
    asked: list[Any] = []
    view.split_requested.connect(asked.append)
    view.select_rows([0])
    view.table.setFocus()

    press(view.table, Qt.Key.Key_S, "s")

    assert asked


def test_the_letters_do_not_fire_while_somebody_is_typing(
    view: TransactionsView, ui: QApplication
) -> None:
    """A window-wide `c` would mean the search box could never contain the
    letter, which on this screen is most of the words anybody searches for."""
    view.show()
    ui.processEvents()
    asked: list[Any] = []
    view.categorise_requested.connect(asked.append)
    view.search.setFocus()

    press(view.search, Qt.Key.Key_C, "c")

    assert asked == []


def test_the_letters_are_scoped_to_the_table(view: TransactionsView) -> None:
    """Asserted as a fact about the shortcut, not only as behaviour.

    Under the offscreen platform a key event sent straight to a widget does
    not go through Qt's shortcut routing, so a test that only sends keys
    cannot tell `WidgetWithChildrenShortcut` from `WindowShortcut` - and the
    difference is whether the search box can contain the letter "c".
    """
    for key in (KEY_CATEGORISE, KEY_TAG, KEY_SPLIT):
        assert view.shortcuts[key].context() is Qt.ShortcutContext.WidgetWithChildrenShortcut, (
            f"{key!r} would fire while somebody was typing"
        )


def test_slash_puts_the_cursor_in_the_search_box(view: TransactionsView, ui: QApplication) -> None:
    view.show()
    ui.processEvents()
    view.table.setFocus()

    press(view, Qt.Key.Key_Slash, "/")

    assert view.search.hasFocus()


def test_selecting_one_row_opens_it_in_the_pane(view: TransactionsView) -> None:
    view.select_rows([0])

    assert view.detail.transaction is not None


def test_selecting_several_rows_clears_the_pane(view: TransactionsView) -> None:
    """A detail pane showing one of four selected rows is a pane telling
    three-quarters of a lie."""
    view.select_rows([0, 1])

    assert view.detail.transaction is None


# ---------------------------------------------------------------------------
# Saved views
# ---------------------------------------------------------------------------


def test_a_saved_view_comes_back(view: TransactionsView, card: Account) -> None:
    view.account_combo.setCurrentIndex(view.account_combo.findData(card.id))
    view.search.setText("Taxi")
    view.apply_filters()
    view.save_current_view("Taxis on the card")

    view.account_combo.setCurrentIndex(0)
    view.search.setText("")
    view.apply_filters()
    assert view.model.rowCount() > 1

    view.apply_view("Taxis on the card")

    assert view.model.rowCount() == 1


def test_applying_a_view_puts_the_bar_back_too(view: TransactionsView, card: Account) -> None:
    """A view that filtered correctly while the bar showed something else
    would be a screen lying about what it was showing."""
    view.account_combo.setCurrentIndex(view.account_combo.findData(card.id))
    view.search.setText("Taxi")
    view.basis_combo.setCurrentIndex(view.basis_combo.findData("purchase"))
    view.apply_filters()
    view.save_current_view("Taxis")
    view.account_combo.setCurrentIndex(0)
    view.search.setText("")
    view.basis_combo.setCurrentIndex(view.basis_combo.findData("charge"))
    view.apply_filters()

    view.apply_view("Taxis")

    assert view.account_combo.currentData() == card.id
    assert view.search.text() == "Taxi"
    assert view.basis_combo.currentData() == "purchase"


def test_a_saved_view_remembers_the_sort(view: TransactionsView) -> None:
    view.sort_by_column(int(Column.AMOUNT))
    saved = view.save_current_view("By amount")

    assert saved.sort_by is SortBy.AMOUNT


def test_saved_views_are_listed(view: TransactionsView) -> None:
    view.save_current_view("One")
    view.save_current_view("Two")

    assert [v.name for v in view.saved_views()] == ["One", "Two"]


def test_saving_the_same_name_replaces_it(view: TransactionsView) -> None:
    view.save_current_view("Mine")
    view.search.setText("Taxi")
    view.apply_filters()
    view.save_current_view("Mine")

    assert len(view.saved_views()) == 1
    assert view.saved_views()[0].filters.search == "Taxi"


def test_saved_views_never_reach_the_settings_file() -> None:
    """A saved view holds filter criteria, and a filter criterion is user
    content: a view called "lawyer" with a search string is exactly as
    revealing as the transactions it finds. The window's geometry and the
    last database's path live in QSettings because neither says anything
    about anybody's money. This does."""
    store = InMemoryViews()
    store.save(SavedView(name="lawyer", filters=TransactionFilter(search="Cohen & Co")))

    assert [v.name for v in store.list_views()] == ["lawyer"]
    assert not hasattr(store, "_settings")


def test_a_view_can_be_removed() -> None:
    store = InMemoryViews()
    store.save(SavedView(name="One", filters=TransactionFilter()))

    store.remove("One")

    assert store.list_views() == []


# ---------------------------------------------------------------------------
# The detail pane
# ---------------------------------------------------------------------------


def test_the_pane_says_nothing_is_selected(ui: QApplication, repos: Repositories) -> None:
    pane = TransactionDetail(repos)

    assert pane.transaction is None
    assert pane.empty.isVisibleTo(pane)


def test_the_pane_shows_where_the_row_came_from(
    ui: QApplication, repos: Repositories, ledger: list[int]
) -> None:
    pane = TransactionDetail(repos)

    pane.show_transaction(ledger[0])

    assert pane.value_of("Purchased") == "2026-03-01"
    assert pane.value_of("Account") == "Current"
    assert pane.value_of("Row in the file") == "3"
    assert pane.value_of("Note") == NO_NOTE
    assert pane.value_of("Tags") == NO_TAGS
    assert pane.value_of("Imported from") == NO_IMPORT


def test_the_pane_keeps_what_the_file_actually_said(
    ui: QApplication, repos: Repositories, account: Account
) -> None:
    """The field somebody checks when a merchant looks wrong. Tidying it
    here would hide the only evidence of what went in."""
    raw = "  SUPER-PHARM   TEL AVIV  "
    stored = repos.transactions.add(a_transaction(account, merchant=raw, identity="raw"))
    assert stored.id is not None
    pane = TransactionDetail(repos)

    pane.show_transaction(stored.id)

    assert raw in pane.value_of("As the file said it")


def test_a_category_nobody_chose_is_said_plainly(
    ui: QApplication, repos: Repositories, ledger: list[int]
) -> None:
    pane = TransactionDetail(repos)

    pane.show_transaction(ledger[0])

    assert "Nothing has chosen" in pane.why.text()
    assert pane.badge is None


def test_an_automatic_category_carries_a_badge_and_a_reason(
    ui: QApplication, repos: Repositories, ledger: list[int]
) -> None:
    """docs/DESIGN.md section 9: every auto-categorised row carries a badge
    saying so, and one click shows why."""
    pane = TransactionDetail(repos)

    pane.show_transaction(ledger[1])

    assert pane.badge is not None
    assert pane.badge.decision is Decision.RULE
    assert "chosen by one of your rules" in pane.why.text()
    assert "95% sure" in pane.why.text()


def test_the_badge_goes_when_the_next_row_has_none(
    ui: QApplication, repos: Repositories, ledger: list[int]
) -> None:
    """The badge is replaced rather than updated, so the removal is the
    part that can be forgotten - and a stale badge would say the next
    transaction was categorised by a rule when nothing had categorised it."""
    pane = TransactionDetail(repos)
    pane.show_transaction(ledger[1])
    assert pane.badge is not None

    pane.show_transaction(ledger[0])

    assert pane.badge is None
    holder = pane._badge_holder.layout()
    assert holder is not None
    assert holder.count() == 0


def test_a_category_somebody_typed_wears_no_badge(
    ui: QApplication, repos: Repositories, account: Account, groceries: Category
) -> None:
    """Badging it would invite doubt about the one value in the row that is
    certain."""
    stored = repos.transactions.add(
        a_transaction(
            account, identity="typed", category_id=groceries.id, source=CategorySource.USER
        )
    )
    assert stored.id is not None
    pane = TransactionDetail(repos)

    pane.show_transaction(stored.id)

    assert pane.badge is None
    assert BY_HAND.lower() in pane.why.text()


def test_a_low_confidence_decision_reads_as_a_guess(account: Account) -> None:
    """Whatever mechanism produced it."""
    unsure = a_transaction(account, category_id=1, source=CategorySource.LEARNED, confidence=20)

    assert decision_for(unsure) is Decision.GUESS


def test_a_confident_decision_reads_as_what_it_was(account: Account) -> None:
    sure = a_transaction(account, category_id=1, source=CategorySource.MERCHANT, confidence=90)

    assert decision_for(sure) is Decision.MERCHANT


def test_a_category_with_no_recorded_source_says_that(account: Account) -> None:
    orphan = a_transaction(account, category_id=1, source=None)

    assert "not recorded" in why_this_category(orphan, "Groceries")


def test_the_pane_says_when_a_charge_date_was_worked_out(
    ui: QApplication, repos: Repositories, card: Account
) -> None:
    """An Israeli card statement often carries one date per row. Saying
    which is the difference between a date and a guess that looks like one."""
    assert card.id is not None
    stored = repos.transactions.add(
        Transaction(
            account_id=card.id,
            purchase_date=date(2026, 2, 20),
            charge_date=date(2026, 3, 10),
            amount=Money.parse("-55.00"),
            merchant_raw="Taxi",
            identity_hash="derived" + "0" * 9,
            dates_are_same_source=True,
        )
    )
    assert stored.id is not None
    pane = TransactionDetail(repos)

    pane.show_transaction(stored.id)

    assert "one date for both" in pane.value_of("Charged")


def test_the_pane_offers_the_override(
    ui: QApplication, repos: Repositories, ledger: list[int]
) -> None:
    pane = TransactionDetail(repos)
    pane.show_transaction(ledger[1])
    asked: list[Any] = []
    pane.categorise_requested.connect(lambda: asked.append(1))

    pane.override.click()

    assert asked


# ---------------------------------------------------------------------------
# A hundred thousand rows
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def big(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Repositories]:
    """A hundred thousand transactions. Seeded once, about fifty seconds."""
    root = tmp_path_factory.mktemp("big") / "B.fintrack"
    database, _ = Database.create(root, "pass", params=FAST)
    repositories = Repositories(database)
    account = repositories.accounts.add(
        Account(
            name="Current",
            kind=AccountKind.CHECKING,
            institution="Bench",
            opening_date=date(2020, 1, 1),
        )
    )
    assert account.id is not None
    start = date(2020, 1, 1)
    repositories.transactions.add_many(
        Transaction(
            account_id=account.id,
            purchase_date=start + timedelta(days=i % 2000),
            charge_date=start + timedelta(days=i % 2000),
            amount=Money.from_agorot(-(100 + i % 50_000)),
            merchant_raw=f"Shop {i % 900}",
            identity_hash=f"{i:064x}",
            source_row=i + 2,
        )
        for i in range(100_000)
    )
    yield repositories
    database.close()


@pytest.mark.slow
@pytest.mark.performance
def test_a_hundred_thousand_rows_open_without_being_read(big: Repositories) -> None:
    """The assertion that makes the timings mean anything: the model has
    not loaded the table. A timing test alone would pass on a model that
    had read every row before the clock started."""
    model = TransactionModel(big)

    assert model.rowCount() == 100_000
    assert model.queries == 0


@pytest.mark.slow
@pytest.mark.performance
def test_scrolling_to_the_far_end_costs_one_page(big: Repositories) -> None:
    model = TransactionModel(big)
    model.data(model.index(0, Column.MERCHANT))
    model.data(model.index(99_999, Column.MERCHANT))

    assert model.queries == 2
    assert model.pages_held <= CACHED_PAGES


@pytest.mark.slow
@pytest.mark.performance
def test_a_screenful_arrives_inside_a_frame(big: Repositories) -> None:
    """Sixty frames a second is 16.7 ms a frame, and a page load happens
    once every two hundred rows of scrolling rather than once a frame."""
    model = TransactionModel(big)

    taken = fastest(lambda: TransactionModel(big).data(model.index(50_000, Column.MERCHANT)))

    assert taken < PAGE_BUDGET_MS, f"a page took {taken:.1f} ms"


@pytest.mark.slow
@pytest.mark.performance
def test_filtering_returns_inside_the_budget(big: Repositories) -> None:
    """S44's target: filtering returns in under 200 ms."""
    model = TransactionModel(big)
    narrowed = TransactionFilter(search="Shop 42")

    def filter_and_read() -> None:
        model.set_filters(narrowed)
        model.data(model.index(0, Column.MERCHANT))

    taken = fastest(filter_and_read)

    assert taken < FILTER_BUDGET_MS, f"filtering took {taken:.1f} ms"


@pytest.mark.slow
@pytest.mark.performance
def test_sorting_by_merchant_is_the_slow_one_and_this_is_the_number(
    big: Repositories,
) -> None:
    """The one query on this screen that is not fast, recorded rather than
    discovered later.

    `COALESCE(m.display_name, t.merchant_raw)` is an expression over a join,
    so SQLite cannot satisfy it from an index and sorts the whole table:
    measured at about 236 ms at the far end of a hundred thousand rows,
    against 6 ms for the same page ordered by charge date. Making it fast
    needs an index or a denormalised column in `storage`, which is S07's.
    This asserts a ceiling loose enough not to be flaky and tight enough to
    notice it becoming a second.
    """
    model = TransactionModel(big)

    def sort_and_read() -> None:
        model.set_sort(SortBy.MERCHANT, descending=True)
        model.data(model.index(99_000, Column.MERCHANT))
        model.set_sort(SortBy.DATE, descending=True)

    taken = fastest(sort_and_read, repeats=2)

    assert taken < 2000.0, f"sorting by merchant took {taken:.0f} ms"


# ---------------------------------------------------------------------------
# Clicking the word that says what is wrong
# ---------------------------------------------------------------------------


def click_cell(view: TransactionsView, row: int, column: Column) -> None:
    """Emit `clicked` the way a mouse press on that cell would.

    Sent through the proxy's index rather than the model's, because the
    view is what emits `clicked` and the view's indexes are the sorted
    ones - a handler that forgot to map through the proxy would pass
    this test if it were given a source index.
    """
    view.table.clicked.emit(view.table.proxy().index(row, int(column)))


def test_clicking_the_category_cell_asks_for_the_picker(
    view: TransactionsView, ui: QApplication
) -> None:
    """Every way of re-filing a row went through something that does not
    name a category: select and press `C`, or open the detail pane. The
    word `Uncategorised` sat in its own column saying there was a job to
    do, and was the one thing that did not respond to being clicked."""
    view.show()
    ui.processEvents()
    asked: list[Any] = []
    view.categorise_requested.connect(asked.append)

    click_cell(view, 0, Column.CATEGORY)

    assert asked == [(view.id_at(0),)]


def test_clicking_any_other_cell_does_not(view: TransactionsView, ui: QApplication) -> None:
    """The control. A click in the table is how rows are selected, and a
    picker that opened on every one of them would make the screen
    unusable rather than more usable."""
    view.show()
    ui.processEvents()
    asked: list[Any] = []
    view.categorise_requested.connect(asked.append)

    for column in (Column.PURCHASED, Column.MERCHANT, Column.AMOUNT, Column.ACCOUNT):
        click_cell(view, 0, column)

    assert asked == []


def test_clicking_inside_a_selection_means_the_whole_selection(
    view: TransactionsView, ui: QApplication
) -> None:
    """Somebody who has selected a dozen rows and clicks one of their
    category cells means the dozen. Filing only the row they pressed
    would throw the selection away without saying so."""
    view.show()
    ui.processEvents()
    asked: list[Any] = []
    view.categorise_requested.connect(asked.append)
    view.select_rows([0, 1, 2])

    click_cell(view, 1, Column.CATEGORY)

    assert asked == [view.selected_ids()]
    assert len(asked[0]) == 3


def test_clicking_the_tags_cell_asks_for_the_tag_picker(
    view: TransactionsView, ui: QApplication
) -> None:
    """The Tags column had the defect the Category column used to have.

    `tag_requested` existed and the shell already opened the picker on
    it, but the only thing that emitted it was the `T` shortcut, so the
    column naming the thing you want to change did not respond to being
    clicked.
    """
    view.show()
    ui.processEvents()
    asked: list[Any] = []
    view.tag_requested.connect(asked.append)

    click_cell(view, 0, Column.TAGS)

    assert asked == [(view.id_at(0),)]


def test_clicking_a_tags_cell_inside_a_selection_means_the_selection(
    view: TransactionsView, ui: QApplication
) -> None:
    """Tagging a dozen rows at once is the reason the picker takes many."""
    view.show()
    ui.processEvents()
    asked: list[Any] = []
    view.tag_requested.connect(asked.append)
    view.select_rows([0, 1, 2])

    click_cell(view, 1, Column.TAGS)

    assert asked == [view.selected_ids()]
    assert len(asked[0]) == 3


def test_the_two_columns_do_not_ask_for_each_other(
    view: TransactionsView, ui: QApplication
) -> None:
    """One handler serves both, so crossing the wires is the way it breaks."""
    view.show()
    ui.processEvents()
    categorise: list[Any] = []
    tag: list[Any] = []
    view.categorise_requested.connect(categorise.append)
    view.tag_requested.connect(tag.append)

    click_cell(view, 0, Column.CATEGORY)
    assert categorise and not tag

    categorise.clear()
    click_cell(view, 0, Column.TAGS)
    assert tag and not categorise


def test_clicking_outside_a_selection_means_the_row_pressed(
    view: TransactionsView, ui: QApplication
) -> None:
    """The other half of the same rule, and the one a mouse actually
    produces: Qt changes the selection to the clicked row before the
    `clicked` signal, so the two branches agree in practice. The test
    asserts the branch rather than the coincidence."""
    view.show()
    ui.processEvents()
    asked: list[Any] = []
    view.categorise_requested.connect(asked.append)
    view.select_rows([0, 1])

    click_cell(view, 4, Column.CATEGORY)

    assert asked == [(view.id_at(4),)]
    assert view.id_at(4) not in view.selected_ids()


def test_clicking_a_row_that_is_not_there_asks_for_nothing(
    view: TransactionsView, ui: QApplication
) -> None:
    """The guard that an off-the-end index hits, which is reachable.

    Found by writing the previous test against a row index the fixture
    does not have: `id_at` returned `None`, the handler declined, and
    the test failed with `[] == [(None,)]` - which is the handler being
    right and the test being wrong. A picker opened on `None` would
    have filed nothing and said it had.
    """
    view.show()
    ui.processEvents()
    asked: list[Any] = []
    view.categorise_requested.connect(asked.append)

    click_cell(view, 99, Column.CATEGORY)

    assert view.id_at(99) is None
    assert asked == []
