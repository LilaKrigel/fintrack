"""The window: a sidebar, a screen, a detail pane that can go away, a status line.

Three things here are more than assembly.

**The breakpoints are a pure function of the width.** `layout_for` takes a
number and returns what the layout should be, and the window applies it. That
is not indirection for its own sake: "below 1300 the detail pane overlays"
is a rule that has to be the same at 1299 and 1301 and at every size a
restored window can arrive at, and checking it as arithmetic is the only way
to check all of them.

**The detail pane overlays rather than shrinking the content.** Below 1300 px
there is not room for 220 + content + 360, and the thing that must not be
squeezed is the content: a transactions table narrower than its columns is
useless, while a detail pane sitting on top of one is merely in the way, and
can be closed.

**Geometry is remembered outside the database.** The window exists before
anything is unlocked - the unlock screen is a screen - so its size cannot
live in an encrypted file that is not open yet. It goes through a small
interface instead, so that what it writes is visible, swappable, and absent
entirely in a test.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Final, Protocol

from PySide6.QtCore import QByteArray, QSettings, Qt
from PySide6.QtGui import QKeySequence, QResizeEvent, QShortcut
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from fintrack.ui.i18n import tr
from fintrack.ui.shell.navigation import Navigator, Screen
from fintrack.ui.shell.sidebar import Sidebar
from fintrack.ui.shell.status_bar import StatusBar
from fintrack.ui.theme import tokens
from fintrack.ui.widgets import EmptyState, Toast

GEOMETRY_KEY: Final = "window/geometry"
WINDOW_TITLE: Final = "FinTrack Local"


# ---------------------------------------------------------------------------
# What the layout should be at a given width
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Layout:
    """How the window arranges itself. A value, so it can be compared."""

    sidebar_collapsed: bool
    detail_overlays: bool


def layout_for(width: int) -> Layout:
    """The layout for a window this wide.

    **The thresholds in docs/DESIGN.md are inclusive here, and have to be.**
    The document says the sidebar collapses "below 1100" and also that the
    minimum window is 1100 wide, so a window can never be narrow enough to
    trigger it: the collapsed sidebar would be a state no user could reach by
    resizing. Read as "at or below", the collapsed sidebar is what the
    smallest allowed window looks like, which is plainly the intent.

    The detail pane's threshold is left exclusive, because 1300 is not a
    boundary of anything else and a window exactly that wide does have room.
    """
    return Layout(
        sidebar_collapsed=width <= tokens.SIDEBAR_COLLAPSE_BELOW,
        detail_overlays=width < tokens.DETAIL_OVERLAY_BELOW,
    )


# ---------------------------------------------------------------------------
# Remembering the window
# ---------------------------------------------------------------------------


class GeometryStore(Protocol):
    """Somewhere to keep the window's size and position between runs."""

    def read(self, key: str) -> bytes | None: ...

    def write(self, key: str, value: bytes) -> None: ...


class NoGeometry:
    """Remembers nothing. The default, so that constructing a window has no
    side effect anywhere on the machine unless somebody asked for one."""

    def read(self, key: str) -> bytes | None:
        return None

    def write(self, key: str, value: bytes) -> None:
        return None


class SettingsGeometry:
    """Window geometry in a `QSettings` file.

    Deliberately not in the encrypted database: the window opens before the
    database does. Deliberately only geometry, too - this file is outside
    everything the passphrase protects, so nothing about anybody's money is
    allowed anywhere near it.
    """

    def __init__(self, settings: QSettings) -> None:
        self._settings = settings

    def read(self, key: str) -> bytes | None:
        value = self._settings.value(key)
        if isinstance(value, QByteArray):
            return bytes(value.data())
        return value if isinstance(value, bytes) else None

    def write(self, key: str, value: bytes) -> None:
        self._settings.setValue(key, QByteArray(value))
        self._settings.sync()


# ---------------------------------------------------------------------------
# The window
# ---------------------------------------------------------------------------


