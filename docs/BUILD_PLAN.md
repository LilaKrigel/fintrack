# FinTrack Local — Build Plan

Fifty-six work packages, each small enough to hand to one agent and self-contained enough that the
agent needs only this entry plus [DESIGN.md](DESIGN.md).

**How to read a package**

| Field | Meaning |
|---|---|
| **Depends** | Must be merged first. Packages with no shared dependency can run in parallel. |
| **Files** | What this package creates. An agent touches nothing outside its own files, except to add a line to a registry. |
| **Build** | The work. |
| **Done when** | Acceptance criteria. Objective, checkable, no "looks good". |
| **Tests** | Required before the package is finished. Not optional. |
| **Out of scope** | Explicitly someone else's job — this prevents two agents writing the same thing. |

**Standing rules for every package**

1. Follow the layering in DESIGN.md §2. `core/` imports only the standard library.
2. Full type hints. `ruff` and `mypy --strict` clean.
3. No floats for money anywhere, ever.
4. No network calls. No `requests`, no `urllib`, nothing.
5. Public functions get a docstring saying what, not how.
6. Tests live beside the package, run in under 10 seconds for unit packages.
7. Do not modify files owned by another package. If you need a change there, say so in your report.
8. No real financial data in the repository, in tests, or in fixtures.

---

## Phase 0 — Foundation

### S01 — Project skeleton and tooling
> **Done.** `pyproject.toml`, `CONTRIBUTING.md`, `.github/workflows/ci.yml`,
> `tests/unit/test_layering.py`. The note was written late: this package was
> built first and its Done note was the one nobody went back for, which is
> the ordinary way a plan and a repository drift apart.
>
> **The layering test is the piece that mattered.** It walks the import graph
> of every module and fails if `core/` imports anything outside the standard
> library, or if any layer imports from a layer above it. Fifty packages
> later it has never been switched off, and it caught the one thing a review
> would not: a `ui` import creeping into `services` is invisible in a diff
> and obvious to a graph.
>
> It also guards two rules that are not about layers at all - no module
> anywhere may import networking machinery, and every top-level package must
> be placed in a layer, so adding one is a decision somebody makes rather
> than a directory that appears. S53 was made to place `locale/` by it.
>
> CI runs `ruff check`, `ruff format --check` and `mypy fintrack` on Linux,
> then the suite on Windows and Linux. The type gate is `fintrack` only - the
> test tree is linted and formatted but not typechecked. CONTRIBUTING.md
> names the four commands to run before pushing, so the boundary is visible,
> though it does not say why; the reason is that test code leans on fixtures
> and monkeypatching that cost more to annotate than the errors are worth.

**Depends:** —
**Files:** `pyproject.toml`, `fintrack/__init__.py` and empty package dirs, `tests/` tree, `.github/workflows/ci.yml`, `CONTRIBUTING.md`
**Build:** Package layout exactly as DESIGN.md §2. Dependencies pinned. `ruff`, `mypy`, `pytest`, `pytest-cov` configured. CI runs lint, types and tests on Windows and Linux.
**Done when:** `pip install -e ".[dev]"` then `pytest` runs green on an empty suite; `ruff check` and `mypy fintrack` pass; CI is green.
**Tests:** `test_layering.py` — walks the import graph of every module and fails if `core/` imports anything outside the standard library, or if any layer imports from a layer above it. This test guards the architecture for the whole project.
**Out of scope:** Any application logic.

### S02 — Money
> **Done.** `core/money.py`, 81 tests. Integer agorot, parsing that handles the
> conventions statement files actually use (both negative forms, currency words, European
> separators) and strips the invisible bidi marks Hebrew exports carry. `split()` is exact,
> property-tested over thousands of cases including negatives.

**Depends:** S01
**Files:** `core/money.py`, `tests/unit/test_money.py`
**Build:** The `Money` class to the contract in DESIGN.md §4. Integer agorot. Parsing that accepts `1,234.50`, `1234.5`, `₪1,234.50`, `-1,234.50`, `(1,234.50)` for negative, and Hebrew-locale separators. `split(weights)` distributes the rounding remainder deterministically to the largest weights so results always sum back exactly.
**Done when:** `Money.parse` handles every format in the test matrix; `split` is exact for 10,000 random cases; multiplying by a float raises `TypeError`.
**Tests:** Round-trip parse/format; exact-sum property test on `split` with `hypothesis`; the classic `0.1 + 0.2` case; negative zero; very large amounts; malformed input raising a clear error.
**Out of scope:** Currency conversion, display localisation beyond sign and separator.

### S03 — Dates and periods
> **Done.** `core/dates.py`, 52 tests. `parse_date` has no default format, so guessing is
> impossible by construction. The billing-cycle model is verified by walking every day of a year
> and asserting each belongs to exactly one cycle — a gap would lose a transaction and an overlap
> would count it twice. **Assumption to verify against a real statement:** the cycle closes on the
> charge day, with a per-account `cutoff_days` for issuers that close earlier.

**Depends:** S01
**Files:** `core/dates.py`, `tests/unit/test_dates.py`
**Build:** `parse_date(text, fmt)` with the format always supplied, never inferred. `Period` for month, quarter, year and custom, with iteration and containment. `israeli_billing_cycle(purchase, charge_day)` returning the cycle a purchase falls into and its charge date, handling month-end and the 2nd/10th/15th conventions.
**Done when:** `03/04/2026` parses to 3 April under `%d/%m/%Y` and 4 March under `%m/%d/%Y`, and parsing without a format is impossible by API design.
**Tests:** Both date-format interpretations; leap years; a purchase on the charge day itself; a purchase on the 31st when the cycle ends on the 30th; year boundaries.
**Out of scope:** Anything requiring the real clock — `today` is always a parameter.

### S04 — Domain models
> **Done.** `core/models.py`, 56 tests. Frozen dataclasses that refuse to be built wrong:
> splits must sum to their parent, transfer legs must cancel across two different accounts, and
> every money field rejects a bare number with an error saying why.

**Depends:** S02, S03
**Files:** `core/models.py`, `tests/unit/test_models.py`
**Build:** Frozen dataclasses for every entity in DESIGN.md §3: `Account`, `Transaction`, `Split`, `Category`, `Merchant`, `Tag`, `Rule`, `Transfer`, `BillingCycle`, `InstallmentPlan`, `Budget`, `BalanceAssertion`, `ImportBatch`, and the enums for account kind, category kind and transaction status. Validation in `__post_init__`: splits sum to the parent, a transfer's legs sum to zero, amounts are `Money`.
**Done when:** Constructing an invalid object raises immediately with a message naming the field.
**Tests:** Each invariant, positive and negative. Immutability.
**Out of scope:** Persistence, any database concern.

---

## Phase 1 — Storage

### S05 — Encryption and key handling
> **Done.** `fintrack/storage/crypto.py`, 56 tests. Built as **envelope encryption** rather than
> deriving the SQLCipher key straight from the passphrase: a random data key is wrapped separately
> by a passphrase-derived key (Argon2id) and by a recovery key (HKDF — 160 random bits need no
> stretching, and a slow recovery path protects nothing). That is what makes an instant passphrase
> change, a recovery key, and backups that survive a passphrase change all possible at once.
> Measured here: calibration picks `time_cost=17` at 256 MiB for 0.97 s; unlocking by recovery key
> takes 0.0001 s against 0.84 s by passphrase. **Carried into S06:** a `Keyring` serialises to ~440
> bytes of JSON holding no usable secret, and S06 must decide where it lives. A sidecar file beside
> the database is the obvious choice, but it means the database is two files that must be backed up
> together — record whichever way you go, and make the backup format bundle both.

**Depends:** S01
**Files:** `storage/crypto.py`, `tests/unit/test_crypto.py`
**Build:** Argon2id derivation from passphrase + per-database salt, tuned to roughly one second on a typical laptop with the parameters stored in the file header so they can be raised later. AES-GCM sealing for backups and encrypted exports. A `recovery key` path that seals the data key independently of the passphrase.
**Done when:** Deriving twice from the same passphrase and salt gives the same key; different salts give different keys; tampering with a sealed blob fails to open rather than returning garbage.
**Tests:** Round-trip seal/open; wrong passphrase fails; truncated and bit-flipped blobs fail; derivation timing is within the intended band.
**Out of scope:** The database itself.

### S06 — Encrypted database and migrations
> **Done.** `storage/db.py`, `storage/migrations.py`, `storage/schema/001_initial.sql`, 35 tests.
> **The keyring question S05 raised is answered: a database is a folder** (`Name.fintrack/`
> holding `data.db` and `keyring.json`), not a single file — see DESIGN.md §3 for why. Two things
> worth knowing if you touch this code: `executescript` commits any open transaction before it
> runs, so `BEGIN`/`COMMIT` must go *inside* the migration script or a failed migration leaves half
> a schema behind (there is a test for exactly that); and the ledger table is `txn`, because
> `transaction` is a reserved word. The plaintext-leak test was checked against a plain-SQLite
> control to confirm it can actually detect a leak.

> **Spike completed — SQLCipher verified on Windows.** `sqlcipher3-wheels` 0.5.7 installs a
> prebuilt `cp314-win_amd64` wheel (SQLCipher 4.12.0 community), no build toolchain needed. All 13
> checks in [`tools/probe_sqlcipher.py`](../tools/probe_sqlcipher.py) pass: encryption, wrong-key
> and no-key rejection, no plaintext canary in the raw file, and re-key preserving data while
> invalidating the old key. **The fallback design is not needed.** Two findings this package must
> act on: (a) Argon2id must be *calibrated on the user's machine at database creation* and the
> parameters stored in the file header — a fixed cost is wrong, since this machine needed
> `time_cost=24` at 256 MiB for 1.19 s while `time_cost=3` took only 0.20 s; (b) SQLCipher writes
> `hmac check failed` to **stderr** on a wrong key, which must be suppressed so users never see it.

**Depends:** S05
**Files:** `storage/db.py`, `storage/schema/001_initial.sql`, `storage/migrations.py`, `tests/unit/test_db.py`
**Build:** Open, create, close and re-key a SQLCipher database via `sqlcipher3-wheels`. A versioned migration runner. The full schema from DESIGN.md §3 including indexes and the FTS5 table. **Write a capability probe** that detects at import time whether SQLCipher is available and raises a clear, actionable error if not.
**Done when:** A database is created, closed and reopened with the right passphrase; a wrong passphrase fails cleanly; `PRAGMA user_version` tracks migrations; re-keying preserves all data.
**Tests:** Round-trip open/close; wrong passphrase; migration from empty to current; **the raw file bytes contain no recognisable merchant name in plaintext**, asserted by searching the file after writing known values.
**Out of scope:** Repositories. Also note the fallback option in README "Known hard parts" — if SQLCipher proves unworkable on Windows, stop and report rather than silently implementing the weaker fallback.

### S07 — Repositories
> **Done.** `storage/repositories.py`, 44 tests. Two things found by building it:
> `slots=True` dataclasses have no `__dict__`, so copies go through `dataclasses.replace`; and the
> 100,000-row page target was **missed at 92 ms** until an unnecessary `LEFT JOIN` was dropped and
> migration 002 added an index on `charge_date` alone (001 only had `(account_id, charge_date)`,
> which does not serve the default all-accounts view). Now 10.8 ms. `page()` deliberately does not
> load splits or tags — that would be a query per row.

**Depends:** S04, S06
**Files:** `storage/repositories.py`, `tests/unit/test_repositories.py`
**Build:** One repository per aggregate — accounts, transactions, categories, merchants, tags, rules, budgets, imports. CRUD plus the queries the UI needs: paged transaction fetch with filters and sort, aggregate sums by category and period, full-text search. All returning domain models, never rows. Parameterised SQL only.
**Done when:** Every model round-trips to the database and back unchanged; paged fetch of 100,000 rows returns a page in under 50 ms.
**Tests:** Round-trip per entity; filter and sort combinations; pagination boundaries; a seeded 100,000-row performance test.
**Out of scope:** Business logic — repositories store and fetch, nothing more.

### S08 — Audit log and undo
> **Done** (as the dependency S15 could not be built without). `storage/audit.py`,
> migration `003_audit_undo.sql`, 26 tests. The journal stores the whole row as it was and as
> it became, not a diff: replaying a diff needs the row to still be as the diff assumed, and
> writing back a remembered row does not. A statement balance is not worth being clever about.
>
> **Three rules the tests enforce.** A change is undone *once* — undoing a delete re-inserts
> the row, and doing that twice would add a second copy, so migration 003 adds an `undone`
> column and a marked entry is refused. The journal is not itself undoable, and an undo writes
> no new entry; the mark is the record. And undoing an import deletes the rows it brought in:
> `txn.import_id` is `ON DELETE SET NULL`, which is right for the schema — an old batch record
> deleted years later must not take someone's ledger with it — and exactly wrong for undo,
> which means "take those rows back out". Undo therefore deletes dependents explicitly.
>
> **A table name cannot be a bound parameter**, so the two places that interpolate one check
> it against a plain-identifier pattern *and* against `sqlite_master` first. There is a test
> that `txn; DROP TABLE txn` is refused.

**Depends:** S07
**Files:** `storage/audit.py`, `tests/unit/test_audit.py`
**Build:** Every write records action, entity, before and after state, and whether the source was the user or an automatic process. An undo journal that can reverse a single change or a whole batch (an import, a bulk re-categorisation).
**Done when:** Undoing a batch restores the database to a state identical to before it, verified field by field.
**Tests:** Undo of single edit, bulk edit and whole import; undo after unrelated intervening changes; the audit log itself is never undoable.
**Out of scope:** The UI for undo.

---

## Phase 2 — Getting data in

### S09 — Format and encoding detection
> **Done.** `ingest/sniff.py`, 32 tests. Format is decided by magic bytes and content, never
> by extension, so the HTML-table-saved-as-`.xls` that Israeli banks serve is read correctly
> and the disagreement is reported rather than hidden. Encoding is decided in a deliberate
> order: a byte-order mark, then a *strict* UTF-8 decode, and only then a statistical
> detector. The middle step is what makes Windows-1255 reliable rather than a guess —
> single-byte Hebrew is invalid UTF-8, so it cannot pass as UTF-8 by accident. Tested with
> the same Hebrew sentence encoded both ways, decoded back, and required to match.
>
> One honest limitation pinned by a test: UTF-16 **without** a byte-order mark is reported
> as unreadable. Its null bytes are valid UTF-8, so a naive decode "succeeds" and yields
> text with a null between every character. Refusing is right; importing that is not.

**Depends:** S01
**Files:** `ingest/sniff.py`, `tests/unit/test_sniff.py`
**Build:** Identify CSV, XLSX, true XLS, HTML-masquerading-as-XLS, and PDF **by content, not extension**. Detect text encoding with `charset-normalizer`, specifically distinguishing Windows-1255 from UTF-8 on Hebrew text.
**Done when:** A file named `.xls` containing HTML is correctly reported as HTML; Hebrew Windows-1255 is detected correctly on files as short as 20 lines.
**Tests:** One fixture per format including the misnamed HTML case; both Hebrew encodings; a UTF-8 BOM; an empty file; a binary file that is none of these.
**Out of scope:** Reading the content.

### S10 — Import templates
> **Done.** `ingest/templates.py`, 55 tests. Columns are referenced by position, with header
> text used only for *recognising* a file — a statement whose header row is merged, split or
> absent still has columns in an order. Matching needs two things before it answers: the
> winner must fit (60% of its header signature present) **and** beat the runner-up by a clear
> margin. Tested against twelve candidates, and against two deliberately near-identical ones,
> where it correctly returns nothing. That second test is the point: a bank's current-account
> and savings exports share their header, and picking one would be a coin flip presented as
> a decision.

**Depends:** S03, S09
**Files:** `ingest/templates.py`, `tests/unit/test_templates.py`
**Build:** The `Template` model — column mapping, date format, decimal and thousands separators, sign convention (signed column, or separate debit and credit columns, or a type column), encoding, header row offset, rows to skip, and a content fingerprint for auto-matching. JSON load and save. A registry that picks the best-matching template for a file.
**Done when:** A template round-trips through JSON; matching picks the right template among twelve candidates and returns nothing rather than a wrong guess when unsure.
**Tests:** Round-trip; matching with near-identical candidates; explicit no-match.
**Out of scope:** The built-in bank templates (S16) and the mapping UI (S43).

### S11 — Tabular readers
> **Done.** `ingest/readers/{csv_reader,xlsx,xls,html_xls}.py`, `ingest/readers/base.py`,
> 36 tests. The acceptance criterion is one test and the rest support it: the same ledger
> written as CSV, as a workbook and as an HTML table reads back as identical rows, which is
> what lets the normalisation tests cover formats they never open.
>
> **The HTML reader does not use pandas**, which the plan called for. `pandas.read_html`
> infers types: it returns `42.9` for a cell the file wrote as `42.90`, `NaN` for an empty
> one, and a date for anything that looks like one — and the whole design rests on the reader
> passing the file's own text through untouched so the template decides what it means. lxml
> directly, and the innermost table wins, because these files wrap the data in layout tables.
>
> **A typed date cell is rendered in the template's own format**, not ISO. There is no
> ambiguity in a real date cell — no question of which number is the day — so rendering it the
> way that column's parser already expects means the file's text and the spreadsheet's typed
> value take exactly the same path afterwards. ISO would have meant normalisation accepting
> two formats per column and choosing, which is the guessing this project does not do.
>
> **One honest gap.** Genuine legacy `.xls` has a reader but no fixture: `xlrd` reads that
> format and nothing in these dependencies writes it, so there is no way to build one here.
> The conversion this project owns is tested against a stand-in workbook — including the
> 1900-versus-1904 date epoch, where reading the wrong flag silently shifts every date by four
> years — and `xlrd` itself is not. Closing it needs either `xlwt` as a dev dependency or one
> real `.xls` export dropped into the fixtures.

**Depends:** S09, S10
**Files:** `ingest/readers/{csv,xlsx,xls,html_xls}.py`, `ingest/readers/base.py`, `tests/unit/test_readers.py`
**Build:** Each reader turns a file plus a template into `list[RawRow]` — ordered cells as strings, with the source row number preserved. Handle junk header rows, merged cells, trailing totals, and blank separator rows. `html_xls` uses `lxml` via `pandas.read_html`.
**Done when:** All four readers return identical `RawRow` output for the same logical data expressed in all four formats.
**Tests:** One fixture per reader; junk rows; a totals row that must be excluded; a file with the header on row 7.
**Out of scope:** Interpreting the cells (S13).

### S12 — PDF reader
> **Done.** `ingest/readers/pdf.py`, `tests/unit/test_pdf_reader.py`,
> `tests/fixtures/statements/build_pdf_fixtures.py` and five committed PDFs, 37 tests.
> Both acceptance criteria hold: the digital fixture and its CSV twin produce identical
> rows, cell for cell, and a scan is refused by a named error that says to download the
> CSV instead.
>
> **A PDF has no table in it.** It has glyphs with coordinates, and the table is something
> an eye assembles. So rows are lines of text, and columns are either the ruling lines the
> file draws or the vertical strips of white space no row crosses — measured across the
> whole document, which is what lets page two keep the columns of the page that had the
> header. Both paths are load-bearing: removing either one fails a test.
>
> **`pdfplumber.extract_table` is not used**, though the plan named it. On the two-page
> fixture it returns six columns on the page with a header and five on the page without,
> because its text strategy measures each page alone, and it splits a merchant whose name
> contains a space across two columns. Neither is a defect in it — it has no way to know
> that two pages are one table. pdfplumber is still what reads the file: its words,
> characters, images and edges are the input to all of the above.
>
> **Hebrew comes out of a PDF backwards, and the plan did not anticipate it.** Extraction
> sorts characters by position, so `תאריך` arrives as `ךיראת` and the columns arrive in the
> mirror of their reading order. Reversing it back is not a guess: glyph positions carry no
> reading order, so a coordinate-sorted extractor produces visual order whatever the file
> stored. What *is* a judgement is which way the columns run, and that is a majority vote on
> the script with a flag to override it. Both transformations have a control — a latin
> statement that must come back untouched — and those two tests are the ones to keep if this
> file ever has to shrink.
>
> **The fixtures are built with Qt and committed**, because Qt needs a font database to put
> text in a PDF and a headless runner has none: under `QT_QPA_PLATFORM=offscreen` it draws
> every glyph as an outline and the result is a PDF containing no text at all. The builder
> refuses to write a fixture that came out that way, since a silently text-free fixture
> would make these tests pass while proving nothing. The scanned fixture is a render of the
> digital one, so the two say the same thing, and a test asserts it is the only image-only
> PDF in the directory — a scan cannot be searched for an account number, so one that was
> not built here would walk straight through the fixture safety scan.
>
> **Open gap, same as every other format here: the layout is modelled, not measured.** No
> public source describes an Israeli bank's PDF well enough to copy. The two numbers most
> likely to need changing against a real file are `MINIMUM_CORRIDOR` (how wide a gap has to
> be before it separates two columns) and `LINE_TOLERANCE`.

**Depends:** S11
**Files:** `ingest/readers/pdf.py`, `tests/unit/test_pdf_reader.py`
**Build:** Extract transaction tables with `pdfplumber`, which handles unruled tables with custom settings. Multi-page statements where the header appears once. **Detect a scanned image PDF and fail clearly** rather than returning nothing or nonsense.
**Done when:** A digital PDF fixture yields rows matching its CSV equivalent exactly; a scanned PDF produces a specific, actionable error.
**Tests:** Digital multi-page fixture; scanned fixture; a PDF with no tables at all.
**Out of scope:** OCR — explicitly not in this project.

### S13 — Normalisation
> **Done.** `ingest/normalize.py`, `core/identity.py`, `ingest/readers/base.py`, 86 tests.
> All three sign conventions resolve to one signed amount, and a test asserts the three
> spellings of the same purchase produce not just the same number but the same identity
> hash. Bad rows are reported with a row number, a column and a reason, never raised: a file
> with four unreadable lines out of 300 imports 296.
>
> **Two deviations from this plan, both deliberate.**
>
> `core/identity.py` was listed under S14. The hash is a pure function of the normalised
> date, amount, merchant and account — exactly what this package produces — and `Transaction`
> requires `identity_hash` to exist at all, so S13 cannot emit a `Transaction` without it.
> S14 keeps the part that genuinely needs the database: `assign_occurrence_indexes` and
> classifying a row against what is already stored. Note that DESIGN.md §4 gives that
> function the signature `assign_occurrence_indexes(rows: Sequence[RawRow])`, which would put
> an `ingest` type in `core`; S14 should take hashes instead.
>
> The hash is computed over the **purchase** date, not the charge date. A card's charge date
> is derived from the billing day, so a later statement stating it directly would otherwise
> produce a different hash for a row already stored — and that is a duplicate nobody would
> look for. A test pins the recipe as a golden value, and another pins the function's
> signature, because adding a user-editable field to it would mean editing a transaction
> changes its identity.
>
> Only `RawRow` was built from S11; the four concrete readers are still to come. That is the
> right unit boundary — normalisation's contract is `RawRow` + `Template`, and testing it
> against constructed rows is what lets one set of tests cover all five formats.

**Depends:** S04, S11
**Files:** `ingest/normalize.py`, `tests/unit/test_normalize.py`
**Build:** `RawRow` + `Template` → `Transaction`. Apply the date format, parse amounts via `Money`, resolve the sign convention to a single signed amount, derive `charge_date` from `purchase_date` and the account's billing day when the file gives only one, and keep original currency and amount for foreign transactions.
**Done when:** All three sign conventions produce correct signs; a foreign-currency row keeps both amounts with the billed shekel figure as primary.
**Tests:** Each sign convention; foreign currency; a row with only one date; unparseable rows reported with row number and reason rather than raising.
**Out of scope:** Deduplication, categorisation.

### S14 — Deduplication
> **Done.** `ingest/dedup.py`, `core/identity.py` (`assign_occurrence_indexes`),
> `storage/repositories.py` (`occurrence_count`), 64 tests. All four acceptance cases pass,
> and each is written as the situation a real import produces rather than as a unit of code.
>
> **The third verdict earns its place.** The plan called it "same hash but ambiguous
> occurrence count", and the concrete case is: two identical ₪14 coffees are stored, a later
> statement lists one. Nothing in the data says whether that is one of the two already there
> or a third coffee on the same day. The row is held for the user rather than guessed at. The
> control test matters as much as the case — asking must *not* fire when the file lists as
> many repeats as are stored, or it would fire on every re-import of any statement containing
> a repeated charge, which is most of them.
>
> **Classification needs two passes**, which the plan did not anticipate. The
> restated-description check ("same day, same amount, different text") has to know which
> stored rows an exact match in the same file already explains, or every import would flag
> rows it had just recognised. An unexplained stored row is also consumed once, so three new
> charges of the same shape against one stale stored row ask one question rather than three.
>
> **Two things found by building it.** `occurrence_count` had to be added to the repository:
> `max_occurrence_index() + 1` is not a count, and deleting one of three identical charges
> leaves a gap. Using the index would have silently refused to re-import a row the user had
> deliberately deleted — there is now a test for exactly that. And the DESIGN.md signature
> `assign_occurrence_indexes(rows: Sequence[RawRow])` would have put an `ingest` type inside
> `core`; it takes hashes, which is enough because the account is already inside the hash.
>
> The verdict logic was checked by mutation rather than by reading it: removing each of the
> three guards in turn makes exactly one test fail, and the right one.

