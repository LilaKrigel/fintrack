"""What you own less what you owe, on a day, and how it has moved.

Net worth is the only figure in this application that is about the
whole of somebody's situation rather than a month of it, and it is the
one most often quoted wrong. The usual mistake is to add up the
accounts: that counts a credit card's balance as money you have, and a
card with 8,000 on it then makes you richer than a card with nothing
on it.

**So the sign of every account is decided by its kind, not by its
balance.** A card, a loan and an overdraft are liabilities whatever
number is sitting in them, and `net_worth == assets - liabilities` is
true by construction because `assets` and `liabilities` are two
filtered sums of one list rather than two numbers kept in step. That
is the acceptance criterion of this package, and it holds at every
sampled point for the same reason it holds at one.

**Installments are a liability the accounts do not show.** Four
payments left on a 2,000 sofa is 2,000 the household owes, and the
card balance only knows about the instalments already charged. Leaving
them out makes a person look better off than they are at precisely the
moment they are not, so what remains on every open plan is a line of
its own.

**An account contributes nothing before it existed.** A history that
carried this month's savings account back through last year would show
a jump the day it was opened and a flat line before it - both of them
fiction. So an account begins on its opening date and not before.

**Nothing here guesses at a price.** Property and investments are
worth what somebody has said they are worth. S37 owns holdings and
prices; this module takes a balance per account and adds it up.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Final

from fintrack.core.dates import Period, add_months, month_end, month_start
from fintrack.core.installments import Plan
from fintrack.core.models import Account, AccountKind, Transaction
from fintrack.core.money import Money

INSTALLMENTS: Final = "Instalments outstanding"
MAX_SAMPLES: Final = 600
"""Fifty years of months. A limit rather than an unbounded loop."""


class NetWorthError(ValueError):
    """A balance sheet that cannot be built as asked."""


# ---------------------------------------------------------------------------
# What an account is worth on a day
# ---------------------------------------------------------------------------


def balance_at(account: Account, transactions: Iterable[Transaction], as_of: date) -> Money:
    """The account's own balance on a day, by charge date.

    Charge dates, because a balance sheet is about money that has
    moved: a card purchase made in November and debited in December is
    not on the statement until December, and neither is it on the
    balance.
    """
    total = account.opening_balance
    for row in transactions:
        if row.account_id != account.id:
            continue
        if row.charge_date > as_of:
            continue
        total = total + row.amount
    return total


def existed_on(account: Account, as_of: date) -> bool:
    """Whether this account was open on a day.

    An account contributes nothing before its opening date - a history
    that carried today's savings back through last year would show a
    jump on the day it was opened and a flat line before it, and both
    halves of that are fiction.
    """
    return as_of >= account.opening_date


@dataclass(frozen=True, slots=True)
class Holding:
    """One account on one day, and which side of the sheet it is on."""

    account_id: int
    name: str
    kind: AccountKind
    balance: Money
    """Signed as the ledger holds it. A card with 8,000 owed on it has
    a balance of -8,000 and is a liability of 8,000."""

    @property
    def is_liability(self) -> bool:
        """Decided by the kind, never by the number.

        A current account that is 500 overdrawn is still an asset
        account holding a negative amount, and a card that happens to
        be in credit is still a card. Reading the sign instead would
        move an account from one side of the sheet to the other when
        it crossed zero, and a balance sheet that reshuffles itself is
        not a balance sheet.
        """
        return self.kind.is_liability

    @property
    def asset_value(self) -> Money:
        return Money.zero() if self.is_liability else self.balance

    @property
    def liability_value(self) -> Money:
        """What is owed on this account: the balance, sign flipped.

        Positive in the ordinary case, because a card holds what is
        owed on it as a negative balance.

        **Negative when the card is in credit**, and deliberately so.
        An earlier version of this line claimed "a card in credit owes
        nothing" and the code never agreed with it; had the code been
        changed to match, a card you have overpaid would have dropped
        off the sheet entirely, taking real money with it. It is owed
        to you rather than by you, so it belongs on this side with the
        other sign, and `net_worth` subtracting it adds it back.

        The cost of that choice is a liabilities panel that can show a
        minus, which reads as a defect to anyone who has not been told
        this. `ui/help.py` tells them.
        """
        return -self.balance if self.is_liability else Money.zero()

    @property
    def contribution(self) -> Money:
        """What this account adds to net worth, signed.

        The same number either way round - an asset's balance, or
        minus a liability's - which is what makes the sheet add up
        however the two are filtered.
        """
        return self.asset_value - self.liability_value


def holdings_at(
    accounts: Iterable[Account],
    transactions: Sequence[Transaction],
    as_of: date,
    *,
    include_closed: bool = True,
) -> list[Holding]:
    """Every account that existed on a day, with its balance.

    Closed accounts are included by default, because a balance sheet
    for last March has to show the account that was open last March.
    """
    found = [
        Holding(
            account_id=account.id,
            name=account.name,
            kind=account.kind,
            balance=balance_at(account, transactions, as_of),
        )
        for account in accounts
        if account.id is not None
        and existed_on(account, as_of)
        and (include_closed or not account.is_closed)
    ]
    return sorted(found, key=lambda item: (item.is_liability, -item.balance.agorot, item.name))


# ---------------------------------------------------------------------------
# Installments
# ---------------------------------------------------------------------------


def installments_owed(plans: Iterable[Plan], as_of: date) -> Money:
    """What is still to be charged on every open payments plan.

    Positive: a debt. The card balance knows only about the
    instalments already taken, so a sofa with four payments left is
    money owed that no account shows.
    """
    # No guard for a settled plan: `remaining_at` reports nothing
    # owed on one, and adding nothing was indistinguishable from
    # skipping it.
    return sum((abs(plan.remaining_at(as_of).amount) for plan in plans), Money.zero())


# ---------------------------------------------------------------------------
# The sheet
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class BalanceSheet:
    """One day: what is owned, what is owed, and the difference."""

    as_of: date
    holdings: tuple[Holding, ...] = ()
    installments: Money = field(default_factory=Money.zero)
    """Outstanding payments plans, as a positive debt."""

    @property
    def assets(self) -> Money:
        return sum((item.asset_value for item in self.holdings), Money.zero())

    @property
    def liabilities(self) -> Money:
        """Positive: everything owed, accounts and plans together."""
        return (
            sum((item.liability_value for item in self.holdings), Money.zero()) + self.installments
        )

    @property
    def net_worth(self) -> Money:
        """Assets less liabilities.

        Two filtered sums of one list rather than two numbers kept in
        step, which is why this cannot drift.
        """
        return self.assets - self.liabilities

    @property
    def is_solvent(self) -> bool:
        return not self.net_worth.is_negative

    def side(self, *, liabilities: bool) -> tuple[Holding, ...]:
        return tuple(item for item in self.holdings if item.is_liability is liabilities)

    @property
    def lines(self) -> list[tuple[str, Money]]:
        """Every line of the sheet, for showing or for checking.

        Includes the instalment line, so that adding this up gives the
        net worth and a screen never has to remember the extra one.
        """
        found = [(item.name, item.contribution) for item in self.holdings]
        if not self.installments.is_zero:
            found.append((INSTALLMENTS, -self.installments))
        return found

    # There is no `adds_up` here, and S34's `Report` has one. The
    # difference is that a `Line` stores an amount *beside* the parts
    # it came from and can therefore disagree with them, while
    # everything on this sheet - assets, liabilities, net worth and
    # the lines - is derived from `holdings` in the same pass. A
    # self-check would have been a tautology, which is a test that
    # cannot fail dressed as a guarantee.


def balance_sheet(
    accounts: Iterable[Account],
    transactions: Sequence[Transaction],
    as_of: date,
    *,
    plans: Iterable[Plan] = (),
    include_closed: bool = True,
) -> BalanceSheet:
    return BalanceSheet(
        as_of=as_of,
        holdings=tuple(holdings_at(accounts, transactions, as_of, include_closed=include_closed)),
        installments=installments_owed(plans, as_of),
    )


# ---------------------------------------------------------------------------
# History
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Point:
    """Net worth on one sampled day."""

    when: date
    assets: Money
    liabilities: Money

    @property
    def net_worth(self) -> Money:
        return self.assets - self.liabilities


def month_ends(period: Period) -> list[date]:
    """The last day of every month the period touches.

    The sampling a net-worth chart wants: monthly, on a day that
    exists in every month, and ending on the period's own end rather
    than running past it.
    """
    found: list[date] = []
    cursor = month_start(period.start)
    while True:
        if len(found) > MAX_SAMPLES:
            raise NetWorthError(f"more than {MAX_SAMPLES} samples is more chart than this is")
        when = min(month_end(cursor), period.end)
        found.append(when)
        if when >= period.end:
            return found
        cursor = add_months(cursor, 1)


def history(
    accounts: Iterable[Account],
    transactions: Sequence[Transaction],
    period: Period,
    *,
    plans: Iterable[Plan] = (),
) -> list[Point]:
    """Net worth at the end of every month in a range.

    Each point is a whole balance sheet rather than a running sum, so
    an account opened in the middle of the range appears when it was
    opened and not before, and nothing has to be invalidated when a
    past transaction changes.
    """
    kept = list(accounts)
    kept_plans = list(plans)
    found: list[Point] = []
    for when in month_ends(period):
        sheet = balance_sheet(kept, transactions, when, plans=kept_plans)
        found.append(Point(when, sheet.assets, sheet.liabilities))
    return found


def change_over(points: Sequence[Point]) -> Money:
    """How much net worth moved across a history."""
    if len(points) < 2:
        return Money.zero()
    return points[-1].net_worth - points[0].net_worth


def lowest_point(points: Sequence[Point]) -> Point:
    if not points:
        raise NetWorthError("an empty history has no lowest point")
    return min(points, key=lambda point: point.net_worth.agorot)


__all__ = [
    "INSTALLMENTS",
    "MAX_SAMPLES",
    "BalanceSheet",
    "Holding",
    "NetWorthError",
    "Point",
    "balance_at",
    "balance_sheet",
    "change_over",
    "existed_on",
    "history",
    "holdings_at",
    "installments_owed",
    "lowest_point",
    "month_ends",
]
