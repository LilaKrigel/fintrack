"""Tests for export and backup (work package S50).

The build plan asks for four: a full round trip, a corrupted backup
refused, a scheduled backup firing, and the plaintext-export warning.

**The round trip is the acceptance criterion and it is tested as
one.** A stocked database is exported, a *fresh* database is made, the
export is read into it, and the second is dumped again - and the two
dumps are compared field by field. Comparing the file to itself would
prove nothing; comparing the databases proves the shape survives a
trip through plain data.

**The corrupted-backup test is really a test about the live
database.** It flips a byte in the archive, restores, and then asserts
that the original is still there and still openable. A restore that
refused but had already deleted something would pass a weaker test and
lose somebody's data.

**The schedule is tested as arithmetic about dates**, not by waiting:
`is_due` takes the last run and the clock, so a year of policy can be
checked in a millisecond.
"""

from __future__ import annotations

import csv
import io
import json
import zipfile
from collections.abc import Iterator
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from fintrack.core.models import (
    Account,
    AccountKind,
    Budget,
    BudgetPeriod,
    Category,
    CategoryKind,
    Merchant,
    Profile,
    Rule,
    RuleField,
    RuleMatch,
    Split,
    Tag,
    Transaction,
)
from fintrack.core.money import Money
from fintrack.storage.backup import (
    BACKUP_SUFFIX,
    CHUNK,
    CONTENTS,
    MANIFEST_NAME,
    BackupError,
    Cadence,
    Check,
    CorruptBackupError,
    Manifest,
    Policy,
    archives_in,
    backup_name,
    create,
    describe,
    digest_of,
    digest_of_bytes,
    is_due,
    latest,
    manifest_from,
    next_due,
    prune,
    read_manifest,
    restore,
    run_scheduled,
    taken_dates,
    verify,
)
from fintrack.storage.crypto import KdfParams
from fintrack.storage.db import Database
from fintrack.storage.exporter import (
    AMOUNTS_IN,
    ENCODING,
    PLAINTEXT_WARNING,
    SCHEMA_VERSION,
    TRANSACTION_COLUMNS,
    ExportError,
    dump,
    from_dict,
    read_json,
    restore_into,
    to_csv,
    write_csv,
    write_json,
    write_pdf,
    write_table_csv,
    write_xlsx,
)
from fintrack.storage.repositories import Repositories

FAST = KdfParams(time_cost=1, memory_cost=8, parallelism=1)
M = Money.parse
NOW = datetime(2026, 3, 15, 14, 7)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def database(tmp_path: Path) -> Iterator[Database]:
    made, _ = Database.create(tmp_path / "Household.fintrack", "pass", params=FAST)
    yield made
    if not made.is_closed:
        made.close()


@pytest.fixture
def repos(database: Database) -> Repositories:
    return Repositories(database)


@pytest.fixture
def stocked(repos: Repositories) -> Repositories:
    """One of everything, including the awkward ones: a split, a tag,
    a closed account, a rule and a budget."""
    me = repos.profiles.add(Profile(name="Me", color="#334455"))
    bank = repos.accounts.add(
        Account(
            name="Current",
            kind=AccountKind.CHECKING,
            opening_date=date(2025, 1, 1),
            opening_balance=M("5000"),
            profile_id=me.id,
            institution="Leumi",
        )
    )
    repos.accounts.add(
        Account(
            name="Old card",
            kind=AccountKind.CARD,
            opening_date=date(2024, 1, 1),
            is_closed=True,
        )
    )
    food = repos.categories.add(Category(name="Groceries", kind=CategoryKind.EXPENSE))
    house = repos.categories.add(Category(name="Household", kind=CategoryKind.EXPENSE))
    merchant = repos.merchants.add(Merchant(display_name="Shufersal", normalized_key="shufersal"))
    repos.tags.add(Tag(name="trip", color="#884422"))
    assert food.id is not None and bank.id is not None
    repos.budgets.add(
        Budget(
            category_id=food.id,
            period=BudgetPeriod.MONTH,
            period_start=date(2026, 3, 1),
            amount=M("2000"),
            rollover=True,
        )
    )
    repos.rules.add(
        Rule(
            field=RuleField.MERCHANT,
            match=RuleMatch.CONTAINS,
            pattern="shufersal",
            set_category_id=food.id,
            priority=5,
        )
    )

    plain = repos.transactions.add(
        Transaction(
            account_id=bank.id,
            purchase_date=date(2026, 3, 2),
            charge_date=date(2026, 3, 2),
            amount=M("-820.40"),
            merchant_raw="SHUFERSAL DEAL",
            identity_hash="x1".ljust(16, "0"),
            category_id=food.id,
            merchant_id=merchant.id,
            note="weekly shop",
        )
    )
    assert plain.id is not None

    split = repos.transactions.add(
        Transaction(
            account_id=bank.id,
            purchase_date=date(2026, 3, 9),
            charge_date=date(2026, 3, 9),
            amount=M("-1400"),
            merchant_raw="HOME CENTER",
            identity_hash="x2".ljust(16, "0"),
            category_id=house.id,
        )
    )
    assert split.id is not None and house.id is not None
    repos.transactions.set_splits(
        split.id,
        (
            Split(amount=M("-1000"), category_id=house.id, note="shelves"),
            Split(amount=M("-400"), category_id=food.id),
        ),
    )
    tag = repos.tags.find_by_name("trip")
    assert tag is not None and tag.id is not None
    repos.tags.attach(split.id, tag.id)
    return repos


