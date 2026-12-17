"""Three steps from a file on disk to rows in the ledger, writing once.

docs/DESIGN.md section 8 describes this as three steps - choose files, map
columns, review - and the shape of the code is that shape. What the document
does not say, and what the rest of this module is about, is where the seams
have to be so that "nothing is written until the last step" is a structural
fact rather than a promise.

**The steps are an enum and the transitions are pure functions.** `Step` says
where the user is; `step_after_preview` and `step_after_review` say where they
go next, from arguments alone. A wizard whose flow lives in button handlers is
one where "the mapping step is skipped when a template matched" can only be
checked by clicking, and only on the paths somebody thought to click.

**The mapping step is reached by failing to match, not by asking.** The
pipeline raises `NoTemplateError` when nothing in the registry clearly fits,
and that exception *is* the signal to open step two - which means the skip is
decided by the same matcher that will do the real import, not by a second
guess living in the UI that could disagree with it.

**Exactly one step writes.** `Step.writes` is true for `COMMITTING` and for
nothing else, and the only call in this module that touches the database is
in `CommitWorker`. Cancelling anywhere before that leaves the ledger as it
was, because there is nothing to undo.

**Both long operations run off the UI thread, with cancel.** A five thousand
row statement is a few seconds, and a window that cannot be stopped during
those seconds is a window that feels broken. Preview is cancellable; commit
deliberately is not - a half-cancelled write is the one outcome worse than a
slow one.

Known seams, recorded rather than papered over:

* `peek` repeats the reader dispatch that `ingest.pipeline` keeps private.
  `ingest` should expose it; this package may not reach into another's
  internals or change its files, so it has its own copy and this note.
* The balance the reconciliation banner checks arrives through `ledger`, a
  callable the caller supplies, because `ImportService` has no way to hand
  out an account's transactions. That belongs on the service.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum
from pathlib import Path
from typing import Final

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QDragEnterEvent, QDropEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from fintrack.core.models import Account, ImportBatch, Transaction
from fintrack.ingest.normalize import normalise
from fintrack.ingest.pipeline import ImportCancelledError, ImportPreview, NoTemplateError
from fintrack.ingest.readers.base import RawRow, find_header
from fintrack.ingest.readers.csv_reader import read_csv
from fintrack.ingest.readers.html_xls import read_html_xls
from fintrack.ingest.readers.pdf import read_pdf
from fintrack.ingest.readers.xls import read_xls
from fintrack.ingest.readers.xlsx import read_xlsx
from fintrack.ingest.sniff import FileFormat, Sniffed, sniff
from fintrack.ingest.templates import ColumnMap, SignConvention, Template, TemplateError
from fintrack.services.import_service import ImportService
from fintrack.ui.theme import tokens
from fintrack.ui.views.import_review import ImportReview, check_balance
from fintrack.ui.widgets import EmptyState

PEEK_ROWS: Final = 12
"""How much of a file the mapping step shows. Enough to see the junk above
the header and a few real rows under it, few enough that a nine thousand row
spreadsheet opens instantly."""

PARSED_PREVIEW_ROWS: Final = 3
"""docs/DESIGN.md section 8: a live preview of three parsed rows."""

STATEMENT_SUFFIXES: Final = (".csv", ".txt", ".tsv", ".xls", ".xlsx", ".htm", ".html", ".pdf")
"""What a statement might be called. Used only to decide what to pick up out
of a folder - a file named explicitly is tried whatever it is called, because
sniffing reads the bytes and the name is not evidence."""

DETECT: Final = "Detect automatically"

DATE_FORMATS: Final = (
    "%d/%m/%Y",
    "%d/%m/%y",
    "%d.%m.%Y",
    "%d-%m-%Y",
    "%Y-%m-%d",
    "%m/%d/%Y",
    "%d/%m/%Y %H:%M",
)
"""The formats offered, and they are offered rather than guessed.

