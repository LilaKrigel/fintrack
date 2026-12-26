"""Tests for the import pipeline (work package S15).

These are integration tests in the real sense: a file on disk, an encrypted
database, and the whole chain between them. The units underneath have their
own tests; what cannot be tested in pieces is the promise that holds them
together.

That promise has two halves, and almost every test here is one of them.

**A preview writes nothing.** Not a row, not an import record, not a cached
decision. Asserted by hashing the database file before and after, and by
comparing every table row by row.

**A commit is all or nothing.** A statement that lands halfway shows a balance
that is wrong by an amount the user cannot find, and re-importing to fix it
duplicates everything that did land. Asserted by breaking the write at its
most awkward point and requiring the database to be unchanged.
"""

from __future__ import annotations

import hashlib
import threading
import time
from collections.abc import Iterator
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pytest

from fintrack.core.models import Account, AccountKind
from fintrack.core.money import Money
from fintrack.ingest.banks import shipped_templates
from fintrack.ingest.dedup import Verdict
from fintrack.ingest.pipeline import (
    STAGE_DEDUP,
    STAGE_NORMALISE,
    CommitError,
    ImportCancelledError,
    NoTemplateError,
    PipelineError,
    UnsupportedFormatError,
)
from fintrack.ingest.sniff import FileFormat
from fintrack.ingest.templates import ColumnMap, SignConvention, Template, TemplateRegistry
from fintrack.services.import_service import ImportService
from fintrack.storage.audit import UndoError
from fintrack.storage.crypto import KdfParams
from fintrack.storage.db import Database
from fintrack.storage.repositories import Repositories

FAST = KdfParams(time_cost=1, memory_cost=8, parallelism=1)

BANK_TEMPLATE = Template(
    id="test-bank",
    name="Test Bank current account",
    columns=ColumnMap(purchase_date=0, merchant=1, amount=2),
    date_format="%d/%m/%Y",
    file_format=FileFormat.CSV,
    header_row=0,
    sign=SignConvention.SIGNED,
    header_signature=("תאריך", "בית עסק", "סכום"),
    drop_row_markers=('סה"כ',),
    institution="Test Bank",
)

CARD_TEMPLATE = Template(
    id="test-card",
    name="Test Card",
    columns=ColumnMap(purchase_date=0, merchant=1, amount=2),
    date_format="%d/%m/%Y",
    file_format=FileFormat.CSV,
    header_row=0,
    sign=SignConvention.SIGNED,
    expense_is_negative=False,
    header_signature=("תאריך עסקה", "שם בית עסק", "סכום חיוב"),
    institution="Test Card",
)

DECOY_TEMPLATE = Template(
    id="test-savings",
    name="Test Bank savings",
    columns=ColumnMap(purchase_date=0, merchant=1, amount=2),
    date_format="%d/%m/%Y",
    file_format=FileFormat.CSV,
    header_row=0,
    header_signature=("תאריך", "בית עסק", "סכום", "יתרה"),
    institution="Test Bank",
)

CAL_XLSX_FIXTURE = (
    Path(__file__).resolve().parents[1] / "fixtures" / "statements" / "cal_card_xlsx.xlsx"
)
"""Cal's Excel download, with typed date cells. The one fixture whose shape
came from a real export rather than from a public description of one."""

PDF_FIXTURE = (
    Path(__file__).resolve().parents[1] / "fixtures" / "statements" / ("pdf_unruled_two_pages.pdf")
)

PDF_TEMPLATE = Template(
    id="test-pdf",
    name="Test Bank PDF statement",
    columns=ColumnMap(purchase_date=0, merchant=1, reference=2, debit=3, credit=4, balance=5),
    date_format="%d/%m/%Y",
    file_format=FileFormat.PDF,
    header_row=3,
    sign=SignConvention.DEBIT_CREDIT,
    drop_row_markers=('סה"כ', "עמוד"),
    institution="Test Bank",
)

BANK_HEADER = "תאריך,בית עסק,סכום"
CARD_HEADER = "תאריך עסקה,שם בית עסק,סכום חיוב"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def repos(tmp_path: Path) -> Iterator[Repositories]:
    db, _ = Database.create(tmp_path / "T.fintrack", "pass", params=FAST)
    yield Repositories(db)
    db.close()


@pytest.fixture
def service(repos: Repositories) -> ImportService:
    return ImportService(repos, TemplateRegistry([BANK_TEMPLATE, DECOY_TEMPLATE, CARD_TEMPLATE]))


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


def statement(path: Path, *rows: str, header: str = BANK_HEADER, encoding: str = "utf-8") -> Path:
    path.write_bytes(("\n".join([header, *rows]) + "\n").encode(encoding))
    return path


