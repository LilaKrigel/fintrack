"""From a file on disk to rows a person can approve.

Six steps, in one direction, each already built and tested on its own:

    sniff -> template -> read -> normalise -> deduplicate -> classify

What this module adds is the promise that holds them together: **a preview
writes nothing**. Not a transaction, not an import record, not a cached
decision. The user sees exactly what would happen, and only `commit` makes any
of it true. That is the whole of "nothing happens without consent" in code - a
preview that quietly wrote would make the promise a slogan.

`commit` is the other half, and it is all-or-nothing. A statement that lands
halfway is worse than one that does not land at all: the user sees a balance
that is wrong by an amount they cannot find, and re-importing to fix it hits
every row that *did* land. One transaction, one import record, one audit
entry, and a failure anywhere leaves the ledger exactly as it was.

Both take an optional progress callback and a cancel event, because a 5,000
row import is a few seconds and a window that cannot be stopped during those
seconds is a window that feels broken.
"""

from __future__ import annotations

import hashlib
import threading
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Final

from fintrack.core.models import ImportBatch, Transaction
from fintrack.ingest.dedup import Classified, ExistingIndex, Verdict, classify
from fintrack.ingest.foreign import ForeignError, Reading, Source, read_ofx, read_qif
from fintrack.ingest.foreign import to_transactions as foreign_transactions
from fintrack.ingest.normalize import (
    NormalisationError,
    NormalisationResult,
    RowProblem,
    find_stated_charge_date,
    normalise,
)
from fintrack.ingest.readers.base import RawRow, find_header, select_data_rows
from fintrack.ingest.readers.csv_reader import read_csv
from fintrack.ingest.readers.html_xls import read_html_xls
from fintrack.ingest.readers.pdf import read_pdf
from fintrack.ingest.readers.xls import read_xls
from fintrack.ingest.readers.xlsx import read_xlsx
from fintrack.ingest.sniff import FileFormat, Sniffed, sniff
from fintrack.ingest.templates import (
    ColumnMap,
    FileFingerprint,
    MatchResult,
    Template,
    TemplateRegistry,
)
from fintrack.storage.audit import AuditSource
from fintrack.storage.repositories import Repositories

Progress = Callable[[int, int, str], None]
"""`(done, total, stage)`. The total is *this stage's* total, not the whole
import: the number of rows is not known until the file has been read, and a
progress bar that jumps from 0% to 40% because the denominator changed is
worse than four honest short bars."""

STAGE_READ: Final = "reading the file"
STAGE_NORMALISE: Final = "reading the rows"
STAGE_DEDUP: Final = "checking against the ledger"
STAGE_WRITE: Final = "saving"

CANCEL_EVERY: Final = 256
"""How often to look at the cancel event while working through rows. Often
enough that a click feels instant, rarely enough not to matter."""

_READERS: Final[dict[FileFormat, Callable[..., list[RawRow]]]] = {
    FileFormat.CSV: read_csv,
    FileFormat.XLSX: read_xlsx,
    FileFormat.XLS: read_xls,
    FileFormat.HTML: read_html_xls,
    FileFormat.PDF: read_pdf,
}
"""Which reader a file goes to, decided by what `sniff.py` found in its first
bytes and never by its name. The HTML entry is the one that earns its keep:
an Israeli bank's `transactions.xls` is routinely an HTML table, and it lands
here rather than in the legacy-spreadsheet reader that would reject it.

Every format this project reads is now in this map. What is left out is left
out on purpose: a format absent from here fails by name rather than by
returning nothing, which is the one outcome worse than refusing."""

FOREIGN_READERS: Final[dict[str, Callable[[Path], Reading]]] = {
    ".ofx": read_ofx,
    ".qfx": read_ofx,
    ".qif": read_qif,
}
"""The formats another application exports, chosen by suffix rather than by
content, because that is the one case where the name is the better evidence:
an OFX file and a QIF file are both plain text, `sniff.py` calls both of them
CSV, and sending either to a column-mapping template is how a person with ten
years of history in Money Manager gets told their file is unreadable.

README promises both directions - "if this project is abandoned tomorrow,
nothing is trapped" is only half a promise if nothing can get *in*. The way
out is `storage/exporter.py`; this is the way in."""

