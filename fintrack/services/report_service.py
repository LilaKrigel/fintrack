"""Fetching what a report needs, and handing it to `core/reports.py`.

The arithmetic is in core and stays there. What is here is the part
that cannot be: deciding which rows to ask the database for, collecting
the names to show beside them, and - the one real decision - reading
the rows in pages so that a year's report does not try to be one list
in memory.

**Nothing here adds up anything.** Every figure comes back from
`core.reports.build`, so there is one answer in this program to what a
split contributes and what a transfer counts as. A service that
totalled anything itself would be a second answer waiting to disagree
with the first.

**Refunds are matched before the report is built, not after.** A credit
that undoes an earlier charge has to be attributed when the grouping
happens; netting afterwards would mean subtracting a figure from a line
without being able to say which rows it came from, and then
`Report.adds_up` would have to be allowed to fail.

**Pages, with a cap that refuses rather than truncates.** A report over
more rows than the cap raises. A report that quietly left out the last
eight thousand transactions would be wrong and would look fine, which
is the worst way for a number to be wrong.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import date
from typing import Final

from fintrack.core.dates import Period
from fintrack.core.models import CategoryKind, Transaction
from fintrack.core.refunds import Matching, find_refunds
from fintrack.core.reports import PURCHASE, Basis, GroupBy, Labels, Report
from fintrack.core.reports import build as build_report
from fintrack.storage.repositories import Repositories, TransactionFilter

PAGE: Final = 500
ROW_CAP: Final = 50_000
"""Above this a report refuses. A household ledger is tens of thousands
of rows over a decade, so this is a guard against a runaway query
rather than a limit anybody should meet."""


class ReportServiceError(RuntimeError):
    """A report that cannot be produced from this database."""


@dataclass(frozen=True, slots=True)
class Request:
    """What to report on. Everything optional has a stated default."""

    group_by: GroupBy = GroupBy.CATEGORY
    basis: Basis = PURCHASE
    period: Period | None = None
    account_ids: tuple[int, ...] | None = None
    category_ids: tuple[int, ...] | None = None
    net_refunds: bool = True
    include_transfers: bool = False

    def to_filter(self) -> TransactionFilter:
        """The database's view of the same question.

        `include_transfers` is passed through rather than filtered
        afterwards, so the rows that come back are the rows the report
        will use and a drill-down shows the same list.
        """
        return TransactionFilter(
            account_ids=self.account_ids,
            category_ids=self.category_ids,
            period=self.period,
            date_basis=self.basis,
            include_transfers=self.include_transfers,
        )


class ReportService:
    """Builds reports over one database."""

    def __init__(self, repos: Repositories, *, page: int = PAGE, cap: int = ROW_CAP) -> None:
        if page < 1:
            raise ReportServiceError("a page holds at least one row")
        self._repos = repos
        self._page = page
        self._cap = cap

    # -- fetching ---------------------------------------------------------

    def rows(self, filters: TransactionFilter) -> list[Transaction]:
        """Every row a filter finds, read in pages.

        The cap is a refusal rather than a truncation: a report that
        silently dropped the last eight thousand rows would be wrong
        and would look right.
        """
        return list(self._paged(filters))

    def _paged(self, filters: TransactionFilter) -> Iterator[Transaction]:
        offset = 0
        while True:
            found = self._repos.transactions.page(
                filters, limit=self._page, offset=offset, descending=False
            )
            yield from found
            if len(found) < self._page:
                return
            offset += self._page
            if offset >= self._cap:
                raise ReportServiceError(
                    f"more than {self._cap} transactions match. Narrow the period or the accounts"
                )

    def labels(self) -> Labels:
        """The names to show, fetched once for the whole report."""
        return Labels.from_accounts(
            self._repos.accounts.list_all(include_closed=True),
            categories={
                category.id: category.name
                for category in self._repos.categories.list_all()
                if category.id is not None
            },
            merchants={
                merchant.id: merchant.display_name
                for merchant in self._repos.merchants.list_all()
                if merchant.id is not None
            },
            profiles={
                profile.id: profile.name
                for profile in self._repos.profiles.list_all()
                if profile.id is not None
            },
        )

    def category_kinds(self) -> dict[int, CategoryKind]:
        """Which categories are income, so a salary is not read as a refund."""
        return {
            category.id: category.kind
            for category in self._repos.categories.list_all()
            if category.id is not None
        }

    # -- reporting --------------------------------------------------------

    def matching(self, rows: list[Transaction]) -> Matching:
        return find_refunds(rows, kinds=self.category_kinds())

    def report(self, request: Request) -> Report:
        """One report, with the rows behind every figure."""
        rows = self.rows(request.to_filter())
        return build_report(
            rows,
            request.group_by,
            labels=self.labels(),
            basis=request.basis,
            period=request.period,
            refunds=self.matching(rows) if request.net_refunds else None,
            include_transfers=request.include_transfers,
        )

    def both_bases(self, request: Request) -> tuple[Report, Report]:
        """The same question asked of purchase dates and of charge dates.

        Returned together because the interesting thing about them is
        the difference: a card bought in November and debited in
        December belongs to one month on one basis and another on the
        other, and a screen that offers the choice should be able to
        show what the choice costs.
        """
        return (
            self.report(replace(request, basis="purchase")),
            self.report(replace(request, basis="charge")),
        )

    def month(self, when: date, request: Request | None = None) -> Report:
        """A convenience for the commonest question there is."""
        asked = request if request is not None else Request()
        return self.report(replace(asked, period=Period.of_month(when.year, when.month)))


__all__ = [
    "PAGE",
    "ROW_CAP",
    "ReportService",
    "ReportServiceError",
    "Request",
]
