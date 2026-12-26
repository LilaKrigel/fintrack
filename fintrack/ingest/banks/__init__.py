"""The templates that ship with FinTrack, one JSON file per export.

A template is data, not code, and that is the point. An institution that
renames a column breaks one file that anyone can read and fix, rather than a
parser that only a programmer can. The same files are what the mapping wizard
writes when a user maps an institution FinTrack has never seen.

**Most of these layouts are modelled, not measured.** They are built from
public descriptions of what each institution exports rather than from files
in hand, and each one says so in its own `notes`. The exception is
`cal-card-xlsx`, which was written from a real Cal export: it says
"Measured" where the others say "modelled", and a test counts them so that
this paragraph cannot quietly stop being true.

Matching needs 60% of a header signature and a clear margin over the
runner-up, so a real export whose wording differs in a cell or two still
matches - and when one does turn up, correcting the JSON is the whole of the
work. That is exactly what happened to the Cal file: before `cal-card-xlsx`
existed it matched `isracard-card` at 0.67 with nothing else above zero, so
the margin rule was satisfied and every row of it was read against the wrong
columns. Generic Hebrew card headers are shared between issuers, and a
sparse registry is where that bites.

**Where issuers disagree.** The hard part of this directory is not that
each export has different columns - that is a mapping, and mappings are
easy. It is that they disagree about what a number *means*, and a file
read with the wrong convention imports cleanly, balances perfectly, and
is wrong. The differences worth knowing:

*Which sign a purchase carries.* A card statement is a bill: it lists
what you owe, so a 100-shekel purchase is written `100`, and a refund is
written `-38.60`. A bank export is a ledger: money out is already
negative, so the same purchase is written `-100`. Every card template
here sets `expense_is_negative: false` and every account template sets
it true. Get it backwards and every amount is inverted while every total
still adds up - which is why the golden test asserts signed amounts row
by row rather than a sum.

*Whether direction is a sign at all.* Some exports have no signs. Two
columns, חובה and זכות, and whichever is filled decides
(`debit_credit`); or one unsigned column plus a word
(`type_column` - implemented, unit-tested, and used by no shipped
template: `fibi-current` claimed it until a real export of that bank
showed two amount columns instead, and inventing another claimant would
repeat the mistake). All three conventions turn up in Israeli
statements, sometimes from one bank in two different exports.

*Which amount is the amount.* `סכום עסקה` is what the thing cost, in
whatever currency it was bought in. `סכום חיוב` is what the card is
billed, in shekels. For a purchase made abroad they differ, and the
second is the one the ledger wants; the first becomes
`original_amount`. Isracard's own help draws exactly this distinction.

*When the money moves.* An Israeli card charges a month of purchases on
one day, so a purchase date and a charge date are routinely different
months. Some exports carry a charge date per row; Cal prints it once,
above the header, as a sentence (`charge_date_line`); most carry neither
and the date has to come from the account's billing day.

*What a row that is not a plain purchase looks like.* An instalment
shows that month's share, not the whole purchase, with a note like
"תשלום 2 מתוך 12" beside it. A refund reverses the file's usual sign. A
total row ("סה\"כ", "סך חיוב") is not a transaction and has to be
dropped by `drop_row_markers`.

*And the file is often not what it says.* A `.xls` from several issuers
is HTML with an Excel name - `leumi-current` and `mizrahi-current` are
both declared `html` for that reason. Hebrew arrives in Windows-1255 as
often as in UTF-8, and Excel writes a byte-order mark.

The fixtures in tests/fixtures/statements hold invented data only. No real
statement belongs in this repository, and `test_bank_templates.py` checks
that mechanically rather than trusting anyone's memory. Two of them -
`onezero_current.csv` and `diners_card.xlsx` - exist for the conventions
above rather than for the institutions: the inverted sign, a two-digit
year, an instalment and a refund. Two others - `cal_card_xlsx.xlsx` and
`fibi_current.xls` - have the shape of a real download, because a real
download is what corrected them; their data is invented like the rest.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from fintrack.ingest.templates import TemplateRegistry

TEMPLATE_DIR = Path(__file__).parent


@lru_cache(maxsize=1)
def shipped_templates() -> TemplateRegistry:
    """Every template in this directory, loaded once.

    Cached because the files do not change while the application runs and
    every import preview would otherwise re-read and re-validate all of them.
    """
    return TemplateRegistry.from_directory(TEMPLATE_DIR)


def template_ids() -> list[str]:
    """The ids available, sorted. Used by the tests and by the wizard's
    "is this institution already known?" check."""
    return sorted(template.id for template in shipped_templates())
