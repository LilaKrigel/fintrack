"""Getting the data out, in shapes somebody else can read.

Two different promises live in this file and it is worth being clear
which is which.

**A full export is a round trip.** Everything the database holds, in a
documented shape, such that importing it into an empty database gives
back what you started with. That is the promise that makes this
application safe to leave: a person who stops trusting it can take
their data somewhere else, and the test for it is an actual round trip
rather than an inspection of the output.

**A report export is a picture.** CSV, XLSX and PDF of the rows a
screen is showing, for sending to an accountant. It reproduces what is
on screen and nothing more - no ids, no internal fields - and it does
not come back in.

**Every export is plaintext.** The database is encrypted and an export
is not, which is the whole point of one and also the thing a person
has to be told before they write it to their desktop.
`PLAINTEXT_WARNING` is that sentence, kept here rather than in the
interface so that there is one wording and every caller shows it.

**Money leaves as integer agorot.** A full export writes `-82040` and
says so in its header, because a round trip through `-820.40` is a
round trip through a decimal separator and a locale, and the first
machine with a comma for a point loses a factor of a hundred. The
*report* exports write what the screen wrote, because those are for
reading.

**Nothing here touches the network and nothing here opens a database.**
It takes repositories or rows and returns bytes or writes a file, so
the layering test holds and so does the privacy claim.
"""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Final

from fintrack.core.models import (
    Account,
    AccountKind,
    Budget,
    BudgetPeriod,
    Category,
    CategoryKind,
    CategorySource,
    Merchant,
    Profile,
    Rule,
    RuleField,
    RuleMatch,
    Split,
    Tag,
    Transaction,
    TransactionStatus,
)
from fintrack.core.money import Money

SCHEMA_VERSION: Final = 1
"""The shape of a full export. A reader checks it and refuses a
version it does not know, rather than guessing at a field."""

AMOUNTS_IN: Final = "agorot"
"""Written into every export's header. An exported amount is a whole
number of agorot and never a decimal string - a round trip through
"-820.40" is a round trip through a decimal separator, and the first
machine with a comma for a point loses a factor of a hundred."""

PLAINTEXT_WARNING: Final = (
    "This file is not encrypted. It holds every transaction, account "
    "and balance in plain text, readable by anybody who opens it. "
    "Keep it somewhere you would keep a bank statement, and delete it "
    "when you are done."
)

ENCODING: Final = "utf-8-sig"
"""A BOM, because Excel on Windows reads a UTF-8 CSV without one as
Windows-1255 and turns every Hebrew merchant into mojibake. The BOM is
the difference between a file that opens and a file that looks
broken."""


class ExportError(ValueError):
    """An export that cannot be produced or read as given."""


# ---------------------------------------------------------------------------
# The shape of a full export
# ---------------------------------------------------------------------------


def _money(amount: Money) -> int:
    return amount.agorot


def _day(value: date) -> str:
    return value.isoformat()


def _maybe_day(value: date | None) -> str | None:
    return None if value is None else value.isoformat()


def profile_row(profile: Profile) -> dict[str, Any]:
    return {
        "id": profile.id,
        "name": profile.name,
        "color": profile.color,
        "display_order": profile.display_order,
    }


def account_row(account: Account) -> dict[str, Any]:
    return {
        "id": account.id,
        "name": account.name,
        "kind": account.kind.value,
        "opening_date": _day(account.opening_date),
        "opening_balance": _money(account.opening_balance),
        "profile_id": account.profile_id,
        "institution": account.institution,
        "currency": account.currency,
        "charge_day": account.charge_day,
        "is_closed": account.is_closed,
        "display_order": account.display_order,
    }


def category_row(category: Category) -> dict[str, Any]:
    return {
        "id": category.id,
        "name": category.name,
        "kind": category.kind.value,
        "parent_id": category.parent_id,
        "icon": category.icon,
        "color": category.color,
        "display_order": category.display_order,
    }


def merchant_row(merchant: Merchant) -> dict[str, Any]:
    return {
        "id": merchant.id,
        "display_name": merchant.display_name,
        "normalized_key": merchant.normalized_key,
        "default_category_id": merchant.default_category_id,
    }


def tag_row(tag: Tag) -> dict[str, Any]:
    return {"id": tag.id, "name": tag.name, "color": tag.color}


