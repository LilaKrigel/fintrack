"""Entry point for the FinTrack Local desktop application.

Builds the application, applies the theme, and opens the window. Putting an
unlock screen in front of it is work package S42; until then the window opens
straight onto the shell and the status bar says the database is locked,
which is true.
"""

from __future__ import annotations

import sys

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from fintrack import __version__
from fintrack.ui.shell.main_window import MainWindow, SettingsGeometry
from fintrack.ui.theme import ThemeManager

ORGANISATION = "FinTrack"
APPLICATION = "FinTrack Local"


def build(app: QApplication) -> MainWindow:
    """Theme the application and construct its window.

    Separate from `main` so a test can have a real window without a test
    also taking over the process, and so that the one place settings are
    named is visible rather than buried in a call chain.
    """
    app.setApplicationName(APPLICATION)
    app.setApplicationVersion(__version__)
    app.setOrganizationName(ORGANISATION)
    ThemeManager(app)
    return MainWindow(geometry=SettingsGeometry(QSettings(ORGANISATION, APPLICATION)))


def main() -> int:
    """Start the application. Returns the process exit code."""
    app = QApplication(sys.argv)
    window = build(app)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