class MainWindow(QMainWindow):
    """The shell. Everything in it is a placeholder until its own package."""

    def __init__(
        self,
        *,
        navigator: Navigator | None = None,
        geometry: GeometryStore | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.navigator = navigator or Navigator()
        self._store = geometry or NoGeometry()
        self._layout = Layout(sidebar_collapsed=False, detail_overlays=False)
        self._toasts: list[Toast] = []

        self.setWindowTitle(tr(WINDOW_TITLE))
        self.setMinimumSize(tokens.MIN_WINDOW_WIDTH, tokens.MIN_WINDOW_HEIGHT)

        central = QWidget()
        central.setObjectName("Shell")
        self._row = QHBoxLayout(central)
        self._row.setContentsMargins(0, 0, 0, 0)
        self._row.setSpacing(0)

        self.sidebar = Sidebar(self.navigator)
        self.sidebar.setFixedWidth(tokens.SIDEBAR_WIDTH)
        self._row.addWidget(self.sidebar)

        self._content = QWidget()
        content_column = QVBoxLayout(self._content)
        content_column.setContentsMargins(
            tokens.Space.L, tokens.Space.L, tokens.Space.L, tokens.Space.L
        )
        content_column.setSpacing(tokens.Space.M)

        self.title = QLabel()
        self.title.setProperty("role", "h1")
        content_column.addWidget(self.title)

        self.screens = QStackedWidget()
        self._pages: dict[Screen, QWidget] = {}
        for screen in Screen:
            page = EmptyState(screen.glyph, screen.placeholder)
            page.setAccessibleName(screen.value)
            self.screens.addWidget(page)
            self._pages[screen] = page
        content_column.addWidget(self.screens, stretch=1)
        self._row.addWidget(self._content, stretch=1)

        self.detail = QFrame()
        self.detail.setObjectName("DetailPane")
        self.detail.setFixedWidth(tokens.DETAIL_PANE_WIDTH)
        detail_column = QVBoxLayout(self.detail)
        detail_column.setContentsMargins(
            tokens.Space.M, tokens.Space.M, tokens.Space.M, tokens.Space.M
        )
        self._detail_title = QLabel()
        self._detail_title.setProperty("role", "h2")
        detail_column.addWidget(self._detail_title)
        detail_column.addStretch(1)
        self._row.addWidget(self.detail)
        self.detail.hide()

        self.setCentralWidget(central)
        self.status = StatusBar(self)
        self.setStatusBar(self.status)

        self._toast_host = QWidget(central)
        toast_column = QVBoxLayout(self._toast_host)
        toast_column.setContentsMargins(0, 0, 0, 0)
        toast_column.setSpacing(tokens.Space.S)
        self._toast_host.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
        self._toast_host.hide()

        self.navigator.changed.connect(self._show_screen)
        self._install_shortcuts()
        self._show_screen(self.navigator.current)
        self._restore_geometry()
        self._apply_layout(force=True)

    # -- screens -----------------------------------------------------------

    def page(self, screen: Screen) -> QWidget:
        return self._pages[screen]

    def current_screen(self) -> Screen:
        return self.navigator.current

    def _show_screen(self, screen: Screen) -> None:
        self.screens.setCurrentWidget(self._pages[screen])
        self.title.setText(screen.value)
        self.setWindowTitle(f"{screen.value} {chr(0x2014)} {tr(WINDOW_TITLE)}")
        self.close_detail()

    def _install_shortcuts(self) -> None:
        # The callable goes positionally rather than as `activated=`: the
        # keyword form works at runtime but is not in Qt's own overloads, so
        # it is a shortcut that typechecking cannot see.
        for screen in Screen:
            QShortcut(
                QKeySequence(screen.shortcut),
                self,
                lambda target=screen: self.navigator.go_to(target),
            )
        QShortcut(QKeySequence("Ctrl+B"), self, self.toggle_sidebar)
        QShortcut(QKeySequence("Esc"), self, self.close_detail)

    # -- the detail pane ---------------------------------------------------

    _detail_open: bool = False

    def open_detail(self, title: str) -> None:
        self._detail_title.setText(title)
        self._detail_open = True
        self.detail.show()
        self._place_overlay()

    def close_detail(self) -> None:
        self._detail_open = False
        self.detail.hide()

    @property
    def detail_is_open(self) -> bool:
        """Whether the pane is *wanted*, which is not whether it is visible.

        Moving between docked and floating reparents the widget, and
        reparenting hides it. Reading the open state off `isVisible()` meant
        that widening the window past 1300 closed the pane the user had
        opened - the layout change answered a question about intent with a
        fact about Qt.
        """
        return self._detail_open

    # -- the layout --------------------------------------------------------

    @property
    def layout_state(self) -> Layout:
        return self._layout

    def toggle_sidebar(self) -> None:
        """Collapse or expand the sidebar by hand.

        Expanding is refused when the window is too narrow for it, because a
        220 px sidebar at 1100 px leaves a content area that cannot hold a
        transactions table. The user can always make the window wider.
        """
        if self.sidebar.is_collapsed and layout_for(self.width()).sidebar_collapsed:
            return
        self._user_collapsed = not self.sidebar.is_collapsed
        self.sidebar.set_collapsed(self._user_collapsed)

    _user_collapsed: bool = False

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._apply_layout()

    def _apply_layout(self, *, force: bool = False) -> None:
        wanted = layout_for(self.width())
        if wanted == self._layout and not force:
            self._place_overlay()
            return
        self._layout = wanted

        self.sidebar.set_collapsed(wanted.sidebar_collapsed or self._user_collapsed)

        docked = self._row.indexOf(self.detail) != -1
        if wanted.detail_overlays and docked:
            self._row.removeWidget(self.detail)
            self.detail.setParent(self.centralWidget())
        elif not wanted.detail_overlays and not docked:
            self.detail.setParent(None)
            self._row.addWidget(self.detail)
        self.detail.setVisible(self.detail_is_open)
        self._place_overlay()

    def _place_overlay(self) -> None:
        """Put the floating detail pane and the toasts where they belong.

        Both are children of the central widget rather than items in a
        layout, so both have to be positioned by hand - and both have to be
        mirrored, because in Hebrew the detail pane is on the left.
        """
        central = self.centralWidget()
        if central is None:
            return
        rtl = self.layoutDirection() is Qt.LayoutDirection.RightToLeft

        if self._layout.detail_overlays and self.detail_is_open:
            width = min(tokens.DETAIL_PANE_WIDTH, central.width())
            x = 0 if rtl else central.width() - width
            self.detail.setGeometry(x, 0, width, central.height())
            self.detail.raise_()

        if self._toasts:
            hint = self._toast_host.sizeHint()
            self._toast_host.setGeometry(
                (central.width() - hint.width()) // 2,
                central.height() - hint.height() - tokens.Space.L,
                hint.width(),
                hint.height(),
            )
            self._toast_host.raise_()

    # -- toasts ------------------------------------------------------------

    def show_toast(self, message: str, *, undo: Callable[[], None] | None = None) -> Toast:
        """Say what just happened, and offer to undo it.

        Stacked rather than replaced: importing two files in quick
        succession should offer two undos, not lose the first one.
        """
        toast = Toast(message, undo=undo, parent=self._toast_host)
        layout = self._toast_host.layout()
        assert layout is not None
        layout.addWidget(toast)
        self._toasts.append(toast)
        toast.dismissed.connect(lambda: self._forget_toast(toast))

        self._toast_host.show()
        toast.show_for()
        self._place_overlay()
        return toast

    @property
    def toasts(self) -> tuple[Toast, ...]:
        return tuple(self._toasts)

    def _forget_toast(self, toast: Toast) -> None:
        if toast in self._toasts:
            self._toasts.remove(toast)
            toast.setParent(None)
            toast.deleteLater()
        if not self._toasts:
            self._toast_host.hide()

    # -- remembering -------------------------------------------------------

    def save_geometry(self) -> None:
        self._store.write(GEOMETRY_KEY, bytes(self.saveGeometry().data()))

    def _restore_geometry(self) -> None:
        """Put the window back where it was, within reason.

        `restoreGeometry` already refuses a position on a screen that is no
        longer attached. The minimum size is set before this runs, so a
        geometry saved by an older and smaller version is clamped up rather
        than restoring a window too narrow to use.
        """
        saved = self._store.read(GEOMETRY_KEY)
        if saved:
            self.restoreGeometry(QByteArray(saved))
        else:
            self.resize(tokens.MIN_WINDOW_WIDTH, tokens.MIN_WINDOW_HEIGHT)

    def closeEvent(self, event: object) -> None:
        self.save_geometry()
        super().closeEvent(event)  # type: ignore[arg-type]


__all__ = [
    "GEOMETRY_KEY",
    "WINDOW_TITLE",
    "GeometryStore",
    "Layout",
    "MainWindow",
    "NoGeometry",
    "SettingsGeometry",
    "layout_for",
]
