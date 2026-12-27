"""The alerts screen: what is wrong, grouped, each with the way out.

S33 decides what is worth saying and the service remembers what has
been dealt with. This arranges them, and the arrangement is the whole
of its job.

**Grouped by severity, loudest first.** A flat list sorted by time
puts a subscription price rise above a projected overdraft because it
was noticed first, and a person scanning the screen has to do the
sorting. Groups do it for them.

**Every alert carries its action as a button.** docs/DESIGN.md section
9 is "undo, not confirm"; the companion to that is that a warning
without something to press is a worry rather than a warning.

**Dismiss and snooze are on the alert, not in a menu.** They are the
two things somebody does most often on this screen, and burying them
is how a screen earns the habit of being ignored.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date
from typing import Final

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from fintrack.core.alerts import Alert, Severity, Sweep
from fintrack.services.alert_service import AlertService, Shown
from fintrack.ui.i18n import tr
from fintrack.ui.theme import tokens
from fintrack.ui.views.overview import FIX_IT, OK_GLYPH, clear_layout
from fintrack.ui.widgets import EmptyState, MoneyLabel
from fintrack.ui.widgets.scroller import scrolling

ALL_CLEAR: Final = "Nothing needs attention"
ALL_CLEAR_BODY: Final = "Everything that was flagged has been dealt with."

ALERTS_REGION: Final = "Alerts"
"""The scrolling region's name, for anyone navigating by region."""

HEADINGS: Final[dict[Severity, str]] = {
    Severity.CRITICAL: "Today",
    Severity.SERIOUS: "This week",
    Severity.WARNING: "Worth knowing",
    Severity.INFORMATION: "For information",
}
"""Named by when a person should act rather than by how loud the
badge is: "critical" tells somebody how the application feels, and
"today" tells them what to do."""

STATES: Final[dict[Severity, str]] = {
    Severity.CRITICAL: "critical",
    Severity.SERIOUS: "serious",
    Severity.WARNING: "warning",
    Severity.INFORMATION: "good",
}

SNOOZE: Final = "Later"
DISMISS: Final = "Dismiss"