**Depends:** S13
**Files:** `core/identity.py`, `ingest/dedup.py`, `tests/unit/test_dedup.py`
**Build:** `identity_hash` over normalised date, amount, merchant and account. `assign_occurrence_indexes` so the first, second and third identical rows within a file get 0, 1, 2. Classify each incoming row against what is already stored: **new**, **certain duplicate**, or **needs review** (same hash but ambiguous occurrence count).
**Done when:** Two genuine ₪14 coffees on the same day both import; re-importing the same file adds nothing; an overlapping statement adds only the genuinely new rows.
**Tests:** The two-coffees case; exact re-import; overlapping ranges; a changed merchant string for the same charge landing in review rather than being silently duplicated or dropped.
**Out of scope:** The review UI.

### S15 — Import pipeline
> **Done.** `ingest/pipeline.py`, `services/import_service.py`, `ingest/readers/csv_reader.py`,
> `storage/audit.py`, 101 tests (27 of them the end-to-end integration suite). Both promises
> hold: a preview writes nothing, asserted by hashing the database file *and* comparing every
> table row by row before and after; a commit is all or nothing, asserted by breaking the
> write between the rows landing and the batch being marked committed and requiring the
> database to be unchanged.
>
> **The dependency closure was S08 and the CSV reader.** Neither existed, and neither could be
> faked: without the journal there is nothing to undo an import with, and without a reader
> there is no file to import. Both are recorded above.
>
> **The performance target was missed by a factor of three and the cause was real.**
> Classifying 5,000 new rows against a ledger of 5,000 asks "does anything stored resemble
> this" 5,000 times, because every row misses the exact-identity check and goes on to the
> second pass. One query per row took **10.2 s** against a 3 s budget. Every row of a file
> falls inside the span of its own dates, and so does everything that could match it, so the
> index now takes a window — one query for the range — and the same work takes **0.16 s**. The
> test that matters is not the timing one: it is the test that classifying the same file both
> ways produces the same verdicts with the same reasons in the same order.
>
> **A commit that writes nothing is still recorded.** Re-importing an unchanged statement adds
> no rows, and recording the batch anyway is what lets the next preview say "you have imported
> this file before" — by content hash, so `statement (1).csv` is caught too.
>
> **Found by CI, on one job out of five.** Windows with Python 3.12 failed while Windows with
> 3.13 and both Linux jobs passed, and the difference is the clock: `time.time()` resolved to
> about 15.6 ms on Windows until Python 3.13 gave it ~100 ns. `new_batch_id` was the timestamp
> alone, so two batches started in the same breath got the same id — and two unrelated actions
> sharing a batch id means undoing one undoes the other. It now carries a random suffix, and
> the test freezes the clock rather than trusting the platform, so it fails on the fast machine
> too. `ImportRepository.list_all` gained a tie-break on id for the same reason.
>
> Seven guards were checked by breaking them one at a time and confirming the right test
> failed. One did not: the first byte-order-mark test passed with the strip removed, because
> detection reports `utf-8-sig` and the mark never reached the code under test. The test was
> testing the wrong layer. Two tests replace it, and both fail when the guard goes.

**Depends:** S07, S08, S14
**Files:** `ingest/pipeline.py`, `services/import_service.py`, `tests/integration/test_import.py`
**Build:** `preview()` runs sniff → template → read → normalize → dedup → reconcile and returns a classified result **writing nothing**. `commit()` writes atomically within one database transaction and records an `import_batch` for undo. Progress callback and cancellation throughout.
**Done when:** A cancelled or failed commit leaves the database byte-identical to before; a 5,000-row preview completes in under 3 seconds.
**Tests:** Preview writes nothing (assert by hashing the file before and after); commit atomicity under an injected mid-write failure; undo restores exactly; cancellation mid-preview.
**Out of scope:** The wizard UI.

### S16 — Bank templates and fixtures
> **Done.** `ingest/banks/*.json` (eight), `tests/fixtures/statements/` (eight),
> `tools/anonymise_statement.py`, 80 tests. Every fixture is read as a real file through the
> real chain — content sniffing picks the reader, the registry picks the template — and
> imports to exactly the rows a person reading the file would write down.
>
> **The layouts are modelled, not measured.** There is no public source for these exports'
> exact column headers, and no real statements to work from, so each template is built from
> what is publicly described and says so in its own `notes` and in `banks/__init__.py`. The
> matching rules absorb some of that: 60% of a header signature plus a clear margin over the
> runner-up, so an export whose wording differs in a cell or two still matches. What the tests
> guarantee today is that the chain holds and that any change to it is caught by name; what
> they cannot guarantee is that Leumi's November export looks like `leumi_current.xls`. The
> first real file of each is what turns a modelled template into a measured one, and
> correcting the JSON is then the whole of the work.
>
> **`statements/` was in .gitignore**, added when the rule was "never commit anything real" —
> and it covered exactly the directory this package needs. The ignore still holds everywhere
> else; the fixtures directory is excepted, and the guard there is now a test rather than a
> rule: every committed fixture is scanned for anything shaped like an account number, an
> IBAN or an email address, including inside the workbooks' XML.
>
> **The anonymiser scales every amount by one factor**, which was not in the plan and matters:
> a constant factor preserves the arithmetic inside the file, so balances still follow from
> rows and the result can be used to test reconciliation later. It also leaves the header row
> alone outright, keeps the junk above it word for word, and never touches a date — those are
> structure, and a template is written against them.
>
> Six guards were checked by breaking them. Two survived the first attempt: one because the
> mutation was too weak to create a real tie between two templates, and one because the header
> row turned out to be protected twice over. A test now pins the guard that was doing nothing
> visible.

**Depends:** S10, S11
**Files:** `ingest/banks/*.json`, `tests/fixtures/statements/`, `tools/anonymise_statement.py`, `tests/unit/test_bank_templates.py`
**Build:** Templates for Leumi, Hapoalim, Discount, Mizrahi-Tefahot, Isracard, Cal, Max and Amex Israel. An anonymisation tool that replaces names, card numbers and amounts while preserving encoding, structure, header junk and date format. One fixture per institution with a known-correct expected result.
**Done when:** Every fixture imports to its expected rows exactly. **No real financial data in the repository** — verified by review.
**Tests:** A parameterised golden-file test per institution, so a broken template is caught the moment it breaks.
**Out of scope:** Institutions not listed — those go through the mapping wizard.

### S17 — Installments
> **Done.** `core/installments.py`, `tests/unit/test_installments.py`, 69 tests. The
> acceptance case holds: one row saying `תשלום 3 מתוך 12` produces the whole deal - what it
> cost, when it was bought, which two charges happened before this ledger existed, and the
> nine still to come.
>
> **A statement never says what the thing cost.** It says ₪100 this month, and it will say
> ₪100 next month. That the sofa was ₪1,200 and that ₪900 is still owed are both rebuilt
> rather than read, which is why the three views the plan asks for are three different right
> answers to "how much": the whole purchase on the day it was bought, what the bank will
> actually take this month, and the debt that appears in no statement at all. A test asserts
> they agree - sliced any way, it is the same money.
>
> **`3/12` is both a marker and a false positive, and the plan asks for both.** It is listed
> among the markers to recognise and again among the things that must not be mistaken for
> one, and both are right: the resolution is context. `find_marker` requires a word that says
> payment, so a bare pair in a line of merchant text stays the third of December.
> `read_installment_field` reads the bare pair, because a column headed `מספר תשלום` has
> nothing else to put in it. That column does not exist in `ColumnMap` yet - adding it is the
> mapping wizard's file (S29/S30), not this one, so the function is ready and nothing calls
> it.
>
> **Numbers that arrive the wrong way round are refused, not swapped.** Hebrew extracted from
> a PDF is in visual order unless something reverses it, and reversed, `תשלום 3 מתוך 12` reads
> as payment 12 of 3. Swapping it back is the friendly thing to do and the wrong one: it hides
> a broken extraction behind a plan that looks perfectly fine.
>
> **The stored row cannot hold an uneven schedule**, which the plan did not anticipate.
> `installment_plan` is an amount, a count and a first date, and `payment_amounts()` divides
> the amount evenly again with whatever will not divide going to the earliest charges. An
> issuer that puts the odd agorot on the *last* charge instead is a few agorot per payment
> away from that. Nothing is lost - the exact amounts are on the transactions - but a screen
> drawing the schedule from the stored plan would be quietly wrong, so `Plan` reports
> `schedule_survives_storage` and S36 can decide which source to trust. Changing the schema
> to hold the real schedule is a storage package's work, not this one's.
>
> **A total built from part of a deal is an estimate and says so.** ₪1,000 over three charges
> is 333.33 + 333.33 + 333.34; a ledger holding only the two regular ones can reach ₪999.99
> and no further. The agora is not the bug - claiming to be sure of the total would be - so
> every projected charge is marked as projected and `is_fully_observed` is what a screen
> should check before printing a number as fact.
>
> **What identifies a deal is the month its first charge fell in.** Payment 3 in November and
> payment 4 in December both point at September, so they join; two twelve-payment deals at the
> same shop bought in different months do not. A deal whose charges drift across a month
> boundary splits into two plans rather than becoming one wrong one, which is the failure
> worth having - two plans on screen is a question the user can answer.
>
> **Open gap, as with every other format here: the marker spellings are modelled, not
> measured.** There are no real statements to read them off, so the list is what is publicly
> described plus the abbreviations a narrow column forces. A spelling nobody listed costs one
> alternation in `_KEYWORD` and nothing else.
>
> Twenty-two guards were checked by breaking them. One survived: the month a deal started is
> only ever compared with another charge's, so an off-by-one grouped exactly as well and was
> still wrong. A test now holds it against the schedule, which reaches the same month by
> counting backwards instead.

**Depends:** S13
**Files:** `core/installments.py`, `tests/unit/test_installments.py`
**Build:** Recognise installment markers in Hebrew and English ("תשלום 3 מתוך 12", "payment 3 of 12", "3/12"). Reconstruct the plan: original amount, total payments, first charge date. Produce the three views — full purchase on its original date, this month's cash flow, remaining liability with a schedule.
**Done when:** A 12-payment deal discovered at payment 3 correctly infers the plan and projects the remaining 9.
**Tests:** Hebrew and English markers; a plan first seen mid-way; a plan with an uneven final payment; a false positive like "3/12" meaning a date.
**Out of scope:** Showing it on the balance sheet (S36).

### S18 — Reconciliation
> **Done.** `core/reconcile.py`, `tests/unit/test_reconcile.py`, 31 tests. The acceptance case
> holds: delete the pharmacy charge and the gap reads exactly -150.00, and with a statement
> either side of it the range named is the window between them.
>
> **This is the only check in the application that can prove the ledger is complete.** Every
> other number is self-consistent by construction - a report adds up the rows it was given and
> is right about those rows whether or not they are all the rows. So the useful output is not
> "off by 250", which makes a user distrust the whole application. It is *where*, because that
> is the statement they go and re-import.
>
> **The range comes from having more than one assertion, and the plan did not say so.** A
> window's gap is this statement's gap minus the previous one's, and those window gaps sum to
> the total, so a run of clean windows is not an opinion - it narrows the search to one window
> with certainty. That is also what tells a wrong opening balance apart from a missing row,
> which the plan asks for and which a single statement cannot answer: both look identical until
> the *next* statement balances. Hence `reconcile_series` beside `reconcile`.
>
> **A gap is reported once, not every month afterwards.** One missing row in January would
> otherwise be a complaint about February, March and every statement for the rest of the year.
> A result whose own window is clean carries no causes and says `is_inherited`; the result that
> actually broke is the one holding the explanation.
>
> **The gap is signed statement-minus-ledger** so that the number on screen *is* the missing
> row rather than its mirror image. Delete a charge of -150 and the gap reads -150, which is
> what the user goes looking for.
>
> **The sum is over charge dates**, matching `AccountRepository.balance()`. Summing by purchase
> date would open a gap on every card statement ever imported, since a November purchase
> debited in December is not in the November balance. A test holds core and storage to the same
> number - if the two layers added up an account differently, every gap reported here would be
> an argument between two parts of one application rather than a fact about the bank.
>
> **Only an exact arithmetic match is called a duplicate.** Two genuine coffees on one morning
> are a repeated row too, and a reconciliation that pointed at every one of them would be
> ignored within a week. `accounts_for_gap` is the line between evidence and a hint: rows that
> really are repeated and really do add up to the gap, or a clean run of later windows that
> leaves the error nowhere else to be.
>
> **Open gap: nothing calls this yet.** The import pipeline does not capture a statement's
> closing balance - no template declares one - so the assertions it reconciles against are the
> ones a user types in. Reading the closing balance out of a statement is the template's work
> and the banner that shows this is S49's.
>
> Twenty mutations, and six survived the first run. Three were real holes and now have tests: a
> charge dated the same day as the statement, two broken windows at once, and a result whose
> own window is clean. The other three were the finding: an early return and a sort over the
> candidate causes that could not change any answer, and a guard that was unreachable. Rather
> than write tests for code that did nothing, all three were deleted, and the order the causes
> are appended in is now the order they are reported in - which two mutations do catch.

**Depends:** S07, S15
**Files:** `core/reconcile.py`, `tests/unit/test_reconcile.py`
**Build:** Compare `opening_balance + Σ transactions` against a `balance_assertion` from a statement. Report the gap and candidate causes: a missing date range, a suspected duplicate, an unparsed row.
**Done when:** A deliberately removed transaction produces a gap exactly its size and names the missing range.
**Tests:** Clean reconciliation; one missing transaction; one duplicate; a wrong opening balance.
**Out of scope:** The reconcile UI (S49).

---

## Phase 3 — Making sense of it

### S19 — Merchant normalisation
> **Done.** `core/merchants.py`, `tests/unit/test_merchants.py`, 204 tests.
> The grouping table holds 108 strings and they land on the 38 merchants it
> was written with - checked in both directions.
>
> **The table is asserted twice, in opposite directions, and the second one
> is the one that matters.** Every string landing on a sensible merchant is
> satisfied by a grouping too timid to merge anything. Only counting the
> merchants that come out catches a grouping that is too eager, and that is
> the dangerous failure: a false merge moves money from one merchant to
> another and every total still adds up.
>
> **Nothing merges across scripts without evidence.** The obvious trick is a
> transliteration skeleton - drop the vowels, fold the letters, compare what
> is left - and it does make `סופר פארם` meet
> `SUPER-PHARM`. It also merges `LEVY` with `LIMA`, and it splits
> `רמי לוי` from `RAMI LEVY`, because the vav in Levy is a
> consonant and the vav in Super is a vowel and nothing in the letters says
> which. So a cross-script merge needs either a **chain** - a name the module
> is told about, with its spellings - or an **alias**, which is a correction
> somebody made. The skeleton is still here and only `suggest()` uses it:
> `SHOPERSAL` is offered Shufersal and nothing is applied until somebody
> confirms it, which is what teaches the alias. The test that the skeleton
> gets Rami Levy wrong is kept deliberately: it is the reason the chain table
> exists rather than an embarrassment to hide.
>
> **A chain is matched by whole words, never by a substring.** The first
> version matched the squashed name anywhere inside the squashed candidate,
> and a test caught it reading `AROMATHERAPY CENTER` as Aroma. A name shorter
> than five letters has to be the whole thing, which is what keeps `PAZ
> YELLOW` away from Paz and `HOT DOG STAND` away from HOT; longer names are
> found as a contiguous run of words, so `SUPER FOOD PHARM` is not
> Super-Pharm either. A glued-up spelling like `סופרפארם`
> is listed as a spelling rather than guessed at.
>
> **Noise is only dropped while something survives it.** A row whose whole
> description is a city or a terminal number still has to be called
> something, and calling it nothing would merge every such row into one. Two
> cities, two legal suffixes and the terminal's own words all go; `TEL AVIV`
> is removed as a phrase, before the text becomes tokens, because neither
> word is a city on its own.
>
> **A correction is taught by key, not by the string.** Correcting
> `SUPER-PHARM 042 REHOVOT` covers branch 51 in another town, because the
> branch number and the town are not part of the key - the difference between
> teaching a rule about a shop and recording a note about one row. An alias
> beats the chain table: somebody who says this is not Super-Pharm knows more
> than a table written a year ago.
>
> **Grouping is not identity, and the two are tested against each other.**
> `core/identity.py` keeps the digits on purpose, so `SHELL 442` and `SHELL
> 517` are two purchases; this drops them, so they are one petrol company.
> A test asserts both halves of that in one place, because the day somebody
> reuses one for the other is the day a statement silently loses a row.
>
> **Found by a mutation: the noise lists never matched any Hebrew.** They
> were written the way a person writes them, with the final letter forms, and
> `clean` folds those - so every Hebrew city and every Hebrew branch word sat
> in the set unmatched. The lists are cleaned at import now, and `is_noise`
> says in its docstring that it reads tokens that have already been through
> `clean`.
>
> **Open gap: nothing calls this yet.** `ingest/normalize.py` stores
> `merchant_raw` and the pipeline never resolves it, so the merchant table in
> the database is still filled by whatever S13 put there. Wiring it in is the
> categoriser's business (S21) and the import pipeline's, not this module's.
>
> **Open gap: the alias book lives in memory.** `MerchantIndex.aliases` is a
> dict, and `MerchantRepository` already has `add_alias` and `find_by_alias`.
> Joining them is a storage question and it belongs with S21, which is what
> will have a reason to persist a correction.
>
> Thirty-one mutations were run and all were caught. Seven survived the first
> pass: a direction mark at the edge of a word, where dropping it and turning
> it into a space look the same (in the middle of a word they do not, and
> that is the test now); a seven-digit terminal number, which only the
> all-digits rule catches; a chain's words present but not adjacent; two
> chain names where one contains the other, which the shipped table has none
> of and a purpose-built index now covers; both suggestion guards, which
> needed an index built to trip them; and the table's counts, which were
> never asserted - only its set of keys.

**Depends:** S04
**Files:** `core/merchants.py`, `tests/unit/test_merchants.py`
**Build:** Strip branch codes, terminal numbers, city names and transliteration noise. `SUPER-PHARM 042 REHOVOT` and `סופר פארם רחובות` both resolve to one normalised key. Alias storage so a user correction teaches the mapping.
**Done when:** A supplied table of 100 real-world merchant strings groups into the expected merchants with no false merges.
**Tests:** The grouping table; Hebrew and Latin for the same chain; two genuinely different merchants with similar names staying separate.
**Out of scope:** Choosing categories.

### S20 — Rules engine
> **Done.** `core/rules.py`, `tests/unit/test_rules.py`, 52 tests. All three
> acceptance criteria hold: order is respected, a regex rule cannot crash the
> engine, and every match names the rule that fired.
>
> **A broken rule does not break the engine, and it is not swallowed either.**
> A regex is a small program somebody typed into a text box, and `(` is a
> thing people type. Patterns are compiled once when the engine is built, and
> the ones that will not compile go into `broken` with the error, to be shown.
> Surviving alone would be satisfied by quietly dropping the rule, and a rule
> that silently stops matching is worse than one that never matched: the user
> goes on believing in it.
>
> **A pathological pattern can still be slow, and that is recorded rather
> than solved.** `(a+)+b` backtracks for ever and the standard library has no
> timeout. The bound here is on the subject, not the pattern: merchant text is
> short, so it is truncated at 500 characters before any pattern sees it,
> which takes the exponent off the worst case. A real timeout needs a regex
> engine from outside the standard library, and `core` imports nothing.
>
> **Precedence is tested through `all_matches`, not through a hope.** A test
> that only read the winner would pass on an engine with one rule in it. The
> tests set up rows that several rules match, assert which one won *and* which
> others also matched, and `shadowed()` names the rules that match but never
> win - a warning for the rule editor, and the thing that proves the order was
> really there.
>
> **Amounts are compared signed, like `TransactionFilter`.** So a rule for
> "spending between 100 and 200" is written `amount_min=-200,
> amount_max=-100`. It reads oddly; two conventions for the same word would be
> worse, because one of them would be wrong on whichever screen you were not
> looking at. The test says so in its own name.
>
> **`in_order` sorts as well as SQL does, and that is not belt and braces.**
> The engine is also handed rules a user is dragging around in an editor, and
> "first match wins" means nothing until something has said what first is. A
> rule with no id yet sorts last within its priority, because it is the one
> being typed and it should not quietly take over the rules already saved;
> `sort=False` leaves a dragged list exactly as given.
>
> **Performance is asserted twice, and the second one is the real test.** Ten
> thousand rows against two hundred rules is two million attempts, and the
> budget is five seconds - loose against docs/DESIGN.md section 5's three
> seconds for a five-thousand-row import preview, which is where this runs.
> But a timing budget passes on a fast machine with a slow engine, so the
> other test counts `re.compile` calls: fifty at build, none while matching.
>
> **Open gap: a date window cannot be saved.** `Rule` has no date fields and
> the `rule` table has no columns for them, and both belong to other packages
> (S03 and S07). The engine supports a window through `RuleSpec`, so the
> matching is built and tested - including the decision that a dated rule
> refuses an undated row rather than guessing - but a window will not survive
> a restart until two columns and a migration exist.
>
> **Open gap: nothing calls this yet.** The categoriser (S21) is its first
> caller and the import pipeline its second.
>
> Thirty mutations were run and all were caught. One survived the first pass:
> every regex in the tests was either anchored or an exact match, so swapping
> `search` for `fullmatch` changed nothing - and an unanchored rule silently
> ceasing to fire is exactly the failure that would not be noticed.

**Depends:** S04
**Files:** `core/rules.py`, `tests/unit/test_rules.py`
**Build:** Ordered rules matching on merchant text (contains, equals, regex), amount range, account and date range; setting a category, a merchant or a tag. First match wins; the matching rule is reported for explainability.
**Done when:** Rule order is respected, a regex rule cannot crash the engine, and every match reports which rule fired.
**Tests:** Precedence; invalid regex handled; no-match; performance over 10,000 transactions × 200 rules.
**Out of scope:** The learned layer.

### S21 — Categoriser
> **Done.** `core/categorize.py`, `tests/unit/test_categorize.py`, 54 tests.
> Every acceptance criterion holds: each layer is reachable and reported, a
> correction changes the outcome for future rows from that merchant, and a
> decision below the threshold is not offered at all.
>
> **"Each layer is reachable" is tested by making the layers above it fail.**
> A test that fed a row to a categoriser with one layer loaded proves the
> layer works and says nothing about whether it is ever reached. So the
> precedence tests load all three, arrange for every one of them to have an
> answer for the same row, and remove them one at a time from the top.
> `explain()` returns what each layer said, which is the "why this category"
> pane and the proof that the layers below the winner had answers of their
> own.
>
> **The merchant layer's confidence is how consistent the history is.** Nine
> of ten is 90, and a merchant somebody has filed three different ways is
> 33 - below the threshold, so it does not decide, which is the case the
> layer exists to be careful about. A single sighting is unanimous and thin
> at the same time, so it gets 55 rather than 100; an unbroken history is
> capped at 95, because a rule is 100 and nothing else reaches it. The first
> version floored every history at 55 and a test caught it deciding for the
> three-way merchant.
>
> **Nothing leaves the machine, and that is not promised here - it is
> checked.** The model is a list of strings the user typed a category onto,
> compared by character trigram with a cosine distance. `tests/unit/
> test_layering.py` walks the import graph and fails if `core` imports
> anything outside the standard library, so the privacy claim is a test over
> the whole package rather than a sentence in this one.
>
> **Below `MIN_CONFIDENCE` it says nothing at all.** An uncategorised row is
> a job somebody can see; a wrongly categorised row is a wrong number in a
> report nobody will look for. The threshold is 50, deliberately lower than
> the badge's `SURE_ENOUGH` of 60: between the two a decision is offered and
> shown as a guess, which is the honest middle. A verdict sitting exactly on
> 50 is offered, and that boundary is a test - with the layer asserted, not
> only "something was decided", because the layer underneath would otherwise
> answer and hide the move.
>
> **Determinism is tested against insertion order, not against a rerun.**
> Calling a function twice is a weak claim. The test builds the same memory
> from corrections made in the opposite order and insists on the same answer,
> which is the property that matters when two databases hold the same facts
> in a different sequence. Ties go to the lower category id for the same
> reason.
>
> **Four pieces of code were deleted rather than tested.** Two early exits in
> `similarity` returned 0.0, which the arithmetic below them already
> returned; an empty-memory guard returned UNDECIDED, which the line after it
> already returned; and a `floor` parameter nothing ever passed. A condition
> on the rule layer went the same way: a rule that sets only a tag yields a
> verdict whose `decided` is False, and every caller already filters on that.
> The outcome tests are kept.
>
> **Open gap: the memory is in memory.** `Memory` is two dicts and a list,
> and nothing persists them. The merchant half belongs in the `merchant`
> table's default category, which already exists; the corrections half needs
> a table nobody has written. Until then the model is rebuilt per session,
> which is correct and slow rather than wrong.
>
> **Open gap: nothing calls this yet.** The import pipeline is its caller and
> the transactions screen its second; wiring it in is theirs.
>
> Twenty-nine mutations were run and all were caught. Eight survived the
> first pass: four were the deleted code above, and four were real holes -
> the merchant layer's sentence was never read, and the threshold boundary
> needed a verdict landing exactly on it.

**Depends:** S19, S20
**Files:** `core/categorize.py`, `tests/unit/test_categorize.py`
**Build:** Three layers in order — explicit rules, then the merchant's remembered category, then a local similarity model over the user's own corrections. Return the category, the layer that decided, and a confidence. The model is a simple local nearest-neighbour over character n-grams; **no external service, no API, nothing leaves the machine**.
**Done when:** Each layer is reachable and reported; a correction changes the outcome for future transactions from that merchant; confidence below a threshold leaves the transaction uncategorised rather than guessing.
**Tests:** Each layer in isolation and in precedence; learning from corrections; the low-confidence abstain path; determinism.
**Out of scope:** Bulk application UI.

