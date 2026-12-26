# Contributing

## Getting set up

```bash
python -m venv .venv
.venv/Scripts/activate          # Windows
# source .venv/bin/activate     # Linux / macOS

pip install -e ".[dev]"
python tools/probe_sqlcipher.py   # confirm encryption works on this machine
pytest
```

## The rules

These are not style preferences. Each one exists because breaking it causes a
specific, known problem.

**1. Respect the layers.** `core` → `storage` → `ingest` → `services` → `ui`.
Dependencies point one way. `core` imports only the standard library.
`tests/unit/test_layering.py` enforces this statically and will fail the build.
If you need something from a higher layer, the design is wrong — move the shared
code down, or invert the dependency.

**2. Money is never a float.** Integer agorot, always, through `core.money.Money`.
A float anywhere in a money path is a bug even when the test passes.

**3. Nothing touches the network.** No `requests`, no `urllib.request`, no
sockets. The layering test blocks the imports; `tests/security/test_no_network.py`
blocks it at runtime. This is the product, not a preference.

**4. Dates are parsed with an explicit format, never guessed.** `03/04/2026` is
two different days depending on the locale, and guessing silently corrupts a
year of data.

**5. No real financial data in the repository.** Fixtures are anonymised. Check
before you commit — `.gitignore` blocks `*.fintrack`, `*.db` and `statements/`,
but it cannot catch a statement pasted into a test.

**6. Nothing is deleted silently.** Automatic decisions are recorded, visible
and reversible. If your code removes or merges a user's transaction without a
record, it is wrong.

## Working in packages

Work is organised as numbered packages. Each one names its files, its acceptance
criteria, its required tests and what is explicitly **out of scope**. The plan
itself is a working document kept outside this repository, but its marks are
everywhere in the source: a docstring reading `S44` or `work package S14` names
the package that piece of code belongs to, which is how a reader can tell what
was built together and what a given gap was deliberately left to.

- Build only your own package's files. If you need a change elsewhere, say so
  rather than making it — two packages editing one file is how merge conflicts
  and duplicated logic start.
- Match the contracts in [docs/DESIGN.md](docs/DESIGN.md) §4 exactly. Other
  packages are written against them.
- A package is not finished until its tests pass, `ruff check` is clean and
  `mypy fintrack` is clean.

## Before you push

```bash
ruff check fintrack tests tools
ruff format fintrack tests tools
mypy fintrack
pytest
```