def file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def dump(repos: Repositories, *tables: str) -> dict[str, list[dict[str, Any]]]:
    """Every row of the named tables, for comparing a database with itself."""
    return {
        table: [dict(r) for r in repos.connection.execute(f"SELECT * FROM {table} ORDER BY rowid")]
        for table in tables
    }


LEDGER_TABLES = ("txn", "import_batch", "account", "split", "transaction_tag")


# ---------------------------------------------------------------------------
# A preview writes nothing
# ---------------------------------------------------------------------------


def test_a_preview_writes_nothing(
    service: ImportService, repos: Repositories, account: Account, tmp_path: Path
) -> None:
    """The whole design rests on this. If a preview wrote, "no change without
    a preview the user confirmed" would be a slogan rather than a mechanism."""
    assert account.id is not None
    path = statement(tmp_path / "nov.csv", "03/11/2026,קפה לנדוור,-14.00")
    database_file = repos.connection.execute("PRAGMA database_list").fetchone()[2]

    before_bytes = file_digest(Path(database_file))
    before_rows = dump(repos, *LEDGER_TABLES)

    result = service.preview(path, account_id=account.id)

    assert len(result.new) == 1
    assert file_digest(Path(database_file)) == before_bytes
    assert dump(repos, *LEDGER_TABLES) == before_rows
    assert repos.transactions.count() == 0


def test_a_preview_says_what_it_would_do(
    service: ImportService, account: Account, tmp_path: Path
) -> None:
    assert account.id is not None
    path = statement(
        tmp_path / "nov.csv",
        "03/11/2026,קפה לנדוור,-14.00",
        "04/11/2026,סופר פארם,-42.90",
    )
    result = service.preview(path, account_id=account.id)

    assert result.summary() == "2 new, 0 already imported, 0 need review"
    assert result.would_change_anything
    assert result.file_name == "nov.csv"
    assert result.template.id == "test-bank"


# ---------------------------------------------------------------------------
# The cases the whole thing exists for
# ---------------------------------------------------------------------------


def test_two_coffees_on_one_day_both_import(
    service: ImportService, repos: Repositories, account: Account, tmp_path: Path
) -> None:
    """Identical rows inside one file are two purchases. A statement does not
    list the same charge twice."""
    assert account.id is not None
    path = statement(
        tmp_path / "nov.csv",
        "03/11/2026,קפה לנדוור,-14.00",
        "03/11/2026,קפה לנדוור,-14.00",
    )
    service.commit(service.preview(path, account_id=account.id))

    assert repos.transactions.count() == 2
    assert repos.transactions.total() == Money.parse("-28.00")


def test_re_importing_the_same_file_adds_nothing(
    service: ImportService, repos: Repositories, account: Account, tmp_path: Path
) -> None:
    assert account.id is not None
    path = statement(
        tmp_path / "nov.csv",
        "03/11/2026,קפה לנדוור,-14.00",
        "04/11/2026,סופר פארם,-42.90",
    )
    service.commit(service.preview(path, account_id=account.id))

    second = service.preview(path, account_id=account.id)
    assert len(second.new) == 0
    assert len(second.duplicates) == 2
    assert second.file_seen_before

    service.commit(second)
    assert repos.transactions.count() == 2


def test_an_overlapping_statement_adds_only_the_new_rows(
    service: ImportService, repos: Repositories, account: Account, tmp_path: Path
) -> None:
    """The commonest import there is: this month's download overlaps last
    month's by three weeks."""
    assert account.id is not None
    first = statement(
        tmp_path / "a.csv",
        "03/11/2026,קפה לנדוור,-14.00",
        "04/11/2026,סופר פארם,-42.90",
    )
    service.commit(service.preview(first, account_id=account.id))

    second = statement(
        tmp_path / "b.csv",
        "04/11/2026,סופר פארם,-42.90",
        "05/11/2026,רמי לוי,-212.40",
    )
    result = service.preview(second, account_id=account.id)

    assert len(result.new) == 1
    assert len(result.duplicates) == 1
    service.commit(result)
    assert repos.transactions.count() == 3


def test_a_restated_description_is_held_for_review(
    service: ImportService, repos: Repositories, account: Account, tmp_path: Path
) -> None:
    """Same account, same day, same amount, different wording. It could be the
    same charge written differently or a second one; nothing in the data says
    which, so nobody guesses."""
    assert account.id is not None
    service.commit(
        service.preview(
            statement(tmp_path / "a.csv", "04/11/2026,SUPER PHARM 042,-42.90"),
            account_id=account.id,
        )
    )

    result = service.preview(
        statement(tmp_path / "b.csv", "04/11/2026,SUPERPHARM REHOVOT,-42.90"),
        account_id=account.id,
    )

    assert len(result.needs_review) == 1
    assert result.needs_review[0].resembles is not None
    assert "SUPER PHARM 042" in result.needs_review[0].reason

    service.commit(result)
    assert repos.transactions.count() == 1, "a row needing review is not imported"


