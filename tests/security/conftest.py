"""Shared ground for the security suite (work package S55).

A real database, a real statement file and the real pipeline, because
these tests are about what the application does and not about what it
says it does. Everything here is invented: the merchants are made up
and the amounts are round, and `docs/CONTRIBUTING.md` says no real
financial data goes in the repository.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest

from fintrack.core.models import Account, AccountKind, Category, CategoryKind
from fintrack.core.money import Money
from fintrack.ingest.sniff import FileFormat
from fintrack.ingest.templates import ColumnMap, SignConvention, Template, TemplateRegistry
from fintrack.services.import_service import ImportService
from fintrack.storage.crypto import KdfParams
from fintrack.storage.db import Database
from fintrack.storage.repositories import Repositories

FAST = KdfParams(time_cost=1, memory_cost=8, parallelism=1)
PASSPHRASE = "a passphrase nobody else has"
M = Money.parse

SECRET_MERCHANT = "ZZQQ-CONFIDENTIAL-MERCHANT"
"""A string that cannot occur by accident in a binary file.

A test that searched an encrypted database for "Shufersal" would pass
on a database that had never been written to. This cannot appear
unless the application put it there, which is what makes its absence
evidence."""

SECRET_NOTE = "ZZQQ-CONFIDENTIAL-NOTE"
SECRET_AMOUNT = "-8204.37"
SECRET_AGOROT = "820437"
"""The same amount as an integer, because that is how it is stored and
a leak test that only looked for the formatted string would miss the
way it is actually written."""

STATEMENT_TEMPLATE = Template(
    id="security-bank",
    name="Security test bank",
    columns=ColumnMap(purchase_date=0, merchant=1, amount=2),
    date_format="%d/%m/%Y",
    file_format=FileFormat.CSV,
    header_row=0,
    sign=SignConvention.SIGNED,
    header_signature=("date", "merchant", "amount"),
    institution="Security Test Bank",
)

STATEMENT = (
    "date,merchant,amount\n"
    f"02/03/2026,{SECRET_MERCHANT},{SECRET_AMOUNT}\n"
    "05/03/2026,ZZQQ-EMPLOYER,9500.00\n"
    "09/03/2026,ZZQQ-LANDLORD,-4800.00\n"
)


@pytest.fixture
def bundle(tmp_path: Path) -> Path:
    return tmp_path / "Security.fintrack"


@pytest.fixture
def database(bundle: Path) -> Iterator[Database]:
    made, _ = Database.create(bundle, PASSPHRASE, params=FAST)
    yield made
    if not made.is_closed:
        made.close()


@pytest.fixture
def repos(database: Database) -> Repositories:
    return Repositories(database)


@pytest.fixture
def account(repos: Repositories) -> Account:
    return repos.accounts.add(
        Account(
            name="Current",
            kind=AccountKind.CHECKING,
            opening_date=date(2026, 1, 1),
            opening_balance=M("5000"),
        )
    )


@pytest.fixture
def category(repos: Repositories) -> Category:
    return repos.categories.add(Category(name="Groceries", kind=CategoryKind.EXPENSE))


@pytest.fixture
def service(repos: Repositories) -> ImportService:
    return ImportService(repos, TemplateRegistry([STATEMENT_TEMPLATE]))


@pytest.fixture
def statement(tmp_path: Path) -> Path:
    path = tmp_path / "statement.csv"
    path.write_text(STATEMENT, encoding="utf-8")
    return path
