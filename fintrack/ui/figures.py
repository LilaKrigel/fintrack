"""Every number the Overview, Budget and Calendar screens show, with no Qt.

S47 lists three files and all three are screens.
This is a fourth, for the same reason S45 needed `splitting.py`: the
packages that own this arithmetic are not built yet. S27 and S28 own
budgets, envelopes and rollover; S31 and S32 own the forecast and the
day-by-day calendar; S33 owns alerts; S35 owns net worth. None of them
exist, and three `QWidget`s that each worked out a running balance in a
layout method would be the worst possible answer - docs/DESIGN.md section
2 says `ui/` holds no business logic, and the acceptance criterion for
this package is literally "every figure matches the core calculation".

So the calculation lives in one Qt-free module that the three screens
share and the tests can check without a window. **It sits at the top of
`ui/` rather than inside `ui/views/`**, because `ui/shell/assembly.py`
needs `budget_rows`, `Attention` and `SEVERITIES` too, and the shell
reaching into a screen package for arithmetic is the wrong direction:
`views/` holds screens, and this is not one. **It is written to be
lifted**: the functions over `Money`, `Period` and sequences are the
bodies `core/budgets.py`, `core/envelopes.py` and `core/calendar.py`
want; what stays behind is the filter-building, which is a question about
the transactions screen and belongs in `ui/`.

**A figure and the rows behind it are one object.** `Drill` carries the
amount and the `TransactionFilter` that finds what it was added up from,
because "every element drills through to its transactions" is only true
if the rows the click shows are the rows the number came from. Where a
figure is a sum of ledger rows it says so, and a test asserts the
equality for every such element on all three screens. Where it is derived
- safe to spend, a projected balance, what is left of an envelope - it
says that too, and the click still goes somewhere sensible.

**Two date bases, chosen per question.** Spending uses the purchase date,
because "what did I spend in November" is about when the money was
committed. Cash uses the charge date, because "will I go overdrawn on the
12th" is about when it leaves the account. Mixing them is how a budget
screen and a calendar end up disagreeing about the same month.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import Final, Protocol

from fintrack.core.dates import Period, add_months, days_in_month, month_start
from fintrack.core.models import AccountKind, Budget, BudgetPeriod, CategoryKind, Transaction
from fintrack.core.money import Money
from fintrack.storage.repositories import DateBasis, Repositories, TransactionFilter
from fintrack.ui.i18n import tr

# ---------------------------------------------------------------------------
# The two bases, and the two half-open edges
# ---------------------------------------------------------------------------

SPENDING_BASIS: Final[DateBasis] = "purchase"
"""When the money was committed. The budget's question - and, since the
calendar learned to ask both, the calendar's other one. For somebody
whose only account is a credit card it is the only question worth
asking: nothing leaves a current account they do not have, so a screen
that can only answer `CASH_BASIS` has nothing to draw for them."""

CASH_BASIS: Final[DateBasis] = "charge"
"""When the money leaves. An Israeli credit card's charge date is often a
different month from its purchase date."""

ONE_AGORA: Final = Money.from_agorot(1)
OUTGOING_MAX: Final = -ONE_AGORA
"""`amount <= -0.01`: money that left. A zero-amount row is neither."""

INCOMING_MIN: Final = ONE_AGORA

CASH_KINDS: Final = frozenset({AccountKind.CHECKING, AccountKind.SAVINGS, AccountKind.CASH})
"""What a running balance is a balance of. A card is a liability: its
purchases are not cash leaving, and the monthly debit that is cash leaving
is a row S30 has not created yet."""

ROLLOVER_LIMIT: Final = 36
"""How far back a rollover chain is walked. Three years of a budget that
has been carried every month is already further than anybody has checked
by hand, and an unbounded walk over a corrupt chain would hang a screen."""

PAGE: Final = 500
ROW_CAP: Final = 20_000
"""One month of days is fetched in pages. The cap is a refusal to build a
calendar cell holding twenty thousand rows rather than a silent truncation
- see `month_rows`."""

SUNDAY: Final = 6
"""`date.weekday()` numbers Monday 0 and Sunday 6. The week starts on
Sunday here because this application's first locale is Israel."""

SEVERITIES: Final = ("critical", "serious", "warning")
"""Loudest first, which is the order the attention list is read in."""