### S22 — Splits
> **Done.** `core/splits.py`, `tests/unit/test_splits.py`, 141 tests. Both
> acceptance criteria hold: a percentage split of an odd amount sums back
> exactly, and a split that does not balance cannot be saved.
>
> **The module was already written, in the wrong place, on purpose.** S45
> needed the arithmetic before `core` had anywhere to put it, so
> `ui/views/dialogs/splitting.py` was written Qt-free, importing nothing but
> `core` and the standard library, with a docstring saying it was to be
> lifted here. It has been moved with `git mv`, so the history is one file
> rather than a copy and a deletion, and the three importers - the split
> editor, the dialogs package and their tests - now import from `core`. The
> dialog did not change.
>
> **The invariant is the property test, not three examples.**
> docs/DESIGN.md invariant 3 is `sum(split.amount) == transaction.amount`,
> and it has to hold for every amount and every division. So the exact-sum
> test runs nine awkward amounts - a single agora, three agorot, a prime
> number of them, and the same again positive - across every way of
> dividing them this module offers, and asserts the total rather than the
> parts: the parts are allowed to differ by an agora and the total is not
> allowed to differ at all.
>
> **Three equal thirds cannot be written as percentages, and that is why
> `even_parts` exists.** 33, 33, 34 is the closest whole percentages come to
> a third and it is not a third; `even_parts` divides without going through
> percentages at all. Both halves of that are a test.
>
> **What S22 added to what S45 wrote**: editing one part, with or without
> pushing the remainder into another - the second is "editing a split
> rebalances the remainder"; removing a part, with the target index
> adjusted for the row that just went, because the caller is looking at the
> list as it was; and `is_still_a_split`, because removing parts until one
> is left leaves a transaction with a single category, which is what a
> transaction has anyway. The answer there is to clear the split, not to
> store a split of one.
>
> **One early return was deleted.** `preview_amounts` special-cased nothing
> placed yet, and the general path already divides percentages of zero into
> zeroes - no mutation could tell the two apart.
>
> **Open gap: nothing stores a split through this yet.** `to_splits` and
> `from_splits` are the two ends, `TransactionRepository.set_splits` is the
> middle, and the service that joins them with an audit entry is S08's
> problem - the audit log addresses rows by integer id and a split row has
> one, so unlike a tag this is only unwired rather than impossible.
>
> Thirty-four mutations were run and all were caught. Two survived the first
> pass: the deleted early return, and a part's note, which nothing had ever
> read on its way to storage.

**Depends:** S02, S07
**Files:** `core/splits.py`, `tests/unit/test_splits.py`
**Build:** Divide a transaction across categories by amount or percentage, using `Money.split` so the parts always sum exactly to the parent. Editing a split rebalances the remainder.
**Done when:** Percentage splits of an odd amount sum back exactly; a split cannot be saved that does not balance.
**Tests:** Exact-sum property test; three-way percentage split of ₪100.01; editing one part; deleting a split restores the whole.
**Out of scope:** The split dialog.

### S23 — Tags
> **Done.** `core/tags.py`, `tests/unit/test_tags.py`, 47 tests. The
> acceptance criterion holds: a tag total equals the sum of its
> transactions, splits included.
>
> **The interesting half of that criterion is the word "including".** A
> split divides a transaction between categories; it does not divide it
> between tags, because the tag is on the row. So a tagged transaction of
> 900 contributes 900 whether it is split three ways or not at all, and the
> test asserts that splitting one changes its tag total by nothing.
>
> **Where a split does show through is the breakdown.** "What did the trip
> cost, by category" attributes each split portion to its own category, the
> way a category report does - otherwise a hotel bill split with dinner
> appears entirely under whichever category the parent row happens to carry.
> A test asserts that the breakdown adds back up to the total, which is the
> property that makes a tag report as trustworthy as a category one.
>
> **Tags overlap on purpose, so their lines do not add up to the ledger.** A
> row tagged `trip` and `work` is counted once under each, and a report that
> summed every tag would double it. The answer is not to divide the row
> between its tags - a row is not half a trip - it is to say so:
> `TagReport.is_exclusive` tells a caller whether these particular rows each
> carried exactly one of these tags, and therefore whether printing a total
> is honest. Both answers are tested.
>
> **Merging is renaming where the destination already exists.** Treating
> them as two features is how they drift apart, so `merged` is `renamed`
> applied in turn - and a row that carried two of the merged tags ends up
> carrying the destination once, because a set is a set, which is what makes
> merging safe to repeat. That is a test too.
>
> **Names fold on case, spacing and a leading hash, and display keeps what
> was typed.** The interface writes `#trip`, so somebody typing that back is
> typing the tag they are looking at. The first spelling seen is the one
> shown, which is tested against a list where first-seen and alphabetical
> disagree.
>
> **One guard was deleted.** `merged` checked for a tag being merged into
> itself, and `renamed` already returns the row untouched when two names
> fold together - no mutation could tell the two apart.
>
> **Open gap: the dialog still has its own copy of the name rule.**
> `ui/views/dialogs/tag_picker.py` has a `normalise` that strips the hash
> and the spaces but not the case, and its own casefolded lookup beside it.
> It should call `core.tags.canonical`, and that is S45's file.
>
> **Open gap: a tag change still cannot go through the audit log.**
> `transaction_tag` has a composite primary key and no `id`, and the log
> addresses rows by integer id, so tag undo stays session-scoped - recorded
> under S44 and still true. Nothing in this package changes that.
>
> Twenty-nine mutations were run and all were caught. Two survived the first
> pass: the deleted guard, and a tag list whose insertion order happened to
> be alphabetical already.

**Depends:** S07
**Files:** `core/tags.py`, `tests/unit/test_tags.py`
**Build:** Many-to-many tags with reporting over a tag as if it were a category, so "what did the trip cost" works across flights, food and car hire.
**Done when:** A tag total equals the sum of its transactions including split portions.
**Tests:** Tag totals with and without splits; a transaction with several tags counted once per tag; renaming and merging tags.
**Out of scope:** Tag UI.

### S24 — Transfer matching
> **Done.** `core/transfers.py`, `tests/unit/test_transfers.py`, 60 tests,
> 45/45 mutations caught. The acceptance criterion holds: the month's
> spending and income totals are identical before a transfer is added and
> after it is matched, asserted against a control that fails without the
> matching.
>
> **Ambiguity is a result, not a tie to be broken.** Two 500 debits on one
> day with two 500 credits to choose from have no best answer, and picking
> one is a coin toss dressed as a decision. So the matcher asks whether the
> alternatives are *interchangeable* - same account, same amount, same day,
> so that every pairing leaves the same ledger - and only then pairs them
> off. When they are not, the whole tangle goes to `ambiguous` together.
> That is what the plan means by "never cross-matched", and it is tested
> both ways round: two identical transfers between the same two accounts are
> both matched, while two 500 debits going to *different* accounts confirm
> nothing at all. Both sides of the tangle are checked, because a matcher
> that looks only at the debits gets the second case right and the mirror of
> it wrong.
>
> **A tie is a tie, not the mere existence of an alternative.** A same-day
> match beside a two-day-later one is not ambiguous: the better pair is
> confirmed and the worse one never gets looked at. The tangle is built from
> candidates of *equal* confidence, and transitively - A-x conflicts with
> A-y, A-y with B-y, so B-y is part of the same decision although it shares
> no leg with A-x.
>
> **A fee can never auto-confirm.** 500 out and 493 in is very probably a
> transfer with a 7 charge, and it is also exactly what a real 500 expense
> beside a real 493 refund looks like. It is offered with the fee named and
> it waits - the penalty is large enough that no amount of other evidence
> lifts it over the threshold, which is tested with a one-agora fee on an
> otherwise perfect pair. A fee is taken off the money arriving, never added
> to it, and its size is judged against the amount *sent*, the only one of
> the two that does not already have the fee out of it.
>
> **Dates are charge dates.** A transfer is a cash movement, so the day that
> matters is the day the balance moved; a card row bought five weeks before
> it is debited still pairs on the day the money left.
>
> **Two pieces were deleted.** `find_candidates` partitioned the rows into
> debits and credits before pairing them, which quietly duplicated the sign
> rule in `could_pair` and made that guard unreachable; it now walks both
> orders of every pair and the rule lives in one place. And `CANDIDATE_FLOOR`
> was 50 when the worst score the scorer can produce is 59, so it never
> filtered anything - the parameter stays, defaulted to nothing, for the
> unattended caller who wants only strong candidates.
>
> **Still to wire up:** nothing calls this yet. The import pipeline (S11)
> should run `match` after de-duplication and write the confident pairs;
> every report that totals money should go through `without_transfers`, and
> at present none of them does. `Transfer` rows are modelled and the table
> exists, but no repository writes them - S07 owns that. S49 confirmed what
> that costs: `include_transfers=False` can never exclude anything, so every
> report that passes it is quietly a no-op, and S49's reconcile tests had to
> link two legs in raw SQL to test an account that has a transfer in it.

**Depends:** S04, S07
**Files:** `core/transfers.py`, `tests/unit/test_transfers.py`
**Build:** Find pairs with equal magnitude, opposite sign, different accounts of the same owner, within a window of a few days. Return candidates with a confidence score. **Never auto-confirm below the high-confidence threshold.** A confirmed transfer is excluded from income and expense everywhere.
**Done when:** A matched transfer changes no total in any report; two identical transfers on one day are both matched correctly or both sent to review, never cross-matched.
**Tests:** The simple case; a month-boundary crossing; two identical same-day transfers; an amount changed by a fee (should be a low-confidence candidate, not a silent match); verifying expense totals are unaffected.
**Out of scope:** Credit-card bill linking (S25).

### S25 — Billing cycles and card payments
> **Done.** `core/billing.py`, `tests/unit/test_billing.py`, 41 tests,
> 40/40 mutations caught. The acceptance criterion is asserted directly:
> a month of card purchases plus the bank debit that pays for them totals
> the figure worked out by hand, and the control beside it shows the same
> ledger totalling twice that without the settlement.
>
> **The cycle is derived from the charge date, not from `Account.charge_day`.**
> A row already carries the day its money left, put there by the template
> that read the statement; a cycle is every row leaving on the same day,
> and its bounds run back a month from there with the day clamped, so a
> cycle debited on 2 January bills most of December and one debited on 31
> March opens the day after February ends. Recomputing it from a setting
> would mean overruling the statement with a preference.
>
> **A debit that does not equal its cycle is reported, never adjusted.**
> Nine times in ten it means a row is missing from the import, which is
> exactly what a person needs told, so the settlement carries the
> difference and which way it goes and nothing edits an amount to make two
> numbers agree. `could_pay` deliberately does not test the amount: a
> matcher that insisted on equality would report every short cycle as
> unpaid and the discrepancy would never be found.
>
> **An exact debit wins outright; otherwise a single candidate is accepted
> with its discrepancy named, and several near misses are a question.**
> Two identical debits are a question too - paying the same bill twice is
> a thing that happens, and guessing which row is the payment hides the
> other one. That is the same answer S24 gives to an ambiguous transfer.
>
> **Rows already linked as transfers are not on any statement.** Where the
> files show both sides of the payment - the debit on the bank and the
> credit on the card - S24 has paired them already, and a credit that pays
> the card is not a purchase. Skipping linked rows is what keeps the two
> modules from disagreeing about the same money.
>
> **One guard was deleted.** `could_pay` refused a row on the card the
> cycle belongs to, which the card check above it had already refused -
> no mutation could tell the two apart.
>
> **Still to wire up:** nothing calls this yet, and `without_card_payments`
> has the same standing as S24's `without_transfers` - every report that
> totals money should go through both and at present none does. The
> `billing_cycle` table exists and `assigned` produces the rows to write,
> but no repository writes them; S07 owns that. The gap between a cycle
> closing and the debit landing is a parameter here and belongs on the
> account - S03 owns the column.

**Depends:** S03, S24
**Files:** `core/billing.py`, `tests/unit/test_billing.py`
**Build:** Group card transactions into billing cycles by charge date. Link the bank's monthly debit to the cycle it pays. Verify the debit equals the cycle total and raise a discrepancy if not.
**Done when:** Card purchases plus the paying debit together count as spending exactly once, never twice.
**Tests:** A full cycle with its payment; a payment that does not match its cycle total; a cycle spanning a year boundary; the double-counting regression explicitly asserted.
**Out of scope:** Display.

### S26 — Refund matching
> **Done.** `core/refunds.py`, `tests/unit/test_refunds.py`, 39 tests,
> 44/44 mutations caught. The acceptance criterion holds in both of the
> directions it can fail: the returned 400 coat leaves the clothing total
> at zero *and* adds nothing to a month that had no income. A control
> beside it shows the same ledger getting both wrong when nothing is
> matched - clothing still showing the 400 spent, and 400 of income that
> never existed.
>
> **Both rows stay.** Netting happens in the reporting, not by deleting a
> row or editing an amount: the statement said two things happened and it
> was right, and a ledger that removed the coat would not reconcile
> against the bank. The refund lands on the *charge's* category rather
> than the credit's, because a shop does not know what you filed its
> charge under and a credit that arrived uncategorised would otherwise net
> against nothing.
>
> **A credit with no charge behind it is income, and stays income.** This
> is the mirror of S24's danger and the worse of the two: a salary, a
> rebate or a gift reclassified as a refund disappears out of the income
> total and quietly reduces a category it has nothing to do with. Four
> guards are tested one at a time - no earlier charge from that shop, a
> credit already filed under an income category, a credit on a different
> account, and a credit that arrived before its charge. The test for the
> second uses an exact amount match on a shop you really do buy from,
> which is precisely when a matcher is most tempted.
>
> **A charge can only be refunded once over.** Three 200 credits against
> one 400 charge is not three refunds; each charge carries a remaining
> balance the matcher draws down, so repeated partials add up instead of
> multiplying, and the credit that finds nothing left is income again.
>
> **Nothing is created or destroyed**, and that is a property test over
> five awkward ledgers rather than an argument: `net_total` equals the raw
> sum of every amount. The case that would hide an off-by-one is a credit
> larger than its charge - 300 back against a 200 charge is 200 explained
> and 100 still income, and rounding that either way loses a hundred
> shekels.
>
> **One guard was deleted.** The matching loop checked that a charge had
> something left on it, which `_best_first` had already filtered for; no
> mutation could tell the two apart.
>
> **Still to wire up:** nothing calls this yet. Category reporting should
> go through `net_by_category` and income through `income_after`, and at
> present neither does. `refund_of_txn_id` exists on the row and `linked`
> produces it, but no repository writes it - S07 owns that - and a credit
> undoing two charges can only point at the first of them, which is a
> limit of the column rather than of the matcher.

**Depends:** S24
**Files:** `core/refunds.py`, `tests/unit/test_refunds.py`
**Build:** Match a positive amount on an expense account to an earlier charge from the same merchant of the same magnitude. Net them in category reporting while keeping both rows visible.
**Done when:** A returned ₪400 coat leaves the month's clothing total unchanged rather than adding ₪400 of income.
**Tests:** Exact refund; partial refund; a refund months later; a genuine income payment from a merchant that must not be mistaken for a refund.
**Out of scope:** UI.

---

## Phase 4 — Looking forward

### S27 — Budgets: caps
> **Done.** `core/budget.py`, `tests/unit/test_budget_caps.py`, 55 tests,
> 40/40 mutations caught. The acceptance criterion - totals matching the
> transaction list exactly - is asserted twice over: once against a figure
> added up on paper, and once by `CapRow.adds_up`, which re-adds the rows
> the screen would show when a person clicks the number. A control hands
> that method a figure one shekel out and watches it say no.
>
> **The spend is built from the rows and nothing else.** There is no
> cached total and no second path; the same walk produces the figure and
> the list behind it. That is why those two can be asserted equal rather
> than hoped equal, and `adds_up` is public so a screen can refuse to show
> a number it cannot justify.
>
> **A split is counted in its own categories and the parent is not counted
> at all.** Three assertions, because only the third catches a walk that
> adds the parent *and* the parts: 600 lands on one cap, 300 on the other,
> and the ledger total is 900 rather than 1,800.
>
> **Transfers do not count**, with the control beside it - 5,000 moved to
> savings reads as a catastrophic overrun when the exclusion is removed.
>
> **Pace is arithmetic, not prophecy**, and the docstring says so in those
> words. It is tested at five points in a month, including the first day
> (where one day has gone, not none - the other reading divides by zero)
> and the last, where "at this rate" and "what actually happened" have to
> be the same number. That last one is the property that stops a
> projection drifting, and it is asserted on an amount with awkward agorot
> in it.
>
> **A category that got back more than it spent reports a negative spend.**
> Strange to read and true; clamping it at zero would make the figure
> disagree with the rows behind it, which is the one thing this package
> exists not to do.
>
> **One guard was deleted.** `will_overrun` checked that the period had
> started, and a period that has not started projects to zero, which is
> over nothing - indistinguishable from no check.
>
> **Still to wire up:** `ui/views/figures.py` has its own `budget_rows`,
> written for S47 before this package existed and documented there as
> waiting for it. The two now compute the same thing two ways, which is
> exactly the duplication this module's docstring argues against; lifting
> the screen onto `cap_rows` is a change to S47's file and is left for
> whoever owns that wiring. An annual cap seen from inside a month is not
> answered here - the pro-rata view belongs with S28's rollover - and
> nothing nets refunds (S26) before the caps are totalled.

**Depends:** S07, S22
**Files:** `core/budget.py`, `tests/unit/test_budget_caps.py`
**Build:** Monthly and annual caps per category. Spend against cap including split portions and excluding transfers. Pace projection: at this rate, will the category overrun before period end?
**Done when:** Totals match the transaction list exactly, and transfers are excluded.
**Tests:** Cap arithmetic; splits counted correctly; transfers excluded; pace projection at several points in a month.
**Out of scope:** Envelopes, rollover.

### S28 — Envelopes and rollover
> **Done.** `core/envelopes.py`, `tests/unit/test_envelopes.py`, 39 tests,
> 35/35 mutations caught. Both acceptance criteria hold.
>
> **`assigned + unassigned == income` is true by construction**, because
> `unassigned` is a subtraction and not a second figure somebody keeps in
> step - the alternative, where both are stored and a save updates one of
> them, is a bug waiting for a slow afternoon. It is tested as an
> invariant over six awkward months rather than on one example, and again
> after an edit, because the way it fails in practice is the case nobody
> thought of.
>
> **The cascade is the absence of a cache rather than a feature beside
> one.** A chain is computed forwards from its first month every time, so
> editing March changes April and everything after it with no
> invalidation step to forget to run. The test is a diff over twelve
> months: months 1 and 2 must be identical and every one of 4 to 12 must
> have moved by the same amount - asserting only that month 12 changed
> would pass on a chain that recomputed nothing but its ends. Both kinds
> of edit are tested, a changed spend and a changed assignment, and a
> third test confirms the same inputs twice give the same answer.
>
> **A deficit carries as readily as a surplus.** Overspending groceries in
> March means March took the money from somewhere, and starting April as
> though it had not is how an envelope system turns into a wish list. A
> negative envelope is a state with a name and a sentence, not an error,
> and a six-month chain proves the deficit travels as far as a surplus
> would.
>
> **Carrying forward is per category and opt-in**, with the control
> beside it: without the flag, last month's leftover goes back into the
> pot to be assigned again rather than into the envelope. That is the
> right behaviour for a bus pass and the wrong one for a holiday fund,
> which is why it is a decision per category rather than a setting.
>
> **A category spent in with nothing assigned to it gets an envelope
> anyway**, and shows as overspent. Leaving it off the screen would hide
> exactly what zero-based budgeting exists to show: money left an envelope
> that had none in it.
>
> **Still to wire up:** the same gap as S27. `ui/views/figures.py` has its
> own `Assignment`, `Envelope` and `rollover_into`, written for S47 before
> this package existed and documented there as waiting for it; the two now
> compute the same thing two ways. Lifting the screen onto `chain` is a
> change to S47's file and belongs to whoever owns that wiring. Nothing
> persists an assignment either - the `budget` table holds the cap and its
> rollover flag, which is what this reads, but an envelope edited on
> screen has nowhere to go until S07 and S03 give it one.

**Depends:** S27
**Files:** `core/envelopes.py`, `tests/unit/test_envelopes.py`
**Build:** Zero-based assignment — income assigned to categories, with an unassigned remainder that must reach zero. Rollover of surplus or deficit into the next period, per category, with a full recalculation chain when a past month changes.
**Done when:** Assigned plus unassigned always equals income; changing a past month correctly cascades through every later month.
**Tests:** Assignment arithmetic; a negative envelope; a twelve-month rollover chain; editing month 3 and verifying months 4–12.
**Out of scope:** UI.

### S29 — Sinking funds and goals
> **Done.** `core/goals.py`, `tests/unit/test_goals.py`, 64 tests, 41/41
> mutations caught. The acceptance criterion holds for all five cadences
> and for a fund started mid-cycle, against figures worked out on paper.
>
> **Counting the months is the whole of the hard part**, and it is
> counted one way everywhere: a month counts if it *ends* on or before
> the day the money is wanted. A bill due on 1 June can be saved for in
> March, April and May - June is no use, the money is wanted before the
> month is out - and one due on 30 June can be saved for in June as well.
> Eight cases pin that rule, including both sides of the month-end
> boundary and a date already past.
>
> **The mid-cycle start needs no special case**, which is the point of
> getting the month count right: 2,400 a year started in August has five
> months to find it rather than twelve, so each one is 480 instead of 200,
> and that falls straight out of the same function.
>
> **Rounding goes up.** 1,000 over three months is 333.34, because saving
> 333.33 leaves you an agora short on the day and short is short; the test
> adds the three contributions back up to prove they reach the target.
>
> **A fund out of months says the money is wanted now** rather than
> dividing by nothing or showing the whole sum as though it were a monthly
> figure, either of which would be a lie that costs real money.
>
> **"Unreachable" is only meaningful against a stated ceiling.** Any
> target is reachable if you will find the money, so a goal carries the
> most you are prepared to put aside, and one without that number is never
> called impossible. Both are tested, side by side.
>
> **A paid fund starts again empty.** Keeping the leftover would make the
> next cycle quietly cheaper than it is, which is how a fund drifts out of
> true.
>
> **One guard was deleted.** `Goal.is_reachable` short-circuited on a met
> goal, and a met goal needs nothing a month, which is within any ceiling
> - indistinguishable from no check.
>
> **Still to wire up:** nothing calls this. `commitments` is the figure a
> budget screen wants and S27's `Summary` does not know about it; there is
> no table for a fund or a goal either, so neither survives a restart -
> S03 owns the schema and S07 the repository.

**Depends:** S27
**Files:** `core/goals.py`, `tests/unit/test_goals.py`
**Build:** Sinking funds for irregular bills — required monthly contribution from target, due date and cadence. Savings goals with target and date, reporting ahead or behind.
**Done when:** Required contribution is correct for monthly, bi-monthly and annual cadences, including a fund started mid-cycle.
**Tests:** Each cadence; a mid-cycle start; a goal already met; a goal that is unreachable by its date.
**Out of scope:** UI.

### S30 — Recurring and subscription detection
> **Done.** `core/recurring.py`, `tests/unit/test_recurring.py`, 81 tests,
> 45/45 mutations caught.
>
> **The rhythm is counted in months, not in days**, and that single
> decision is the acceptance criterion. A bill paid on 31 January and 28
> February is 28 days apart and one month apart, and only one of those is
> the truth about it. Day arithmetic turns every February into evidence
> of irregularity and - the failure the plan names - makes a bi-monthly
> electricity bill look like a monthly one missing every other month. The
> test asserts both halves: the cadence comes out bi-monthly *and*
> `missed()` is empty, with a control showing the eight-month span that
> a monthly reading would have to explain away.
>
> **Three occurrences, not two.** Two charges from one shop a month apart
> happens to every household several times a month, and forecasting it
> would fill the calendar with ghosts.
>
> **The rhythm alone is not enough, so the amount has to be steady.**
> Three supermarket trips on the 3rd, the 1st and the 6th keep a perfect
> monthly rhythm; only the amounts say they are not a subscription. So
> prices are grouped into levels - runs agreeing within a tenth of the
> larger - and a series is accepted when it has no more levels than half
> its occurrences. A subscription that went up once passes; a shop
> charging differently every visit does not. The test asserts the rhythm
> passing *and* the series being rejected, so it cannot pass by the
> rhythm check doing the work.
>
> **A level is measured from the charge that opened it**, not from the
> one before: 100, 109, 118 is two levels, because otherwise a tenth at a
> time ratchets anywhere. Rises are measured between consecutive levels
> for the same reason - 34.90 to 39.90 is the rise somebody was told
> about.
>
> **A missed occurrence is reported, never interpolated**, and a gap big
> enough to break the rhythm means no series is claimed at all rather than
> a series with holes invented in it.
>
> **A rejection says why.** "Why is my Netflix not showing up" is a
> question this will be asked, and a detector that can only say yes is
> very hard to argue with.
>
> **One guard was deleted.** `classify` returned early when the gap was
> not a known cadence, and the variable was already `None` at that point
> and returned below - indistinguishable from no check.
>
> **Still to wire up:** nothing calls this. S31's forecast is its first
> real customer and S33's price-rise alert its second. Nothing is stored
> either: a series is recomputed from the ledger each time, which is
> correct but means a person cannot dismiss one or mark it cancelled by
> hand - that needs a table, and S03 owns the schema.

**Depends:** S19
**Files:** `core/recurring.py`, `tests/unit/test_recurring.py`
**Build:** Detect repeating charges by merchant and rhythm — monthly, bi-monthly, quarterly, annual — tolerating a few days of drift and small amount changes. Report cadence, current amount, amount history and next expected date. Flag price rises and missed occurrences.
**Done when:** A bi-monthly electricity bill is recognised as bi-monthly, not as an irregular monthly one.
**Tests:** Each cadence; date drift; a price rise; a cancelled subscription; a coincidental repeat that must not be classified as recurring.
**Out of scope:** Alert delivery (S33).