@pytest.fixture
def fresh(tmp_path: Path) -> Iterator[Repositories]:
    database, _ = Database.create(tmp_path / "Fresh.fintrack", "pass", params=FAST)
    yield Repositories(database)
    database.close()


# ---------------------------------------------------------------------------
# The round trip
# ---------------------------------------------------------------------------


def test_an_export_holds_everything(stocked: Repositories) -> None:
    export = dump(stocked, now=NOW)
    assert export.version == SCHEMA_VERSION
    assert export.amounts_in == AMOUNTS_IN
    assert export.counts == {
        "profiles": 1,
        "accounts": 2,
        "categories": 2,
        "merchants": 1,
        "tags": 1,
        "budgets": 1,
        "rules": 1,
        "transactions": 2,
    }
    assert not export.is_empty


def test_an_account_keeps_its_opening_balance(stocked: Repositories) -> None:
    """A round trip of two zeros is a round trip that passes and
    loses five thousand shekels."""
    export = dump(stocked, now=NOW)
    current = next(row for row in export.accounts if row["name"] == "Current")
    assert current["opening_balance"] == M("5000").agorot
    assert current["institution"] == "Leumi"


def test_a_budget_keeps_its_rollover_flag(stocked: Repositories) -> None:
    export = dump(stocked, now=NOW)
    assert export.budgets[0]["rollover"] is True
    assert export.budgets[0]["amount"] == M("2000").agorot


def test_export_then_import_reproduces_the_original(
    stocked: Repositories, fresh: Repositories, tmp_path: Path
) -> None:
    """The acceptance criterion. Two databases compared, not a file
    compared with itself."""
    original = dump(stocked, now=NOW)
    path = write_json(tmp_path / "out.json", original)

    written = restore_into(fresh, read_json(path))
    assert written == original.counts

    again = dump(fresh, now=NOW)
    assert again.as_dict() == original.as_dict()


def test_a_split_survives_the_round_trip(stocked: Repositories, fresh: Repositories) -> None:
    restore_into(fresh, dump(stocked, now=NOW))
    rows = {row["merchant_raw"]: row for row in dump(fresh, now=NOW).transactions}
    parts = rows["HOME CENTER"]["splits"]

    assert len(parts) == 2
    assert sum(part["amount"] for part in parts) == M("-1400").agorot
    assert parts[0]["note"] == "shelves"


def test_a_tag_survives_the_round_trip(stocked: Repositories, fresh: Repositories) -> None:
    restore_into(fresh, dump(stocked, now=NOW))
    rows = {row["merchant_raw"]: row for row in dump(fresh, now=NOW).transactions}
    assert rows["HOME CENTER"]["tags"] == ["trip"]


def test_tags_come_out_in_a_settled_order(stocked: Repositories) -> None:
    """A set has no order, so two dumps of one database would differ
    and the round-trip comparison would fail at random."""
    row = next(
        item for item in stocked.transactions.page(None) if item.merchant_raw == "HOME CENTER"
    )
    assert row.id is not None
    for name in ("work", "aaa"):
        tag = stocked.tags.find_by_name(name) or stocked.tags.add(Tag(name=name))
        assert tag.id is not None
        stocked.tags.attach(row.id, tag.id)

    rows = {item["merchant_raw"]: item for item in dump(stocked, now=NOW).transactions}
    assert rows["HOME CENTER"]["tags"] == ["aaa", "trip", "work"]


