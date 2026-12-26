"""Putting the categoriser to work: seeding a ledger, then filing it.

**The missing caller.** `core/rules.py` (S20) and `core/categorize.py`
(S21) were both built, tested and left with the same note in the build
plan: nothing calls this yet. This is what calls them. It is in
`services/` rather than `core/` because it writes - it needs
repositories, an audit trail and a transaction - and `core` is the part
that does arithmetic and knows nothing about storage.

**Two jobs, deliberately separate.** `seed_starter_data` makes the
categories and rules exist; `categorise_unfiled` decides where existing
rows belong. They are apart because the first is about what the program
ships and the second about what the ledger holds, and either can be
worth doing when the other is not. Both are safe to run repeatedly -
seeding offers only what it has never offered before, and filing only
touches rows nobody has filed.

**Nothing here overwrites a decision somebody made.** `categorise_unfiled`
only looks at rows whose category is empty. A row the user filed by hand
is the ground truth the learning layer is built from, and a tidy-up pass
that quietly re-filed it would destroy the only signal in the system
that is known to be right.

**Everything it does is undoable.** It goes through
`TransactionService.categorise`, which writes the audit log and returns a
batch id, so an automatic pass is reversible in one step rather than row
by row. The source recorded is the layer that actually decided - rule,
merchant or learned - and never `USER`, so a later reader can always
tell what a person chose from what a program guessed.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, replace
from typing import Final

from fintrack.core.categorize import Categoriser, Memory
from fintrack.core.models import CategorySource
from fintrack.core.rules import Candidate, RuleEngine
from fintrack.core.starter import STARTER_RULES, build_rules, default_categories
from fintrack.services.transactions import TransactionService
from fintrack.storage.repositories import Repositories, TransactionFilter

LEARN_FROM: Final = 5_000
"""How many already-filed rows the merchant and similarity layers learn
from. The whole point of the local model is that it is small enough to
hold; a ledger with more filed rows than this has plenty of signal in
its most recent ones, and reading all of a hundred thousand to decide
one page of imports would make an import feel broken."""

FILE_AT_MOST: Final = 20_000
"""A ceiling on one pass, so that "categorise everything" on a very large
ledger cannot write an unbounded number of audit rows in one batch."""


@dataclass(frozen=True, slots=True)
class SeedResult:
    categories_added: int
    rules_added: int

    @property
    def did_anything(self) -> bool:
        return bool(self.categories_added or self.rules_added)


@dataclass(frozen=True, slots=True)
class FilingResult:
    """What a pass over the unfiled rows managed."""

    considered: int
    filed: int
    batch_ids: tuple[str, ...]

    @property
    def left_alone(self) -> int:
        """Rows the categoriser looked at and would not guess about.

        Not a failure. Below `MIN_CONFIDENCE` the categoriser abstains,
        and an uncategorised row is a job somebody can see where a wrong
        one is a wrong number nobody looks for.
        """
        return self.considered - self.filed


OFFERED_KEY: Final = "starter.offered"
"""Where the note of what has already been offered is kept.