class FigureError(ValueError):
    """A figure cannot be worked out from what is in the database."""


# ---------------------------------------------------------------------------
# A number and the rows behind it
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Drill:
    """One figure on one screen, and the transactions it came from.

    `amount` is signed exactly as the ledger is: spending is negative.
    Screens that want "₪8,420 spent" format `magnitude`; nothing converts
    the sign away before the arithmetic is done.
    """

    label: str
    amount: Money
    filters: TransactionFilter | None = None
    caption: str = ""
    sums_its_rows: bool = True
    """True when `amount` is the sum of everything `filters` finds, which
    is the invariant a test asserts for every such element on all three
    screens. False for a derived figure - a projected balance, what is
    left of a budget - where the click still goes to the rows that figure
    was reasoned from, but the two are not the same number."""

    @property
    def magnitude(self) -> Money:
        return abs(self.amount)

    @property
    def is_drillable(self) -> bool:
        return self.filters is not None


# ---------------------------------------------------------------------------
# Filters: what a click asks the transactions screen for
# ---------------------------------------------------------------------------


def spending_filter(
    period: Period,
    *,
    category_ids: tuple[int, ...] | None = None,
    account_ids: tuple[int, ...] | None = None,
    basis: DateBasis = SPENDING_BASIS,
) -> TransactionFilter:
    """Money that left, in a period. Transfers are not spending."""
    return TransactionFilter(
        period=period,
        date_basis=basis,
        category_ids=category_ids,
        account_ids=account_ids,
        amount_max=OUTGOING_MAX,
        include_transfers=False,
    )


def income_filter(
    period: Period,
    *,
    account_ids: tuple[int, ...] | None = None,
    basis: DateBasis = SPENDING_BASIS,
) -> TransactionFilter:
    return TransactionFilter(
        period=period,
        date_basis=basis,
        account_ids=account_ids,
        amount_min=INCOMING_MIN,
        include_transfers=False,
    )


def movement_filter(
    period: Period,
    *,
    account_ids: tuple[int, ...] | None = None,
    basis: DateBasis = CASH_BASIS,
) -> TransactionFilter:
    """Everything that moves cash, transfers included.

    A transfer is not spending, but it certainly leaves the account, so a
    running balance that excluded it would be wrong on exactly the days a
    person most wants it right.

    `basis` is which date the period is read against. It is an argument
    rather than a constant because the calendar asks both questions now:
    when the money leaves, and when the thing was bought.
    """
    return TransactionFilter(
        period=period,
        date_basis=basis,
        account_ids=account_ids,
        include_transfers=True,
    )


def day_filter(
    on: date,
    *,
    account_ids: tuple[int, ...] | None = None,
    basis: DateBasis = CASH_BASIS,
) -> TransactionFilter:
    return movement_filter(Period(on, on), account_ids=account_ids, basis=basis)


# ---------------------------------------------------------------------------
# Accounts
# ---------------------------------------------------------------------------


def cash_account_ids(repos: Repositories) -> tuple[int, ...]:
    """The accounts a running balance runs over.

    **And every account, for somebody who has no cash account at all.**
    The strict answer - checking, savings and cash, never a card - is
    the right one for a ledger that holds a bank account: a card
    purchase is not cash leaving, the monthly debit from the bank is,
    and that debit is a row of the bank's own. But for a person whose
    only account is a credit card the strict answer is an empty tuple,
    and an empty tuple is what made "when it leaves my account" draw an
    empty month under a balance of zero, while the card's charge - the
    one number on the screen they actually wanted - was nowhere.

    So when there is no cash account the card is treated as the place
    the money leaves from, which for that person it is. Its rows are
    charge-dated, `AccountRepository.balance` reads `charge_date`, and
    the running balance therefore falls on the day the card is charged
    and by the amount it is charged. Nothing is invented and no figure
    is counted twice.

    A ledger that has both a bank account and a card still gets only
    the bank, and the card's monthly debit still has to be a real row
    before it can appear. That remains the open gap S30 records - this
    is not a fix for it, it is a fix for the ledger that has no bank
    account to put such a row in.
    """
    accounts = repos.accounts.list_all()
    cash = tuple(
        account.id for account in accounts if account.kind in CASH_KINDS and account.id is not None
    )
    if cash:
        return cash
    return tuple(account.id for account in accounts if account.id is not None)


