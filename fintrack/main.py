"""Entry point for the FinTrack Local desktop application.

Builds the application, applies the theme, and opens the window. Putting an
unlock screen in front of it is work package S42; until then the window opens
straight onto the shell and the status bar says the database is locked,
which is true.
"""

from __future__ import annotations

import contextlib
import sys
from pathlib import Path

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from fintrack import __version__
from fintrack.ui.shell.application import ApplicationWindow, build_window
from fintrack.ui.shell.preferences import QtSettings
from fintrack.ui.theme import ThemeManager
from fintrack.ui.theme.tokens import Mode
from fintrack.ui.views.settings import FONT_SCALE, THEME, Settings

ORGANISATION = "FinTrack"
APPLICATION = "FinTrack Local"


def build(app: QApplication) -> ApplicationWindow:
    """Theme the application and construct its window.

    Separate from `main` so a test can have a real window without a test
    also taking over the process, and so that the one place settings are
    named is visible rather than buried in a call chain.

    The theme is applied before the window exists, because the window
    starts locked and the unlock card is the first thing drawn: reading
    the preference after the window was up would show a dark-mode user a
    white card every morning and then correct itself.
    """
    app.setApplicationName(APPLICATION)
    app.setApplicationVersion(__version__)
    app.setOrganizationName(ORGANISATION)

    settings = Settings(QtSettings(QSettings(ORGANISATION, APPLICATION)))
    theme = ThemeManager(
        app,
        Mode(settings.get(THEME)),
        scale=float(settings.get(FONT_SCALE)),
    )

    window = build_window(organisation=ORGANISATION, application=APPLICATION, theme=theme)
    # The idle timer has to hear events on the application rather than on
    # the window: a click inside a modal dialog - the import wizard, a
    # file picker - is somebody using the program, and none of those
    # events reach the window.
    window.auto_lock.watch(app)
    window.watch_the_computer(app)
    return window


def self_check() -> int:
    """Prove this build can do the one thing a build usually cannot.

    A PyInstaller build that exits zero has collected some files. It
    has not shown that the SQLCipher DLL came with them, and that is
    the failure this application's packaging actually has: the window
    opens, the unlock screen draws, and the first attempt to make a
    database fails. Nothing in the import graph mentions that DLL, so
    nothing but running it finds out.

    So this creates a real encrypted database in a temporary folder,
    writes a row, closes it, reopens it with the same passphrase and
    reads the row back - then deletes the lot. Run by
    `packaging/build.ps1` immediately after the build, and runnable by
    hand on a machine that has never seen Python:

        "FinTrack Local.exe" --self-check

    **The report is written to a file, not only printed.** The shipped
    executable is windowed - built on PyInstaller's `runw` bootloader
    so that double-clicking it does not flash a console - and a
    windowed process on Windows has no stdout to print to and does not
    hand its exit code back to the shell that started it. The first
    version of this printed its results and returned a code, and
    `build.ps1` dutifully checked both: it received an empty string
    and no exit code, and reported success for a check that had told
    it nothing. A file is the one channel that survives.

    Deliberately not a test fixture. A test proves the source works on
    a developer's machine; this proves the *binary* works on the
    machine holding it, which is a different claim and the one S56's
    acceptance criterion is about.
    """
    import shutil
    import tempfile
    from datetime import date

    from fintrack.core.models import Account, AccountKind, Transaction
    from fintrack.core.money import Money
    from fintrack.storage.crypto import KdfParams
    from fintrack.storage.db import Database, sqlcipher_version
    from fintrack.storage.repositories import Repositories

    lines: list[str] = []

    def say(message: str) -> None:
        lines.append(message)
        print(message)

    folder = Path(tempfile.mkdtemp(prefix="fintrack-self-check-"))
    report = Path(tempfile.gettempdir()) / "fintrack-self-check.txt"
    passphrase = "a self check passphrase"
    # Turned down on purpose: this is checking that the cipher works,
    # not how long the real key derivation takes. A full-cost check
    # would add a second to every build for no extra confidence.
    cheap = KdfParams(time_cost=1, memory_cost=8, parallelism=1)

    try:
        say(f"FinTrack Local {__version__}")
        say(f"SQLCipher: {sqlcipher_version()}")

        database, recovery = Database.create(folder / "Check.fintrack", passphrase, params=cheap)
        repos = Repositories(database)
        account = repos.accounts.add(
            Account(name="Check", kind=AccountKind.CHECKING, opening_date=date(2026, 1, 1))
        )
        assert account.id is not None
        repos.transactions.add(
            Transaction(
                account_id=account.id,
                purchase_date=date(2026, 1, 2),
                charge_date=date(2026, 1, 2),
                amount=Money.parse("-123.45"),
                merchant_raw="Self check",
                identity_hash="selfcheck".ljust(16, "0"),
            )
        )
        database.close()
        say("created and wrote a row")

        reopened = Database.open(folder / "Check.fintrack", passphrase)
        try:
            rows = Repositories(reopened).transactions.page(None)
            if [row.amount for row in rows] != [Money.parse("-123.45")]:
                say("FAILED: the row did not come back")
                return 1
        finally:
            reopened.close()
        say("closed, reopened and read it back")
        say(f"recovery key issued: {'yes' if recovery else 'no'}")
    except Exception as error:
        say(f"FAILED: {type(error).__name__}: {error}")
        _write_report(report, lines, passed=False)
        return 1
    finally:
        shutil.rmtree(folder, ignore_errors=True)

    say("self-check passed")
    _write_report(report, lines, passed=True)
    return 0


def _write_report(path: Path, lines: list[str], *, passed: bool) -> None:
    """The one channel a windowed process has back to whoever ran it."""
    lines.append("RESULT: PASS" if passed else "RESULT: FAIL")
    # A failure here is not worth reporting through: whoever wanted the
    # report is reading the file that could not be written.
    with contextlib.suppress(OSError):
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    """Start the application. Returns the process exit code."""
    arguments = sys.argv if argv is None else argv
    if "--self-check" in arguments:
        return self_check()

    app = QApplication(arguments)
    window = build(app)
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