`03/04/2026` is the third of April and the fourth of March and nothing in the
file says which. Getting it wrong moves a whole statement by up to eleven
months, quietly, and the user finds out from a report. So the wizard shows a
sample date rendered in each format and the user recognises their own file -
which is a question anybody can answer, unlike "what is your date format".
"""

SAMPLE_DATE: Final = date(2026, 12, 31)
"""Deliberately the 31st: it is the one day of the year on which `%d/%m/%Y`
and `%m/%d/%Y` cannot be confused with each other in the sample."""

_READERS: Final[dict[FileFormat, Callable[..., list[RawRow]]]] = {
    FileFormat.CSV: read_csv,
    FileFormat.XLSX: read_xlsx,
    FileFormat.XLS: read_xls,
    FileFormat.HTML: read_html_xls,
    FileFormat.PDF: read_pdf,
}


# ---------------------------------------------------------------------------
# Where the user is, and where they go next
# ---------------------------------------------------------------------------


class Step(StrEnum):
    """One of six places the wizard can be."""

    CHOOSE_FILES = "choose files"
    PREVIEWING = "reading the file"
    MAP_COLUMNS = "map columns"
    REVIEW = "review"
    COMMITTING = "importing"
    DONE = "done"

    @property
    def is_busy(self) -> bool:
        """Work is happening on another thread and the user is waiting."""
        return self in {Step.PREVIEWING, Step.COMMITTING}

    @property
    def writes(self) -> bool:
        """Whether the database changes during this step.

        True for exactly one step. This is the promise the whole wizard is
        built around, stated as something a test can read.
        """
        return self is Step.COMMITTING


def step_after_preview(*, matched: bool) -> Step:
    """Where a file goes once a preview has been attempted.

    `matched` is whether a template was found or supplied. When it was not,
    the mapping step opens - this is the skip in docs/DESIGN.md step 2, and
    it is decided by the matcher rather than by anything here.
    """
    return Step.REVIEW if matched else Step.MAP_COLUMNS


def step_after_review(*, files_left: int) -> Step:
    """Where the wizard goes after one file has been committed or skipped."""
    if files_left < 0:
        raise ValueError(f"there cannot be {files_left} files left")
    return Step.PREVIEWING if files_left else Step.DONE


# ---------------------------------------------------------------------------
# The files
# ---------------------------------------------------------------------------


def gather_files(paths: Sequence[Path | str]) -> list[Path]:
    """Expand what was dropped on the window into a list of files.

    A folder is accepted, as docs/DESIGN.md says, and contributes the files
    inside it that might be statements - not recursively, because a user who
    drops their Downloads folder means the files in it and not every archive
    three levels down.

    A file named directly is always included whatever it is called. The
    suffix filter exists to keep `notes.md` out of a folder drop, not to
    overrule somebody pointing at a file.
    """
    found: list[Path] = []
    for raw in paths:
        path = Path(raw)
        if path.is_dir():
            found.extend(
                child
                for child in sorted(path.iterdir())
                if child.is_file() and child.suffix.lower() in STATEMENT_SUFFIXES
            )
        elif path.is_file():
            found.append(path)
    seen: dict[Path, None] = {}
    for path in found:
        seen.setdefault(path.resolve(), None)
    return list(seen)


def peek(path: Path | str, template: Template | None = None) -> tuple[Sniffed, list[RawRow]]:
    """The first rows of a file, as they are, for the mapping step to show.

    Nothing is interpreted: this is the file as a grid of strings, junk rows
    and all, because the row the user has to point at as the header is often
    the fourth one and they cannot point at a row they cannot see.
    """
    path = Path(path)
    sniffed = sniff(path)
    reader = _READERS.get(sniffed.file_format)
    if reader is None:
        return sniffed, []
    return sniffed, reader(path, template, sniffed=sniffed, max_rows=PEEK_ROWS)


@dataclass(slots=True)
class FileChoice:
    """One file in the queue, and what the user decided about it.

    Mutable on purpose. It is the row of step one that the user edits and
    the thing steps two and three read, and copying it on every keystroke
    would mean the account combo and the file it belongs to could drift
    apart.
    """

    path: Path
    sniffed: Sniffed
    account_id: int | None = None
    template: Template | None = None
    """An override, or what the mapping step built. `None` means detect."""

    preview: ImportPreview | None = None
    batch: ImportBatch | None = None

    @property
    def name(self) -> str:
        return self.path.name

    @property
    def format_text(self) -> str:
        return self.sniffed.file_format.value

    @property
    def encoding_text(self) -> str:
        """What the bytes turned out to be, or that they are not text.

        Worth showing: a Hebrew statement read as the wrong encoding is not
        an error, it is a ledger full of question marks, and the user is the
        only one who can see that it has happened.
        """
        guess = self.sniffed.encoding
        return guess.encoding if guess is not None else "binary"

    @property
    def is_ready(self) -> bool:
        return self.account_id is not None

    def __str__(self) -> str:
        return f"{self.name} ({self.format_text}, {self.encoding_text})"


# ---------------------------------------------------------------------------
# Off the UI thread
# ---------------------------------------------------------------------------


class PreviewWorker(QThread):
    """Reads a file and says what importing it would do. Writes nothing."""

    progressed = Signal(int, int, str)
    previewed = Signal(object)
    needs_mapping = Signal(object)
    """A `NoTemplateError`. Separate from `failed` because it is not a
    failure: it is the wizard's cue to open step two."""

    failed = Signal(object)
    cancelled = Signal()

    def __init__(
        self,
        service: ImportService,
        choice: FileChoice,
        *,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._service = service
        self._choice = choice
        self._cancel = threading.Event()

    def cancel(self) -> None:
        """Ask it to stop. Safe before the thread has started, which is the
        case a test can rely on without racing it."""
        self._cancel.set()

    @property
    def was_cancelled(self) -> bool:
        return self._cancel.is_set()

    def run(self) -> None:
        choice = self._choice
        assert choice.account_id is not None
        try:
            result = self._service.preview(
                choice.path,
                account_id=choice.account_id,
                template=choice.template,
                progress=self._report,
                cancel=self._cancel,
            )
        except ImportCancelledError:
            self.cancelled.emit()
        except NoTemplateError as error:
            self.needs_mapping.emit(error)
        except Exception as error:
            # Broad on purpose. This is the top of a thread: an exception
            # that escapes here does not reach a handler, it kills the
            # worker and leaves the wizard waiting for a signal that will
            # never come. Everything is reported; nothing is swallowed.
            self.failed.emit(error)
        else:
            self.previewed.emit(result)

    def _report(self, done: int, total: int, stage: str) -> None:
        self.progressed.emit(done, total, stage)


class CommitWorker(QThread):
    """Writes the rows. All of them or none of them, and no cancel.

    There is deliberately no `cancel` here. The pipeline's commit is one
    database transaction, and a button that could stop it half way would
    either do nothing or do the one thing this application must never do.
    """

    progressed = Signal(int, int, str)
    committed = Signal(object)
    failed = Signal(object)

    def __init__(
        self,
        service: ImportService,
        preview: ImportPreview,
        *,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._service = service
        self._preview = preview

    def run(self) -> None:
        try:
            batch = self._service.commit(self._preview, progress=self._report)
        except Exception as error:
            self.failed.emit(error)
        else:
            self.committed.emit(batch)

    def _report(self, done: int, total: int, stage: str) -> None:
        self.progressed.emit(done, total, stage)


# ---------------------------------------------------------------------------
# Step one
# ---------------------------------------------------------------------------


class FileRow(QFrame):
    """One file in the list, with everything the user can change about it."""

    changed = Signal()

    def __init__(
        self,
        choice: FileChoice,
        *,
        accounts: Sequence[Account],
        templates: Sequence[Template],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.choice = choice
        self.setProperty("role", "card")

        row = QHBoxLayout(self)
        row.setContentsMargins(tokens.Space.M, tokens.Space.S, tokens.Space.M, tokens.Space.S)
        row.setSpacing(tokens.Space.M)

        name = QLabel(choice.name)
        name.setProperty("role", "body")
        name.setToolTip(str(choice.path))
        row.addWidget(name, stretch=1)

        self.detected = QLabel(f"{choice.format_text} {chr(0x00B7)} {choice.encoding_text}")
        self.detected.setProperty("role", "caption")
        self.detected.setAccessibleName(
            f"{choice.name} was read as {choice.format_text}, encoded {choice.encoding_text}"
        )
        row.addWidget(self.detected)

        if choice.sniffed.extension_disagrees:
            # An Israeli bank's `transactions.xls` is routinely an HTML
            # table. It imports correctly, and the user should still be told
            # - it says something about where their file came from.
            warning = QLabel("name says otherwise")
            warning.setProperty("role", "caption")
            warning.setProperty("state", "warning")
            warning.setToolTip(choice.sniffed.reason)
            row.addWidget(warning)

        self.account_combo = QComboBox()
        self.account_combo.setAccessibleName(f"account for {choice.name}")
        self.account_combo.addItem("Which account?", None)
        for account in accounts:
            self.account_combo.addItem(f"{account.name} ({account.institution})", account.id)
        self.account_combo.currentIndexChanged.connect(self._account_picked)
        row.addWidget(self.account_combo)

        self.template_combo = QComboBox()
        self.template_combo.setAccessibleName(f"template for {choice.name}")
        self.template_combo.addItem(DETECT, None)
        for template in templates:
            self.template_combo.addItem(template.name, template.id)
        self.template_combo.currentIndexChanged.connect(self._template_picked)
        row.addWidget(self.template_combo)

        self._templates = {t.id: t for t in templates}
        if len(accounts) == 1 and accounts[0].id is not None:
            self.account_combo.setCurrentIndex(1)

    def _account_picked(self) -> None:
        self.choice.account_id = self.account_combo.currentData()
        self.changed.emit()

    def _template_picked(self) -> None:
        chosen = self.template_combo.currentData()
        self.choice.template = self._templates.get(chosen) if chosen else None
        self.changed.emit()


class ChooseFilesPage(QWidget):
    """Step one: which files, from which account, read how."""

    changed = Signal()

    def __init__(
        self,
        *,
        accounts: Sequence[Account],
        templates: Sequence[Template],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._accounts = list(accounts)
        self._templates = list(templates)
        self.rows: list[FileRow] = []

        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(tokens.Space.M)

        top = QHBoxLayout()
        heading = QLabel("Choose the statements to import")
        heading.setProperty("role", "h2")
        top.addWidget(heading, stretch=1)
        self.browse_button = QPushButton("Browse...")
        self.browse_button.clicked.connect(self.browse)
        top.addWidget(self.browse_button)
        column.addLayout(top)

        self.empty = EmptyState(
            chr(0x2193),
            "Drop statement files here, or browse. A folder is fine.",
        )
        column.addWidget(self.empty, stretch=1)

        self._list = QWidget()
        self._list_column = QVBoxLayout(self._list)
        self._list_column.setContentsMargins(0, 0, 0, 0)
        self._list_column.setSpacing(tokens.Space.S)
        self._list_column.addStretch(1)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setWidget(self._list)
        self._scroll.hide()
        column.addWidget(self._scroll, stretch=1)

        self.setAcceptDrops(True)

    # -- the queue ---------------------------------------------------------

    def add_files(self, paths: Sequence[Path | str]) -> list[FileChoice]:
        """Add files, sniffing each. Already-listed files are not added
        twice: dropping the same folder on the window a second time is a
        slip, not a request to import everything twice."""
        here = {row.choice.path for row in self.rows}
        added: list[FileChoice] = []
        for path in gather_files(paths):
            if path in here:
                continue
            choice = FileChoice(path=path, sniffed=sniff(path))
            row = FileRow(choice, accounts=self._accounts, templates=self._templates)
            row.changed.connect(self.changed)
            self._list_column.insertWidget(self._list_column.count() - 1, row)
            self.rows.append(row)
            added.append(choice)

        self.empty.setVisible(not self.rows)
        self._scroll.setVisible(bool(self.rows))
        self.changed.emit()
        return added

    @property
    def choices(self) -> list[FileChoice]:
        return [row.choice for row in self.rows]

    def is_ready(self) -> bool:
        """Every file has an account. Nothing can be read without one: the
        account's billing day is what turns a card file's single date into
        an honest charge date."""
        return bool(self.rows) and all(row.choice.is_ready for row in self.rows)

    def problem(self) -> str:
        if not self.rows:
            return "Choose at least one file."
        unassigned = [r.choice.name for r in self.rows if not r.choice.is_ready]
        if unassigned:
            return f"Choose an account for: {', '.join(unassigned)}."
        return ""

    def browse(self) -> None:  # pragma: no cover - opens a native dialog
        names, _ = QFileDialog.getOpenFileNames(self, "Choose statements")
        if names:
            self.add_files(names)

    # -- drag and drop -----------------------------------------------------

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        paths = [url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()]
        if paths:
            self.add_files(paths)
            event.acceptProposedAction()


# ---------------------------------------------------------------------------
# Step two
# ---------------------------------------------------------------------------

_ROLES: Final = (
    ("purchase_date", "Date of purchase", True),
    ("charge_date", "Date charged", False),
    ("merchant", "Merchant", True),
    ("amount", "Amount", False),
    ("debit", "Debit", False),
    ("credit", "Credit", False),
    ("reference", "Card or reference", False),
    ("note", "Note", False),
)
"""The columns the wizard can map, and which two are required.

docs/DESIGN.md names a "card" dropdown; `ColumnMap` calls that column
`reference`, and on the statements this targets they are the same column -
the last four digits of the card that paid. The label follows the design and
the field follows the data model.
"""


def slug(text: str) -> str:
    """A template id from a name the user typed."""
    cleaned = re.sub(r"[^a-z0-9]+", "-", text.strip().lower()).strip("-")
    return cleaned or "custom"


class MapColumnsPage(QWidget):
    """Step two: which column is which, and what the dates look like.

    Skipped whenever a template matched. When it is not skipped, everything
    on it is explicit - above all the date format, which is chosen from
    samples and never inferred.
    """

    changed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._rows: list[RawRow] = []
        self._header: tuple[str, ...] = ()
        self._choice: FileChoice | None = None

        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(tokens.Space.M)

        self.heading = QLabel()
        self.heading.setProperty("role", "h2")
        column.addWidget(self.heading)

        self.reason = QLabel()
        self.reason.setProperty("role", "caption")
        self.reason.setWordWrap(True)
        column.addWidget(self.reason)

        self.raw = QTableWidget()
        self.raw.setAccessibleName("the file as it is")
        self.raw.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.raw.verticalHeader().setVisible(False)
        column.addWidget(self.raw, stretch=1)

        form = QFormLayout()
        form.setSpacing(tokens.Space.S)

        self.header_row = QSpinBox()
        self.header_row.setAccessibleName("which row names the columns")
        self.header_row.setMinimum(0)
        self.header_row.valueChanged.connect(self._rebuild_columns)
        form.addRow("Header row", self.header_row)

        self.combos: dict[str, QComboBox] = {}
        for name, label, required in _ROLES:
            combo = QComboBox()
            combo.setAccessibleName(f"column holding the {label.lower()}")
            combo.currentIndexChanged.connect(self._refresh)
            self.combos[name] = combo
            form.addRow(f"{label}{' *' if required else ''}", combo)

        self.date_format = QComboBox()
        self.date_format.setAccessibleName("how the dates in this file are written")
        for fmt in DATE_FORMATS:
            self.date_format.addItem(f"{SAMPLE_DATE.strftime(fmt)}   ({fmt})", fmt)
        self.date_format.setEditable(True)
        self.date_format.currentIndexChanged.connect(self._refresh)
        form.addRow("Date format", self.date_format)

        self.sign = QComboBox()
        self.sign.setAccessibleName("how this file says money went out")
        # The *value*, not the member. Qt stores item data as a QVariant, and
        # a `StrEnum` member going through one comes back as a plain string -
        # so `currentData() is SignConvention.SIGNED` is quietly always false
        # and the page builds a debit/credit template for a signed file.
        self.sign.addItem("One signed amount column", SignConvention.SIGNED.value)
        self.sign.addItem("Separate debit and credit columns", SignConvention.DEBIT_CREDIT.value)
        self.sign.currentIndexChanged.connect(self._refresh)
        form.addRow("Amounts", self.sign)

        self.expense_negative = QCheckBox("A purchase is written as a negative number")
        self.expense_negative.setChecked(True)
        self.expense_negative.stateChanged.connect(self._refresh)
        form.addRow("", self.expense_negative)

        self.save_template = QCheckBox("Save this as a reusable template")
        self.save_template.setChecked(True)
        form.addRow("", self.save_template)

        self.template_name = QLineEdit()
        self.template_name.setAccessibleName("a name for this template")
        form.addRow("Template name", self.template_name)

        column.addLayout(form)

        self.parsed = QTableWidget()
        self.parsed.setAccessibleName("the first rows as this mapping reads them")
        self.parsed.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.parsed.verticalHeader().setVisible(False)
        self.parsed.setMaximumHeight(tokens.ROW_HEIGHT * (PARSED_PREVIEW_ROWS + 2))
        column.addWidget(self.parsed)

        self.verdict = QLabel()
        self.verdict.setProperty("role", "caption")
        self.verdict.setWordWrap(True)
        column.addWidget(self.verdict)

    # -- being opened ------------------------------------------------------

    def open_file(self, choice: FileChoice, *, reason: str = "") -> None:
        self._choice = choice
        self.heading.setText(f"Map the columns of {choice.name}")
        self.reason.setText(reason)
        self.template_name.setText(choice.path.stem.replace("_", " ").strip() or "Custom")

        _, rows = peek(choice.path)
        self._rows = rows
        self.header_row.setMaximum(max(len(rows) - 1, 0))

        guess = find_header(rows)
        self.header_row.setValue(rows.index(guess) if guess in rows else 0)
        self._show_raw()
        self._rebuild_columns()

    def _show_raw(self) -> None:
        width = max((len(r.cells) for r in self._rows), default=0)
        self.raw.setRowCount(len(self._rows))
        self.raw.setColumnCount(width)
        self.raw.setHorizontalHeaderLabels([str(i) for i in range(width)])
        for y, row in enumerate(self._rows):
            self.raw.setVerticalHeaderItem(y, QTableWidgetItem(str(row.source_row)))
            for x in range(width):
                self.raw.setItem(y, x, QTableWidgetItem(row.cell(x)))
        self.raw.verticalHeader().setVisible(True)

    def _rebuild_columns(self) -> None:
        """Refill every dropdown from the header row the user picked.

        The choice is kept across the rebuild where the column still exists,
        because moving the header row by one should not silently unmap four
        columns the user has already set.
        """
        index = self.header_row.value()
        self._header = self._rows[index].cells if index < len(self._rows) else ()
        width = max((len(r.cells) for r in self._rows), default=0)

        for combo in self.combos.values():
            previous = combo.currentData()
            combo.blockSignals(True)
            combo.clear()
            combo.addItem("(none)", None)
            for position in range(width):
                label = self._header[position] if position < len(self._header) else ""
                combo.addItem(f"{position}: {label}" if label else f"column {position}", position)
            if previous is not None and previous < width:
                combo.setCurrentIndex(previous + 1)
            combo.blockSignals(False)
        self._refresh()

    # -- what it has been told --------------------------------------------

    def column_map(self) -> ColumnMap | None:
        """The map as the dropdowns stand, or nothing when it is not a map
        yet. Incomplete is the normal state while somebody is filling it in,
        and is not an error to report at them.

        Only the two columns `ColumnMap` cannot refuse for itself are
        checked here. Whether a signed template has an amount column, and
        whether a debit/credit one has both, is `Template.__post_init__`'s
        business, and it is stricter than the version of those checks that
        used to sit here - two guards that no mutation could make fail,
        because the model caught every case before they did.
        """
        picked = {name: combo.currentData() for name, combo in self.combos.items()}
        if picked["purchase_date"] is None or picked["merchant"] is None:
            return None
        try:
            return ColumnMap(**picked)
        except TemplateError:
            return None

    def draft_template(self) -> Template | None:
        """The template this page describes, or nothing if it is not one."""
        columns = self.column_map()
        choice = self._choice
        if columns is None or choice is None:
            return None
        name = self.template_name.text().strip() or choice.path.stem
        try:
            return Template(
                id=slug(name),
                name=name,
                columns=columns,
                date_format=self._chosen_format(),
                file_format=choice.sniffed.file_format,
                encoding=choice.sniffed.encoding.encoding if choice.sniffed.encoding else None,
                delimiter=choice.sniffed.delimiter,
                header_row=self.header_row.value(),
                sign=self.chosen_sign(),
                expense_is_negative=self.expense_negative.isChecked(),
                header_signature=tuple(c for c in self._header if c.strip()),
            )
        except (TemplateError, ValueError):
            return None

    def chosen_sign(self) -> SignConvention:
        return SignConvention(self.sign.currentData())

    def _chosen_format(self) -> str:
        """The format picked from the list, or whatever was typed instead.

        The box is editable so that a format nobody anticipated can still be
        given. A typed entry leaves `currentIndex` at -1, which is how the
        two cases are told apart.
        """
        index = self.date_format.currentIndex()
        if index >= 0:
            data = self.date_format.itemData(index)
            if isinstance(data, str):
                return data
        return self.date_format.currentText().strip()

    def wants_saving(self) -> bool:
        return self.save_template.isChecked()

    def is_ready(self) -> bool:
        return self.draft_template() is not None and bool(self._parsed_rows())

    # -- the live preview --------------------------------------------------

    def _parsed_rows(self) -> tuple[Transaction, ...]:
        """The first few data rows, read by the real normaliser.

        The real one, rather than something simpler written for a preview:
        a live preview that parses dates differently from the import is a
        live preview that lies at the only moment it matters.
        """
        template = self.draft_template()
        choice = self._choice
        if template is None or choice is None or not self._rows:
            return ()
        after = self._rows[min(self.header_row.value(), len(self._rows) - 1)].source_row
        data = [row for row in self._rows if row.source_row > after]
        result = normalise(
            data[:PARSED_PREVIEW_ROWS],
            template,
            account_id=choice.account_id or 0,
        )
        return result.transactions

    def _refresh(self) -> None:
        template = self.draft_template()
        if template is None:
            self.parsed.setRowCount(0)
            self.verdict.setText("Point at the date, the merchant and the amount.")
            self.verdict.setProperty("state", None)
            self.changed.emit()
            return

        rows = self._parsed_rows()
        headers = ("Purchased", "Charged", "Merchant", "Amount")
        self.parsed.setColumnCount(len(headers))
        self.parsed.setHorizontalHeaderLabels(list(headers))
        self.parsed.setRowCount(len(rows))
        for y, item in enumerate(rows):
            cells = (
                item.purchase_date.isoformat(),
                item.charge_date.isoformat(),
                item.merchant_raw,
                item.amount.format(),
            )
            for x, text in enumerate(cells):
                self.parsed.setItem(y, x, QTableWidgetItem(text))

        if rows:
            self.verdict.setText(f"Reading {len(rows)} row(s) like this.")
            self.verdict.setProperty("state", "good")
        else:
            self.verdict.setText(
                "Nothing parsed with these settings. The date format is the usual cause."
            )
            self.verdict.setProperty("state", "critical")
        self.changed.emit()


# ---------------------------------------------------------------------------
# What the whole thing did
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ImportOutcome:
    """What landed, for the toast and for the caller."""

    batches: tuple[ImportBatch, ...] = ()
    imported: int = 0
    duplicates: int = 0
    unreadable: int = 0
    held_back: int = 0

    @property
    def wrote_anything(self) -> bool:
        return bool(self.batches)

    def message(self) -> str:
        """docs/DESIGN.md: `412 transactions imported - 18 duplicates skipped`.

        The counts that are zero are left off, except the first: `0
        transactions imported` is exactly the thing a user needs told.
        """
        dot = f" {chr(0x00B7)} "
        parts = [f"{self.imported} transaction{'' if self.imported == 1 else 's'} imported"]
        if self.duplicates:
            parts.append(f"{self.duplicates} duplicates skipped")
        if self.held_back:
            parts.append(f"{self.held_back} need review")
        if self.unreadable:
            parts.append(f"{self.unreadable} could not be read")
        return dot.join(parts)


def _tally(outcome: ImportOutcome, preview: ImportPreview, batch: ImportBatch) -> ImportOutcome:
    return ImportOutcome(
        batches=(*outcome.batches, batch),
        imported=outcome.imported + len(preview.to_import),
        duplicates=outcome.duplicates + len(preview.duplicates),
        unreadable=outcome.unreadable + len(preview.problems),
        held_back=outcome.held_back + len(preview.needs_review),
    )


# ---------------------------------------------------------------------------
# The wizard
# ---------------------------------------------------------------------------


Ledger = Callable[[int], Sequence[Transaction]]
"""How the wizard gets an account's existing rows, for the reconciliation
banner. A callable rather than a repository because this package may not
reach past the service, and the service cannot do it yet."""


def _no_ledger(account_id: int) -> Sequence[Transaction]:
    del account_id
    return ()


@dataclass(slots=True)
class _Queue:
    """The files still to do, and the one being done."""

    choices: list[FileChoice] = field(default_factory=list)
    index: int = 0

    @property
    def current(self) -> FileChoice | None:
        return self.choices[self.index] if self.index < len(self.choices) else None

    @property
    def left(self) -> int:
        """Files after the one being done now."""
        return max(len(self.choices) - self.index - 1, 0)

    def advance(self) -> None:
        self.index += 1


class ImportWizard(QDialog):
    """Choose files, map columns if needed, review, import."""

    finished_importing = Signal(object)
    """An `ImportOutcome`. Emitted once, when the wizard is done or
    cancelled - including when it wrote nothing, because the caller needs to
    know that too."""

    step_changed = Signal(object)

    def __init__(
        self,
        service: ImportService,
        *,
        accounts: Sequence[Account],
        ledger: Ledger | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._service = service
        self._accounts = list(accounts)
        self._ledger: Ledger = ledger or _no_ledger
        self._queue = _Queue()
        self._outcome = ImportOutcome()
        self._step = Step.CHOOSE_FILES
        self._worker: QThread | None = None

        self.setWindowTitle("Import statements")
        self.setMinimumWidth(tokens.DETAIL_OVERLAY_BELOW - tokens.SIDEBAR_WIDTH)

        column = QVBoxLayout(self)
        column.setContentsMargins(tokens.Space.L, tokens.Space.L, tokens.Space.L, tokens.Space.L)
        column.setSpacing(tokens.Space.M)

        self.pages = QStackedWidget()
        self.choose_page = ChooseFilesPage(
            accounts=self._accounts, templates=list(service.templates)
        )
        self.choose_page.changed.connect(self._refresh_buttons)
        self.map_page = MapColumnsPage()
        self.map_page.changed.connect(self._refresh_buttons)
        self.review_page = ImportReview()
        self.review_page.stated_changed.connect(self._recheck_balance)
        self.busy_page = self._build_busy_page()
        self.done_page = self._build_done_page()

        for page in (
            self.choose_page,
            self.busy_page,
            self.map_page,
            self.review_page,
            self.done_page,
        ):
            self.pages.addWidget(page)
        column.addWidget(self.pages, stretch=1)

        self.problem = QLabel()
        self.problem.setProperty("role", "caption")
        self.problem.setWordWrap(True)
        column.addWidget(self.problem)

        buttons = QHBoxLayout()
        self.back_button = QPushButton("Back")
        self.back_button.clicked.connect(self.go_back)
        buttons.addWidget(self.back_button)
        buttons.addStretch(1)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.clicked.connect(self.cancel)
        buttons.addWidget(self.cancel_button)
        self.next_button = QPushButton("Next")
        self.next_button.setProperty("variant", "primary")
        self.next_button.setDefault(True)
        self.next_button.clicked.connect(self.go_next)
        buttons.addWidget(self.next_button)
        column.addLayout(buttons)

        self._go(Step.CHOOSE_FILES)

    def _build_busy_page(self) -> QWidget:
        page = QWidget()
        inner = QVBoxLayout(page)
        inner.addStretch(1)
        self.stage = QLabel()
        self.stage.setProperty("role", "body")
        self.stage.setAlignment(Qt.AlignmentFlag.AlignCenter)
        inner.addWidget(self.stage)
        self.progress = QProgressBar()
        self.progress.setAccessibleName("import progress")
        self.progress.setTextVisible(False)
        inner.addWidget(self.progress)
        inner.addStretch(1)
        return page

    def _build_done_page(self) -> QWidget:
        page = QWidget()
        inner = QVBoxLayout(page)
        inner.setAlignment(Qt.AlignmentFlag.AlignCenter)
        glyph = QLabel(chr(0x2713))
        glyph.setProperty("role", "display")
        glyph.setAlignment(Qt.AlignmentFlag.AlignCenter)
        inner.addWidget(glyph)
        self.done_message = QLabel()
        self.done_message.setProperty("role", "body")
        self.done_message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.done_message.setWordWrap(True)
        inner.addWidget(self.done_message)
        return page

    # -- where we are ------------------------------------------------------

    @property
    def step(self) -> Step:
        return self._step

    @property
    def outcome(self) -> ImportOutcome:
        return self._outcome

    @property
    def current_file(self) -> FileChoice | None:
        return self._queue.current

    def add_files(self, paths: Sequence[Path | str]) -> list[FileChoice]:
        return self.choose_page.add_files(paths)

    def _go(self, step: Step) -> None:
        self._step = step
        page = {
            Step.CHOOSE_FILES: self.choose_page,
            Step.PREVIEWING: self.busy_page,
            Step.MAP_COLUMNS: self.map_page,
            Step.REVIEW: self.review_page,
            Step.COMMITTING: self.busy_page,
            Step.DONE: self.done_page,
        }[step]
        self.pages.setCurrentWidget(page)
        self._refresh_buttons()
        self.step_changed.emit(step)

    def _refresh_buttons(self) -> None:
        step = self._step
        self.back_button.setEnabled(step is Step.MAP_COLUMNS)
        self.cancel_button.setEnabled(step is not Step.COMMITTING)
        self.cancel_button.setText("Close" if step is Step.DONE else "Cancel")

        ready, label, problem = self._next_state()
        self.next_button.setEnabled(ready)
        self.next_button.setText(label)
        self.next_button.setVisible(step is not Step.DONE)
        self.problem.setText("" if ready else problem)

    def _next_state(self) -> tuple[bool, str, str]:
        if self._step is Step.CHOOSE_FILES:
            return self.choose_page.is_ready(), "Next", self.choose_page.problem()
        if self._step is Step.MAP_COLUMNS:
            ok = self.map_page.is_ready()
            return ok, "Next", "" if ok else "This mapping does not read any rows yet."
        if self._step is Step.REVIEW:
            return (
                self.review_page.can_commit(),
                self.review_page.commit_label(),
                "Nothing in this file is new.",
            )
        if self._step.is_busy:
            return False, "Working...", ""
        return False, "Next", ""

    # -- forwards ----------------------------------------------------------

    def go_next(self) -> None:
        if self._step is Step.CHOOSE_FILES:
            self._queue = _Queue(self.choose_page.choices)
            self._start_preview()
        elif self._step is Step.MAP_COLUMNS:
            self._accept_mapping()
        elif self._step is Step.REVIEW:
            self._start_commit()

    def go_back(self) -> None:
        """Only out of the mapping step, and only back to the file list.

        There is deliberately no back out of the review step. Going back
        from a preview would mean reading the file again to arrive at the
        same place, and back out of a *committed* file would mean undo,
        which is what the toast is for.
        """
        if self._step is Step.MAP_COLUMNS:
            self._go(Step.CHOOSE_FILES)

    def _start_preview(self) -> None:
        choice = self._queue.current
        if choice is None:
            self._finish()
            return
        self._go(Step.PREVIEWING)
        self.stage.setText(f"Reading {choice.name}")
        self.progress.setRange(0, 0)

        worker = PreviewWorker(self._service, choice, parent=self)
        worker.progressed.connect(self._on_progress)
        worker.previewed.connect(self._on_previewed)
        worker.needs_mapping.connect(self._on_needs_mapping)
        worker.failed.connect(self._on_failed)
        worker.cancelled.connect(self._on_cancelled)
        self._worker = worker
        worker.start()

    def _on_progress(self, done: int, total: int, stage: str) -> None:
        self.stage.setText(stage)
        self.progress.setRange(0, max(total, 0))
        self.progress.setValue(done)

    def _on_previewed(self, preview: ImportPreview) -> None:
        choice = self._queue.current
        if choice is None:
            return
        choice.preview = preview
        self.review_page.show_preview(preview)
        self._recheck_balance()
        self._go(step_after_preview(matched=True))

    def _on_needs_mapping(self, error: NoTemplateError) -> None:
        choice = self._queue.current
        if choice is None:
            return
        self.map_page.open_file(choice, reason=str(error))
        self._go(step_after_preview(matched=False))

    def _on_failed(self, error: Exception) -> None:
        self.problem.setText(f"{self._name_of_current()}: {error}")
        self._go(Step.CHOOSE_FILES)

    def _on_cancelled(self) -> None:
        self._finish()

    def _name_of_current(self) -> str:
        choice = self._queue.current
        return choice.name if choice else "this file"

    def _accept_mapping(self) -> None:
        choice = self._queue.current
        template = self.map_page.draft_template()
        if choice is None or template is None:
            return
        choice.template = template
        if self.map_page.wants_saving():
            # Into the live registry at least, so the other eleven monthly
            # statements in the same folder match it without being mapped
            # again. Keeping it between runs needs somewhere to keep it,
            # which is a settings path this package does not own.
            self._service.templates.add(template)
        self._start_preview()

    # -- the balance banner ------------------------------------------------

    def _recheck_balance(self) -> None:
        choice = self._queue.current
        preview = self.review_page.preview
        if choice is None or preview is None or choice.account_id is None:
            return
        account = next((a for a in self._accounts if a.id == choice.account_id), None)
        if account is None:
            return
        self.review_page.banner.show_check(
            check_balance(
                account=account,
                stored=list(self._ledger(choice.account_id)),
                preview=preview,
                stated=self.review_page.banner.stated(),
            )
        )

    # -- the write ---------------------------------------------------------

    def _start_commit(self) -> None:
        choice = self._queue.current
        if choice is None or choice.preview is None:
            return
        self._go(Step.COMMITTING)
        self.stage.setText(f"Importing {choice.name}")
        self.progress.setRange(0, 0)

        worker = CommitWorker(self._service, choice.preview, parent=self)
        worker.progressed.connect(self._on_progress)
        worker.committed.connect(self._on_committed)
        worker.failed.connect(self._on_commit_failed)
        self._worker = worker
        worker.start()

    def _on_committed(self, batch: ImportBatch) -> None:
        choice = self._queue.current
        if choice is None or choice.preview is None:
            return
        choice.batch = batch
        self._outcome = _tally(self._outcome, choice.preview, batch)

        files_left = self._queue.left
        self._queue.advance()
        if step_after_review(files_left=files_left) is Step.PREVIEWING:
            self._start_preview()
        else:
            self._finish()

    def _on_commit_failed(self, error: Exception) -> None:
        """A commit that failed wrote nothing - the pipeline is atomic - so
        the file stays in the queue and the user is told which one it was."""
        self.problem.setText(f"{self._name_of_current()} was not imported: {error}")
        self._go(Step.REVIEW)

    # -- the end -----------------------------------------------------------

    def cancel(self) -> None:
        """Stop. Anything not yet committed is not written.

        Files already committed stay committed: each is its own atomic
        write, and there is no transaction spanning a folder. The outcome
        says what landed so the caller can offer to undo it, which is honest
        in a way that silently rolling back half an import would not be.
        """
        worker = self._worker
        if isinstance(worker, PreviewWorker) and worker.isRunning():
            worker.cancel()
            worker.wait()
        self._finish()

    def _finish(self) -> None:
        self.done_message.setText(self._outcome.message())
        self.done_message.setAccessibleName(self._outcome.message())
        self._go(Step.DONE)
        self.finished_importing.emit(self._outcome)
        if self._outcome.wrote_anything:
            self.accept()
        else:
            self.reject()

    def undo_all(self) -> int:
        """Take every batch of this run back out, newest first. Returns how
        many rows went."""
        removed = 0
        for batch in reversed(self._outcome.batches):
            if batch.id is not None:
                removed += self._service.undo(batch.id)
        self._outcome = ImportOutcome()
        return removed


__all__ = [
    "DATE_FORMATS",
    "DETECT",
    "PEEK_ROWS",
    "STATEMENT_SUFFIXES",
    "ChooseFilesPage",
    "CommitWorker",
    "FileChoice",
    "FileRow",
    "ImportOutcome",
    "ImportWizard",
    "Ledger",
    "MapColumnsPage",
    "PreviewWorker",
    "Step",
    "gather_files",
    "peek",
    "slug",
    "step_after_preview",
    "step_after_review",
]
