"""The user's own rules, tried before anything automatic decides anything.

A rule says "when the merchant text contains SHUFERSAL, the category is
Groceries". Rules are ordered, the first one that matches wins, and the
rule that won is part of the answer - docs/DESIGN.md section 1: "every
automatic decision is visible, explained and reversible", and a
categorisation nobody can trace is none of the three.

**A broken rule does not break the engine.** A regex is a small program
somebody typed into a text box, and `(` is a thing people type. Patterns
are compiled once, when the engine is built; the ones that will not
compile are collected into `broken` and skipped. They are *reported*, not
swallowed: a rule that silently stopped matching would be worse than one
that never matched, because the user would go on believing in it.

**A pathological pattern can still be slow**, and that is a limit rather
than a solved problem. `(a+)+b` against a long subject backtracks for
ever, and the standard library has no timeout. What is here is a bound on
the subject rather than on the pattern: merchant text is short, so it is
truncated before it is matched, which takes the exponent off the worst
case. A real timeout needs a third-party regex engine, and nothing here
reaches outside the standard library.

**Amounts are compared signed, like everywhere else in this program.**
`TransactionFilter` compares signed agorot and so does this, so a rule for
"spending between 100 and 200" is written `amount_min=-200,
amount_max=-100`. It reads oddly and the alternative is worse: two
conventions for the same word, one of them wrong on whichever screen you
are not looking at.

**A date window is not stored yet.** `Rule` has no date columns and the
`rule` table has none, and both belong to other packages. The engine
supports a window through `RuleSpec`, so the matching is built and tested;
making one survive a restart needs two columns, and that is recorded as an
open gap rather than smuggled in here.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Final

from fintrack.core.models import Rule, RuleField, RuleMatch, Transaction
from fintrack.core.money import Money

SUBJECT_CAP: Final = 500
"""How much text a pattern is allowed to see. A merchant line is tens of
characters; the cap is what keeps a backtracking pattern from having a
long subject to backtrack over."""


class RuleError(ValueError):
    """A rule that cannot be used as given."""


# ---------------------------------------------------------------------------
# What a rule is asked about
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Candidate:
    """The row a rule is being tried against.

    Deliberately not a `Transaction`: rules run during import, before a
    transaction exists, and the engine should not need one to be invented.
    `from_transaction` is there for the other caller.
    """

    merchant: str = ""
    """The tidied merchant name, where one is known."""

    raw: str = ""
    """What the statement actually said."""

    note: str = ""
    amount: Money = field(default_factory=Money.zero)
    account_id: int | None = None
    on: date | None = None
    """The purchase date. A rule's window is about when the money was
    spent, not when the card company got round to charging for it."""

    @classmethod
    def from_transaction(cls, transaction: Transaction, *, merchant: str = "") -> Candidate:
        return cls(
            merchant=merchant or transaction.merchant_raw,
            raw=transaction.merchant_raw,
            note=transaction.note or "",
            amount=transaction.amount,
            account_id=transaction.account_id,
            on=transaction.purchase_date,
        )

    def text_for(self, which: RuleField) -> str:
        if which is RuleField.MERCHANT:
            return self.merchant or self.raw
        if which is RuleField.NOTE:
            return self.note
        return self.raw


@dataclass(frozen=True, slots=True)
class Window:
    """The dates a rule applies on, both ends included."""

    start: date | None = None
    end: date | None = None

    def __post_init__(self) -> None:
        if self.start and self.end and self.end < self.start:
            raise RuleError(f"a window cannot end ({self.end}) before it starts ({self.start})")

    @property
    def is_open(self) -> bool:
        return self.start is None and self.end is None

    def covers(self, when: date | None) -> bool:
        """An undated candidate is covered only by an open window.

        Guessing either way would be worse: a rule with a window exists
        precisely because the date matters.
        """
        if self.is_open:
            return True
        if when is None:
            return False
        return (self.start is None or when >= self.start) and (self.end is None or when <= self.end)


@dataclass(frozen=True, slots=True)
class RuleSpec:
    """A rule, plus the window the stored rule cannot yet carry."""

    rule: Rule
    window: Window = Window()

    @classmethod
    def of(cls, rule: Rule | RuleSpec) -> RuleSpec:
        return rule if isinstance(rule, RuleSpec) else cls(rule)


# ---------------------------------------------------------------------------
# What the engine answers
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Decision:
    """Which rule fired and what it said."""

    rule: Rule
    why: str

    @property
    def rule_id(self) -> int | None:
        return self.rule.id

    @property
    def category_id(self) -> int | None:
        return self.rule.set_category_id

    @property
    def merchant_id(self) -> int | None:
        return self.rule.set_merchant_id

    @property
    def tag_id(self) -> int | None:
        return self.rule.set_tag_id


@dataclass(frozen=True, slots=True)
class BrokenRule:
    """A rule that could not be compiled, and why."""

    rule: Rule
    reason: str

    @property
    def sentence(self) -> str:
        name = f"rule {self.rule.id}" if self.rule.id else "a rule"
        return f"{name} has a pattern that is not valid: {self.reason}"


def describe(rule: Rule) -> str:
    """`merchant contains "SHUFERSAL"` - the explainable half of a match."""
    return f'{rule.field} {rule.match} "{rule.pattern}"'


# ---------------------------------------------------------------------------
# Compiling
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Compiled:
    """One rule, ready to be tried as fast as it can be."""

    spec: RuleSpec
    needle: str
    pattern: re.Pattern[str] | None

    @property
    def rule(self) -> Rule:
        return self.spec.rule

    def matches(self, candidate: Candidate) -> bool:
        rule = self.rule
        # The cheap tests first: a rule is usually ruled out by its
        # account or its amount, and a regex is the expensive part.
        if rule.account_id is not None and candidate.account_id != rule.account_id:
            return False
        if rule.amount_min is not None and candidate.amount < rule.amount_min:
            return False
        if rule.amount_max is not None and candidate.amount > rule.amount_max:
            return False
        if not self.spec.window.covers(candidate.on):
            return False
        return self._text_matches(candidate.text_for(rule.field))

    def _text_matches(self, text: str) -> bool:
        subject = text[:SUBJECT_CAP]
        if self.pattern is not None:
            return self.pattern.search(subject) is not None
        folded = subject.casefold()
        if self.rule.match is RuleMatch.EQUALS:
            return folded == self.needle
        return self.needle in folded


def compile_rules(
    rules: Iterable[Rule | RuleSpec],
) -> tuple[tuple[_Compiled, ...], tuple[BrokenRule, ...]]:
    """Prepare every rule, keeping the ones that will not compile aside."""
    ready: list[_Compiled] = []
    broken: list[BrokenRule] = []
    for item in rules:
        spec = RuleSpec.of(item)
        rule = spec.rule
        if not rule.enabled:
            continue
        pattern: re.Pattern[str] | None = None
        if rule.match is RuleMatch.REGEX:
            try:
                pattern = re.compile(rule.pattern, re.IGNORECASE)
            except re.error as error:
                broken.append(BrokenRule(rule, str(error)))
                continue
        ready.append(_Compiled(spec, rule.pattern.casefold(), pattern))
    return tuple(ready), tuple(broken)


def in_order(rules: Iterable[Rule | RuleSpec]) -> list[RuleSpec]:
    """Highest priority first, then by id - the order the store returns.

    Sorting here as well as in SQL is not belt and braces: the engine is
    also handed rules a user is dragging around in an editor, and "first
    match wins" is meaningless unless something has said what first means.
    A rule with no id yet goes last among its priority, because it is the
    newest.
    """
    specs = [RuleSpec.of(item) for item in rules]
    return sorted(
        specs,
        key=lambda spec: (
            -spec.rule.priority,
            spec.rule.id if spec.rule.id is not None else 1 << 62,
        ),
    )


# ---------------------------------------------------------------------------
# The engine
# ---------------------------------------------------------------------------


class RuleEngine:
    """Ordered rules, compiled once, tried in order until one matches."""

    def __init__(self, rules: Iterable[Rule | RuleSpec], *, sort: bool = True) -> None:
        wanted = in_order(rules) if sort else [RuleSpec.of(item) for item in rules]
        self._compiled, self._broken = compile_rules(wanted)

    @property
    def broken(self) -> tuple[BrokenRule, ...]:
        """Rules whose pattern would not compile. Shown, never swallowed."""
        return self._broken

    @property
    def size(self) -> int:
        """How many rules will actually be tried."""
        return len(self._compiled)

    @property
    def rules(self) -> tuple[Rule, ...]:
        return tuple(item.rule for item in self._compiled)

    def first_match(self, candidate: Candidate) -> Decision | None:
        """The winning rule, or nothing. First match wins."""
        for item in self._compiled:
            if item.matches(candidate):
                return Decision(item.rule, describe(item.rule))
        return None

    def all_matches(self, candidate: Candidate) -> list[Decision]:
        """Every rule that would match, in order.

        Only the first one is applied. This is for the rule editor, which
        has to be able to say "rule 7 never fires: rule 2 is in front of
        it", and for a test to prove the order is being respected rather
        than coincidentally agreed with.
        """
        return [
            Decision(item.rule, describe(item.rule))
            for item in self._compiled
            if item.matches(candidate)
        ]

    def shadowed(self, candidates: Sequence[Candidate]) -> list[Rule]:
        """Rules that never win over these rows, though they do match.

        A rule-editor warning rather than an error: it may simply be
        waiting for the row that needs it.
        """
        winners = {id(decision.rule) for decision in self._decisions(candidates)}
        matched: dict[int, Rule] = {}
        for candidate in candidates:
            for decision in self.all_matches(candidate):
                matched[id(decision.rule)] = decision.rule
        return [rule for key, rule in matched.items() if key not in winners]

    def _decisions(self, candidates: Iterable[Candidate]) -> Iterator[Decision]:
        for candidate in candidates:
            decision = self.first_match(candidate)
            if decision is not None:
                yield decision

    def apply_to(self, candidates: Iterable[Candidate]) -> list[Decision | None]:
        """One answer per row, in the order they were given."""
        return [self.first_match(candidate) for candidate in candidates]


__all__ = [
    "SUBJECT_CAP",
    "BrokenRule",
    "Candidate",
    "Decision",
    "RuleEngine",
    "RuleError",
    "RuleSpec",
    "Window",
    "compile_rules",
    "describe",
    "in_order",
]