def test_the_control_for_that_case(
    service: ImportService, account: Account, tmp_path: Path
) -> None:
    """The same import with the description unchanged. Without this, the test
    above would pass even if every second import were flagged."""
    assert account.id is not None
    path = statement(tmp_path / "a.csv", "04/11/2026,SUPER PHARM 042,-42.90")
    service.commit(service.preview(path, account_id=account.id))

    result = service.preview(path, account_id=account.id)

    assert len(result.needs_review) == 0
    assert len(result.duplicates) == 1


def test_a_row_needing_review_is_not_discarded_either(
    service: ImportService, account: Account, tmp_path: Path
) -> None:
    assert account.id is not None
    service.commit(
        service.preview(
            statement(tmp_path / "a.csv", "04/11/2026,SUPER PHARM 042,-42.90"),
            account_id=account.id,
        )
    )
    result = service.preview(
        statement(tmp_path / "b.csv", "04/11/2026,SUPERPHARM REHOVOT,-42.90"),
        account_id=account.id,
    )

    assert [r.verdict for r in result.rows] == [Verdict.NEEDS_REVIEW]
    assert result.rows[0].transaction.merchant_raw == "SUPERPHARM REHOVOT"


# ---------------------------------------------------------------------------
# Reading the file
# ---------------------------------------------------------------------------


def test_unreadable_rows_are_reported_and_the_rest_import(
    service: ImportService, repos: Repositories, account: Account, tmp_path: Path
) -> None:
    """Four bad lines out of three hundred must not stop the other 296."""
    assert account.id is not None
    path = statement(
        tmp_path / "nov.csv",
        "03/11/2026,קפה לנדוור,-14.00",
        "not a date,סופר פארם,-42.90",
        "05/11/2026,רמי לוי,not an amount",
        "06/11/2026,שופרסל,-80.00",
    )
    result = service.preview(path, account_id=account.id)

    assert len(result.new) == 2
    assert len(result.problems) == 2
    assert {p.column for p in result.problems} == {"purchase_date", "amount"}
    assert "row 3" in str(result.problems[0])


def test_a_totals_line_does_not_become_a_transaction(
    service: ImportService, account: Account, tmp_path: Path
) -> None:
    assert account.id is not None
    path = statement(
        tmp_path / "nov.csv",
        "03/11/2026,קפה לנדוור,-14.00",
        'סה"כ,,-14.00',
    )
    result = service.preview(path, account_id=account.id)
    assert len(result.rows) == 1


def test_hebrew_in_windows_1255_imports_correctly(
    service: ImportService, repos: Repositories, account: Account, tmp_path: Path
) -> None:
    """What most Israeli bank exports actually are."""
    assert account.id is not None
    path = statement(tmp_path / "nov.csv", "03/11/2026,קפה לנדוור,-14.00", encoding="cp1255")
    service.commit(service.preview(path, account_id=account.id))

    [stored] = repos.transactions.page()
    assert stored.merchant_raw == "קפה לנדוור"


def test_a_card_file_with_one_date_gets_a_charge_date(
    service: ImportService, repos: Repositories, card: Account, tmp_path: Path
) -> None:
    """The account's billing day is what turns one date into two honest ones,
    and `dates_are_same_source` records that the file only gave one.

    A purchase on 20 November against a charge day of the 10th is debited on
    10 December - a different month from the one it was spent in, which is the
    single most confusing thing about an Israeli card. The cycle model behind
    this is still an assumption to check against a real Isracard or Cal
    statement; see the note in the build log.
    """
    assert card.id is not None
    path = statement(tmp_path / "card.csv", "20/11/2026,קפה לנדוור,14.00", header=CARD_HEADER)
    service.commit(service.preview(path, account_id=card.id))

    [stored] = repos.transactions.page()
    assert stored.purchase_date == date(2026, 11, 20)
    assert stored.charge_date == date(2026, 12, 10)
    assert stored.dates_are_same_source
    assert stored.amount == Money.parse("-14.00"), "a card file writes charges positive"


# ---------------------------------------------------------------------------
# Choosing a template
# ---------------------------------------------------------------------------