### S31 — Forecast and safe-to-spend
> **Done.** `core/forecast.py`, `tests/unit/test_forecast.py`, 40 tests,
> 37/37 mutations caught. The acceptance criterion holds: a March worked
> out on paper in the test's own docstring - 8,400 opening, rent, a card
> debit, a subscription and a salary - comes out at 17,650.10 to the
> agora, and the balance on each of six days matches the same
> arithmetic.
>
> **Everything is an `Expected`, whatever it came from.** A card debit, a
> subscription, a salary and a one-off somebody typed are one shape with
> a label and a kind, so there is one running total and one place for the
> arithmetic to be wrong. That is what makes a hand-worked scenario worth
> writing down.
>
> **Money out on payday counts; money in that day does not.** Nobody
> knows which the bank posts first, so the outgoing is counted and the
> incoming is not, and the same rule orders items within a day - a
> running balance that dips and recovers has still dipped. Both have
> tests, including the collision case where rent and salary land together.
>
> **The worst day is reported, not only the last one.** The worked month
> ends at 17,650 and goes 349.90 under on the 12th, and a forecast that
> only gave the closing figure would be cheerful about it.
>
> **The forecast does not invent income.** S30 detects repeating charges;
> recognising a salary needs the income categories, which belong further
> up, and a forecast that guessed would be wrong in the direction that
> costs money. So income is passed in, defaulting to `LIKELY` - and
> `Forecast.certain` is then deliberately the pessimistic view: the same
> arithmetic over the settled items only, so the two can never disagree
> about anything except what was included. A caller sure of a salary says
> so.
>
> **The day before and the day after a charge date** is one test pair
> that catches an off-by-one in every window at once. On the 9th the debit
> is ahead of you; on the 11th the balance is 3,200 lower and the
> commitment is gone - and safe-to-spend is the same number both times,
> which is asserted directly as the property the pair is really about.
>
> **A cancelled subscription is not forecast**, because carrying a gym
> membership somebody left last spring is the commonest way a forecast
> goes quietly wrong; a merely overdue one is kept, because a late bill
> is still a bill.
>
> **Still to wire up:** nothing calls this, and the opening balance is a
> parameter rather than something read from the accounts - a caller in
> `services/` has to supply it from `AccountRepository.balance`. Standing
> orders and scheduled one-offs have no table, so they can only be passed
> in; S03 owns that schema. S32's calendar is the next thing to build on
> it, and `closing` is the figure its running balance has to agree with.

**Depends:** S25, S30
**Files:** `core/forecast.py`, `tests/unit/test_forecast.py`
**Build:** Projected end-of-month balance from current balances, expected income, standing orders, scheduled items and accrued card charges not yet debited. Safe-to-spend: what remains after everything committed before the next income date.
**Done when:** A hand-worked scenario in the test matches to the agora.
**Tests:** The worked scenario; a month with two card debits; a month with no income; the day before and the day after a charge date.
**Out of scope:** Display.

### S32 — Financial calendar
> **Done.** `core/calendar.py`, `tests/unit/test_calendar.py`, 46 tests,
> 36/36 mutations caught.
>
> **The acceptance criterion is an identity and is tested as one.** The
> last day's closing balance equals `Forecast.closing` - not "equals
> 17,650.10", which would pass even if the two had drifted together -
> over five different opening balances including a negative one and an
> empty month. It holds by construction because the calendar is a view of
> the forecast rather than a second calculation: the running balance is
> the cumulative sum of the same items, and a separate test asserts each
> day opens where the last one closed.
>
> **A day that dips and recovers has still dipped.** Rent, the car and
> the phone on the same date as the salary close the day at 17,350 and
> take the balance 650 under on the way - and the overdraft fee is
> charged on the dip. So `is_negative` reads the lowest point, not the
> close, and the test asserts the day ends in the black so that it cannot
> pass on a day that was simply under all along. The same rule makes the
> 28th a negative day in the thin month: the morning was spent overdrawn
> even though payday fixed it by the evening.
>
> **Every day exists, including the empty ones.** That is what makes a
> grid possible and what a person scrolls looking for the first day in
> red. In the grid `None` means "outside the window" and never "nothing
> happened" - an empty `Day` already means the second, and a test asserts
> the difference.
>
> **The span is bounded.** `MAX_DAYS` refuses three years of calendar
> rather than looping; a bad `until` should raise instead of exhausting
> the machine.
>
> **Note on the name.** `fintrack.core.calendar` shadows nothing:
> imports here are absolute, so `core/dates.py` still gets the standard
> library's `calendar` when it asks for it, and the layering and date
> suites were run to confirm it.
>
> **Still to wire up:** nothing calls this. `ui/views/calendar.py` has its
> own `DayItem`, `Day` and `calendar_days`, written for S47 before this
> package existed and documented there as waiting for it - the same gap
> as S27 and S28, and the same reason it is not closed here. The grid and
> the weekday names are duplicated between the two as well.

**Depends:** S31
**Files:** `core/calendar.py`, `tests/unit/test_calendar.py`
**Build:** Day-by-day list of expected outgoings and incomings with a running projected balance, flagging days that would go negative.
**Done when:** The running balance on the last day equals the forecast from S31 exactly.
**Tests:** Consistency with S31; a negative day correctly flagged; several items on one day; month boundaries.
**Out of scope:** The calendar view.

### S33 — Alerts
> **Done.** `core/alerts.py`, `services/alert_service.py`,
> `tests/unit/test_alerts.py`, 67 tests, 75/75 mutations caught (50 over
> the core module and 25 over the service). Every kind fires on its
> fixture and stays quiet on a near-miss.
>
> **The near-miss is the point of each pair.** An alerts system's only
> failure that matters is crying wolf: a screen with eleven orange badges
> is a screen nobody reads, and after a fortnight of that the real
> warning arrives somewhere the person has stopped looking. So the quiet
> cases here are each one condition from a loud one - 79 % of a budget, a
> second charge for a different amount, two identical charges a day
> outside the window, a credit from a shop you use, a gym membership
> cancelled months ago - and the test for 79 % is taken on the last day
> of the month so that the pace rule has nothing to say either.
>
> **Unusual is judged against the merchant, never the ledger.** 900 at the
> supermarket is a Friday and 900 at the newsagent is a mistake, and the
> test puts both in front of the rule. The usual amount is a median
> rather than a mean, and a charge is compared against the *others* and
> not itself - two tests that each hide the next big charge when they are
> got wrong.
>
> **Every alert carries a cause that names the problem, not the moment.**
> Two sweeps over one ledger produce identical causes, which is what
> makes dismissal possible at all; a duplicate's cause sorts its two row
> hashes so it does not depend on the order the ledger arrived in; and
> two categories over budget are two causes, or dismissing one would
> silence the other.
>
> **Dismissal is per occurrence.** Dismissing "the supermarket charged
> twice on the 3rd" must not silence the next duplicate, and the test
> dismisses one of three and checks the other two remain. A snooze is the
> same record with a date in it rather than a second mechanism, so there
> is one answer to "is this hidden".
>
> **One threshold was deleted.** `price_rise_alerts` had a "too small to
> mention" percentage, and a test showed it could never fire: S30 only
> splits a price into levels when two charges differ by more than a
> tenth, so every rise reaching the function is already more than that. A
> second threshold below the first is a dial nothing can turn. The claim
> is now a test - 100 to 111 is one price, 100 to 112 is two.
>
> **Storage is a protocol with one in-memory implementation.** A
> dismissal lasts as long as the window is open. The protocol is what a
> durable store will have to satisfy; the table belongs to S03 and the
> repository to S07, and writing half of one here would have been worse
> than the gap.
>
> **Still to wire up:** nothing calls the sweep. `Sweep` takes each
> source as a parameter rather than reading them, so a caller in
> `services/` has to assemble caps, transactions, recurring series,
> reconciliations and the forecast itself. The unparsed-row counts come
> from an import batch and nothing hands them over yet.

**Depends:** S18, S28, S30, S31
**Files:** `core/alerts.py`, `services/alert_service.py`, `tests/unit/test_alerts.py`
**Build:** Generate alerts for budget thresholds (80 %, 100 %, projected overrun), duplicate charges, subscription price rises, unusual transactions relative to that merchant's own history, an expected payment that did not arrive, reconciliation gaps and unparsed rows. Each alert has a kind, severity, explanation, the amount involved and a resolving action. Dismiss and snooze are remembered.
**Done when:** Every alert kind fires on its fixture and does not fire on a near-miss.
**Tests:** One positive and one negative case per kind; dismissal persistence; no duplicate alerts for one cause.
**Out of scope:** The alerts screen.

---

## Phase 5 — Reporting

### S34 — Aggregation engine
> **Done.** `core/reports.py`, `services/report_service.py`,
> `tests/unit/test_reports.py`, 85 tests, 63/63 mutations caught (43 over
> the core module and 20 over the service).
>
> **The acceptance criterion is checked automatically.** One awkward
> ledger is parametrised across all six groupings and both date bases -
> twelve reports - and each is asked to prove itself from its own rows
> with `Report.adds_up`. A control hands a report a line one shekel out
> and watches it say no. A report that only proved itself for categories
> would be the usual kind of report.
>
> **Six groupings, one walk.** Category, merchant, tag, account, profile
> and period are the same operation with a different key, and writing
> them separately would give six slightly different answers to the
> questions they share - what a split contributes, what a transfer counts
> as, where a refund lands - which is how two screens come to disagree.
>
> **The date basis is a parameter, not a default with an exception.** A
> card bought on 20 November and debited on 10 December is in November on
> one basis and December on the other, and both answers are asserted:
> that they merely *differ* would also be satisfied by a report that lost
> the row.
>
> **`is_exclusive` is a question about the money, not the rows.** A split
> row appears in two lines with its amount divided between them, so the
> total still equals the ledger; a row with two tags appears in two lines
> at its full amount, and the total is then double-counting. Only the
> second makes printing a total dishonest. Defining it by row counts -
> which was the first attempt - called a perfectly honest split report
> non-exclusive, so `Report.ledger` now re-sums the distinct rows and
> `is_exclusive` compares the two.
>
> **A refund is re-attributed, not subtracted.** The credit's money is
> handed to the charge's key before grouping, which for a merchant or an
> account report is where it already was - tested, because a rule that
> only worked for categories would be a special case pretending to be a
> rule - and for a category report is the whole point. The drill-down
> shows both rows, so a person clicking a netted zero can see why.
>
> **The service fetches and nothing else.** Rows in pages with a cap that
> refuses rather than truncates, the names to show, and the category
> kinds that keep a salary from being read as a refund. Its tests run
> against a real database rather than a stub, because the two things it
> does that core cannot - asking the right question of the filter and
> paging the answer - are exactly what a stub would be written to agree
> with. A page size of two over eight rows is asserted to give the same
> answer as one page.
>
> **Still to wire up:** the transfer exclusion is proved against the core
> and, in the service, asserted on the filter it builds rather than on a
> stocked database: `txn.transfer_id` has a foreign key to a `transfer`
> table that no repository writes yet. S07 owns that. Nothing calls the
> service either - S34 is what S35's net worth and the charts in S46 are
> meant to be built on.

**Depends:** S22, S23, S24
**Files:** `core/reports.py`, `services/report_service.py`, `tests/unit/test_reports.py`
**Build:** Group transactions by category, merchant, tag, account, profile or period, over any range, **by purchase date or charge date as a parameter**. Split portions attributed correctly; transfers excluded; refunds netted.
**Done when:** Every total equals the sum of the drill-down rows behind it, asserted automatically.
**Tests:** Totals-match-details as a property test; purchase vs charge date giving different and correct answers; splits; transfers excluded; empty periods.
**Out of scope:** Charts.

### S35 — Net worth and balance sheet
> **Done.** `core/networth.py`, `tests/unit/test_networth.py`, 48 tests,
> 37/37 mutations caught. The acceptance criterion holds at every
> sampled point of a year, not at one.
>
> **The sign of an account comes from its kind, never from its
> balance.** A current account 500 overdrawn is still an asset account
> holding a negative number, and a card in credit is still a card - both
> tested, because reading the sign instead would move an account across
> the sheet the moment it crossed zero, and a balance sheet that
> reshuffles itself is not one. `net_worth == assets - liabilities` is
> then true by construction, because the two are filtered sums of one
> list rather than figures kept in step.
>
> **Instalments are a liability the accounts do not show.** A sofa with
> four payments left is money owed; the card balance only knows about
> the instalments already charged. Leaving them out makes a household
> look better off than it is at exactly the moment it is not, so what
> remains on every open plan is a line of its own - on the sheet and in
> the history, both tested.
>
> **An account contributes nothing before it existed.** A history that
> carried this month's savings back through last year would show a jump
> on the day it was opened and a flat line before it, and both halves of
> that are fiction. Closed accounts are kept by default, because a sheet
> for last March has to show the account that was open last March.
>
> **Each point of the history is a whole balance sheet**, not a running
> sum, so editing a past transaction moves every later point with
> nothing to invalidate - the same shape as S28's rollover chain, and
> asserted the same way.
>
> **Two pieces were deleted.** `installments_owed` skipped settled plans,
> and `remaining_at` already reports nothing owed on one. And this module
> has no `adds_up`, unlike S34's `Report`: there, a `Line` stores an
> amount beside the parts it came from and can disagree with them, while
> here assets, liabilities, net worth and the lines all come out of
> `holdings` in one pass, so the check would have been a tautology - a
> test that cannot fail, dressed as a guarantee. What is asserted
> instead is that changing a line moves the total by the same amount.
>
> **Still to wire up:** nothing calls this, and the balances come from
> the ledger rather than from `AccountRepository.balance` - a caller in
> `services/` has to supply the accounts and rows. Property and
> investment values are whatever the account's opening balance says;
> S37 owns holdings and prices, and S36 owns a mortgage's real
> amortised balance rather than the one figure an account carries.

**Depends:** S34
**Files:** `core/networth.py`, `tests/unit/test_networth.py`
**Build:** Assets and liabilities at a point in time, including open installment liabilities, and net worth history over a range.
**Done when:** Net worth equals assets minus liabilities at every sampled point.
**Tests:** A worked balance sheet; history across an account opening and closing; installment liabilities included.
**Out of scope:** Loans (S36), investments (S37).

### S36 — Loans and mortgages
> **Built, not accepted.** `core/loans.py`, `tests/unit/test_loans.py`,
> 116 tests, 52/52 mutations caught - and the plan's own condition for
> accepting this package is that a schedule has been checked against a
> real lender statement. **That has not been done.** No statement was
> available and none may go in the repository, so the figures here
> should be treated as unverified until somebody holds one next to
> them. This note stays until they do.
>
> What stands in for it meanwhile:
>
> * **Published figures.** The closed-form payment is asserted against
>   four a reader can look up - 100,000 at 6 % over 30 years is 599.55,
>   200,000 at 5 % over 30 years is 1,073.64, 1,000,000 at 4 % over 25
>   years is 5,278.37, 1,000,000 at 3 % over 30 years is 4,216.04.
> * **A loan worked out on paper.** 1,200 at 12 % over two months, every
>   line of it in the test file's own comment, including the last
>   payment of 609.02 that absorbs the agora the rounding left.
> * **Three invariants over eight tracks**, covering both methods, a
>   rate of nothing, two rate changes and a moving index: principal
>   repaid equals principal borrowed plus indexation, the last closing
>   balance is exactly zero, and every payment is its own interest plus
>   its own principal.
>
> **The payment is held level and recomputed only when something
> changes it** - the first month, a rate that moved, an indexation.
> Recomputing it every month on a balance rounded to the agora made it
> wobble by an agora either way; harmless arithmetically, and not what a
> statement shows. A test caught that, which is the clearest evidence so
> far that this is the package the plan warned about.
>
> **Linkage multiplies the debt, it does not add interest.** A linked
> track's balance is restated by the step between two index readings -
> from where the balance *is*, not from the original principal, or
> indexation would be charged on money already repaid - and that
> restatement is its own line on the payment, because it is neither
> interest nor principal.
>
> **A mortgage is its tracks, not a blended rate.** The monthly payment
> is their sum and it changes as each one finishes, which a single
> blended model cannot show.
>
> **Repaying early is modelled as two real schedules**, not as a
> schedule against a formula: the payments before the lump are kept
> exactly as they were. Shortening the term saves more than lowering the
> payment, and both are offered because the choice is real.
>
> **One guard was deleted and one private function was promoted.**
> `_restate` short-circuited a month with no new reading, which the
> arithmetic below it already handled. And `_months_to_clear` was
> unreachable through `repay_early`, so rather than delete its bounds it
> became public `months_to_clear` - "how long would this take at this
> payment" is a real question, and S38's what-if screen will ask it.
>
> **Still to wire up:** nothing calls this, and no track is stored - the
> schema has no table for a mortgage track, its rate history or its
> index readings, which is S03's. Until then a track is built in memory
> from figures somebody types. S35's balance sheet carries a loan
> account's single balance rather than the amortised one this computes.

**Depends:** S02, S03
**Files:** `core/loans.py`, `tests/unit/test_loans.py`
**Build:** Multi-track mortgages — prime, fixed unlinked, fixed CPI-linked, variable — each with its own rate, term and amortization schedule. Monthly payment split into principal and interest. CPI-linked tracks adjusted by index values. Early repayment modelling against total interest and end date.
**Done when:** A schedule matches a real lender statement to the agora. **Verify against an actual statement before this package is accepted** — this is intricate and the most likely place for a silent error.
**Tests:** Standard amortization against known values; a CPI-linked track with rising and falling index; a lump-sum repayment; a rate change on a variable track.
**Out of scope:** UI.

### S37 — Investments
> **Done.** `core/investments.py`, `tests/unit/test_investments.py`,
> 73 tests, 49/49 mutations caught. Both acceptance criteria are tested
> as properties rather than on one example: gain equals value less cost
> basis over every holding in a portfolio built to be awkward, and
> allocation sums to exactly 100.00 over seven splits chosen because
> rounding each share on its own gets them wrong.
>
> **A holding with no price is `None`, never zero**, and that
> distinction is the whole reason this module looks the way it does in
> an application that will not fetch a price. Reporting an unpriced
> holding as worth nothing understates a portfolio silently by however
> much it is worth, so `Portfolio.unpriced` names them and
> `is_complete` says whether the total can be trusted.
>
> **Allocation is apportioned by largest remainder over basis points.**
> Six percentages rounded to two places come to 99.99 about half the
> time, and a pie chart whose slices do not meet makes a person doubt
> everything else on the screen. The leftovers go to whoever was
> rounded down hardest, which a test pins against the order of the
> list.
>
> **Cost basis is averaged and a partial sale takes its share of the
> average.** That is what an Israeli fund statement does, and choosing
> a lot is a tax decision this application is not qualified to make -
> getting it wrong would put a figure in front of somebody that their
> accountant would have to undo. Fees are part of the cost basis, both
> ways round: they raise what a purchase cost and lower what a sale
> made.
>
> **The Israeli vehicles are kinds, not a text field.** A keren
> hishtalmut is liquid six years after its *first* deposit and three if
> it is drawn for training; a gemel le'hashkaa is liquid whenever you
> will pay the tax; a pension's date is a retirement age, which is a
> fact about the person rather than the fund, so this module answers
> `None` and refuses to call it liquid. `liquid_value` is then the
> figure that matters in an emergency, and a long way below the
> portfolio total for most households.
>
> **Three pieces were deleted and one check added in their place.**
> Guards for a sold-out holding and a holding never sold were both
> arithmetic that already came to nothing; the first was only defending
> against selling more than was bought, which is now refused outright
> with a message naming both numbers.
>
> **Still to wire up:** nothing calls this and nothing stores it. There
> is no table for a holding, a lot, a sale or a price, so a portfolio
> is built in memory from figures somebody types - S03 owns the schema.
> S35's balance sheet values an investment account by its opening
> balance rather than by the holdings in it, which is the join to make
> once both have somewhere to live. Prices stay manual on purpose:
> docs/DESIGN.md's privacy claim is that nothing leaves the machine,
> and a price feed is a network call.

**Depends:** S35
**Files:** `core/investments.py`, `tests/unit/test_investments.py`
**Build:** Holdings with units and cost basis, manually entered prices, unrealised gain, allocation. Israeli vehicles — keren hishtalmut with its liquidity date, gemel le'hashkaa, pension — as first-class kinds.
**Done when:** Gain equals value minus cost basis for every holding; allocation sums to 100 %.
**Tests:** Multiple purchases averaging cost basis; a partial sale; a holding with no price yet; the liquidity-date calculation.
**Out of scope:** Fetching prices — the app never does this automatically.

### S38 — What-if simulator
> **Done.** `core/simulate.py`, `tests/unit/test_simulate.py`, 66 tests,
> 46/46 mutations caught.
>
> **Every result is a range.** Three runs - the assumed return, and it
> less and plus the spread - come back as one band per year, and the
> single figure a screen will want is a property of the band rather
> than a second calculation that could differ from it. The band has no
> width at the start, because nothing has happened yet for an
> assumption to be wrong about, and widens every year after.
>
> **The null case is the same arithmetic with zeros in it**, not a
> special path: 10,000 to start and 400 a month for ten years at no
> return is 58,000, which anybody can check. Every lever is then
> measured against a run of the same simulator rather than against a
> figure, and each has a size as well as a direction - cutting 500 a
> month for ten years is exactly 60,000, because direction alone would
> pass on a simulator that moved everything a shekel the right way.
>
> **Compounding is checked against the closed form, derived in the
> test.** The future value of an annuity and of a lump both have
> formulas, and computing them there is a real second opinion rather
> than running the code twice. They differ by a few agorot over 360
> months because the simulation rounds to the agora monthly and the
> formula does not; the tolerance is a shekel in eight hundred
> thousand, and that ratio is itself asserted.
>
> **A lump sum comes from somewhere**, and getting that wrong was the
> one real defect this package produced. The first attempt rebuilt the
> repaid track as a shortened `Track` with its full principal, which
> left the debt untouched and *raised* the payment - early repayment
> came out as a bad idea. The schedules now come straight from S36's
> `repay_early`, which already holds the payments before the lump, the
> smaller balance after it and the earlier end date; reconstructing
> them here was a second answer to a question that already had one.
> The lump leaves the invested pot in the month it is paid, so net
> worth is unchanged that day and better every month after - tested on
> all three of pot, debt and net worth at once.
>
> **There is no "save more" lever that takes from nothing.** You cannot
> save more without earning more or spending less, so what there is
> instead is how much of the surplus is invested rather than left in
> the current account: 400 a month left in cash for ten years is
> 48,000 and not an agora more, whatever the market did. A *deficit*
> comes out of the invested pot in full rather than being shared,
> because a household short this month does not sell three quarters of
> the shortfall and overdraw for the rest.
>
> **Everything is nominal unless inflation is set.** A figure in
> today's shekels and one in 2056 shekels are different numbers, and
> the assumption defaults to zero so that a caller has to decide rather
> than inherit a silent answer.
>
> **One short-circuit was deleted:** `_share` returned early for a
> share of nothing, which the multiplication below already handled.
>
> **Still to wire up:** nothing calls this, and a `Position` is
> assembled by hand - S35's balance sheet is where `invested`, `cash`
> and the mortgage should come from, and S34's reports are where the
> monthly income and spending should. Those joins need a caller in
> `services/`, which belongs with the screen that will use it.

**Depends:** S35, S36
**Files:** `core/simulate.py`, `tests/unit/test_simulate.py`
**Build:** Project 1–30 years from current net worth, income, spending and loan schedules, with levers for cutting a category, changing savings, a salary change, a different mortgage strategy and an assumed return. **Returns a range, not a single figure.**
**Done when:** A zero-change simulation reproduces current trajectory; each lever moves the result in the correct direction by a verifiable amount.
**Tests:** The null case; each lever independently; compounding over 30 years against hand-computed values.
**Out of scope:** UI.

---

## Phase 6 — The application

