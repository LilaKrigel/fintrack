"""What the application says after it has done something, and before it has.

`Toast` is the other half of docs/DESIGN.md section 9's second principle:
**undo, not confirm**. An action that happens immediately with an undo offer
beats a modal asking "are you sure?", but only if the offer is actually
reachable - so the timer stops while the pointer is over it. A toast that
expires while the user is reading it has turned an undo into a confirm after
all.

`EmptyState` is the sixth principle: no blank screens. Every one says what
belongs there and offers the button that starts it.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Final

from PySide6.QtCore import QEvent, Qt, QTimer, Signal
from PySide6.QtGui import QEnterEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from fintrack.ui.i18n import tr
from fintrack.ui.theme import tokens

DEFAULT_SECONDS: Final = tokens.TOAST_SECONDS
MILLISECONDS: Final = 1000


class Toast(QFrame):
    """A transient confirmation with an undo, which waits while you read it.

    The timer is injectable in milliseconds so a test can watch the whole
    life of a toast without waiting eight seconds, and so that the pause can
    be checked as a fact about the timer rather than as a race.
    """

    undone = Signal()
    dismissed = Signal()

    def __init__(
        self,
        message: str,
        *,
        undo: Callable[[], None] | None = None,
        duration_ms: int = DEFAULT_SECONDS * MILLISECONDS,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        if duration_ms <= 0:
            raise ValueError("a toast that lasts no time cannot be undone")
        self.setProperty("role", "card")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(tokens.Space.M, tokens.Space.S, tokens.Space.S, tokens.Space.S)
        layout.setSpacing(tokens.Space.M)

        self._label = QLabel(message)
        self._label.setProperty("role", "body")
        layout.addWidget(self._label)

        self._undo_button: QPushButton | None = None
        if undo is not None:
            self._undo_button = QPushButton(tr("Undo"))
            self._undo_button.setProperty("variant", "quiet")
            self._undo_button.setAccessibleName(tr("undo: {}").format(message))
            self._undo_button.clicked.connect(self._fire_undo)
            layout.addWidget(self._undo_button)

        self._undo = undo
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(duration_ms)
        self._timer.timeout.connect(self.dismiss)

        self.setAccessibleName(message)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)

    # -- its life ----------------------------------------------------------

    def show_for(self) -> None:
        """Appear, and start counting."""
        self.show()
        self._timer.start()

    @property
    def is_counting(self) -> bool:
        return self._timer.isActive()

    def remaining_ms(self) -> int:
        """What is left of the toast's life, or its full span while paused."""
        return self._timer.remainingTime() if self._timer.isActive() else self._paused_at

    def dismiss(self) -> None:
        self._timer.stop()
        self.hide()
        self.dismissed.emit()

    def _fire_undo(self) -> None:
        """The callback runs before the toast goes, so a slow undo still has
        a toast on screen while it works."""
        if self._undo is not None:
            self._undo()
        self.undone.emit()
        self.dismiss()

    @property
    def has_undo(self) -> bool:
        return self._undo_button is not None

    # -- pausing -----------------------------------------------------------

    _paused_at: int = 0

    def pause(self) -> None:
        """Stop the clock. A toast that expires under the pointer reaching
        for its undo button has turned an undo back into a confirm."""
        if self._timer.isActive():
            self._paused_at = self._timer.remainingTime()
            self._timer.stop()

    def resume(self) -> None:
        if self._paused_at > 0 and not self.isHidden():
            self._timer.start(self._paused_at)
            self._paused_at = 0

    def enterEvent(self, event: QEnterEvent) -> None:
        self.pause()
        super().enterEvent(event)

    def leaveEvent(self, event: QEvent) -> None:
        self.resume()
        super().leaveEvent(event)


class EmptyState(QWidget):
    """What a screen says when it has nothing to show yet.

    An icon, one sentence that explains what belongs here, and the button
    that puts something there. The button is the part that matters: a blank
    screen that explains itself is still a dead end.
    """

    triggered = Signal()

    def __init__(
        self,
        glyph: str,
        sentence: str,
        *,
        action: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        if not sentence.strip():
            raise ValueError("an empty state with no sentence is a blank screen")

        layout = QVBoxLayout(self)
        # L rather than XXL. Forty-eight pixels a side is ninety-six of
        # the box's height, and the cards these sit in are about a
        # hundred and seventy pixels tall - so the margin took more
        # than half the room and the sentence was cut to fit what was
        # left. The stretches below give the same airy look wherever
        # there is space for it, and give it up when there is not,
        # which a fixed margin cannot do.
        layout.setContentsMargins(tokens.Space.L, tokens.Space.L, tokens.Space.L, tokens.Space.L)
        layout.setSpacing(tokens.Space.M)
        # Centred with stretches rather than `layout.setAlignment`.
        #
        # An aligned layout gives every item its `sizeHint` instead of
        # the width available, and a word-wrapped `QLabel` reports a
        # hint measured at a width of Qt's choosing, not the one it
        # will be drawn at. So the sentence wrapped onto two lines
        # inside a box tall enough for about one and a half, and the
        # second line was sliced in half - on the overview, the
        # calendar, the budget and every other empty state at once.
        # Stretches above and below centre the column just as well and
        # leave each item the full width, which is the width the wrap
        # is then calculated from.
        layout.addStretch(1)

        self._glyph = QLabel(glyph)
        self._glyph.setProperty("role", "display")
        self._glyph.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self._glyph)

        self._sentence = QLabel(sentence)
        self._sentence.setProperty("role", "body")
        self._sentence.setWordWrap(True)
        self._sentence.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self._sentence)

        self._button: QPushButton | None = None
        if action is not None:
            self._button = QPushButton(action)
            self._button.setProperty("variant", "primary")
            self._button.clicked.connect(self.triggered.emit)
            layout.addWidget(self._button, alignment=Qt.AlignmentFlag.AlignCenter)

        layout.addStretch(1)

        self.setAccessibleName(sentence)

    def sentence(self) -> str:
        return self._sentence.text()

    def set_sentence(self, sentence: str) -> None:
        """Say something else here.

        The accessible name goes with it. They were set together at
        construction and a setter that moved only one of them would
        leave a screen reader saying what the screen used to say.
        """
        if not sentence.strip():
            raise ValueError("an empty state with no sentence is a blank screen")
        self._sentence.setText(sentence)
        self.setAccessibleName(sentence)

    @property
    def button(self) -> QPushButton | None:
        return self._button


__all__ = ["DEFAULT_SECONDS", "MILLISECONDS", "EmptyState", "Toast"]
