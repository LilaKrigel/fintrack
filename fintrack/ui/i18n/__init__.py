"""Hebrew and right-to-left (work package S53).

Two halves, kept apart on purpose. `direction` knows which way an
interface runs and how to stop a mixed-direction line reordering; it
contains no Hebrew at all. `catalogue` knows the Hebrew and nothing
about layout. Neither needs the other, and the test for either is
readable without the other.

`apply` is the one call a window makes.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QCoreApplication

from fintrack.ui.i18n import names
from fintrack.ui.i18n.catalogue import (
    Catalogue,
    CatalogueError,
    current,
    install,
    load,
    missing_from,
    parse,
    tr,
    untranslated_in,
    with_foreign_digits,
)
from fintrack.ui.i18n.direction import (
    ISOLATE_END,
    ISOLATE_START,
    Language,
    amount,
    day,
    direction_for,
    first_strong,
    has_foreign_digits,
    has_hebrew,
    is_neutral,
    isolate,
    isolated,
    mirrored,
    mirrored_columns,
    strip_isolates,
    tag,
)


def apply(app: QCoreApplication, language: Language, *, folder: Path | None = None) -> Catalogue:
    """Set the language and the direction together.

    One call, because they are one decision: an application that
    loaded Hebrew strings and left the layout running left to right
    is a worse result than either half alone, and two calls is one
    opportunity to do exactly that.
    """
    catalogue = load(language, folder=folder)
    install(catalogue)
    setter = getattr(app, "setLayoutDirection", None)
    if setter is not None:
        setter(direction_for(language))
    return catalogue


__all__ = [
    "ISOLATE_END",
    "ISOLATE_START",
    "Catalogue",
    "CatalogueError",
    "Language",
    "amount",
    "apply",
    "current",
    "day",
    "direction_for",
    "first_strong",
    "has_foreign_digits",
    "has_hebrew",
    "install",
    "is_neutral",
    "isolate",
    "isolated",
    "load",
    "mirrored",
    "mirrored_columns",
    "missing_from",
    "names",
    "parse",
    "strip_isolates",
    "tag",
    "tr",
    "untranslated_in",
    "with_foreign_digits",
]