### S39 — Design system
> **Done.** `ui/theme/tokens.py`, `ui/theme/qss.py`, `ui/theme/__init__.py`,
> `tests/ui/test_theme.py`, 42 tests. All three acceptance criteria hold, though one of them
> had to be rebuilt once it was clear the test could not fail.
>
> **The validity test as planned could not have failed, and the control is what found it.**
> `QApplication.setStyleSheet` never complains about anything: not an unterminated rule, not a
> selector of three exclamation marks, not prose. Only the widget-level call reports a parse
> failure, so the test moved to a widget. A second test is the stronger one anyway: it renders
> a real window and reads the page colour back out of the image, because a stylesheet can parse
> perfectly and still apply to nothing if a selector names a class no widget has.
>
> **The hex-literal guard catches three leaks, not one.** The plan says grep for hex literals,
> and a widget calling `setStyleSheet("background: red")` has no hex in it at all. So the scan
> walks the syntax tree of every file in `ui/` outside this package looking for hex colours,
> `Npx` sizes, and any stylesheet written in place - and skips docstrings, because a docstring
> naming a colour is prose and a guard that cannot tell the difference is one people switch
> off. It has a control: a sample that definitely offends, which it has to catch completely.
> Today `ui/` is almost empty, so without that control a broken scanner and a clean interface
> would look identical from here.
>
> **Qt's stylesheet language is a subset of CSS, and two gaps shaped the design.** `box-shadow`
> does not exist - emitting it costs a parse warning and produces no shadow - so the one
> elevation in the system is a token that widgets apply with `QGraphicsDropShadowEffect`. And
> `font-family` is set on the application font rather than in the stylesheet, because Hebrew
> fallback is a *list* that Qt walks glyph by glyph, which is `QFont.setFamilies` and not
> anything a stylesheet declaration does reliably.
>
> **The type scale is pixels, which DESIGN.md does not say.** Its table gives bare numbers, and
> read as points a 14 body would be half again the size the word "dense" implies, with the whole
> scale then moving with whatever DPI the screen reports.
>
> **A theme switch moves the palette as well as the stylesheet.** Qt draws some things from
> `QPalette` regardless of QSS, so setting only the sheet leaves parts of the interface in the
> theme before it - the half-switched state that is hardest to notice and hardest to find.
>
> **Eight series slots and no ninth.** `series_color` raises past the eighth rather than
> wrapping, because a wrapped slot 9 comes back as slot 1's blue and puts two categories in one
> colour with nothing on screen to say which is which. The chart rules that are numbers -
> eight slots, three for scatter - are tokens here so that S48 has nothing to hard-code.
>
> **One overlap in the source design, found by a test that was wrong about it.** `#191919` is
> the dark theme's surface and also the light theme's ink, so "no colour of the other theme
> appears in this stylesheet" is false of a perfectly correct sheet. The test compares the
> colours that are genuinely exclusive to one theme, and pins the overlap so the next person
> does not rediscover it as a bug.
>
> **Found by CI, on Windows only, and it was a real weakness.** Both Windows jobs failed while
> both Linux jobs passed, because Qt's offscreen platform plugin on Windows enumerates no fonts
> at all - not a short list, zero, and no family name resolves - while the Linux one still goes
> through fontconfig. The test that asserted the machine could draw Hebrew was the visible
> casualty, but the code was wrong too: filtering the preferred stack against an empty database
> threw away Segoe UI and left the application asking for a generic sans on a machine that has
> it installed and working. An unanswered database now yields the whole platform stack
> unfiltered, since naming a family that does not exist costs nothing - Qt falls through to the
> next one. `FontChoice.verified` keeps "no Hebrew font on this machine", which is worth telling
> a user about, apart from "the database did not answer", which is not.
>
> **Open gap: nothing uses any of this yet.** No screen exists, so the guard currently scans
> files that contain nothing but a docstring. It becomes load-bearing with S40, and the control
> is what keeps it honest until then.
>
> Thirty guards were checked by breaking them, and all thirty were caught.

**Depends:** S01
**Files:** `ui/theme/tokens.py`, `ui/theme/qss.py`, `ui/theme/__init__.py`, `tests/ui/test_theme.py`
**Build:** Every token from DESIGN.md §6 as Python constants, compiled into QSS for light and dark. A theme switch that repaints live. Font loading with a Hebrew-capable fallback.
**Done when:** No colour or pixel literal exists anywhere in `ui/` outside this package — enforced by a test that greps for hex literals.
**Tests:** The hex-literal guard; both themes produce valid QSS; switching themes does not leak styles.
**Out of scope:** Any screen.

### S40 — Reusable widgets
> **Done.** `ui/widgets/` - `money.py`, `chips.py`, `meters.py`, `feedback.py`, `dates.py`,
> `table.py` - and `tests/ui/test_widgets.py`, 129 tests. All eleven components from
> DESIGN.md section 6, each rendering in both themes and both directions, which is 44 of
> those tests on its own.
>
> **The S39 guard held, and that is the result worth reporting.** Eleven widgets, and not one
> of them needed a colour, a pixel value or a stylesheet written in place. The one case that
> looked like it would break the rule - a category chip whose dot colour is the user's own
> choice and arrives at runtime - is painted rather than styled, which is better anyway: a
> per-instance stylesheet is exactly what a theme switch fails to repaint.
>
> **A half-typed amount could silently become a different amount.** `Money.parse` strips every
> thousands separator before reading the number, which is right for a file whose template
> already said what the separators are. For a person mid-keystroke it is not: half of
> `1,234.50` is `1,2`, and stripped of its comma that is twelve shekels, so tabbing away at
> that moment stored twelve. The field now refuses grouping that does not group, and leaves
> text with no comma in it entirely alone. Found by a test that asserted the behaviour the
> docstring promised and got the behaviour the code had.
>
> **A ledger table sorted amounts as text.** `-14.00` sorts before `-212.40`, because that is
> the order those two strings are in, so a user sorting by amount to find their largest expense
> was shown their smallest. The sort proxy now prefers a sort key the model supplies - agorot
> for money, an ISO date for dates - and falls back to Qt's own comparison, which is correct
> for text. Also found by a test, written expecting the obvious thing.
>
> **Hebrew has no digits.** The plan asks the money field to accept them, and Hebrew numerals
> are letters: no keyboard and no statement produces them for an amount. The digit problem that
> is real in Israel is the Arabic one, and Arabic-Indic digits do not survive
> `unicodedata.normalize` either, so the field translates them before parsing.
>
> **Mirroring is checked as geometry, not as pixels.** Two widgets paint rather than lay out -
> the chip's dot and the meter's target tick - and both return where they draw. An off-by-one
> in a mirrored coordinate is invisible in a screenshot and obvious in a number, and the
> platform CI runs on cannot reliably draw text at all.
>
> **One change outside this package, named rather than made quietly.** `pyproject.toml` now
> ignores N802 under `fintrack/ui/`: Qt's virtual methods are `paintEvent`, `sizeHint`,
> `lessThan` and `enterEvent`, and they cannot be renamed without ceasing to be overrides.
>
> **Smaller decisions that are load-bearing.** A toast stops its clock while the pointer is
> over it, because one that expires under the hand reaching for Undo has turned an undo back
> into a confirm. An empty money field means nothing rather than zero, since a budget of
> nothing is not a budget of zero. A badge below 60% confidence calls itself a guess, because
> `learned 41%` reads as a fact with a number beside it. The last visible column cannot be
> hidden, since the chooser lives on the header that would go with it.
>
> **Open gap: the check beside a chosen date range is a glyph, not a 16 px icon.** There is no
> icon set in this package; `tokens.CHECK_SIZE` is the slot it moves into when there is one.
> What holds today is that the selection is marked by something other than colour.
>
> Thirty-nine mutations, thirty-eight caught. The one survivor was equivalent: `add_months`
> works out the month arithmetically and clamps only the day, so the `.replace(day=1)` guarding
> "last month" against the 31st could never change an answer. It was removed rather than
> tested.
>
> **Amendment, found while building S42: the card surface has never rendered.**
> The stylesheet rule is `QFrame[role="card"]`, and `Toast` and `StatTile` are plain
> `QWidget`s that set `role="card"`. A QSS class selector does not match a base class,
> and an unstyled `QWidget` does not paint a stylesheet background at all, so both
> have been drawing the page colour with no surface, no hairline and no radius -
> confirmed by sampling the pixel, which reads `#f9f9f9` where `#ffffff` was intended.
> The toast shown after an import is therefore flat against the page. The same mistake
> is in S43's `ReconciliationBanner` and `FileRow`.
>
> **Fixed.** All four are `QFrame`s now, which is the whole change. Widening the
> selector would not have been enough on its own: a plain `QWidget` does not paint a
> stylesheet background whatever the rule says. Six guards were added and each was
> checked by putting the class back - `Toast` and `StatTile` here, the two S43
> widgets in `tests/ui/test_import_wizard.py`, the unlock card in
> `tests/ui/test_unlock.py`, and in `tests/ui/test_theme.py` a card beside a plain
> widget carrying the same property, which is the control that says why the class
> matters. That last one sits next to a test whose docstring had already named this
> exact failure - "a stylesheet can parse cleanly and still apply to nothing, if a
> selector names a class no widget has" - and had only ever checked the page colour.

**Depends:** S39, S02
**Files:** `ui/widgets/*.py`, `tests/ui/test_widgets.py`
**Build:** Every component in DESIGN.md §6: `MoneyLabel`, `MoneyField`, `DateRangePicker`, `CategoryChip`, `TagChip`, `ConfidenceBadge`, `ProgressMeter`, `StatTile`, `Toast`, `EmptyState`, `DataTable`.
**Done when:** Each renders in both themes and both directions; `MoneyField` never produces a float; `Toast` undo fires its callback.
**Tests:** `pytest-qt` smoke test per widget; `MoneyField` input matrix; RTL mirroring.
**Out of scope:** Screens.

### S41 — Application shell
> **Done.** `ui/shell/navigation.py`, `sidebar.py`, `status_bar.py`, `main_window.py`,
> `main.py`, `tests/ui/test_shell.py`, 45 tests. All three acceptance criteria hold:
> navigation moves the window and marks the sidebar, the layout is right at 1100 and 1920,
> and geometry survives a real restart - a second window built after the first is gone,
> reading the settings file the first wrote.
>
> **There is a window now.** `fintrack.main` builds a themed application and opens it;
> `main.build` is the whole program short of `exec`, which is how a test gets the real thing.
> Every screen is an `EmptyState` from S40 saying what will be there, so the shell can be
> navigated and checked before a single screen exists.
>
> **DESIGN.md contradicts itself about the sidebar, and the resolution is in the code.** It
> says the sidebar collapses "below 1100" and that the minimum window is 1100 wide, so no
> window could ever be narrow enough: the collapsed sidebar would be a state no user could
> reach by resizing. Read as "at or below" it is what the smallest allowed window looks like,
> which is plainly the intent. The detail pane's 1300 is left exclusive, because nothing else
> sits on that number. `layout_for` is a pure function of the width so that both thresholds
> can be checked at the pixel either side of them.
>
> **Every panel was a pixel too wide, everywhere.** Qt's stylesheet `min-width` and `max-width`
> are the *content* box, so a hairline border is added on top: a 360 px rule on a pane with one
> bordered edge draws 361, and the 220 px sidebar drew 221. The tokens are supposed to mean
> what is on screen, so `qss.py` now takes the border off before stating the width. Found by
> reading a geometry in a smoke test and not recognising the number.
>
> **A layout change closed the detail pane the user had opened.** Moving between docked and
> floating reparents the widget, and reparenting hides it - so `detail_is_open`, which read
> `isVisible()`, answered a question about intent with a fact about Qt. Widening the window
> past 1300 therefore shut the pane. The open state is now its own field.
>
> **Two mutations survived the first run and both were tests that did not check what they
> claimed.** One asserted the detail pane re-docks by reading a flag computed from the window
> width, which is true whether or not anything moved; it now checks that the pane stops
> overlapping the content, which is the difference a person can see. The other collapsed the
> sidebar by hand and resized without crossing a breakpoint - and a resize that does not change
> the layout does not recompute it, so the test proved only that nothing had happened.
>
> **Geometry lives outside the database, deliberately.** The window opens before anything is
> unlocked, so its size cannot live in an encrypted file that is not open yet. It goes through
> a small interface whose default implementation remembers nothing, so constructing a window
> writes to the machine only when somebody asked for it, and a test never touches the real
> settings.
>
> **Qt's offscreen platform has an 800x800 virtual screen**, which is smaller than this
> application's own minimum window. `restoreGeometry` clamps to the screen, so a test that
> asks for 1512x842 gets 1100x776 back and fails for a reason unrelated to the code. The
> geometry tests size themselves from the available screen instead.
>
> **Open gap: nothing is wired to anything.** The status bar reports no database because there
> is none to report (S42), the detail pane opens with a title and no content, and the toast
> host is ready for imports that cannot happen yet (S43).
>
> Twenty-eight guards were checked by breaking them, and all twenty-eight are caught.

**Depends:** S40
**Files:** `ui/shell/main_window.py`, `ui/shell/sidebar.py`, `ui/shell/navigation.py`, `ui/shell/status_bar.py`, `main.py`, `tests/ui/test_shell.py`
**Build:** The main window with sidebar, content area, closable detail pane, status bar and toast host. Navigation between placeholder screens. Window geometry remembered. Responsive behaviour at the breakpoints in DESIGN.md §6.
**Done when:** Navigation works, the layout behaves correctly at 1100 px and 1920 px, and geometry survives a restart.
**Tests:** Navigation; breakpoint behaviour; geometry persistence.
**Out of scope:** Screen content.

### S42 — Unlock and session
> **Done.** `services/session.py`, `ui/views/unlock.py`, `tests/ui/test_unlock.py`,
> 76 tests. All three acceptance criteria hold: the window keeps running while
> Argon2id works, every way of failing says one identical sentence, and auto-lock
> fires on the timeout.
>
> **The session knows nothing about Qt.** DESIGN.md section 2 puts `session.py` in
> `services/` and says the layering is what "would make a phone app possible later",
> so the idle policy is arithmetic over an injected clock and whoever owns an event
> loop asks it. That is also why the timeout can be checked at the second either side
> of the deadline instead of by waiting a minute.
>
> **The key is looked for, not assumed gone.** The test for "locking clears the key"
> walks the session's own object graph afterwards and fails if the data key's bytes
> are reachable from it - and asserts first that it *can* find them while unlocked,
> so the search is known to work. A test reading `session.database is None` would
> pass on an implementation that kept the key in a second attribute. The same search
> shows the session never holds the passphrase, and that both workers drop theirs
> when they finish.
>
> **One sentence, whatever happened.** A wrong passphrase, a folder that is not a
> database, a path that is not there and a deleted keyring all raise one exception
> type with one message; the test collects all four and compares the set. The real
> cause is carried on the exception for a log that never reaches the screen. A folder
> that is not a database is refused when it is *chosen*, where saying so costs
> nothing, rather than at the passphrase prompt where every answer has to be the same.
>
> **The progress indicator is indeterminate, and that is the honest shape.** Argon2id
> reports no progress, so a bar creeping to 100% would be an animation pretending to
> be a measurement. A test asserts the range is still (0, 0).
>
> **Responsiveness is proved while the work is in flight.** A session that blocks
> inside `unlock` on an event the test holds is run on the worker; while it is
> definitely stopped there, the main thread's timer is counted. A test that only
> waited for the worker to finish would pass on a `QThread` that secretly ran on the
> UI thread.
>
> **The activity filter goes on the application, not on a widget.** Found by a test:
> under the offscreen platform a `MouseMove` sent to a widget never reaches a filter
> installed on that widget, so the first version passed for key presses and proved
> nothing about the mouse. Paints and timers are deliberately not activity - a window
> that redraws itself is not a person, and counting them would mean the application
> never locked.
>
> **Screen lock and sleep are half-verifiable, and the half that is not says so.**
> Which Windows message means which `LockReason` is a pure function with five tests.
> Whether Windows delivers those messages at all depends on a registration that can
> fail, so `SystemLockWatcher.is_watching` reports whether it worked - an interface
> that claimed to lock on screen lock without checking would be promising a protection
> the user does not have. The native filter itself is covered by no test.
>
> **Three guards deleted rather than tested.** `IdlePolicy` refused a timeout between
> "never" and one minute, which no integer can be. `should_lock` and `remaining` each
> checked `is_locked` before checking the activity stamp, which `lock` clears - the
> invariant they now lean on has a test of its own. Fifty mutations were run and all
> fifty are caught.
>
> **Open gap: nothing constructs this view.** Showing it means changing
> `ui/shell/main_window.py` and `main.py`, which belong to S41. The shell still opens
> straight onto a dashboard of empty states with no database behind it.
>
> **Open gap: *Restore from backup* needs S50.** The link is present and disabled,
> saying so, rather than absent - a missing link reads as a feature nobody thought of.
> It takes a callable, so the day `storage/backup.py` exists it is one argument.
>
> **Open gap in `storage`, found here: `Database.close()` leaves `_data_key` set.**
> The session drops its reference, so nothing reachable from the session holds the
> key, which is what this package can promise. The `Database` object itself still
> carries it until it is collected. Python `bytes` cannot be overwritten in place, so
> a real fix means holding the key in a `bytearray` and zeroing it - that belongs in
> `storage/crypto.py` and `storage/db.py`.
>
> Smaller things, recorded: the idle default is ten minutes, a number this file chose
> because DESIGN.md names the setting and not the value; `nativeEventFilter`'s
> argument is `event_type` rather than Qt's `eventType`, because PySide6 dispatches
> positionally and renaming it is cheaper than widening a lint rule in pyproject.toml;
> `wtsapi32` is reached through `getattr` rather than `ctypes.windll`, because mypy
> checks this project on Linux, where the direct attribute needs an ignore that is
> then reported as unused on Windows.

**Depends:** S06, S41
**Files:** `ui/views/unlock.py`, `services/session.py`, `tests/ui/test_unlock.py`
**Build:** The unlock screen per DESIGN.md §8. Argon2id runs off the UI thread with progress. Auto-lock on idle, screen lock and sleep. Create-new and restore-from-backup paths.
**Done when:** The window never freezes during derivation; a wrong passphrase gives one neutral message revealing nothing; auto-lock fires on the configured timeout.
**Tests:** Correct and wrong passphrase; the UI thread stays responsive during derivation; auto-lock timing; locking clears the key from the session object.
**Out of scope:** Onboarding (S52).

### S43 — Import wizard
> **Done.** `ui/wizards/import_wizard.py`, `ui/views/import_review.py`,
> `tests/ui/test_import_wizard.py`, 82 tests. All three acceptance criteria hold:
> cancelling at every step leaves every row of every table as it was, the mapping
> step never appears when a template matched, and the reconciliation banner computes
> its gap with `core.reconcile`.
>
> **Exactly one step writes, and that is a property of the enum.** `Step.writes` is
> true for `COMMITTING` and nothing else, and a test asserts the list. The cancel
> tests compare every row of every table before and after rather than asserting that
> `commit` was not called - a test of the call would pass just as happily if some
> other path wrote a row. Not the file's own hash: SQLCipher holds the database
> open and Windows will not let a second reader at it.
>
> **The mapping step is reached by failing to match, not by asking.** The pipeline
> raises `NoTemplateError` when nothing in the registry clearly fits, and that
> exception travels on its own signal to become step two. So the skip is decided by
> the same matcher that will do the real import, rather than by a second guess living
> in the UI that could disagree with it. A template built in the wizard goes into the
> live registry, so a folder of twelve monthly statements is mapped once.
>
> **Qt flattened a `StrEnum` and the mapping step built the wrong template.** Item
> data in a `QComboBox` goes through a QVariant, and a `StrEnum` member comes back as
> a plain string - so `currentData() is SignConvention.SIGNED` was quietly always
> false and every signed file got a debit/credit template. Found by a test that
> expected a template and got `None`.
>
> **A row that would not parse was shown as a merchant.** The first version put the
> offending cell in the merchant column, so a bad date read as a merchant named
> `not a date`: a false statement about the file, in the one table the user is
> reading to decide whether to write. The cell is empty now and the value sits in the
> reason beside the column it came from, with the row number to go and look at.
>
> **Two guards were deleted rather than tested.** The mapping page checked that a
> signed template has an amount column and that a debit/credit one has its two.
> `Template.__post_init__` already refuses both, and more strictly, so no mutation of
> either guard could make a test fail. Fifty-five guards were broken and all
> fifty-five are caught.
>
> **The reconciliation banner will not tick when it has checked nothing.** No template
> in this project captures a closing balance, so the default state is a request for
> the number from the statement rather than a green tick - a banner that said nothing
> when it knew nothing would read, at a glance, exactly like one that had checked. The
> check runs against the ledger *as it would be after this import*, because run
> against the ledger as it is, the gap would be the whole statement on every first
> import. Duplicates are deliberately not added twice, and rows held back for review
> are named beside the gap, because they are its commonest innocent cause.
>
> **Open gap in `ingest`, found here: rows a template drops never reach the preview.**
> `normalise` fills `NormalisationResult.skipped` and `pipeline.preview` passes it
> through to `ImportPreview.skipped`, but `select_data_rows` runs first and removes
> blank and drop-marker rows before normalisation ever sees them - so the field always
> arrives empty and the user is never told that four lines of their file were
> discarded. The review table has a fifth badge, `skipped`, for the day `ingest`
> carries them; it is tested against a preview built by hand. Fixing this belongs in
> `ingest`, not here.
>
> **Open gap: the wizard is reachable from nothing.** It takes an `ImportService`, a
> list of accounts and a `ledger` callable, and no screen constructs one yet - the
> shell has no database to give it until S42. The `ledger` callable is a seam that
> should be a method on `ImportService`; this package may not add one.
>
> **Open gap: a saved template does not survive the run.** "Save as a reusable
> template" adds it to the live registry, which is what makes the second file in a
> folder match. Keeping it between runs needs a settings path that does not exist yet.
>
> Smaller things, recorded: `peek` repeats the reader dispatch that `ingest.pipeline`
> keeps private, because this package may not change another's files; DESIGN.md names
> a "card" dropdown and `ColumnMap` calls that column `reference`, which on these
> statements is the same column; multi-file imports commit one batch per file, so
> cancelling after the third of five leaves three imported and says so, rather than
> pretending to a transaction that spans a folder - one Undo covers the whole run.

**Depends:** S15, S16, S41
**Files:** `ui/wizards/import_wizard.py`, `ui/views/import_review.py`, `tests/ui/test_import_wizard.py`
**Build:** The three steps from DESIGN.md §8 — choose files, map columns, review. Row badges, the reconciliation banner, atomic commit, and the undo toast. Import runs in a worker with progress and cancel.
**Done when:** Cancelling at any step leaves the database unchanged; the mapping step is skipped when a template matches; the reconciliation banner shows the real gap.
**Tests:** Full happy path; cancel at each step; a file needing mapping; a file with unparseable rows; undo after commit.
**Out of scope:** Template authoring beyond saving what the wizard produced.

### S44 — Transactions screen
> **Done.** `ui/models/transaction_model.py`, `ui/views/transactions.py`,
> `ui/views/transaction_detail.py`, `services/transactions.py`,
> `tests/ui/test_transactions.py`, 99 tests. All three acceptance criteria hold.
>
> **A fourth file, which the plan does not list.** All three it names are in `ui/`, and
> DESIGN.md section 2 says `ui/` holds no business logic. "Every bulk action is
> undoable" is a rule about how writes are recorded, not a property of a table widget,
> so the bulk edits live in `services/transactions.py` and the screen calls them.
>
> **Three design questions were settled by measurement before anything was written.**
> A page of two hundred rows takes 4 ms at the top of a hundred thousand and 6 ms at
> the bottom, so paging is affordable. Two hundred `names_for` calls take 1 ms, so the
> tags column is affordable per page and does not need a bulk query `storage` has not
> got. And `DataTable`'s sort proxy is lazy when nothing sorts it - 588 `data` calls
> over a hundred thousand rows - so the existing table widget could be used as it is.
>
> **Nothing may sort this model from outside.** A `QSortFilterProxyModel` sorts by
> reading every row, which here means fetching all five hundred pages to produce an
> order the database gives in one query. So the model carries no `SORT_KEY`, the
> screen turns the view's own sorting off, and header clicks ask for a different
> `ORDER BY`. Two tests guard it: one asserts the view's sorting is off, one counts
> page queries after a click.
>
> **`transaction_tag` has a composite key and no `id`, and the audit log addresses
> every row as `WHERE id = ?`.** Recording a tag change there would write an entry
> that looked undoable and failed at the moment somebody tried it, which is worse than
> either alternative. Tag undo is therefore done by the service from its own memory
> and is **session-scoped** - the life of an Undo toast - while categorise and delete
> go through the audit log and survive a restart. `BulkAction.undo_is_durable` says
> which is which rather than letting the screen imply they are the same.
>
> **Locking the session closes the database under a built screen.** Found by the test
> fixtures and true in the application: that is exactly what S42's auto-lock does.
> `data` runs inside Qt's event loop, where an exception is printed and the paint
> abandoned, so the model and the screen read a closed database as an empty table. The
> row count is not changed from inside `data` - changing it during a read is the one
> thing a model may not do - and `refresh` is what the lock calls next.
>
> **Undoing a delete was returning a stripped transaction.** `ON DELETE CASCADE` takes
> the tags and splits and the audit log never sees them, so an undo restored the row
> and lost the work somebody had done to it. The service remembers both and puts them
> back.
>
> **The footer was running one query per selected row.** Selecting five hundred rows
> meant five hundred `get()` calls on every change of selection. It reads the model's
> own pages now, which also makes it work on a locked database, where the model simply
> has nothing.
>
> **Saved views stay in memory, deliberately.** They hold filter criteria, and a
> filter criterion is user content: a view called "lawyer" with a search string to
> match is exactly as revealing as the transactions it finds. Window geometry and the
> last database's path live in `QSettings` because neither says anything about
> anybody's money. A saved search does, so it belongs in the encrypted database - and
> there is no table for it. Until there is, views last as long as the window.
>
> **The slow query is measured and named rather than discovered later.** Sorting by
> merchant at the far end of a hundred thousand rows takes about 236 ms, against 6 ms
> for the same page by charge date: `COALESCE(m.display_name, t.merchant_raw)` is an
> expression over a join, so SQLite sorts the whole table. Making it fast needs an
> index or a denormalised column in `storage`, which is S07's. A test holds a ceiling.
>
> **Two guards deleted rather than tested.** `selectionModel()` is non-optional in
> PySide6's stubs, so both `is None` checks were unreachable. Forty-seven mutations
> were run; the two that survived to the end were a test that could not tell "ignored"
> from "fell back to the default", and a cost mutation that kept every answer correct
> while quietly loading the whole table - which is what `rows_held` now bounds.
>
> **Open gap: S21 is not built, so nothing fills in the provenance.** The detail pane
> reads `category_source` and `confidence` off the transaction and explains them in
> words; until the categoriser exists, only categories set by hand have anything to
> explain. The dependency was unmet and the screen was built against the fields S07
> already stores.
>
> **Open gap: the pickers are S45's.** `c`, `t` and `s` emit a request with the
> selected ids, and `categorise_selection` and `tag_selection` are what those dialogs
> will call. Delete needs no dialog - section 9 prefers an Undo toast - and is wired.
>
> **Open gap: "mark as transfer" is not here.** Section 8 lists it as a bulk action,
> but a transfer's two legs must sum to zero across two accounts, and pairing them is
> `core/transfers.py` (S30). A flag set on one row without its counterpart would be a
> transfer the model says cannot exist.
>
> Smaller things, recorded: the screen is reachable from nothing, like the wizard and
> the unlock view, because wiring it in means changing S41's files; both date columns
> sort by whichever basis the filter bar is set to, so that "sort by purchase date"
> and "filter November by purchase date" cannot be answered two different ways; and
> the single-letter shortcuts are scoped to the table, because a window-wide `c` would
> mean the search box could never contain the letter.