FOREIGN_TEMPLATES: Final[dict[Source, Template]] = {
    Source.OFX: Template(
        id="foreign-ofx",
        name="OFX / QFX export",
        columns=ColumnMap(purchase_date=0, merchant=1, amount=2),
        date_format="%Y%m%d",
    ),
    Source.QIF: Template(
        id="foreign-qif",
        name="QIF export",
        columns=ColumnMap(purchase_date=0, merchant=1, amount=2),
        date_format="%d/%m/%Y",
    ),
}
"""A stand-in, so that an import of a foreign file is the same object as an
import of a statement.

These templates are never used to *read* anything - the format's own reader
has already produced `ForeignRow`, which knows its own dates and amounts. They
exist because `ImportPreview.template` is what the review screen puts in its
heading and what the audit row records, and a preview with no template would
mean every consumer growing a branch for a case that differs in nothing a
consumer cares about. The columns are the shape the reader produces, written
down; the date formats are the ones the specifications fix."""


class PipelineError(Exception):
    """Something stopped the import before it produced rows."""


class ImportCancelledError(PipelineError):
    """The user asked for it to stop. Nothing was written."""


class NoTemplateError(PipelineError):
    """No template fits this file well enough to use without being asked."""


class UnsupportedFormatError(PipelineError):
    """This is a real statement format; we cannot read it yet."""


class CommitError(PipelineError):
    """The write could not be made. The ledger is unchanged."""


# ---------------------------------------------------------------------------
# What a preview is
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ImportPreview:
    """Everything an import would do, having done none of it.

    This object is the thing the user approves. It carries the verdicts, but
    also the rows that could *not* be read and the ones that imported with
    something lost - because an import screen that shows only the good news is
    how four unreadable rows out of three hundred go unnoticed.
    """

    path: Path
    file_name: str
    file_hash: str
    sniffed: Sniffed
    template: Template
    account_id: int
    rows: tuple[Classified, ...] = ()
    problems: tuple[RowProblem, ...] = ()
    skipped: tuple[RowProblem, ...] = ()
    warnings: tuple[RowProblem, ...] = ()
    match: MatchResult | None = None
    rows_read: int = 0
    file_seen_before: bool = False
    """This exact file has been committed before, by its hash. Not an error -
    a statement re-downloaded unchanged is the commonest import there is - but
    worth saying out loud before the user waits for a result of zero."""

    header: tuple[str, ...] = field(default=())

    # -- what would happen -------------------------------------------------

    @property
    def new(self) -> tuple[Classified, ...]:
        return tuple(r for r in self.rows if r.verdict is Verdict.NEW)

    @property
    def duplicates(self) -> tuple[Classified, ...]:
        return tuple(r for r in self.rows if r.verdict is Verdict.DUPLICATE)

    @property
    def needs_review(self) -> tuple[Classified, ...]:
        return tuple(r for r in self.rows if r.verdict is Verdict.NEEDS_REVIEW)

    @property
    def to_import(self) -> tuple[Transaction, ...]:
        """The rows `commit` would write, and only those.

        Rows needing review are held back. They are neither imported nor
        thrown away: the user decides, and until they do, the ledger says
        nothing it cannot support.
        """
        return tuple(r.transaction for r in self.rows if r.verdict is Verdict.NEW)

    @property
    def would_change_anything(self) -> bool:
        return bool(self.to_import)

    def summary(self) -> str:
        parts = [
            f"{len(self.new)} new",
            f"{len(self.duplicates)} already imported",
            f"{len(self.needs_review)} need review",
        ]
        if self.problems:
            parts.append(f"{len(self.problems)} unreadable")
        return ", ".join(parts)


# ---------------------------------------------------------------------------
# Preview
# ---------------------------------------------------------------------------


