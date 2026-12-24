# Statement fixtures

**Invented data only. Never commit a real statement.**

Twelve files, one per template FinTrack ships, each in the format that
institution actually serves — including two HTML tables named `.xls`,
Hebrew in Windows-1255, and a byte-order mark where one issuer puts one.
They are what `tests/unit/test_bank_templates.py` reads. The PDF reader has
five more of its own, further down.

Nine of them say the same four purchases in nine shapes. The last three
exist for the things issuers *disagree* about, which is where an importer
actually breaks:

| file                   | the convention it is here for                     |
|------------------------|---------------------------------------------------|
| `fibi_current.csv`     | direction is a word (`חובה`/`זכות`) in its own    |
|                        | column, not a sign — `SignConvention.TYPE_COLUMN`, |
|                        | which nothing shipped used before                  |
| `onezero_current.csv`  | a purchase written **−100**. A bank exports a      |
|                        | ledger, so money out is already negative; a card   |
|                        | statement is a bill, so the same purchase is       |
|                        | **+100**. Read one as the other and every amount   |
|                        | inverts while every total still balances           |
| `diners_card.xlsx`     | a two-digit year, an instalment (the amount is     |
|                        | that month's share), a refund (the sign runs the   |
|                        | other way), and a total row that is not a          |
|                        | transaction                                        |

`fibi_current.csv` is the one file here that is deliberately *not* the real
bytes: it is UTF-8 with a byte-order mark where the real export is
Windows-1255, because double-clicking a cp1255 file opens it in Excel as
`úàøéê` outside a Hebrew system locale, and a fixture nobody can open is a
fixture nobody checks. `discount_current.csv` still carries the cp1255 path.
To read that one, use Excel's **Data → From Text/CSV** and set the origin to
*Hebrew (Windows) — 1255*.

## Where they come from

`build_fixtures.py`, beside this file:

    python tests/fixtures/statements/build_fixtures.py

The files are committed rather than generated at test time, because the point
of them is to be real bytes in the real format. The builder is committed too,
so that a binary `.xlsx` in a repository is not something anyone has to take
on trust.

## The PDF fixtures

Five more files, for the PDF reader (work package S12), built by
`build_pdf_fixtures.py` beside this one:

| file                        | what it is                                 |
|-----------------------------|--------------------------------------------|
| `pdf_unruled_two_pages.pdf` | Hebrew, no ruling lines, header on page 1  |
|                             | only. `pdf_unruled_two_pages.csv` holds    |
|                             | the same ledger, and the two must read     |
|                             | identically                                |
| `pdf_ruled_one_page.pdf`    | the same table drawn with lines            |
| `pdf_english_one_page.pdf`  | the control: a left-to-right table         |
| `pdf_letter_no_table.pdf`   | prose, no table                            |
| `pdf_scanned.pdf`           | a render of the first file: a picture      |

**Run that builder on a desktop, not headless.** Qt needs a font database to
put text in a PDF; with `QT_QPA_PLATFORM=offscreen` it draws every glyph as
an outline and writes a PDF with no text in it. The builder checks its own
output and says so rather than writing one.

`pdf_scanned.pdf` is the one fixture here that cannot be scanned for personal
data, because there is nothing in it but a picture. That is why it is built
by rendering another fixture, and why a test asserts it is the only
image-only PDF in this directory.

## Adding one from a real export

Use the anonymiser, which keeps the file's encoding, junk rows, column order,
date format and number format while replacing names, account and card
numbers, and amounts. It refuses PDFs: rewriting one produces a file that no
longer behaves like a PDF statement, so a PDF fixture is modelled in the
builder instead of being made out of a real one.

    python tools/anonymise_statement.py ~/Downloads/transactions.xls -o tests/fixtures/statements/newbank.xls

Then **read the result before committing it**. The tool scans its own output
for anything shaped like an account number, an IBAN or an email address, and
`test_bank_templates.py` runs the same scan over every committed fixture —
but neither can judge what a free-text column says about you.

`.gitignore` ignores `statements/` everywhere else for that reason. This
directory is the one exception, and the test is what guards it.
