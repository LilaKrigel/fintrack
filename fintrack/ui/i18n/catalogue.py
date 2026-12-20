"""The Hebrew strings, and the machinery that finds one.

**The catalogue is read from the `.ts` file, not from a compiled
`.qm`.** Qt's usual pipeline runs `lrelease` over the XML to produce
a binary, and a translation that exists only after a toolchain step
is a translation that silently vanishes on a machine where the
toolchain is missing - the application comes up in English and
nobody is told why. The XML is a few hundred entries; parsing it
costs milliseconds at startup and costs nothing to ship.

**Translation is a module function, not a method on a widget.** `tr`
can be called from anywhere, including from the pure helpers that
build a sentence out of two halves, and a test can call it without
constructing a QObject.

**A missing translation returns the source text.** Not an empty
string and not a marker: an interface with "Accounts" in it among
the Hebrew is readable, and one with "" or "!!Accounts!!" is not.
The missing ones are found by `missing_from`, which is a test's job
rather than a user's.

**The language is chosen once, at startup.** Changing it writes the
setting and asks for a restart, rather than walking the widget tree
retranslating. Qt supports the live path through `retranslateUi`,
but only for widgets built by its own designer, and hand-written
screens that half-retranslate are worse than ones that ask.
"""

from __future__ import annotations

import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from fintrack.ui.i18n.direction import Language, has_foreign_digits

LOCALE_DIR: Final = Path(__file__).resolve().parents[2] / "locale"
"""`fintrack/locale/`, beside the package rather than inside `ui`, so
that a translation is data the application ships rather than code it
imports."""

UNFINISHED: Final = "unfinished"
"""What Qt Linguist writes on an entry somebody has not done yet. An
unfinished entry is treated as missing, because a half-typed
translation on screen is worse than the English."""


class CatalogueError(ValueError):
    """A translation file that cannot be read."""


@dataclass(frozen=True, slots=True)
class Catalogue:
    """Every string in one language."""

    language: Language
    entries: dict[str, str] = field(default_factory=dict)
    unfinished: tuple[str, ...] = ()

    def get(self, source: str) -> str:
        """The translation, or the source text when there is none.

        Falling back to the source rather than to a marker: an
        interface with one English word in it is readable, and one
        with `!!Accounts!!` is a bug report written to the wrong
        audience.
        """
        return self.entries.get(source, source)

    def has(self, source: str) -> bool:
        return source in self.entries

    def __len__(self) -> int:
        return len(self.entries)


def parse(text: str, *, language: Language) -> Catalogue:
    """Read a Qt Linguist `.ts` document.

    Only the three things that matter are read - source, translation
    and whether it is finished - because a parser that understood
    the whole format would be a parser with more to go wrong than
    the format is worth here.
    """
    try:
        root = ElementTree.fromstring(text)
    except ElementTree.ParseError as error:
        raise CatalogueError(f"the translation file is not valid XML: {error}") from error

    entries: dict[str, str] = {}
    unfinished: list[str] = []
    for message in root.iter("message"):
        source_node = message.find("source")
        translation_node = message.find("translation")
        if source_node is None or source_node.text is None:
            continue
        source = source_node.text
        if translation_node is None:
            unfinished.append(source)
            continue
        if translation_node.get("type") == UNFINISHED or not (translation_node.text or "").strip():
            unfinished.append(source)
            continue
        entries[source] = translation_node.text or ""
    return Catalogue(language=language, entries=entries, unfinished=tuple(unfinished))


def load(language: Language, *, folder: Path | None = None) -> Catalogue:
    """The catalogue for a language, or an empty one for English.

    English has no file: it is the source text, and a file that
    translated every English string to itself would be a second copy
    of the interface able to disagree with the first.
    """
    if language is Language.ENGLISH:
        return Catalogue(language=language)
    path = (folder or LOCALE_DIR) / f"{language.value}.ts"
    if not path.exists():
        raise CatalogueError(f"there is no translation at {path}")
    return parse(path.read_text(encoding="utf-8"), language=language)


# ---------------------------------------------------------------------------
# The one that is installed
# ---------------------------------------------------------------------------

_current: Catalogue = Catalogue(language=Language.ENGLISH)


def install(catalogue: Catalogue) -> Catalogue:
    """Make this the catalogue `tr` reads. Returns the previous one,
    so a test can put it back."""
    global _current
    previous, _current = _current, catalogue
    return previous


def current() -> Catalogue:
    return _current


def language() -> Language:
    return _current.language


def tr(source: str) -> str:
    """The string a person should see.

    Takes the English text rather than a key. A key-based catalogue
    needs every call site to agree on a name nobody can read, and the
    first thing that goes wrong is a screen showing `accounts.title`.
    """
    return _current.get(source)


# ---------------------------------------------------------------------------
# Auditing a catalogue rather than trusting it
# ---------------------------------------------------------------------------


def missing_from(catalogue: Catalogue, sources: set[str]) -> list[str]:
    """Which of these strings the catalogue cannot translate, sorted.

    Sorted so that a failure message reads the same on two runs: a
    test whose output reorders is a test nobody diffs.
    """
    return sorted(source for source in sources if not catalogue.has(source))


def with_foreign_digits(catalogue: Catalogue) -> list[str]:
    """Every translation that smuggled in a non-Latin digit.

    Section 10 says numbers stay Latin. A translator typing a figure
    in Eastern Arabic numerals is the realistic way that rule breaks,
    and it breaks silently.
    """
    return sorted(
        source for source, translated in catalogue.entries.items() if has_foreign_digits(translated)
    )


def untranslated_in(catalogue: Catalogue) -> tuple[str, ...]:
    """What the file itself admits it has not done."""
    return catalogue.unfinished


__all__ = [
    "LOCALE_DIR",
    "UNFINISHED",
    "Catalogue",
    "CatalogueError",
    "current",
    "install",
    "language",
    "load",
    "missing_from",
    "parse",
    "tr",
    "untranslated_in",
    "with_foreign_digits",
]
