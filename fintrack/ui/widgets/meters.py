"""The two widgets that show a number the user is going to act on.

`ProgressMeter` is budget progress. It carries the amount and the percentage
as text, always, because a bar that has only turned amber has told a
colourblind user nothing at all. The target tick is the other half: a budget
that is 80% spent on the 10th of the month and one that is 80% spent on the
28th are completely different situations, and only the tick distinguishes
them.

`StatTile` is the hero number. docs/DESIGN.md section 7 is explicit that the
most important figures in this application are single numbers rather than
charts, because a figure read in one glance beats a chart read in five
seconds.

Both mirror under a right-to-left layout, and both expose the geometry they
paint so that the mirroring can be checked without reading pixels.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter, QPaintEvent
from PySide6.QtWidgets import QFrame, QLabel, QProgressBar, QVBoxLayout, QWidget

from fintrack.core.money import Money
from fintrack.ui.theme import tokens
from fintrack.ui.widgets.money import DOWN, UP, MoneyLabel, isolate

SCALE = 1000
"""`QProgressBar` works in whole numbers, so the bar runs 0 to 1000 rather
than 0 to 100 and a tenth of a percent still moves it."""

TICK_WIDTH = tokens.HAIRLINE * 2


class ProgressMeter(QProgressBar):
    """How much of a budget is gone, and whether that is early or late.

    The text is `spent of budget` and the percentage, together, and it is not
    optional. `state` moves from nothing to warning to critical as the
    budget is approached and passed, and every one of those states is also
    written in words.
    """

    def __init__(
        self,
        spent: Money,
        budget: Money,
        *,
        target_fraction: float | None = None,
        currency: str = "ILS",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        if budget.is_negative:
            raise ValueError("a budget cannot be negative")
        self._currency = currency
        self.setRange(0, SCALE)
        self.setTextVisible(True)
        self.set_amounts(spent, budget, target_fraction=target_fraction)

    def set_amounts(
        self, spent: Money, budget: Money, *, target_fraction: float | None = None
    ) -> None:
        self._spent = spent
        self._budget = budget
        self._target = None if target_fraction is None else max(0.0, min(1.0, target_fraction))

        self.setValue(round(min(1.0, self.fraction) * SCALE))
        self.setFormat(self.caption)
        self.setAccessibleName(self.caption)
        self.setProperty("state", self.state)
        style = self.style()
        style.unpolish(self)
        style.polish(self)

    # -- what it knows -----------------------------------------------------

    @property
    def fraction(self) -> float:
        """Spent over budget. A float, and deliberately: this is a bar's
        width in pixels, not an amount of money. Nothing here is ever added
        to a ledger."""
        if self._budget.is_zero:
            return 1.0 if self._spent else 0.0
        return abs(self._spent.agorot) / abs(self._budget.agorot)

    @property
    def percent(self) -> int:
        return round(self.fraction * 100)

    @property
    def state(self) -> str | None:
        """Nothing, warning at 80%, serious at the line, critical past it.

        The thresholds are here rather than in the caller because a budget
        bar that meant different things on two screens would be worse than
        one that was slightly wrong on both.
        """
        if self.fraction > 1.0:
            return "critical"
        if self.fraction >= 1.0:
            return "serious"
        if self.fraction >= 0.8:
            return "warning"
        return None

    @property
    def caption(self) -> str:
        spent = self._spent.format(currency=self._currency, sign="never")
        budget = self._budget.format(currency=self._currency, sign="never")
        return isolate(f"{spent} of {budget} - {self.percent}%")

    def tick_x(self) -> float | None:
        """Where the target tick is drawn, mirrored for a right-to-left layout.

        A separate method because the platform the tests run on cannot always
        draw, and because an off-by-one in a mirrored coordinate is invisible
        in a screenshot and obvious in a number.
        """
        if self._target is None:
            return None
        span = self.width() - TICK_WIDTH
        if self.layoutDirection() is Qt.LayoutDirection.RightToLeft:
            return span * (1.0 - self._target)
        return span * self._target

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        x = self.tick_x()
        if x is None:
            return
        painter = QPainter(self)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(tokens.palette(tokens.Mode.LIGHT).ink))
        painter.drawRect(int(x), tokens.Space.XS // 2, TICK_WIDTH, self.height() - tokens.Space.XS)
        painter.end()


class StatTile(QFrame):
    """A label, one large number, and how it compares with last time.

    The delta carries an arrow as well as a sign, for the same reason every
    amount in this application does: the colour is the third channel, never
    the first.
    """

    def __init__(
        self,
        label: str,
        value: Money,
        *,
        delta: Money | None = None,
        comparison: str | None = None,
        currency: str = "ILS",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setProperty("role", "card")
        self._currency = currency

        layout = QVBoxLayout(self)
        layout.setContentsMargins(tokens.Space.M, tokens.Space.M, tokens.Space.M, tokens.Space.M)
        layout.setSpacing(tokens.Space.XS)

        self._caption = QLabel(label)
        self._caption.setProperty("role", "caption")
        layout.addWidget(self._caption)

        # The hero number is a level, not a move: what is in the account,
        # what was spent, what is safe to spend. `+₪11,153.30` under
        # "Spent this month" read as money arriving. The delta below it is
        # the part that has a direction, and it keeps its sign and arrow.
        self._value = MoneyLabel(value, currency=currency, as_magnitude=True)
        self._value.setProperty("role", "display")
        layout.addWidget(self._value)

        self._delta = QLabel()
        self._delta.setProperty("role", "caption")
        layout.addWidget(self._delta)
        self.set_delta(delta, comparison=comparison)

        self.setAccessibleName(f"{label}: {value.format(currency=currency)}")

    def set_delta(self, delta: Money | None, *, comparison: str | None = None) -> None:
        self._delta_amount = delta
        if delta is None:
            self._delta.setText("")
            self._delta.setVisible(False)
            self._delta.setProperty("state", None)
            return

        glyph = UP if delta.is_positive else DOWN if delta.is_negative else ""
        against = f" vs {comparison}" if comparison else ""
        body = delta.format(currency=self._currency, sign="always")
        self._delta.setText(isolate(f"{glyph} {body}{against}".strip()))
        self._delta.setVisible(True)
        self._delta.setProperty("state", "good" if delta.is_positive else None)
        self._delta.setAccessibleName(self._delta.text())
        style = self._delta.style()
        style.unpolish(self._delta)
        style.polish(self._delta)

    def value(self) -> Money | None:
        return self._value.amount()

    def delta(self) -> Money | None:
        return self._delta_amount

    def delta_text(self) -> str:
        return self._delta.text()


__all__ = ["SCALE", "TICK_WIDTH", "ProgressMeter", "StatTile"]