**Depends:** S07, S21, S40
**Files:** `ui/views/transactions.py`, `ui/models/transaction_model.py`, `ui/views/transaction_detail.py`, `tests/ui/test_transactions.py`
**Build:** The virtualized table, filter bar, saved views, inline category editing, multi-select bulk actions, the detail pane showing provenance and the reason for the chosen category, and the keyboard map from DESIGN.md §8.
**Done when:** 100,000 rows scroll at 60 fps; filtering returns in under 200 ms; every bulk action is undoable.
**Tests:** Performance with a seeded 100,000-row database; filter correctness; bulk action and undo; keyboard navigation.
**Out of scope:** Split and tag dialogs (S45).

### S45 — Split, tag and categorise dialogs
> **Done.** `ui/views/dialogs/{splitting,split_editor,tag_picker,category_picker}.py`,
> `tests/ui/test_dialogs.py`, 96 tests. Both acceptance criteria hold.
>
> **A fourth module, because the arithmetic is not the dialog's.** docs/DESIGN.md
> section 2 says `ui/` holds no business logic, and "the parts must sum to the parent"
> is the business. `splitting.py` holds it with no Qt in it, imports `core` and the
> standard library and nothing else - which is what `core/splits.py` is allowed - and
> is written to be lifted there unchanged when S22 is built.
>
> **Open gap: S22 and S23, both declared dependencies, are not built.** The split rule
> is therefore written here rather than in `core/splits.py` (above). S23 is reporting
> over tags, which the picker does not need: it reads `repos.tags` and writes through
> S44's service, so nothing was duplicated for it.
>
> **"A split cannot be saved unbalanced" is promised twice, so it is tested twice.**
> The Save button is disabled while anything is unplaced, which is what a person
> meets; `save()` raises `SplitError` whatever the button looks like, which is what a
> caller meets. A guarantee that lived only in an enabled state would be one
> `setEnabled(True)` away from gone, and one that lived only in the method would let
> somebody press a button that does nothing.
>
> **A part of a debit is a debit.** Somebody typing `50` into a part of a purchase of
> `-212.40` means fifty shekels of that purchase. The sign of the transaction is put
> on every part, so `50` and `-50` are the same part and neither can break invariant 3.
>
> **Percentages are whole numbers.** `33.33` is a float, and a float multiplied by an
> amount is how money stops being exact. Whole percentages go through `Money.split`,
> which places the odd agora deterministically; the case they cannot express - three
> equal thirds - is what "Divide equally" is for, and it switches the editor back to
> amounts because that is what it writes. Below a hundred there are no parts at all,
> only previews, because a rounded guess returned as a part is how an editor saves
> something nobody saw.
>
> **The preview carries the unplaced remainder as a weight.** Rounding each row on its
> own would show previews that differ by an agora from the amounts the save writes. At
> a hundred percent the previews are those amounts exactly, and a test holds the two
> together.
>
> **Found by a test: unreadable text left the Save button enabled.** `MoneyField`
> deliberately keeps the last amount it understood, and emits nothing when what was
> typed does not parse - so an editor listening only for a changed value kept showing
> the balance that worked while the field said otherwise. It listens for the text now,
> after the field's own reader has decided, and refuses to save while any field is
> unreadable.
>
> **The offer's count is exact because the rows are in hand.** The merchant's other
> transactions are fetched once when the picker opens, and the offer is that list minus
> the selection and minus the rows already in the chosen category. The number in the
> question and the rows the button changes are the same list, so they cannot drift
> apart while somebody reads it - and arrowing down forty categories is no queries at
> all, which a test proves by making a second query raise.
>
> **The offer has a ceiling and says so without a number.** Past `OFFER_CAP` rows for
> one merchant the offer is withdrawn, because fetching a merchant's whole history is
> only safe while it is bounded and one click should not write an unbounded number of
> audit rows. The fetch stops one row past the cap, so the sentence says "more than
> 1,000" rather than guessing at a total it never counted, and points at the table,
> where the same work can be done under a filter.
>
> **One batch, so one undo.** The picker returns the selection and the accepted others
> as a single list of ids; the caller makes one `categorise` call and one Undo takes
> the whole correction back. Two calls would have meant two Undo toasts for one action.
>
> **The tag picker writes nothing.** It returns a word and the service creates the tag
> on first use, so changing your mind leaves no tag behind - which matters because the
> tag table has no undo of its own, as S44 recorded. It also refuses to make a second
> tag differing only in case: `tag.name` is `UNIQUE` but the comparison is
> case-sensitive, so `Trip` and `trip` are two tags that read as one. **Open gap:** the
> real fix is a case-insensitive constraint in the schema (S08/S23); anything writing
> tags another way can still make the pair.
>
> **Nothing here is reachable from anything**, like the wizard, the unlock view and the
> transactions screen: wiring the keyboard's `c`, `t` and `s` to these dialogs means
> changing S41's files. S44 left `categorise_selection`, `tag_selection` and the three
> request signals for exactly this, and they match what these dialogs return.
>
> **Open gap: saved splits do not go through the audit log.** The editor hands its
> splits to the caller and `set_splits` replaces them wholesale; `transaction_tag` and
> `split` are both rows the log cannot address by id. Undoing a split edit needs the
> same thing tag undo needs, and that is S08's.
>
> Forty-nine mutations were run and all were caught. Three survived the first pass and
> each was a real hole rather than an equivalent mutant: half-filled percentages
> raising instead of answering "nothing yet", "Divide equally" leaving the mode on
> percentages, and applying with nothing chosen emitting an empty tag and closing the
> dialog. All three are tests now.

**Depends:** S22, S23, S44
**Files:** `ui/views/dialogs/*.py`, `tests/ui/test_dialogs.py`
**Build:** The split editor with live remainder, the tag picker with creation, and the category picker with search and the "also apply to N others" offer.
**Done when:** A split cannot be saved unbalanced; "apply to others" states the exact count before acting.
**Tests:** Split balancing; tag creation; the bulk-apply offer and its undo.
**Out of scope:** —

### S46 — Charts
> **Done.** `ui/charts/{data,palette,marks,base,forms,flow,table_model}.py`,
> `tests/ui/test_charts.py`, 94 tests. Both acceptance criteria hold.
>
> **The rules are the API, not a style guide beside it.** The acceptance criterion
> says a wrong chart must be impossible to construct rather than merely discouraged,
> so: there is no public `QChart` and no method that takes an axis; a form is handed
> its colours and cannot choose them; and the table view is built by the panel every
> form inherits, so it cannot be the one thing a seventh form forgets.
>
> **The single-axis guard runs after every redraw, not once per form.** Reading the
> axes of the six forms that exist today says nothing about the form S48 adds. So
> `_guard_axes` counts them on every build and every theme switch, and a test in the
> file is a form whose only job is to attach a second value axis - it must fail to
> build. A redraw also rebuilds the axes from nothing, so an axis attached from
> outside does not survive the next repaint; that is tested too, because the two
> behaviours have to happen in that order to make sense.
>
> **"Stable under filtering" is checked on the marks, not on the assignment.** The
> claim is that hiding a category does not repaint the others, so the test charts
> five entities, charts three of them through the same `SlotAssignment`, and compares
> the colours Qt is actually holding. The assignment is the memory that makes it true:
> colour follows the entity, and a chart that coloured by position would give the
> first visible category slot 1 every time.
>
> **A ninth entity is refused by name, with both ways out in the sentence.** `fold_other`
> keeps the largest, sums the rest into "Other" exactly, and leaves the survivors in
> the order they arrived - a fold that reordered them would repaint the series that
> survived it, which is the same bug the slots exist to prevent. The other way out is
> small multiples, which is a screen's decision and not this package's.
>
> **Money stays Money until the coordinate.** `plot_value` is the one float in the
> package and nothing reads back from it: every tooltip, label and table cell formats
> from the `Money` the mark was drawn from. A test pins that with an amount of seven
> agorot.
>
> **The flow diagram paints itself**, because QtCharts has no such form, and it
> returns its geometry rather than only drawing it: `node_rects` and `ribbons` are
> numbers a test can check on a platform that draws nothing. Columns come out of the
> graph - a node nobody pays into is a source - and a circle of flows is refused
> rather than laid out in some arbitrary order. A node is as big as the larger of what
> goes in and what comes out, not their sum.
>
> **Found by a test: the flow diagram's synthetic series was eating colour slot 1.**
> The panel gives every series a slot, and a flow diagram has one series - the one its
> table is built from - so income started at slot 2 and every node was one colour
> along. Its entities are its nodes, and that is what takes slots now.
>
> **Two pieces of code were deleted rather than tested.** Assigning slots eagerly when
> the data was checked made no difference any test could see, because the paint order
> and the data order are the same list; and `setBackgroundPen(NoPen)` only restated
> what QtCharts already does. The no-border rule is now a test of the outcome across
> every form, which is what fails if that default ever moves.
>
> **Open gap: the mark specs are derived here, not in the theme.** docs/DESIGN.md
> section 7's numbers - 2 px lines, 8 px markers, 4 px bar ends, a 2 px surface gap -
> are not in `ui/theme/tokens.py`, and S39 owns that file. `marks.py` derives each
> from an existing token rather than typing a pixel count, the way `meters.py` already
> does, so the hex-and-pixel guard stays satisfied and there is one place to move them
> from when S39 is next opened.
>
> **Open gap: QtCharts draws square bars.** The 4 px rounded end anchored to the
> baseline is in `marks.BAR_RADIUS` and applied by the flow diagram, which paints its
> own blocks; the bar forms cannot apply it without painting their bars by hand. The
> 2 px gap between adjacent bars is bar width instead, which leaves the surface
> showing but is not the same thing as a drawn gap.
>
> **Open gap: nothing uses any of this yet**, like every other UI package so far. The
> charts are built for S47 and S48, and `ThemeManager.changed` is what a screen
> connects to `set_mode`: a chart paints its own series colours, so a stylesheet
> switch alone would leave it in the theme before it.
>
> Fifty-one mutations were run and all were caught. Four survived the first pass: two
> were real holes - a fold reordering its survivors, and an axis of no width on a
> month where every amount is zero - and two were the code deleted above.

**Depends:** S39
**Files:** `ui/charts/*.py`, `tests/ui/test_charts.py`
**Build:** QtCharts wrappers enforcing every rule in DESIGN.md §7 — the fixed palette order, single y-axis, legend and direct-label rules, mark specs, the hover layer, and the table-view toggle. Forms: horizontal bar, grouped bar, line, area, stacked bar, flow diagram.
**Done when:** A chart cannot be constructed with two y-axes or with cycled colours — the API makes it impossible; every chart has a working table view.
**Tests:** Palette assignment is by entity and stable under filtering; the dual-axis guard; the scatter three-series cap; both themes.
**Out of scope:** Specific reports.

### S47 — Overview, Budget and Calendar screens
> **Done.** `ui/views/{overview,budget,calendar,figures}.py`,
> `tests/ui/test_screens_a.py`, 134 tests. Every element drills through to its
> transactions, and every figure equals the rows behind it - which is as close to
> "matches the core calculation" as this package can get, because the core that
> owns these calculations is not built. See the fourth file, below.
>
> **Every figure and the rows behind it are one object, which is what makes
> the criterion testable.** `Drill` carries the amount, the `TransactionFilter`
> that finds what it was added up from, and whether the two are meant to be
> the same number. One test then walks every clickable element of all three
> screens, asks the database what each filter finds, and insists the figures
> match - thirty-five of them, and an element added to any of these screens
> later is covered by it without anybody remembering. Figures that are not
> sums - safe to spend, a projected balance, one row of a day - say so in the
> data and have their own tests of their own formulas, rather than being three
> exceptions buried inside a property test nobody would trust.
>
> **A fourth file, for the reason S45 needed one.** S28, S31, S32, S33 and S35
> own this arithmetic and none of them is built. Three `QWidget`s each working
> out a running balance in a layout method is the worst available answer, so
> `figures.py` holds all of it with no Qt in it: the functions over `Money`,
> `Period` and sequences are the bodies `core/budgets.py`, `core/envelopes.py`
> and `core/calendar.py` want, and what stays behind is the filter-building,
> which is a question about the transactions screen.
>
> **Safe to spend is the smaller of two honest answers, and says which.** What
> is left of the budget is one; what will still be in the account at the end of
> the period is the other. Money is only safe to spend if it is both unbudgeted
> and there, so the figure is the lesser, floored at zero, and the caption
> changes when the balance rather than the budget decided it. The budget side
> counts only the budgeted categories: subtracting every expense from the
> budget total would charge an unbudgeted rent against the grocery envelope and
> a half-budgeted database would read "nothing is safe to spend" for ever.
>
> **Two date bases, chosen per question, not per screen.** Spending uses the
> purchase date, because "what did I spend in November" is about when the money
> was committed - which is why a card purchase on the 20th counts against this
> month's grocery budget. Cash uses the charge date, because "will I go
> overdrawn on the 12th" is about when it leaves. A transfer is not spending and
> is certainly cash leaving, and both filters are tested against a real
> two-legged transfer rather than against their own flags.
>
> **The calendar's last closing balance is the same number as the balance.**
> That identity is S32's acceptance criterion and it is a test: the month opens
> with the cash position on the day before it starts, and the last day closes
> where `cash_balance` says the period ends. A negative day is marked three
> ways - the glyph, the accessible name and the `critical` token - because
> section 6 allows nothing to be said by colour alone, and a day that is merely
> a large spend is tested for having none of the three.
>
> **Envelope mode is one strip and one field per row, not a second screen.**
> `assigned + unassigned == income` is true by construction, because
> `unassigned` is a subtraction rather than a number somebody keeps in step.
> Switching modes keeps the caps as the starting assignment: a year of
> budgeting in caps should not be lost by trying the other mode once. Rollover
> is walked backwards to the first month that is unbudgeted or not set to roll
> over and replayed forwards with nothing cached, so editing month one changes
> month three - which is tested, and bounded at three years so a corrupt chain
> cannot hang a screen.
>
> **Found by this package: `AreaChart` was holding a freed series.** `QAreaSeries`
> does not take ownership of the line it is given, so the upper series was owned
> by a Python local that went out of scope, and the chart was left pointing at
> freed memory - an access violation on the first event Qt processed, not an
> exception. Nothing in S46 ever ran an event loop, so the first screen to put
> one in a window is what found it. Fixed in `charts/forms.py` with one line,
> and `tests/ui/test_charts.py` now builds every form, runs the event loop,
> switches theme and runs it again.
>
> **Found by a mutation: a "Coming up" row claimed to be its whole day.** It
> carries one transaction's amount and a filter for the day around it, because
> there is no way to ask for a single transaction by id - so it must not say the
> two are the same sum. One day with two things due on it is now a test.
>
> **Open gap: a chart cannot tell anybody it was clicked.** S46's panel emits
> `hovered` and nothing else, so `_CategoryBars` adds a `clicked` signal through
> `_build_plot`, the hook every form already overrides, and wires the chart's
> table rows to it as well so the bars are reachable without a mouse. S48 will
> want this on every report chart, and `ChartPanel` is where it belongs.
>
> **Open gap: the three screens share one clickable primitive from the wrong
> place.** `Drillable` is focusable, answers Return, Enter and Space, and carries
> a figure; Budget and Calendar import it from `overview.py`. It belongs in
> S40's `ui/widgets/`, which is not this package's file.
>
> **Open gap: a card's monthly debit is not on the calendar.** The running
> balance is cash on the charge date over the asset accounts, and a card's
> purchases are a liability rather than cash leaving. The debit that is cash
> leaving is a row S30 has not created yet, so the charge day is absent rather
> than faked - and "Coming up" sees only what is already dated in the ledger
> for the same reason.
>
> **Open gaps, smaller:** net worth is summed from account balances, so an
> installment plan's unbilled remainder is missing until S35; the sinking funds
> and goals section names S29 rather than being left out; the alert list is a
> `Sequence[Attention]` the screen is handed, which is the shape S33 will fill;
> and nothing navigates to these screens yet - the signals are there and S41's
> shell is what connects them.
>
> Sixty-two mutations were run and all were caught. Seven survived the first
> pass and every one was a real hole: no transfer in the fixture; two categories
> whose alphabetical order happened to match their tightness; nothing dated on
> the first of the month, so the opening balance could not be wrong; alert kinds
> whose alphabetical order matched their severity; a bar index that never
> reached the guard's boundary; and two rebuild tests counting the screen's own
> lists rather than the widgets left on screen.

**Depends:** S28, S32, S33, S46
**Files:** `ui/views/{overview,budget,calendar}.py`, `tests/ui/test_screens_a.py`
**Build:** The three screens per DESIGN.md §8. Overview leads with alerts and the three hero figures. Budget supports both caps and envelope modes. Calendar shows the running balance with negative days flagged by colour **and** icon.
**Done when:** Every figure matches the core calculation exactly; every element drills through to its transactions.
**Tests:** Figures match core; drill-through; envelope mode assignment; a flagged negative day.
**Out of scope:** —

### S48 — Reports and Net worth screens
> **Done.** `ui/views/reports.py`, `ui/views/networth.py`,
> `tests/ui/test_screens_b.py`, 62 tests, 51/51 mutations caught (28 over
> the reports screen and 23 over net worth).
>
> **"Every report total equals its drill-down" is one property over all
> six groupings.** The screen asks S34 for a report and the test asks
> the same database the same question by another route - summing the
> rows the table shows - and insists the two agree. A grouping added
> later is covered without anybody remembering.
>
> **The export is the table, asserted as an identity.** `rows()` is what
> the export signal carries and what the table model was built from, so
> the test reads both and compares them cell by cell. An export that
> re-ran the query could differ from what the person was looking at,
> which is the only way "reproduces what is on screen" can be false.
>
> **A line that cannot be filtered precisely says so.** `TransactionFilter`
> keys on ids and only a category line has one; a merchant or month line
> is marked undrillable rather than offered a filter that would open the
> wrong list. That is S47's rule for derived figures, applied to a
> different shape of the same problem.
>
> **One real defect, and it was a Qt trap.** Qt flattens a `StrEnum`
> through `QVariant`, so `QComboBox.currentData()` handed back a plain
> string; `core.reports` compares groupings with `is`, so nothing
> matched and every report fell through to the last branch - grouped by
> month while the title said "By category". The view now rebuilds the
> value with `GroupBy(...)`, which turns a mismatch into a `ValueError`
> at the one place the two type systems meet. **Worth noting against
> S34:** `parts_of` falls through to `PERIOD` for an unrecognised
> grouping rather than refusing, which is what made this silent. The
> fix belongs in that package, not this one.
>
> **The balance sheet does not second-guess S35.** A card stays on the
> right-hand side even in credit, and the liability column shows what is
> owed as a positive figure, because a minus sign under a heading that
> reads "what you owe" is a double negative. A balance drill opens the
> *whole* history of one account on charge dates - a month of movements
> beside an opening balance is a list that does not come to the figure
> above it - and says `sums_its_rows=False` for exactly that reason.
>
> **Two short-circuits were deleted**, both in the chart builders: an
> empty report already produces an empty `ChartData`, and so does an
> empty history. And `ReportsView._report` starts as an empty `Report`
> rather than `None`, which removed a branch in `rows()` that could not
> be reached.
>
> **Found while testing, recorded rather than worked around:**
> `TransactionRepository.page` deliberately does not load tags - it says
> so, and loading them would be a query per row - so a tag report over
> service-fetched rows is all `untagged`. The screen is right and the
> pipeline below it is not finished; the test says so in those words,
> and the overlap behaviour is proved against a report built in memory.
> That gap is S07's.
>
> **Still to wire up:** neither screen is in the shell's navigation, and
> the export signal goes nowhere - S50 owns the writer that will take
> those rows. The net worth screen takes its instalment plans as a
> parameter because nothing detects them from the ledger at the service
> layer yet.

**Depends:** S34, S35, S46
**Files:** `ui/views/{reports,networth}.py`, `tests/ui/test_screens_b.py`
**Build:** The report filter sidebar, each report type, the table toggle, exports, and the net worth screen with its drillable balance sheet.
**Done when:** Every report total equals its drill-down; exports reproduce what is on screen.
**Tests:** Report correctness per type; export round-trip; empty-period handling.
**Out of scope:** —

### S49 — Accounts, Alerts and Settings screens
> **Done.** `ui/views/accounts.py`, `ui/views/alerts.py`, `ui/views/settings.py`,
> `tests/ui/test_screens_c.py`, 78 tests, 95/95 mutations caught.
>
> **The passphrase change is the only thing on these three screens that can
> lose a household's records, so it is the only one tested by reopening the
> file.** "It did not raise" would pass on a change that re-wrapped the key
> under the old passphrase. The test writes a row, changes the passphrase,
> closes the database, and then opens it twice: the old passphrase must raise
> and the new one must give the same row back. S05 re-wraps the key rather
> than rewriting the file, so this is instant however large the database is -
> and the screen says out loud, *before* the change and not after, that every
> existing backup still opens with the old passphrase. A person who changes
> it because they think it was seen has not protected last month's backup.
>
> **Settings persistence is asserted as a property over `DEFAULTS` rather
> than as a list of keys.** The test writes a value that is not the default
> for every setting there is, rebuilds the screen on the same store, and
> insists it all comes back. A setting added later is covered by it without
> anybody remembering to say so - and writing the *default* back would have
> passed on a store that dropped every write, which is why the helper
> deliberately picks something else.
>
> **Reconcile is tested against a gap built by leaving a known row out.** The
> expected figure is the row's own amount, not a number copied out of the
> implementation: a charge of -250 is missing from the ledger and the panel is
> asked whether it says -250. The panel reports and stops - a separate test
> asserts the balance and the assertion count are untouched afterwards,
> because a reconciliation that could write a balancing entry would be a
> reconciliation that always balances.
>
> **Two mutations found a real bug in waiting.** Both `standing_of` and the
> panel pass `include_transfers=True`, and nothing covered it: reports leave
> transfers out because they are neither income nor spending, and a
> reconciliation that copied that habit would report a gap the size of every
> transfer the household ever made. The test now links two rows through the
> `transfer` table - in SQL, because S24 matches transfers but no repository
> writes that table yet - and insists the leg still counts against the
> statement. Recorded against S24: the matcher has no way to persist what it
> finds.
>
> Ninety-five mutations, ten survivors on the first run. Seven were real
> holes and now have tests: the two sides of the panel shown the right way
> round, a second `check()` piling causes on the first, a closed account
> vanishing off the screen, two refreshes leaving the old widgets in the
> layout, a dismissal that behaved like a long snooze, and a refused settings
> key still reaching the store. One was dead code: a `Section` enum naming
> the four panels that nothing ever asked for, deleted rather than tested.
> One was a setting with no control - `backup/keep` sat in `DEFAULTS` with
> nothing on screen to change it, so it now has a spinner, since a setting
> nobody can reach is not a setting. The last was the combo-box fallback,
> which is a decision worth stating: a settings file from a later version can
> name a theme this one has never heard of, and showing the first entry is
> wrong in a small way where refusing to open the screen is wrong in a large
> one.
>
> **The S48 Qt trap is handled here too.** Qt flattens a `StrEnum` through
> `QVariant`, so `_index_of` compares with `==` and a test asserts that what
> the store holds is a plain `str` - otherwise a value written this run would
> not match itself on the next one.

**Depends:** S18, S33, S41
**Files:** `ui/views/{accounts,alerts,settings}.py`, `tests/ui/test_screens_c.py`
**Build:** Account cards with reconcile, the reconcile panel showing the gap and candidate causes, grouped alerts with resolving actions, and all settings sections including passphrase change and backup scheduling.
**Done when:** Reconcile reports the correct gap; changing the passphrase re-keys without data loss; every setting persists.
**Tests:** Reconcile cases; passphrase change round-trip; settings persistence; alert dismissal.
**Out of scope:** —

### S50 — Export and backup
> **Done.** `storage/exporter.py`, `storage/backup.py`,
> `tests/integration/test_export_backup.py`, 78 tests, 74/74 mutations
> caught (36 over the exporter and 38 over backup).
>
> **The round trip is tested as a round trip.** A stocked database is
> exported, a *fresh* one is made, the export is read into it, and the
> second is dumped again - and the two dumps are compared field by
> field. Comparing a file with itself would prove nothing; this proves
> the shape survives a trip through plain data, splits, tags, a closed
> account and all.
>
> **Amounts leave as whole agorot**, not as "-820.40". A round trip
> through a decimal string is a round trip through a decimal separator,
> and the first machine with a comma for a point loses a factor of a
> hundred. The export header says `amounts_in: agorot` and a reader
> that sees anything else refuses.
>
> **An export is refused rather than guessed at.** A version or a unit
> this reader does not know raises instead of importing something
> subtly wrong.
>
> **A backup is a copy of the bundle, not an export.** `data.db` is
> SQLCipher-encrypted at rest, so a copy of it is too - this module
> never holds a key and never asks for a passphrase. An export is
> plaintext; naming one "backup" and the other "export" is most of what
> stops somebody emailing the wrong file, and `PLAINTEXT_WARNING` is one
> wording kept here so every caller shows the same sentence.
>
> **The restore order is the whole point:** verify, unpack *beside* the
> destination, move the live bundle aside, move the new one in, and only
> then remove what was set aside. The corrupted-backup test asserts that
> the original is still there *and still opens with its passphrase*
> afterwards - a restore that refused but had already deleted something
> would pass a weaker test and lose the data.
>
> **The size check and the digest check cover different corruptions**,
> so there is a test for each: an archive that grew is caught by its
> size, and one corrupted in place at the same length is caught by its
> digest. Testing only the first would have let the second rot through.
>
> **The PDF writer is written by hand**, about a hundred lines, because
> no PDF library is a dependency and adding one to print a table of text
> is weight in an executable that is meant to be one file. It writes a
> titled table in Helvetica on A4, paginated, and nothing else. Its
> known limit is Hebrew: the base-14 fonts cannot encode it, so Hebrew
> merchant names come out as question marks - the CSV and XLSX exports
> carry them properly, and a test asserts the substitution rather than
> leaving it to be discovered.
>
> **Every CSV carries a byte order mark.** Without one, Excel on Windows
> reads a UTF-8 file as Windows-1255 and turns every Hebrew merchant
> into mojibake, which is the difference between a file that opens and
> a file that looks broken.
>
> **Three pieces were deleted.** `create` checked each file was present
> after `is_fintrack_database` had already said both were; `restore`
> re-checked the unpacked folder that `verify` had already vouched for;
> `archives_in` guarded a folder that `glob` handles; and
> `_restore_transaction` called `set_splits` after `add`, which writes
> them.
>
> **Still to wire up:** nothing calls either module. The settings screen
> that owns the backup schedule is S49's, and the export button on S48's
> report screen emits its rows and nothing receives them. **Recorded
> against S07:** `BudgetRepository` has no `list_all`, so a dump
> collects the distinct period starts with a direct query - the only
> place in this package that reaches past a repository.

