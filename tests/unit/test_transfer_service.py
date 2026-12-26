"""The first caller of the transfer matcher, and the table it writes to.

`core/transfers.py` could find a pair from the day it was written and
nothing ever asked it to. The effect was the one its own docstring warns
about: ₪5,000 moved from the current account to the savings account read
as ₪5,000 of spending *and* ₪5,000 of income. These tests are about the
join - that a pair is found, that it is written down, that the figures
change because of it, and that the ones the matcher is unsure about are
left exactly as they were.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest

from fintrack.core.identity import identity_hash
from fintrack.core.models import Account, AccountKind, Transaction
from fintrack.core.money import Money
from fintrack.services.transfer_service import link_transfers, unlink
from fintrack.storage.crypto import KdfParams
from fintrack.storage.db import Database
from fintrack.storage.repositories import Repositories, TransactionFilter

FAST = KdfParams(time_cost=1, memory_cost=8, parallelism=1)
TODAY = date(2026, 11, 30)

OUT = "העברה לחיסכון"
IN = "הפקדה מהעובר ושב"


@pytest.fixture
def repos(tmp_path: Path) -> Iterator[Repositories]:
    database, _ = Database.create(tmp_path / "T.fintrack", "pass", params=FAST)
    yield Repositories(database)
    database.close()


@pytest.fixture
def current(repos: Repositories) -> Account:
    return repos.accounts.add(
        Account(name="Current", kind=AccountKind.CHECKING, opening_date=date(2026, 1, 1))
    )


@pytest.fixture
def savings(repos: Repositories) -> Account:
    return repos.accounts.add(
        Account(name="Savings", kind=AccountKind.SAVINGS, opening_date=date(2026, 1, 1))
    )


def _row(
    repos: Repositories,
    account: Account,
    *,
    when: date,
    amount: str,
    text: str,
) -> Transaction:
    assert account.id is not None
    money = Money.parse(amount)
    return repos.transactions.add(
        Transaction(
            account_id=account.id,
            purchase_date=when,
            charge_date=when,
            amount=money,
            merchant_raw=text,
            identity_hash=identity_hash(
                purchase_date=when,
                amount=money,
                merchant_raw=text,
                account_ref=str(account.id),
            ),
        )
    )


def test_a_movement_between_two_accounts_is_found_and_written(
    repos: Repositories, current: Account, savings: Account
) -> None:
    out = _row(repos, current, when=date(2026, 11, 3), amount="-5000.00", text=OUT)
    into = _row(repos, savings, when=date(2026, 11, 3), amount="5000.00", text=IN)

    result = link_transfers(repos, today=TODAY)

    assert result.linked == 1
    assert out.id is not None
    assert into.id is not None
    assert repos.transactions.get(out.id).transfer_id is not None
    assert repos.transactions.get(into.id).transfer_id is not None


def test_the_movement_stops_being_spending_once_it_is_linked(
    repos: Repositories, current: Account, savings: Account
) -> None:
    """The whole point: after the link neither leg is a figure any more."""
    _row(repos, current, when=date(2026, 11, 3), amount="-5000.00", text=OUT)
    _row(repos, savings, when=date(2026, 11, 3), amount="5000.00", text=IN)

    link_transfers(repos, today=TODAY)

    assert repos.transactions.count(TransactionFilter(include_transfers=False)) == 0
    assert repos.transactions.count(TransactionFilter()) == 2


def test_a_real_expense_beside_the_transfer_is_still_spending(
    repos: Repositories, current: Account, savings: Account
) -> None:
    _row(repos, current, when=date(2026, 11, 3), amount="-5000.00", text=OUT)
    _row(repos, savings, when=date(2026, 11, 3), amount="5000.00", text=IN)
    _row(repos, current, when=date(2026, 11, 4), amount="-212.50", text="שופרסל")

    link_transfers(repos, today=TODAY)

    spent = repos.transactions.total(TransactionFilter(include_transfers=False))
    assert spent == Money.parse("-212.50")


def test_running_it_twice_writes_nothing_the_second_time(
    repos: Repositories, current: Account, savings: Account
) -> None:
    _row(repos, current, when=date(2026, 11, 3), amount="-5000.00", text=OUT)
    _row(repos, savings, when=date(2026, 11, 3), amount="5000.00", text=IN)

    assert link_transfers(repos, today=TODAY).linked == 1
    assert link_transfers(repos, today=TODAY).linked == 0
    assert len(repos.transfers.list_all()) == 1


def test_a_pair_the_matcher_is_unsure_about_is_left_alone(
    repos: Repositories, current: Account, savings: Account
) -> None:
    """₪500 out and ₪493 in is probably a fee and might be two real events.

    It is offered and not written: the expensive mistake here is welding
    two unrelated rows together, which silently removes an expense from
    every report.
    """
    out = _row(repos, current, when=date(2026, 11, 3), amount="-500.00", text="משיכה")
    into = _row(repos, savings, when=date(2026, 11, 3), amount="493.00", text="הפקדה")

    result = link_transfers(repos, today=TODAY)

    assert result.linked == 0
    assert result.needs_a_person
    assert out.id is not None
    assert into.id is not None
    assert repos.transactions.get(out.id).transfer_id is None
    assert repos.transactions.get(into.id).transfer_id is None


def test_a_single_account_ledger_does_no_work(repos: Repositories, current: Account) -> None:
    _row(repos, current, when=date(2026, 11, 3), amount="-5000.00", text="משיכה")

    result = link_transfers(repos, today=TODAY)

    assert result.linked == 0
    assert not result.needs_a_person


def test_two_charges_on_the_same_account_are_never_a_transfer(
    repos: Repositories, current: Account, savings: Account
) -> None:
    _row(repos, current, when=date(2026, 11, 3), amount="-300.00", text="משיכה")
    _row(repos, current, when=date(2026, 11, 3), amount="300.00", text="הפקדה")

    assert link_transfers(repos, today=TODAY).linked == 0


def test_a_link_can_be_taken_apart_again(
    repos: Repositories, current: Account, savings: Account
) -> None:
    out = _row(repos, current, when=date(2026, 11, 3), amount="-5000.00", text=OUT)
    _row(repos, savings, when=date(2026, 11, 3), amount="5000.00", text=IN)
    link_transfers(repos, today=TODAY)

    stored = repos.transfers.list_all()
    assert len(stored) == 1
    assert stored[0].id is not None
    repos.transfers.unlink(stored[0].id)

    assert repos.transfers.list_all() == []
    assert out.id is not None
    assert repos.transactions.get(out.id).transfer_id is None


def test_one_pass_can_be_undone_in_one_call(
    repos: Repositories, current: Account, savings: Account
) -> None:
    """What the Undo on the toast does.

    A pairing is the one automatic decision here that shows on no screen -
    the rows simply stop being spending - so taking it back has to be one
    action.
    """
    _row(repos, current, when=date(2026, 11, 3), amount="-5000.00", text=OUT)
    into = _row(repos, savings, when=date(2026, 11, 3), amount="5000.00", text=IN)

    result = link_transfers(repos, today=TODAY)
    assert result.linked == 1
    assert unlink(repos, result.linked_ids) == 1

    assert repos.transfers.list_all() == []
    assert into.id is not None
    assert repos.transactions.get(into.id).transfer_id is None


def test_an_undo_only_takes_back_what_that_pass_did(
    repos: Repositories, current: Account, savings: Account
) -> None:
    """Ids rather than a count, so a second import cannot undo the first."""
    _row(repos, current, when=date(2026, 11, 3), amount="-5000.00", text=OUT)
    _row(repos, savings, when=date(2026, 11, 3), amount="5000.00", text=IN)
    first = link_transfers(repos, today=TODAY)

    _row(repos, current, when=date(2026, 11, 20), amount="-1200.00", text=OUT)
    _row(repos, savings, when=date(2026, 11, 20), amount="1200.00", text=IN)
    second = link_transfers(repos, today=TODAY)

    assert first.linked == 1
    assert second.linked == 1
    unlink(repos, second.linked_ids)

    remaining = repos.transfers.list_all()
    assert [t.id for t in remaining] == list(first.linked_ids)


def test_what_was_stored_reads_back_the_same(
    repos: Repositories, current: Account, savings: Account
) -> None:
    _row(repos, current, when=date(2026, 11, 3), amount="-5000.00", text=OUT)
    _row(repos, savings, when=date(2026, 11, 3), amount="5000.00", text=IN)
    link_transfers(repos, today=TODAY)

    stored = repos.transfers.list_all()[0]
    assert stored.id is not None
    assert repos.transfers.get(stored.id) == stored
    assert stored.confidence >= 90
    assert stored.confirmed is False