class AlertRow(QFrame):
    """One alert: what, how much, and the button that settles it."""

    acted = Signal(object)
    dismissed = Signal(object)
    snoozed = Signal(object)

    def __init__(self, alert: Alert, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.alert = alert
        self.setProperty("role", "row")
        self.setProperty("state", STATES[alert.severity])

        column = QVBoxLayout(self)
        column.setContentsMargins(*(tokens.Space.S,) * 4)
        column.setSpacing(tokens.Space.XS)

        header = QHBoxLayout()
        self.title = QLabel(alert.title)
        self.title.setProperty("role", "body")
        header.addWidget(self.title, 1)
        if alert.amount is not None:
            # A size, not a direction: see `MoneyLabel.as_magnitude`.
            # "₪2,379.00 over budget" is not an upward move and it is
            # not good news, which is what the arrow and the green said.
            self.amount: MoneyLabel | None = MoneyLabel(alert.amount, as_magnitude=True)
            header.addWidget(self.amount)
        else:
            self.amount = None
        column.addLayout(header)

        self.explanation = QLabel(alert.explanation)
        self.explanation.setProperty("role", "caption")
        self.explanation.setWordWrap(True)
        column.addWidget(self.explanation)

        self.advice = QLabel(alert.action)
        # As quiet as the explanation above it. Set in body ink, the
        # advice was the strongest line in the row - louder than the
        # fact it is advice about, and louder than the title. Three
        # weights for three lines was one too many: the title leads,
        # and the two lines under it are both supporting detail.
        self.advice.setProperty("role", "caption")
        self.advice.setWordWrap(True)
        column.addWidget(self.advice)

        buttons = QHBoxLayout()
        self.action = QPushButton(tr(FIX_IT))
        self.action.setProperty("variant", "primary")
        self.action.setAccessibleName(f"{tr(FIX_IT)}: {alert.action}")
        self.action.clicked.connect(lambda: self.acted.emit(alert))
        buttons.addWidget(self.action)

        self.snooze = QPushButton(tr(SNOOZE))
        self.snooze.clicked.connect(lambda: self.snoozed.emit(alert))
        buttons.addWidget(self.snooze)

        self.dismiss = QPushButton(tr(DISMISS))
        self.dismiss.clicked.connect(lambda: self.dismissed.emit(alert))
        buttons.addWidget(self.dismiss)
        buttons.addStretch(1)
        column.addLayout(buttons)

        # The severity is in the accessible name as a word, not only
        # in the state that paints it: section 6 says nothing is told
        # by colour alone, and a screen reader has no colour at all.
        self.setAccessibleName(f"{alert.severity.value}: {alert.title}. {alert.explanation}")


class SeverityGroup(QFrame):
    """One heading and the alerts under it."""

    def __init__(
        self, severity: Severity, alerts: Sequence[Alert], parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self.severity = severity
        self.rows: list[AlertRow] = []
        self.setProperty("role", "card")

        column = QVBoxLayout(self)
        column.setContentsMargins(*(tokens.Space.M,) * 4)
        column.setSpacing(tokens.Space.XS)

        self.heading = QLabel(f"{tr(HEADINGS[severity])} ({len(alerts)})")
        self.heading.setProperty("role", "h2")
        column.addWidget(self.heading)

        for alert in alerts:
            row = AlertRow(alert)
            column.addWidget(row)
            self.rows.append(row)


class AlertsView(QWidget):
    """Everything that needs a decision, grouped by when."""

    acted = Signal(object)
    changed = Signal()

    def __init__(
        self,
        service: AlertService,
        source: Sweep,
        *,
        today: date | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._service = service
        self._source = source
        self._today = today if today is not None else date.today()
        self._shown = Shown()
        self.groups: list[SeverityGroup] = []

        # The groups go in a scroll area, and the reason is not that a
        # long list is nicer to scroll.
        #
        # Without one, Qt has to fit every row in the height the screen
        # happens to have. It does not clip the overflow - it shares the
        # height out and takes each row below its own minimum - so a
        # sweep that found sixty things worth knowing drew sixty rows
        # about four pixels tall: a card full of faint horizontal lines
        # with no text in any of them, and the group's own heading
        # sliced through the middle. The alert that mattered was in
        # there somewhere, drawn at a height nobody can read.
        #
        # This is the third screen to hit it, after Overview and
        # Settings, and the first where the number of rows is not under
        # anyone's control: a card statement with sixty uncategorised
        # lines produces sixty alerts.
        content = QWidget()
        inner = QVBoxLayout(content)
        inner.setContentsMargins(0, 0, 0, 0)
        inner.setSpacing(tokens.Space.M)

        self.groups_layout = QVBoxLayout()
        self.groups_layout.setSpacing(tokens.Space.M)
        inner.addLayout(self.groups_layout, 1)

        self.empty = EmptyState(OK_GLYPH, f"{tr(ALL_CLEAR)}. {tr(ALL_CLEAR_BODY)}")
        self.empty.setVisible(False)
        inner.addWidget(self.empty)

        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.addWidget(scrolling(content, name=tr(ALERTS_REGION)))

        self.refresh()

    @property
    def shown(self) -> Shown:
        return self._shown

    @property
    def rows(self) -> list[AlertRow]:
        return [row for group in self.groups for row in group.rows]

    def refresh(self) -> None:
        self._shown = self._service.current(self._source, today=self._today)
        clear_layout(self.groups_layout)
        self.groups = []

        # By rank rather than by the order the enum happens to be
        # written in: a member added in the middle of S33 would
        # otherwise silently reorder this screen.
        for severity in sorted(Severity, key=lambda item: -item.rank):
            found = self._shown.of_severity(severity)
            if not found:
                continue
            group = SeverityGroup(severity, found)
            for row in group.rows:
                row.acted.connect(self.acted.emit)
                row.dismissed.connect(self._dismiss)
                row.snoozed.connect(self._snooze)
            self.groups_layout.addWidget(group)
            self.groups.append(group)

        self.groups_layout.addStretch(1)
        self.empty.setVisible(not self._shown.alerts)

    def _dismiss(self, alert: Alert) -> None:
        self._service.dismiss(alert, today=self._today)
        self.refresh()
        self.changed.emit()

    def _snooze(self, alert: Alert) -> None:
        self._service.snooze(alert, today=self._today)
        self.refresh()
        self.changed.emit()

    @property
    def badge(self) -> Severity | None:
        """What the sidebar should show, or nothing at all."""
        return self._shown.loudest


__all__ = [
    "ALERTS_REGION",
    "ALL_CLEAR",
    "ALL_CLEAR_BODY",
    "DISMISS",
    "HEADINGS",
    "SNOOZE",
    "STATES",
    "AlertRow",
    "AlertsView",
    "SeverityGroup",
]
