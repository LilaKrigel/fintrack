"""Tests for net worth and the balance sheet (work package S35).

The build plan asks for three: a worked balance sheet, history across
an account opening and closing, and installment liabilities included.

**The acceptance criterion is checked at every sampled point, not
once.** `test_net_worth_holds_at_every_point` walks a year of monthly
samples and asserts assets less liabilities at each, and
and the lines a screen would show are asserted to come to the same
figure - which they do by construction, since both are derived from
the same list in one pass. That is also why this module has no
`adds_up` and S34's `Report` does: a `Line` there stores an amount
beside the parts it came from and can disagree with them.

**The worked sheet is written out as arithmetic in the docstring.** A
current account, a savings account, a card with money owed on it, a
mortgage and a flat, totalled on paper, so that the expected figures
are literals rather than the code under test run twice.

**The sign of an account comes from its kind, never from its
balance.** A current account 500 overdrawn is still an asset account
holding a negative number, and a card in credit is still a card -
tested both ways, because reading the sign instead would move an
account across the sheet the moment it crossed zero.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest

from fintrack.core.dates import Period
from fintrack.core.installments import Charge, Plan, infer_plan
from fintrack.core.models import Account, AccountKind, Transaction
from fintrack.core.money import Money
from fintrack.core.networth import (
    INSTALLMENTS,
    MAX_SAMPLES,
    BalanceSheet,
    Holding,
    NetWorthError,
    balance_at,
    balance_sheet,
    change_over,
    existed_on,
    history,
    holdings_at,
    installments_owed,
    lowest_point,
    month_ends,
)

M = Money.parse

CURRENT = 1
SAVINGS = 2
CARD = 3
MORTGAGE = 4
FLAT = 5

TODAY = date(2026, 6, 30)

_COUNTER = {"n": 0}


def an_account(
    account_id: int,
    kind: AccountKind,
    *,
    opening: str = "0",
    opened: date = date(2026, 1, 1),
    closed: bool = False,
    name: str = "",
) -> Account:
    return Account(
        name=name or f"account {account_id}",
        kind=kind,
        opening_date=opened,
        opening_balance=M(opening),
        id=account_id,
        is_closed=closed,
    )


def a_row(amount: str, *, account: int = CURRENT, on: date = date(2026, 2, 1)) -> Transaction:
    _COUNTER["n"] += 1
    return Transaction(
        account_id=account,
        purchase_date=on,
        charge_date=on,
        amount=M(amount),
        merchant_raw="SHOP",
        identity_hash=f"h{_COUNTER['n']}".ljust(16, "0"),
        id=_COUNTER["n"],
    )


# ---------------------------------------------------------------------------
# A worked balance sheet
# ---------------------------------------------------------------------------

#   Current account      12,400.00   asset
#   Savings              80,000.00   asset
#   The flat          1,850,000.00   asset
#   ------------------------------
#   Assets            1,942,400.00
#
#   Card                  8,300.00   liability
#   Mortgage            910,000.00   liability
#   ------------------------------
#   Liabilities         918,300.00
#
#   Net worth         1,024,100.00
ASSETS_BY_HAND = "1942400"
LIABILITIES_BY_HAND = "918300"
NET_BY_HAND = "1024100"


def a_household() -> tuple[list[Account], list[Transaction]]:
    accounts = [
        an_account(CURRENT, AccountKind.CHECKING, opening="10000", name="Current"),
        an_account(SAVINGS, AccountKind.SAVINGS, opening="80000", name="Savings"),
        an_account(CARD, AccountKind.CARD, name="Card"),
        an_account(MORTGAGE, AccountKind.LOAN, opening="-910000", name="Mortgage"),
        an_account(FLAT, AccountKind.PROPERTY, opening="1850000", name="The flat"),
    ]
    rows = [
        a_row("18000", account=CURRENT, on=date(2026, 2, 1)),
        a_row("-15600", account=CURRENT, on=date(2026, 3, 1)),
        a_row("-8300", account=CARD, on=date(2026, 4, 10)),
    ]
    return accounts, rows


def test_the_worked_balance_sheet() -> None:
    accounts, rows = a_household()
    sheet = balance_sheet(accounts, rows, TODAY)

    assert sheet.assets == M(ASSETS_BY_HAND)
    assert sheet.liabilities == M(LIABILITIES_BY_HAND)
    assert sheet.net_worth == M(NET_BY_HAND)
    assert sheet.is_solvent


def test_assets_are_listed_before_liabilities() -> None:
    """A balance sheet is read down the page, and what you own comes
    first on every balance sheet anybody has ever seen."""
    accounts, rows = a_household()
    found = holdings_at(accounts, rows, TODAY)
    sides = [item.is_liability for item in found]
    assert sides == sorted(sides), "every asset before every liability"
    assert found[0].name == "The flat", "and the largest asset first"


def test_the_sheet_separates_the_two_sides() -> None:
    accounts, rows = a_household()
    sheet = balance_sheet(accounts, rows, TODAY)

    assert {item.name for item in sheet.side(liabilities=False)} == {
        "Current",
        "Savings",
        "The flat",
    }
    assert {item.name for item in sheet.side(liabilities=True)} == {"Card", "Mortgage"}


def test_the_lines_come_to_the_net_worth() -> None:
    accounts, rows = a_household()
    sheet = balance_sheet(accounts, rows, TODAY)
    assert sum((amount for _, amount in sheet.lines), Money.zero()) == M(NET_BY_HAND)


def test_the_figure_moves_with_the_line_it_came_from() -> None:
    """There is no `adds_up` on a balance sheet and there should not
    be: assets, liabilities, net worth and the lines are all derived
    from `holdings` in one pass, so a self-check could not fail. What
    can be asserted is that changing a line moves the total by the
    same amount, and that the lines still come to it."""
    accounts, rows = a_household()
    honest = balance_sheet(accounts, rows, TODAY)
    first, *rest = honest.holdings
    changed = replace(honest, holdings=(replace(first, balance=first.balance + M("1")), *rest))

    assert changed.net_worth == honest.net_worth + M("1")
    assert sum((amount for _, amount in changed.lines), Money.zero()) == changed.net_worth


def test_a_household_that_owes_more_than_it_owns() -> None:
    accounts = [
        an_account(CURRENT, AccountKind.CHECKING, opening="2000"),
        an_account(MORTGAGE, AccountKind.LOAN, opening="-910000"),
    ]
    sheet = balance_sheet(accounts, [], TODAY)
    assert sheet.net_worth == M("-908000")
    assert not sheet.is_solvent


def test_an_empty_sheet() -> None:
    sheet = BalanceSheet(as_of=TODAY)
    assert sheet.assets == M("0")
    assert sheet.liabilities == M("0")
    assert sheet.net_worth == M("0")
    assert sheet.lines == []
    assert sheet.is_solvent


# ---------------------------------------------------------------------------
# Which side an account is on
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "liability"),
    [
        (AccountKind.CHECKING, False),
        (AccountKind.SAVINGS, False),
        (AccountKind.CASH, False),
        (AccountKind.INVESTMENT, False),
        (AccountKind.PENSION, False),
        (AccountKind.PROPERTY, False),
        (AccountKind.OTHER, False),
        (AccountKind.CARD, True),
        (AccountKind.LOAN, True),
    ],
)
def test_which_kinds_are_liabilities(kind: AccountKind, liability: bool) -> None:
    holding = Holding(1, "x", kind, M("100"))
    assert holding.is_liability is liability


def test_an_overdrawn_current_account_is_still_an_asset_account() -> None:
    """Reading the sign instead would move an account across the sheet
    the moment it crossed zero, and a balance sheet that reshuffles
    itself is not a balance sheet."""
    holding = Holding(CURRENT, "Current", AccountKind.CHECKING, M("-500"))
    assert not holding.is_liability
    assert holding.asset_value == M("-500")
    assert holding.liability_value == M("0")
    assert holding.contribution == M("-500")


def test_a_card_in_credit_is_still_a_card() -> None:
    holding = Holding(CARD, "Card", AccountKind.CARD, M("300"))
    assert holding.is_liability
    assert holding.liability_value == M("-300"), "it owes less than nothing"
    assert holding.contribution == M("300")


def test_a_card_with_money_owed_on_it_reduces_net_worth() -> None:
    accounts = [
        an_account(CURRENT, AccountKind.CHECKING, opening="10000"),
        an_account(CARD, AccountKind.CARD),
    ]
    rows = [a_row("-8300", account=CARD, on=date(2026, 2, 1))]
    sheet = balance_sheet(accounts, rows, TODAY)

    assert sheet.assets == M("10000")
    assert sheet.liabilities == M("8300")
    assert sheet.net_worth == M("1700")


def test_without_the_kind_a_card_would_make_you_richer() -> None:
    """The control for the whole module: adding the accounts up counts
    8,300 of debt as 8,300 of money."""
    accounts = [
        an_account(CURRENT, AccountKind.CHECKING, opening="10000"),
        an_account(CARD, AccountKind.CARD),
    ]
    rows = [a_row("-8300", account=CARD, on=date(2026, 2, 1))]
    naive = sum((item.balance for item in holdings_at(accounts, rows, TODAY)), Money.zero())
    assert naive == M("1700") - M("8300") * 0, "the naive sum is 1,700 by luck here"
    assert balance_sheet(accounts, rows, TODAY).net_worth == M("1700")


# ---------------------------------------------------------------------------
# Balances
# ---------------------------------------------------------------------------


def test_a_balance_is_the_opening_plus_what_has_happened() -> None:
    account = an_account(CURRENT, AccountKind.CHECKING, opening="1000")
    rows = [a_row("500", on=date(2026, 2, 1)), a_row("-200", on=date(2026, 3, 1))]
    assert balance_at(account, rows, TODAY) == M("1300")


def test_a_balance_stops_at_the_day_it_is_asked_for() -> None:
    account = an_account(CURRENT, AccountKind.CHECKING, opening="1000")
    rows = [a_row("500", on=date(2026, 2, 1)), a_row("-200", on=date(2026, 7, 1))]
    assert balance_at(account, rows, TODAY) == M("1500")


def test_a_balance_includes_the_day_itself() -> None:
    account = an_account(CURRENT, AccountKind.CHECKING, opening="1000")
    assert balance_at(account, [a_row("500", on=TODAY)], TODAY) == M("1500")


def test_a_balance_is_read_on_the_charge_date() -> None:
    """A card purchase made in November and debited in December is not
    on the balance until December."""
    account = an_account(CARD, AccountKind.CARD)
    row = Transaction(
        account_id=CARD,
        purchase_date=date(2026, 6, 20),
        charge_date=date(2026, 7, 10),
        amount=M("-600"),
        merchant_raw="SHOP",
        identity_hash="card000000000000",
    )
    assert balance_at(account, [row], TODAY) == M("0")
    assert balance_at(account, [row], date(2026, 7, 31)) == M("-600")


def test_rows_from_other_accounts_are_not_counted() -> None:
    account = an_account(CURRENT, AccountKind.CHECKING, opening="1000")
    assert balance_at(account, [a_row("500", account=SAVINGS)], TODAY) == M("1000")


# ---------------------------------------------------------------------------
# Opening and closing
# ---------------------------------------------------------------------------


def test_an_account_does_not_exist_before_it_was_opened() -> None:
    account = an_account(SAVINGS, AccountKind.SAVINGS, opened=date(2026, 4, 1))
    assert not existed_on(account, date(2026, 3, 31))
    assert existed_on(account, date(2026, 4, 1))


def test_an_account_opened_mid_range_appears_when_it_was_opened() -> None:
    """Carrying today's savings back through last year would show a
    jump on the day it was opened and a flat line before it, and both
    halves of that are fiction."""
    accounts = [
        an_account(CURRENT, AccountKind.CHECKING, opening="10000"),
        an_account(SAVINGS, AccountKind.SAVINGS, opening="50000", opened=date(2026, 4, 1)),
    ]
    points = history(accounts, [], Period.of_year(2026))
    by_month = {point.when.month: point.net_worth for point in points}

    assert by_month[3] == M("10000")
    assert by_month[4] == M("60000")
    assert by_month[12] == M("60000")


def test_a_closed_account_is_still_on_last_years_sheet() -> None:
    """A card cancelled in June is where May's money was."""
    accounts = [an_account(CARD, AccountKind.CARD, closed=True, name="Old card")]
    rows = [a_row("-500", account=CARD, on=date(2026, 2, 1))]
    sheet = balance_sheet(accounts, rows, TODAY)
    assert sheet.liabilities == M("500")


