"""Where you can be in this application, and how you got there.

Nine destinations, fixed. They are an enum rather than strings because a
typo in a screen name should be an import error and not a blank window, and
because the sidebar, the shortcuts and the stack of screens all have to agree
about the same list without any of them owning it.

The navigator keeps history. The reason is docs/DESIGN.md section 9: a user
who clicks a transaction on the Overview, lands on Transactions filtered to
it, and then wants to be back where they were should not have to rebuild the
Overview in their head. Going back to where you were is not the same as
going to the screen you were on, but it is the half of it that is cheap.
"""

from __future__ import annotations

from enum import StrEnum

from PySide6.QtCore import QObject, Signal


class Screen(StrEnum):
    """The nine screens of docs/DESIGN.md section 8, in sidebar order."""

    OVERVIEW = "Overview"
    TRANSACTIONS = "Transactions"
    BUDGET = "Budget"
    CALENDAR = "Calendar"
    REPORTS = "Reports"
    ACCOUNTS = "Accounts"
    NET_WORTH = "Net worth"
    ALERTS = "Alerts"
    SETTINGS = "Settings"

    @property
    def glyph(self) -> str:
        """The mark shown when the sidebar is collapsed to icons.

        Geometric shapes rather than an icon font: this package has no icon
        set, and a collapsed sidebar labelled with nothing at all would be
        nine identical buttons. Each one also keeps its name as a tooltip and
        as its accessible name, so the glyph is never the only way to tell
        them apart.
        """
        return {
            Screen.OVERVIEW: chr(0x25A0),  # BLACK SQUARE
            Screen.TRANSACTIONS: chr(0x2261),  # IDENTICAL TO - a list of rows
            Screen.BUDGET: chr(0x25D0),  # CIRCLE WITH LEFT HALF BLACK
            Screen.CALENDAR: chr(0x25A6),  # SQUARE WITH ORTHOGONAL CROSSHATCH
            Screen.REPORTS: chr(0x2583),  # LOWER THREE EIGHTHS BLOCK - a bar
            Screen.ACCOUNTS: chr(0x25AD),  # WHITE RECTANGLE - a card
            Screen.NET_WORTH: chr(0x25E2),  # BLACK LOWER RIGHT TRIANGLE
            Screen.ALERTS: chr(0x26A0),  # WARNING SIGN
            Screen.SETTINGS: chr(0x2699),  # GEAR
        }[self]

    @property
    def shortcut(self) -> str:
        """`Ctrl+1` through `Ctrl+9`, in sidebar order.

        docs/DESIGN.md section 9: the keyboard is first-class, and there is
        no mouse-only path to any feature.
        """
        return f"Ctrl+{list(Screen).index(self) + 1}"

    @property
    def placeholder(self) -> str:
        """What this screen will show, said plainly until it shows it.

        docs/DESIGN.md section 9 again: empty states teach. A shell whose
        screens are all blank rectangles would be a shell nobody could check,
        and these sentences are what the navigation tests read to know which
        screen they are looking at.
        """
        return {
            Screen.OVERVIEW: "Your month at a glance, once there is a month to glance at.",
            Screen.TRANSACTIONS: "Every row of every statement you have imported.",
            Screen.BUDGET: "What you meant to spend, beside what you did.",
            Screen.CALENDAR: "What is due and what arrives, day by day.",
            Screen.REPORTS: "Where the money went, drawn however you like.",
            Screen.ACCOUNTS: "Your accounts, their balances and when each was last imported.",
            Screen.NET_WORTH: "What you own less what you owe, over time.",
            Screen.ALERTS: "Anything that needs looking at, and the action that settles it.",
            Screen.SETTINGS: "Security, data, categories, household and appearance.",
        }[self]


class Navigator(QObject):
    """Which screen is showing, and the ones behind it."""

    changed = Signal(object)
    """The `Screen` now showing. Emitted only on a real change: re-selecting
    the screen you are already on is not navigation, and a sidebar that
    emitted anyway would reset whatever the screen was doing."""

    def __init__(self, start: Screen = Screen.OVERVIEW, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._current = start
        self._history: list[Screen] = []

    @property
    def current(self) -> Screen:
        return self._current

    @property
    def history(self) -> tuple[Screen, ...]:
        """Where you have been, oldest first, not including where you are."""
        return tuple(self._history)

    def go_to(self, screen: Screen) -> bool:
        """Show a screen. Returns whether anything actually moved."""
        if screen is self._current:
            return False
        self._history.append(self._current)
        self._current = screen
        self.changed.emit(screen)
        return True

    def back(self) -> bool:
        """Return to the previous screen, if there is one.

        The step back is not itself recorded, or back would alternate
        between two screens forever instead of unwinding.
        """
        if not self._history:
            return False
        self._current = self._history.pop()
        self.changed.emit(self._current)
        return True

    @property
    def can_go_back(self) -> bool:
        return bool(self._history)


__all__ = ["Navigator", "Screen"]
