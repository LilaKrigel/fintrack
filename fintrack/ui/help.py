"""What each screen is for, said once, where the screen can be seen.

**The gap this fills.** Nine screens, and nothing on any of them said
what it was. A balance sheet whose liabilities panel reads a minus is not
wrong - a card you have overpaid owes you, and the minus is the only
honest way to write that - but nobody meets a negative debt for the
first time and thinks "ah, a credit balance". They think the program
is broken. Every screen here has at least one convention like that:
obvious once stated, and inscrutable until then.

**Why one module and not a paragraph on each screen.** Text that
explains a screen is not the screen's own business - it is read once,
at the moment of confusion, and is in the way every other time.
Keeping the nine together also makes them comparable, which is how the
gaps were found: written side by side, three of them turned out to be
explaining the same convention in three different vocabularies.

**Why the sentences are in a table and not in constants.** The i18n
guard asks that a SCREAMING_CASE constant holding prose be read
through `tr` at every site that reads it. Thirty-six such constants
would be thirty-six chances to forget. A table is wrapped where it is
looked up instead - `explanation_for` is the only reader, and it
translates - which is the same choice `audit.prose_constants` already
documents for a row of column headings.

**Why this sits at the top of `ui/` and not in `views/`.** `views/`
holds screens. The shell draws the button that opens this, so a screen
package is the wrong home for it - the same reason `figures.py` lives
here.
"""

from __future__ import annotations

from typing import Final

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFrame,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from fintrack.ui.i18n import tr
from fintrack.ui.shell.navigation import Screen
from fintrack.ui.theme import tokens

ABOUT_THIS_SCREEN: Final = "About this screen"
WHAT_IS_THIS: Final = "What is this?"
EXPLAIN_HINT: Final = "Explain what this screen shows"

DIALOG_WIDTH: Final = 520
"""Pixels. Not a token, because nothing else wants this measurement."""

EXPLANATIONS: Final[dict[Screen, tuple[str, ...]]] = {
    Screen.OVERVIEW: (
        "Where this month stands, without opening anything else.",
        "The figures at the top are the month so far: what came in, what went out, "
        "and the difference between them.",
        "Nothing here is an estimate. Every figure is the sum of rows you can open and read.",
        "A total that looks too small usually means a statement has not been imported yet.",
    ),
    Screen.TRANSACTIONS: (
        "Every row from every statement you have imported, in one list.",
        "Click a category cell to change it. The choice is remembered for that merchant, "
        "so the rows that follow file themselves.",
        "Money moved between two of your own accounts is a transfer, not spending, and is "
        "left out of the spending figures on every other screen.",
        "Importing the same statement twice adds nothing: a row already held is recognised "
        "and skipped.",
    ),
    Screen.BUDGET: (
        "What you meant to spend this month, beside what you have spent.",
        "To set a budget, type an amount in the field at the end of a category's row. It is "
        "saved as you type, and a category appears here once you have spending in it.",
        "The bar fills as spending builds up, and the tick on it marks how far through the "
        "month you are. Full is not failure - it means the budget is spent.",
        "Caps sets a ceiling for each category. Envelope adds a total at the top so you can "
        "assign your income until nothing is left over. Budgets are monthly, and there are "
        "no sinking funds or savings goals yet.",
    ),
    Screen.CALENDAR: (
        "The month laid out day by day, so spending can be seen in its shape.",
        "A day shows what was bought on it. A card purchase appears on the day you bought it, "
        "not the day the card is settled.",
        "The monthly card debit appears on the day it leaves the current account, which is "
        "why one day a month is much larger than the rest.",
        "Click a day to see its rows. Back, beside the title, returns to the month.",
    ),
    Screen.REPORTS: (
        "Spending grouped the way you want to read it, over a period you choose.",
        "Change the period and the grouping at the top; every figure below follows them.",
        "Transfers and savings are excluded, because moving your own money is not an expense.",
        "Export writes exactly what is on screen - the same rows, the same period.",
    ),
    Screen.ACCOUNTS: (
        "Each account you hold, what is in it, and whether it still agrees.",
        "The balance is computed from the rows, not stored. It can only be wrong if a "
        "statement is missing.",
        "Check against the statement to compare the balance here with the one the bank printed.",
        "A card's balance is what is owed on it and has not been settled yet.",
    ),
    Screen.NET_WORTH: (
        "What you own, what you owe, and the difference between them on a single day.",
        "Which side an account sits on is decided by the kind of account it is, never by "
        "today's balance. A current account that is overdrawn stays under What you own as "
        "a negative amount; it does not move across and become a debt.",
        "What you owe is normally positive. A card you have overpaid shows a negative amount "
        "there, because the card owes you rather than the other way round - and that raises "
        "your net worth instead of lowering it.",
        "Over time samples the last day of each month, so a line that climbs in one step is "
        "telling you the month, not the day.",
    ),
    Screen.ALERTS: (
        "Things worth knowing now, while there is still time to act on them.",
        "Each alert says what it found and why it matters, and nothing is raised twice.",
        "An alert is a reading of your own rows, never advice about what to do.",
        "An empty list is the normal state and means nothing was found.",
    ),
    Screen.SETTINGS: (
        "How the application behaves, and what happens to your data.",
        "Everything stays on this computer, encrypted with your passphrase. Nothing is sent "
        "anywhere.",
        "A backup is a copy of the encrypted file and opens with the passphrase it had when "
        "it was taken, not the current one.",
        "An export is plain and unencrypted. It is yours to take elsewhere, and worth keeping "
        "somewhere safe.",
    ),
}
"""Every screen, explained: first the summary, then three points.

A dictionary keyed by `Screen` rather than a method on it, because the
enum lives in `shell/` and knows about navigation; what a screen means
to a reader is not navigation's business. `test_help.py` checks that
the nine keys are the nine members, so a tenth screen cannot ship
without its explanation.
"""