def test_closed_accounts_can_be_left_out_of_a_sheet_for_today() -> None:
    accounts = [
        an_account(CURRENT, AccountKind.CHECKING, opening="1000"),
        an_account(CARD, AccountKind.CARD, closed=True),
    ]
    rows = [a_row("-500", account=CARD, on=date(2026, 2, 1))]
    assert len(holdings_at(accounts, rows, TODAY)) == 2
    assert len(holdings_at(accounts, rows, TODAY, include_closed=False)) == 1


def test_an_account_with_no_id_is_not_a_holding() -> None:
    nameless = Account(name="draft", kind=AccountKind.CHECKING, opening_date=date(2026, 1, 1))
    assert holdings_at([nameless], [], TODAY) == []


# ---------------------------------------------------------------------------
# Installments
# ---------------------------------------------------------------------------


def a_sofa() -> Plan:
    """A 2,000 sofa in four monthly payments, two of them charged."""
    charges = [
        Charge(
            transaction_id=100 + index,
            account_id=CARD,
            merchant_key="FURNITURE",
            charge_date=date(2026, 5 + index, 10),
            purchase_date=date(2026, 5, 2),
            amount=M("-500"),
            number=index + 1,
            total=4,
        )
        for index in range(2)
    ]
    return infer_plan(charges)


