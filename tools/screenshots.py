"""Render the screens to PNG files for docs/USER_GUIDE.md (S56).

Run from anywhere:  python tools/screenshots.py


Qt can paint a widget into a pixmap without a compositor, so the
offscreen platform produces real screenshots of real screens - the
same widgets the application shows, with the same stylesheet, drawn
by the same code. Not mock-ups.
"""

from __future__ import annotations

import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path
from typing import ClassVar

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

OUT = ROOT / "docs" / "images"
SIZE = (1100, 700)


def main() -> int:
    from PySide6.QtWidgets import QApplication, QWidget

    app = QApplication(sys.argv)

    from fintrack.core.alerts import Alert, Kind, Severity
    from fintrack.core.models import Account, AccountKind, Category, CategoryKind
    from fintrack.core.money import Money
    from fintrack.services.alert_service import AlertService
    from fintrack.services.report_service import ReportService
    from fintrack.services.session import Session
    from fintrack.storage.crypto import KdfParams
    from fintrack.storage.db import Database
    from fintrack.storage.repositories import Repositories
    from fintrack.ui.theme import ThemeManager
    from fintrack.ui.theme.tokens import Mode
    from fintrack.ui.views.accounts import AccountsView
    from fintrack.ui.views.alerts import AlertsView
    from fintrack.ui.views.reports import ReportsView
    from fintrack.ui.views.settings import MemorySettings, Settings, SettingsView
    from fintrack.ui.views.transactions import TransactionsView
    from fintrack.ui.wizards.onboarding import OnboardingWizard

    theme = ThemeManager(app, Mode.LIGHT)
    OUT.mkdir(parents=True, exist_ok=True)

    folder = Path(tempfile.mkdtemp())
    database, _ = Database.create(
        folder / "Guide.fintrack",
        "a passphrase long enough",
        params=KdfParams(time_cost=1, memory_cost=8, parallelism=1),
    )
    repos = Repositories(database)

    current = repos.accounts.add(
        Account(
            name="Leumi current",
            kind=AccountKind.CHECKING,
            opening_date=date(2025, 1, 1),
            opening_balance=Money.parse("18400"),
        )
    )
    repos.accounts.add(
        Account(
            name="Isracard",
            kind=AccountKind.CARD,
            opening_date=date(2025, 1, 1),
            charge_day=10,
        )
    )
    repos.accounts.add(
        Account(
            name="Savings",
            kind=AccountKind.SAVINGS,
            opening_date=date(2025, 1, 1),
            opening_balance=Money.parse("62000"),
        )
    )
    groceries = repos.categories.add(Category(name="Groceries", kind=CategoryKind.EXPENSE))
    transport = repos.categories.add(Category(name="Transport", kind=CategoryKind.EXPENSE))
    eating = repos.categories.add(Category(name="Eating out", kind=CategoryKind.EXPENSE))

    merchants = (
        ("Shufersal Deal", groceries, "-284.70"),
        ("Rami Levy", groceries, "-412.30"),
        ("Paz petrol", transport, "-230.00"),
        ("Cafe Greg", eating, "-64.00"),
        ("Super-Pharm", groceries, "-118.90"),
        ("Rav-Kav top-up", transport, "-150.00"),
    )
    from fintrack.core.models import Transaction

    assert current.id is not None
    start = date(2026, 3, 1)
    for index in range(60):
        name, category, amount = merchants[index % len(merchants)]
        when = start + timedelta(days=index % 28)
        repos.transactions.add(
            Transaction(
                account_id=current.id,
                purchase_date=when,
                charge_date=when,
                amount=Money.parse(amount),
                merchant_raw=name,
                category_id=category.id,
                identity_hash=f"g{index:04d}".ljust(16, "0"),
            )
        )

    today = date(2026, 3, 15)

    def alert(severity: Severity, kind: Kind, title: str, why: str, amount: str) -> Alert:
        return Alert(
            kind=kind,
            severity=severity,
            cause=title.lower().replace(" ", "-"),
            title=title,
            explanation=why,
            action="Review",
            amount=Money.parse(amount),
        )

    class Source:
        alerts: ClassVar[list[Alert]] = [
            alert(
                Severity.CRITICAL,
                Kind.PROJECTED_NEGATIVE,
                "Leumi current goes negative on 28 March",
                "The mortgage leaves on the 27th and payday is the 1st.",
                "-1240",
            ),
            alert(
                Severity.SERIOUS,
                Kind.PRICE_RISE,
                "Netflix went up",
                "It was 54.90 a month until February and is 64.90 now.",
                "-10",
            ),
            alert(
                Severity.WARNING,
                Kind.BUDGET_WARNING,
                "Groceries at 94% with 11 days left",
                "You have spent 1,692 of a 1,800 budget.",
                "-108",
            ),
        ]

    class Service(AlertService):
        def current(self, source: object, *, today: date) -> object:
            return self.filter(source.alerts, today=today)  # type: ignore[attr-defined]

    shots: list[tuple[str, QWidget]] = [
        ("accounts", AccountsView(repos, today=today)),
        ("alerts", AlertsView(Service(), Source(), today=today)),
        ("transactions", TransactionsView(repos, today=today)),
        ("reports", ReportsView(ReportService(repos), today=today)),
        ("settings", SettingsView(Settings(MemorySettings()))),
        ("onboarding", OnboardingWizard(Session(), today=today)),
    ]

    for name, widget in shots:
        for mode, suffix in ((Mode.LIGHT, ""), (Mode.DARK, "-dark")):
            theme.apply(mode)
            widget.setStyleSheet("")  # inherit the application sheet
            widget.resize(*SIZE)
            widget.ensurePolished()
            app.processEvents()
            pixmap = widget.grab()
            path = OUT / f"{name}{suffix}.png"
            if not pixmap.save(str(path), "PNG"):
                print(f"FAILED to save {path}")
                return 1
            print(f"{path.relative_to(ROOT)}  {pixmap.width()}x{pixmap.height()}")

    # And the same screens in Hebrew, right to left. S53 built this and
    # its Done note says the screenshot review was never done; these are
    # that review's raw material.
    from fintrack.ui.i18n import Language
    from fintrack.ui.i18n import apply as apply_language

    apply_language(app, Language.HEBREW)
    theme.apply(Mode.LIGHT)
    hebrew: list[tuple[str, QWidget]] = [
        ("accounts", AccountsView(repos, today=today)),
        ("alerts", AlertsView(Service(), Source(), today=today)),
        ("reports", ReportsView(ReportService(repos), today=today)),
        ("settings", SettingsView(Settings(MemorySettings()))),
    ]
    for name, widget in hebrew:
        widget.setLayoutDirection(app.layoutDirection())
        widget.resize(*SIZE)
        widget.ensurePolished()
        app.processEvents()
        path = OUT / f"{name}-hebrew.png"
        if not widget.grab().save(str(path), "PNG"):
            print(f"FAILED to save {path}")
            return 1
        print(f"{path.relative_to(ROOT)}")

    apply_language(app, Language.ENGLISH)
    theme.apply(Mode.LIGHT)
    database.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
