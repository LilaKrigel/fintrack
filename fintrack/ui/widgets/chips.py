"""Small labels that carry a fact: a category, a tag, how a guess was made.

The three of them share one rule from docs/DESIGN.md section 6: **nothing is
conveyed by colour alone**. A category chip has a coloured dot *and* the
category's name. A confidence badge has an icon *and* the word `rule` or
`learned` *and* the number. Remove every colour from this file and all three
still say exactly what they said before.

The dot is painted rather than styled. A category's colour is the user's
choice, so it arrives at runtime, and the alternative - building a stylesheet
string per chip - is the thing the design system forbids and the thing that
makes a theme switch miss widgets.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Final

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QMouseEvent, QPainter, QPaintEvent
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget

from fintrack.ui.i18n import tr
from fintrack.ui.theme import tokens

DOT_SIZE: Final = tokens.Space.S
"""The coloured dot on a category chip. Small enough that it cannot be the
thing carrying the meaning."""

REMOVE_GLYPH: Final = chr(0x00D7)
"""MULTIPLICATION SIGN, which is the close glyph every interface uses and is
not the letter x."""


class Decision(StrEnum):
    """How an automatic category came to be chosen.

    `GUESS` is not a fourth mechanism - it is what the other three are called
    when the confidence behind them is low enough that the user should look.
    Naming it separately is the point: a badge that says `learned 41%` is
    read as a fact with a number beside it, and one that says `guess` is read
    as a question.
    """

    RULE = "rule"
    MERCHANT = "merchant"
    LEARNED = "learned"
    GUESS = "guess"

    @property
    def glyph(self) -> str:
        return {
            Decision.RULE: chr(0x2261),  # IDENTICAL TO - a rule matched exactly
            Decision.MERCHANT: chr(0x2302),  # HOUSE - the merchant's own category
            Decision.LEARNED: chr(0x223F),  # SINE WAVE - learned from corrections
            Decision.GUESS: chr(0x003F),  # QUESTION MARK
        }[self]


SURE_ENOUGH: Final = 60
"""Below this, any decision is presented as a guess. The threshold at which
the categoriser abstains entirely is its own business (work package S21);
this is only about how the badge reads."""


class _Chip(QWidget):
    """A rounded label with an optional dot and an optional remove button."""

    removed = Signal()

    def __init__(
        self,
        text: str,
        *,
        color: str | None = None,
        removable: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._color = color
        self.setProperty("role", "chip")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(tokens.Space.SM, tokens.Space.XS, tokens.Space.S, tokens.Space.XS)
        layout.setSpacing(tokens.Space.S)
        if color is not None:
            layout.addSpacing(DOT_SIZE)

        self._label = QLabel(text)
        self._label.setProperty("role", "caption")
        layout.addWidget(self._label)

        self._remove: QPushButton | None = None
        if removable:
            self._remove = QPushButton(REMOVE_GLYPH)
            self._remove.setProperty("variant", "quiet")
            self._remove.setAccessibleName(tr("remove {}").format(text))
            self._remove.setFlat(True)
            self._remove.clicked.connect(self.removed.emit)
            layout.addWidget(self._remove)

        self.setAccessibleName(text)

    def text(self) -> str:
        return self._label.text()

    @property
    def is_removable(self) -> bool:
        return self._remove is not None

    def dot_rect(self) -> QRectF:
        """Where the dot is drawn, mirrored under a right-to-left layout.

        Returned rather than only painted so that the mirroring can be
        checked without reading pixels - which matters because the platform
        the tests run on cannot always draw at all.
        """
        top = (self.height() - DOT_SIZE) / 2
        left: float
        if self.layoutDirection() is Qt.LayoutDirection.RightToLeft:
            left = self.width() - tokens.Space.SM - DOT_SIZE
        else:
            left = float(tokens.Space.SM)
        return QRectF(left, top, DOT_SIZE, DOT_SIZE)

    def paintEvent(self, event: QPaintEvent) -> None:
        super().paintEvent(event)
        if self._color is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(self._color))
        painter.drawEllipse(self.dot_rect())
        painter.end()

    def sizeHint(self) -> QSize:
        hint = super().sizeHint()
        return QSize(hint.width(), max(hint.height(), tokens.ROW_HEIGHT - tokens.Space.S))


class CategoryChip(_Chip):
    """A category: its colour as a dot, its name as the thing you read."""

    def __init__(
        self,
        name: str,
        *,
        color: str | None = None,
        removable: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(
            name,
            color=color or tokens.palette(tokens.Mode.LIGHT).ink_secondary,
            removable=removable,
            parent=parent,
        )


class TagChip(_Chip):
    """A tag. No dot: a tag has no colour of its own, only a name."""

    def __init__(self, name: str, *, removable: bool = True, parent: QWidget | None = None) -> None:
        super().__init__(f"#{name}", removable=removable, parent=parent)
        self._name = name

    def name(self) -> str:
        """The tag without the hash the interface adds in front of it."""
        return self._name


class ConfidenceBadge(QWidget):
    """How an automatic decision was made, and how sure it was.

    Clicking it asks for the explanation, which is the half of
    docs/DESIGN.md section 9 that matters: an automatic decision the user
    cannot interrogate is one they have to either trust or abandon.
    """

    explain_requested = Signal()

    def __init__(
        self,
        decision: Decision,
        confidence: int,
        *,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        if not 0 <= confidence <= 100:
            raise ValueError(f"confidence is a percentage, got {confidence}")
        self._decision = decision
        self._confidence = confidence

        shown = self.shown_decision
        layout = QHBoxLayout(self)
        layout.setContentsMargins(tokens.Space.S, tokens.Space.XS, tokens.Space.S, tokens.Space.XS)
        layout.setSpacing(tokens.Space.XS)

        self._label = QLabel(f"{shown.glyph} {shown.value} {confidence}%")
        self._label.setProperty("role", "caption")
        layout.addWidget(self._label)

        self.setProperty("role", "chip")
        self.setProperty("state", None if shown is not Decision.GUESS else "warning")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(
            tr("categorised by {}, {} percent confident").format(shown.value, confidence)
        )
        self.setToolTip(tr("why was this chosen?"))

    @property
    def shown_decision(self) -> Decision:
        """What the badge calls itself, which is not always how it was decided."""
        if self._confidence < SURE_ENOUGH:
            return Decision.GUESS
        return self._decision

    @property
    def decision(self) -> Decision:
        """How it was actually decided, whatever the badge says."""
        return self._decision

    @property
    def confidence(self) -> int:
        return self._confidence

    def text(self) -> str:
        return self._label.text()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() is Qt.MouseButton.LeftButton:
            self.explain_requested.emit()
        super().mouseReleaseEvent(event)


__all__ = [
    "DOT_SIZE",
    "REMOVE_GLYPH",
    "SURE_ENOUGH",
    "CategoryChip",
    "ConfidenceBadge",
    "Decision",
    "TagChip",
]
