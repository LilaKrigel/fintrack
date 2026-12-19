"""Nothing escapes sideways (work package S55).

The database is encrypted and the application does not reach the
network, and both of those can be true while a merchant name sits in
a log file or a temporary directory in plain text. This is the test
for the sideways routes.

**Three of them, and each has a control.** A logging run that captures
every record and checks none carries an amount; a temporary-directory
sweep that reads every file the application left behind; and a check
that an exception's message - the thing that ends up in a crash report
- never carries a figure. Each one is paired with a case that proves
the search works, because "found nothing" and "looked nowhere" produce
the same green.

**The temp sweep is by content, not by name.** A file called
`tmpab12cd` is exactly as dangerous as one called `transactions.csv`,
and the pipeline writes with `NamedTemporaryFile` which gives the
first kind.
"""

from __future__ import annotations

import logging
import tempfile
from datetime import date
from pathlib import Path

import pytest

from fintrack.core.models import Account, Transaction
from fintrack.core.money import Money, MoneyError
from fintrack.services.import_service import ImportService
from fintrack.storage.repositories import Repositories
from tests.security.conftest import (
    SECRET_AGOROT,
    SECRET_AMOUNT,
    SECRET_MERCHANT,
    SECRET_NOTE,
)

M = Money.parse

SECRETS = (SECRET_MERCHANT, SECRET_NOTE, SECRET_AMOUNT, SECRET_AGOROT)


def _leaks(text: str) -> list[str]:
    """Which of the markers this text gives away."""
    return [secret for secret in SECRETS if secret in text]


# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------


@pytest.fixture
def records(caplog: pytest.LogCaptureFixture) -> pytest.LogCaptureFixture:
    caplog.set_level(logging.DEBUG)
    return caplog


def test_an_import_logs_no_merchant_and_no_amount(
    records: pytest.LogCaptureFixture,
    service: ImportService,
    repos: Repositories,
    account: Account,
    statement: Path,
) -> None:
    """A whole import at DEBUG, with every record read.

    DEBUG rather than INFO on purpose: the level somebody turns on
    when something is wrong is the level most likely to say too much,
    and it is the one that ends up in a support email.
    """
    assert account.id is not None
    preview = service.preview(statement, account_id=account.id)
    service.commit(preview)

    written = "\n".join(record.getMessage() for record in records.records)
    assert _leaks(written) == []


def test_the_search_would_find_a_leak_in_a_log(
    records: pytest.LogCaptureFixture,
) -> None:
    """The control. Without it, the test above passes on a run that
    logged nothing at all - which is most runs."""
    logging.getLogger("fintrack.test").warning("could not read %s", SECRET_MERCHANT)
    written = "\n".join(record.getMessage() for record in records.records)
    assert _leaks(written) == [SECRET_MERCHANT]


def test_a_repository_write_logs_no_amount(
    records: pytest.LogCaptureFixture, repos: Repositories, account: Account
) -> None:
    assert account.id is not None
    repos.transactions.add(
        Transaction(
            account_id=account.id,
            purchase_date=date(2026, 3, 2),
            charge_date=date(2026, 3, 2),
            amount=M(SECRET_AMOUNT),
            merchant_raw=SECRET_MERCHANT,
            identity_hash="l1".ljust(16, "0"),
            note=SECRET_NOTE,
        )
    )
    written = "\n".join(record.getMessage() for record in records.records)
    assert _leaks(written) == []


# ---------------------------------------------------------------------------
# Temporary files
# ---------------------------------------------------------------------------


def _sweep(folder: Path) -> list[tuple[Path, list[str]]]:
    """Every file under a folder, with whichever markers it holds.

    By content and not by name: a file called `tmpab12cd` is exactly
    as dangerous as one called `transactions.csv`, and
    `NamedTemporaryFile` produces the first kind.
    """
    found: list[tuple[Path, list[str]]] = []
    for path in folder.rglob("*"):
        if not path.is_file():
            continue
        try:
            text = path.read_bytes().decode("utf-8", errors="ignore")
        except OSError:  # pragma: no cover - a file that vanished mid-sweep
            continue
        leaked = _leaks(text)
        if leaked:
            found.append((path, leaked))
    return found