def test_a_dump_reads_every_page(stocked: Repositories) -> None:
    """A page size of one over two rows: the answer must not depend on
    how many trips it took to fetch them."""
    one_page = dump(stocked, now=NOW)
    many = dump(stocked, now=NOW, page=1)
    assert many.as_dict() == one_page.as_dict()
    assert len(many.transactions) == 2


def test_a_closed_account_survives_the_round_trip(
    stocked: Repositories, fresh: Repositories
) -> None:
    """A dump that only listed open accounts would lose last year."""
    restore_into(fresh, dump(stocked, now=NOW))
    names = {row["name"]: row for row in dump(fresh, now=NOW).accounts}
    assert names["Old card"]["is_closed"]


def test_amounts_leave_as_whole_agorot(stocked: Repositories) -> None:
    """Never as "-820.40": a round trip through a decimal string is a
    round trip through a locale, and a comma for a point is a factor
    of a hundred."""
    export = dump(stocked, now=NOW)
    amounts = [row["amount"] for row in export.transactions]
    assert all(isinstance(amount, int) for amount in amounts)
    assert -82040 in amounts


def test_an_export_can_be_read_back(stocked: Repositories, tmp_path: Path) -> None:
    export = dump(stocked, now=NOW)
    path = write_json(tmp_path / "out.json", export)
    assert read_json(path).as_dict() == export.as_dict()


def test_an_export_from_the_future_is_refused() -> None:
    """A later version may rename a field, and a reader that guessed
    would import something subtly wrong rather than nothing."""
    with pytest.raises(ExportError, match="version"):
        from_dict({"version": 99, "amounts_in": AMOUNTS_IN, "exported_at": NOW.isoformat()})


def test_an_export_in_other_units_is_refused() -> None:
    with pytest.raises(ExportError, match="amounts are in"):
        from_dict(
            {"version": SCHEMA_VERSION, "amounts_in": "shekels", "exported_at": NOW.isoformat()}
        )


def test_an_empty_database_exports_an_empty_export(repos: Repositories) -> None:
    export = dump(repos, now=NOW)
    assert export.is_empty
    assert export.counts["transactions"] == 0


# ---------------------------------------------------------------------------
# Report exports
# ---------------------------------------------------------------------------

TABLE = [
    ("Name", "Amount", "Transactions"),
    ("Groceries", "₪-820.40", "3"),
    ("Household", "₪-1,400.00", "1"),
]


def test_a_csv_has_the_headers_and_the_rows(tmp_path: Path) -> None:
    path = write_table_csv(tmp_path / "report.csv", TABLE)
    # Read as bytes: `read_text` translates line endings, and the
    # endings are part of what a CSV promises.
    text = path.read_bytes().decode("utf-8-sig")

    assert text.startswith("Name,Amount,Transactions\r\n")
    assert "Groceries" in text
    assert text.count("\r\n") == 3


def test_a_csv_carries_a_byte_order_mark(tmp_path: Path) -> None:
    """Without it Excel on Windows reads UTF-8 as Windows-1255 and
    turns every Hebrew merchant into mojibake."""
    path = write_table_csv(tmp_path / "report.csv", TABLE)
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")


def test_a_csv_of_hebrew_comes_back_as_hebrew(tmp_path: Path) -> None:
    path = write_table_csv(tmp_path / "he.csv", [("שם", "סכום"), ("שופרסל", "₪-820.40")])
    assert "שופרסל" in path.read_text(encoding=ENCODING)


def test_a_full_csv_uses_the_documented_columns(stocked: Repositories, tmp_path: Path) -> None:
    export = dump(stocked, now=NOW)
    path = write_csv(tmp_path / "txns.csv", export.transactions, TRANSACTION_COLUMNS)
    payload = path.read_bytes()
    text = payload.decode("utf-8-sig")

    assert text.splitlines()[0] == ",".join(TRANSACTION_COLUMNS)
    assert payload.startswith(b"\xef\xbb\xbf"), "Excel needs the mark here too"
    assert text.count("\r\n") == 3, "two rows and a header"