def every_account_id(repos: Repositories) -> tuple[int, ...]:
    """Every account there is, cards included.

    What the spending calendar runs over. A card purchase belongs on the
    day it was made even though no cash moved that day, and leaving cards
    out is why somebody whose only account is a credit card opened the
    calendar and found it blank.
    """
    return tuple(account.id for account in repos.accounts.list_all() if account.id is not None)


def cash_balance(repos: Repositories, as_of: date) -> Money:
    """What is in the cash accounts on a day, known future charges included."""
    total = Money.zero()
    for account_id in cash_account_ids(repos):
        total = total + repos.accounts.balance(account_id, as_of=as_of)
    return total


def net_worth_at(repos: Repositories, as_of: date) -> Money:
    """Assets less liabilities, from the balances the ledger implies.

    A card's purchases are negative amounts, so summing every account's
    balance already subtracts what is owed. What this does not yet know
    about is an installment plan's unbilled remainder, which is S35's and
    is recorded as an open gap.
    """
    total = Money.zero()
    for account in repos.accounts.list_all(include_closed=True):
        if account.id is None:  # pragma: no cover - a stored account has an id
            continue
        total = total + repos.accounts.balance(account.id, as_of=as_of)
    return total


def net_worth_months(repos: Repositories, *, months: int, ending: date) -> list[tuple[date, Money]]:
    """Net worth at the end of each of the last `months` months."""
    if months < 1:
        raise FigureError("a history needs at least one month")
    span = Period.last_months(months, ending=ending)
    return [
        (month_end_of(start), net_worth_at(repos, month_end_of(start)))
        for start in span.iter_months()
    ]


def month_end_of(start: date) -> date:
    return date(start.year, start.month, days_in_month(start.year, start.month))


# ---------------------------------------------------------------------------
# Totals
# ---------------------------------------------------------------------------


def spent_in(
    repos: Repositories,
    period: Period,
    *,
    category_ids: tuple[int, ...] | None = None,
    account_ids: tuple[int, ...] | None = None,
    label: str = "Spent",
    caption: str = "",
) -> Drill:
    filters = spending_filter(period, category_ids=category_ids, account_ids=account_ids)
    return Drill(label, repos.transactions.total(filters), filters, caption)


def earned_in(
    repos: Repositories,
    period: Period,
    *,
    account_ids: tuple[int, ...] | None = None,
    label: str = "Income",
    caption: str = "",
) -> Drill:
    filters = income_filter(period, account_ids=account_ids)
    return Drill(label, repos.transactions.total(filters), filters, caption)


def month_rows(repos: Repositories, filters: TransactionFilter) -> Iterator[Transaction]:
    """Every transaction a filter finds, in pages.

    `page` is deliberately one screenful, and a month of days needs all of
    them. The cap is a refusal rather than a truncation: a calendar that
    quietly dropped the last eight thousand rows would show a running
    balance that was wrong and looked fine.
    """
    offset = 0
    while True:
        rows = repos.transactions.page(filters, limit=PAGE, offset=offset, descending=False)
        yield from rows
        if len(rows) < PAGE:
            return
        offset += PAGE
        if offset >= ROW_CAP:
            raise FigureError(
                f"more than {ROW_CAP} transactions in this period. "
                "A calendar cannot show them one to a day; narrow the accounts first"
            )


# ---------------------------------------------------------------------------
# Budgets, caps mode
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class BudgetRow:
    """One category: what was meant, what went, and what came forward."""

    category_id: int
    name: str
    spent: Drill
    budgeted: Money
    carried_in: Money = field(default_factory=Money.zero)
    rollover: bool = False

    @property
    def allowance(self) -> Money:
        """The cap plus whatever last month left behind."""
        return self.budgeted + self.carried_in

    @property
    def available(self) -> Money:
        """What is left. Negative means over."""
        return self.allowance - self.spent.magnitude

    @property
    def has_budget(self) -> bool:
        return not self.budgeted.is_zero

    @property
    def is_over(self) -> bool:
        return self.available.is_negative


def budget_index(repos: Repositories, period_start: date) -> dict[int, Budget]:
    return {
        budget.category_id: budget
        for budget in repos.budgets.for_period(BudgetPeriod.MONTH, month_start(period_start))
    }


