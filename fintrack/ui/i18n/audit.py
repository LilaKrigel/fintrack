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

SHOWING_CALLS: Final = frozenset(
    {
        "QLabel",
        "QPushButton",
        "QCheckBox",
        "QRadioButton",
        "QGroupBox",
        "QAction",
        "QToolButton",
        "EmptyState",
        "StatTile",
        "Toast",
        "_labelled",
    }
)
"""Constructors whose first positional string is on screen.

`_labelled` is this codebase's own caption-and-control pair, not a Qt
class. It is here because S54 found nine labels - Theme, Period, Back
up, Keep this many - that went through it and therefore past the
guard, which is the exact failure the guard exists to prevent. A
helper that puts words on screen belongs in this list however local
it is."""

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

    Includes wrapped and unwrapped alike: this is what a catalogue
    has to cover, and `unwrapped` is the separate question of what
    the code forgot.
    """
    return {hit[0] for hit in _showing(ast.parse(source), relative)}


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
        if name in SHOWING_CALLS and node.args:
            yield node.args[0]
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
    "views/figures.py": frozenset({"SEVERITIES", "CASH_BASIS", "SPENDING_BASIS"}),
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


def files_in(folder: Path) -> list[Path]:
    """Every screen file under a directory, machinery excluded."""
    return [
        path
        for path in sorted(folder.rglob("*.py"))
        if not any(part in MACHINERY for part in path.parts)
    ]


def relative_to_ui(path: Path, folder: Path) -> str:
    return path.relative_to(folder).as_posix()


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
    "WRAPPERS",
    "denied_in",
    "files_in",
    "is_prose",
    "prose_constants",
    "relative_to_ui",
    "sources_in",
    "template_of",
    "unwrapped",
    "visible_strings",
]
