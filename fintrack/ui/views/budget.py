"""What you meant to spend, beside what you did.

docs/DESIGN.md section 8: one row per category - name, spent, budgeted, a
`ProgressMeter` with a target tick, and the rollover carried in. Envelope
mode adds a header strip with income to assign and what is still
unassigned. Sinking funds and goals get their own section.

**Two modes, one set of numbers.** Caps mode and envelope mode are not two
screens: the same rows are read the same way, and the envelope header is
an extra strip with an amount field per row. Switching modes keeps the
caps as the starting assignment, because somebody who has been budgeting
in caps for a year should not lose it by trying the other mode once.

**The target tick is the month, not the budget.** A category at 60% on the
10th is in trouble and a category at 60% on the 28th is fine, so the tick
sits where the month has got to - `figures.elapsed_fraction` - and the
meter draws it. That is the whole reason `ProgressMeter` takes one.

**The rollover amount is carried in, not folded in.** The row shows the
cap and what last month left separately, because "₪1,500 budget, ₪240
carried" and "₪1,740 budget" are different facts and only the first one
tells you what happens next month if you spend it all.

Sinking funds and goals are S29's and do not exist, so that section says
so rather than being quietly left out.
"""

from __future__ import annotations

from datetime import date
from enum import StrEnum
from typing import Final

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from fintrack.core.dates import Period
from fintrack.core.money import Money
from fintrack.storage.repositories import Repositories
from fintrack.ui.figures import (
    Assignment,
    BudgetRow,
    Drill,
    assignment_for,
    budget_rows,
    elapsed_fraction,
)
from fintrack.ui.i18n import tr
from fintrack.ui.theme import tokens
from fintrack.ui.views.overview import Drillable, clear_layout
from fintrack.ui.widgets import EmptyState, MoneyField, MoneyLabel, ProgressMeter

NO_BUDGETS: Final = "Nothing to budget yet. A category appears here once you have spending in it."

COLUMN_CATEGORY: Final = "Category"
COLUMN_SPENT: Final = "Spent"
COLUMN_REMAINING: Final = "Remaining"
COLUMN_CARRIED: Final = "Carried in"
COLUMN_BUDGET: Final = "Budget"
"""The headings above the rows.

There were none, and the screen was the worse for it in a way no
individual row explained: a name, a red bar, the phrase "\u20aa2,379.00
over" and a box with a number in it, and nothing saying that the box is
where a budget is typed or what the phrase is counting. The last
heading is the one that matters - a budget is set by typing in that
column and there was no other sign of it anywhere on the screen.
"""

MODE_LABEL: Final = "Budgeting by"

INCOME_TO_ASSIGN: Final = "Income to assign"
ASSIGNED: Final = "Assigned"
UNASSIGNED: Final = "Still to assign"

CARRIED_IN: Final = "{amount} carried in"
NO_CAP: Final = "no budget"
OVER_BY: Final = "{amount} over"
LEFT: Final = "{amount} left"

EMPTY_GLYPH: Final = chr(0x25D0)


class Mode(StrEnum):
    """Which way of budgeting is on screen.

    Stored as its `.value` wherever Qt holds it: a `QVariant` flattens a
    `StrEnum` to a plain string on the way back out, so the combo keeps
    the value and this converts it back.
    """

    CAPS = "Caps"
    ENVELOPE = "Envelope"