def test_the_template_is_recognised_from_the_header(
    service: ImportService, account: Account, tmp_path: Path
) -> None:
    assert account.id is not None
    path = statement(tmp_path / "nov.csv", "03/11/2026,קפה לנדוור,-14.00")
    result = service.preview(path, account_id=account.id)

    assert result.template.id == "test-bank"
    assert result.match is not None
    assert result.match.score >= 0.6


def test_a_file_nothing_fits_asks_for_the_wizard(
    service: ImportService, account: Account, tmp_path: Path
) -> None:
    """Not an error about the file. A signal that a human has to map the
    columns once, and the message carries what the columns actually said."""
    assert account.id is not None
    path = statement(tmp_path / "x.csv", "03/11/2026,x,-1.00", header="alpha,beta,gamma")

    with pytest.raises(NoTemplateError, match="alpha, beta, gamma"):
        service.preview(path, account_id=account.id)


def test_a_given_template_skips_matching(
    service: ImportService, account: Account, tmp_path: Path
) -> None:
    """What the mapping wizard passes once a user has built one."""
    assert account.id is not None
    path = statement(tmp_path / "x.csv", "03/11/2026,קפה לנדוור,-14.00", header="alpha,beta,gamma")
    result = service.preview(path, account_id=account.id, template=BANK_TEMPLATE)

    assert len(result.new) == 1
    assert result.match is None


def test_a_pdf_statement_imports_like_any_other_file(
    service: ImportService, repos: Repositories, account: Account
) -> None:
    """The whole point of a reader behind one interface: nothing in the
    pipeline, the dedup step or the writer knows this file was a PDF.

    The fixture is a two-page Hebrew statement whose header is printed once,
    which is the case the reader had to be built around; here it only has to
    arrive in the ledger with its merchants readable and its signs right.
    """
    assert account.id is not None
    path = PDF_FIXTURE

    preview = service.preview(path, account_id=account.id, template=PDF_TEMPLATE)
    assert len(preview.new) == 14
    assert preview.problems == ()

    batch = service.commit(preview)
    stored = repos.transactions.page(descending=False)

    assert batch.row_count == 14
    assert repos.transactions.count() == 14
    assert [t.merchant_raw for t in stored[:2]] == [
        "רמי לוי שיווק השקמה",
        "קפה לנדוור תל אביב",
    ]
    # The statement opens at 20,000 and closes at 29,933.15; the difference
    # is what the month did, and it is what the ledger has to come to.
    assert repos.transactions.total() == Money.parse("9933.15")


def test_a_workbook_of_typed_dates_imports_when_the_template_is_matched(
    repos: Repositories, card: Account
) -> None:
    """The ordering bug this test exists for.

    A spreadsheet cell formatted as a date arrives as a `datetime`, and a
    reader renders it in the format the template expects so that a typed
    cell and a text cell take one path through normalisation. But the
    pipeline has to read the file *before* it can match a template - the
    header is what matching needs - so on that first read there is no
    format to render against and every date comes back as ISO. Normalising
    those against the matched template's `%d/%m/%Y` called all of them
    unreadable, and a real Cal export imported as nineteen unreadable rows
    and nothing else.

    Passing a template by hand hid it completely, which is why every test
    that did so passed. This one matches, like the application does.
    """
    assert card.id is not None
    service = ImportService(repos, shipped_templates())

    preview = service.preview(CAL_XLSX_FIXTURE, account_id=card.id)

    assert preview.template.id == "cal-card-xlsx"
    assert preview.match is not None and preview.match.score == 1.0
    assert preview.problems == (), f"unreadable: {[str(x) for x in preview.problems]}"
    assert [t.purchase_date for t in preview.to_import] == [
        date(2026, 11, 3),
        date(2026, 11, 4),
        date(2026, 11, 5),
        date(2026, 11, 6),
    ]
    assert preview.to_import[0].amount == Money.parse("-14.00")


def test_that_file_read_with_a_template_in_hand_always_worked(
    repos: Repositories, card: Account
) -> None:
    """The control. Same file, same template, handed in rather than matched
    - which is the path the mapping wizard takes, and the path that never
    showed the bug. If this ever fails the fault is in the reader or the
    template, not in the pipeline's ordering."""
    assert card.id is not None
    service = ImportService(repos, shipped_templates())
    template = shipped_templates().get("cal-card-xlsx")

    preview = service.preview(CAL_XLSX_FIXTURE, account_id=card.id, template=template)

    assert preview.problems == ()
    assert len(preview.to_import) == 4