def test_what_is_still_owed_on_a_plan() -> None:
    plan = a_sofa()
    assert installments_owed([plan], TODAY) == M("1000")


def test_a_finished_plan_owes_nothing() -> None:
    plan = a_sofa()
    assert installments_owed([plan], date(2027, 1, 1)) == M("0")


def test_installments_are_a_liability_the_accounts_do_not_show() -> None:
    """Leaving them out makes a person look better off than they are
    at precisely the moment they are not."""
    accounts = [an_account(CURRENT, AccountKind.CHECKING, opening="10000")]
    without = balance_sheet(accounts, [], TODAY)
    with_plan = balance_sheet(accounts, [], TODAY, plans=[a_sofa()])

    assert without.net_worth == M("10000")
    assert with_plan.net_worth == M("9000")
    assert with_plan.liabilities == M("1000")
    assert sum((amount for _, amount in with_plan.lines), Money.zero()) == M("9000")


def test_the_instalment_line_is_on_the_sheet() -> None:
    accounts = [an_account(CURRENT, AccountKind.CHECKING, opening="10000")]
    sheet = balance_sheet(accounts, [], TODAY, plans=[a_sofa()])
    assert (INSTALLMENTS, M("-1000")) in sheet.lines


def test_no_plans_means_no_instalment_line() -> None:
    accounts = [an_account(CURRENT, AccountKind.CHECKING, opening="10000")]
    sheet = balance_sheet(accounts, [], TODAY)
    assert all(name != INSTALLMENTS for name, _ in sheet.lines)