def budget_row(budget: Budget) -> dict[str, Any]:
    return {
        "id": budget.id,
        "category_id": budget.category_id,
        "period": budget.period.value,
        "period_start": _day(budget.period_start),
        "amount": _money(budget.amount),
        "rollover": budget.rollover,
    }


def rule_row(rule: Rule) -> dict[str, Any]:
    return {
        "id": rule.id,
        "field": rule.field.value,
        "match": rule.match.value,
        "pattern": rule.pattern,
        "priority": rule.priority,
        "amount_min": None if rule.amount_min is None else _money(rule.amount_min),
        "amount_max": None if rule.amount_max is None else _money(rule.amount_max),
        "account_id": rule.account_id,
        "set_category_id": rule.set_category_id,
        "set_merchant_id": rule.set_merchant_id,
        "set_tag_id": rule.set_tag_id,
        "enabled": rule.enabled,
    }


def split_row(split: Split) -> dict[str, Any]:
    return {
        "amount": _money(split.amount),
        "category_id": split.category_id,
        "note": split.note,
    }


def transaction_row(transaction: Transaction) -> dict[str, Any]:
    """One transaction, splits and tags included.

    Written as one object rather than three tables because a
    transaction and its parts are one thing to a person, and because
    a reader that had to join them could get the join wrong.
    """
    return {
        "id": transaction.id,
        "account_id": transaction.account_id,
        "purchase_date": _day(transaction.purchase_date),
        "charge_date": _day(transaction.charge_date),
        "amount": _money(transaction.amount),
        "merchant_raw": transaction.merchant_raw,
        "identity_hash": transaction.identity_hash,
        "occurrence_index": transaction.occurrence_index,
        "dates_are_same_source": transaction.dates_are_same_source,
        "currency": transaction.currency,
        "original_amount": (
            None if transaction.original_amount is None else _money(transaction.original_amount)
        ),
        "original_currency": transaction.original_currency,
        "merchant_id": transaction.merchant_id,
        "category_id": transaction.category_id,
        "note": transaction.note,
        "status": transaction.status.value,
        "transfer_id": transaction.transfer_id,
        "installment_id": transaction.installment_id,
        "installment_number": transaction.installment_number,
        "billing_cycle_id": transaction.billing_cycle_id,
        "refund_of_txn_id": transaction.refund_of_txn_id,
        "category_source": (
            None if transaction.category_source is None else transaction.category_source.value
        ),
        "confidence": transaction.confidence,
        "splits": [split_row(split) for split in transaction.splits],
        "tags": sorted(transaction.tags),
    }


# ---------------------------------------------------------------------------
# Reading one back
# ---------------------------------------------------------------------------


def to_profile(row: Mapping[str, Any]) -> Profile:
    return Profile(
        name=row["name"],
        id=row["id"],
        color=row["color"],
        display_order=row["display_order"],
    )


def to_account(row: Mapping[str, Any]) -> Account:
    return Account(
        name=row["name"],
        kind=AccountKind(row["kind"]),
        opening_date=date.fromisoformat(row["opening_date"]),
        opening_balance=Money.from_agorot(row["opening_balance"]),
        id=row["id"],
        profile_id=row["profile_id"],
        institution=row["institution"],
        currency=row["currency"],
        charge_day=row["charge_day"],
        is_closed=row["is_closed"],
        display_order=row["display_order"],
    )


def to_category(row: Mapping[str, Any]) -> Category:
    return Category(
        name=row["name"],
        kind=CategoryKind(row["kind"]),
        id=row["id"],
        parent_id=row["parent_id"],
        icon=row["icon"],
        color=row["color"],
        display_order=row["display_order"],
    )


def to_merchant(row: Mapping[str, Any]) -> Merchant:
    return Merchant(
        display_name=row["display_name"],
        normalized_key=row["normalized_key"],
        id=row["id"],
        default_category_id=row["default_category_id"],
    )


def to_tag(row: Mapping[str, Any]) -> Tag:
    return Tag(name=row["name"], id=row["id"], color=row["color"])


def to_budget(row: Mapping[str, Any]) -> Budget:
    return Budget(
        category_id=row["category_id"],
        period=BudgetPeriod(row["period"]),
        period_start=date.fromisoformat(row["period_start"]),
        amount=Money.from_agorot(row["amount"]),
        id=row["id"],
        rollover=row["rollover"],
    )