def test_tags_become_one_cell(stocked: Repositories) -> None:
    """Semicolon-separated, not a Python list - `['trip']` in a
    spreadsheet cell is a bug somebody has to clean up by hand."""
    export = dump(stocked, now=NOW)
    rows = list(csv.reader(io.StringIO(to_csv(export.transactions, TRANSACTION_COLUMNS))))
    cells = [row[-1] for row in rows[1:]]

    assert "trip" in cells
    assert "['trip']" not in cells


def test_an_xlsx_holds_what_the_table_held(tmp_path: Path) -> None:
    from openpyxl import load_workbook

    path = write_xlsx(tmp_path / "report.xlsx", TABLE, title="March")
    sheet = load_workbook(path).active
    assert sheet is not None
    assert sheet.title == "March"
    assert [cell.value for cell in sheet[1]] == list(TABLE[0])
    assert sheet.max_row == len(TABLE)


def test_a_pdf_is_a_pdf(tmp_path: Path) -> None:
    path = write_pdf(tmp_path / "report.pdf", TABLE, title="March 2026")
    payload = path.read_bytes()

    assert payload.startswith(b"%PDF-1.4")
    assert payload.rstrip().endswith(b"%%EOF")
    assert b"/Type /Catalog" in payload
    assert b"March 2026" in payload
    assert b"Groceries" in payload


def test_a_pdf_has_its_header_row(tmp_path: Path) -> None:
    path = write_pdf(tmp_path / "report.pdf", TABLE, title="March")
    payload = path.read_bytes()
    assert b"Name   Amount   Transactions" in payload


def test_a_pdf_of_headers_alone_is_still_a_page(tmp_path: Path) -> None:
    """An empty report is a page saying so, not a file with no pages
    in it - which most readers refuse to open at all."""
    path = write_pdf(tmp_path / "bare.pdf", [TABLE[0]], title="Nothing")
    payload = path.read_bytes()
    assert payload.count(b"/Type /Page ") == 1
    assert b"Page 1 of 1" in payload


def test_a_pdf_escapes_what_would_end_a_string(tmp_path: Path) -> None:
    """An unescaped bracket in a merchant name ends the PDF string
    early and the rest of the page becomes operators."""
    path = write_pdf(tmp_path / "brackets.pdf", [("Name",), ("Shop (Tel Aviv)",)])
    payload = path.read_bytes()

    assert rb"Shop \(Tel Aviv\)" in payload
    assert payload.rstrip().endswith(b"%%EOF")


def test_a_long_pdf_runs_to_several_pages(tmp_path: Path) -> None:
    rows = [("Row", str(index), "1") for index in range(200)]
    path = write_pdf(tmp_path / "long.pdf", [TABLE[0], *rows])
    payload = path.read_bytes()

    assert payload.count(b"/Type /Page\n") == 0, "pages are written inline"
    assert payload.count(b"/Type /Page ") >= 4
    assert b"Page 1 of " in payload


def test_a_pdf_says_what_it_cannot_say(tmp_path: Path) -> None:
    """The base-14 fonts cannot encode Hebrew, so it comes out as
    question marks rather than as a broken file - and the CSV and
    XLSX exports carry it properly."""
    path = write_pdf(tmp_path / "he.pdf", [("Name",), ("שופרסל",)])
    assert b"??????" in path.read_bytes()


@pytest.mark.parametrize("writer", [write_table_csv, write_xlsx, write_pdf])
def test_a_table_export_needs_its_headers(tmp_path: Path, writer: object) -> None:
    assert callable(writer)
    with pytest.raises(ExportError, match="at least its headers"):
        writer(tmp_path / "empty", [])


def test_the_plaintext_warning_says_what_it_means() -> None:
    """One wording, here rather than in each screen that shows it."""
    assert "not encrypted" in PLAINTEXT_WARNING
    assert "delete it" in PLAINTEXT_WARNING


# ---------------------------------------------------------------------------
# Taking a backup
# ---------------------------------------------------------------------------


@pytest.fixture
def bundle(stocked: Repositories, database: Database, tmp_path: Path) -> Path:
    """A closed bundle on disk, which is what a backup copies.

    Closed, because Windows will not rename a folder with an open
    file in it - so a restore happens with the database shut, which
    is true of the real application too."""
    database.close()
    return tmp_path / "Household.fintrack"


