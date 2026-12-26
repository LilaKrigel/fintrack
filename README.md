# FinTrack Local

A personal and household finance manager that runs on your own computer, reads the files your
bank and credit card company already give you, and never sends a single byte anywhere.

No bank passwords. No Open Banking. No account linking. No cloud. No subscription. You download
the statement you are already entitled to download, drag it onto the window, and the app does the
rest. Everything it learns about you is stored in one encrypted file that only your passphrase
opens.

**Start here:** [Running it](#running-it) — install, launch and test in four commands

**Documentation:** [Design](docs/DESIGN.md) — architecture, data model, visual system and screens ·
[User guide](docs/USER_GUIDE.md) — importing a statement, reading the screens, keeping your data safe

---

## Why this exists

Every budgeting app asks for the one thing you should never hand over: access to your bank
account. The ones that do not want your password instead want your data on their servers. And
almost none of them understand how money actually moves in Israel:

- A purchase made on 20 November is debited on 10 December. "What did I spend in November?" and
  "what left my account in November?" are two different questions with two different answers, and
  most apps can only answer one.
- An installment deal — a ₪3,600 sofa split into 12 payments — is one purchase, twelve cash
  flows, and a ₪3,300 debt you still owe. Three different numbers, all of them true.
- Water, electricity and arnona arrive every two months, so a monthly average misleads in both
  directions.
- Statements come as CSV, as real XLSX, as HTML files that have been given an `.xls` extension,
  as PDFs, and in Windows-1255 as often as UTF-8.
- A mortgage is not one loan. It is three or four tracks — prime, fixed unlinked, CPI-linked,
  variable — that amortize differently, and the linked tracks *grow* when the index rises.

FinTrack Local is built around these facts rather than around an American checking account.

---

## Core principles

**Private because it is impossible to be otherwise.** The app has no server, no account, no
telemetry and no network code in the path from import to report. This is not a promise in a
privacy policy; it is a property of the build, and there is a test that enforces it (see
[How it is tested](#how-it-is-tested)).

**Your data stays readable.** Encrypted at rest, but one menu item writes the whole database out
as plain CSV and JSON. If this project is abandoned tomorrow, nothing is trapped. An app that
holds your data hostage is not privacy software.

**Right before clever.** Every automatic decision — a category guessed, a duplicate dropped, a
transfer matched — is visible, listed, and reversible in one click. The app never silently
deletes a transaction, and it says when it is unsure instead of quietly guessing.

**Israeli out of the box, generic underneath.** Ready-made parsers for the real banks and card
issuers, Hebrew interface, shekel base currency, 10th-of-the-month billing cycles — all sitting on
an engine that knows nothing about any particular country, so adding a new bank is a mapping file,
not a code change.

**The engine is not the window.** All logic is plain Python with no interface dependency. The
desktop window is one consumer of it; a phone app, a command line or a notebook could be another.

---

## What it protects you from, and what it does not

Security claims are worthless without a threat model. Here is the honest one.

| Threat | Protected? | How |
|---|---|---|
| A company selling or leaking your spending history | **Yes** | There is no company and no server. The data never leaves the machine. |
| Your bank credentials being stolen from the app | **Yes** | The app never has them. It cannot log in to anything. |
| A stolen or lost laptop | **Yes** | The database is encrypted with AES-256. Without the passphrase the file is noise. |
| Someone else using your unlocked computer | **Mostly** | Auto-locks after idle, on screen lock and on sleep; the passphrase is required again. |
| A cloud backup of your machine exposing your finances | **Yes** | The file that gets backed up is the encrypted one. |
| A network attacker | **Yes** | Nothing listens on a port and nothing dials out. |
| Malware already running as you, while the app is unlocked | **No** | It can read your screen and your memory. No user-space app can stop this. |
| A memory dump taken while unlocked | **No** | Python cannot reliably wipe keys from memory. Said plainly rather than hand-waved. |
| You forgetting your passphrase | **No** | No recovery, no reset, no backdoor. That is the point. Write it down and keep it on paper. |
| Files you export | **No** | A CSV export is plain text. The app warns every time and offers an encrypted export instead. |

**Why a native window and not a browser.** The earlier course projects ran a local web server and
opened a browser tab. For photos that is fine; for finances it is not. A local HTTP server is an
open port that other processes on the machine can try to talk to. A PySide6 desktop window has no
server, no port, no browser and no cross-site anything. There is no network attack surface to
defend, because there is no network interface at all.

**How the key works.** The database is encrypted with a random 256-bit *data key* you never see.
That data key is then wrapped twice over: once with a key stretched from your passphrase by
Argon2id, and once with a key derived from a written-down recovery key. Your passphrase itself is
never stored.

This arrangement is what makes three things possible. Changing your passphrase is instant however
large your database, because only the wrapper is replaced and the data itself is never rewritten.
A recovery key can exist at all, since two independent wrappers open the same data key. And an old
backup still opens after a passphrase change, because it was sealed with the data key rather than
with the passphrase.

The Argon2id cost is **measured on your machine** when the database is created, not fixed in
advance — a setting that takes a second on a modest laptop takes a fraction of that on a fast one,
and an attacker is running the fast one. The chosen parameters are stored so they can be raised
later without breaking existing databases.

---

## The part that makes the numbers right

Most of the work in a finance app is not charts — it is making the arithmetic honest. The six
things below are what separate a correct ledger from a pretty one, and they are designed in from
the start rather than patched on later.

### Transfers are not spending

Moving ₪5,000 from checking to savings is not an expense. Paying the credit card bill is not an
expense either — the individual purchases already were. An app that misses this reports you as
spending roughly twice what you spend, and no amount of categorising fixes it.

FinTrack matches the two legs of a transfer after every import: equal amounts, opposite signs,
two of *your* accounts, a few days apart. A matched pair touches neither income nor expense. Only
the confident matches are made — a pair with an unexplained gap, or two equally good answers, is
counted and left alone, because welding two unrelated rows together removes a real expense from
every report with nothing on screen to notice.

The monthly card debit usually has only one leg: the bank statement shows the debit, and the card
statement shows the purchases it paid for. Nothing pairs them, so it is filed under a category of
kind *transfer* instead — which keeps it out of every spending figure just the same. Checking the
debit against the sum of its billing cycle is not built yet.

### Every transaction carries two dates

- **Purchase date** — when you bought it. Answers "what did I spend on restaurants in November".
- **Charge date** — when the money actually leaves the account. Answers "will I be overdrawn on
  the 10th".

Every report states which of the two it is using, and you can switch. Israeli users need this
constantly and almost no foreign app offers it.

### Money is never a floating-point number

Amounts are integer agorot. `0.1 + 0.2` problems do not exist, a total over 10,000 rows reconciles
to the agora, and the balance tests can assert exact equality instead of "close enough".

### Balances must reconcile, and the app checks

Every account has an explicit opening balance. After each import the app computes
`opening + Σ transactions` and compares it with the closing balance printed on the statement. If
they differ you are told immediately, with the size of the gap — rather than discovering six
months later that the net worth chart has quietly been wrong.

### Duplicates are flagged, not silently dropped

Two ₪14 coffees from the same café on the same day are not a duplicate; a re-imported overlapping
statement is. A hash of date, amount, merchant and card cannot tell them apart, so FinTrack adds an
occurrence index within each (date, amount, merchant) group and remembers the source file and row
of every transaction. Certain duplicates are skipped and listed; uncertain ones go to a review
queue where you decide. Any import can be undone as a unit, restoring the database exactly.

### Dates are never guessed

`03/04/2026` is the 3rd of April in Israel and the 4th of March in America. Guessing is how
finance apps silently corrupt a year of data. Each import template stores its date format
explicitly, and an unfamiliar file asks once rather than assuming.

---

## Features

### 1. Getting the data in

- **Formats:** CSV, XLSX, legacy XLS, HTML-pretending-to-be-XLS (what several card issuers
  actually hand you), and tables extracted from PDF statements.
- **Encodings:** UTF-8 with or without BOM, Windows-1255, ISO-8859-8. Detected on first import,
  then stored in the template so it is never re-detected wrongly.
- **Ready-made templates** for the common Israeli banks and card issuers, so the usual files
  import with no setup at all.
- **Mapping wizard** for anything else: a preview of the file with dropdowns for which column is
  the date, the amount, the merchant, the card number. Sign conventions (negative-is-expense vs.
  separate debit/credit columns) are part of the template. Save it once and that bank is a
  one-click import forever after. Templates are plain JSON files you can share with a friend.
- **Drag and drop a whole folder** of statements; each file is routed to its template by content
  fingerprint, not by filename.
- **Import preview before anything is written:** how many rows, how many new, how many duplicates,
  how many could not be parsed, and what the closing balance check says. Nothing touches the
  database until you confirm.
- **Installment deals** are recognised ("payment 3 of 12") and recorded three ways at once: the
  full purchase on its original date, this month's payment in cash flow, and the remaining balance
  as a liability with a schedule of what is still coming.
- **Foreign currency** transactions keep both the original amount and the billed shekel amount.
  The billed amount is always the primary figure, so no exchange-rate lookup is ever required.
- **The original files** can optionally be kept inside the encrypted database, so you have the
  evidence behind every number without leaving statements lying around your Downloads folder.

### 2. Making sense of transactions

- **Merchant normalisation:** `SUPER-PHARM 042 REHOVOT` and `סופר פארם רחובות` both become
  *Super-Pharm*, so they group, budget and report as one. Branch codes, terminal numbers, city
  names and transliteration differences are stripped by rule, and you can correct any of it.
- **Categorisation in three layers,** tried in order: your explicit rules (keyword, regex, amount
  range, account), then what you have chosen before for this merchant, then a local similarity
  model trained only on your own corrections. Every transaction shows which layer decided and how
  confident it was. Nothing is ever sent anywhere to be categorised.
- **Correct once, applied everywhere:** fixing a category offers to apply it to every past and
  future transaction from that merchant.
- **Splitting:** one pharmacy receipt divided across Baby, Cosmetics and Medication, by amount or
  by percentage, with the remainder calculated for you.
- **Tags** that cut across categories: `#vacation`, `#renovation`, `#tax-deductible`,
  `#reimbursable`. A tag can be reported on like a mini-budget — what did that trip actually cost,
  across flights, food, car hire and gifts.
- **Refunds and returns** are matched to the original charge, so a returned ₪400 coat does not
  leave both a ₪400 expense and an unexplained ₪400 income in the same month.
- **Notes and attachments:** a comment and a receipt photo or PDF on any transaction, stored
  encrypted with everything else.
- **Bulk editing:** filter to a set of transactions and re-categorise, tag, or split them together.
- **Cash and things that never reach a statement:** a quick-entry box for cash spending, plus
  recording what you lent or borrowed from people.

### 3. Budgets and goals

- **Two budgeting styles, your choice.** *Caps*: a monthly or annual ceiling per category, simple
  and familiar. *Envelopes*: every shekel of income is assigned a job before it is spent, in the
  YNAB sense, which is stricter and far better at stopping drift.
- **Rollover** of a surplus or a deficit into next month, per category — because the point of
  underspending on restaurants is to have it available later.
- **Sinking funds** for the large irregular bills that wreck budgets: annual car insurance, the
  bi-monthly electricity bill, a yearly school payment. The app works out the monthly amount to
  set aside and tracks whether you are on course.
- **Savings goals** with a target and a date, showing the required monthly contribution and
  whether you are ahead or behind.
- **Budgets from reality, not from guesswork:** proposed budgets generated from your own last
  three, six or twelve months, with one-off outliers excluded.
- **Fixed vs. variable split** — what proportion of your income is already committed (rent,
  mortgage, insurance, subscriptions, standing orders) before you make a single discretionary
  choice. One of the most useful numbers in personal finance and one almost no app shows.

### 4. Cash flow, the calendar and what happens next

- **The bottom line:** your projected end-of-month balance, combining current balances, expected
  income, standing orders, scheduled payments and the credit card charges already accumulated but
  not yet debited.
- **Safe to spend:** after everything committed between now and your next payday is accounted for,
  this is what is genuinely free.
- **The financial calendar:** a month view of what is due and when — card debit dates, mortgage,
  rent, standing orders, insurance, bi-monthly utilities — alongside the dates money arrives. Any
  day that would go negative is marked before it happens.
- **Scheduled and future transactions** you enter yourself, included in forecasts and converted to
  real transactions when they appear in a statement.
- **Recurring charges and subscriptions** detected automatically from their rhythm, consolidated
  on one page with what each costs per month and per year, when it last changed price, and when it
  renews. The annual total of your subscriptions is usually the number that changes behaviour.
- **Projection to twelve months** from recurring income and expenses, so an expensive month is
  visible well before it arrives.

### 5. Alerts worth having

- **Budget thresholds** at 80% and 100%, and a warning when your current pace will overrun the
  category before month end.
- **Duplicate charges:** the same merchant and the same amount twice within a short window — a
  genuine double billing rather than an import artefact.
- **Subscription price rises:** a recurring charge that went up, with the old and new amounts and
  the annual difference.
- **Unusual transactions:** meaningfully larger than your own history for that merchant or
  category. The baseline is your past behaviour, not a fixed threshold.
- **A subscription you stopped using**, flagged when a service charges on with no related activity.
- **Silence as a signal:** an expected recurring payment that did *not* arrive — a direct debit
  that failed, a salary that is late.
- **Reconciliation failures** and anything the importer could not parse, so data problems surface
  as alerts rather than as mysteries.

### 6. Reports and net worth

- **Where the money went:** by category, merchant, tag, person or account, over any period, drilling
  from a total down to the individual transactions behind it.
- **Income against spending** by month, quarter and year, with your savings rate as a share of
  income.
- **Year over year and seasonality:** this November against last November, and which months are
  reliably expensive.
- **Cash flow as a flow diagram** — income entering, splitting into categories, with whatever is
  left ending in savings.
- **Category trends** over time, so a slow creep upward is visible.
- **Balance sheet:**
  - *Assets* — checking, savings, deposits, investment portfolios, keren hishtalmut, gemel and
    pension, property, vehicles.
  - *Liabilities* — remaining mortgage, loans, open installment plans, credit-card balances.
  - *An overdrawn current account stays on the assets side*, as a negative balance. Which side an
    account sits on is decided by what kind of account it is, never by the sign of today's number
    — otherwise an account would hop across the sheet every time it crossed zero. Net worth is the
    same either way.
  - *Net worth* — the difference, tracked as a history, which over years is the only number that
    really matters.
- **Everything exportable** to CSV, XLSX and PDF, with charts included.

### 7. Loans, mortgage and investments

- **A real mortgage, not a single number.** Multiple tracks per mortgage — prime, fixed unlinked,
  fixed CPI-linked, variable — each with its own rate, term and amortization schedule. Monthly
  payments split into principal and interest, and CPI-linked tracks adjusted by the index so the
  balance reflects what you actually owe. Enter an index value, or paste your lender's annual
  statement.
- **Early repayment modelling:** what paying an extra ₪1,000 a month, or a ₪50,000 lump sum into
  one track rather than another, does to your total interest and your end date.
- **Loans and credit lines** with their own schedules and payoff dates.
- **Investments and savings vehicles:** holdings with units and cost basis, prices entered by hand
  or imported from a broker statement, unrealised gain, and allocation across the portfolio.
  Israeli vehicles — keren hishtalmut with its liquidity date, gemel le'hashkaa, pension and study
  funds — are first-class rather than forced into "other".
- **What-if simulator:** project one to thirty years forward and see the effect of cutting a
  category, raising savings, a salary change, a different mortgage strategy, or an assumed return
  rate. Deliberately shows a range rather than one confident wrong number.

### 8. Household

- **Profiles and views:** mine, my partner's, shared, and everything combined, switchable
  everywhere in the app.
- **Shared and personal expenses** separated, with a running "who owes whom" balance for couples
  who split some things and not others.
- **Per-person reporting** without merging the finances of people who have not merged them.
- **An optional second passphrase** so one household member's accounts are not readable by the
  other, if that is what you both want.

### 9. Living with it

- **Hebrew and English interfaces**, properly right-to-left: mirrored layout, correct mixed-direction
  text where a Hebrew merchant name sits next to a Latin amount, and Hebrew sorting.
- **Full-text search** over merchants, notes and tags, with filters on amount, date, account,
  category and tag that can be saved as named views.
- **A fast table.** 100,000 transactions scroll, sort and filter without lag, because the table is
  backed by a Qt model that reads rows on demand rather than loading everything into widgets.
- **Keyboard first:** navigate, categorise and split without the mouse.
- **Undo for everything**, including entire imports and bulk re-categorisations, with a history of
  what the app decided automatically and when.
- **A first-run wizard** that sets the passphrase, creates accounts with opening balances, imports
  a first statement and produces a first report — so the app is useful within ten minutes rather
  than after an evening of setup.
- **Accessible:** real keyboard focus order, screen-reader labels, adjustable font size, and
  colour choices that survive the common forms of colour blindness. Never colour alone to carry
  meaning.
- **Light and dark themes.**

### 10. Your data is yours

- **Full export** of everything — transactions, categories, rules, budgets, attachments — as CSV
  and JSON, in a documented shape.
- **Encrypted backups**, manual or on a schedule, to a folder you choose, with restore tested by
  the app itself rather than assumed to work.
- **Import from elsewhere:** OFX, QIF and the CSV exports of the common budgeting apps, so moving
  in does not mean losing history.
- **No lock-in by design.** The database is SQLite. Given the passphrase, standard tools open it.

---

## Running it

Python 3.11 or newer. Everything runs locally; nothing is fetched and no key is needed.

```bash
git clone https://github.com/LilaKrigel/fintrack.git
cd fintrack

python -m venv .venv
.venv/Scripts/activate          # Windows
# source .venv/bin/activate     # Linux / macOS

pip install -e ".[dev]"
```

Then confirm the encrypted database works on your machine, and start the app:

```bash
python tools/probe_sqlcipher.py   # proves the file on disk is really encrypted
fintrack                          # or: python -m fintrack.main
```

The first run opens the onboarding wizard: it asks for a passphrase, creates one encrypted
`.fintrack` file, and offers to add an account. There is no sign-up and no network call. **If
you lose the passphrase the data is gone** — there is no recovery, by design.

### Running the tests

```bash
pytest                                        # everything
pytest tests/unit                             # the fast ones, a few seconds
pytest --cov=fintrack --cov-report=term-missing
```

The interface tests need a Qt platform. On a machine with no display, set
`QT_QPA_PLATFORM=offscreen` first — which is what CI does.

### A packaged Windows executable

`packaging/build.ps1` produces a single `.exe` with PyInstaller:

```powershell
pwsh packaging/build.ps1
```

It is unsigned, so Windows SmartScreen will warn on first run, and it has been built but not
yet run on a clean machine without Python installed. Running from source is the tested path.

---

## Banks and card issuers supported out of the box

Each is a template of column mapping, encoding, date format and sign convention, not special-case
code.

| Kind | Institutions |
|---|---|
| Banks | Leumi, Hapoalim, Discount, Mizrahi-Tefahot, FIBI / Otsar Hahayal, Yahav |
| Cards | Isracard, Cal, Max, American Express Israel |
| Generic | Any CSV or spreadsheet, via the mapping wizard |

Anything not listed works through the wizard, and a saved template can be contributed back.

---

## Built with

Python throughout, with a strict separation between the engine and the window.

| Layer | Choice | Why |
|---|---|---|
| Interface | **PySide6** (Qt 6) | A real desktop window: no server, no port, no browser. Qt's model/view handles very large tables, and QtCharts covers the charting without another dependency. LGPL, so no licence problem. |
| Database | **SQLite + SQLCipher** via `sqlcipher3-wheels` | Transparent AES-256 encryption of the whole file. The wheels fork is the one that ships prebuilt Windows binaries; the official `sqlcipher3-binary` is Linux-only. |
| Key derivation | `argon2-cffi`, `cryptography` | Argon2id for the passphrase, AES-GCM for backups and encrypted exports. |
| Spreadsheets | `pandas`, `openpyxl`, `xlrd`, `lxml` | `openpyxl` for XLSX, `xlrd` for genuine legacy XLS, `lxml` via `read_html` for the HTML files that arrive with an `.xls` extension. |
| Encoding | `charset-normalizer` | First-import detection of Windows-1255 against UTF-8; the result is stored in the template. |
| PDF | `pdfplumber` | Most control over unruled statement tables, which is what bank PDFs mostly are. |
| Tests | `pytest`, `pytest-qt`, `hypothesis` | Fast logic tests, a few interface tests, property tests for the ledger invariants. |
| Packaging | `PyInstaller` | One `.exe`, no Python installation required on the target machine. |

**Layering.** `core` is pure Python — amounts, dates, matching, budgets, forecasts — importing
nothing from Qt and touching no files. `storage` owns the encrypted database. `ingest` turns files
into transactions. `ui` is the Qt window and depends on everything below it. Nothing below ever
depends on `ui`. This is what makes the engine testable without a window, and what would make a
phone app possible later.

```
fintrack/
  core/        money, dates, transactions, transfers, rules,
               budgets, forecast, loans, reports   (pure Python, no I/O)
  storage/     encrypted SQLite, migrations, backup, export
  ingest/      format sniffing, encoding, templates, parsers,
               dedup, reconciliation
  ui/          PySide6 windows, models, charts, wizards
  main.py      unlock, then open the window
tests/
  fixtures/    anonymised statements from every supported bank
```

---

## How it is tested

The previous course project was tested by separating logic from interface and then testing the
logic hard. The same approach applies here, with the stakes higher: a photo app that guesses wrong
shows you the wrong picture, and a finance app that guesses wrong tells you that you can afford
something you cannot.

- **Anonymised statement fixtures.** A script takes a real statement and replaces names, card
  numbers and amounts while preserving every structural quirk — the encoding, the junk header rows,
  the merged cells, the HTML-in-XLS trick, the date format. Each supported bank gets a fixture with
  a known correct result, so a parser that breaks is caught immediately. No real financial data
  ever enters the repository.
- **Ledger invariants, property-tested.** Over randomly generated sets of transactions:
  `opening + Σ transactions == closing`, always. A transfer never changes total net worth. Splits
  sum exactly to the parent. Importing the same file twice gives the same database as importing it
  once. Undoing an import restores the previous state byte for byte.
- **The network-silence test.** The test suite replaces `socket.socket` with an object that fails
  on any use, then runs a complete import, categorise, budget and report cycle. If any dependency
  ever tries to reach the internet, the suite goes red. This is the privacy promise expressed as a
  test rather than as a sentence in a README.
- **Encryption round-trip.** The database is written, closed, and reopened with the right
  passphrase and with wrong ones. The wrong passphrase must fail, and the file on disk must not
  contain recognisable merchant names in plaintext — asserted by searching the raw bytes.
- **Money arithmetic.** Agorot conversion, rounding on percentage splits, multi-currency totals,
  and the specific date-format ambiguities that would corrupt data.
- **A few interface tests** with `pytest-qt` for the paths where a mistake is expensive: the
  import preview matching what actually gets written, and the unlock screen.

---

## What it deliberately does not do

Saying no is part of a design.

- **No bank connections, ever.** Not Open Banking, not screen scraping, not "just read-only
  access". This is the entire point of the project.
- **No cloud sync in this version.** A future phone app would sync end-to-end encrypted and
  peer-to-peer, never through a server that can read anything.
- **No investment advice, and no price feeds by default.** The app shows what you have and what it
  cost. Prices are entered or imported, not fetched. Any future rate lookup will be off by
  default, clearly labelled as the single feature that touches the network, and never required.
- **No AI service calls.** Categorisation is a local model trained on your own corrections.
  Sending your spending history to a language model API would undo everything above.
- **No account, no login, no licence server.** The app does not know you exist.
- **No OCR of scanned statements** at first. Scanned-image PDFs are a different problem; the app
  will say clearly that it cannot read a file rather than producing plausible wrong numbers.

---

## Build order

The feature list above is the finished product. It is deliberately larger than what one
submission will contain, so this is the honest order of work, each step leaving something that
runs. These eight stages were built as numbered work packages with dependencies and
acceptance criteria; the `Snn` markers left in docstrings throughout the source name the
package a piece of code belongs to.

1. **The spine.** Money as agorot, the transaction model with both dates, encrypted database,
   unlock screen, one bank parser, the transaction table. Import a real statement and see it.
2. **Trustworthy import.** The mapping wizard, the remaining bank and card templates, encoding
   and date handling, deduplication with its review queue, reconciliation against the closing
   balance, undo of an import.
3. **Meaning.** Merchant normalisation, the three-layer categoriser, rules, splits, tags, refund
   matching — and transfer matching, without which every later number is wrong.
4. **Budgets and cash flow.** Caps and envelopes, rollover, sinking funds, the calendar, the
   end-of-month forecast, safe-to-spend, recurring-charge detection.
5. **Seeing it.** The reports and charts, the balance sheet, net worth history, exports.
6. **Judgement.** The alert engine and anomaly detection, which only works once there is enough
   history behind it.
7. **Depth.** Mortgage tracks and amortization, investments, the what-if simulator, household
   profiles.
8. **Polish.** Hebrew RTL, accessibility, themes, the first-run wizard, packaging to an `.exe`.

### What this submission actually contains

Nine screens — Overview, Transactions, Budget, Calendar, Reports, Accounts, Net worth, Alerts,
Settings — plus the unlock screen, the import wizard and the transaction detail pane. Stages 1,
2, 3, 5, 6 and 8 are in the application end to end. Stage 4 is there except for envelopes and
sinking funds, which have their arithmetic and their tests in `core/` and no screen to drive
them. Stage 7 is the same: mortgage tracks, loans, investments and the what-if simulator are
written and tested in `core/` and nothing in the interface reaches them yet, so the balance
sheet shows the accounts and the open payments deals and not a portfolio.

That is the honest line between "built" and "reachable", and it is drawn here rather than left
for a reader to find out by clicking.

---

## Known hard parts

Listed because pretending they are easy is how projects fail.

- **PDF statements** are the least reliable input. Layouts vary between issuers and between years
  of the same issuer. Expect this to work for some documents and not others, and make the failure
  obvious rather than silent.
- **Bank formats drift.** Templates will break when a bank changes an export. This is why the
  mapping wizard matters more than the built-in templates: a broken template must be a five-minute
  fix by the user, not a wait for a new release.
- **Transfer matching has genuine edge cases** — a transfer that crosses a month boundary, two
  identical transfers on the same day, an amount changed by a fee. Matching proposes; you confirm.
- ~~**SQLCipher on Windows** depends on a community wheels fork.~~ **Verified and no longer a
  risk.** `sqlcipher3-wheels` 0.5.7 installs a prebuilt binary wheel on Windows with no
  compilation, giving SQLCipher 4.12.0. Encryption, wrong-key rejection and re-keying all behave
  correctly, and the canary test confirms nothing is readable in the raw file. Run
  [`tools/probe_sqlcipher.py`](tools/probe_sqlcipher.py) to check any machine. The weaker
  whole-file fallback is therefore not needed.
- **CPI-linked mortgage mathematics** is genuinely intricate and worth verifying against a real
  lender statement before trusting any number it produces.
