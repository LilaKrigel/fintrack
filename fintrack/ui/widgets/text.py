"""Text that has to fit in a space it does not control.

A merchant name is as long as the merchant made it - an Israeli card
export prints things like "חניון הרכבת המרכזית בע\"מ - סניף 4", and that
is an ordinary length, not a freak one - and a calendar cell is a
seventh of a grid wide. Something has to give, and `QLabel` gives in the worst way
available: it draws what fits and cuts the rest, mid-glyph, with nothing
on screen to say it did. In a right-to-left layout the cut lands on the
visual left, which is where an amount sits, so the number is what
disappears.

An ellipsis says the name was shortened. A clean cut looks like the data.
"""

from __future__ import annotations

from typing import Final

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QFontMetrics, QResizeEvent
from PySide6.QtWidgets import QLabel, QSizePolicy, QWidget

from fintrack.ui.theme import tokens

FLOOR_CHARS: Final = 6
"""How much a `keeps_width` label may be squeezed down to.

Six characters is enough for "Marc…" or "שנואר…" - a shortened month
still says which month. Below that an ellipsis is all there is, and a
label showing nothing but an ellipsis is worse than one that pushes.
"""


class Eliding(QLabel):
    """A label that shortens its own text to the width it is given.

    The full text stays available as `full_text` and as the tooltip, so
    nothing is lost - only hidden, and hidden visibly.

    The horizontal size policy is `Ignored` by default, on purpose. A
    label that asked for its natural width would push the amount beside
    it out of the cell, which is the failure this class exists to
    prevent: of the two, the amount is the one that must never be cut.

    **`keeps_width` is for the other case, and it is not a nicety.**
    `Ignored` means a layout may give the label nothing at all, and in a
    row that ends in a stretch that is exactly what happens: the stretch
    takes every spare pixel and the label is drawn at zero width. That
    is right for a name beside an amount and wrong for a heading, which
    was how the month above the calendar grid came to be missing
    entirely, leaving two arrows with nothing between them. A
    `keeps_width` label asks for its full text, gives way under real
    pressure, and stops at `FLOOR_CHARS`.
    """

    def __init__(
        self,
        text: str = "",
        *,
        mode: Qt.TextElideMode = Qt.TextElideMode.ElideRight,
        keeps_width: bool = False,
        aside: str = "",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._full = text
        self._mode = mode
        self._keeps_width = keeps_width
        self._aside = aside
        horizontal = QSizePolicy.Policy.Preferred if keeps_width else QSizePolicy.Policy.Ignored
        self.setSizePolicy(horizontal, QSizePolicy.Policy.Preferred)
        self._shorten()

    def sizeHint(self) -> QSize:
        """The width of the whole text, not of the shortened form.

        `QLabel` measures what it is currently drawing, and what it is
        currently drawing is however much fitted last time. Asked for its
        hint after a squeeze it would report the squeezed width, the
        layout would believe it, and the label would never grow back.
        """
        hint = super().sizeHint()
        if not self._keeps_width:
            return hint
        return QSize(QFontMetrics(self.font()).horizontalAdvance(self._full), hint.height())

    def minimumSizeHint(self) -> QSize:
        hint = super().minimumSizeHint()
        if not self._keeps_width:
            return hint
        floor = QFontMetrics(self.font()).horizontalAdvance("0" * FLOOR_CHARS)
        return QSize(min(floor, self.sizeHint().width()), hint.height())

    def setText(self, text: str) -> None:
        """Set the full text. What gets drawn is whatever fits."""
        self._full = text
        self._shorten()
        if self._keeps_width:
            self.updateGeometry()

    @property
    def full_text(self) -> str:
        """What it would say with room. Tests and tooltips want this one,
        never `text()`, which is the shortened form."""
        return self._full

    @property
    def is_shortened(self) -> bool:
        return self.text() != self._full

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._shorten()

    def _shorten(self) -> None:
        room = max(0, self.width())
        shortened = QFontMetrics(self.font()).elidedText(self._full, self._mode, room)
        # `QLabel.setText`, not `self.setText`, which would recurse.
        super().setText(shortened)
        self.setToolTip(self._tooltip(shortened))

    def _tooltip(self, shortened: str) -> str:
        """What hovering says: the full text when it was cut, plus `aside`.

        `aside` is for the caller that has something to add which is not
        on screen at all - a calendar cell shows what an item was and
        keeps what it cost here - and it shows whether or not the label
        had to be shortened.
        """
        if self._aside:
            return f"{self._full} {self._aside}".strip()
        return self._full if shortened != self._full else ""


class Paragraph(QLabel):
    """A wrapped note, held to a width the eye can track back across.

    Capping the width is one line - `setMaximumWidth` - and on its own
    it slices the last line off the text. The reason is worth writing
    down, because nothing on screen says it:

    A vertical `QBoxLayout` works out how tall a wrapped label has to
    be by asking it `heightForWidth(w)`, and the `w` it passes is the
    width of the *column*, not the width the label will be drawn at.
    `QLabel` answers honestly for the width it was asked about and
    knows nothing about its own maximum, so a note capped at 680 in a
    1,088-pixel column was measured for 1,088, given two lines' worth
    of height, and then drawn wrapped into three. The third came out
    sliced through the middle.

    Clamping the question to the width this label can actually take is
    the whole fix. `tests/ui/test_with_data.py` has a test that walks
    every screen looking for exactly this, which is how it was caught.
    """

    def __init__(
        self,
        text: str = "",
        *,
        measure: int = tokens.TEXT_MEASURE,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(text, parent)
        self.setWordWrap(True)
        self.setMaximumWidth(measure)
        policy = self.sizePolicy()
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def heightForWidth(self, width: int) -> int:
        return int(super().heightForWidth(min(width, self.maximumWidth())))


__all__ = ["FLOOR_CHARS", "Eliding", "Paragraph"]
