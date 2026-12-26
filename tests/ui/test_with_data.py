"""The nine screens with a ledger in them.

**Why this file exists, when `test_wiring.py` already builds the window.**

`test_wiring.py` builds the assembled application over a database with one
account and no transactions, and asks whether every control is connected.
It answers that well. What it cannot see is anything that only goes wrong
once there is something to draw - and every defect found by hand since it
was written has been exactly that:

* The calendar drew every credit-card purchase as cash leaving a current
  account the person did not have, because `cash_account_ids` returned an
  empty tuple for a card-only ledger and an empty tuple was read by
  `TransactionFilter` as "do not filter" rather than "no accounts". The
  empty tuple is still wrong there, and is still read correctly now; what
  changed later is that a card-only ledger no longer produces one.
* The same screen's "what is due this month" panel had no scroll area, so
  nineteen rows debited on one day - a single Israeli card statement -
  were squeezed below their own minimum height and drew as nineteen empty
  rectangles.

Neither could happen on an empty database, so neither could be seen by a
test that used one. This file is the same window over a ledger with a
month of real-shaped data in it, and it asks the questions a person would
ask if they were checking the screens by hand:

1. Does every screen still fit, or scroll, now that it has content?
2. Does every figure that claims to be the sum of its rows equal the sum
   of its rows?
3. Does any screen show a row it filtered out?

The ledger is built from the committed Cal fixture plus invented rows in a
current account, so it has both kinds of account, two date bases that
disagree, and a day with twenty things on it.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QLabel, QScrollArea, QWidget

from fintrack.core.dates import Period
from fintrack.core.identity import identity_hash
from fintrack.core.models import Account, AccountKind, Transaction
from fintrack.core.money import Money
from fintrack.ingest.banks import shipped_templates
from fintrack.services.import_service import ImportService
from fintrack.services.session import LockReason, Session
from fintrack.storage.crypto import KdfParams
from fintrack.storage.db import Database
from fintrack.storage.repositories import Repositories, TransactionFilter
from fintrack.ui.figures import calendar_days, cash_balance
from fintrack.ui.shell.application import ApplicationWindow
from fintrack.ui.shell.navigation import Screen
from fintrack.ui.theme import ThemeManager
from fintrack.ui.views.overview import Drillable
from fintrack.ui.widgets import Eliding, MoneyLabel

FAST = KdfParams(time_cost=1, memory_cost=8, parallelism=1)
PASSPHRASE = "a passphrase for the tests"

TODAY = date(2026, 12, 15)
"""Inside the month the fixture's card statement is charged in, so the
screens that show "this month" have something in them."""

STATEMENT = Path(__file__).resolve().parents[1] / "fixtures" / "statements" / "cal_card_xlsx.xlsx"

SHORTEST_SUPPORTED = 768
PAGE_AREA = SHORTEST_SUPPORTED - 150
"""The height a screen actually gets: the shortest display this project
supports, less the window chrome, heading row and status bar. Same number
as `test_wiring.py` uses, for the same reason."""


# ---------------------------------------------------------------------------
# A ledger with something in it
# ---------------------------------------------------------------------------


def _salary_and_rent(repos: Repositories, account_id: int) -> None:
    """A current account that behaves like one: money in, money out.

    Invented rather than imported, because no fixture statement is a
    current account with both directions in it and the screens that show
    income need one.
    """
    rows = [
        (date(2026, 12, 1), "משכורת", Money.parse("12500.00")),
        (date(2026, 12, 2), "שכר דירה", Money.parse("-5400.00")),
        (date(2026, 12, 4), "חברת החשמל", Money.parse("-412.80")),
        (date(2026, 12, 9), "ארנונה", Money.parse("-690.00")),
        (date(2026, 12, 11), "סופר פארם רחובות", Money.parse("-88.40")),
    ]
    for when, merchant, amount in rows:
        repos.transactions.add(
            Transaction(
                account_id=account_id,
                purchase_date=when,
                charge_date=when,
                amount=amount,
                merchant_raw=merchant,
                identity_hash=identity_hash(
                    purchase_date=when,
                    amount=amount,
                    merchant_raw=merchant,
                    account_ref=str(account_id),
                ),
            )
        )


def _a_busy_day(repos: Repositories, account_id: int) -> None:
    """Twenty rows debited on one day.

    What an Israeli card statement is: a month of purchases that all leave
    the account together. It is here because a list of twenty is what
    showed the calendar's side panel had nowhere to scroll.
    """
    when = date(2026, 12, 2)
    for index in range(20):
        amount = Money.from_agorot(-(1_000 + index * 37))
        merchant = f"בית עסק {index}"
        repos.transactions.add(
            Transaction(
                account_id=account_id,
                purchase_date=date(2026, 11, 10 + (index % 15)),
                charge_date=when,
                amount=amount,
                merchant_raw=merchant,
                identity_hash=identity_hash(
                    purchase_date=when,
                    amount=amount,
                    merchant_raw=merchant,
                    account_ref=f"busy-{account_id}",
                ),
            )
        )


@pytest.fixture
def ui(qapp: QApplication) -> Iterator[QApplication]:
    sheet, palette, font = qapp.styleSheet(), qapp.palette(), qapp.font()
    ThemeManager(qapp)
    try:
        yield qapp
    finally:
        qapp.setStyleSheet(sheet)
        qapp.setPalette(palette)
        qapp.setFont(font)


@pytest.fixture
def stocked_path(tmp_path: Path) -> Path:
    """A database with both kinds of account and a month of movement."""
    path = tmp_path / "Stocked.fintrack"
    database, _ = Database.create(path, PASSPHRASE, params=FAST)
    repos = Repositories(database)

    current = repos.accounts.add(
        Account(name="Current", kind=AccountKind.CHECKING, opening_date=date(2026, 1, 1))
    )
    card = repos.accounts.add(
        Account(
            name="Visa",
            kind=AccountKind.CARD,
            opening_date=date(2026, 1, 1),
            charge_day=2,
        )
    )
    assert current.id is not None and card.id is not None

    _salary_and_rent(repos, current.id)
    _a_busy_day(repos, current.id)
    service = ImportService(repos, shipped_templates())
    service.commit(service.preview(STATEMENT, account_id=card.id))
    database.close()
    return path


class Remembered:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path

    def read(self) -> str | None:
        return str(self.path) if self.path is not None else None

    def write(self, path: str) -> None:
        self.path = Path(path)


@pytest.fixture
def stocked(ui: QApplication, stocked_path: Path) -> Iterator[ApplicationWindow]:
    session = Session()
    window = ApplicationWindow(
        session, path_store=Remembered(stocked_path), create_params=FAST, today=TODAY
    )
    session.unlock(stocked_path, PASSPHRASE)
    window.on_unlocked()
    window.resize(1440, 900)
    window.show()
    ui.processEvents()
    try:
        yield window
    finally:
        window.close()
        window.deleteLater()
        session.lock(LockReason.SHUTDOWN)


def repositories(window: ApplicationWindow) -> Repositories:
    return window.session.repositories


def scrollable(page: QWidget) -> bool:
    """Whether this page has somewhere to put the overflow.

    `QScrollArea` specifically, and not a window of its own: the base
    class `QAbstractScrollArea` is also what every combo box keeps its
    popup in, so a check written against it passes on every screen ever
    built.
    """
    if isinstance(page, QScrollArea):
        return True
    return any(
        isinstance(child, QScrollArea) and not child.isWindow()
        for child in page.findChildren(QWidget)
    )


# ---------------------------------------------------------------------------
# Does it still fit?
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("screen", list(Screen), ids=lambda s: s.value)
def test_every_screen_fits_or_scrolls_with_a_month_in_it(
    stocked: ApplicationWindow, screen: Screen
) -> None:
    """**The same guard as `test_wiring.py`, over a ledger that is not empty.**

    That one passes on every screen and always will, because an empty
    database draws an empty state and an empty state fits anywhere. The
    calendar's side panel had no scroll area at all; with nothing due it
    was a single sentence, and with a card statement in it, nineteen rows
    were squeezed below their own minimum height into nineteen blank
    rectangles.
    """
    stocked.navigator.go_to(screen)
    QApplication.processEvents()
    page = stocked.page(screen)
    assert page is not None

    page.resize(1100, PAGE_AREA)
    floor = page.minimumSizeHint().height()
    assert floor <= PAGE_AREA or scrollable(page), (
        f"{screen.value} needs {floor}px, has {PAGE_AREA}px, and cannot scroll - "
        f"everything on it will be squashed by {floor - PAGE_AREA}px"
    )


def needed_height(label: QLabel) -> int:
    """How tall this label has to be for all of its text to show.

    Not `sizeHint().height()`, for a word-wrapped label. Qt measures
    that hint at a width of its own choosing rather than the width the
    label will be drawn at, so for wrapped text it is a number about a
    different label - too tall for a wide one, too short for a narrow
    one. `heightForWidth` is the same question asked at the width the
    label actually has. `feedback.EmptyState` carries a comment about
    the same trap, from the other side: a layout that gave its label
    the hinted width instead of the real one, and sliced the second
    line in half.
    """
    if label.wordWrap() and label.hasHeightForWidth():
        return int(label.heightForWidth(label.width()))
    return int(label.sizeHint().height())


@pytest.mark.parametrize("screen", list(Screen), ids=lambda s: s.value)
def test_nothing_on_a_screen_is_drawn_shorter_than_its_own_text(
    stocked: ApplicationWindow, screen: Screen
) -> None:
    """A label given less height than it needs is a label with a line of
    its text sliced through the middle, and Qt does that silently -
    it does not clip, it does not scroll, it just draws a half-height
    row of letters. Asked of what is visible, at the size a screen
    really gets.

    This is the shape of the calendar defect: nineteen rows in a panel
    with room for twelve, each drawn at a fraction of its height, which
    on screen is a column of empty rounded rectangles.
    """
    stocked.navigator.go_to(screen)
    page = stocked.page(screen)
    assert page is not None
    page.resize(1100, PAGE_AREA)
    QApplication.processEvents()

    squashed = [
        label.text()
        for label in page.findChildren(QLabel)
        if label.isVisible() and label.text().strip() and label.height() < needed_height(label)
    ]
    assert squashed == [], f"{screen.value} draws these too short to read: {squashed[:5]}"


def test_a_label_that_really_is_too_short_is_caught(stocked: ApplicationWindow) -> None:
    """The control for the test above.

    `needed_height` returns a number, and a test that compares two
    numbers passes just as happily when both are wrong. Squash a real
    label on a real screen and the same predicate has to object, or the
    nine tests above are nine ways of asserting nothing.
    """
    stocked.navigator.go_to(Screen.OVERVIEW)
    QApplication.processEvents()
    page = stocked.page(Screen.OVERVIEW)
    assert page is not None

    label = next(
        found
        for found in page.findChildren(QLabel)
        if found.isVisible() and found.text().strip() and found.height() >= needed_height(found)
    )
    label.resize(label.width(), max(1, needed_height(label) - 1))
    assert label.height() < needed_height(label)


@pytest.mark.parametrize("screen", list(Screen), ids=lambda s: s.value)
def test_no_amount_is_drawn_narrower_than_the_number_in_it(
    stocked: ApplicationWindow, screen: Screen
) -> None:
    """**An amount may be absent, but it may never be partial.**

    A `QLabel` squeezed below its own hint does not elide, it cuts -
    and in a right-to-left row the cut lands on the visual left, which
    is where the digits are. A merchant name long enough to claim the
    width turned -₪326.13 into "13": still a number, still plausible,
    off by a factor of twenty-five. That is worse than a blank, because
    a blank is obviously missing and "13" is not.

    It happened in two layouts at once - the calendar's cells and its
    side panel - which is why this is asked of every amount on every
    screen rather than fixed twice. The rule for a cramped row is that
    the *name* gives way, with an ellipsis to say so, and the figure
    keeps its width.
    """
    stocked.navigator.go_to(screen)
    page = stocked.page(screen)
    assert page is not None

    # Three widths, because a roomy one proves nothing. At 1100px
    # nothing on any screen is short of room, so the rule held there
    # whatever the widgets' size policies said. 560px is narrower than
    # the 1366px laptop `docs/DESIGN.md` names as the floor, once the
    # sidebar has taken its share - it is the width at which a row has
    # to decide who gives way.
    for width in (1100, 760, 560):
        page.resize(width, PAGE_AREA)
        QApplication.processEvents()

        cut = [
            (money.text(), money.width(), money.sizeHint().width())
            for money in page.findChildren(MoneyLabel)
            if money.isVisible()
            and money.text().strip()
            and money.width() < money.sizeHint().width()
        ]
        assert cut == [], f"{screen.value} at {width}px truncates these amounts: {cut[:4]}"


def test_a_name_too_long_for_its_row_is_elided_and_not_cut(
    stocked: ApplicationWindow,
) -> None:
    """The other half of the rule, and the control for the test above.

    Making the amount incompressible only helps if something else
    yields. If every widget in the row held its width the row would
    overflow instead, so this says the names are the ones that give -
    and that what they give is an ellipsis, not a clean slice through a
    word.
    """
    stocked.navigator.go_to(Screen.CALENDAR)
    page = stocked.page(Screen.CALENDAR)
    assert page is not None
    page.resize(700, PAGE_AREA)  # narrow on purpose
    QApplication.processEvents()

    names = [label for label in page.findChildren(Eliding) if label.isVisible()]
    assert names, "the calendar drew no merchant names to squeeze"
    for label in names:
        assert label.text() in label.full_text or label.text().endswith("\u2026")


# ---------------------------------------------------------------------------
# Does every figure agree with the rows behind it?
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("screen", list(Screen), ids=lambda s: s.value)
def test_a_figure_that_claims_to_sum_its_rows_does(
    stocked: ApplicationWindow, screen: Screen
) -> None:
    """Every number on every screen, against the ledger underneath it.

    `Drill.sums_its_rows` is the claim; this is the audit of it. A figure
    that disagrees with its own drill-through is a figure the person
    cannot check - they click it, count the rows, and get a different
    answer with nothing to say which is right.
    """
    stocked.navigator.go_to(screen)
    QApplication.processEvents()
    page = stocked.page(screen)
    assert page is not None
    repos = repositories(stocked)

    for element in page.findChildren(Drillable):
        drill = element.drill
        if drill is None or not drill.sums_its_rows or drill.filters is None:
            continue
        assert drill.amount == repos.transactions.total(drill.filters), (
            f"{screen.value}: {drill.label} shows {drill.amount} but its rows come to "
            f"{repos.transactions.total(drill.filters)}"
        )


def test_the_screens_together_cover_enough_figures_to_be_worth_asking(
    stocked: ApplicationWindow,
) -> None:
    """The control for the test above.

    A property asserted over nothing passes. If a refactor ever stops the
    screens exposing their `Drillable`s to `findChildren`, every one of
    those nine tests would go green on an empty list and nobody would
    know.
    """
    found = 0
    for screen in Screen:
        stocked.navigator.go_to(screen)
        QApplication.processEvents()
        page = stocked.page(screen)
        if page is None:
            continue
        found += sum(
            1
            for element in page.findChildren(Drillable)
            if element.drill is not None and element.drill.sums_its_rows
        )
    assert found >= 10, f"only {found} summed figures were found across nine screens"


# ---------------------------------------------------------------------------
# Does any screen show what it filtered out?
# ---------------------------------------------------------------------------


@pytest.fixture
def card_only(tmp_path: Path) -> Repositories:
    """The ledger that found the bug: one credit card and nothing else.

    Common, and not an edge case. Somebody trying this application out
    adds the card whose statement they just downloaded, and that is the
    whole of their database.
    """
    path = tmp_path / "CardOnly.fintrack"
    database, _ = Database.create(path, PASSPHRASE, params=FAST)
    repos = Repositories(database)
    card = repos.accounts.add(
        Account(name="Visa", kind=AccountKind.CARD, opening_date=date(2026, 1, 1), charge_day=2)
    )
    assert card.id is not None
    service = ImportService(repos, shipped_templates())
    service.commit(service.preview(STATEMENT, account_id=card.id))
    return repos


def test_a_card_only_ledger_shows_its_charge_on_the_day_it_is_charged(
    card_only: Repositories,
) -> None:
    """**This test used to assert the opposite, and the user overruled it.**

    The reasoning was sound and the screen was useless. A card purchase
    is a liability rather than cash, the money leaves when the card is
    debited, and that monthly debit row is an open gap - so the cash
    calendar for a card-only ledger drew nothing, under a balance of
    zero. Correct, and it meant the person whose only account is a
    credit card switched to "when it leaves my account" and found an
    empty month and a zero where their charge should be.

    `cash_account_ids` now falls back to every account when there is no
    cash account, so the charge appears on the charge date and the
    balance falls by it. The strict reading survives for a ledger that
    has a bank account to put the debit row in - that control is
    `test_a_ledger_with_a_bank_account_still_leaves_the_card_out`.
    """
    assert card_only.transactions.count() == 4, "the statement did import"

    december = Period.containing(date(2026, 12, 15), "month")
    days = calendar_days(card_only, december)

    charged = [day for day in days if day.items]
    assert [day.on for day in charged] == [date(2026, 12, 2)]
    assert days[-1].closing == charged[0].movement, "the balance ignored the charge"
    assert days[-1].closing != Money.zero(), "the month still ends on nothing"


def test_the_calendars_last_balance_is_the_cash_balance(stocked: ApplicationWindow) -> None:
    """The identity S32 asks for, over a ledger with both kinds of account
    in it: run the days forward and you land on the number `cash_balance`
    gives for the same date. The two are computed by different code and
    have to agree, and on a card-only ledger they did not.
    """
    repos = repositories(stocked)
    december = Period.containing(TODAY, "month")
    days = calendar_days(repos, december)

    assert days[-1].closing == cash_balance(repos, december.end)


def test_an_account_filter_that_names_no_account_finds_no_rows(
    stocked: ApplicationWindow,
) -> None:
    """Said once more at the level a screen uses, because this is the
    shape of the bug rather than one instance of it: an empty selection
    must narrow to nothing, never widen to everything."""
    repos = repositories(stocked)
    assert repos.transactions.count() > 0
    assert repos.transactions.page(TransactionFilter(account_ids=()), limit=100) == []