def test_a_digest_reads_the_whole_file(tmp_path: Path) -> None:
    """Bigger than one chunk, because a digest of the first megabyte
    of a database is a digest that cannot tell two databases apart."""
    first = tmp_path / "big-a"
    second = tmp_path / "big-b"
    head = b"x" * (CHUNK + 16)
    first.write_bytes(head + b"one")
    second.write_bytes(head + b"two")

    assert digest_of(first) != digest_of(second)
    assert digest_of(first) == digest_of_bytes(first.read_bytes())


def test_a_bundle_missing_a_file_cannot_be_backed_up(bundle: Path, tmp_path: Path) -> None:
    """Half a bundle backed up without complaint is a backup that
    cannot be restored, found out at the worst moment."""
    (bundle / "keyring.json").unlink()
    with pytest.raises(BackupError, match="not a FinTrack database"):
        create(bundle, tmp_path / "backups", now=NOW)
    assert not list((tmp_path / "backups").glob("*")) if (tmp_path / "backups").is_dir() else True


def test_a_backup_holds_the_whole_bundle(bundle: Path, tmp_path: Path) -> None:
    archive = create(bundle, tmp_path / "backups", now=NOW)
    with zipfile.ZipFile(archive) as zipped:
        held = set(zipped.namelist())
    assert held == {*CONTENTS, MANIFEST_NAME}


def test_a_backup_is_named_for_when_it_was_taken(bundle: Path, tmp_path: Path) -> None:
    archive = create(bundle, tmp_path / "backups", now=NOW)
    assert archive.name == "Household-2026-03-15-1407" + BACKUP_SUFFIX
    assert backup_name(bundle, NOW) == archive.name


def test_a_backup_records_a_digest_for_every_file(bundle: Path, tmp_path: Path) -> None:
    archive = create(bundle, tmp_path / "backups", now=NOW)
    manifest = read_manifest(archive)

    assert set(manifest.names) == set(CONTENTS)
    assert manifest.taken_at == NOW
    assert manifest.source == "Household.fintrack"
    assert manifest.total_size > 0
    for name in CONTENTS:
        assert manifest.entry(name).digest == digest_of(bundle / name)


def test_a_backup_of_something_that_is_not_a_database_is_refused(tmp_path: Path) -> None:
    (tmp_path / "notes").mkdir()
    with pytest.raises(BackupError, match="not a FinTrack database"):
        create(tmp_path / "notes", tmp_path / "backups", now=NOW)


def test_two_backups_in_one_minute_do_not_collide(bundle: Path, tmp_path: Path) -> None:
    create(bundle, tmp_path / "backups", now=NOW)
    with pytest.raises(BackupError, match="already exists"):
        create(bundle, tmp_path / "backups", now=NOW)


def test_a_good_backup_verifies(bundle: Path, tmp_path: Path) -> None:
    check = verify(create(bundle, tmp_path / "backups", now=NOW))
    assert check.is_good
    assert check.problems == ()
    assert "2026-03-15" in check.sentence


def test_a_file_that_is_not_an_archive_does_not_verify(tmp_path: Path) -> None:
    path = tmp_path / ("junk" + BACKUP_SUFFIX)
    path.write_bytes(b"not a zip")
    check = verify(path)
    assert not check.is_good
    assert "not a backup archive" in check.sentence


def test_an_archive_with_no_manifest_does_not_verify(tmp_path: Path) -> None:
    path = tmp_path / ("bare" + BACKUP_SUFFIX)
    with zipfile.ZipFile(path, "w") as zipped:
        zipped.writestr("data.db", b"x")
    assert "no manifest" in verify(path).sentence


def test_a_manifest_from_the_future_is_refused() -> None:
    with pytest.raises(CorruptBackupError, match="version"):
        manifest_from(
            {"version": 99, "digest": "sha256", "taken_at": "", "source": "", "files": []}
        )


def test_a_manifest_checked_another_way_is_refused() -> None:
    with pytest.raises(CorruptBackupError, match="checked with"):
        manifest_from({"version": 1, "digest": "md5", "taken_at": "", "source": "", "files": []})


def test_a_manifest_that_is_not_an_object_is_refused() -> None:
    with pytest.raises(CorruptBackupError, match="not an object"):
        manifest_from(["files"])


def test_a_manifest_missing_a_field_is_refused() -> None:
    with pytest.raises(CorruptBackupError, match="cannot be read"):
        manifest_from({"version": 1, "digest": "sha256", "files": []})