def rollover_into(
    repos: Repositories, category_id: int, period: Period, *, limit: int = ROLLOVER_LIMIT
) -> Money:
    """What the months before this one left in this category's envelope.

    The chain is walked backwards to the first month that is either
    unbudgeted or not set to roll over, and then replayed forwards, so
    editing a past month changes every month after it without anything
    being cached. S28 will want the same walk with a cache in front of it;
    the arithmetic is the part that has to be right first.
    """
    history: list[tuple[date, Budget]] = []
    cursor = add_months(period.start, -1)
    while len(history) < limit:
        budget = budget_index(repos, cursor).get(category_id)
        if budget is None or not budget.rollover:
            break
        history.append((cursor, budget))
        cursor = add_months(cursor, -1)

    carried = Money.zero()
    for start, budget in reversed(history):
        month = Period.of_month(start.year, start.month)
        spent = spent_in(repos, month, category_ids=(category_id,)).magnitude
        carried = budget.amount + carried - spent
    return carried


def budget_rows(repos: Repositories, period: Period) -> list[BudgetRow]:
    """One row per category with a budget or a spend this period.

    Ordered by what is left, tightest first: a budget screen is read to
    find the row that is about to be a problem, and a screen ordered by
    category name makes that row somewhere in the middle.
    """
    budgets = budget_index(repos, period.start)
    names = {
        category.id: category.name
        for category in repos.categories.list_all()
        if category.id is not None and category.kind is CategoryKind.EXPENSE
    }
    totals = {
        total.category_id: total
        for total in repos.transactions.totals_by_category(spending_filter(period))
        if total.category_id is not None
    }

    rows = [
        BudgetRow(
            category_id=category_id,
            name=name,
            spent=spent_in(repos, period, category_ids=(category_id,), label=name),
            budgeted=budgets[category_id].amount if category_id in budgets else Money.zero(),
            carried_in=(
                rollover_into(repos, category_id, period)
                if category_id in budgets and budgets[category_id].rollover
                else Money.zero()
            ),
            rollover=category_id in budgets and budgets[category_id].rollover,
        )
        for category_id, name in names.items()
        if category_id in budgets or category_id in totals
    ]
    return sorted(rows, key=lambda row: (row.available.agorot, row.name))


def elapsed_fraction(period: Period, today: date) -> float:
    """How much of the period has gone, for the meter's target tick.

    A float, and deliberately: this is a position on a bar, not an amount.
    Clamped at both ends so that looking at last month shows a full bar
    rather than a tick off the right-hand edge.
    """
    if today < period.start:
        return 0.0
    if today >= period.end:
        return 1.0
    return ((today - period.start).days + 1) / period.days


# ---------------------------------------------------------------------------
# Budgets, envelope mode
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Envelope:
    category_id: int
    name: str
    assigned: Money


@dataclass(frozen=True, slots=True)
class Assignment:
    """Zero-based assignment: every shekel of income has a job.

    `assigned + unassigned == income` is true by construction, because
    `unassigned` is a subtraction rather than a second number somebody
    keeps in step. That is the arithmetic S28's acceptance criterion names.
    """

    income: Money
    envelopes: tuple[Envelope, ...] = ()

    @property
    def assigned(self) -> Money:
        return sum((envelope.assigned for envelope in self.envelopes), Money.zero())

    @property
    def unassigned(self) -> Money:
        return self.income - self.assigned

    @property
    def is_balanced(self) -> bool:
        return self.unassigned.is_zero

    @property
    def state(self) -> str | None:
        if self.is_balanced:
            return "good"
        return "critical" if self.unassigned.is_negative else "warning"

    @property
    def sentence(self) -> str:
        if self.is_balanced:
            return "Every shekel is assigned."
        amount = abs(self.unassigned).format()
        if self.unassigned.is_negative:
            return f"{amount} more is assigned than came in."
        return f"{amount} still to assign."

    def with_assignment(self, category_id: int, amount: Money) -> Assignment:
        """The same assignment with one envelope changed or added."""
        found = False
        envelopes: list[Envelope] = []
        for envelope in self.envelopes:
            if envelope.category_id == category_id:
                envelopes.append(Envelope(category_id, envelope.name, amount))
                found = True
            else:
                envelopes.append(envelope)
        if not found:
            raise FigureError(f"there is no envelope for category {category_id}")
        return Assignment(self.income, tuple(envelopes))