def to_rule(row: Mapping[str, Any]) -> Rule:
    return Rule(
        field=RuleField(row["field"]),
        match=RuleMatch(row["match"]),
        pattern=row["pattern"],
        id=row["id"],
        priority=row["priority"],
        amount_min=(None if row["amount_min"] is None else Money.from_agorot(row["amount_min"])),
        amount_max=(None if row["amount_max"] is None else Money.from_agorot(row["amount_max"])),
        account_id=row["account_id"],
        set_category_id=row["set_category_id"],
        set_merchant_id=row["set_merchant_id"],
        set_tag_id=row["set_tag_id"],
        enabled=row["enabled"],
    )


def to_transaction(row: Mapping[str, Any]) -> Transaction:
    return Transaction(
        account_id=row["account_id"],
        purchase_date=date.fromisoformat(row["purchase_date"]),
        charge_date=date.fromisoformat(row["charge_date"]),
        amount=Money.from_agorot(row["amount"]),
        merchant_raw=row["merchant_raw"],
        identity_hash=row["identity_hash"],
        id=row["id"],
        occurrence_index=row["occurrence_index"],
        dates_are_same_source=row["dates_are_same_source"],
        currency=row["currency"],
        original_amount=(
            None if row["original_amount"] is None else Money.from_agorot(row["original_amount"])
        ),
        original_currency=row["original_currency"],
        merchant_id=row["merchant_id"],
        category_id=row["category_id"],
        note=row["note"],
        status=TransactionStatus(row["status"]),
        transfer_id=row["transfer_id"],
        installment_id=row["installment_id"],
        installment_number=row["installment_number"],
        billing_cycle_id=row["billing_cycle_id"],
        refund_of_txn_id=row["refund_of_txn_id"],
        category_source=(
            None if row["category_source"] is None else CategorySource(row["category_source"])
        ),
        confidence=row["confidence"],
        splits=tuple(
            Split(
                amount=Money.from_agorot(part["amount"]),
                category_id=part["category_id"],
                note=part["note"],
            )
            for part in row["splits"]
        ),
        tags=frozenset(row["tags"]),
    )


# ---------------------------------------------------------------------------
# A whole database
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Export:
    """Everything, as plain data. No `Money`, no `date`, no enums."""

    exported_at: datetime
    version: int = SCHEMA_VERSION
    amounts_in: str = AMOUNTS_IN
    profiles: tuple[dict[str, Any], ...] = ()
    accounts: tuple[dict[str, Any], ...] = ()
    categories: tuple[dict[str, Any], ...] = ()
    merchants: tuple[dict[str, Any], ...] = ()
    tags: tuple[dict[str, Any], ...] = ()
    budgets: tuple[dict[str, Any], ...] = ()
    rules: tuple[dict[str, Any], ...] = ()
    transactions: tuple[dict[str, Any], ...] = ()

    @property
    def counts(self) -> dict[str, int]:
        """How much of each thing, for the sentence a person is shown."""
        return {
            "profiles": len(self.profiles),
            "accounts": len(self.accounts),
            "categories": len(self.categories),
            "merchants": len(self.merchants),
            "tags": len(self.tags),
            "budgets": len(self.budgets),
            "rules": len(self.rules),
            "transactions": len(self.transactions),
        }

    @property
    def is_empty(self) -> bool:
        return not any(self.counts.values())

    def as_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "amounts_in": self.amounts_in,
            "exported_at": self.exported_at.isoformat(),
            "profiles": list(self.profiles),
            "accounts": list(self.accounts),
            "categories": list(self.categories),
            "merchants": list(self.merchants),
            "tags": list(self.tags),
            "budgets": list(self.budgets),
            "rules": list(self.rules),
            "transactions": list(self.transactions),
        }


def from_dict(payload: Mapping[str, Any]) -> Export:
    """Read an export back, refusing a version this does not know.

    Refusing is the point: a future version may rename a field, and a
    reader that guessed would import something subtly wrong rather
    than nothing at all.
    """
    version = payload.get("version")
    if version != SCHEMA_VERSION:
        raise ExportError(
            f"this export says version {version!r} and this reads version {SCHEMA_VERSION}"
        )
    if payload.get("amounts_in") != AMOUNTS_IN:
        raise ExportError(
            f"this export says amounts are in {payload.get('amounts_in')!r}, not {AMOUNTS_IN}"
        )
    return Export(
        exported_at=datetime.fromisoformat(payload["exported_at"]),
        version=version,
        amounts_in=payload["amounts_in"],
        profiles=tuple(payload.get("profiles", ())),
        accounts=tuple(payload.get("accounts", ())),
        categories=tuple(payload.get("categories", ())),
        merchants=tuple(payload.get("merchants", ())),
        tags=tuple(payload.get("tags", ())),
        budgets=tuple(payload.get("budgets", ())),
        rules=tuple(payload.get("rules", ())),
        transactions=tuple(payload.get("transactions", ())),
    )