def test_a_manifest_with_no_such_entry() -> None:
    manifest = Manifest(taken_at=NOW, source="x")
    with pytest.raises(BackupError, match="no entry for"):
        manifest.entry("data.db")


# ---------------------------------------------------------------------------
# A corrupted backup
# ---------------------------------------------------------------------------


def _corrupt(archive: Path) -> Path:
    """Rewrite the archive with one file's contents changed.

    A zip holds its own CRC, so flipping a byte in place would be
    caught by the zip reader rather than by the manifest - and it is
    the manifest that has to catch it, because the zip's CRC was
    computed from whatever was written.
    """
    broken = archive.with_name("broken" + BACKUP_SUFFIX)
    with zipfile.ZipFile(archive) as source, zipfile.ZipFile(broken, "w") as target:
        for name in source.namelist():
            payload = source.read(name)
            if name == "data.db":
                payload = payload + b"rot"
            target.writestr(name, payload)
    return broken


def test_a_corrupted_backup_does_not_verify(bundle: Path, tmp_path: Path) -> None:
    broken = _corrupt(create(bundle, tmp_path / "backups", now=NOW))
    check = verify(broken)
    assert not check.is_good
    assert any("data.db" in problem for problem in check.problems)


def _corrupt_in_place(archive: Path) -> Path:
    """Change a byte without changing the size.

    The size check and the digest check would otherwise cover for
    each other: an archive that grew is caught by the first, and only
    one that stayed the same size reaches the second."""
    same = archive.with_name("same-size" + BACKUP_SUFFIX)
    with zipfile.ZipFile(archive) as source, zipfile.ZipFile(same, "w") as target:
        for name in source.namelist():
            payload = source.read(name)
            if name == "data.db":
                payload = bytes([payload[0] ^ 0xFF]) + payload[1:]
            target.writestr(name, payload)
    return same


def test_a_corruption_that_kept_the_size_is_caught_by_its_digest(
    bundle: Path, tmp_path: Path
) -> None:
    same = _corrupt_in_place(create(bundle, tmp_path / "backups", now=NOW))
    check = verify(same)

    assert not check.is_good
    assert check.problems == ("data.db does not match its digest",)


def test_a_corruption_that_changed_the_size_is_caught_by_its_size(
    bundle: Path, tmp_path: Path
) -> None:
    broken = _corrupt(create(bundle, tmp_path / "backups", now=NOW))
    check = verify(broken)

    assert not check.is_good
    assert any("bytes and should be" in problem for problem in check.problems)


def test_an_archive_missing_a_file_and_its_manifest_entry(bundle: Path, tmp_path: Path) -> None:
    """The manifest agrees with the archive and both are wrong, so
    only the list of what a bundle *is* catches it."""
    archive = create(bundle, tmp_path / "backups", now=NOW)
    thin = tmp_path / ("agreed" + BACKUP_SUFFIX)
    with zipfile.ZipFile(archive) as source, zipfile.ZipFile(thin, "w") as target:
        payload = json.loads(source.read(MANIFEST_NAME))
        payload["files"] = [item for item in payload["files"] if item["name"] != "keyring.json"]
        target.writestr(MANIFEST_NAME, json.dumps(payload))
        target.writestr("data.db", source.read("data.db"))

    check = verify(thin)
    assert check.problems == ("keyring.json is missing from the archive",)


def test_a_check_with_no_manifest_is_not_good(tmp_path: Path) -> None:
    """Both halves matter: no manifest is not good, and neither is a
    manifest with problems beside it."""
    assert not Check(tmp_path / "x", None, ()).is_good
    assert not Check(tmp_path / "x", Manifest(taken_at=NOW, source="s"), ("bad",)).is_good
    assert Check(tmp_path / "x", Manifest(taken_at=NOW, source="s"), ()).is_good


def test_a_corrupted_backup_is_refused_rather_than_restored(bundle: Path, tmp_path: Path) -> None:
    """And the live database is still there afterwards, which is the
    half of this that matters."""
    broken = _corrupt(create(bundle, tmp_path / "backups", now=NOW))
    before = digest_of(bundle / "data.db")

    with pytest.raises(CorruptBackupError, match="refusing to restore"):
        restore(broken, bundle)

    assert bundle.is_dir()
    assert digest_of(bundle / "data.db") == before

    reopened = Database.open(bundle, "pass")
    try:
        assert Repositories(reopened).transactions.count() == 2
    finally:
        reopened.close()


