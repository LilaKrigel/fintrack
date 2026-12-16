"""Does the ledger agree with the statement, and if not, where did it stop?

The arithmetic is one line - opening balance plus everything since should be
what the bank says it is - and it is the only check in this application that
can prove the ledger is complete. Every other number here is self-consistent
by construction: a report adds up the rows it was given and is right about
those rows whether or not they are all the rows. Reconciliation is what
catches the rows that are not there.

So the useful output is not "off by 250". It is **where**. A gap with no range
attached is a message that makes the user distrust the whole application;
a gap that says "between the 12th and the 19th of November" is a message they
can act on, because that is the statement they go and re-import.

What makes the range possible is having more than one assertion. Two statements
with a clean stretch between them prove the ledger is complete across it, so
the problem is in the window that does not balance:

    gap(k) - gap(k-1) = what went wrong between those two dates

and because the gaps of the windows sum to the total gap, a run of clean
windows is not an opinion. It narrows the search to one window with certainty,
and the candidate causes are then ranked inside it rather than across the
whole history.

**The sum is over charge dates, not purchase dates.** A bank's balance is
money that has actually moved. A card purchase made on 20 November and debited
on 10 December is not in the November balance, and summing by purchase date
would produce a gap on every single card statement. This matches
`AccountRepository.balance()` exactly, and a test holds the two together - if
core and storage computed different balances, a reconciliation result would
mean nothing at all.

Nothing here reads the clock, opens a database or deletes anything. It reports;
what to do about it is the user's (work package S49).
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from enum import StrEnum
from itertools import pairwise
from typing import Final

from fintrack.core.models import Account, BalanceAssertion, Transaction
from fintrack.core.money import Money

MINIMUM_QUIET_DAYS: Final = 2
"""A quiet stretch shorter than this is not worth pointing at: every ledger
has days with nothing on them, and a one-day hint is noise."""


class ReconcileError(ValueError):
    """The inputs could not describe one account's history."""


class CauseKind(StrEnum):
    """What might be behind a gap. None of these is a conclusion."""

    SUSPECTED_DUPLICATE = "suspected_duplicate"
    OPENING_BALANCE = "opening_balance"
    MISSING_RANGE = "missing_range"
    UNREAD_ROW = "unread_row"


@dataclass(frozen=True, slots=True)
class Cause:
    """One candidate explanation for a gap.

    `accounts_for_gap` is the difference between "this would explain it" and
    "this is worth looking at". It is only true when the evidence is concrete:
    rows that really are repeated and really do add up to the gap, or a run of
    clean windows that leaves nowhere else for the error to be.
    """

    kind: CauseKind
    explanation: str
    amount: Money | None = None
    start: date | None = None
    end: date | None = None
    transaction_ids: tuple[int, ...] = ()
    accounts_for_gap: bool = False


@dataclass(frozen=True, slots=True)
class Reconciliation:
    """One statement balance, checked against the ledger."""

    account_id: int
    as_of: date
    expected: Money
    """What the statement says the balance was."""

    computed: Money
    """Opening balance plus every charge up to and including `as_of`."""

    counted: int
    """How many transactions went into `computed`, so a result that looks
    wrong can be told apart from a result over no data at all."""

    since: date | None
    """The previous assertion's date, or None when this is the first. The
    window this result is responsible for is everything after it."""

    window_gap: Money
    """What went wrong inside this window alone. The total gap is the running
    sum of these, so this is the one that points at a date range."""

    causes: tuple[Cause, ...] = ()

    @property
    def gap(self) -> Money:
        """What the ledger is missing: statement minus ledger.

        Signed this way round so that a gap *is* the missing row. Delete a
        charge of -250 and the gap reads -250, which is the number to go
        looking for rather than its mirror image.
        """
        return self.expected - self.computed

    @property
    def is_clean(self) -> bool:
        return self.gap.is_zero

    @property
    def window_is_clean(self) -> bool:
        """True when this window balances, whatever happened before it."""
        return self.window_gap.is_zero

    @property
    def is_inherited(self) -> bool:
        """This statement does not balance, but nothing went wrong since the
        last one.

        The gap was already there, so this result carries no causes and the
        earlier result that broke is the one to read. Saying it this way round
        is what stops one missing row in March being reported as a problem
        with every statement for the rest of the year.
        """
        return not self.is_clean and self.window_is_clean


# ---------------------------------------------------------------------------
# Finding a range to point at
# ---------------------------------------------------------------------------