**Depends:** S07, S05
**Files:** `storage/exporter.py`, `storage/backup.py`, `tests/integration/test_export_backup.py`
**Build:** Full export to CSV and JSON in a documented shape, report export to XLSX and PDF, encrypted backups manual and scheduled, and restore that **verifies the backup before replacing anything**.
**Done when:** Export → fresh database → import reproduces the original exactly; restore refuses a corrupted backup rather than destroying the live database.
**Tests:** Full round-trip; corrupted backup refused; scheduled backup fires; the plaintext-export warning is shown.
**Out of scope:** Importing from other apps (S51).

### S51 — Import from other applications
> **Done.** `ingest/foreign/{base,ofx,qif,generic}.py`,
> `tests/unit/test_foreign_import.py`, 82 tests, 53/53 mutations caught
> (14 over OFX, 17 over QIF and 22 over the CSV reader).
>
> **Every format lands on one shape.** OFX is SGML, QIF is a line
> protocol and the app exports are CSV with no two agreeing on a column
> name, so each reader produces `ForeignRow` and one function turns
> those into transactions. Three readers each building `Transaction`
> their own way would be three chances to compute the identity hash
> differently and three sets of duplicates on the second import - and
> there is a test that the same purchase read as OFX and as CSV hashes
> the same.
>
> **OFX is read as a tag stream, not as XML.** OFX 1.x leaves tags
> unclosed, so an XML parser fails on most of what banks hand out; this
> reads both 1.x and 2.x in about forty lines. A file that stops
> mid-transaction says so and keeps the complete rows above it.
>
> **A QIF file's date order is settled once for the whole file.**
> `03/04/2026` is the 3rd of April or the 4th of March depending on who
> wrote it, and guessing per row would read half a file one way and
> half the other. One date with a number above twelve decides it; a
> file where no date settles it says so rather than picking, and can be
> told which way round it is. **That logic was written inverted** and a
> test caught it immediately: a number above twelve in the *first*
> position means day-first, and I had it the other way.
>
> **The CSV reader works out the sign rather than assuming it.** Three
> shapes, each detected and each tested: a signed column, YNAB's
> outflow/inflow pair, and Mint's amount beside a debit/credit type. A
> file it cannot read names the heading it was missing, because "could
> not read your file" is not something anybody can act on. Hebrew
> headings are in the alias table, and a Windows-1255 file reads.
>
> **Categories are preserved where the format has them**, and the plan's
> "one without" is OFX - which has no field for a category at all, so
> every row comes back uncategorised and the test says so rather than
> treating it as a failure. A category arrives as the *name* the other
> application used; matching it to a category here is the import
> screen's decision.
>
> **Two guards were deleted.** The OFX date check refused a string too
> short to be a date, which `strptime` refuses anyway; and the QIF
> reader skipped `!Type:` headers, which match none of the field codes
> below them.
>
> **Still to wire up:** nothing calls these. The import wizard (S43) has
> no page for them, and `categories_in` is the list a mapping step
> would use - that step does not exist. A QIF split of several parts
> comes back uncategorised on purpose: this reader has no category ids
> and cannot build a real split, and the amounts are there for S22 to
> divide once it does.

**Depends:** S13
**Files:** `ingest/foreign/{ofx,qif,generic}.py`, `tests/unit/test_foreign_import.py`
**Build:** Readers for OFX, QIF and the CSV exports of common budgeting apps, mapping into the same pipeline.
**Done when:** Each format imports with categories preserved where present.
**Tests:** One fixture per format; a format with categories; one without.
**Out of scope:** —

### S52 — Onboarding
> **Done,** with one line of it unverified - see the last paragraph.
> `ui/wizards/onboarding.py`, `tests/ui/test_onboarding.py`, 73 tests,
> 85/85 mutations caught.
>
> **The no-recovery warning is a gate, not a label.** A test that asserted
> the sentence is on screen would pass on a wizard that let somebody walk
> straight past it. So the claim is tested three ways: a valid, confirmed,
> long-enough passphrase with the box unticked is *not* ready; pressing
> Continue then raises rather than quietly doing nothing; and no database
> appears on disk, which is the only form of it a person would care about.
> The sentence itself is S42's `NO_RECOVERY_WARNING` rather than a second
> wording - two wordings would mean one of them is the one somebody
> remembers.
>
> **The route is a pure function, so every route has a test.** The same
> decision S43 made. `path_through` gives the whole journey from two
> arguments, and the two rules it encodes are worth stating: no recovery key
> means no page about one, and *no accounts means no statement step*, because
> offering to import a statement with nowhere to put it is a dead end, and a
> first run is exactly when somebody cannot know why the button does nothing.
> `DONE` is deliberately not in the route - it is where the wizard stops
> being, not a page, and counting it would make a two-page first run
> announce itself as three.
>
> **This wizard crosses a line S43 never does.** The import wizard writes
> nothing until its last step and cancelling leaves the ledger untouched.
> Here step one *creates a database* and nothing afterwards can un-create
> one, so the point of no return is named: `Step.writes` is true for
> `PASSPHRASE` alone. The accounts step writes rows too, and the difference
> is real - a row can be deleted, where a database that exists cannot be made
> not to have existed.
>
> **"Usable in ten minutes" is tested as a count, because ten minutes is not
> assertable.** What makes a first run long is countable: how many things a
> person must supply before the application is usable. `REQUIRED_OF_A_NEW_USER`
> is three - a passphrase, its confirmation, the acknowledgement - and a test
> fills in exactly those three and insists that is enough to reach the end.
> A fifth mandatory step cannot be added without somebody changing that
> number on purpose.
>
> Eighty-five mutations, six survivors on the first run. Four were real
> holes and now have tests: a half-typed row counting as an account (which
> would have conjured a statement step out of a name somebody was still
> typing), the title not following the step, the wizard asking the first
> page whether it could continue instead of the page it was on, and
> `statement_imported` not recording anything. The other two were defensive
> code for a state this wizard cannot be in - both branches handling a
> locked session, when the accounts step is only reachable through
> `database_created`. No mutation of either could be told apart, so both
> were deleted rather than given tests.
>
> **One mutation found a bug that would only have appeared under a typing
> finger.** `route` is recomputed on every keystroke so the "Step 2 of 3"
> label can grow a statement step as soon as an account exists - and it was
> building the accounts to count them, which refuses a half-typed row. The
> first character of an account name raised out of a label repaint.
> `ready_count` counts instead of building.
>
> **Not verified: "a new user reaches a populated Overview in under ten
> minutes without documentation."** That is a claim about a person, and
> nobody who has not seen this code has tried it. What is verified is
> everything underneath it - the three fields, the gate, the skippable
> steps, a real database that opens with the passphrase afterwards. This
> note stays until somebody watches a first run.

**Depends:** S42, S43, S47
**Files:** `ui/wizards/onboarding.py`, `tests/ui/test_onboarding.py`
**Build:** The four-step first run from DESIGN.md §8, ending on Overview with real data. The passphrase step carries an unmistakable, honest warning that there is no recovery.
**Done when:** A new user reaches a populated Overview in under ten minutes without documentation.
**Tests:** Full path; skipping optional steps; the warning is acknowledged before proceeding.
**Out of scope:** —

### S53 — Hebrew and RTL
> **Done,** with the screenshot review outstanding and the wording unreviewed -
> see the last two paragraphs. `ui/i18n/`, `fintrack/locale/he.ts`, 239 strings
> translated, updates across 31 files in `ui/`, `tests/ui/test_rtl.py`,
> 55 tests, 51/51 mutations caught.
>
> **"No untranslated strings" is checked against the source, not by
> clicking.** `ui/i18n/audit.py` walks the AST of every screen the way S39's
> style guard walks it for hex colours, and two tests hold the result: every
> user-visible literal has gone through `tr`, and every one of them is in
> `he.ts`. A third holds the other direction - the catalogue carries nothing
> the interface does not say - so a renamed constant shows up as a failure
> rather than as a string quietly dropping out. A screen added next month is
> covered by all three without anybody remembering to extend a list.
>
> **The catalogue is read from the `.ts` XML, not from a compiled `.qm`.**
> Qt's usual pipeline runs `lrelease` over the file to produce a binary, and
> a translation that exists only after a toolchain step is one that silently
> vanishes on a machine where the toolchain is missing: the application comes
> up in English and nobody is told why. Two hundred entries parse in
> milliseconds.
>
> **A missing translation falls back to the English, not to a marker.** An
> interface with one English word among the Hebrew is readable; one with
> `!!Accounts!!` is a bug report written to the wrong audience. The missing
> ones are a test's business, not a user's - and an entry Qt Linguist marked
> *unfinished* counts as missing even when it has words in it, because a
> translator's draft on screen is worse than the source.
>
> **The retrofit was done by a script and corrected by the typechecker.**
> Two hundred and forty call sites across thirty-one files is not a hand
> edit, so an AST rewriter wrapped the literals and the prose constants, and
> turned `f"Check {name}"` into `tr("Check {}").format(name)` - the form a
> catalogue entry can be written against, where a translator may move the
> hole. Its first pass was too broad: it wrapped every name in a showing
> position, including `text` parameters of reusable widgets, glyph constants
> and `str(path)`. Mypy caught six of those as type errors and a review of
> the diff caught the rest, and the rule narrowed to what it should always
> have been - **literals and this module's own prose constants, never data.**
> A widget handed `text` by its caller must not translate it: the caller
> already chose the words, and two places deciding what a label says is worse
> than one place deciding wrongly.
>
> **Seventeen constants are named as *not* prose rather than guessed at.**
> Settings keys, Qt property values, font stacks, `strftime` patterns. Every
> heuristic that distinguishes `"critical"` the Qt state from `"balances"`
> the English word gets one of them wrong, so `NOT_PROSE` lists them by name
> and a test holds the list against the files.
>
> **S41 had written its own `isolate`; there is now one.** Both did the same
> thing and only one refused to wrap twice. A second copy of a Unicode rule
> is a second copy that can drift, so `widgets/money.py` imports the
> `i18n` one.
>
> Fifty-one mutations, eleven survivors on the first run. Ten were real holes
> and now have tests - among them an entry marked unfinished *with words in
> it*, a message with no translation element at all, `install` not handing
> back the catalogue it replaced, and `missing_from` returning an empty list
> for everything, which would have made the whole coverage test green for
> ever. One survivor was dead code: `apply` set a `language` property on the
> application that no stylesheet, screen or test ever read. One was a line
> that did nothing - `is_neutral` stripped the isolate characters before
> asking, and their bidirectional class is not strong, so `first_strong`
> walked past them anyway.
>
> **The sweep itself had a bug worth recording.** Writing a mutation and
> reverting it inside one filesystem mtime tick leaves a stale `.pyc`, the
> mutated source never loads, and the sweep reports a survivor that was never
> tried. It runs with bytecode off now. The failure is in the safe direction -
> false survivors, never false confidence - but it costs an afternoon.
>
> **Not verified: "every screen is correct in Hebrew RTL, verified by
> screenshot review."** Nothing here renders a screen and looks at it. What
> is verified is the layer underneath: the direction is set, the alignments
> and column orders mirror, every amount and date and tag is isolated, real
> Israeli merchant names sit beside negative amounts without the minus sign
> moving, and no string is left in English. Whether a particular custom-painted
> widget looks right in a mirrored layout is a thing somebody has to see.
>
> **Not verified: the Hebrew wording.** It has not been read by a native
> speaker. The strings are in one file, sorted, and `he.ts` says so in a
> comment at the top. Both of these notes stay until somebody does the work.

**Depends:** S47, S48, S49
**Files:** `ui/i18n/`, `fintrack/locale/he.ts`, updates across `ui/`, `tests/ui/test_rtl.py`
**Build:** Full Hebrew translation and RTL mirroring per DESIGN.md §10, including every custom-painted widget. Directional isolates around amounts, dates and tags so mixed-direction lines do not reorder. Numbers stay Latin.
**Done when:** Every screen is correct in Hebrew RTL, verified by screenshot review, with real Hebrew merchant names beside amounts.
**Tests:** Layout direction per screen; mixed-direction strings; chart axis mirroring; no untranslated strings.
**Out of scope:** Languages beyond Hebrew and English.

### S54 — Accessibility
> **Done,** except for the half that needs a screen reader - see the last
> paragraph. Updates across `ui/theme/`, `ui/views/`, `ui/wizards/`,
> `tests/ui/test_accessibility.py`, 89 tests, 40/40 mutations caught.
>
> **The audit walks a built screen, not the source.** S53's translation
> guard reads the AST, which is right for strings because a string is
> visible in the text. "Has an accessible name" is not: a control can be
> named by its constructor, by `_labelled`, by a loop three frames away, or
> not at all, and only the built widget knows which. So these tests
> construct eight screens and interrogate the real tree - every reachable
> control, the focus chain Qt will actually follow, every widget painted by
> a `state` property.
>
> **"Named" means a screen reader would say something useful.** A push
> button announces its own text; a line edit with neither name nor
> placeholder announces nothing, and a person listening hears "edit" and has
> to guess. That rule is written once, in `announced()`, and every screen is
> held to it.
>
> **Keyboard-only completion is tested by doing the task with keys.** Not by
> asserting a button exists and is enabled - by focusing it, sending Space,
> and checking the alert was dismissed, the reconcile was requested, the
> setting changed.
>
> **Contrast is computed, not eyeballed.** `tokens.luminance` and
> `tokens.contrast` are nine lines of WCAG arithmetic rather than a
> dependency, and the focus ring is measured against both surfaces in both
> themes: 3.92 and 4.13 on light, 5.73 and 5.12 on dark, against a 3:1 bar.
> The bar itself is pinned by a test, because a threshold that can be
> lowered to make a failing colour pass is not a threshold.
>
> **Font size propagates because there is one place it can.** Every size the
> stylesheet emits goes through `_font`, which goes through `tokens.scaled`,
> so there is no path by which one label keeps its 14px while the rest of
> the interface grows. Five steps are offered rather than a number: somebody
> choosing "larger" is not choosing 17px, and offering a number invites them
> to pick one the scale was never checked at. Rounding to whole pixels can
> collapse two adjacent rows into one, so a test checks the ordering holds at
> every offered step.
>
> **Two real defects, both found by the audit rather than by reading.**
> `_labelled` set a Qt buddy and no accessible name, so nine fields across
> Settings, Reports and Onboarding had a visible caption and nothing a
> screen reader could say - the offscreen platform exposes no buddy at all,
> and the helper now sets both. And the account-kind combo in the onboarding
> wizard had no name of any kind.
>
> **It also found a hole in S53.** `_labelled` was not in the translation
> guard's list of text-showing calls, so nine labels - *Theme*, *Period*,
> *Back up*, *Keep this many* - went past it and were silently staying
> English. That is the exact failure the guard exists to prevent, and the
> lesson is recorded in the list itself: a helper that puts words on screen
> belongs there however local it is. The catalogue is 255 entries now.
>
> Ten survivors on the first sweep, then two more once the anchors were
> repaired. Ten were real holes and now have tests: tabular figures
> surviving a resize, the picker quietly losing its smallest or largest
> step, the WCAG thresholds, the per-channel luminance weights, the gamma
> curve, a malformed colour, the buddy relation, the default size being the
> designed one, and - after the reports screen was added to the audit - its
> two pickers and its own `_labelled`. Two were redundant validation: a
> `check_scale` in `stylesheet` and one in `ThemeManager.__init__`, both of
> which could only agree with a check further down, and both deleted.
>
> **A note on how the sweep went wrong, because it nearly cost a bug.** Two
> sweeps were started at once over the same files. Each captured its own
> originals and restored them on the way out, so one of them put back a
> copy taken mid-mutation and silently un-translated the reports grouping
> combo. It was caught only because the next run reported the anchor as
> missing. One sweep at a time; and the sweep now decodes its child output
> as UTF-8, because a Hebrew assertion message crashed it on cp1252.
>
> **Not verified: that a screen reader announces every control
> *meaningfully*.** What is verified is that every control has something to
> announce, that the words are not empty, and that nothing is told by colour
> alone. Whether "Back up" is the right thing to hear at that moment is a
> judgement somebody has to make with NVDA or Narrator running. This note
> stays until they do.

**Depends:** S53
**Files:** updates across `ui/`, `tests/ui/test_accessibility.py`
**Build:** Accessible names and roles on every control, visible focus meeting contrast on both surfaces, complete keyboard operation, adjustable font size propagating through the scale, and a verification that nothing is conveyed by colour alone.
**Done when:** Every feature is reachable without a mouse; a screen reader announces every control meaningfully; the colour-alone audit passes.
**Tests:** Focus order per screen; accessible name coverage; font scaling; keyboard-only task completion.
**Out of scope:** —

---

## Phase 7 — Shipping

### S55 — Security test suite
> **Done.** `tests/security/{conftest,test_no_network,test_encryption,
> test_no_leaks}.py`, 29 tests. The plan's acceptance condition is met
> and was checked the way it asks: **a `urllib` call added to the
> import pipeline makes the suite fail**, and so does a bare socket
> opened while reading a statement. Both were introduced, watched to go
> red, and taken out again.
>
> **The network test takes the socket away and runs the real cycle.**
> `tests/unit/test_layering.py` reads the source and catches
> `import requests`; it cannot catch a dependency that opens a socket
> from C, a lazy import inside a function, or `urllib` reached through
> `importlib`. This patches every door - `socket`, `create_connection`,
> `getaddrinfo` and the rest - and then runs import, categorise, budget
> and report in one test, because a stage that only reached out when
> the stage before it had run would pass four separate tests and fail
> this one.
>
> **Every claim has a control**, and the controls are the half that
> matters. The marker strings are deliberately unnatural -
> `ZZQQ-CONFIDENTIAL-MERCHANT` cannot appear unless this application
> put it there - and the encryption suite writes the same strings into
> an *unencrypted* SQLite file and finds them, which is what proves the
> search works. "Found nothing" and "looked nowhere" produce the same
> green otherwise.
>
> **The amount is searched for twice**, as a person would read it and
> as the integer it is stored as. A leak test that only looked for
> "-8,204.37" would miss the way it is actually written.
>
> **The temp sweep reads content, not names.** A file called `tmpab12cd`
> is exactly as dangerous as one called `transactions.csv`, and
> `NamedTemporaryFile` produces the first kind. It sweeps the bundle's
> own folder too, because SQLite writes its journal beside the database
> rather than in the temp folder - and a journal of an encrypted
> database had better be encrypted as well.
>
> **Logging is captured at DEBUG**, which is the level somebody turns
> on when something is wrong and therefore the level most likely to say
> too much - and the one that ends up in a support email. A deliberate
> `logging.debug` of a merchant and an amount, injected into
> `TransactionRepository.add`, makes the suite fail; so does a
> deliberate temporary cache file.
>
> **Said out loud in the suite itself:** these tests run with Argon2
> turned down so they finish, and a test asserts that those parameters
> are *not* the application's - a security suite that quietly tested
> weaker settings than it ships would be worse than none.

**Depends:** S15, S34
**Files:** `tests/security/test_no_network.py`, `tests/security/test_encryption.py`, `tests/security/test_no_leaks.py`
**Build:** The suite that enforces the privacy claims. **The network-silence test** replaces `socket.socket` with an object that raises on any use, then runs a complete import → categorise → budget → report cycle. Encryption tests assert the raw file contains no plaintext merchant names. Leak tests confirm no financial values reach log files or temporary directories.
**Done when:** The suite passes, and deliberately adding a `urllib` call anywhere makes it fail.
**Tests:** This package is tests. Verify the guard works by introducing a violation and confirming the red.
**Out of scope:** —

### S56 — Packaging and performance
> **Done,** except the one thing that needs a second computer - see the last
> paragraph. `packaging/fintrack.spec`, `packaging/build.ps1`,
> `docs/USER_GUIDE.md`, `tools/screenshots.py`, `tests/performance/`,
> schema migration 004, 26 performance tests, 26/26 mutations caught.
>
> **Every row of the DESIGN.md section 5 table is a test, measured at the
> size the row names.** A hundred thousand transactions for the filter and
> scroll targets, a five thousand row file for the import, and the real
> Argon2 cost for unlock - every other suite in this project turns that
> down so it finishes, and this one must not, because "unlock in two
> seconds" is a claim about the parameters a real database is made with.
> Timings are best-of-five, which answers the question the target asks -
> *can this machine do it in the time* - where a mean would measure how
> busy the machine was.
>
> **Three of the six targets failed, and all three were real.**
>
> *The accounts screen took 112 ms against a 100 ms budget.* `standing_of`
> loaded every transaction of the account and handed them to
> `reconcile_series` to add up in Python - the same arithmetic one SQL SUM
> does, once per card, every time the screen is drawn. It is a SUM now. The
> candidate causes still need the rows, and the reconcile panel still loads
> them, but only when somebody asks to check an account.
>
> *That SUM was then 62 ms by itself.* The index from migration 001 covers
> `(account_id, charge_date)`, which finds the rows but does not carry
> `amount`, so SQLite read a hundred thousand table rows to add them up.
> Migration 004 adds `amount` to the index and the sum becomes index-only:
> 6.5 ms, and the screen 6 ms.
>
> *A month report took 250 ms against 300 ms, and the plan was the reason.*
> Every report excludes transfers with `transfer_id IS NULL`, which is true
> of every row in a household that has never recorded one. With no
> statistics SQLite reads an `IS NULL` as a selective equality test, picks
> `idx_txn_transfer` and walks the whole table; with them it uses the date
> index and takes 3 ms. So `Database.analyse` runs after an import - the
> one moment the table changes shape - and `PRAGMA optimize` runs on close,
> bounded to four hundred samples so that closing a window never waits on a
> scan. Asserted as a *plan* rather than a timing, because a fast machine
> would hide it.
>
> **The build is verified by running the binary, not by inspecting it.** A
> PyInstaller build that exits zero has collected some files; it has not
> shown that the SQLCipher DLL came too, and that is how this application's
> packaging actually breaks - the window opens, the unlock screen draws, and
> the first database fails. `--self-check` makes a real encrypted database
> in a temporary folder, writes a row, closes it, reopens it with the same
> passphrase and reads the row back. The built executable passes it. 94.7 MB,
> one file, no Python needed to start it.
>
> **That check was vacuous the first time and the build script said it
> passed.** The executable is windowed, built on the `runw` bootloader so
> double-clicking it does not flash a console - and a windowed process on
> Windows has no stdout and hands no exit code back to the shell that
> started it. `build.ps1` read an empty string and no exit code and reported
> success. It uses `Start-Process -Wait -PassThru` now and reads a report
> file the check writes, and the file ends `RESULT: PASS` so that an empty
> file cannot be mistaken for a good one.
>
> **The screenshots are rendered from the application, and they found
> things.** `tools/screenshots.py` builds each screen and grabs it to a PNG,
> so the user guide shows the real widgets with the real stylesheet rather
> than mock-ups, and `docs/images/` can be regenerated by one command. It
> also renders every screen in Hebrew, which is the screenshot review S53's
> note said was outstanding - and that review found **seventy-two
> untranslated strings** on six screens that every AST guard had passed:
> section headings, the display names of four enums, weekday names, the
> date-range presets. All of them reached the screen through a loop, a
> table lookup or a helper nobody had added to a list.
>
> So the guard is behavioural now. `test_no_english_survives_on_a_hebrew_screen`
> builds each screen with an empty database - empty so that every string on
> it is the application's own rather than a household's merchant names -
> reads every label, button and combo entry off the built widgets, and
> insists none of it is English. That is the test the AST guards kept
> failing to be, and it is the one a person would run by looking.
>
> **One of those was a bug already committed.** `View.CHART`'s enum value
> was `tr("chart")`, wrapped by S53's retrofit and invisible in English,
> where the translation of "chart" is "chart". A `StrEnum` value is what a
> saved view preference is written as, so in Hebrew this enum would have had
> different values than the ones on disk. There is now a guard that refuses
> a `tr` anywhere in an enum body, and `ui/i18n/names.py` holds the display
> names of the enums the interface shows, separately from their identifiers.
>
> **Not verified: that the `.exe` runs on a clean Windows machine with no
> Python installed.** It is built, and it passes its self-check here - but
> this machine has Python on it and the bundle may be finding something from
> it. The acceptance criterion names a clean machine and nobody has used
> one. `build.ps1` prints that in its own closing message rather than
> leaving it to this note. Also not done, and out of scope: code signing, so
> the first person to run it argues with SmartScreen.