def test_a_truncated_archive_is_refused(bundle: Path, tmp_path: Path) -> None:
    archive = create(bundle, tmp_path / "backups", now=NOW)
    payload = archive.read_bytes()
    archive.write_bytes(payload[: len(payload) // 2])

    with pytest.raises(CorruptBackupError):
        restore(archive, bundle)
    assert bundle.is_dir()


def test_an_archive_missing_a_file_is_refused(bundle: Path, tmp_path: Path) -> None:
    archive = create(bundle, tmp_path / "backups", now=NOW)
    thin = tmp_path / ("thin" + BACKUP_SUFFIX)
    with zipfile.ZipFile(archive) as source, zipfile.ZipFile(thin, "w") as target:
        for name in source.namelist():
            if name != "keyring.json":
                target.writestr(name, source.read(name))

    check = verify(thin)
    assert not check.is_good
    assert any("keyring.json" in problem for problem in check.problems)


# ---------------------------------------------------------------------------
# Restoring
# ---------------------------------------------------------------------------


def test_a_backup_restores_over_the_live_database(bundle: Path, tmp_path: Path) -> None:
    archive = create(bundle, tmp_path / "backups", now=NOW)

    # Change the database after the backup, then put the backup back.
    changed = Database.open(bundle, "pass")
    try:
        repos = Repositories(changed)
        doomed = next(row.id for row in repos.transactions.page(None) if row.id is not None)
        repos.transactions.delete(doomed)
        assert repos.transactions.count() == 1
    finally:
        changed.close()

    found = restore(archive, bundle)
    assert found.replaced
    assert found.set_aside is None

    reopened = Database.open(bundle, "pass")
    try:
        assert Repositories(reopened).transactions.count() == 2
    finally:
        reopened.close()


def test_a_restore_can_keep_what_it_replaced(bundle: Path, tmp_path: Path) -> None:
    archive = create(bundle, tmp_path / "backups", now=NOW)
    found = restore(archive, bundle, keep_replaced=True)

    assert found.set_aside is not None
    assert found.set_aside.is_dir()
    assert (found.set_aside / "data.db").is_file()


def test_a_restore_into_nothing_is_not_a_replacement(bundle: Path, tmp_path: Path) -> None:
    archive = create(bundle, tmp_path / "backups", now=NOW)
    elsewhere = tmp_path / "Restored.fintrack"

    found = restore(archive, elsewhere)
    assert not found.replaced
    assert found.set_aside is None
    assert elsewhere.is_dir()


def test_a_restored_database_opens_with_the_same_passphrase(bundle: Path, tmp_path: Path) -> None:
    """The archive holds the encrypted file and the keyring beside it,
    so nothing here ever saw a key."""
    archive = create(bundle, tmp_path / "backups", now=NOW)
    elsewhere = tmp_path / "Elsewhere.fintrack"
    restore(archive, elsewhere)

    reopened = Database.open(elsewhere, "pass")
    try:
        assert Repositories(reopened).accounts.list_all(include_closed=True)
    finally:
        reopened.close()


def test_a_restore_leaves_no_staging_folder_behind(bundle: Path, tmp_path: Path) -> None:
    archive = create(bundle, tmp_path / "backups", now=NOW)
    restore(archive, bundle)
    assert not (tmp_path / "Household.fintrack.incoming").exists()


# ---------------------------------------------------------------------------
# Scheduling
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("cadence", "days", "due"),
    [
        (Cadence.DAILY, 0, False),
        (Cadence.DAILY, 1, True),
        (Cadence.WEEKLY, 6, False),
        (Cadence.WEEKLY, 7, True),
        (Cadence.MONTHLY, 29, False),
        (Cadence.MONTHLY, 30, True),
        (Cadence.OFF, 365, False),
    ],
)
def test_when_a_backup_is_owed(cadence: Cadence, days: int, due: bool) -> None:
    policy = Policy(cadence=cadence)
    assert is_due(policy, NOW - timedelta(days=days), NOW) is due


def test_a_policy_that_has_never_run_is_always_owed() -> None:
    """The first backup is the one most likely to be missing."""
    assert is_due(Policy(cadence=Cadence.MONTHLY), None, NOW)
    assert not is_due(Policy(cadence=Cadence.OFF), None, NOW)


def test_when_the_next_one_falls() -> None:
    """Counted from the last run, not from now: a backup three days
    overdue is due now and not in another week."""
    overdue = NOW - timedelta(days=10)
    assert next_due(Policy(cadence=Cadence.WEEKLY), overdue, NOW) == overdue + timedelta(days=7)
    assert next_due(Policy(cadence=Cadence.WEEKLY), NOW, NOW) == NOW + timedelta(days=7)
    assert next_due(Policy(cadence=Cadence.WEEKLY), None, NOW) == NOW
    assert next_due(Policy(cadence=Cadence.OFF), NOW, NOW) is None


def test_a_policy_that_keeps_nothing_is_refused() -> None:
    with pytest.raises(BackupError, match="keeps nothing"):
        Policy(keep=0)


def test_a_scheduled_backup_fires_when_it_is_owed(bundle: Path, tmp_path: Path) -> None:
    policy = Policy(cadence=Cadence.WEEKLY, folder=tmp_path / "backups")
    made = run_scheduled(bundle, policy, last=None, now=NOW)

    assert made is not None
    assert made.is_file()
    assert verify(made).is_good


def test_a_scheduled_backup_does_not_fire_when_it_is_not(bundle: Path, tmp_path: Path) -> None:
    policy = Policy(cadence=Cadence.WEEKLY, folder=tmp_path / "backups")
    assert run_scheduled(bundle, policy, last=NOW - timedelta(days=1), now=NOW) is None
    assert archives_in(tmp_path / "backups") == []


def test_a_schedule_needs_somewhere_to_put_it(bundle: Path) -> None:
    with pytest.raises(BackupError, match="somewhere to put it"):
        run_scheduled(bundle, Policy(cadence=Cadence.DAILY), last=None, now=NOW)


def test_a_schedule_prunes_as_it_goes(bundle: Path, tmp_path: Path) -> None:
    """One function, so a caller cannot back up and forget to prune -
    which is how a backup folder becomes the largest thing on a
    machine."""
    folder = tmp_path / "backups"
    policy = Policy(cadence=Cadence.DAILY, keep=3, folder=folder)
    for day in range(6):
        run_scheduled(bundle, policy, last=None, now=NOW + timedelta(days=day))

    kept = archives_in(folder)
    assert len(kept) == 3
    assert kept[0].name > kept[-1].name, "newest first"


def test_pruning_says_what_it_deleted(bundle: Path, tmp_path: Path) -> None:
    folder = tmp_path / "backups"
    for day in range(5):
        create(bundle, folder, now=NOW + timedelta(days=day))

    gone = prune(folder, Policy(keep=2))
    assert len(gone) == 3
    assert all(not path.exists() for path in gone)
    assert len(archives_in(folder)) == 2


def test_the_newest_backup_is_findable(bundle: Path, tmp_path: Path) -> None:
    folder = tmp_path / "backups"
    create(bundle, folder, now=NOW)
    newest = create(bundle, folder, now=NOW + timedelta(days=1))

    assert latest(folder) == newest
    assert latest(tmp_path / "nothing") is None


def test_an_empty_folder_holds_no_backups(tmp_path: Path) -> None:
    assert archives_in(tmp_path / "nothing") == []


def test_a_folder_of_backups_can_be_described(bundle: Path, tmp_path: Path) -> None:
    folder = tmp_path / "backups"
    create(bundle, folder, now=NOW)
    lines = describe(archives_in(folder))

    assert len(lines) == 1
    assert "2026-03-15" in lines[0]


def test_the_days_backups_were_taken(bundle: Path, tmp_path: Path) -> None:
    folder = tmp_path / "backups"
    create(bundle, folder, now=NOW)
    create(bundle, folder, now=NOW + timedelta(days=2))
    (folder / ("junk" + BACKUP_SUFFIX)).write_bytes(b"not a zip")

    assert taken_dates(archives_in(folder)) == [date(2026, 3, 17), date(2026, 3, 15)]


def test_a_manifest_reads_back_what_was_written(bundle: Path, tmp_path: Path) -> None:
    archive = create(bundle, tmp_path / "backups", now=NOW)
    with zipfile.ZipFile(archive) as zipped:
        payload = json.loads(zipped.read(MANIFEST_NAME))
    assert manifest_from(payload).as_dict() == read_manifest(archive).as_dict()
