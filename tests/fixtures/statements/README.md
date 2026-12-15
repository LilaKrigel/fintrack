# Statement fixtures

**Invented data only. Never commit a real statement.**

Eight files, one per institution FinTrack ships a template for, each in the
format that institution actually serves — including two HTML tables named
`.xls`, Hebrew in Windows-1255, and a byte-order mark where one issuer puts
one. They are what `tests/unit/test_bank_templates.py` reads.

## Where they come from

`build_fixtures.py`, beside this file:

    python tests/fixtures/statements/build_fixtures.py

The files are committed rather than generated at test time, because the point
of them is to be real bytes in the real format. The builder is committed too,
so that a binary `.xlsx` in a repository is not something anyone has to take
on trust.

## Adding one from a real export

Use the anonymiser, which keeps the file's encoding, junk rows, column order,
date format and number format while replacing names, account and card
numbers, and amounts:

    python tools/anonymise_statement.py ~/Downloads/transactions.xls -o tests/fixtures/statements/newbank.xls

Then **read the result before committing it**. The tool scans its own output
for anything shaped like an account number, an IBAN or an email address, and
`test_bank_templates.py` runs the same scan over every committed fixture —
but neither can judge what a free-text column says about you.

`.gitignore` ignores `statements/` everywhere else for that reason. This
directory is the one exception, and the test is what guards it.