@pytest.fixture
def private_temp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point every temporary file at a folder this test can read.

    All four variables, because which one wins depends on the
    platform and a test that set only `TMPDIR` would sweep an empty
    folder on Windows and pass for nothing.
    """
    folder = tmp_path / "temp"
    folder.mkdir()
    for name in ("TMPDIR", "TEMP", "TMP"):
        monkeypatch.setenv(name, str(folder))
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


def test_an_import_leaves_nothing_readable_behind(
    private_temp: Path,
    service: ImportService,
    repos: Repositories,
    account: Account,
    statement: Path,
) -> None:
    assert account.id is not None
    preview = service.preview(statement, account_id=account.id)
    service.commit(preview)

    assert _sweep(private_temp) == []


def test_the_sweep_would_find_a_leak(private_temp: Path) -> None:
    """The control: a file written the way a careless cache would
    write one, found by content rather than by name."""
    with tempfile.NamedTemporaryFile("w", dir=private_temp, delete=False) as handle:
        handle.write(f"merchant={SECRET_MERCHANT} amount={SECRET_AMOUNT}")

    found = _sweep(private_temp)
    assert len(found) == 1
    assert set(found[0][1]) == {SECRET_MERCHANT, SECRET_AMOUNT}


def test_a_database_write_leaves_nothing_readable_behind(
    private_temp: Path, repos: Repositories, account: Account
) -> None:
    """SQLite writes a journal beside the database, and a journal of
    an encrypted database had better be encrypted too."""
    assert account.id is not None
    for index in range(20):
        repos.transactions.add(
            Transaction(
                account_id=account.id,
                purchase_date=date(2026, 3, 2),
                charge_date=date(2026, 3, 2),
                amount=M(SECRET_AMOUNT),
                merchant_raw=SECRET_MERCHANT,
                identity_hash=f"j{index:02d}".ljust(16, "0"),
                note=SECRET_NOTE,
            )
        )
    assert _sweep(private_temp) == []


def test_nothing_readable_is_left_beside_the_database(
    bundle: Path, repos: Repositories, account: Account
) -> None:
    """The journal and the write-ahead log live next to the database,
    not in the temp folder, so the sweep has to look there too."""
    assert account.id is not None
    repos.transactions.add(
        Transaction(
            account_id=account.id,
            purchase_date=date(2026, 3, 2),
            charge_date=date(2026, 3, 2),
            amount=M(SECRET_AMOUNT),
            merchant_raw=SECRET_MERCHANT,
            identity_hash="b1".ljust(16, "0"),
            note=SECRET_NOTE,
        )
    )
    assert _sweep(bundle) == []


# ---------------------------------------------------------------------------
# Exception messages
# ---------------------------------------------------------------------------


def test_a_money_error_does_not_quote_the_whole_row() -> None:
    """An exception message ends up in a crash report, which is the
    one place a person forwards without reading."""
    with pytest.raises(MoneyError) as caught:
        Money.parse("not an amount")
    assert _leaks(str(caught.value)) == []


def test_an_exception_message_can_leak_if_nobody_looks() -> None:
    """The control: this is what a careless `raise` looks like, and
    the test above is only meaningful because this one finds it."""
    error = ValueError(f"could not read {SECRET_MERCHANT} for {SECRET_AMOUNT}")
    assert set(_leaks(str(error))) == {SECRET_MERCHANT, SECRET_AMOUNT}


def test_a_repr_of_a_transaction_is_not_written_anywhere(
    records: pytest.LogCaptureFixture, repos: Repositories, account: Account
) -> None:
    """A `Transaction` repr holds everything, which is fine - it is
    for a debugger. What matters is that nothing logs one."""
    assert account.id is not None
    row = Transaction(
        account_id=account.id,
        purchase_date=date(2026, 3, 2),
        charge_date=date(2026, 3, 2),
        amount=M(SECRET_AMOUNT),
        merchant_raw=SECRET_MERCHANT,
        identity_hash="r1".ljust(16, "0"),
    )
    assert _leaks(repr(row)), "the repr does hold it, which is why this matters"

    repos.transactions.add(row)
    written = "\n".join(record.getMessage() for record in records.records)
    assert _leaks(written) == []
