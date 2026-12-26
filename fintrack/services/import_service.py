"""Importing a statement, as the rest of the application asks for it.

The pipeline (`ingest/pipeline.py`) knows how to turn a file into verdicts but
nothing about where the ledger lives. This service is the join: it hands the
pipeline a view of what is already stored, fills in what the account knows -
its billing day, above all - and owns the two-step shape the whole design
rests on.

    preview = service.preview(path, account_id=card.id)   # writes nothing
    ...the user looks at it, and only then...
    batch = service.commit(preview)                        # all or nothing

Keeping those two as separate calls, with a user between them, is what makes
"no write without a preview the user confirmed" structural rather than a rule
someone has to remember.
"""

from __future__ import annotations

import threading
from contextlib import suppress
from dataclasses import replace
from datetime import datetime
from pathlib import Path

from fintrack.core.models import ImportBatch
from fintrack.ingest.banks import shipped_templates
from fintrack.ingest.dedup import RepositoryIndex
from fintrack.ingest.pipeline import (
    ImportPreview,
    Progress,
)
from fintrack.ingest.pipeline import (
    commit as pipeline_commit,
)
from fintrack.ingest.pipeline import (
    preview as pipeline_preview,
)
from fintrack.ingest.pipeline import (
    undo as pipeline_undo,
)
from fintrack.ingest.templates import Template, TemplateRegistry
from fintrack.storage.audit import AuditSource
from fintrack.storage.repositories import Repositories


class ImportService:
    """Everything the import wizard needs, and nothing it does not."""

    def __init__(self, repos: Repositories, templates: TemplateRegistry | None = None) -> None:
        """Without a registry, the templates that ship with FinTrack.

        Passing one is how the tests pin behaviour to a known set, and how
        the mapping wizard will offer a user's own templates alongside the
        shipped ones later.
        """
        self._repos = repos
        self._templates = templates if templates is not None else shipped_templates()

    @property
    def templates(self) -> TemplateRegistry:
        return self._templates

    # -- step one ----------------------------------------------------------

    def preview(
        self,
        path: Path | str,
        *,
        account_id: int,
        template: Template | None = None,
        account_ref: str | None = None,
        cutoff_days: int = 0,
        progress: Progress | None = None,
        cancel: threading.Event | None = None,
    ) -> ImportPreview:
        """What importing this file into this account would do.

        The account is loaded for one reason that matters: its `charge_day`.
        A card file that carries a single date per row cannot produce an
        honest charge date without it, and getting that wrong moves spending
        into the wrong month on the screen the user looks at most.
        """
        account = self._repos.accounts.get(account_id)
        result = pipeline_preview(
            path,
            existing=RepositoryIndex(self._repos.transactions),
            account_id=account_id,
            template=template,
            registry=self._templates,
            account_ref=account_ref,
            charge_day=account.charge_day,
            cutoff_days=cutoff_days,
            progress=progress,
            cancel=cancel,
        )
        return replace(result, file_seen_before=self.already_imported(result.file_hash))

    # -- step two ----------------------------------------------------------

    def commit(
        self,
        preview: ImportPreview,
        *,
        source: AuditSource = AuditSource.USER,
        now: datetime | None = None,
        progress: Progress | None = None,
    ) -> ImportBatch:
        """Write the new rows. Atomic, recorded, and undoable.

        The query planner's statistics are refreshed afterwards. An
        import is the one moment the table changes shape enough for
        them to matter, and a plan chosen from stale statistics is how
        a report that was fast in January becomes slow in June.

        **The refresh cannot fail the import, and it used to be able
        to.** `analyse()` ran bare on the line after the commit, so a
        database that had just accepted three hundred rows and written
        its audit entry could still raise on the way out - the file
        locked by another connection, the disk full after the write -
        and the caller would see an exception from `commit`. The
        wizard reads that as "the import failed" and says so, while
        the rows are in the ledger: the worst possible answer, because
        the obvious response is to import the file again.

        So the statistics are best-effort. They are an optimisation
        and nothing reads them for correctness; a stale plan makes a
        report slow, and a false failure here makes a person duplicate
        their statement. `ANALYZE` is cheap to retry and the next
        import runs it again anyway.
        """
        batch = pipeline_commit(preview, self._repos, source=source, now=now, progress=progress)
        with suppress(Exception):
            self._repos.database.analyse()
        return batch

    def undo(self, batch_id: int) -> int:
        """Take an import back out. Returns how many rows it removed."""
        return pipeline_undo(batch_id, self._repos)

    # -- what has been imported before -------------------------------------

    def history(self) -> list[ImportBatch]:
        """Every import, most recent first."""
        return self._repos.imports.list_all()

    def already_imported(self, file_hash: str) -> bool:
        """Has this exact file been committed before?

        By content, not by name. `statement.csv` downloaded twice is the same
        file; `statement (1).csv` is too.
        """
        return self._repos.imports.has_file_hash(file_hash)
