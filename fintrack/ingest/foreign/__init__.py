"""Reading what other budgeting applications export.

Somebody arriving with ten years of history in Money Manager or a
bank's OFX download should not have to start again, and somebody
leaving should find that nothing here was a trap. S50 is the way out;
this is the way in.

**Every format lands on one shape.** OFX is XML, QIF is a line
protocol and the app exports are CSV with no two agreeing on a column
name, so each reader produces `ForeignRow` - a date, an amount, a
payee and whatever else that format happens to know - and one function
turns those into transactions. The alternative, three readers each
building `Transaction` their own way, is three chances to compute the
identity hash differently and three sets of duplicates on the second
import.

**Categories are preserved where the format has them.** QIF has `L`,
the app exports have a column, OFX has nothing. A row that arrived
with a category keeps the name, and matching that name to a category
in this database is a decision for the import screen rather than a
guess made here.

**The identity hash is the one `core.identity` computes.** That is
what makes a foreign import de-duplicate against a bank statement of
the same month, which is the thing a person doing both actually
needs.
"""

from __future__ import annotations

from fintrack.ingest.foreign.base import (
    ForeignError,
    ForeignRow,
    Reading,
    Source,
    categories_in,
    to_transactions,
)
from fintrack.ingest.foreign.generic import (
    COLUMN_ALIASES,
    read_generic_csv,
    read_generic_text,
)
from fintrack.ingest.foreign.ofx import read_ofx, read_ofx_text
from fintrack.ingest.foreign.qif import read_qif, read_qif_text

__all__ = [
    "COLUMN_ALIASES",
    "ForeignError",
    "ForeignRow",
    "Reading",
    "Source",
    "categories_in",
    "read_generic_csv",
    "read_generic_text",
    "read_ofx",
    "read_ofx_text",
    "read_qif",
    "read_qif_text",
    "to_transactions",
]