def assignment_for(repos: Repositories, period: Period, rows: Sequence[BudgetRow]) -> Assignment:
    """The envelope header: this period's income against its budgets.

    The starting assignment is whatever the caps already say, so switching
    a budget from caps to envelopes does not throw the work away.
    """
    income = earned_in(repos, period).amount
    return Assignment(
        income,
        tuple(Envelope(row.category_id, row.name, row.budgeted) for row in rows),
    )


# ---------------------------------------------------------------------------
# The three hero figures
# ---------------------------------------------------------------------------

BOUND_BY_BUDGET: Final = "budget"
BOUND_BY_BALANCE: Final = "balance"

PROJECTED: Final = "projected"
NOTHING_BUDGETED: Final = "no budget set"
UNCATEGORISED: Final = "Uncategorised"


@dataclass(frozen=True, slots=True)
class Hero:
    """What the Overview answers in five seconds."""

    safe_to_spend: Drill
    end_of_month: Drill
    spent: Drill
    budgeted: Money
    bound_by: str

    @property
    def figures(self) -> tuple[Drill, ...]:
        return (self.safe_to_spend, self.end_of_month, self.spent)


def human_day(value: date) -> str:
    """`1 Jan`, the way the mock-up in docs/DESIGN.md section 8 writes it."""
    return f"{value.day} {value.strftime('%b')}"


def hero_figures(repos: Repositories, period: Period, today: date) -> Hero:
    """Safe to spend, the projected balance, and the month's spending.

    **Safe to spend is the smaller of two honest answers.** What is left of
    the budget is one; what will actually still be in the account at the
    end of the period is the other. Money is only safe to spend if it is
    both unbudgeted and there, so the figure is the lesser, floored at
    zero, and `bound_by` says which of the two decided it - because "you
    have ₪2,340 left" and "you have ₪2,340 in the bank" are different
    pieces of news and the caption should not pretend otherwise.
    """
    spent = spent_in(repos, period, label="Spent this month")
    # Only the budgeted categories decide what is left of the budget.
    # Subtracting every expense from the budget total would charge the
    # rent nobody budgeted for against the grocery envelope, and a
    # half-budgeted database would show "safe to spend: nothing" for ever.
    # Spending that is outside the budget is caught by the other bound,
    # which is the whole reason there are two.
    rows = [row for row in budget_rows(repos, period) if row.has_budget]
    budgeted = sum((row.allowance for row in rows), Money.zero())
    remaining = sum((row.available for row in rows), Money.zero())
    spent = replace(
        spent,
        caption=tr(NOTHING_BUDGETED) if budgeted.is_zero else f"of {budgeted.format()} budgeted",
    )
    projected = cash_balance(repos, period.end)

    bound_by = tr(BOUND_BY_BALANCE) if projected < remaining else tr(BOUND_BY_BUDGET)
    safe = max(Money.zero(), min(remaining, projected))
    until = f"until {human_day(period.end + timedelta(days=1))}"

    return Hero(
        safe_to_spend=Drill(
            "Safe to spend",
            safe,
            spending_filter(period),
            until
            if bound_by == tr(BOUND_BY_BUDGET)
            else f"{until} - your balance, not your budget",
            sums_its_rows=False,
        ),
        end_of_month=Drill(
            "End of month",
            projected,
            movement_filter(Period(today, period.end), account_ids=cash_account_ids(repos)),
            tr(PROJECTED),
            sums_its_rows=False,
        ),
        spent=spent,
        budgeted=budgeted,
        bound_by=bound_by,
    )


def category_drills(repos: Repositories, period: Period, *, limit: int = 8) -> list[Drill]:
    """This month by category, biggest first, for the Overview's bars.

    **Uncategorised spending is a bar, not a silence.** It is usually the
    largest thing on the screen in the week after an import, and a chart
    titled "this month by category" that quietly left it out would be
    saying the month was smaller than it was.
    """
    totals = [
        total
        for total in repos.transactions.totals_by_category(spending_filter(period))
        if total.total.is_negative
    ]
    totals.sort(key=lambda total: total.total.agorot)
    return [
        Drill(
            total.category_name or tr(UNCATEGORISED),
            total.total,
            (
                spending_filter(period, category_ids=(total.category_id,))
                if total.category_id is not None
                else replace(spending_filter(period), only_uncategorised=True)
            ),
        )
        for total in totals[:limit]
    ]


