"""Finding the movements between your own accounts, and writing them down.

**The missing caller.** `core/transfers.py` (S29) has been able to find a
pair since it was written, and nothing ever ran it. The effect was the one
its own module docstring warns about: ₪5,000 moved from the current account
to the savings account read as ₪5,000 of spending *and* ₪5,000 of income,
and both numbers were wrong on every screen that adds either up.

**Only the confident pairs are written.** `match` sorts its answers into
three piles and this writes one of them. The other two are returned, not
written and not thrown away: a pair the matcher is unsure about is a
question for a person, and welding two unrelated rows together quietly
removes a real expense from every report with nothing on screen to notice.
Until there is a screen to ask on, "two more that need a look" is said in
the toast and the rows stay exactly as they were.

**It is safe to run again.** A row that already carries a `transfer_id` is
not offered to the matcher, so a second pass over the same ledger finds the
same pairs already linked and writes nothing.

**It runs after an import, not during one.** A transfer's two legs very
often arrive in two different files - the debit in the bank statement, the
credit in the savings export - so matching inside one file's commit would
find almost nothing. Matching the ledger afterwards finds the pair whenever
the second half shows up.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Final

from fintrack.core.dates import Period
from fintrack.core.transfers import Candidate, match
from fintrack.storage.repositories import Repositories, TransactionFilter

LOOKBACK_DAYS: Final = 400
"""How far back a pass reads.

Long enough to catch the year a person has just imported, short enough that
the pass over a decade of history is not quadratic in the whole decade. The
matcher only ever pairs rows within `WINDOW_DAYS` of each other, so a longer
window buys nothing but time."""

PAGE: Final = 5000


@dataclass(frozen=True, slots=True)
class LinkResult:
    """What one pass did, and what it left for a person."""

    linked_ids: tuple[int, ...] = ()
    """The transfers this pass created, so the caller can offer to undo them.

    Ids rather than a count, because "reversible in one click" has to mean
    the pairs *this* pass made and not every pair in the ledger."""

    needs_a_person: tuple[Candidate, ...] = ()

    @property
    def linked(self) -> int:
        return len(self.linked_ids)

    @property
    def changed_anything(self) -> bool:
        return bool(self.linked_ids)

    def summary(self) -> str:
        if not self.linked and not self.needs_a_person:
            return "No transfers found"
        parts = [f"{self.linked} transfers linked"]
        if self.needs_a_person:
            parts.append(f"{len(self.needs_a_person)} need a look")
        return ", ".join(parts)


def link_transfers(
    repos: Repositories,
    *,
    today: date | None = None,
    lookback_days: int = LOOKBACK_DAYS,
) -> LinkResult:
    """Pair up what can be paired, and write only the confident pairs.

    Returns the ones it would not write, so a caller can say how many a
    person still has to decide about.
    """
    when = today if today is not None else date.today()
    accounts = repos.accounts.list_all(include_closed=True)
    if len(accounts) < 2:
        # One account has nothing to transfer to. Saying so here rather than
        # letting the matcher work it out keeps a single-account ledger -
        # which is most of them - from paying for this at all.
        return LinkResult()

    window = Period(when - timedelta(days=lookback_days), when, "custom")
    rows = repos.transactions.page(
        TransactionFilter(period=window, date_basis="purchase"),
        limit=PAGE,
    )
    unlinked = [row for row in rows if row.transfer_id is None and row.id is not None]
    if not unlinked:
        return LinkResult()

    found = match(unlinked, accounts)
    written: list[int] = []
    for candidate in found.confirmed:
        stored = repos.transfers.add(candidate.as_transfer(confirmed=False))
        if stored.id is not None:
            written.append(stored.id)
    return LinkResult(linked_ids=tuple(written), needs_a_person=found.needs_a_person)


def unlink(repos: Repositories, transfer_ids: Sequence[int]) -> int:
    """Take apart what one pass linked, leaving every row in the ledger.

    The undo behind the toast. A pairing is the one automatic decision here
    that a person cannot see on any screen - the rows simply stop being
    spending - so it is also the one that most needs taking back in a click.
    """
    undone = 0
    for transfer_id in transfer_ids:
        repos.transfers.unlink(transfer_id)
        undone += 1
    return undone


__all__ = ["LOOKBACK_DAYS", "LinkResult", "link_transfers", "unlink"]