__all__ = [
    "ABOUT_THIS_SCREEN",
    "DIALOG_WIDTH",
    "EXPLAIN_HINT",
    "EXPLANATIONS",
    "WHAT_IS_THIS",
    "HelpDialog",
    "explanation_for",
]


def explanation_for(screen: Screen) -> tuple[str, ...]:
    """The summary and points for one screen, translated.

    The only reader of `EXPLANATIONS`, which is what makes wrapping it
    here enough: there is no second site to forget.
    """
    return tuple(tr(line) for line in EXPLANATIONS[screen])


class HelpDialog(QDialog):
    """One screen explained, in a box that goes away when it is read."""

    def __init__(self, screen: Screen, *, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lines = explanation_for(screen)

        heading = f"{tr(ABOUT_THIS_SCREEN)} {chr(0x2014)} {tr(screen.value)}"
        self.setWindowTitle(heading)
        self.setModal(True)
        self.setAccessibleName(heading)

        column = QVBoxLayout(self)
        column.setContentsMargins(*(tokens.Space.L,) * 4)
        column.setSpacing(tokens.Space.M)

        self.heading = QLabel(heading)
        self.heading.setProperty("role", "h2")
        self.heading.setWordWrap(True)
        column.addWidget(self.heading)

        # The summary carries the screen on its own, for somebody who
        # reads one sentence and closes the box. The points below are
        # for the one who does not.
        self.summary = QLabel(lines[0])
        self.summary.setWordWrap(True)
        self.summary.setProperty("role", "body")
        column.addWidget(self.summary)

        rule = QFrame()
        rule.setFrameShape(QFrame.Shape.HLine)
        rule.setProperty("role", "separator")
        column.addWidget(rule)

        self.points: list[QLabel] = []
        for line in lines[1:]:
            # A bullet drawn into the text rather than by a list
            # widget: these are three sentences, not data, and a
            # QListWidget would bring selection, focus and a scrollbar
            # to a thing nobody can interact with.
            point = QLabel(f"{chr(0x2022)}  {line}")
            point.setWordWrap(True)
            point.setProperty("role", "body")
            point.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            column.addWidget(point)
            self.points.append(point)

        column.addStretch(1)

        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        self.buttons.rejected.connect(self.reject)
        self.buttons.accepted.connect(self.accept)
        column.addWidget(self.buttons)

        # Wide enough that a sentence is a sentence and not a column of
        # two words. At the default width Qt gave these four paragraphs
        # about 230px and wrapped the longest of them to eleven lines.
        self.setMinimumWidth(DIALOG_WIDTH)