class _BudgetRow(Drillable):
    """One category: the cap, the spend, the meter and what is carried."""

    assigned = Signal(int, object)
    """A category id and the `Money` now assigned to it, in envelope mode."""

    def __init__(
        self,
        row: BudgetRow,
        *,
        target: float,
        envelope: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(row.spent, role="surface", parent=parent)
        self._row = row

        line = QHBoxLayout(self)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(tokens.Space.S)

        self.name = QLabel(row.name)
        self.name.setProperty("role", "body")
        line.addWidget(self.name, 2)

        # What was spent, on every row and in the same column.
        #
        # It used to share a slot with the meter: a budgeted row got the
        # bar, an unbudgeted one got the number. So the screen answered
        # "how much did groceries cost?" only for the categories nobody
        # had budgeted, and for the rest a person had to read a red bar
        # and the words "\u20aa2,379.00 over" and do the addition. The bar
        # is a picture of the same fact and it keeps its own column.
        self.spent = MoneyLabel(row.spent.amount, as_magnitude=True)
        line.addWidget(self.spent, 1)

        # No meter where there is nothing to measure against. A bar of
        # "spent against no budget" is full at the first shekel and says
        # only that nobody has set one, which the text beside it says in
        # words. An allowance can also come out negative, when last
        # month's deficit is larger than this month's cap.
        self.meter: ProgressMeter | None = None
        if row.allowance.is_positive:
            self.meter = ProgressMeter(row.spent.magnitude, row.allowance, target_fraction=target)
            line.addWidget(self.meter, 3)
        else:
            line.addStretch(3)

        self.remaining = QLabel(self._remaining_text())
        self.remaining.setProperty("role", "caption")
        self.remaining.setProperty("state", "critical" if row.is_over else None)
        line.addWidget(self.remaining, 1)

        self.carried = QLabel(
            tr(CARRIED_IN).format(amount=row.carried_in.format(sign="always"))
            if row.rollover
            else ""
        )
        self.carried.setProperty("role", "caption")
        line.addWidget(self.carried, 1)

        # Typeable in both modes, and this is the second attempt. The
        # field used to appear only in envelope mode, which is not the
        # mode the screen opens in - so the first thing anybody saw was
        # a column of budgets they could not set, under an empty state
        # reading "Set one on a category and it will be here" with
        # nothing on the screen that could. The modes differ in what
        # they add up to, not in whether a number can be typed: caps
        # sets a ceiling per category, envelope additionally insists the
        # assignments reach the income.
        self.field = MoneyField(value=row.budgeted)
        self.field.setAccessibleName(
            tr("assign to {}").format(row.name)
            if envelope
            else tr("budget for {}").format(row.name)
        )
        self.field.value_changed.connect(self._value_changed)
        line.addWidget(self.field, 1)

        self.setAccessibleName(
            tr("{}: {} of {}, {}").format(
                row.name,
                row.spent.magnitude.format(),
                row.allowance.format(),
                self._remaining_text(),
            )
        )

    @property
    def row(self) -> BudgetRow:
        return self._row

    def _remaining_text(self) -> str:
        if not self._row.has_budget and self._row.carried_in.is_zero:
            return tr(NO_CAP)
        if self._row.is_over:
            return tr(OVER_BY).format(amount=abs(self._row.available).format())
        return tr(LEFT).format(amount=self._row.available.format())

    def _value_changed(self, value: object) -> None:
        if isinstance(value, Money):
            self.assigned.emit(self._row.category_id, value)


class _EnvelopeStrip(QFrame):
    """Income, what is assigned, and what is not - which must reach zero."""

    def __init__(self, assignment: Assignment, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("role", "card")
        line = QHBoxLayout(self)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(tokens.Space.L)

        self.income = self._figure(line, tr(INCOME_TO_ASSIGN), assignment.income)
        self.assigned = self._figure(line, tr(ASSIGNED), assignment.assigned)
        self.unassigned = self._figure(line, tr(UNASSIGNED), assignment.unassigned)
        line.addStretch(1)

        self.sentence = QLabel()
        self.sentence.setProperty("role", "body")
        line.addWidget(self.sentence)

        self.show_assignment(assignment)

    @staticmethod
    def _figure(line: QHBoxLayout, caption: str, amount: Money) -> MoneyLabel:
        box = QVBoxLayout()
        box.setSpacing(0)
        label = QLabel(caption)
        label.setProperty("role", "caption")
        box.addWidget(label)
        value = MoneyLabel(amount)
        box.addWidget(value)
        line.addLayout(box)
        return value

    def show_assignment(self, assignment: Assignment) -> None:
        self.income.set_amount(assignment.income)
        self.assigned.set_amount(assignment.assigned)
        self.unassigned.set_amount(assignment.unassigned)
        self.sentence.setText(assignment.sentence)
        self.sentence.setProperty("state", assignment.state)
        self.sentence.setAccessibleName(assignment.sentence)
        style = self.sentence.style()
        style.unpolish(self.sentence)
        style.polish(self.sentence)


class BudgetView(QWidget):
    """The budget screen, in whichever of the two modes is chosen."""

    drill_through = Signal(object)
    mode_changed = Signal(object)
    assignment_changed = Signal(object)
    budget_set = Signal(int, object)
    """A category id and the `Money` budgeted for it, for the shell to write.

    Separate from `assignment_changed`, which carries the whole
    `Assignment` for the strip to redraw. A screen does not write to the
    database in this codebase - the dialogs decide and the caller
    writes - and the caller needs the one row that changed, not a
    recomputed total it would have to diff.
    """

    def __init__(
        self,
        repos: Repositories,
        *,
        today: date | None = None,
        mode: Mode = Mode.CAPS,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._repos = repos
        self._today = today if today is not None else date.today()
        self._period = Period.containing(self._today, "month")
        self._mode = mode
        self._rows: list[BudgetRow] = []
        self._assignment = Assignment(Money.zero())

        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(tokens.Space.M)

        column.addLayout(self._build_header())

        self.strip = _EnvelopeStrip(self._assignment)
        column.addWidget(self.strip)

        self.columns = self._build_columns()
        column.addWidget(self.columns)

        self.rows_box = QVBoxLayout()
        self.rows_box.setSpacing(tokens.Space.XS)
        column.addLayout(self.rows_box)

        self.empty = EmptyState(EMPTY_GLYPH, tr(NO_BUDGETS))
        column.addWidget(self.empty)
        column.addStretch(1)

        self.refresh()

    # -- the skeleton ------------------------------------------------------

    def _build_header(self) -> QHBoxLayout:
        line = QHBoxLayout()
        line.setSpacing(tokens.Space.S)

        self.title = QLabel(str(self._period))
        self.title.setProperty("role", "h2")
        line.addWidget(self.title)
        line.addStretch(1)

        self.mode_label = QLabel(tr(MODE_LABEL))
        self.mode_label.setProperty("role", "caption")
        line.addWidget(self.mode_label)

        self.mode_box = QComboBox()
        self.mode_box.setAccessibleName(tr("budget mode"))
        for option in Mode:
            self.mode_box.addItem(option.value, option.value)
        self.mode_box.setCurrentIndex(list(Mode).index(self._mode))
        self.mode_box.currentIndexChanged.connect(self._mode_picked)
        line.addWidget(self.mode_box)
        return line

    def _build_columns(self) -> QWidget:
        """The headings, laid out on the same stretches as a row.

        A widget rather than a layout so it can be hidden with the rows
        when there are none: headings over an empty state are a table
        promising data that is not there.
        """
        strip = QWidget()
        line = QHBoxLayout(strip)
        line.setContentsMargins(tokens.Space.M, 0, tokens.Space.M, 0)
        line.setSpacing(tokens.Space.S)
        for text, stretch in (
            (tr(COLUMN_CATEGORY), 2),
            (tr(COLUMN_SPENT), 1),
            ("", 3),
            (tr(COLUMN_REMAINING), 1),
            (tr(COLUMN_CARRIED), 1),
            (tr(COLUMN_BUDGET), 1),
        ):
            heading = QLabel(text)
            heading.setProperty("role", "caption")
            line.addWidget(heading, stretch)
        return strip

    # -- filling it in -----------------------------------------------------

    def refresh(self) -> None:
        self._rows = budget_rows(self._repos, self._period)
        self._assignment = assignment_for(self._repos, self._period, self._rows)
        self._fill_rows()
        self._show_mode()

    def _fill_rows(self) -> None:
        clear_layout(self.rows_box)
        target = elapsed_fraction(self._period, self._today)
        self.rows: list[_BudgetRow] = []
        for row in self._rows:
            widget = _BudgetRow(row, target=target, envelope=self._mode is Mode.ENVELOPE)
            widget.activated.connect(self.drill_through.emit)
            widget.assigned.connect(self._assign)
            self.rows_box.addWidget(widget)
            self.rows.append(widget)
        self.empty.setVisible(not self.rows)
        self.columns.setVisible(bool(self.rows))

    def _show_mode(self) -> None:
        self.strip.setVisible(self._mode is Mode.ENVELOPE)
        self.strip.show_assignment(self._assignment)

    # -- the two modes -----------------------------------------------------

    @property
    def mode(self) -> Mode:
        return self._mode

    def set_mode(self, mode: Mode) -> None:
        if mode is self._mode:
            return
        self._mode = mode
        self._fill_rows()
        self._show_mode()
        self.mode_changed.emit(mode)

    def _mode_picked(self, index: int) -> None:
        self.set_mode(Mode(self.mode_box.itemData(index)))

    @property
    def assignment(self) -> Assignment:
        return self._assignment

    def _assign(self, category_id: int, amount: Money) -> None:
        """One budget changed, so the unassigned remainder moves with it.

        Emits twice on purpose: `assignment_changed` is what the strip
        and the tests read, `budget_set` is what the shell writes. The
        strip is redrawn whichever mode this is, because switching to
        envelope mode must not find a stale total waiting.
        """
        self._assignment = self._assignment.with_assignment(category_id, amount)
        self.strip.show_assignment(self._assignment)
        self.assignment_changed.emit(self._assignment)
        self.budget_set.emit(category_id, amount)

    # -- what a test reads -------------------------------------------------

    @property
    def period(self) -> Period:
        return self._period

    def figures(self) -> list[Drill]:
        return [row.row.spent for row in self.rows]

    def drillables(self) -> list[Drillable]:
        return list(self.rows)


__all__ = [
    "ASSIGNED",
    "CARRIED_IN",
    "COLUMN_BUDGET",
    "COLUMN_CARRIED",
    "COLUMN_CATEGORY",
    "COLUMN_REMAINING",
    "COLUMN_SPENT",
    "INCOME_TO_ASSIGN",
    "LEFT",
    "MODE_LABEL",
    "NO_BUDGETS",
    "NO_CAP",
    "OVER_BY",
    "UNASSIGNED",
    "BudgetView",
    "Mode",
]