def coming_up(
    repos: Repositories, *, after: date, until: date, limit: int = 5
) -> list[tuple[date, Drill]]:
    """The next few dated movements, soonest first.

    Everything here is already in the ledger: an Israeli card purchase
    carries a charge date in the future, and an installment carries one
    per payment. What is missing is the recurring bill nobody has imported
    yet, which is S30's and is recorded as an open gap.
    """
    if until < after:
        return []
    filters = movement_filter(Period(after, until), account_ids=cash_account_ids(repos))
    rows = repos.transactions.page(filters, limit=limit, descending=False)
    return [
        (
            row.charge_date,
            # One row's amount, but a filter for the whole day: there is no
            # way to ask for a single transaction by id, and two things due
            # on the same day would make a claim to be a sum false. The
            # click still lands on the day the row is on.
            Drill(
                row.merchant_raw,
                row.amount,
                day_filter(row.charge_date),
                sums_its_rows=False,
            ),
        )
        for row in rows
    ]


# ---------------------------------------------------------------------------
# The calendar
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class DayItem:
    transaction_id: int | None
    name: str
    amount: Money


@dataclass(frozen=True, slots=True)
class Day:
    """One cell: what happens, and what the balance is afterwards."""

    on: date
    opening: Money
    items: tuple[DayItem, ...]
    filters: TransactionFilter
    tracks_balance: bool = True
    """Whether `closing` is a running cash balance or only this day's own
    movement.

    On the spending basis it is the latter, and that is not a shortcut.
    A purchase made today on a credit card moves no cash today - the card
    is debited weeks later - so a balance carried from day to day across
    purchase dates would be arithmetic about nothing, and a day marked as
    going negative would be marked for no reason. `False` says: this
    number is what happened on this day, not what is left afterwards.
    """

    @property
    def movement(self) -> Money:
        return sum((item.amount for item in self.items), Money.zero())

    @property
    def closing(self) -> Money:
        return self.opening + self.movement

    @property
    def goes_negative(self) -> bool:
        return self.tracks_balance and self.closing.is_negative

    @property
    def has_items(self) -> bool:
        return bool(self.items)


def calendar_days(
    repos: Repositories,
    period: Period,
    *,
    account_ids: tuple[int, ...] | None = None,
    basis: DateBasis = CASH_BASIS,
) -> list[Day]:
    """Every day of the period with what happened on it.

    Two questions, and the caller says which. On `CASH_BASIS` this is a
    cash-flow calendar: rows from the accounts that hold cash, placed on
    the day the money leaves, under a balance carried forward. The
    opening balance is the cash position on the day before the period
    starts, so the last day's closing balance is the same number
    `cash_balance` gives for the end of the period - the identity S32's
    acceptance criterion asks for, asserted as a test rather than left as
    an intention.

    On `SPENDING_BASIS` it is a different calendar: rows from every
    account, cards included, placed on the day of the purchase, with each
    day showing its own total and no balance carried between them. That
    basis exists because the first real user of this application has one
    account and it is a credit card. The cash calendar had nothing to
    draw for them, and was right to have nothing - a card purchase is not
    cash leaving an account - but a screen that is correct and empty is
    still a screen that does not answer the question they came with.

    The cash basis has since been given the same courtesy, in
    `cash_account_ids` rather than here: with no cash account to run
    over, it runs over the card, charge-dated. The two bases now differ
    for that person in the date they read and the balance they carry -
    which is what their names say - rather than in whether they show
    anything at all.
    """
    tracks_balance = basis == CASH_BASIS
    if account_ids is not None:
        accounts = account_ids
    elif tracks_balance:
        accounts = cash_account_ids(repos)
    else:
        accounts = every_account_id(repos)

    by_day: dict[date, list[DayItem]] = {}
    for row in month_rows(repos, movement_filter(period, account_ids=accounts, basis=basis)):
        on = row.charge_date if tracks_balance else row.purchase_date
        by_day.setdefault(on, []).append(DayItem(row.id, row.merchant_raw, row.amount))

    balance = (
        cash_balance(repos, period.start - timedelta(days=1)) if tracks_balance else Money.zero()
    )
    days: list[Day] = []
    for on in period.iter_days():
        day = Day(
            on,
            balance,
            tuple(by_day.get(on, ())),
            day_filter(on, account_ids=accounts, basis=basis),
            tracks_balance=tracks_balance,
        )
        days.append(day)
        if tracks_balance:
            balance = day.closing
    return days


