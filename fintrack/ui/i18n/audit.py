"""Finding the strings a person will read, without running the program.

"No untranslated strings" is only a claim if something can list them,
and the only way to list them without clicking every screen is to
read the source. This walks the AST of `ui/` the way S39's style
guard does, and for the same reason: a rule enforced in review is a
rule that holds until the week somebody is busy.

**It looks at where a string lands, not at what it says.** A literal
is user-visible when it is handed to a widget that shows text -
`QLabel("...")`, `setText("...")`, `addItem("...")` - or assigned to
a module-level constant in screaming case, which is this codebase's
habit for a sentence it shows. Everything else is a property name, a
Qt role, a SQL fragment or a dictionary key, and translating those
would break the program rather than localise it.

**What it cannot see is written down rather than ignored.** A string
built at runtime out of two translated halves is invisible to a
reader of the source, and so is one that arrives from the database.
The first is handled by translating the halves; the second is a
merchant name, which must not be translated at all.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path
from typing import Final

SHOWING_CALLS: Final[dict[str, int]] = {
    "QLabel": 0,
    "QPushButton": 0,
    "QCheckBox": 0,
    "QRadioButton": 0,
    "QGroupBox": 0,
    "QAction": 0,
    "QToolButton": 0,
    "Toast": 0,
    "_labelled": 0,
    "_section": 0,
    # These two take a glyph first and the sentence second. Reading
    # argument zero of an `EmptyState` collects a box-drawing
    # character and leaves the sentence beside it untranslated, which
    # is what happened: S56 found five empty states still in English
    # on screens this guard had passed.
    "EmptyState": 1,
    "StatTile": 1,
}
"""Calls that put a string on screen, and which argument carries it.

A map rather than a set, because the position is not always zero and
guessing that it is produces a guard that passes a screen it never
actually read.

`_labelled` and `_section` are this codebase's own helpers, not Qt
classes. They are here because a helper that puts words on screen
belongs in this list however local it is - S54 and S56 each found a
set of labels that went past the guard through one of them.
"""

SHOWING_METHODS: Final = frozenset(
    {
        "setText",
        "setPlaceholderText",
        "setToolTip",
        "setWindowTitle",
        "setTitle",
        "setAccessibleName",
        "setAccessibleDescription",
        "addItem",
        "addTab",
        "setStatusTip",
        "setWhatsThis",
    }
)
"""Methods whose string argument is on screen or read aloud. The
accessible ones are in the list on purpose: section 10 asks for a
screen reader to announce every control meaningfully, and announcing
it in English to somebody using the Hebrew interface is not that."""

WRAPPERS: Final = frozenset({"tr", "translate", "_"})
"""A call that marks a string as translatable. `tr` is this project's."""

EXEMPT: Final = frozenset({"", " ", "-", "...", ":"})
"""Punctuation and spacers, which have no translation and would fill
a catalogue with noise."""


def is_prose(text: str) -> bool:
    """Whether this string is something a translator could work on.

    A string with no letter in it is a glyph, a separator or a format
    placeholder - `[]`, `/`, `{}` - and putting those in a catalogue
    fills it with entries nobody can translate and a reviewer has to
    skip past every time.
    """
    stripped = text.strip()
    return bool(stripped) and stripped not in EXEMPT and any(ch.isalpha() for ch in stripped)


def _calls_wrapper(node: ast.Call) -> bool:
    func = node.func
    if isinstance(func, ast.Name):
        return func.id in WRAPPERS
    return isinstance(func, ast.Attribute) and func.attr in WRAPPERS


def _is_wrapped(node: ast.expr) -> bool:
    """Whether this expression has been through `tr`, however it is spelt."""
    if isinstance(node, ast.Call):
        func = node.func
        if _calls_wrapper(node):
            return True
        # `tr(X).format(...)` and `tr(X).upper()` are still translated.
        if isinstance(func, ast.Attribute):
            return _is_wrapped(func.value)
    if isinstance(node, ast.BinOp):
        return _is_wrapped(node.left) or _is_wrapped(node.right)
    if isinstance(node, ast.JoinedStr):
        return any(
            _is_wrapped(piece.value)
            for piece in node.values
            if isinstance(piece, ast.FormattedValue)
        )
    if isinstance(node, ast.IfExp):
        # A branch that is not prose needs no wrapping: one side of
        # `tr("as of {}").format(x) if x else ""` is an empty string,
        # and demanding `tr("")` of it would be nonsense.
        return all(
            _is_wrapped(branch) or not any(_literals_are_prose(branch))
            for branch in (node.body, node.orelse)
        )
    return False


