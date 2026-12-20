"""Guards the architecture described in docs/DESIGN.md section 2.

These tests are static: they parse the source with `ast` rather than importing
it, so they run without any dependency installed and cannot be fooled by an
import that happens to be lazy.

Three rules:

1. **Dependencies point one way.** `core` < `storage` < `ingest` < `services`
   < `ui`. A module may import its own layer and anything below it, never
   anything above.

2. **`core` is pure.** It imports the standard library and nothing else - no
   PySide6, no sqlcipher3, no pandas. This is what keeps the engine testable
   without a window and portable to another interface later.

3. **Nothing anywhere opens the network.** The privacy claim in README.md is
   only as good as this check and its runtime counterpart in
   tests/security/test_no_network.py (work package S55).

If one of these fails, the fix is almost never to edit this file.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

PACKAGE_ROOT = Path(__file__).resolve().parents[2] / "fintrack"
PACKAGE_NAME = "fintrack"

# Lower number = lower layer. A module may import its own layer and below.
LAYERS: dict[str, int] = {
    "core": 0,
    "storage": 1,
    "ingest": 2,
    "services": 3,
    "ui": 4,
}
TOP_LEVEL_LAYER = max(LAYERS.values()) + 1
"""fintrack/main.py sits above everything and may import anything."""

NETWORK_MODULES = frozenset(
    {
        "socket",
        "socketserver",
        "ssl",
        "ftplib",
        "smtplib",
        "poplib",
        "imaplib",
        "telnetlib",
        "xmlrpc",
        "http",
        "urllib3",
        "requests",
        "httpx",
        "aiohttp",
        "websockets",
        "paramiko",
    }
)
"""Banned everywhere in the package. `urllib` is handled separately: only
`urllib.request` opens connections, while `urllib.parse` is harmless."""


def iter_source_files() -> list[Path]:
    return sorted(p for p in PACKAGE_ROOT.rglob("*.py") if "__pycache__" not in p.parts)


def module_name(path: Path) -> str:
    """fintrack/core/money.py -> fintrack.core.money"""
    rel = path.relative_to(PACKAGE_ROOT.parent).with_suffix("")
    parts = list(rel.parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def layer_of(mod: str) -> int | None:
    """The layer a fintrack module belongs to, or None if it is not ours."""
    parts = mod.split(".")
    if parts[0] != PACKAGE_NAME:
        return None
    if len(parts) == 1:
        return TOP_LEVEL_LAYER
    return LAYERS.get(parts[1], TOP_LEVEL_LAYER)


def imports_of(path: Path) -> list[tuple[str, int]]:
    """Every module this file imports, as (absolute_name, line_number).

    Relative imports are resolved against the file's own package so that
    `from .money import Money` is reported as `fintrack.core.money`.
    """
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    own = module_name(path)
    # The package this file lives in: for a package __init__ that is the module
    # itself, otherwise the module's parent.
    own_package = own if path.name == "__init__.py" else own.rpartition(".")[0]

    found: list[tuple[str, int]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.extend((alias.name, node.lineno) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0:
                if node.module:
                    found.append((node.module, node.lineno))
            else:
                base = own_package.split(".")
                # level 1 = this package, level 2 = its parent, ...
                trimmed = base[: len(base) - (node.level - 1)] if node.level > 1 else base
                target = ".".join([*trimmed, node.module] if node.module else trimmed)
                found.append((target, node.lineno))
    return found


SOURCE_FILES = iter_source_files()


def test_there_are_source_files_to_check() -> None:
    """Guards against the other tests passing vacuously on an empty package."""
    assert SOURCE_FILES, f"no Python files found under {PACKAGE_ROOT}"


@pytest.mark.parametrize("path", SOURCE_FILES, ids=module_name)
def test_dependencies_point_downward(path: Path) -> None:
    """A module never imports from a layer above its own."""
    own = module_name(path)
    own_layer = layer_of(own)
    assert own_layer is not None

    violations = [
        f"  line {line}: imports {imported} (layer {layer_of(imported)})"
        for imported, line in imports_of(path)
        if (lay := layer_of(imported)) is not None and lay > own_layer
    ]
    assert not violations, (
        f"{own} is in layer {own_layer} but imports from above it:\n"
        + "\n".join(violations)
        + "\n\nDependencies point one way only (docs/DESIGN.md section 2). "
        "Move the shared code down a layer, or invert the dependency."
    )


@pytest.mark.parametrize(
    "path",
    [p for p in SOURCE_FILES if layer_of(module_name(p)) == LAYERS["core"]],
    ids=module_name,
)
def test_core_imports_only_the_standard_library(path: Path) -> None:
    """core/ is pure Python: standard library and other core modules, nothing else."""
    offenders = [
        f"  line {line}: {imported}"
        for imported, line in imports_of(path)
        if layer_of(imported) is None and imported.split(".")[0] not in sys.stdlib_module_names
    ]
    assert not offenders, (
        f"{module_name(path)} is in core/ and may only import the standard library:\n"
        + "\n".join(offenders)
        + "\n\ncore/ holds pure logic so it can be tested without a window and "
        "reused by another interface (docs/DESIGN.md section 2)."
    )


@pytest.mark.parametrize("path", SOURCE_FILES, ids=module_name)
def test_nothing_opens_the_network(path: Path) -> None:
    """No module anywhere in the package may import networking machinery.

    The runtime counterpart lives in tests/security/test_no_network.py.
    """
    offenders = []
    for imported, line in imports_of(path):
        root = imported.split(".")[0]
        if root in NETWORK_MODULES or imported.startswith("urllib.request"):
            offenders.append(f"  line {line}: {imported}")
    assert not offenders, (
        f"{module_name(path)} imports networking code:\n"
        + "\n".join(offenders)
        + "\n\nFinTrack never touches the network. This is the whole point of "
        "the project (README.md), not a preference."
    )


def test_layer_names_match_the_directories_on_disk() -> None:
    """If someone adds a top-level package, this test makes them place it in a layer."""
    on_disk = {
        p.name for p in PACKAGE_ROOT.iterdir() if p.is_dir() and not p.name.startswith(("_", "."))
    }
    # `schema`, `banks` and `locale` hold no Python: SQL, bank templates
    # and the Hebrew catalogue. A layer is about what may import what,
    # and a directory with nothing to import is not in that argument.
    unplaced = on_disk - set(LAYERS) - {"schema", "banks", "locale"}
    assert not unplaced, (
        f"these packages are not assigned to a layer: {sorted(unplaced)}. "
        "Add them to LAYERS in this file, in the right position, and update "
        "docs/DESIGN.md section 2."
    )