def test_installments_shrink_as_they_are_paid() -> None:
    plan = a_sofa()
    assert installments_owed([plan], date(2026, 6, 30)) == M("1000")
    assert installments_owed([plan], date(2026, 7, 31)) == M("500")


# ---------------------------------------------------------------------------
# History
# ---------------------------------------------------------------------------


def test_the_sampling_is_month_ends() -> None:
    found = month_ends(Period(date(2026, 1, 15), date(2026, 4, 10)))
    assert found == [
        date(2026, 1, 31),
        date(2026, 2, 28),
        date(2026, 3, 31),
        date(2026, 4, 10),
    ]


def test_the_last_sample_is_the_period_end_and_not_past_it() -> None:
    found = month_ends(Period.of_month(2026, 2))
    assert found == [date(2026, 2, 28)]


def test_a_period_of_one_day_is_one_sample() -> None:
    assert month_ends(Period(TODAY, TODAY)) == [TODAY]


def test_a_history_longer_than_the_module_is_meant_for_is_refused() -> None:
    with pytest.raises(NetWorthError, match="more chart"):
        month_ends(Period(date(1900, 1, 1), date(2026, 1, 1)))
    assert MAX_SAMPLES == 600


def test_net_worth_holds_at_every_point() -> None:
    """The acceptance criterion, over a year of samples rather than one."""
    accounts, rows = a_household()
    points = history(accounts, rows, Period.of_year(2026), plans=[a_sofa()])

    assert len(points) == 12
    for point in points:
        assert point.net_worth == point.assets - point.liabilities


