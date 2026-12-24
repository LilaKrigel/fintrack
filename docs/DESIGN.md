# FinTrack Local — Design

The reference document for how the application is built. [BUILD_PLAN.md](BUILD_PLAN.md) turns this
into ordered work packages; every package refers back here rather than inventing its own structure.

**Contents**
1. [Design goals](#1-design-goals)
2. [Architecture](#2-architecture)
3. [Data model](#3-data-model)
4. [Core contracts](#4-core-contracts)
5. [Threading, performance and failure](#5-threading-performance-and-failure)
6. [Visual design system](#6-visual-design-system)
7. [Charts](#7-charts)
8. [Screens](#8-screens)
9. [Interaction principles](#9-interaction-principles)
10. [Hebrew, RTL and accessibility](#10-hebrew-rtl-and-accessibility)

---

## 1. Design goals

| Goal | What it means concretely |
|---|---|
| **Correct before featured** | A wrong number is worse than a missing feature. Every computed figure is traceable to the transactions behind it, and reconciliation runs on every import. |
| **Nothing happens without consent** | No write to the database without a preview the user confirmed. No automatic decision that cannot be seen and undone. |
| **Never block the window** | Any operation that can exceed 100 ms runs off the UI thread with progress and a working Cancel. |
| **Honest about uncertainty** | Where the app guesses — a category, a transfer, a duplicate — it shows that it guessed and how confident it is. |
| **Quiet by default** | A finance app is read far more than it is edited. Dense, calm, legible; colour used for meaning, not decoration. |
| **Usable in ten minutes** | First run to first useful report without reading documentation. |

---

## 2. Architecture

### Layers

Dependencies point one way only. Nothing below ever imports from above.

```
┌──────────────────────────────────────────────┐
│  ui/         PySide6 windows, Qt models,     │
│              charts, wizards                 │
├──────────────────────────────────────────────┤
│  services/   use cases the UI calls:         │
│              ImportService, BudgetService…   │
├──────────────────────────────────────────────┤
│  ingest/     files → raw rows → Transactions │
├──────────────────────────────────────────────┤
│  storage/    encrypted SQLite, repositories  │
├──────────────────────────────────────────────┤
│  core/       pure Python: money, dates,      │
│              rules, budgets, forecasts       │
└──────────────────────────────────────────────┘
```

**The rules, enforced by tests:**

- `core/` imports only the standard library. No PySide6, no sqlite3, no file I/O, no network, no
  clock reads except through an injected `today` parameter. It is a library of pure functions and
  immutable dataclasses.
- `storage/` is the only place that writes SQL. The UI never sees a cursor.
- `services/` composes core + storage into the operations a screen needs, and is where
  transactions (database ones) begin and end.
- `ui/` holds no business logic. If a calculation appears in a widget, it belongs in `core/`.

A test walks the import graph and fails the build if any of these are violated. This is what keeps
the engine testable without a window and what would make a phone app possible later.

### Directory layout

```
fintrack/
  core/
    money.py          Money (integer agorot), parsing, formatting, exact splitting
    dates.py          explicit date-format parsing, periods, Israeli billing cycles
    models.py         frozen dataclasses for every entity
    identity.py       deduplication hashing and occurrence indexing
    merchants.py      merchant-name normalisation
    rules.py          rule matching engine
    categorize.py     three-layer categoriser + local learning model
    transfers.py      two-leg transfer matching
    refunds.py        refund-to-charge matching
    installments.py   installment plan detection and projection
    recurring.py      recurring-charge and subscription detection
    budget.py         caps, envelopes, rollover, sinking funds, goals
    forecast.py       end-of-month projection, safe-to-spend, calendar items
    alerts.py         threshold, anomaly and silence detection
    reports.py        aggregation over transactions
    loans.py          amortization, multi-track mortgages, CPI linkage
    investments.py    holdings, cost basis, allocation
    networth.py       balance sheet and net-worth history
    simulate.py       what-if projection
    reconcile.py      balance assertions
  storage/
    crypto.py         Argon2id key derivation, backup sealing
    db.py             connection, SQLCipher, open/close/re-key
    schema/           versioned .sql migration files
    migrations.py     migration runner
    repositories.py   one repository per aggregate
    audit.py          audit log and undo journal
    backup.py         encrypted backup and verified restore
    exporter.py       CSV / JSON / XLSX / PDF export
  ingest/
    sniff.py          format and encoding detection
    templates.py      import template model, JSON load/save
    readers/          csv_reader, xlsx, xls, html_xls, pdf
    normalize.py      raw rows → Transaction, sign conventions
    pipeline.py       sniff → read → normalize → dedup → preview → commit
    banks/            built-in templates as JSON
  services/
    import_service.py  budget_service.py  report_service.py
    account_service.py transaction_service.py  alert_service.py
    session.py         unlock, lock, auto-lock timer
  ui/
    theme/            design tokens, generated QSS, light + dark
    shell/            main window, sidebar, navigation, toasts
    models/           QAbstractTableModel subclasses
    views/            one module per screen
    widgets/          reusable controls (money field, date range, chips…)
    charts/           QtCharts wrappers that apply the chart rules
    wizards/          onboarding, import, column mapping
    i18n/             language, layout direction, the translation catalogue
  locale/             he.ts, the Hebrew catalogue, read at startup
  main.py
tests/
  unit/  integration/  ui/  fixtures/
```

---

## 3. Data model

SQLite, encrypted whole-file with SQLCipher. All money columns are `INTEGER` agorot. All dates are
`TEXT` ISO-8601 (`YYYY-MM-DD`). No floats anywhere in the schema — asserted by a test that walks
every column of every table.

### On disk

A database is a **folder** with a `.fintrack` suffix, not a single file:

```
MyFinances.fintrack/
    data.db        the SQLCipher database — encrypted, useless alone
    keyring.json   wrapped keys, salts, KDF cost — no usable secret
```

The envelope encryption in §4 needs somewhere for the wrapped keys, and that somewhere cannot be
inside the encrypted database: you would need the key to read the thing that gives you the key. A
folder was chosen over a sidecar file because the two parts are useless apart — someone copying
`MyFinances.fintrack` must get the keyring with it, and a folder moves as one object where a loose
pair of files does not. Backups bundle the folder into one sealed file, so the multi-file shape
never reaches the user.

`data.db` is an ordinary SQLCipher database: given the raw data key, which Settings can display,
any standard tool opens it. Note that such a tool needs the *key*, not the passphrase.

### Entities

| Table | Purpose | Key columns |
|---|---|---|
| `profile` | Household member | `id, name, color` |
| `account` | Any store of value or debt | `id, profile_id, name, kind, institution, currency, opening_balance, opening_date, is_closed, display_order` |
| `txn` | The central ledger row. Named `txn`, not `transaction`, because that is a reserved word in SQL and would need quoting in every statement forever. | `id, account_id, purchase_date, charge_date, dates_are_same_source, amount, currency, original_amount, original_currency, merchant_raw, merchant_id, category_id, note, status, transfer_id, installment_id, installment_number, billing_cycle_id, refund_of_txn_id, import_id, source_row, identity_hash, occurrence_index, category_source, confidence, created_at` |
| `split` | Part of a transaction in another category | `id, transaction_id, category_id, amount, note` |
| `category` | Tree of categories | `id, parent_id, name, kind, icon, color, display_order` |
| `merchant` | Normalised payee | `id, display_name, normalized_key, default_category_id` |
| `merchant_alias` | Raw strings seen for a merchant | `merchant_id, raw_text` |
| `tag` / `transaction_tag` | Cross-cutting labels | `id, name, color` / `transaction_id, tag_id` |
| `rule` | User categorisation rule | `id, priority, field, match_type, pattern, amount_min, amount_max, account_id, set_category_id, set_merchant_id, enabled` |
| `transfer` | Links two legs | `id, out_txn_id, in_txn_id, confidence, confirmed` |
| `billing_cycle` | A card statement period | `id, account_id, cycle_start, cycle_end, charge_date, total, paid_by_txn_id` |
| `installment_plan` | A payments deal | `id, merchant_id, account_id, original_amount, total_payments, first_charge_date` |
| `budget` | A cap or envelope for a period | `id, period_type, period_start, category_id, amount, rollover` |
| `sinking_fund` | Saving toward an irregular bill | `id, name, target_amount, due_date, cadence_months, category_id` |
| `goal` | Savings goal | `id, name, target_amount, target_date, account_id` |
| `balance_assertion` | "On this date the balance was X" | `id, account_id, as_of, balance, source` |
| `loan` / `loan_track` / `loan_payment` | Mortgages and loans | track: `rate_type, rate, term_months, linked_to_cpi, principal` |
| `holding` / `price` | Investments | `id, account_id, symbol, units, cost_basis` |
| `cpi_index` | Index values for linked tracks | `as_of, value` |
| `import_batch` | One file import, the unit of undo | `id, file_name, file_hash, template_id, imported_at, row_count, committed` |
| `attachment` | Receipt stored encrypted | `id, transaction_id, filename, mime, blob` |
| `audit_log` | Every change, user or automatic | `id, at, action, entity, entity_id, before_json, after_json, source, batch_id, undone` |
| `setting` | Key/value app settings | `key, value` |

### Invariants the schema and code must hold

1. `amount` is signed. **Negative is money leaving the account.** No separate debit/credit columns
   past the ingest layer.
2. Every transaction has both `purchase_date` and `charge_date`, and `dates_are_same_source`
   records whether the file actually carried two. When it carried one, the charge date is
   **derived** from the account's billing day where there is one, and copied where there is not.
   The flag stays true in both cases: it says the source did not distinguish them, so a report
   never claims precision the file did not have. (Refined while building S13.)
3. `sum(split.amount) == transaction.amount` exactly, when splits exist.
4. A transfer's two legs sum to zero and belong to different accounts.
5. `account.opening_balance + Σ transaction.amount` for an account equals the latest
   `balance_assertion`, or a reconciliation warning is raised.
6. `(account_id, identity_hash, occurrence_index)` is unique. This is the deduplication key.
7. Nothing is ever hard-deleted by an automatic process. Deletions are user actions, logged, undoable.

### Indexes

`transaction(account_id, charge_date)`, `transaction(purchase_date)`, `transaction(merchant_id)`,
`transaction(category_id)`, `transaction(import_id)`, unique on
`transaction(account_id, identity_hash, occurrence_index)`. A FTS5 virtual table over
`merchant_raw` and `note` powers search.

---

## 4. Core contracts

The signatures other packages depend on. Agents implementing a package must match these exactly.

```python
# core/money.py
class Money:
    """Immutable. Integer agorot. Never a float, anywhere, ever."""
    agorot: int

    @classmethod
    def parse(cls, text: str, *, decimal_sep: str = ".",
              thousands_sep: str = ",") -> "Money": ...
    @classmethod
    def from_decimal(cls, value: Decimal) -> "Money": ...

    def __add__, __sub__, __neg__, __abs__          # Money
    def __mul__(self, n: int) -> "Money"            # int only, never float
    def __lt__, __le__, __eq__, ...                 # full ordering

    def split(self, weights: Sequence[int]) -> list["Money"]:
        """Exact: the results always sum back to self.
        The rounding remainder goes to the largest weights, deterministically."""
    def split_evenly(self, n: int) -> list["Money"]: ...
    def percent_of(self, other: "Money") -> Decimal: ...
    def format(self, *, currency: str = "ILS", locale: str = "he",
               sign: Literal["auto", "always", "never"] = "auto") -> str: ...
```

```python
# core/dates.py
def parse_date(text: str, fmt: str) -> date:
    """fmt comes from the import template. NEVER guessed."""


def israeli_billing_cycle(purchase: date, charge_day: int) -> tuple[date, date, date]:
    """(cycle_start, cycle_end, charge_date) for a card billing on charge_day."""


class Period:  # month, quarter, year, custom
    def iter_months(self) -> Iterator[date]: ...
    def contains(self, d: date) -> bool: ...
```

```python
# core/identity.py
def identity_hash(
    *, purchase_date: date, amount: Money, merchant_raw: str, account_ref: str
) -> str:
    """Stable SHA-256 over normalised fields."""


def assign_occurrence_indexes(hashes: Sequence[str]) -> list[int]:
    """Within one file, the 1st, 2nd, 3rd identical row get 0, 1, 2.
    This is what distinguishes two real coffees from a re-imported row.
    Takes hashes, not RawRow: core/ cannot import an ingest type."""
```

```python
# core/transfers.py
def find_transfers(txns: Sequence[Transaction], *, window_days: int = 4) -> list[TransferCandidate]:
    """Equal magnitude, opposite sign, different accounts, within window.
    Returns candidates with confidence; never mutates. The user confirms."""
```

```python
# ingest/pipeline.py
def preview(
    path: Path,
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
    """Reads NOTHING into the database. Returns rows classified as
    new / duplicate / needs-review, plus the rows that would not parse.

    The account is not optional: identity hashes are computed against it, and
    its billing day is what turns a card file's single date into two."""


def commit(
    preview: ImportPreview,
    repos: Repositories,
    *,
    source: AuditSource = AuditSource.USER,
) -> ImportBatch:
    """Atomic. Either the whole file lands or none of it does. Writes the
    import record first so every row can carry its import_id, which is what
    makes undo one delete rather than a search."""


def undo(batch_id: int, repos: Repositories) -> int:
    """Through the journal, so an import undone is recorded as undone."""
```

```python
# ingest/dedup.py
class ExistingIndex(Protocol):
    def contains(self, account_id: int, identity_hash: str, occurrence_index: int) -> bool: ...
    def occurrences(self, account_id: int, identity_hash: str) -> int: ...
    def resemblances(self, account_id: int, day: date, amount: Money) -> Sequence[StoredRow]: ...
    def window(self, account_id: int, start: date, end: date) -> ExistingIndex:
        """A declaration that every question after this is about that account
        and that range, so a database-backed index can answer from one query
        instead of one per row. Everything that could match an incoming file
        is inside the window: the identity hash contains the purchase date,
        and so does resemblance. Measured at 10.2 s against 0.16 s on a
        5,000-row file (work package S15)."""
```

Every service method that can run long takes an optional
`progress: Callable[[int, int, str], None]` and a `cancel: threading.Event`.

---

## 5. Threading, performance and failure

**Threading.** `core/` is synchronous and pure. The UI wraps long calls in a `QRunnable` on a
`QThreadPool`, reports progress through signals, and honours a cancel event. The database is
opened with one connection per thread; writes are serialised through the service layer. Qt widgets
are touched only on the UI thread — a worker emits a signal, the UI thread updates.

**Performance targets.** These are acceptance criteria, not aspirations.

| Operation | Target |
|---|---|
| Unlock (Argon2id + open) | ≤ 2 s |
| Import preview, 5,000-row file | ≤ 3 s |
| Transaction table scroll, 100,000 rows | 60 fps, no lag on sort or filter |
| Filter or search over 100,000 rows | ≤ 200 ms |
| Month report | ≤ 300 ms |
| Switching screens | ≤ 100 ms |

The table is a `QAbstractTableModel` reading pages from SQL on demand. Never load 100,000 rows
into widgets; never hold the whole ledger in Python objects for display.

**Failure handling.** Three kinds, treated differently:

- *Expected and recoverable* — an unreadable file, a wrong passphrase, a bad mapping. Shown inline,
  in plain language, with the fix offered. Never a traceback.
- *Data problems* — reconciliation gaps, unparseable rows. Surfaced as alerts that persist, because
  silently continuing is how ledgers go wrong.
- *Bugs* — anything unexpected. Caught at the service boundary, logged to a local file with no
  financial values in it, shown as "something went wrong, nothing was saved", with the database
  transaction rolled back.

---

## 6. Visual design system

The aesthetic is a professional financial tool: dense, calm, legible, no decoration that does not
carry information. Closer to a well-made spreadsheet than to a consumer budgeting app.

### Tokens

Defined once in `ui/theme/tokens.py` and compiled into QSS. No hard-coded colour or pixel value
anywhere else in the UI.

**Spacing** — 4, 8, 12, 16, 24, 32, 48. Nothing in between.
**Radius** — 6 controls, 10 cards, 999 chips.
**Border** — 1 px hairline.
**Elevation** — flat by default; a single soft shadow for dialogs and popovers only.

**Type** — system sans (`Segoe UI` on Windows, with a Hebrew-capable fallback). One family, no
display face.

| Role | Size / weight | Use |
|---|---|---|
| Display | 28 / 600 | The one hero number on a screen |
| H1 | 20 / 600 | Screen title |
| H2 | 16 / 600 | Section heading |
| Body | 14 / 400 | Everything |
| Label | 13 / 500 | Field labels, table headers |
| Caption | 12 / 400 | Secondary and helper text |

**Figures.** Amounts in tables, axis ticks and any column that must align vertically use
`tabular-nums`. Standalone hero numbers use default proportional figures.

### Surfaces and ink

| Role | Light | Dark |
|---|---|---|
| Page plane | `#f9f9f9` | `#0b0b0b` |
| Surface (cards, table, chart) | `#ffffff` | `#191919` |
| Primary ink | `#191919` | `#efefef` |
| Secondary ink | `#666666` | `#9c9c9c` |
| Hairline / border | `#e7e7e7` | `#303030` |
| Baseline / axis | `#c2c2c2` | `#474747` |
| Accent (selection, focus, primary action) | `#257de0` | `#338ced` |

Dark mode is a **selected** set of values, not a programmatic inversion.

### Status colours — reserved, never used as series colours

| Role | Hex | Used for |
|---|---|---|
| good | `#0aac23` | Under budget, reconciled, on track |
| warning | `#fbb315` | 80 % of budget, approaching a limit |
| serious | `#f18a59` | Over budget, forecast negative |
| critical | `#dc3c3d` | Reconciliation failure, overdraft, failed import |

**Money signs never rely on colour.** Income shows `+₪4,200` with an upward glyph; spending shows
`−₪312.50` with a downward glyph. Colour is a third, redundant channel. On the light surface
`warning` and `serious` sit below 3:1 contrast by design, so they always ship with an icon **and** a
text label — never colour alone. This matters more here than in most apps: a user who cannot
distinguish the red from the green must still read their finances correctly.

### Components

A fixed set, built once in `ui/widgets/` and reused.

- **MoneyLabel** — sign, currency, tabular figures, status colour, optional "as of" tooltip.
- **MoneyField** — input that accepts `1,234.50`, `1234.5`, `₪1,234.50`, and Hebrew digits; never
  stores a float.
- **DateRangePicker** — preset rows (this month, last month, last 3/6/12 months, this year, custom)
  with a 16 px check on the selection, custom range behind a hairline in the footer.
- **CategoryChip / TagChip** — rounded, dot + label, removable.
- **ConfidenceBadge** — how an automatic decision was made (`rule` / `learned` / `guess`) with its
  confidence, click to see why and to override.
- **ProgressMeter** — budget progress; a filled bar with a target tick, labelled with both the
  amount and the percentage, never colour alone.
- **StatTile** — label, hero number, delta against the comparison period with an arrow glyph.
- **Toast** — transient confirmation with an **Undo** button; eight seconds, pauses on hover.
- **EmptyState** — icon, one sentence explaining what goes here, and the button that starts it.
- **DataTable** — virtualized, sortable, multi-select, keyboard-navigable, with a column chooser.

### Layout

```
┌────────────┬──────────────────────────────────────────┬──────────────┐
│            │  Screen title            [actions]       │              │
│  Sidebar   ├──────────────────────────────────────────┤  Detail pane │
│  220 px    │  Filter bar (one row)                    │  360 px      │
│  collapses ├──────────────────────────────────────────┤  contextual, │
│  to 64 px  │                                          │  closable    │
│            │  Content                                 │              │
│  ·Overview │                                          │              │
│  ·Transact │                                          │              │
│  ·Budget   │                                          │              │
│  ·Calendar │                                          │              │
│  ·Reports  │                                          │              │
│  ·Accounts │                                          │              │
│  ·Net worth│                                          │              │
│  ·Alerts   ├──────────────────────────────────────────┤              │
│  ·Settings │  Status bar: account · last import · 🔒  │              │
└────────────┴──────────────────────────────────────────┴──────────────┘
```

Minimum window 1100 × 700; **opens at 1440 × 900**, clamped to the screen, when nothing has been
remembered. The opening size is not the minimum, and must not be: the minimum is also the width at
which the sidebar collapses, so a window that opened there showed every new user the fallback state
and never the designed one.

Below 1300 px wide the detail pane becomes an overlay; below 1100 the sidebar collapses to icons.

The nine navigation marks are **drawn** (`ui/theme/icons.py`), not typed. A single Unicode shape per
screen is what this started as, and on Windows it produced seven faint outlines from the text font
and two full-colour emoji substituted from another family — font fallback is the system's decision
and cannot be overruled from inside the application. Each icon is painted on a 24-unit grid in the
palette's ink, and again in the accent for the screen you are on.

---

## 7. Charts

Charts are built with QtCharts through wrappers in `ui/charts/` that apply these rules, so no
screen can draw a non-conforming chart.

**Palette.** The categorical series palette is the validated default instance, used unchanged
against the same surfaces it was validated on (`#ffffff` light, `#191919` dark):

| Slot | Hue | Light | Dark |
|---|---|---|---|
| 1 | blue | `#257de0` | `#338ced` |
| 2 | orange | `#f47230` | `#e76624` |
| 3 | aqua | `#00b894` | `#00a888` |
| 4 | yellow | `#f2a600` | `#d28e05` |
| 5 | magenta | `#ee7fac` | `#e24d8b` |
| 6 | green | `#008a17` | `#0aac23` |
| 7 | violet | `#6a4ce2` | `#9887ef` |
| 8 | red | `#ec4647` | `#eb6263` |

Sequential encoding (heatmaps, a calendar intensity view) uses the single blue ramp, light → dark.
Diverging (over/under budget, year-on-year change) uses blue ↔ red with a neutral grey midpoint —
never a hue at the midpoint, never a rainbow.

**Rules that are not negotiable:**

- Slots are assigned **in fixed order and never cycled**. A ninth category folds into "Other" or
  the chart becomes small multiples. Colour follows the category, so changing a filter never
  repaints the survivors.
- **One y-axis. Never two.** Income and net worth are different scales, so they are different
  charts — not two axes on one.
- Scatter and bubble forms, where any two series can sit adjacent, are **capped at three series**
  (slots 1–3). Beyond three the palette cannot clear the all-pairs separation floor, so those forms
  facet instead.
- A legend is present for two or more series; four or fewer are also labelled directly. One series
  needs no legend — the title names it.
- Grid and axes recede: hairline grid, secondary ink for ticks and titles, no chart borders.
- Marks: 2 px lines, ≥ 8 px markers, 4 px rounded bar ends anchored to the baseline, a 2 px surface
  gap between stacked segments and adjacent bars.
- Text never wears a series colour. Values and labels stay in the text inks; the coloured mark
  beside them carries identity.
- Every chart has a **table view** toggle. This is the accessibility fallback and also how a user
  checks a number they do not believe.
- Hover is standard: crosshair plus tooltip on line and area, per-mark tooltip on bar and dot.

**Chart per question:**

| Question | Form |
|---|---|
| How much, by category, this month | Horizontal bar, sorted by value |
| Income vs spending over months | Grouped bars, or two lines |
| Net worth over time | Area chart, single series |
| Where the money went | Flow diagram (income → categories → savings) |
| Spending in one category over time | Single line with a trend indication |
| Budget progress | Not a chart — a ProgressMeter per category |
| Safe to spend | Not a chart — a StatTile hero number |
| Assets vs liabilities | Stacked bar, two stacks |

The last two matter: the most important numbers in this app are single figures, and a figure read
in one glance beats a chart read in five seconds.

---

## 8. Screens

### Unlock

Centred card on an otherwise empty plane. Database path (remembered), passphrase field, **Unlock**.
Secondary links: *Open a different file*, *Create a new database*, *Restore from backup*. A wrong
passphrase shows one plain sentence and never says whether the file exists or how many attempts
remain. Argon2id runs off the UI thread with a progress indicator, because one second of frozen
window looks broken.

### Overview (Dashboard)

The screen that answers "am I alright?" in under five seconds.

```
┌─────────────────────────────────────────────────────────────┐
│  Safe to spend        End of month        Spent this month   │
│  ₪2,340               ₪1,180              ₪8,420 / ₪9,000   │
│  until 1 Jan          projected           ▓▓▓▓▓▓▓▓░░  94%   │
├─────────────────────────────────────────────────────────────┤
│  Needs your attention                              (3)      │
│  ⚠ Netflix went up ₪10/month                      [Review]  │
│  ⚠ Leumi import: balance off by ₪240              [Review]  │
│  ⚠ Groceries at 94% with 11 days left             [Review]  │
├──────────────────────────────┬──────────────────────────────┤
│  This month by category      │  Coming up                   │
│  [horizontal bars]           │  10 Dec  Isracard   ₪3,240   │
│                              │  15 Dec  Mortgage   ₪5,800   │
├──────────────────────────────┴──────────────────────────────┤
│  Net worth  [area chart, 12 months]              ₪412,300   │
└─────────────────────────────────────────────────────────────┘
```

The alert list is first because it is the only part that needs action. Everything on this screen
is clickable through to the transactions behind it.

### Transactions

The screen where most time is spent, so it is built for speed.

- A filter bar in one row: date range, account, category, amount range, search box, saved views.
- A virtualized table: purchase date, charge date, merchant, category, tags, amount, account.
  Amounts right-aligned with tabular figures. The category cell is an inline editable chip.
- Multi-select with bulk actions: categorise, tag, split, mark as transfer, delete.
- A right-hand detail pane for the selected transaction: both dates, the raw text from the file,
  the import it came from, the rule or model that chose its category and why, splits, tags, notes,
  attachments.
- Keyboard throughout: `↑↓` move, `c` categorise, `t` tag, `s` split, `/` search, `Enter` detail.

### Import

A three-step wizard that writes nothing until the last step.

1. **Choose files** — drag and drop or browse; a folder is accepted. Each file shows its detected
   format, encoding and matched template, with an override.
2. **Map columns** — skipped when a template matched. Otherwise a preview of the raw file beside
   dropdowns for date, amount, merchant, card, with the date format chosen explicitly and never
   guessed. Live preview of three parsed rows. Save as a reusable template.
3. **Review** — the preview table with every row badged *new*, *duplicate*, *needs review* or
   *could not read*, plus a reconciliation banner: `Closing balance ₪12,340 · computed ₪12,340 ✓`
   or the gap in red. **Import N transactions** commits atomically; Cancel leaves nothing behind.

Afterwards a toast: `412 transactions imported · 18 duplicates skipped` with **Undo**.

### Budget

One row per category: name, spent, budgeted, a ProgressMeter with a target tick, and the rollover
amount carried in. Envelope mode adds a header strip showing income to assign and what is still
unassigned, with the classic "assign every shekel" affordance. Sinking funds and goals sit in their
own section with required monthly contribution and whether you are ahead or behind.

### Calendar

A month grid. Each day shows what is due and what arrives, with the running projected balance under
the date. Days that would go negative are marked with the `critical` colour **and** an icon. A
sidebar lists the month's recurring items.

### Reports

A filter sidebar (period, accounts, categories, tags, profiles, purchase-date vs charge-date) and a
chart canvas. Report types: by category, income vs spending, trend for one category, year on year,
cash flow diagram, savings rate. Every report has a table toggle and exports to CSV, XLSX or PDF.

### Accounts

Cards for each account grouped by kind, each showing current balance, last import date, and a
reconciliation state. **Reconcile** opens a panel to enter a statement closing balance and date;
the app shows the gap and lists candidate causes.

### Net worth

Area chart of net worth over time, with a balance sheet beneath: assets and liabilities as line
items, each drillable. A toggle shows the change over the selected period.

### Alerts

Grouped by kind. Each alert states what, how much, and offers the action that resolves it. Alerts
can be dismissed or snoozed, and dismissals are remembered.

### Settings

Sections: Security (change passphrase, auto-lock timeout, backups), Data (export, import from
another app, templates), Categories and rules, Household profiles, Appearance (theme, language,
font size), About.

### Onboarding

First run only, four steps: set a passphrase (with an honest warning that it cannot be recovered) →
add accounts with opening balances → import a first statement → see a first report. It ends on the
Overview screen with real data.

---

## 9. Interaction principles

1. **Preview before write.** Anything that changes many rows shows what will change first.
2. **Undo, not confirm.** Prefer an action that happens immediately with an Undo toast over a modal
   asking "are you sure?". Reserve modals for the genuinely irreversible: deleting an account,
   changing the passphrase.
3. **Automatic decisions are visible.** Every auto-categorised, auto-matched or auto-skipped row
   carries a badge saying so, and one click shows why and overrides it.
4. **Correcting once offers to correct always.** "Also apply to the 23 other Super-Pharm
   transactions?" — proposed, never assumed.
5. **Progress with cancel.** Any operation over a second shows what it is doing and can be stopped.
6. **Empty states teach.** No blank screens: each says what belongs there and offers the button.
7. **Errors in plain language.** "This file has no column that looks like a date — choose one" beats
   any traceback.
8. **The keyboard is first-class.** Every frequent action has a shortcut, and focus order is sane.

---

## 10. Hebrew, RTL and accessibility

**RTL is a layout mode, not a translation.** With Hebrew selected the whole interface mirrors:
sidebar on the right, table column order reversed, progress fills right-to-left, chart category
axes flipped. Qt handles most of this through `setLayoutDirection`, but every custom-painted widget
must be checked individually.

**Mixed direction is the hard part.** A Hebrew merchant name next to a Latin-script amount next to
a `#tag` is three directions in one line. Amounts and dates are always wrapped in explicit
directional isolates so they do not reorder. This is tested with real statement data, because it
looks fine until it does not.

**Numbers stay Latin.** `₪1,234.50`, not Hebrew numerals. The currency symbol sits on the correct
side for the locale.

**Accessibility:**

- Every control has an accessible name and role; the table exposes row and column headers.
- Focus is always visible, with a 2 px accent ring that meets contrast on both surfaces.
- Nothing is conveyed by colour alone — the rule is enforced in review, and money signs, status
  icons and chart direct labels exist specifically for this.
- Font size is adjustable in Settings and propagates through the type scale rather than scaling
  one widget.
- Full keyboard operation, no mouse-only path to any feature.
- Charts have a table view, which doubles as the screen-reader path.