def preview(
    path: Path | str,
    *,
    existing: ExistingIndex,
    account_id: int,
    template: Template | None = None,
    registry: TemplateRegistry | None = None,
    account_ref: str | None = None,
    charge_day: int | None = None,
    cutoff_days: int = 0,
    progress: Progress | None = None,
    cancel: threading.Event | None = None,
) -> ImportPreview:
    """Read a file and say what importing it would do. Writes nothing.

    `template` skips matching, which is what the mapping wizard passes once a
    user has built one. Without it, `registry` must contain a template that
    fits clearly, or `NoTemplateError` is raised with the header it saw - the
    signal that the wizard should open rather than that the file is bad.

    `account_ref` is what identity hashes are computed against and defaults to
    the account id. `charge_day` is the card's billing day, and passing it is
    what turns a file with one date per row into two honest dates.
    """
    path = Path(path)
    _check_cancelled(cancel)

    data = _read_bytes(path)
    file_hash = hashlib.sha256(data).hexdigest()
    sniffed = sniff(path)
    _report(progress, 1, 4, STAGE_READ)

    foreign = FOREIGN_READERS.get(path.suffix.lower())
    if foreign is not None and template is None:
        # Only when no template was given. A person who has built a mapping
        # for a `.qif` their own software writes in some private dialect has
        # said what the file is, and being overruled by its extension is the
        # one thing worse than not reading it at all.
        return _foreign_preview(
            path,
            foreign,
            file_hash=file_hash,
            sniffed=sniffed,
            existing=existing,
            account_id=account_id,
            account_ref=account_ref,
            progress=progress,
            cancel=cancel,
        )

    reader = _READERS.get(sniffed.file_format)
    if reader is None:
        raise UnsupportedFormatError(_cannot_read(sniffed))

    all_rows = reader(path, template, sniffed=sniffed)
    _check_cancelled(cancel)
    _report(progress, 2, 4, STAGE_READ)

    header_row = find_header(all_rows, template)
    header = header_row.cells if header_row is not None else ()

    chosen, match = _choose_template(template, registry, sniffed, header)
    if chosen is not template:
        # Read again, now that we know what we are reading.
        #
        # A reader renders a spreadsheet cell that is already a date in the
        # format the template expects (`readers/base.render_cell`), so that
        # a typed cell and a text cell take the same path through
        # normalisation. The first read had no template to render against -
        # there could not be one, because the header it produces is what
        # matching needs - so every date in a workbook came back as ISO and
        # the matched template's own `%d/%m/%Y` would have called all of them
        # unreadable. One extra read of a file already in the page cache is a
        # cheap price for not having to parse two date formats per column.
        all_rows = reader(path, chosen, sniffed=sniffed)
    _report(progress, 3, 4, STAGE_READ)

    data_rows = select_data_rows(all_rows, chosen)
    # Asked of every row of the file, not of the data rows: the sentence it
    # looks for lives in the title block that `select_data_rows` just threw
    # away.
    try:
        stated = find_stated_charge_date(all_rows, chosen)
    except NormalisationError as exc:
        raise PipelineError(f"{path.name} could not be read: {exc.reason}") from exc
    _report(progress, 4, 4, STAGE_READ)

    normalised = normalise(
        _watched(data_rows, progress, cancel, STAGE_NORMALISE),
        chosen,
        account_id=account_id,
        account_ref=account_ref,
        charge_day=charge_day,
        cutoff_days=cutoff_days,
        stated_charge_date=stated,
    )

    _check_cancelled(cancel)
    _report(progress, 0, len(normalised.transactions), STAGE_DEDUP)
    verdicts = classify(normalised.transactions, _narrowed(existing, account_id, normalised))
    _report(progress, len(normalised.transactions), len(normalised.transactions), STAGE_DEDUP)

    return ImportPreview(
        path=path,
        file_name=path.name,
        file_hash=file_hash,
        sniffed=sniffed,
        template=chosen,
        account_id=account_id,
        rows=verdicts.rows,
        problems=normalised.problems,
        skipped=normalised.skipped,
        warnings=normalised.warnings,
        match=match,
        rows_read=len(data_rows),
        header=tuple(header),
    )


