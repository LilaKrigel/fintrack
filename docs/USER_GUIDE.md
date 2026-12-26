# FinTrack Local — user guide

Everything here happens on your own computer. The application has no
server, no account and no network code; nothing you put into it is
sent anywhere, and the only copy of your data is the file on your
disk.

That has one consequence worth reading before anything else:

> **There is no way to recover your password.** Nobody holds a copy
> of the key — not a company, not a support desk, not a recovery
> email. If you forget it, the data is gone. Write it down and keep
> it somewhere safe.

The screenshots below are the real screens, rendered from the
application itself.

---

## Contents

1. [Getting started](#1-getting-started)
2. [Importing a statement](#2-importing-a-statement)
3. [Your accounts](#3-your-accounts)
4. [Things that need attention](#4-things-that-need-attention)
5. [Reports](#5-reports)
6. [Settings](#6-settings)
7. [Hebrew and right-to-left](#7-hebrew-and-right-to-left)
8. [Backups, and getting your data out](#8-backups-and-getting-your-data-out)
9. [Keyboard and accessibility](#9-keyboard-and-accessibility)
10. [When something goes wrong](#10-when-something-goes-wrong)

---

## 1. Getting started

The first run asks for three things and nothing else.

![The first screen of the first run](images/onboarding.png)

**A password.** Long rather than complicated — there is no
recovery, so the mistake that actually happens is forgetting it, and
a long phrase you can remember beats a short mess you cannot. The
minimum is twelve characters. You have to tick the box acknowledging
that it cannot be recovered; the Continue button stays dead until you
do, because a sentence somebody scrolled past is not informed
consent.

**Your recovery key.** Shown once, immediately after the database is
made, and never again. It opens the database without the password.
Write it down somewhere that is not the same place as the password.

**Your accounts** — optional. A name, a kind and, if you know it,
what the account held on the day you start tracking. You can leave
the balance blank and fill it in later, and you can skip the step
entirely and add accounts afterwards.

That is the whole of it. The statement import at the end is also
optional: skip it and you land on an empty application that tells you
what goes where.

---

## 2. Importing a statement

Download a statement from your bank or credit card company — the one
you are already entitled to download. FinTrack reads CSV, Excel
(`.xlsx` and genuine old `.xls`), the HTML files some Israeli banks
give an `.xls` extension, and PDF. Windows-1255 and UTF-8 both work;
you do not have to know which you have.

**Coming from another application?** `.ofx`, `.qfx` and `.qif` files
are read directly — no column mapping, because those formats have no
columns to map. Pick the file the same way you would a statement. If
you also import the bank's own file for the same month, the rows are
recognised as duplicates rather than added twice.

The import is three steps and **writes nothing until the last one**.

1. **Choose files.** Drag them in, or browse. A folder is fine. Each
   file shows the format and encoding that were detected and the
   template that matched, and you can override any of it.
2. **Map the columns** — skipped when a template matched. Otherwise
   you point at the date, the merchant and the amount, and **choose
   the date format explicitly**. FinTrack never guesses between
   `03/04` and `04/03`: one is March and one is April, and guessing
   wrong moves money between months silently. Save the mapping and
   the next statement from that bank skips this step.
3. **Review.** Every row is badged *new*, *duplicate*, *needs review*
   or *could not read*, and a banner compares the statement's closing
   balance against what FinTrack computed. **Import N transactions**
   commits all of it or none of it; Cancel leaves nothing behind.

Afterwards a toast says what happened — `412 transactions imported ·
18 duplicates skipped` — with **Undo**, which takes the whole import
back out.

Two more things happen on their own after an import, because neither
is an errand you should have to remember:

- **Rows are categorised** where a rule, a merchant you have filed
  before, or a close match to one says where they belong. Nothing you
  filed by hand is ever overwritten.
- **Transfers between your own accounts are paired up.** Moving ₪5,000
  from checking to savings is one event your statements report twice,
  and left alone it reads as ₪5,000 spent *and* ₪5,000 earned. Only
  the confident pairs are linked — equal amounts, opposite signs, two
  of your accounts, within a few days. A pair with an unexplained gap,
  or two equally good answers, is counted in the toast and left
  exactly as it was, because linking two unrelated rows would remove a
  real expense from every report with nothing on screen to notice.

---

## 3. Your accounts

![The accounts screen](images/accounts.png)

One card per account: what it holds, and when anybody last checked it
against a statement. An account nobody has confirmed for six weeks
says so, because an unconfirmed balance is a number the application
believes and nobody has verified.

**Check against a statement** opens the reconcile panel. Type the
closing balance from your statement and FinTrack tells you the
difference and what might explain it — a charge that appears twice, a
date range with nothing in it, an opening balance that looks wrong.

The panel reports and stops. It will not write an adjusting entry to
make the numbers agree, because a reconciliation that can balance
itself tells you nothing.

---

## 4. Things that need attention

![The alerts screen](images/alerts.png)

Grouped by when you should act rather than by how loud they are:
**Today**, **This week**, **Worth knowing**, **For information**.

Every alert carries the action that settles it, plus **Later** and
**Dismiss**. Later brings it back in a week. Dismiss means you have
dealt with it and it does not come back at all.

---

## 5. Reports

![The reports screen](images/reports.png)

The same month, six ways: by category, merchant, tag, account, person
or month. Two date bases, and the difference matters in Israel:

- **When it was bought** answers "what did I spend in November".
- **When it was charged** answers "what left my account in November".

A purchase made on 20 November and debited on 10 December is in
different months depending on which question you asked, and the
screen says which one it answered.

Every chart has a **Table** view beside it, which is also how a
screen reader reads it. **Export** writes exactly what is on screen.

---

## 6. Settings

![The settings screen](images/settings.png)

**Appearance** — light or dark, text size, and which day your week
starts on. The text size propagates through the whole type scale, not
one widget.

**Reports** — which date basis reports count by, by default.

**Backup** — how often, where to, and how many to keep.

**Security** — change the password, and whether to warn before
writing an unencrypted export.

> Changing your password re-wraps the key, so it is instant however
> large the database is. **Backups taken before the change still open
> with the old password.** Changing it here does not change them. If
> you are changing it because you think somebody saw it, deal with
> your old backups too.

Dark mode is a separate set of colours chosen against a dark surface,
not an inverted light theme:

![The accounts screen in dark mode](images/accounts-dark.png)

---

## 7. Hebrew and right-to-left

Choose Hebrew and the whole interface mirrors: the sidebar moves to
the right, table columns reverse, progress fills right-to-left.

![The settings screen in Hebrew](images/settings-hebrew.png)

**Numbers stay Latin.** `₪1,234.50`, not Hebrew numerals, and amounts
and dates are wrapped so that a Hebrew merchant name next to a
Latin-script amount does not rearrange itself — the minus sign stays
in front of the number where it belongs.

![Alerts in Hebrew](images/alerts-hebrew.png)

> The Hebrew wording has not yet been reviewed by a native speaker.
> If something reads badly, the strings are all in one file —
> `fintrack/locale/he.ts`.

---

## 8. Backups, and getting your data out

**Backups** copy the whole bundle — the encrypted database *and* the
keyring file beside it. Either one alone is useless, which is why
both are copied. A backup opens with whatever password was in force
when it was taken.

**Export** writes everything out as plain CSV and JSON, unencrypted
and readable by anything. This exists so that nothing is trapped: if
this project is abandoned tomorrow, your data is still yours. The
application warns you before writing an unencrypted file, and you can
turn that warning off in Settings.

There are two kinds of export, and they are not interchangeable:

- **Export** on the Reports screen writes the report you are looking
  at, as CSV, Excel or PDF. PDF cannot show Hebrew — the fonts every
  reader is guaranteed to have cannot encode it — so you are told
  before the file is written, and CSV or Excel keeps the names.
- **Export everything to JSON**, in Settings under Backup, writes the
  whole ledger: accounts, categories, merchants, rules, budgets and
  every transaction. **Import a JSON export** beside it reads one back.
  Reading one back *adds* to the ledger you have open rather than
  replacing it, so importing the same file twice gives you two copies
  of everything. Use an empty ledger if that is not what you want.

A backup and an export answer different questions. A backup is the
thing to restore from, and it only opens with this application. An
export is the thing to leave with, and anyone who finds the file can
read it.

---

## 9. Keyboard and accessibility

Every feature is reachable without a mouse. Tab moves through every
control on a screen and comes back round; Space or Enter presses what
is focused. The focused control always has a visible ring.

On the transactions screen: `↑↓` move, `c` categorises, `t` tags,
`s` splits, `/` searches, `Enter` opens the detail pane.

Nothing is told by colour alone. Money carries a direction arrow as
well as a colour, statuses carry a word, and every chart has a table
view.

Text size is adjustable in Settings and moves the whole type scale
together.

---

## 10. When something goes wrong

**A wrong password** says one plain sentence and nothing else. It
does not say whether the file exists or how many attempts are left,
because either would help somebody who should not be there.

**A file that will not read** tells you what it could not find —
"this file has no column that looks like a date — choose one" — and
offers the fix. You will not see a traceback.

**A reconciliation gap** stays as an alert rather than disappearing.
Silently carrying on is how a ledger quietly stops being true.

**An unexpected error** rolls back whatever was in progress, says
"something went wrong, nothing was saved", and writes a line to a log
file on your computer. That log contains no amounts, no merchant
names and no account numbers — it is safe to send to somebody.

---

## Checking your copy

If the application will not start, or will not open a database, run
it once from a terminal with:

```
"FinTrack Local.exe" --self-check
```

It creates a small encrypted database in a temporary folder, writes a
row, closes it, reopens it and reads the row back, then deletes the
lot. If that prints `self-check passed`, the encryption library is
installed correctly and the problem is elsewhere.