def _literals_are_prose(node: ast.expr) -> Iterator[bool]:
    """Whether each string this branch could show needs translating."""
    for text in _literals(node):
        if is_prose(text):
            yield True


def _literals(node: ast.expr) -> Iterator[str]:
    """Every translatable string this expression would put on screen.

    An f-string yields one entry, not one per fragment between the
    braces: `f"{n} of {total}"` is a sentence whose word order a
    translator may have to change, and handing them `" of "` on its
    own gives them no way to do it. The substitutions become `{}`,
    which is what a catalogue entry for it has to look like.
    """
    if isinstance(node, ast.Call) and _calls_wrapper(node) and node.args:
        # `tr("Amount")` still shows "Amount"; the catalogue needs it.
        yield from _literals(node.args[0])
    elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        # `tr("Check {}").format(name)` shows "Check {}", which is the
        # entry a translator works on - and the one a reader of the
        # catalogue has to be able to find.
        yield from _literals(node.func.value)
    elif isinstance(node, ast.Constant) and isinstance(node.value, str):
        yield node.value
    elif isinstance(node, ast.IfExp):
        yield from _literals(node.body)
        yield from _literals(node.orelse)
    elif isinstance(node, ast.JoinedStr):
        yield template_of(node)


def template_of(node: ast.JoinedStr) -> str:
    """An f-string as a translator would see it: text with holes."""
    parts: list[str] = []
    for piece in node.values:
        if isinstance(piece, ast.Constant) and isinstance(piece.value, str):
            parts.append(piece.value)
        else:
            parts.append("{}")
    return "".join(parts)


def visible_strings(source: str, relative: str = "") -> set[str]:
    """Every literal this file would show a person.

    Two sources, and the second one took three rounds of missed
    translations to arrive at. The first is the showing positions -
    a literal handed to a widget. The second is *every* string passed
    to `tr`, wherever it sits: a caption built in a tuple inside a
    loop is not a showing position and never was, but the code has
    asked for a translation of it, and a catalogue that does not have
    it leaves that caption in English on an otherwise Hebrew screen.

    If the code asks, the file needs the entry. That rule needs no
    knowledge of where the string was standing.
    """
    tree = ast.parse(source)
    found = {hit[0] for hit in _showing(tree, relative)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and _calls_wrapper(node) and node.args:
            found |= {text for text in _literals(node.args[0]) if is_prose(text)}
    return found


def unwrapped(source: str, where: str = "<sample>", relative: str = "") -> list[str]:
    """Every place a person would be shown an untranslated string.

    Two kinds, and the second is the one a reader misses. A literal
    handed straight to a widget is obvious. A *constant* is not: its
    definition holds the English source text, which is correct and
    must stay, so the question is not how it was written but whether
    every place that reads it asks `tr` first. One unwrapped load in
    one branch leaves that string in English for ever, and nothing
    about the definition shows it.
    """
    tree = ast.parse(source)
    found = [
        f"{where}:{line}: {text!r}"
        for text, line, wrapped, at_top in _positions(tree, relative)
        if not wrapped and not at_top
    ]
    found += [
        f"{where}:{node.lineno}: {node.id} read without tr()"
        for node in _bare_loads(tree, denied_in(relative))
    ]
    return sorted(found)


def _positions(tree: ast.Module, relative: str) -> Iterator[tuple[str, int, bool, bool]]:
    """with the definition flag, typed so mypy can unpack it."""
    for hit in _showing(tree, relative, with_position=True):
        assert len(hit) == 4
        yield hit


def prose_constants(tree: ast.Module, denied: frozenset[str]) -> set[str]:
    """Module-level SCREAMING_CASE names holding one prose string.

    Only plain strings. A table of column headings is wrapped where
    it is looked up, because `tr(HEADINGS)` is not a thing.
    """
    found: set[str] = set()
    for node in tree.body:
        target: ast.expr | None = None
        value: ast.expr | None = None
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            target, value = node.target, node.value
        elif isinstance(node, ast.Assign) and len(node.targets) == 1:
            target, value = node.targets[0], node.value
        if target is None or value is None or not _is_shown_constant(target, denied):
            continue
        if (
            isinstance(value, ast.Constant)
            and isinstance(value.value, str)
            and is_prose(value.value)
            and isinstance(target, ast.Name)
        ):
            found.add(target.id)
    return found


def _bare_loads(tree: ast.Module, denied: frozenset[str]) -> list[ast.Name]:
    """Every read of a prose constant that is not inside a `tr` call."""
    names = prose_constants(tree, denied)
    if not names:
        return []
    inside: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and _calls_wrapper(node):
            for child in ast.walk(node):
                if child is not node:
                    inside.add(id(child))
    return [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Name)
        and isinstance(node.ctx, ast.Load)
        and node.id in names
        and id(node) not in inside
    ]