# ---------------------------------------------------------------------------
# Commit
# ---------------------------------------------------------------------------


def commit(
    preview: ImportPreview,
    repos: Repositories,
    *,
    source: AuditSource = AuditSource.USER,
    now: datetime | None = None,
    progress: Progress | None = None,
) -> ImportBatch:
    """Write the new rows, atomically, and record the batch for undo.

    Everything happens inside one database transaction: the import record, the
    rows, and the audit entry that can take them all back out. A failure at
    any point rolls the lot back, so there is no state in which half a
    statement is in the ledger.

    The import record is written *first* so that every row can carry its
    `import_id`. That is what makes undo a single delete rather than a search
    for rows that look like the ones we added.
    """
    rows = preview.to_import
    stamp = now or datetime.now()
    _report(progress, 0, len(rows), STAGE_WRITE)

    try:
        with repos.transaction():
            batch = repos.imports.add(
                ImportBatch(
                    file_name=preview.file_name,
                    file_hash=preview.file_hash,
                    template_id=preview.template.id,
                    imported_at=stamp,
                    row_count=0,
                    committed=False,
                )
            )
            if batch.id is None:  # pragma: no cover - the repository always fills it
                raise CommitError("the import record was written without an id")

            written = repos.transactions.add_many(
                replace(t, import_id=batch.id, created_at=stamp) for t in rows
            )
            repos.imports.mark_committed(batch.id, written)
            repos.audit.inserted(
                "import_batch",
                batch.id,
                after={
                    "file_name": preview.file_name,
                    "file_hash": preview.file_hash,
                    "template_id": preview.template.id,
                    "row_count": written,
                },
                source=source,
                batch_id=f"import-{batch.id}",
                at=stamp,
            )
    except PipelineError:
        raise
    except Exception as exc:
        raise CommitError(f"the import was not saved and the ledger is unchanged: {exc}") from exc

    _report(progress, len(rows), len(rows), STAGE_WRITE)
    return replace(batch, row_count=len(rows), committed=True)


def undo(batch_id: int, repos: Repositories) -> int:
    """Take an import back out. Returns how many rows went.

    Goes through the audit journal rather than deleting directly, so that an
    import undone is recorded as undone and cannot be undone a second time.
    """
    before = repos.transactions.count_by_import(batch_id)
    with repos.transaction():
        repos.audit.undo_batch(f"import-{batch_id}")
    return before


# ---------------------------------------------------------------------------
# The small decisions
# ---------------------------------------------------------------------------


def _foreign_preview(
    path: Path,
    reader: Callable[[Path], Reading],
    *,
    file_hash: str,
    sniffed: Sniffed,
    existing: ExistingIndex,
    account_id: int,
    account_ref: str | None,
    progress: Progress | None,
    cancel: threading.Event | None,
) -> ImportPreview:
    """A preview of a file another application wrote.

    The same object the statement path returns, so the review screen, the
    commit and the undo are the ones already written and already tested. What
    is skipped is everything between the bytes and the rows: there is no
    header to find, no template to match and no normalisation to do, because
    the format's own reader has already produced dates and `Money`.

    What is *not* skipped is deduplication. `to_transactions` computes the
    same identity hash the bank path computes, so a QIF of the same month as
    a statement already imported comes back as duplicates rather than as a
    second copy of the year - which is the whole reason somebody migrating
    tries one month first.
    """
    try:
        reading = reader(path)
    except (OSError, ForeignError) as error:
        raise PipelineError(f"{path.name} could not be read: {error}") from error
    _report(progress, 2, 4, STAGE_READ)
    _check_cancelled(cancel)

    rows = foreign_transactions(
        reading.rows,
        account_id=account_id,
        account_ref=account_ref if account_ref is not None else str(account_id),
    )
    _report(progress, 4, 4, STAGE_READ)

    problems = tuple(
        RowProblem(source_row=index, reason=text)
        for index, text in enumerate(reading.problems, start=1)
    )
    unusable = tuple(
        RowProblem(source_row=row.line, reason="no payee and no memo")
        for row in reading.rows
        if not row.description
    )

    _check_cancelled(cancel)
    _report(progress, 0, len(rows), STAGE_DEDUP)
    narrowed = (
        existing.window(
            account_id, min(t.purchase_date for t in rows), max(t.purchase_date for t in rows)
        )
        if rows
        else existing
    )
    verdicts = classify(rows, narrowed)
    _report(progress, len(rows), len(rows), STAGE_DEDUP)

    return ImportPreview(
        path=path,
        file_name=path.name,
        file_hash=file_hash,
        sniffed=sniffed,
        template=FOREIGN_TEMPLATES[reading.source],
        account_id=account_id,
        rows=verdicts.rows,
        problems=problems + unusable,
        rows_read=reading.count,
    )