def test_the_footer_sentence_under_a_statement_is_not_a_transaction(
    repos: Repositories, card: Account
) -> None:
    """Cal prints a line of advice below the last row. It fills one cell of
    a seven-column row, so nothing about its shape says it is not a
    transaction - a row with a blank date is exactly what an unreadable row
    looks like. The template drops it by marker, before normalisation ever
    sees it, which is why `rows_read` is four and not six.
    """
    assert card.id is not None
    service = ImportService(repos, shipped_templates())

    preview = service.preview(CAL_XLSX_FIXTURE, account_id=card.id)

    assert preview.rows_read == 4
    assert preview.problems == ()
    assert all("אפשר למצוא" not in t.merchant_raw for t in preview.to_import)


def test_the_date_a_statement_prints_above_its_header_is_the_one_used(
    repos: Repositories, card: Account
) -> None:
    """Cal gives no charge-date column and states the date once in prose:
    `עסקאות לחיוב ב-02/12/2026`, three rows up. That sentence beats the
    account's billing day, which here says the 10th of November - a month
    out, and wrong in a way nothing in the file could have told the user.

    `dates_are_same_source` stays down, because the file did say when the
    money moves. It is only up when the date was inferred.
    """
    assert card.id is not None
    service = ImportService(repos, shipped_templates())

    preview = service.preview(CAL_XLSX_FIXTURE, account_id=card.id)

    assert card.charge_day == 10, "the account disagrees with the file, which is the point"
    assert {t.charge_date for t in preview.to_import} == {date(2026, 12, 2)}
    assert not any(t.dates_are_same_source for t in preview.to_import)


def test_a_charge_date_line_that_will_not_parse_refuses_the_import(
    repos: Repositories, card: Account
) -> None:
    """The loud half of the same feature.

    If the pattern finds a date and the template's format cannot read it,
    the template is wrong about this file. Falling back to the billing day
    would give every row a plausible date that is not the one the statement
    printed - the exact silent wrongness the line was read to avoid - so the
    import stops and says what it found.
    """
    assert card.id is not None
    service = ImportService(repos, shipped_templates())
    wrong = replace(shipped_templates().get("cal-card-xlsx"), charge_date_format="%Y-%m-%d")

    with pytest.raises(PipelineError, match="02/12/2026"):
        service.preview(CAL_XLSX_FIXTURE, account_id=card.id, template=wrong)


def test_a_file_that_is_not_a_statement_says_what_it_is(
    service: ImportService, account: Account, tmp_path: Path
) -> None:
    """Every format FinTrack reads now has a reader, so this error is no
    longer about a missing work package. It is for the file that was never a
    statement - and naming what it actually is tends to be the whole answer.
    """
    assert account.id is not None
    path = tmp_path / "statement.csv"
    path.write_bytes(bytes([0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A]) + bytes(64))

    with pytest.raises(UnsupportedFormatError, match="unknown"):
        service.preview(path, account_id=account.id)


# ---------------------------------------------------------------------------
# Committing
# ---------------------------------------------------------------------------


def test_a_commit_records_the_batch_and_stamps_every_row(
    service: ImportService, repos: Repositories, account: Account, tmp_path: Path
) -> None:
    assert account.id is not None
    path = statement(
        tmp_path / "nov.csv",
        "03/11/2026,קפה לנדוור,-14.00",
        "04/11/2026,סופר פארם,-42.90",
    )
    batch = service.commit(service.preview(path, account_id=account.id))

    assert batch.id is not None
    assert batch.committed
    assert batch.row_count == 2
    assert batch.template_id == "test-bank"
    assert all(t.import_id == batch.id for t in repos.transactions.page())
    assert [b.id for b in service.history()] == [batch.id]


def test_committing_nothing_still_records_that_the_file_was_seen(
    service: ImportService, repos: Repositories, account: Account, tmp_path: Path
) -> None:
    """A re-import that adds no rows is not a non-event. Recording it is what
    lets the next preview say "you have imported this file before"."""
    assert account.id is not None
    path = statement(tmp_path / "nov.csv", "03/11/2026,קפה לנדוור,-14.00")
    service.commit(service.preview(path, account_id=account.id))
    batch = service.commit(service.preview(path, account_id=account.id))

    assert batch.row_count == 0
    assert repos.transactions.count() == 1
    assert len(service.history()) == 2


def test_the_history_is_ordered_even_when_two_imports_share_a_timestamp(
    service: ImportService, account: Account, tmp_path: Path
) -> None:
    """Two imports a moment apart can carry the same timestamp - Windows
    resolved the clock to about 15.6 ms until Python 3.13 - and a history list
    that shuffles its own rows between calls is a history nobody can read."""
    assert account.id is not None
    stamp = datetime(2026, 12, 1, 9, 0, 0)
    first = service.commit(
        service.preview(
            statement(tmp_path / "a.csv", "03/11/2026,קפה לנדוור,-14.00"), account_id=account.id
        ),
        now=stamp,
    )
    second = service.commit(
        service.preview(
            statement(tmp_path / "b.csv", "05/11/2026,רמי לוי,-212.40"), account_id=account.id
        ),
        now=stamp,
    )

    assert [b.id for b in service.history()] == [second.id, first.id]