def quiet_stretch(charge_dates: Iterable[date], start: date, end: date) -> tuple[date, date] | None:
    """The longest run of days in `start..end` with nothing charged on them.

    A hint, not a finding: a missing row leaves a hole, but so does a quiet
    fortnight. It is here because a window can be two months wide and the user
    has to start reading somewhere.
    """
    if end < start:
        raise ReconcileError(f"a range cannot end ({end}) before it starts ({start})")
    busy = sorted({d for d in charge_dates if start <= d <= end})

    best: tuple[date, date] | None = None
    best_days = 0
    edges = [start - timedelta(days=1), *busy, end + timedelta(days=1)]
    for before, after in pairwise(edges):
        first = before + timedelta(days=1)
        last = after - timedelta(days=1)
        days = (last - first).days + 1
        if days > best_days:
            best, best_days = (first, last), days
    return best if best_days >= MINIMUM_QUIET_DAYS else None


# ---------------------------------------------------------------------------
# Reconciling
# ---------------------------------------------------------------------------


def reconcile(
    *,
    account: Account,
    transactions: Sequence[Transaction],
    assertion: BalanceAssertion,
    unread_rows: int = 0,
) -> Reconciliation:
    """Check one statement balance against the ledger.

    With a single assertion the window is the whole history of the account, so
    the range this can name is wide. `reconcile_series` is what narrows it.
    """
    return reconcile_series(
        account=account,
        transactions=transactions,
        assertions=[assertion],
        unread_rows=unread_rows,
    )[0]


def reconcile_series(
    *,
    account: Account,
    transactions: Sequence[Transaction],
    assertions: Sequence[BalanceAssertion],
    unread_rows: int = 0,
) -> list[Reconciliation]:
    """Check every statement balance in turn, oldest first.

    Each result is responsible for the window since the previous assertion,
    and that is what turns "off by 250 somewhere" into "off by 250 between
    these two dates".
    """
    if account.id is None:
        raise ReconcileError("the account must be saved before it can be reconciled")
    if not assertions:
        raise ReconcileError("nothing to reconcile against")

    ordered = _ordered(assertions, account.id)
    mine = [txn for txn in transactions if txn.account_id == account.id]

    results: list[Reconciliation] = []
    previous_gap = Money.zero()
    previous_date: date | None = None

    for assertion in ordered:
        # Counted and summed from one list, deliberately: two copies of the
        # same filter are two chances for a report to disagree with itself
        # about which rows it added up. A statement dated the 31st includes
        # the 31st.
        so_far = [txn for txn in mine if txn.charge_date <= assertion.as_of]
        computed = account.opening_balance + sum((txn.amount for txn in so_far), Money.zero())
        gap = assertion.balance - computed
        results.append(
            Reconciliation(
                account_id=account.id,
                as_of=assertion.as_of,
                expected=assertion.balance,
                computed=computed,
                counted=len(so_far),
                since=previous_date,
                window_gap=gap - previous_gap,
            )
        )
        previous_gap, previous_date = gap, assertion.as_of

    return _with_causes(account, mine, results, unread_rows)


def _ordered(assertions: Sequence[BalanceAssertion], account_id: int) -> list[BalanceAssertion]:
    """Oldest first, and refuse two statements that contradict each other."""
    by_date: dict[date, Money] = {}
    for assertion in assertions:
        if assertion.account_id != account_id:
            raise ReconcileError(
                f"assertion for account {assertion.account_id} cannot reconcile account "
                f"{account_id}"
            )
        seen = by_date.get(assertion.as_of)
        if seen is not None and seen != assertion.balance:
            raise ReconcileError(
                f"two different balances asserted for {assertion.as_of}: {seen} and "
                f"{assertion.balance}"
            )
        by_date[assertion.as_of] = assertion.balance
    return sorted(
        {a.as_of: a for a in assertions}.values(),
        key=lambda a: a.as_of,
    )


# ---------------------------------------------------------------------------
# Candidate causes
# ---------------------------------------------------------------------------


def _with_causes(
    account: Account,
    transactions: Sequence[Transaction],
    results: Sequence[Reconciliation],
    unread_rows: int,
) -> list[Reconciliation]:
    """Attach candidate causes, now that every window's verdict is known."""
    broken = [i for i, result in enumerate(results) if not result.window_is_clean]
    only_the_first_window_is_broken = broken == [0]

    out: list[Reconciliation] = []
    for index, result in enumerate(results):
        # Appended most useful first, and that order is the answer: rows the
        # user can go and look at, then the figure nobody ever checks, then
        # the range to read, then the rows that could not be read at all.
        causes: list[Cause] = []
        if not result.window_is_clean:
            window_start = _window_start(account, result)
            rows = [txn for txn in transactions if window_start <= txn.charge_date <= result.as_of]
            causes.extend(_duplicate_causes(account, rows, result.window_gap))
            if index == 0:
                causes.append(
                    _opening_balance_cause(
                        account, result, rows, sufficient=only_the_first_window_is_broken
                    )
                )
            causes.append(_missing_range_cause(account, result, rows, window_start))
            if unread_rows:
                causes.append(_unread_cause(unread_rows))

        out.append(
            Reconciliation(
                account_id=result.account_id,
                as_of=result.as_of,
                expected=result.expected,
                computed=result.computed,
                counted=result.counted,
                since=result.since,
                window_gap=result.window_gap,
                causes=tuple(causes),
            )
        )
    return out