**Depends:** all
**Files:** `packaging/fintrack.spec`, `packaging/build.ps1`, `docs/USER_GUIDE.md`, `tests/performance/`
**Build:** PyInstaller build producing one `.exe` with no Python needed on the target machine. Verify the SQLCipher binary is bundled correctly. The performance suite asserting every target in DESIGN.md §5. A user guide with screenshots.
**Done when:** The `.exe` runs on a clean Windows machine with no Python installed, completes the onboarding path, and meets every performance target.
**Tests:** Clean-machine smoke test; every performance target asserted.
**Out of scope:** Installers beyond a single executable; code signing.

---

### S57 - Assembling the application
> **Done.** `fintrack/ui/shell/application.py`, `fintrack/ui/shell/assembly.py`,
> `fintrack/ui/shell/preferences.py`, `fintrack/storage/secrets.py`,
> 48 + 17 + 17 tests.
>
> **The defect this package exists for: the application had never been
> assembled.** Fifty-six packages built an engine, nine screens, two
> wizards, a theme, a translation and an installer, and every one of them
> passed its own tests. Nothing had ever put them together. Running the
> built `.exe` gave a window with a working sidebar and nine `EmptyState`
> placeholders - no view was imported outside `tests/`, the onboarding
> wizard was reachable from nowhere, and the first thing anybody saw was a
> screen saying what would eventually be on it.
>
> Four joins were missing and none of them could be seen from inside a
> package. Eight screens emitted `drill_through` and nothing received one,
> so clicking a figure did nothing on every screen at once.
> `SettingsView.setting_changed` had no listener, so choosing dark mode
> saved "dark" and left the window white until a restart.
> `TransactionsView` was the only screen with no `refresh`, so an import
> wrote its rows and the table went on showing what it had read before.
> And no `SettingsStore` backed by `QSettings` existed, so nothing a
> person changed survived closing the window.
>
> `assembly.py` is the adapter from repositories to the core's dataclasses,
> and it lives in `ui/shell` rather than `services/` because `budget_rows`
> already lives in `ui/views/figures.py` and a service may not import `ui`.
> Two gaps are documented in it rather than faked: `Sweep.unparsed` needs a
> column `ImportBatch` does not have, and `forecast`/`safe` need an
> assembler for `Expected` items that nothing provides.
>
> **Remembering the password** is Windows DPAPI through `ctypes`, with the
> resolved database path as entropy so a sealed blob opens only on the
> machine, the Windows account and the database it was made for. The
> twelve-character minimum became advice in the same pass: an application
> holding one person's data on one person's computer, with no account and
> no administrator, has nobody to set a password policy on behalf of, and
> the floor sent people to a sticky note. The screen now says the one thing
> that matters - nothing can recover it - and refuses only an empty box.

**Depends:** S39-S56
**Files:** `fintrack/ui/shell/application.py`, `fintrack/ui/shell/assembly.py`, `fintrack/ui/shell/preferences.py`, `fintrack/storage/secrets.py`
**Build:** The window that owns the session: a gate showing onboarding or the unlock card, nine real screens mounted over an open database and unmounted on lock, preferences that persist, and a password this computer can remember.
**Done when:** The built `.exe` opens, creates a database, imports a statement and shows the rows - without a test harness anywhere in the path.
**Out of scope:** The two documented gaps in `Sweep`; a second profile.

---

### S58 - Every control does something
> **Done.** `tests/ui/test_wiring.py` (10 tests), `fintrack/ui/widgets/scroller.py`,
> eleven controls connected, three layout defects fixed.
>
> **Written because the same defect kept arriving by hand.** Every
> interface fault found in this project has had one shape: a part that was
> built, tested on its own, and never connected. Unit tests cannot see it -
> each part passes the whole time, because the defect is never *in* a part
> but in the gap between two, and a test that builds one part in isolation
> builds the gap along with it.
>
> So the audit builds the assembled window and asks Qt itself, through
> `isSignalConnected`, two questions no single-screen test can ask: does
> every button have anything listening, and does every signal this project
> declares have anything listening. It asks Qt rather than the source
> because a `connect` in a branch that never runs is not a connection and
> the source cannot tell the difference.
>
> **It found eleven controls that did nothing.** "Back up now" wrote no
> backup. Export wrote no file - `ReportsView._export` is one `emit` and
> nothing more, which the button audit cannot see because the button *is*
> connected; only asking who listens finds it. "Check" on an account card
> did nothing, and `ReconcilePanel` had never been instantiated anywhere in
> the package. "Save view" was built, added to the bar and connected to
> nothing, beside a `save_current_view` written for it and never called.
> Categorise, Tag and Split were three dialogs reachable from nowhere.
> And `SystemLockWatcher` was written, exported and never built, so sleep
> and screen lock left an unlocked database on screen - a security
> feature that existed only in its own tests.
>
> The remaining nine signals are **announcements** rather than requests and
> are listed with a reason each. The distinction is the one the file turns
> on: a request nobody hears is a dead control, an announcement nobody
> hears is not.
>
> **Three layout defects in the same pass.** The settings screen asked for
> 1,173px in a 618px page area and, given no way to scroll, Qt divided the
> space among the rows and went below their own stated minimum - a column
> of overlapping captions over two-pixel fields, which reads as a graphics
> fault rather than a layout bug. Every empty state cut its sentence in
> half, from an aligned layout handing a word-wrapped label its hint width
> and a 48px margin taking more than half a 170px card. Spin boxes lost
> their arrows to the theme's border rule and drew two bare strokes.
> `test_a_screen_either_fits_or_scrolls` now holds the first for every
> screen at once - its first version passed everything, including the
> broken screen, because `QAbstractScrollArea` matches the `QListView`
> inside every combo box.

**Depends:** S57
**Files:** `tests/ui/test_wiring.py`, `fintrack/ui/widgets/scroller.py`, `fintrack/ui/shell/application.py`, `fintrack/ui/shell/main_window.py`
**Build:** An audit of the assembled window that fails when a control has no listener, plus the wiring it found missing.
**Done when:** Every button on every screen does something, and every signal that asks for something is heard.
**Out of scope:** Deleting the announcement signals; a second profile.

---

### S59 - The first real statement
> **Done.** `fintrack/ingest/pipeline.py`, `fintrack/ingest/normalize.py`,
> `fintrack/ingest/templates.py`, `fintrack/ingest/banks/cal-card-xlsx.json`,
> `tests/fixtures/statements/cal_card_xlsx.xlsx`, 14 tests, 14 of 14
> mutations killed.
>
> **A real Cal export imported as twenty-one unreadable rows and nothing
> else.** S16's note said the first real file would correct the templates;
> this is that file, and it corrected three things rather than one.
>
> **The wrong template matched, confidently.** Cal's Excel download is not
> the CSV `cal-card` was written for, so `cal-card` was disqualified on
> format and `isracard-card` won on 4 of its 6 header cells - 0.67, above
> the threshold, with every other template at zero, so the margin rule was
> satisfied too. Its map puts the amount in column 4, which in this file
> holds the word `רגילה`, and its `header_row` is one row high, so the
> header itself was read as a transaction. The margin rule assumes the
> registry is dense enough for a near-miss to have a rival. With eight
> templates and generic Hebrew card headings, it is not, and a wrong match
> is the failure this project most wants to avoid. The new template makes
> this file score 1.00, which is a fix for this file and not for the
> class; that is recorded in `banks/__init__.py`.
>
> **The pipeline read the file before it knew what it was reading.** A
> reader renders a typed date cell in the format the template expects, so
> that a `datetime` and a string take one path through normalisation. But
> matching needs the header, and the header comes from reading - so the
> first read has no template, every date in a workbook came back as ISO,
> and the matched template's `%d/%m/%Y` called all of them unreadable.
> Every test passed, because every one of them handed the template in.
> `preview` now reads the file again once it has chosen.
>
> **The file states its charge date and nobody was reading it.** Cal gives
> no charge-date column and prints `עסקאות לחיוב ב-02/01/2027` once, three
> rows above the header. Without it the account's billing day has to model
> the cycle, and on this file that put the four purchases from 29 November
> to 1 December a month early - wrong in a way nothing on the screen could
> have revealed. `Template.charge_date_line` is a regex with one group,
> searched only in the rows above the header, and a stated date now beats
> the billing day while a per-row column still beats both.
> `dates_are_same_source` stays down for it, because the file said it.
>
> **The file is a card statement belonging to the person who reported it.**
> Nothing from it is in this repository. `cal_card_xlsx.xlsx` reproduces
> its *shape* - typed date cells, newlines inside header cells, three rows
> above the header, a footer sentence below the data - with the same
> invented merchants every other fixture uses.
>
> **Still open, and found by the same file:** `cutoff_days` is plumbed from
> `Account` through to `israeli_billing_cycle` and no account can set it,
> so every card file without a stated charge date still gets cycle
> boundaries from a model with its only tuning knob nailed to zero.

**Depends:** S15, S16
**Files:** `fintrack/ingest/pipeline.py`, `fintrack/ingest/normalize.py`, `fintrack/ingest/templates.py`, `fintrack/ingest/banks/cal-card-xlsx.json`
**Build:** Read a real Israeli card statement: the template that fits it, the re-read that lets a workbook's typed dates reach the template that matched, and the charge date a statement states once instead of per row.
**Done when:** The export that imported as twenty-one unreadable rows imports as nineteen transactions with the charge date the statement printed.
**Out of scope:** A per-account billing cutoff; a general fix for templates that over-match on shared headings.

---

### S60 - A sidebar you can read
> **Done.** `fintrack/ui/theme/icons.py`, `fintrack/ui/shell/sidebar.py`,
> `fintrack/ui/shell/main_window.py`, `fintrack/ui/theme/tokens.py`,
> 13 tests, 9 of 9 mutations killed.
>
> **The application opened at the one width that hides its own
> navigation.** With nothing remembered, `_restore_geometry` resized to
> `MIN_WINDOW_WIDTH` x `MIN_WINDOW_HEIGHT` - and the minimum width is also
> `SIDEBAR_COLLAPSE_BELOW`, so the first window anybody ever saw had nine
> unlabelled marks down its side and no names anywhere. The state the
> design describes as a fallback was the only state a new user had been
> shown, and every test passed because each one resized the window before
> looking at it. It now opens at 1440x900, clamped to the attached screen.
>
> **The marks themselves could not be fixed from this side.** They were
> single Unicode characters - `■`, `≡`, `◐`, `⚠`, `⚙` - and Windows drew
> seven of them as faint grey outlines from Segoe UI and substituted the
> last two from Segoe UI Emoji, in full colour, at a different size. One
> list, two typefaces, two colour models. Font fallback is the system's
> decision; a variation selector does not override it when the primary
> family has no glyph at all. So the nine are drawn instead, as
> `QPainter` paths on a 24-unit grid, in the palette's ink and again in
> the accent - `QIcon.State.On`, which Qt picks itself for a checked
> button, so the marked screen's icon changes colour with its label.
>
> **And the drawings came out clipped, which looked deliberate.** A
> `QPainter` on a pixmap carrying a device pixel ratio already works in
> logical units and applies the ratio itself; scaling by it as well scaled
> twice, so at 125% - the display this was found on - a 24-unit drawing
> landed on a 20-unit canvas and every icon lost its right-hand quarter.
> The calendar had no right edge and the dashboard had two tiles instead
> of four. The test for it is a fact about pixels rather than a look: no
> drawing goes past unit 22 of 24, so none may put ink in the last row or
> column, and a clipped one ends exactly there.

**Depends:** S57, S58
**Files:** `fintrack/ui/theme/icons.py`, `fintrack/ui/shell/sidebar.py`, `fintrack/ui/shell/main_window.py`
**Build:** A window that opens at a size the design was drawn for, and nine navigation icons that are drawn rather than borrowed from whatever font the operating system picks.
**Done when:** A first run shows nine named screens, each with its own mark, in both themes and at every display scale.
**Out of scope:** An icon anywhere but the sidebar; a user-chosen opening size.

---

### S61 - A calendar with something on it

> **Done.** `fintrack/ui/views/figures.py`, `fintrack/ui/views/calendar.py`,
> `fintrack/storage/repositories.py`, `fintrack/ui/widgets/feedback.py`,
> `tests/ui/test_with_data.py` (new), 42 tests, 15 of 15 mutations killed
> across S61-S63 with three controls surviving.
>
> **A screenshot of January 2027 showed the same figure on every day.**
> That number was the running balance carried forward, so it was not
> itself wrong - but underneath it was something that was. `TransactionFilter`
> read an empty tuple of account ids as "no filter" rather than "no
> accounts", and `figures.cash_account_ids` returns an empty tuple for a
> ledger whose only account is a credit card. So every card purchase was
> drawn as cash leaving a current account that did not exist, on the
> calendar, in the Overview's "coming up" list and in the end-of-month
> projection - under a cash balance of zero that contradicted the items
> beside it. An empty selection must narrow to nothing and never widen to
> everything; the clause is now spelled `0 = 1` and named, because SQLite
> has no `IN ()` and the honest answer has to be written out.
>
> **The same screenshot showed nineteen empty rounded rectangles.** The
> "what is due this month" panel had no scroll area, and an Israeli card
> statement is twenty rows debited on one day. Given less height than its
> children need and nowhere to scroll, Qt does not clip and does not
> scroll: it divides the space and takes every row below its own minimum.
> The rows were still there, drawn at a fraction of their height, which on
> screen is a column of blank boxes.
>
> **Then the calendar was correct and empty, which was no better.** With
> cards properly excluded, a card-only ledger - the first real user's
> ledger - had nothing to draw. The cash basis was the only question the
> screen could ask and it has no answer for somebody with no current
> account. So there are two calendars now and a switch between them: "when
> I bought it" (every account, purchase date, each day showing its own
> total) and "when it leaves my account" (cash accounts, charge date,
> balance carried forward). No balance is carried across purchase dates and
> no day is flagged negative there, because a purchase made today has moved
> no money today.
>
> **`tests/ui/test_with_data.py` is the part that generalises.** Every
> screen guard in the suite ran against the assembled window over a
> database with one account and no transactions, and an empty state fits
> anywhere - so the guards passed through all of this. The new file is the
> same window over a ledger with a month in it, and it asks the three
> questions a person would ask by hand: does every screen still fit or
> scroll, does every figure that claims to sum its rows equal them, and
> does any screen show a row it filtered out. Both defects above were put
> back one at a time afterwards and it objected to each.
>
> **And it found a fourth thing, in the tests themselves.** Four full-suite
> runs this session died around 5% with a Windows access violation.
> `test_application.py` patched `QMessageBox.information` on a code path
> that had become `QMessageBox.question` earlier in the same session, so
> the patch intercepted nothing and a real modal dialog opened inside the
> test process and waited for a click. A monkeypatch that names a function
> the code no longer calls fails silently in the worst way available: the
> earlier assertions still pass. There is now a control that makes every
> dialog entry point raise, so the next one is a failure rather than a
> hang.

**Depends:** S32, S57, S59
**Files:** `fintrack/ui/views/figures.py`, `fintrack/ui/views/calendar.py`, `fintrack/storage/repositories.py`, `tests/ui/test_with_data.py`
**Build:** A calendar that shows a card-only ledger's spending, a filter that cannot widen when it is empty, and a screen audit that runs over data instead of over an empty database.
**Done when:** The calendar shows nineteen purchases on the days they happened, and every screen fits or scrolls with a month of transactions in it.
**Out of scope:** The monthly card-debit row (S30) that would let the cash basis show a card's charge day; a remembered choice of basis between sessions.

---

### S62 - The conventions issuers disagree about

> **Done.** `fintrack/ingest/banks/` (3 templates), `tests/fixtures/statements/`
> (3 fixtures), `fintrack/ingest/banks/__init__.py`, `tests/unit/test_bank_templates.py`,
> 7 tests.
>
> **The hard part of reading statements is not the columns.** A column
> layout is a mapping and mappings are easy. What is hard is that issuers
> disagree about what a number *means*, and a file read with the wrong
> convention imports cleanly, balances perfectly, and is wrong in every
> row. The nine fixtures here said the same four purchases in nine shapes,
> which exercises nine layouts and one convention. Three more were added
> for the disagreements:
>
> *The sign.* A card statement is a bill - it lists what you owe - so a
> purchase is written `100` and a refund `-38.60`. A bank export is a
> ledger, so the same purchase is `-100`. `onezero_current.csv` is the only
> fixture here written the second way. Reading it with a card's convention
> inverts every amount while every total still adds up, which is why the
> golden test asserts signed amounts row by row and not a sum.
>
> *Whether there is a sign at all.* `SignConvention.TYPE_COLUMN` - an
> unsigned amount column plus a word, חובה or זכות - has been in
> `templates.py` since S09 with nothing shipped that used it. The only
> thing testing that branch was a unit test of the parser. `fibi-current`
> uses it now.
>
> *The rows that are not plain purchases.* `diners_card.xlsx` carries a
> two-digit year, an instalment whose amount is that month's share rather
> than the whole purchase, a refund whose sign runs the other way from
> every row around it, and a total row that is not a transaction.
>
> **Writing the third one broke the second real thing in the project.**
> `diners-card`'s header signature was a subset of `cal-card-xlsx`'s, so
> both scored 1.0 on Cal's own file, the margin rule refused to choose, and
> the one measured export in the repository stopped importing. Two header
> cells now keep them apart and both templates say why. The hazard is the
> same one recorded against `isracard-card` in S59: generic Hebrew card
> headings are shared between issuers, and a registry of near-identical
> signatures is where that bites.
>
> **`fibi_current.csv` is the one fixture here that is deliberately not the
> real bytes.** Israeli bank CSVs are Windows-1255, and a cp1255 file
> double-clicked outside a Hebrew system locale opens in Excel as `úàøéê`.
> A fixture nobody can open is a fixture nobody checks, and
> `discount_current.csv` still carries the cp1255 path, so this one is
> UTF-8 with a byte-order mark and the builder says why.
>
> The layouts are still modelled rather than measured - public descriptions
> and open-source parsers, since no issuer publishes a spec - and each one
> says so in its own notes. `cal-card-xlsx` remains the only measured
> template, and a test counts them.

**Depends:** S16, S59
**Files:** `fintrack/ingest/banks/fibi-current.json`, `fintrack/ingest/banks/onezero-current.json`, `fintrack/ingest/banks/diners-card.json`, `tests/fixtures/statements/build_fixtures.py`
**Build:** Fixtures and templates for the conventions issuers differ on, rather than for more institutions that differ only in column order.
**Done when:** All three sign conventions are shipped and exercised by a real file, and a refund arrives positive whichever way the file that carried it writes its purchases.
**Out of scope:** Doing arithmetic about instalments (S35); a real measured template for any of these three.

---

### S63 - The screen, read in the language it ships in

> **Done.** `fintrack/ui/widgets/text.py` (new), `fintrack/ui/widgets/money.py`,
> `fintrack/ui/views/calendar.py`, `fintrack/ui/shell/sidebar.py`,
> `fintrack/locale/he.ts`, `tests/ui/test_theme.py`, `tests/ui/test_screens_a.py`,
> 9 tests, 15 of 15 mutations killed, 3 controls surviving.
>
> **A screenshot showed `312.40-` where a price should be.** Two faults in
> one string. The cell drew `QLabel(f"{name} {amount.format()}")`, and a
> concatenated label gives the bidi algorithm no isolation, so in a
> right-to-left cell the minus sign floats away from its digits and lands
> on the far side. The same label, given less width than its text, does
> not elide - `QLabel` cuts - and in Hebrew the cut lands on the visual
> left, which is where the digits are. `-₪326.13` was drawn as `13`:
> still a number, still plausible, wrong by a factor of twenty-five. A
> blank would have been safer, because a blank is visibly missing.
>
> So a cell row is two widgets now. `MoneyLabel` carries the isolation
> and keeps its width; `Eliding` - a `QLabel` that measures its own text
> and ends it with an ellipsis, with the full string on a tooltip - gives
> way instead. The rule is that the name yields and the figure survives,
> and it is asserted of every amount on all nine screens.
>
> **Fixing the cells revealed the identical fault in the panel beside
> them**, which no test had looked at, and which was found only by
> rendering the screen in Hebrew and reading it. That is the uncomfortable
> part: the audit added in S61 ran over this screen throughout and was
> measuring the height axis while the defect was on the width axis.
>
> **The suite then started dying with a Windows heap corruption.** Four
> UI modules, exit code 0xC0000374, no traceback. It was mine, proved by
> running the same four modules in a worktree at the previous commit -
> green there, crashing here. The cause was the sidebar answering
> `QEvent.Type.PaletteChange` by calling `setIcon()` on nine buttons.
> `PaletteChange` is *posted*, not sent, so those handlers run while
> `setStyleSheet` is still walking the widget tree: the handler rewrote
> the tree the walk was iterating. A single-shot `QTimer` owned by the
> sidebar moves the redraw to after the walk. Verified cured by the same
> comparison, and the test for it needs two `processEvents()` turns -
> unchanged after the first, changed after the second - because one turn
> is exactly what a posted event has not had yet.
>
> **And the Hebrew audit caught something older than this session.** The
> sidebar rendered `screen.value` with no `tr()` at all, so the nine
> navigation labels had always been English; four of the nine had no
> Hebrew string anywhere in `he.ts`. Eleven entries were added and the
> labels, tooltips and accessible names all go through `tr()` now. The
> icon lookup still uses the English key, because that is a dictionary
> key and not text anybody reads. **These eleven strings have not been
> read by a native speaker**, which extends the caveat standing against
> S53 rather than clearing it.
>
> **What the sweep found that the tests did not.** Six of the eighteen
> mutations survived the first run, and a seventh no longer applied
> because the code beneath it had been restructured. Four were real gaps
> and now have tests: the purchase-date placement, an empty account
> tuple read as "every account", the panel's scroll area, and the
> panel's elision. The placement one is the uncomfortable one. The
> calendar's whole reason for existing is that a card purchase shows on
> the day it was bought, and the line that decides this could be changed
> to use the charge date with nothing objecting - because every row in
> the shared fixture has its two dates on the same day, and the test
> that claimed otherwise in its own docstring was passing on a
> difference of *accounts* instead. A test that passes for a reason
> other than the one written on it is worse than a missing test, because
> it is counted.
>
> **Two were equivalent rather than untested, and are controls now.**
> Taking out the explicit empty-tag branch changes no answer, because
> SQLite permits `IN ()` where most engines do not and the fallback
> subquery finds nothing either; the branch stays so the rule does not
> rest on one dialect's tolerance. And `MoneyLabel`'s size policy turns
> out not to be what keeps an amount intact - measured across nine
> screens at three widths, the narrowest below the supported floor,
> making it compressible changes nothing, because the `Eliding` name
> beside it yields first. The comment in `money.py` used to claim that
> line was the fix. It now says what the measurement says.

**Depends:** S60, S61
**Files:** `fintrack/ui/widgets/text.py`, `fintrack/ui/widgets/money.py`, `fintrack/ui/views/calendar.py`, `fintrack/ui/shell/sidebar.py`, `fintrack/locale/he.ts`
**Build:** Amounts that survive a cramped right-to-left row, a sidebar that repaints without corrupting the heap, and nine navigation labels that are translated.
**Done when:** No amount on any screen is drawn narrower than its own digits at any width the application supports, and the suite runs the UI modules without an access violation.
**Out of scope:** A native speaker's review of the Hebrew (still owed); the pre-existing whole-directory failure in `tests/ui`, which predates this work and is recorded as a known defect.

---

## Order and parallelism

```
S01
 ├─ S02 ─ S03 ─ S04 ──────────────┐
 ├─ S05 ─ S06 ─ S07 ─ S08 ────────┤
 └─ S09 ─ S10 ─ S11 ─┬─ S12       │
                     └─ S13 ─ S14 ─ S15 ─┬─ S16
                                         ├─ S17  S18
                        S19 S20 ─ S21    │
                        S22 S23 S24 ─ S25 ─ S26
                        S27 ─ S28 ─ S29
                        S30 ─ S31 ─ S32 ─ S33
                        S34 ─ S35 ─┬─ S36 ─ S38
                                   └─ S37
 S39 ─ S40 ─ S41 ─┬─ S42
                  ├─ S43  S44 ─ S45  S46
                  └─ S47  S48  S49
                     S50  S51  S52 ─ S53 ─ S54
                     S55  S56
```

**Can run in parallel from the start:** S02/S03 (core primitives), S05 (crypto), S09 (sniffing).
These share only S01.

**Can run in parallel after Phase 2:** the whole of Phase 3 (S19–S26) splits cleanly — merchants,
rules, splits, tags and transfers touch different files.

**Must be sequential:** S13 → S14 → S15, because each consumes the previous one's output shape.
S39 → S40 → S41, because the UI stack builds upward.

**The critical path** runs S01 → S05 → S06 → S07 → S13 → S14 → S15 → S39 → S40 → S41 → S43. Nothing
is demonstrable until that chain is complete, so it should be staffed first.

**Highest-risk packages**, worth attention before the schedule depends on them:

| Package | Risk |
|---|---|
| ~~S06~~ | ~~SQLCipher on Windows relies on a community wheels fork.~~ **Resolved** — verified working, see the note on S06. |
| S12 | PDF table extraction will not work for every statement. Budget for partial success. **Still true after S12**: it works on the fixtures, and the first real statement will find a layout the corridor rule gets wrong. |
| S16 | Bank formats drift; templates break. The wizard matters more than the built-ins. |
| S24 | Transfer matching has real edge cases, and errors here corrupt every report. |
| S36 | CPI-linked amortization is intricate; verify against a real lender statement. |
| S44 | The 100,000-row performance target constrains the design — do not discover this late. |
