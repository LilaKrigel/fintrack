"""The list of screens down the side, and what it becomes when there is no room.

Collapsed, it is nine icons. That is a worse sidebar than nine words, and it
is offered anyway because the alternative at 1100 px is a content area too
narrow for a transactions table. What stops the collapsed state being
unusable is that every button keeps its name as a tooltip *and* as its
accessible name: the icon is a reminder for someone who already knows the
list, never the only way to read it.

The icons are drawn, not typed. They were single Unicode characters until a
screenshot of the running application showed what that actually produces on
Windows: seven faint outlines from Segoe UI and two full-colour emoji
substituted from another family. `ui/theme/icons.py` has the drawings and
the argument; what matters here is that an icon is a `QIcon` with a colour
for each state, so it has to be rebuilt when the palette moves, which is
what `changeEvent` below is watching for.

The sidebar does not decide where you are. It asks the navigator to move and
then follows it, which is why clicking the screen you are already on does
nothing and why a shortcut key leaves the sidebar correctly marked without
the sidebar knowing a key was pressed.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QSize, Qt, QTimer
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QButtonGroup, QPushButton, QVBoxLayout, QWidget

from fintrack.ui.i18n import tr
from fintrack.ui.shell.navigation import Navigator, Screen
from fintrack.ui.theme import icons, tokens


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
            button.setIconSize(QSize(icons.ICON_SIZE, icons.ICON_SIZE))
            button.setToolTip(f"{tr(screen.value)}  ({screen.shortcut})")
            # Translated like the label above it. Leaving this English
            # while the visible text is Hebrew would have a screen reader
            # announce a name that is nowhere on the screen.
            button.setAccessibleName(tr(screen.value))
            button.clicked.connect(lambda _=False, target=screen: navigator.go_to(target))
            layout.addWidget(button)
            self._group.addButton(button)
            self._buttons[screen] = button

        layout.addStretch(1)

        # A redraw that happens *after* the palette has finished
        # propagating, never during it. See `changeEvent`.
        self._redraw = QTimer(self)
        self._redraw.setSingleShot(True)
        self._redraw.setInterval(0)
        self._redraw.timeout.connect(self._draw_icons)

        navigator.changed.connect(self._follow)
        self._publish_direction()
        self._draw_icons()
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
            button.setText("" if self._collapsed else tr(screen.value))
            button.setToolTip(f"{tr(screen.value)}  ({screen.shortcut})")

    def _draw_icons(self) -> None:
        """Repaint the nine icons in the colours the palette now holds.

        The palette rather than the theme object, because the sidebar is
        built with a navigator and nothing else, and `ThemeManager` puts
        every colour it owns onto the application palette as well as into
        the stylesheet. Reading `WindowText` and `Highlight` here means the
        sidebar follows a theme switch without being told one happened.
        """
        colours = self.palette()
        ink = colours.color(QPalette.ColorRole.WindowText).name()
        accent = colours.color(QPalette.ColorRole.Highlight).name()
        ratio = self.devicePixelRatioF()
        for screen, button in self._buttons.items():
            button.setIcon(icons.screen_icon(screen.value, ink=ink, accent=accent, ratio=ratio))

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
        elif event.type() is QEvent.Type.PaletteChange:
            # Queued, not called. `QApplication.setPalette` walks every
            # live widget delivering this event, and `_draw_icons` sets an
            # icon on nine buttons - so handling it in place rewrites the
            # widget tree while Qt is still iterating it. That is not a
            # slow path or a flicker: it corrupted the heap. Four UI test
            # modules in one process died with 0xC0000374 inside the very
            # next line of `ThemeManager.apply`, and the same accumulation
            # made every later allocation crawl.
            #
            # A single-shot timer owned by this widget puts the redraw on
            # the next turn of the event loop, when the walk is over. It
            # also coalesces: a theme switch sets the palette and the
            # stylesheet, and one redraw answers both.
            self._redraw.start()
        super().changeEvent(event)

    def _follow(self, screen: Screen) -> None:
        self._buttons[screen].setChecked(True)


__all__ = ["Sidebar"]