def _choose_template(
    template: Template | None,
    registry: TemplateRegistry | None,
    sniffed: Sniffed,
    header: Sequence[str],
) -> tuple[Template, MatchResult | None]:
    if template is not None:
        return template, None
    if registry is None or not len(registry):
        raise NoTemplateError(
            "no template was given and there are none to match against. "
            "This file needs the column mapping wizard."
        )

    fingerprint = FileFingerprint.of(sniffed, header)
    match = registry.best_match(fingerprint)
    if match is None:
        shown = ", ".join(cell for cell in header if cell.strip()) or "no header row"
        raise NoTemplateError(
            f"no template clearly fits this file. Its columns read: {shown}. "
            "Map them once and the mapping is reusable."
        )
    return match.template, match


def _narrowed(
    existing: ExistingIndex, account_id: int, normalised: NormalisationResult
) -> ExistingIndex:
    """Tell the index which account and dates the next questions are about.

    Every row of a file falls inside the span of its own dates, and both
    questions deduplication asks - is this exact row stored, does anything
    stored resemble it - are answered by rows in that span and nowhere else.
    Saying so lets a database-backed index fetch the range once rather than
    once per row, which is the difference between ten seconds and well under
    one on a 5,000-row file.
    """
    if not normalised.transactions:
        return existing
    dates = [t.purchase_date for t in normalised.transactions]
    return existing.window(account_id, min(dates), max(dates))


def _cannot_read(sniffed: Sniffed) -> str:
    """Say what the file turned out to be, and what would have worked.

    Naming what `sniff.py` found matters more than it looks: the person
    believes they chose a statement, and being told the file is actually a
    ZIP archive or a Word document is usually the whole answer.
    """
    return (
        f"{sniffed.name or 'this file'} is {sniffed.file_format}: FinTrack does "
        "not recognise this as a statement. It reads CSV, Excel workbooks, PDF, "
        "and the HTML tables some banks name .xls"
    )


def _read_bytes(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except OSError as exc:
        raise PipelineError(f"could not read {path}: {exc}") from exc


def _watched(
    rows: Iterable[RawRow], progress: Progress | None, cancel: threading.Event | None, stage: str
) -> Iterator[RawRow]:
    """Pass rows through, reporting progress and honouring cancellation.

    A generator rather than a loop inside `normalise`, so that normalisation
    stays a pure function of rows and knows nothing about threads.
    """
    rows = list(rows)
    total = len(rows)
    _report(progress, 0, total, stage)
    for index, row in enumerate(rows, start=1):
        if index % CANCEL_EVERY == 0:
            _check_cancelled(cancel)
            _report(progress, index, total, stage)
        yield row
    _report(progress, total, total, stage)


def _report(progress: Progress | None, done: int, total: int, stage: str) -> None:
    if progress is not None:
        progress(done, total, stage)


def _check_cancelled(cancel: threading.Event | None) -> None:
    if cancel is not None and cancel.is_set():
        raise ImportCancelledError("the import was cancelled; nothing was written")


__all__ = [
    "CommitError",
    "ImportCancelledError",
    "ImportPreview",
    "NoTemplateError",
    "PipelineError",
    "Progress",
    "UnsupportedFormatError",
    "commit",
    "preview",
    "undo",
]
