"""Adding an account after the first run.

**The gap this fills.** Accounts could be added in the onboarding
wizard and nowhere else. Open a second card, change bank, or simply
skip the step on the first run, and there was no way to add one ever
again - the Accounts screen showed "No accounts yet. Add one, and
import a statement into it." with nothing on it that could, and the
import wizard refused to start with "Add an account before importing"
without saying where. Two messages telling somebody to do a thing the
application did not let them do.

**Why this wraps `AccountsPage` rather than being a form.** That page
already asks for the name, the kind, the opening balance and the
date; already refuses a half-typed row without shouting at somebody
mid-keystroke; already turns drafts into `Account` objects through
`accounts_from`; and already has tests. A second form would be a
second place for the rules about what an account needs to live, and
the two would drift the first time one of them changed.
"""

from __future__ import annotations

from datetime import date

from PySide6.QtWidgets import QDialog, QDialogButtonBox, QVBoxLayout, QWidget

from fintrack.core.models import Account
from fintrack.ui.i18n import tr
from fintrack.ui.theme import tokens
from fintrack.ui.wizards.onboarding import AccountsPage

TITLE = "Add an account"
LEAD = "A card, a current account, a savings account - whatever the statement comes from."

__all__ = ["LEAD", "TITLE", "AccountDialog"]


class AccountDialog(QDialog):
    """One or more new accounts, named and ready to be written."""

    def __init__(
        self,
        *,
        today: date | None = None,
        rows: int = 1,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._today = today if today is not None else date.today()

        self.setWindowTitle(tr(TITLE))
        self.setModal(True)
        self.setAccessibleName(tr(TITLE))

        column = QVBoxLayout(self)
        column.setContentsMargins(*(tokens.Space.M,) * 4)
        column.setSpacing(tokens.Space.M)

        self.page = AccountsPage(rows=rows)
        column.addWidget(self.page)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        column.addWidget(self.buttons)

        # Nothing typed yet is not an account, so OK starts off and
        # follows the page from then on. `AccountsPage` already decides
        # what "ready" means and says why when it is not.
        self._ok().setEnabled(self.page.is_ready and bool(self.accounts()))
        self.page.ready_changed.connect(self._ready_changed)

    def _ok(self) -> QWidget:
        button = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        assert button is not None
        return button

    def _ready_changed(self, ready: bool) -> None:
        self._ok().setEnabled(ready and bool(self.accounts()))

    def accounts(self) -> list[Account]:
        """The accounts typed in, blank rows left out."""
        return self.page.accounts(today=self._today)
