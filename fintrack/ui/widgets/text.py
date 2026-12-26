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

from PySide6.QtCore import Qt
from PySide6.QtGui import QFontMetrics, QResizeEvent
from PySide6.QtWidgets import QLabel, QSizePolicy, QWidget


class Eliding(QLabel):
    """A label that shortens its own text to the width it is given.

    The full text stays available as `full_text` and as the tooltip, so
    nothing is lost - only hidden, and hidden visibly.

    The horizontal size policy is `Ignored` on purpose. A label that
    asked for its natural width would push the amount beside it out of
    the cell, which is the failure this class exists to prevent: of the
    two, the amount is the one that must never be cut.
    """

    def __init__(
        self,
        text: str = "",
        *,
        mode: Qt.TextElideMode = Qt.TextElideMode.ElideRight,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._full = text
        self._mode = mode
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._shorten()

    def setText(self, text: str) -> None:
        """Set the full text. What gets drawn is whatever fits."""
        self._full = text
        self._shorten()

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
        self.setToolTip(self._full if shortened != self._full else "")


__all__ = ["Eliding"]
