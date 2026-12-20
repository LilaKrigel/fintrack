"""The list of screens down the side, and what it becomes when there is no room.

Collapsed, it is nine glyphs. That is a worse sidebar than nine words, and it
is offered anyway because the alternative at 1100 px is a content area too
narrow for a transactions table. What stops the collapsed state being
unusable is that every button keeps its name as a tooltip *and* as its
accessible name: the glyph is a reminder for someone who already knows the
list, never the only way to read it.

The sidebar does not decide where you are. It asks the navigator to move and
then follows it, which is why clicking the screen you are already on does
nothing and why a shortcut key leaves the sidebar correctly marked without
the sidebar knowing a key was pressed.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QButtonGroup, QPushButton, QVBoxLayout, QWidget

from fintrack.ui.i18n import tr
from fintrack.ui.shell.navigation import Navigator, Screen
from fintrack.ui.theme import tokens


class Sidebar(QWidget):
    """Nine buttons, one of them marked, optionally down to icons."""

    def __init__(self, navigator: Navigator, *, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._navigator = navigator
        self._collapsed = False
        self.setObjectName("Sidebar")
        self.setAccessibleName(tr("screens"))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(tokens.Space.S, tokens.Space.M, tokens.Space.S, tokens.Space.M)
        layout.setSpacing(tokens.Space.XS)

        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._buttons: dict[Screen, QPushButton] = {}

        for screen in Screen:
            button = QPushButton()
            button.setCheckable(True)
            button.setProperty("variant", "quiet")
            button.setMinimumHeight(tokens.ROW_HEIGHT)
            button.setToolTip(f"{screen.value}  ({screen.shortcut})")
            button.setAccessibleName(screen.value)
            button.clicked.connect(lambda _=False, target=screen: navigator.go_to(target))
            layout.addWidget(button)
            self._group.addButton(button)
            self._buttons[screen] = button

        layout.addStretch(1)

        navigator.changed.connect(self._follow)
        self._publish_direction()
        self._write_labels()
        self._follow(navigator.current)

    # -- what it shows -----------------------------------------------------

    @property
    def is_collapsed(self) -> bool:
        return self._collapsed

    def set_collapsed(self, collapsed: bool) -> None:
        if collapsed == self._collapsed:
            return
        self._collapsed = collapsed
        self.setProperty("collapsed", "true" if collapsed else "false")
        width = tokens.SIDEBAR_COLLAPSED_WIDTH if collapsed else tokens.SIDEBAR_WIDTH
        self.setFixedWidth(width)
        self._write_labels()
        style = self.style()
        style.unpolish(self)
        style.polish(self)

    def button(self, screen: Screen) -> QPushButton:
        return self._buttons[screen]

    def labels(self) -> list[str]:
        return [button.text() for button in self._buttons.values()]

    def marked(self) -> Screen | None:
        """Which row is shown as current, read back off the buttons.

        Read from the widgets rather than from a field, so a test is asking
        what a user can see rather than what the object believes.
        """
        for screen, button in self._buttons.items():
            if button.isChecked():
                return screen
        return None

    # -- internals ---------------------------------------------------------

    def _write_labels(self) -> None:
        for screen, button in self._buttons.items():
            button.setText(screen.glyph if self._collapsed else f"{screen.glyph}  {screen.value}")
            button.setToolTip(f"{screen.value}  ({screen.shortcut})")

    def _publish_direction(self) -> None:
        """Tell the stylesheet which way this sidebar runs.

        Qt's `text-align` is literal: `left` stays left in Hebrew, which
        puts every navigation label on the wrong side of a mirrored window.
        There is a rule for each direction and this chooses between them.
        """
        rtl = self.layoutDirection() is Qt.LayoutDirection.RightToLeft
        self.setProperty("dir", "rtl" if rtl else "ltr")
        style = self.style()
        style.unpolish(self)
        style.polish(self)

    def changeEvent(self, event: QEvent) -> None:
        if event.type() is QEvent.Type.LayoutDirectionChange:
            self._publish_direction()
        super().changeEvent(event)

    def _follow(self, screen: Screen) -> None:
        self._buttons[screen].setChecked(True)


__all__ = ["Sidebar"]