def dump(repos: Any, *, now: datetime | None = None, page: int = 500) -> Export:
    """Everything the database holds.

    Transactions are read one at a time by id rather than in pages,
    because `page` deliberately does not load splits or tags and an
    export without them is not a round trip.
    """
    when = now if now is not None else datetime.now()
    ids = _transaction_ids(repos, page=page)
    return Export(
        exported_at=when,
        profiles=tuple(profile_row(item) for item in repos.profiles.list_all()),
        accounts=tuple(account_row(item) for item in repos.accounts.list_all(include_closed=True)),
        categories=tuple(category_row(item) for item in repos.categories.list_all()),
        merchants=tuple(merchant_row(item) for item in repos.merchants.list_all()),
        tags=tuple(tag_row(item) for item in repos.tags.list_all()),
        budgets=tuple(budget_row(item) for item in _all_budgets(repos)),
        rules=tuple(rule_row(item) for item in repos.rules.list_all()),
        transactions=tuple(transaction_row(repos.transactions.get(found)) for found in ids),
    )


def _transaction_ids(repos: Any, *, page: int) -> list[int]:
    found: list[int] = []
    offset = 0
    while True:
        rows = repos.transactions.page(None, limit=page, offset=offset, descending=False)
        found.extend(row.id for row in rows if row.id is not None)
        if len(rows) < page:
            return found
        offset += page


def _all_budgets(repos: Any) -> list[Budget]:
    """Every budget, by asking for each period that has one.

    `BudgetRepository.for_period` is the only reader there is, so a
    dump collects the distinct starts from the ledger's own span. The
    alternative - a `list_all` on that repository - is S07's to add,
    and the gap is recorded in docs/BUILD_PLAN.md.
    """
    found: list[Budget] = []
    seen: set[tuple[int, str]] = set()
    for period in (BudgetPeriod.MONTH, BudgetPeriod.YEAR):
        for start in _budget_starts(repos, period):
            for budget in repos.budgets.for_period(period, start):
                key = (budget.category_id, f"{period.value}:{budget.period_start}")
                if key not in seen:
                    seen.add(key)
                    found.append(budget)
    return found


def _budget_starts(repos: Any, period: BudgetPeriod) -> list[date]:
    rows = repos.connection.execute(
        "SELECT DISTINCT period_start FROM budget WHERE period_type = ?", (period.value,)
    )
    return [date.fromisoformat(row["period_start"]) for row in rows]


def restore_into(repos: Any, export: Export) -> dict[str, int]:
    """Put an export into an empty database, and say what went in.

    Written in dependency order - people, then accounts and
    categories, then the things that point at them - because a
    foreign key does not care what order a person thinks in.
    """
    written = dict.fromkeys(export.counts, 0)
    for row in export.profiles:
        repos.profiles.add(to_profile(row))
        written["profiles"] += 1
    for row in export.accounts:
        repos.accounts.add(to_account(row))
        written["accounts"] += 1
    for row in export.categories:
        repos.categories.add(to_category(row))
        written["categories"] += 1
    for row in export.merchants:
        repos.merchants.add(to_merchant(row))
        written["merchants"] += 1
    for row in export.tags:
        repos.tags.add(to_tag(row))
        written["tags"] += 1
    for row in export.budgets:
        repos.budgets.add(to_budget(row))
        written["budgets"] += 1
    for row in export.rules:
        repos.rules.add(to_rule(row))
        written["rules"] += 1
    for row in export.transactions:
        _restore_transaction(repos, row)
        written["transactions"] += 1
    return written