def weeks_of(period: Period, *, first_weekday: int = SUNDAY) -> list[tuple[date | None, ...]]:
    """The month laid out as rows of seven, padded with `None`.

    Padding rather than borrowing the neighbouring month's days: a cell
    showing 30 November inside December would carry a running balance from
    a different month's arithmetic, and the one thing this grid must not
    do is put a number under the wrong date.
    """
    days = list(period.iter_days())
    lead = (days[0].weekday() - first_weekday) % 7
    cells: list[date | None] = [None] * lead + list(days)
    while len(cells) % 7:
        cells.append(None)
    return [tuple(cells[index : index + 7]) for index in range(0, len(cells), 7)]


def weekday_names(*, first_weekday: int = SUNDAY) -> tuple[str, ...]:
    monday = date(2024, 1, 1)
    return tuple(
        (monday + timedelta(days=(first_weekday + offset) % 7)).strftime("%a")
        for offset in range(7)
    )


# ---------------------------------------------------------------------------
# Attention
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Attention:
    """Something that needs a decision, and the action that settles it.

    The shape is S33's: kind, severity, explanation, the amount involved
    and a resolving action. It is declared here so the Overview has
    something to render and something to be tested against; when
    `core/alerts.py` exists this becomes the adapter between its alerts
    and this list, and the screen does not change.
    """

    kind: str
    severity: str
    sentence: str
    detail: str = ""
    """The longer form, for the tooltip. The sentence is one line in a
    list of lines and has to stand on its own; this is where the figures
    behind it go."""

    action: str = "Review"
    amount: Money | None = None
    filters: TransactionFilter | None = None

    def __post_init__(self) -> None:
        if self.severity not in SEVERITIES:
            raise FigureError(f"severity must be one of {SEVERITIES}, got {self.severity!r}")

    @property
    def glyph(self) -> str:
        """Never colour alone (docs/DESIGN.md section 6)."""
        return chr(0x26A0) if self.severity != "critical" else chr(0x2716)


class AttentionSource(Protocol):
    """What S33's alert service will be, seen from this screen."""

    def attention(self) -> Sequence[Attention]: ...


def by_severity(items: Sequence[Attention]) -> list[Attention]:
    """Loudest first, and stable inside each severity."""
    return sorted(items, key=lambda item: SEVERITIES.index(item.severity))


def grouped_by_kind(items: Sequence[Attention]) -> list[tuple[str, list[Attention]]]:
    """Kinds in the order their loudest member appears."""
    order: list[str] = []
    groups: dict[str, list[Attention]] = {}
    for item in by_severity(items):
        if item.kind not in groups:
            order.append(item.kind)
            groups[item.kind] = []
        groups[item.kind].append(item)
    return [(kind, groups[kind]) for kind in order]


__all__ = [
    "BOUND_BY_BALANCE",
    "BOUND_BY_BUDGET",
    "CASH_BASIS",
    "CASH_KINDS",
    "INCOMING_MIN",
    "NOTHING_BUDGETED",
    "OUTGOING_MAX",
    "PROJECTED",
    "ROLLOVER_LIMIT",
    "ROW_CAP",
    "SEVERITIES",
    "SPENDING_BASIS",
    "SUNDAY",
    "UNCATEGORISED",
    "Assignment",
    "Attention",
    "AttentionSource",
    "BudgetRow",
    "Day",
    "DayItem",
    "Drill",
    "Envelope",
    "FigureError",
    "Hero",
    "assignment_for",
    "budget_index",
    "budget_rows",
    "by_severity",
    "calendar_days",
    "cash_account_ids",
    "cash_balance",
    "category_drills",
    "coming_up",
    "day_filter",
    "earned_in",
    "elapsed_fraction",
    "every_account_id",
    "grouped_by_kind",
    "hero_figures",
    "human_day",
    "income_filter",
    "month_end_of",
    "month_rows",
    "movement_filter",
    "net_worth_at",
    "net_worth_months",
    "rollover_into",
    "spending_filter",
    "spent_in",
    "weekday_names",
    "weeks_of",
]