One `setting` row holding every starter pattern and category name this
ledger has ever been shown, newline-separated. See `seed_starter_data`
for why a note is needed at all.
"""

MARK: Final = "\n"


def _offered(repos: Repositories) -> set[str]:
    return {line for line in repos.settings.get(OFFERED_KEY).split(MARK) if line}


def seed_starter_data(repos: Repositories) -> SeedResult:
    """Give a ledger everything the shipped starter set has to offer it.

    **Not "seed once", which is what it used to be, and what was
    wrong.** The first version refused if a single category existed.
    The second asked about rules instead - better, because a ledger
    with a hand-made category and no rules was the case that broke -
    but it still answered a yes-or-no question: has this ledger been
    seeded. A ledger seeded by an earlier version of the program
    answers yes, and so it kept the sixty-five rules it was given and
    never saw the hundred and sixty that came later. The user imported
    a real bank statement into exactly that database and watched the
    card debits, the securities purchases, the cash withdrawals and
    the tax refunds all come back `Uncategorised` - every one of them
    something the shipped set now knows, and none of it reaching the
    database it was written for.

    So the question is asked per pattern: is this one already here, and
    if not, has it ever been offered.

    **Why "ever been offered" has to be recorded.** Absent from the
    rule table means one of two things, and the rule table cannot tell
    them apart: a pattern this version has never shipped, or a pattern
    the user deleted. Putting back what somebody threw away is a worse
    failure than withholding something new - it is the program arguing
    with them - so a note of everything offered is kept in `setting`
    and consulted before anything is added. A ledger seeded before the
    note existed has no note, which reads as "nothing offered yet", and
    for that ledger is exactly right: it is owed the whole current set
    and has deleted nothing.

    **The order is re-stamped every time.** Priority is position and
    position decides which of two matching rules wins, but
    `build_rules` numbers from the length of the list, so a rule
    written into the database when the list held sixty-five entries
    and a rule written now are numbered on two different scales. Left
    alone, nearly every new rule would outrank nearly every old one
    whatever the list says, and `סופר פארם` would lose to `מרקט`. So
    the rules that are already there are moved to the position the
    current list gives them. Rules the user wrote are not in the
    shipped set, are not touched, and keep whatever priority they have.
    """
    offered = _offered(repos)

    existing_categories = repos.categories.list_all()
    ids = {c.name: c.id for c in existing_categories if c.id is not None}
    order = len(existing_categories)

    categories_added = 0
    for category in default_categories():
        if category.name in ids or category.name in offered:
            continue
        stored = repos.categories.add(replace(category, display_order=order))
        order += 1
        if stored.id is not None:
            ids[stored.name] = stored.id
            categories_added += 1

    by_pattern = {rule.pattern: rule for rule in repos.rules.list_all()}

    rules_added = 0
    for rule in build_rules(ids):
        already = by_pattern.get(rule.pattern)
        if already is None:
            if rule.pattern in offered:
                continue
            repos.rules.add(rule)
            rules_added += 1
        elif already.id is not None and already.priority != rule.priority:
            repos.rules.set_priority(already.id, rule.priority)

    repos.settings.set(
        OFFERED_KEY,
        MARK.join(
            sorted(
                offered
                | {c.name for c in default_categories()}
                | {r.pattern for r in STARTER_RULES}
            )
        ),
    )

    return SeedResult(categories_added, rules_added)


def categoriser_for(repos: Repositories) -> Categoriser:
    """A categoriser that knows this ledger's rules and its history.

    The memory is built from rows that already have a category, which is
    what makes the second and third layers work at all: "the last nine
    Shufersal rows were Groceries" is a fact about this database, not
    something that can be shipped with the program.
    """
    engine = RuleEngine(repos.rules.list_all(enabled_only=True))
    memory = Memory()
    filed = repos.transactions.page(TransactionFilter(only_uncategorised=False), limit=LEARN_FROM)
    for row in filed:
        if row.category_id is None:
            continue
        memory.learn(
            text=row.merchant_raw,
            category_id=row.category_id,
            merchant_key=row.merchant_raw,
        )
    return Categoriser(engine, memory)


def categorise_unfiled(repos: Repositories, *, limit: int = FILE_AT_MOST) -> FilingResult:
    """File every row that has no category and can be placed.

    Rows are grouped by the category decided for them and written one
    batch per category, rather than one write per row: a thousand rows
    going to four categories is four audit batches, which is four things
    to undo instead of a thousand.
    """
    service = TransactionService(repos)
    categoriser = categoriser_for(repos)

    unfiled = repos.transactions.page(TransactionFilter(only_uncategorised=True), limit=limit)

    # Keyed by (category, source, confidence) because `categorise`
    # records all three, and rows decided by different layers are not
    # the same decision even when they land in the same category.
    decided: dict[tuple[int, CategorySource, int], list[int]] = defaultdict(list)
    for row in unfiled:
        if row.id is None:
            continue
        verdict = categoriser.categorise(Candidate.from_transaction(row))
        source = verdict.source
        if verdict.category_id is None or source is None:
            continue
        decided[(verdict.category_id, source, verdict.confidence)].append(row.id)

    filed = 0
    batches: list[str] = []
    for (category_id, source, confidence), ids in decided.items():
        result = service.categorise(ids, category_id, source=source, confidence=confidence)
        filed += result.changed
        batches.append(result.batch_id)

    return FilingResult(considered=len(unfiled), filed=filed, batch_ids=tuple(batches))


__all__ = [
    "FILE_AT_MOST",
    "LEARN_FROM",
    "FilingResult",
    "SeedResult",
    "categorise_unfiled",
    "categoriser_for",
    "seed_starter_data",
]