def _showing(
    tree: ast.AST, relative: str = "", *, with_position: bool = False
) -> Iterator[tuple[str, int, bool] | tuple[str, int, bool, bool]]:
    """Every user-visible literal in a parsed file, with its line and
    whether it went through `tr`.

    Module-level constants are read from the module body rather than
    from a walk, because a walk also finds `StrEnum` members - and a
    `StrEnum` value is a stable identifier the database and the
    catalogue both key on. Where one of those is shown, the screen
    translates it at the point of display, which is a `setText` call
    the walk below does find.
    """
    top_level = tree.body if isinstance(tree, ast.Module) else []
    denied = denied_in(relative)
    for node in ast.walk(tree):
        at_top = node in top_level
        for expression in _showing_positions(node, at_top=at_top, denied=denied):
            wrapped = _is_wrapped(expression)
            for text in _literals(expression):
                if not is_prose(text):
                    continue
                line = getattr(expression, "lineno", 0)
                yield (
                    (text, line, wrapped, at_top)
                    if with_position
                    else (
                        text,
                        line,
                        wrapped,
                    )
                )


def _showing_positions(
    node: ast.AST, *, at_top: bool = True, denied: frozenset[str] = frozenset()
) -> Iterator[ast.expr]:
    """Where in this node a user-visible string could be sitting."""
    if isinstance(node, ast.Call):
        name = None
        if isinstance(node.func, ast.Name):
            name = node.func.id
        elif isinstance(node.func, ast.Attribute):
            name = node.func.attr
        if name in SHOWING_CALLS:
            index = SHOWING_CALLS[name]
            if len(node.args) > index:
                yield node.args[index]
        elif name in SHOWING_METHODS:
            yield from node.args[:1]
    elif at_top and isinstance(node, ast.AnnAssign) and _is_shown_constant(node.target, denied):
        if node.value is not None:
            yield from _every_string(node.value)
    elif (
        at_top
        and isinstance(node, ast.Assign)
        and any(_is_shown_constant(target, denied) for target in node.targets)
    ):
        yield from _every_string(node.value)


def _every_string(value: ast.expr) -> Iterator[ast.expr]:
    """A constant's text, whether it is one string or a table of them.

    A dict of column headings is as much on screen as a single
    sentence is, and reading only the first would leave six of seven
    columns in English.
    """
    if isinstance(value, ast.Dict | ast.Tuple | ast.List | ast.Set):
        for node in ast.walk(value):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                yield node
    else:
        yield value


def _is_shown_constant(target: ast.expr, denied: frozenset[str] = frozenset()) -> bool:
    """A module-level SCREAMING_CASE name, which is this codebase's
    habit for a sentence it puts on screen.

    A name with a leading underscore is private machinery, and one
    ending `_KEY`, `_GLYPH` or `_ROLE` is a settings key, a symbol or
    a Qt property value - none of which is prose.
    """
    if not isinstance(target, ast.Name):
        return False
    name = target.id
    if not name.isupper() or name.startswith("_"):
        return False
    if name in denied:
        return False
    if name.startswith(("KEY_", "GLYPH_")):
        return False
    return not name.endswith(("_KEY", "_GLYPH", "_ROLE", "_DIR", "_PATH", "_FILENAME"))