def _window_start(account: Account, result: Reconciliation) -> date:
    """The first day this window is answerable for."""
    if result.since is None:
        return min(account.opening_date, result.as_of)
    return result.since + timedelta(days=1)


def _duplicate_causes(
    account: Account, rows: Sequence[Transaction], window_gap: Money
) -> list[Cause]:
    """Rows stored more than once that would account for exactly this gap.

    A repeated row makes the ledger too low by its own amount, so the gap it
    would explain is its mirror image. Only an exact arithmetic match is
    reported: two genuine coffees on one morning are also a repeated row, and
    a reconciliation that pointed at every one of them would be ignored within
    a week.
    """
    groups: dict[str, list[Transaction]] = defaultdict(list)
    for txn in rows:
        groups[txn.identity_hash].append(txn)

    causes: list[Cause] = []
    for group in groups.values():
        if len(group) < 2:
            continue
        for extra in range(1, len(group)):
            if group[0].amount * extra != -window_gap:
                continue
            ids = tuple(txn.id for txn in group if txn.id is not None)
            copies = "copy" if extra == 1 else f"{extra} copies"
            causes.append(
                Cause(
                    kind=CauseKind.SUSPECTED_DUPLICATE,
                    explanation=(
                        f"{len(group)} identical rows of "
                        f"{group[0].amount.format(currency=account.currency)} for "
                        f"{group[0].merchant_raw} on {group[0].charge_date}. One {copies} too "
                        f"many would account for the gap exactly."
                    ),
                    amount=group[0].amount * extra,
                    start=group[0].charge_date,
                    end=group[0].charge_date,
                    transaction_ids=ids,
                    accounts_for_gap=True,
                )
            )
            break
    return causes


def _opening_balance_cause(
    account: Account,
    result: Reconciliation,
    rows: Sequence[Transaction],
    *,
    sufficient: bool,
) -> Cause:
    """The oldest suspect, and the one nobody thinks of.

    An opening balance is typed in by hand once and never looked at again. It
    is only ever a candidate for the first window, because a later window
    starts from a statement the bank itself agreed with.

    It accounts for the gap outright when every later window is clean: the
    window gaps sum to the total, so a single broken first window and a clean
    run after it leaves the error nowhere else to be.
    """
    detail = (
        "every later statement balances, so the error is at or before the first one"
        if sufficient
        else "the first window does not balance, and it starts here"
    )
    if not rows:
        detail = f"{detail}, and there are no transactions in this window at all"
    return Cause(
        kind=CauseKind.OPENING_BALANCE,
        explanation=(
            f"the opening balance of "
            f"{account.opening_balance.format(currency=account.currency)} may be wrong by "
            f"{result.window_gap.format(currency=account.currency)}: {detail}."
        ),
        amount=result.window_gap,
        start=account.opening_date,
        end=result.as_of,
        accounts_for_gap=sufficient,
    )


def _missing_range_cause(
    account: Account,
    result: Reconciliation,
    rows: Sequence[Transaction],
    window_start: date,
) -> Cause:
    """The range the missing money has to be in, and where to start reading.

    The range is a fact - the windows either side of it balance - and the
    quiet stretch inside it is a hint.
    """
    quiet = quiet_stretch([txn.charge_date for txn in rows], window_start, result.as_of)
    hint = ""
    if quiet is not None and (quiet[0], quiet[1]) != (window_start, result.as_of):
        hint = f" Nothing at all is recorded between {quiet[0]} and {quiet[1]}."
    elif not rows:
        hint = " Nothing at all is recorded in it."
    return Cause(
        kind=CauseKind.MISSING_RANGE,
        explanation=(
            f"{result.window_gap.format(currency=account.currency)} is unaccounted for between "
            f"{window_start} and {result.as_of}.{hint}"
        ),
        amount=result.window_gap,
        start=window_start,
        end=result.as_of,
    )


def _unread_cause(unread_rows: int) -> Cause:
    """Rows the import could not read. Their amounts are unknown by
    definition, so this can never be more than a candidate - but a gap with
    unread rows behind it usually has no other explanation."""
    rows = "row" if unread_rows == 1 else "rows"
    return Cause(
        kind=CauseKind.UNREAD_ROW,
        explanation=(
            f"{unread_rows} {rows} of the import could not be read. Any of them could be this "
            f"gap, and what they were worth is not known."
        ),
    )