def _restore_transaction(repos: Any, row: Mapping[str, Any]) -> None:
    transaction = to_transaction(row)
    # `add` writes the splits with the row, so there is no
    # `set_splits` here: calling it as well was indistinguishable from
    # not calling it. Tags are different - they live in their own
    # table with their own ids, and nothing attaches them for you.
    saved = repos.transactions.add(transaction)
    for name in transaction.tags:
        tag = repos.tags.find_by_name(name) or repos.tags.add(Tag(name=name))
        assert saved.id is not None and tag.id is not None
        repos.tags.attach(saved.id, tag.id)


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------


def write_json(path: Path, export: Export) -> Path:
    path.write_text(json.dumps(export.as_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def read_json(path: Path) -> Export:
    return from_dict(json.loads(path.read_text(encoding="utf-8")))


TRANSACTION_COLUMNS: Final = (
    "id",
    "account_id",
    "purchase_date",
    "charge_date",
    "amount",
    "merchant_raw",
    "category_id",
    "note",
    "status",
    "tags",
)
"""The CSV shape, documented here and nowhere else. A spreadsheet is a
flat thing, so splits do not survive it - the JSON export is the round
trip and the CSV is for reading."""


def to_csv(rows: Sequence[Mapping[str, Any]], columns: Sequence[str]) -> str:
    """Rows as CSV text, with `\\r\\n` endings as the format says.

    Built in memory rather than streamed, because the biggest export
    this application makes is tens of thousands of short rows and a
    person pressing Export waits for a file either way.
    """
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(columns)
    for row in rows:
        writer.writerow([_cell(row.get(name)) for name in columns])
    return buffer.getvalue()


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, list):
        return ";".join(str(item) for item in value)
    return str(value)


def write_csv(path: Path, rows: Sequence[Mapping[str, Any]], columns: Sequence[str]) -> Path:
    path.write_text(to_csv(rows, columns), encoding=ENCODING, newline="")
    return path


def write_table_csv(path: Path, table: Sequence[Sequence[str]]) -> Path:
    """A screen's rows, headers first, exactly as shown."""
    if not table:
        raise ExportError("a table export needs at least its headers")
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerows(table)
    path.write_text(buffer.getvalue(), encoding=ENCODING, newline="")
    return path


def write_xlsx(path: Path, table: Sequence[Sequence[str]], *, title: str = "Report") -> Path:
    """A screen's rows as a spreadsheet.

    openpyxl is already a dependency - the import pipeline reads
    `.xlsx` with it - so writing one adds nothing to the build.
    """
    from openpyxl import Workbook

    if not table:
        raise ExportError("a table export needs at least its headers")
    book = Workbook()
    sheet = book.active
    sheet.title = title[:31] or "Report"
    for row in table:
        sheet.append(list(row))
    book.save(path)
    return path


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------

PAGE_WIDTH: Final = 595
PAGE_HEIGHT: Final = 842
"""A4 at 72 points to the inch, rounded to whole points."""

MARGIN: Final = 48
LINE_HEIGHT: Final = 14
FONT_SIZE: Final = 9
TITLE_SIZE: Final = 14
ROWS_PER_PAGE: Final = (PAGE_HEIGHT - 2 * MARGIN - 3 * LINE_HEIGHT) // LINE_HEIGHT


def write_pdf(path: Path, table: Sequence[Sequence[str]], *, title: str = "Report") -> Path:
    """A screen's rows as a PDF, written by hand.

    No PDF library is a dependency of this application and adding one
    to print a table of text would be a poor trade: the plan is a
    single executable, and every dependency is weight in it. What is
    here writes one kind of document - a titled table in Helvetica on
    A4, paginated - and refuses anything else. It is not a PDF writer.

    Non-Latin text is the known limit. The base-14 fonts a reader is
    guaranteed to have cannot encode Hebrew, so Hebrew merchant names
    come out as question marks; the CSV and XLSX exports carry them
    properly, and this is recorded in docs/BUILD_PLAN.md rather than
    hidden behind a font nobody has.
    """
    if not table:
        raise ExportError("a table export needs at least its headers")
    pages = _pdf_pages(table, title)
    path.write_bytes(_pdf_document(pages))
    return path


def _pdf_pages(table: Sequence[Sequence[str]], title: str) -> list[str]:
    """Each page as a content stream."""
    headers, *rows = table
    chunks = [rows[at : at + ROWS_PER_PAGE] for at in range(0, len(rows), ROWS_PER_PAGE)]
    if not chunks:
        chunks = [[]]
    return [
        _pdf_page(title, headers, chunk, number, len(chunks))
        for number, chunk in enumerate(chunks, 1)
    ]


def _pdf_page(
    title: str,
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
    number: int,
    total: int,
) -> str:
    top = PAGE_HEIGHT - MARGIN
    parts = [
        "BT",
        f"/F2 {TITLE_SIZE} Tf",
        f"1 0 0 1 {MARGIN} {top} Tm",
        f"({_pdf_text(title)}) Tj",
        "ET",
        "BT",
        f"/F2 {FONT_SIZE} Tf",
        f"1 0 0 1 {MARGIN} {top - 2 * LINE_HEIGHT} Tm",
        f"({_pdf_text(_pdf_row(headers))}) Tj",
        "ET",
    ]
    cursor = top - 3 * LINE_HEIGHT
    for row in rows:
        parts.extend(
            [
                "BT",
                f"/F1 {FONT_SIZE} Tf",
                f"1 0 0 1 {MARGIN} {cursor} Tm",
                f"({_pdf_text(_pdf_row(row))}) Tj",
                "ET",
            ]
        )
        cursor -= LINE_HEIGHT
    parts.extend(
        [
            "BT",
            f"/F1 {FONT_SIZE} Tf",
            f"1 0 0 1 {MARGIN} {MARGIN} Tm",
            f"({_pdf_text(f'Page {number} of {total}')}) Tj",
            "ET",
        ]
    )
    return "\n".join(parts)


def _pdf_row(cells: Sequence[str]) -> str:
    return "   ".join(str(cell) for cell in cells)


def _pdf_text(text: str) -> str:
    """Escape for a PDF string, and drop what the base fonts cannot say."""
    safe = "".join(char if 32 <= ord(char) < 127 else "?" for char in text)
    return safe.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")


def _pdf_document(pages: Sequence[str]) -> bytes:
    """Assemble the objects, the page tree and the cross-reference table."""
    objects: list[bytes] = []

    def add(body: str) -> int:
        objects.append(body.encode("latin-1"))
        return len(objects)

    font_regular = add("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    font_bold = add("<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold >>")
    resources = f"<< /Font << /F1 {font_regular} 0 R /F2 {font_bold} 0 R >> >>"

    # Two objects per page - the content stream and the page - and
    # the tree after them. Predicted rather than patched up later
    # because a PDF reference is written before the object it
    # points at exists, and the assertion below keeps the
    # prediction honest.
    pages_id = len(objects) + 2 * len(pages) + 1
    page_ids: list[int] = []
    for stream in pages:
        content_id = add(
            f"<< /Length {len(stream.encode('latin-1'))} >>\nstream\n{stream}\nendstream"
        )
        page_ids.append(
            add(
                f"<< /Type /Page /Parent {pages_id} 0 R "
                f"/MediaBox [0 0 {PAGE_WIDTH} {PAGE_HEIGHT}] "
                f"/Resources {resources} /Contents {content_id} 0 R >>"
            )
        )
    kids = " ".join(f"{page_id} 0 R" for page_id in page_ids)
    tree = add(f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>")
    assert tree == pages_id, "the page tree id was predicted wrong"
    catalog = add(f"<< /Type /Catalog /Pages {tree} 0 R >>")

    out = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode("latin-1") + body + b"\nendobj\n"

    start = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode("latin-1")
    out += b"0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode("latin-1")
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root {catalog} 0 R >>\nstartxref\n{start}\n%%EOF\n"
    ).encode("latin-1")
    return bytes(out)


__all__ = [
    "AMOUNTS_IN",
    "ENCODING",
    "PLAINTEXT_WARNING",
    "ROWS_PER_PAGE",
    "SCHEMA_VERSION",
    "TRANSACTION_COLUMNS",
    "Export",
    "ExportError",
    "account_row",
    "budget_row",
    "category_row",
    "dump",
    "from_dict",
    "merchant_row",
    "profile_row",
    "read_json",
    "restore_into",
    "rule_row",
    "split_row",
    "tag_row",
    "to_account",
    "to_budget",
    "to_category",
    "to_csv",
    "to_merchant",
    "to_profile",
    "to_rule",
    "to_tag",
    "to_transaction",
    "transaction_row",
    "write_csv",
    "write_json",
    "write_pdf",
    "write_table_csv",
    "write_xlsx",
]
