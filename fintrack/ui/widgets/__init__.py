"""The fixed set of controls every screen is built from.

docs/DESIGN.md section 6 names eleven, and these are them. The point of a
fixed set is that a screen cannot invent a twelfth: an interface where each
view styles its own money label is one where half of them get the sign
convention wrong and nobody notices until a report disagrees with itself.

Three rules run through all of them, and each one is tested rather than
promised:

* **Money is `Money`.** No widget here holds an amount as a float, at any
  point, including while someone is typing it.
* **Nothing is said by colour alone.** Every amount has a sign and a
  direction glyph, every status has a word, every selection has a mark.
* **Everything mirrors.** A Hebrew interface is the same interface with the
  layout reversed, and the widgets that paint rather than lay out expose
  their geometry so the mirroring can be checked as a number.
"""

from fintrack.ui.widgets.chips import (
    SURE_ENOUGH,
    CategoryChip,
    ConfidenceBadge,
    Decision,
    TagChip,
)
from fintrack.ui.widgets.dates import DateRangePicker, Preset
from fintrack.ui.widgets.feedback import EmptyState, Toast
from fintrack.ui.widgets.meters import ProgressMeter, StatTile
from fintrack.ui.widgets.money import MoneyField, MoneyLabel, isolate, to_latin_digits
from fintrack.ui.widgets.table import DataTable
from fintrack.ui.widgets.text import Eliding, Paragraph

__all__ = [
    "SURE_ENOUGH",
    "CategoryChip",
    "ConfidenceBadge",
    "DataTable",
    "DateRangePicker",
    "Decision",
    "Eliding",
    "EmptyState",
    "MoneyField",
    "MoneyLabel",
    "Paragraph",
    "Preset",
    "ProgressMeter",
    "StatTile",
    "TagChip",
    "Toast",
    "isolate",
    "to_latin_digits",
]