NOT_PROSE: Final[dict[str, frozenset[str]]] = {
    "views/settings.py": frozenset(
        {
            "THEME",
            "DATE_BASIS",
            "FIRST_WEEKDAY",
            "FONT_SCALE",
            "BACKUP_CADENCE",
            "BACKUP_KEEP",
            "BACKUP_FOLDER",
            "WARN_PLAINTEXT",
            "DEFAULTS",
        }
    ),
    "views/alerts.py": frozenset({"STATES"}),
    # A file extension, a settings-file heading, and the glob patterns
    # a file dialog filters on. Translating any of them would be a
    # dialog that matches no files and a preferences file whose keys
    # move when the language does. `REPORT_WRITERS` is keyed by
    # extension too, which is why it is here rather than its values.
    "shell/application.py": frozenset(
        {"SUFFIX", "REPORT_FILTERS", "REPORT_WRITERS", "EVERYTHING_FILTER"}
    ),
    "shell/preferences.py": frozenset({"PREFIX"}),
    # The two `View` members' values. Lowercase identifiers that the
    # segmented control keys on and a saved preference is written as -
    # the words a person reads are separate literals beside them.
    "views/reports.py": frozenset({"CHART", "TABLE"}),
    "figures.py": frozenset({"SEVERITIES", "CASH_BASIS", "SPENDING_BASIS"}),
    "theme/tokens.py": frozenset({"GENERIC_FALLBACK", "FONT_STACKS", "LIGHT", "DARK", "STATUS"}),
    "wizards/import_wizard.py": frozenset({"DATE_FORMATS", "STATEMENT_SUFFIXES"}),
    "charts/palette.py": frozenset({"TOO_MANY"}),
    "charts/base.py": frozenset({"TOO_MANY_AXES"}),
}
"""Constants that are written like prose and are not.

Settings keys, Qt property values, font stacks, `strftime` patterns
and one exception message meant for whoever is reading a traceback.
Listed by name rather than guessed from the text, because every
heuristic that distinguishes "critical" the Qt state from "balances"
the English word gets one of them wrong - and a test holds this list
against the files, so a renamed constant shows up as a failure
rather than as a string quietly dropping out of the catalogue.
"""


def denied_in(relative: str) -> frozenset[str]:
    """The non-prose constants of one file, keyed the way `NOT_PROSE`
    spells it: with forward slashes, relative to `ui/`."""
    return NOT_PROSE.get(relative.replace("\\", "/"), frozenset())


MACHINERY: Final = ("i18n",)
"""Directories under `ui/` that hold no screens. This package is the
translation machinery; its own constants are isolate characters and
language codes, not sentences."""


WORDS_IN_MACHINERY: Final = ("names.py",)
"""The one file inside the machinery that holds English.

`i18n/names.py` is the table of display names for the enums the
interface shows, so its strings have to reach the catalogue like any
other. Excluding the whole package would leave forty words out of
`he.ts` and nothing would say so.
"""


def files_in(folder: Path) -> list[Path]:
    """Every file under a directory that can put words on a screen."""
    return [
        path
        for path in sorted(folder.rglob("*.py"))
        if path.name in WORDS_IN_MACHINERY or not any(part in MACHINERY for part in path.parts)
    ]


def relative_to_ui(path: Path, folder: Path) -> str:
    return path.relative_to(folder).as_posix()


def translated_enum_members(source: str, where: str = "<sample>") -> list[str]:
    """Enum members whose value is run through `tr`.

    An enum member's value is an identifier: it is written to the
    database, used as a settings value and compared against strings
    already on disk. Translating it makes the identifier depend on
    the language, so the same preference saved in Hebrew and read in
    English is two different values.

    It is invisible in English, where most translations are the
    source text, which is exactly how one of these shipped.
    """
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.ClassDef):
            continue
        if not any(
            (isinstance(base, ast.Name) and base.id.endswith("Enum"))
            or (isinstance(base, ast.Attribute) and base.attr.endswith("Enum"))
            for base in node.bases
        ):
            continue
        for statement in node.body:
            if not isinstance(statement, ast.Assign | ast.AnnAssign):
                continue
            value = statement.value
            if value is not None and _is_wrapped(value):
                found.append(f"{where}:{statement.lineno}: {node.name} member is translated")
    return found


def sources_in(folder: Path) -> set[str]:
    """Every user-visible literal under a directory."""
    found: set[str] = set()
    for path in files_in(folder):
        found |= visible_strings(path.read_text(encoding="utf-8"), relative_to_ui(path, folder))
    return found


__all__ = [
    "EXEMPT",
    "MACHINERY",
    "NOT_PROSE",
    "SHOWING_CALLS",
    "SHOWING_METHODS",
    "WORDS_IN_MACHINERY",
    "WRAPPERS",
    "denied_in",
    "files_in",
    "is_prose",
    "prose_constants",
    "relative_to_ui",
    "sources_in",
    "template_of",
    "translated_enum_members",
    "unwrapped",
    "visible_strings",
]
