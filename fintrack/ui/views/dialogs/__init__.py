"""The three dialogs the transactions screen opens (work package S45).

`c`, `t` and `s` on docs/DESIGN.md section 8's keyboard map each open one
of these. They have a shape in common, which is worth stating once:

* **A dialog decides; the caller writes.** Each one emits what it built and
  closes. Nothing here touches the database except the single read the
  category picker makes to count the merchant's other transactions, and
  that read happens once, when it opens.
* **The guarantee is in the method, not in the button.** A disabled Save is
  what a person meets; `SplitEditor.save()` raises whatever the button
  looks like, so a caller cannot get an unbalanced split out of it either.
* **The arithmetic is not here at all.** It was written Qt-free beside
  these dialogs because `core` had nowhere to put it yet, and S22 moved
  it to `core/splits.py`. These import it from there now.
"""

from fintrack.core.splits import (
    Balance,
    BalanceState,
    Part,
    SplitError,
    absorb_remainder,
    balance_of,
    even_parts,
    percentage_parts,
    preview_amounts,
    signed_like,
    to_splits,
    validated,
)
from fintrack.ui.views.dialogs.category_picker import (
    CategoryPicker,
    Choice,
    Neighbourhood,
    Offer,
    look_around,
    offer_in,
    path_of,
)
from fintrack.ui.views.dialogs.split_editor import Mode, SplitEditor
from fintrack.ui.views.dialogs.tag_picker import TagPicker, coverage_sentence, normalise

__all__ = [
    "Balance",
    "BalanceState",
    "CategoryPicker",
    "Choice",
    "Mode",
    "Neighbourhood",
    "Offer",
    "Part",
    "SplitEditor",
    "SplitError",
    "TagPicker",
    "absorb_remainder",
    "balance_of",
    "coverage_sentence",
    "even_parts",
    "look_around",
    "normalise",
    "offer_in",
    "path_of",
    "percentage_parts",
    "preview_amounts",
    "signed_like",
    "to_splits",
    "validated",
]
