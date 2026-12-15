"""The templates that ship with FinTrack, one JSON file per export.

A template is data, not code, and that is the point. An institution that
renames a column breaks one file that anyone can read and fix, rather than a
parser that only a programmer can. The same files are what the mapping wizard
writes when a user maps an institution FinTrack has never seen.

**These layouts are modelled, not measured.** They are built from public
descriptions of what each institution exports, not from files in hand, and
each one says so in its own `notes`. Matching needs 60% of a header signature
and a clear margin over the runner-up, so a real export whose wording differs
in a cell or two still matches - and when one does turn up, correcting the
JSON is the whole of the work.

The fixtures in tests/fixtures/statements hold invented data only. No real
statement belongs in this repository, and `test_bank_templates.py` checks
that mechanically rather than trusting anyone's memory.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from fintrack.ingest.templates import TemplateRegistry

TEMPLATE_DIR = Path(__file__).parent


@lru_cache(maxsize=1)
def shipped_templates() -> TemplateRegistry:
    """Every template in this directory, loaded once.

    Cached because the files do not change while the application runs and
    every import preview would otherwise re-read and re-validate all of them.
    """
    return TemplateRegistry.from_directory(TEMPLATE_DIR)


def template_ids() -> list[str]:
    """The ids available, sorted. Used by the tests and by the wizard's
    "is this institution already known?" check."""
    return sorted(template.id for template in shipped_templates())