def test_a_commit_is_all_or_nothing(
    service: ImportService,
    repos: Repositories,
    account: Account,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Broken at the most awkward moment: after the import record and the rows
    are written, before the batch is marked committed. A database that kept
    any of that would be showing a balance nobody can account for."""
    assert account.id is not None
    path = statement(
        tmp_path / "nov.csv",
        "03/11/2026,קפה לנדוור,-14.00",
        "04/11/2026,סופר פארם,-42.90",
    )
    result = service.preview(path, account_id=account.id)
    before = dump(repos, *LEDGER_TABLES)

    def explode(*_: object, **__: object) -> None:
        raise RuntimeError("the disk went away")

    monkeypatch.setattr(repos.imports, "mark_committed", explode)

    with pytest.raises(CommitError, match="the ledger is unchanged"):
        service.commit(result)

    assert dump(repos, *LEDGER_TABLES) == before
    assert repos.transactions.count() == 0
    assert repos.audit.entries() == []


def test_a_commit_that_collides_with_stored_rows_changes_nothing(
    service: ImportService, repos: Repositories, account: Account, tmp_path: Path
) -> None:
    """Committing the same preview twice. The second one hits the uniqueness
    rule that deduplication exists to respect, and must leave no trace."""
    assert account.id is not None
    path = statement(tmp_path / "nov.csv", "03/11/2026,קפה לנדוור,-14.00")
    result = service.preview(path, account_id=account.id)
    service.commit(result)
    before = dump(repos, *LEDGER_TABLES)

    with pytest.raises(CommitError):
        service.commit(result)

    assert dump(repos, *LEDGER_TABLES) == before


# ---------------------------------------------------------------------------
# Undo
# ---------------------------------------------------------------------------


def test_undo_restores_the_database_exactly(
    service: ImportService, repos: Repositories, account: Account, tmp_path: Path
) -> None:
    """Field by field, as the work package requires - not "the right number of
    rows went away"."""
    assert account.id is not None
    service.commit(
        service.preview(
            statement(tmp_path / "a.csv", "03/11/2026,קפה לנדוור,-14.00"), account_id=account.id
        )
    )
    before = dump(repos, *LEDGER_TABLES)

    batch = service.commit(
        service.preview(
            statement(tmp_path / "b.csv", "05/11/2026,רמי לוי,-212.40"), account_id=account.id
        )
    )
    assert batch.id is not None
    assert repos.transactions.count() == 2

    removed = service.undo(batch.id)

    assert removed == 1
    assert dump(repos, *LEDGER_TABLES) == before


def test_undoing_an_import_twice_is_refused(
    service: ImportService, account: Account, tmp_path: Path
) -> None:
    assert account.id is not None
    batch = service.commit(
        service.preview(
            statement(tmp_path / "a.csv", "03/11/2026,קפה לנדוור,-14.00"), account_id=account.id
        )
    )
    assert batch.id is not None
    service.undo(batch.id)

    with pytest.raises(UndoError):
        service.undo(batch.id)


def test_an_undone_import_can_be_imported_again(
    service: ImportService, repos: Repositories, account: Account, tmp_path: Path
) -> None:
    """Undo is not a ban. The rows are gone, so the same file is new again."""
    assert account.id is not None
    path = statement(tmp_path / "a.csv", "03/11/2026,קפה לנדוור,-14.00")
    batch = service.commit(service.preview(path, account_id=account.id))
    assert batch.id is not None
    service.undo(batch.id)

    result = service.preview(path, account_id=account.id)
    assert len(result.new) == 1
    service.commit(result)
    assert repos.transactions.count() == 1


# ---------------------------------------------------------------------------
# Progress and cancellation
# ---------------------------------------------------------------------------


def test_progress_is_reported_through_every_stage(
    service: ImportService, account: Account, tmp_path: Path
) -> None:
    assert account.id is not None
    path = statement(tmp_path / "nov.csv", "03/11/2026,קפה לנדוור,-14.00")
    seen: list[tuple[int, int, str]] = []

    service.preview(path, account_id=account.id, progress=lambda *args: seen.append(args))

    stages = [stage for _, _, stage in seen]
    assert STAGE_NORMALISE in stages
    assert STAGE_DEDUP in stages
    assert all(done <= total for done, total, _ in seen if total)


def test_cancelling_mid_preview_writes_nothing(
    service: ImportService, repos: Repositories, account: Account, tmp_path: Path
) -> None:
    """A window that cannot be stopped is a window that feels broken. The
    point of the test is the second assertion: stopping leaves no trace."""
    assert account.id is not None
    rows = [f"{(n % 28) + 1:02d}/11/2026,Shop {n},-{n % 90 + 1}.00" for n in range(600)]
    path = statement(tmp_path / "big.csv", *rows)
    before = dump(repos, *LEDGER_TABLES)

    cancel = threading.Event()

    def stop_at_normalisation(done: int, total: int, stage: str) -> None:
        if stage == STAGE_NORMALISE:
            cancel.set()

    with pytest.raises(ImportCancelledError):
        service.preview(path, account_id=account.id, progress=stop_at_normalisation, cancel=cancel)

    assert dump(repos, *LEDGER_TABLES) == before
    assert repos.transactions.count() == 0


def test_a_preview_cancelled_before_it_starts_does_not_read_the_file(
    service: ImportService, account: Account, tmp_path: Path
) -> None:
    assert account.id is not None
    cancel = threading.Event()
    cancel.set()

    with pytest.raises(ImportCancelledError):
        service.preview(tmp_path / "does-not-exist.csv", account_id=account.id, cancel=cancel)


# ---------------------------------------------------------------------------
# The performance target
# ---------------------------------------------------------------------------


def test_a_five_thousand_row_preview_is_fast(
    service: ImportService, repos: Repositories, account: Account, tmp_path: Path
) -> None:
    """Three seconds, from docs/DESIGN.md section 5. An acceptance criterion,
    not an aspiration: a preview is what the user waits for before they can
    decide anything, and it runs against a ledger that already has rows in it.
    """
    assert account.id is not None

    def year(label: str, stamp: int) -> list[str]:
        return [
            f"{(n % 28) + 1:02d}/{(n % 12) + 1:02d}/{stamp},{label} {n},-{(n % 900) + 1}.{n % 100:02d}"
            for n in range(5000)
        ]

    stored = statement(tmp_path / "2025.csv", *year("Shop", 2025))
    service.commit(service.preview(stored, account_id=account.id))
    assert repos.transactions.count() == 5000

    # The slow case on purpose: 5,000 rows that are all new, against a ledger
    # that already holds 5,000. Every row misses the exact-identity check and
    # goes on to ask whether anything stored merely resembles it, which is the
    # question that costs a query. Timing a re-import instead would measure
    # the cheap path and call it the budget.
    fresh = statement(tmp_path / "2026.csv", *year("Store", 2026))

    started = time.perf_counter()
    result = service.preview(fresh, account_id=account.id)
    elapsed = time.perf_counter() - started

    assert len(result.new) == 5000
    assert elapsed < 3.0, f"a 5,000-row preview took {elapsed:.2f}s against a 3s budget"


def test_an_import_survives_a_failing_statistics_refresh(
    service: ImportService, repos: Repositories, account: Account, tmp_path: Path
) -> None:
    """The rows are in; a failure afterwards must not say otherwise.

    `commit` refreshes the query planner's statistics on the line after
    the write, and that call used to run bare. A database that had just
    accepted the rows and written its audit entry could still raise on
    the way out - locked by another connection, or a full disk - and
    the exception came out of `commit`. The wizard reads that as "the
    import failed" and says so, while the statement is in the ledger.
    The obvious response to being told an import failed is to import
    the file again, so the false failure was a route to the one thing
    the whole deduplication design exists to prevent.
    """
    assert account.id is not None
    path = statement(tmp_path / "nov.csv", "03/11/2026,קפה לנדוור,-14.00")
    preview = service.preview(path, account_id=account.id)

    def explode() -> None:
        raise RuntimeError("database is locked")

    repos.database.analyse = explode  # type: ignore[method-assign]

    batch = service.commit(preview)

    assert batch.id is not None
    assert repos.transactions.count() == 1


def test_the_statistics_refresh_is_still_attempted(
    service: ImportService, repos: Repositories, account: Account, tmp_path: Path
) -> None:
    """The control. Swallowing the error must not become skipping the call.

    A stale plan is what S56 measured at 250 ms against a 300 ms target,
    so the refresh earns its place; it just may not fail the import.
    """
    assert account.id is not None
    path = statement(tmp_path / "nov.csv", "03/11/2026,קפה לנדוור,-14.00")
    preview = service.preview(path, account_id=account.id)
    called: list[bool] = []
    repos.database.analyse = lambda: called.append(True)  # type: ignore[method-assign]

    service.commit(preview)

    assert called == [True]


# ---------------------------------------------------------------------------
# Files another application wrote
# ---------------------------------------------------------------------------
#
# `ingest/foreign/` could read OFX and QIF from the day it was written and
# nothing ever handed it a file: every path into the program went through a
# column-mapping template, and neither format has columns. README promises
# both directions - "if this project is abandoned tomorrow, nothing is
# trapped" is half a promise if nothing can get in - so these are about the
# join rather than about the parsers, which have their own tests.

OFX_FILE = """OFXHEADER:100
DATA:OFXSGML
VERSION:102
ENCODING:UTF-8

<OFX>
<BANKMSGSRSV1><STMTTRNRS><STMTRS>
<BANKTRANLIST>
<STMTTRN>
<TRNTYPE>DEBIT
<DTPOSTED>20260302120000[2:GMT]
<TRNAMT>-820.40
<FITID>2026030201
<NAME>SHUFERSAL DEAL
<MEMO>weekly shop
</STMTTRN>
<STMTTRN>
<TRNTYPE>CREDIT
<DTPOSTED>20260305
<TRNAMT>9500.00
<FITID>2026030501
<NAME>SALARY
</STMTTRN>
</BANKTRANLIST>
</STMTRS></STMTTRNRS></BANKMSGSRSV1>
</OFX>
"""

QIF_FILE = """!Type:Bank
D03/15/2026
T-820.40
PSHUFERSAL DEAL
Mweekly shop
LFood:Groceries
^
D03/05/2026
T9500.00
PSALARY
LIncome:Salary
^
"""


def test_an_ofx_file_imports(
    service: ImportService, repos: Repositories, account: Account, tmp_path: Path
) -> None:
    path = tmp_path / "download.ofx"
    path.write_text(OFX_FILE, encoding="utf-8")
    assert account.id is not None

    preview = service.preview(path, account_id=account.id)

    assert len(preview.new) == 2
    assert preview.template.id == "foreign-ofx"
    service.commit(preview)
    assert repos.transactions.count() == 2


def test_a_qif_file_imports(
    service: ImportService, repos: Repositories, account: Account, tmp_path: Path
) -> None:
    path = tmp_path / "old-app.qif"
    path.write_text(QIF_FILE, encoding="utf-8")
    assert account.id is not None

    preview = service.preview(path, account_id=account.id)

    assert len(preview.new) == 2
    assert preview.template.id == "foreign-qif"
    service.commit(preview)
    assert repos.transactions.count() == 2


def test_a_foreign_import_writes_nothing_until_it_is_committed(
    service: ImportService, repos: Repositories, account: Account, tmp_path: Path
) -> None:
    path = tmp_path / "download.ofx"
    path.write_text(OFX_FILE, encoding="utf-8")
    assert account.id is not None

    service.preview(path, account_id=account.id)

    assert repos.transactions.count() == 0


def test_the_same_foreign_file_twice_adds_nothing(
    service: ImportService, repos: Repositories, account: Account, tmp_path: Path
) -> None:
    """The reason the foreign path computes this program's identity hash
    rather than trusting the file's own `FITID`: somebody migrating tries
    one month first, and the second run must recognise it."""
    path = tmp_path / "download.ofx"
    path.write_text(OFX_FILE, encoding="utf-8")
    assert account.id is not None

    service.commit(service.preview(path, account_id=account.id))
    again = service.preview(path, account_id=account.id)

    assert len(again.new) == 0
    assert len(again.duplicates) == 2


def test_a_qif_import_can_be_undone(
    service: ImportService, repos: Repositories, account: Account, tmp_path: Path
) -> None:
    path = tmp_path / "old-app.qif"
    path.write_text(QIF_FILE, encoding="utf-8")
    assert account.id is not None

    batch = service.commit(service.preview(path, account_id=account.id))
    assert batch.id is not None
    service.undo(batch.id)

    assert repos.transactions.count() == 0


def test_a_template_the_user_built_still_wins_over_the_extension(
    service: ImportService, account: Account, tmp_path: Path
) -> None:
    """Somebody whose own software writes a private `.qif` dialect has said
    what the file is. Being overruled by its name is worse than not reading
    it: the mapping they built would never be used."""
    path = tmp_path / "actually-a-csv.qif"
    path.write_text(f"{BANK_HEADER}\n01/03/2026,שופרסל,-820.40\n", encoding="utf-8")
    assert account.id is not None

    preview = service.preview(path, account_id=account.id, template=BANK_TEMPLATE)

    assert preview.template.id == "test-bank"
    assert len(preview.new) == 1