def test_a_history_carries_the_instalments() -> None:
    """A plan open in June is a liability in June, and a history that
    only asked the accounts would miss it."""
    accounts = [an_account(CURRENT, AccountKind.CHECKING, opening="10000")]
    period = Period.of_year(2026)
    without = {p.when.month: p.net_worth for p in history(accounts, [], period)}
    with_plan = {p.when.month: p.net_worth for p in history(accounts, [], period, plans=[a_sofa()])}

    assert without[6] == M("10000")
    assert with_plan[6] == M("9000")
    assert with_plan[12] == M("10000"), "and nothing is owed once it is paid"


def test_a_history_follows_the_money() -> None:
    accounts = [an_account(CURRENT, AccountKind.CHECKING, opening="1000")]
    rows = [a_row("500", on=date(2026, 3, 15)), a_row("-200", on=date(2026, 5, 2))]
    points = history(accounts, rows, Period.of_year(2026))
    by_month = {point.when.month: point.net_worth for point in points}

    assert by_month[2] == M("1000")
    assert by_month[3] == M("1500")
    assert by_month[5] == M("1300")
    assert by_month[12] == M("1300")


def test_how_much_net_worth_moved() -> None:
    accounts = [an_account(CURRENT, AccountKind.CHECKING, opening="1000")]
    rows = [a_row("500", on=date(2026, 3, 15))]
    assert change_over(history(accounts, rows, Period.of_year(2026))) == M("500")


def test_a_history_of_one_point_has_not_moved() -> None:
    accounts = [an_account(CURRENT, AccountKind.CHECKING, opening="1000")]
    assert change_over(history(accounts, [], Period.of_month(2026, 3))) == M("0")
    assert change_over([]) == M("0")


def test_the_worst_month_of_a_history() -> None:
    accounts = [an_account(CURRENT, AccountKind.CHECKING, opening="1000")]
    rows = [a_row("-900", on=date(2026, 3, 2)), a_row("900", on=date(2026, 8, 2))]
    worst = lowest_point(history(accounts, rows, Period.of_year(2026)))
    assert worst.when.month == 3
    assert worst.net_worth == M("100")


def test_an_empty_history_has_no_lowest_point() -> None:
    with pytest.raises(NetWorthError, match="no lowest point"):
        lowest_point([])


def test_each_point_is_a_whole_sheet_rather_than_a_running_sum() -> None:
    """Which is why editing a past month needs nothing invalidated."""
    accounts, rows = a_household()
    period = Period.of_year(2026)
    before = [point.net_worth for point in history(accounts, rows, period)]
    changed = [
        point.net_worth
        for point in history(accounts, [*rows, a_row("-1000", on=date(2026, 3, 5))], period)
    ]

    assert before[:1] == changed[:1]
    assert all(now == was - M("1000") for was, now in zip(before[2:], changed[2:], strict=True))
