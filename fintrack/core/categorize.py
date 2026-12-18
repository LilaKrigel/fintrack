"""Three ways to guess a category, tried in order, each one owning up.

docs/DESIGN.md section 1: "every automatic decision is visible, explained
and reversible". So a verdict is never a bare category id - it carries the
layer that decided, a confidence, and a sentence somebody can read.

The three layers, in order:

1. **Rules** the user wrote (work package S20). They win, always, and at
   full confidence: a rule is not a guess, it is an instruction.
2. **The merchant's own history.** If the last nine Shufersal rows were
   Groceries, the tenth is Groceries. The confidence is how consistent
   that history actually is, so a merchant somebody has filed three
   different ways says so rather than pretending.
3. **A local similarity model** over the user's own corrections: nearest
   neighbour by character trigram, which is enough to get `SHUFRSAL DEAL`
   to the place `SHUFERSAL DEAL` went. **Nothing leaves the machine** -
   no service, no API, no model download. The whole model is a list of
   strings the user themselves typed a category onto, and `core` imports
   nothing but the standard library, which is checked by a test.

**Below a threshold it says nothing at all.** An uncategorised row is a
job somebody can see; a wrongly categorised row is a wrong number in a
report that nobody will ever look for. `MIN_CONFIDENCE` is where the
categoriser stops; `ui.widgets.chips.SURE_ENOUGH` is a different and
higher number, where the *badge* stops calling a decision confident. A
verdict between the two is offered and marked as a guess, which is the
honest middle.

**It is deterministic.** Same corrections, same text, same answer - ties
broken by the lower category id rather than by whatever order a dict
happened to have. A categoriser that changed its mind between runs would
be impossible to debug and impossible to trust.
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Final

from fintrack.core.models import CategorySource
from fintrack.core.rules import Candidate, RuleEngine

GRAM: Final = 3
"""Trigrams. Two is noise in a Hebrew name and four misses a typo."""

MIN_CONFIDENCE: Final = 50
"""Below this the categoriser abstains and the row stays uncategorised.

Lower than the badge's `SURE_ENOUGH`, on purpose: between the two a
decision is made and shown as a guess. An uncategorised row is a job
somebody can see, and a wrong one is a wrong number nobody looks for."""

MERCHANT_ONCE: Final = 55
"""A merchant seen once and filed once is unanimous and thin at the same
time. Calling that 100% would make one click as certain as a rule, so a
single sighting gets a number that clears the bar by a little."""

MERCHANT_CEILING: Final = 95
"""Even an unbroken history is not an instruction. A rule is 100 and
nothing else reaches it, so the layers stay in order for anybody who
reads only the number."""

LEARNED_CEILING: Final = 85
"""However close a neighbour is, a guess from similarity is never as sure
as the user's own rule. The ceiling keeps the layers in their order when
a confidence is all somebody reads."""


class Layer(StrEnum):
    """Which of the three decided - always reported, never inferred."""

    RULE = "rule"
    MERCHANT = "merchant"
    LEARNED = "learned"
    NONE = "none"

    @property
    def source(self) -> CategorySource | None:
        """The stored form, for `Transaction.category_source`."""
        return {
            Layer.RULE: CategorySource.RULE,
            Layer.MERCHANT: CategorySource.MERCHANT,
            Layer.LEARNED: CategorySource.LEARNED,
        }.get(self)


class CategoriseError(ValueError):
    """A categoriser that cannot be built as asked."""


@dataclass(frozen=True, slots=True)
class Verdict:
    """A category, how it was arrived at, and how sure that is."""

    category_id: int | None = None
    layer: Layer = Layer.NONE
    confidence: int = 0
    why: str = "nothing recognised this"

    @property
    def decided(self) -> bool:
        return self.category_id is not None

    @property
    def source(self) -> CategorySource | None:
        return self.layer.source


UNDECIDED: Final = Verdict()


# ---------------------------------------------------------------------------
# What the user has taught, by filing things
# ---------------------------------------------------------------------------


def grams(text: str, size: int = GRAM) -> Counter[str]:
    """Character n-grams of the text, padded so short names still have some.

    Padding matters: `PAZ` on its own has one trigram and a padded `PAZ`
    has three, two of which say where the word begins and ends. A
    three-letter merchant with a single feature matches nothing at all.
    """
    padded = f" {text.strip().casefold()} "
    if len(padded) < size:
        return Counter([padded])
    return Counter(padded[index : index + size] for index in range(len(padded) - size + 1))


def similarity(left: Counter[str], right: Counter[str]) -> float:
    """Cosine similarity of two gram counts, 0 to 1.

    Two early exits lived here - one for an empty side, one for no shared
    grams - and neither could be told apart from the arithmetic below it:
    an empty intersection makes the dot product zero and an empty side
    makes the norm zero, and the last line already answers both with 0.0.
    """
    shared = set(left) & set(right)
    dot = sum(left[gram] * right[gram] for gram in shared)
    size = math.sqrt(sum(count * count for count in left.values())) * math.sqrt(
        sum(count * count for count in right.values())
    )
    return dot / size if size else 0.0


@dataclass(frozen=True, slots=True)
class Example:
    """One thing the user filed, and where they filed it."""

    text: str
    category_id: int

    @property
    def features(self) -> Counter[str]:
        return grams(self.text)


@dataclass
class Memory:
    """Everything the user has taught, which is everything they have filed.

    Two shapes of the same history: what each merchant was filed as, and
    the raw text of each correction. The first answers "this merchant
    again"; the second answers "something like this".
    """

    merchants: dict[str, Counter[int]] = field(default_factory=dict)
    examples: list[Example] = field(default_factory=list)
    limit: int = 5000
    """How many corrections the similarity model keeps. The oldest go
    first. A model over a hundred thousand rows would be slower than the
    import it runs inside, and the recent ones are the user's current
    mind anyway."""

    def learn(self, *, text: str, category_id: int, merchant_key: str = "") -> None:
        """Remember a decision the user made."""
        if merchant_key:
            self.merchants.setdefault(merchant_key, Counter())[category_id] += 1
        self.examples.append(Example(text, category_id))
        if len(self.examples) > self.limit:
            del self.examples[: len(self.examples) - self.limit]

    def forget_merchant(self, merchant_key: str) -> None:
        self.merchants.pop(merchant_key, None)

    def history_of(self, merchant_key: str) -> Mapping[int, int]:
        return dict(self.merchants.get(merchant_key, Counter()))

    @property
    def size(self) -> int:
        return len(self.examples)


# ---------------------------------------------------------------------------
# The layers
# ---------------------------------------------------------------------------


def from_merchant(memory: Memory, merchant_key: str) -> Verdict:
    """What this merchant has been filed as before.

    The confidence is how consistent the history is - nine of ten is 90 -
    rather than a flat number, because a merchant somebody has filed three
    different ways is exactly the one not to be confident about. Ties go
    to the lower category id so the answer cannot depend on dict order.
    """
    history = memory.merchants.get(merchant_key)
    if not history:
        return UNDECIDED
    total = sum(history.values())
    best_count = max(history.values())
    best = min(category for category, count in history.items() if count == best_count)
    share = best_count / total
    # The share itself, not a floor under it. A merchant filed three
    # different ways is the one not to be confident about, and flooring
    # its confidence would push exactly that case over the threshold.
    confidence = MERCHANT_ONCE if total == 1 else min(MERCHANT_CEILING, round(share * 100))
    times = "once" if total == 1 else f"{best_count} of {total} times"
    return Verdict(best, Layer.MERCHANT, confidence, f"filed here {times} before")


def from_similarity(memory: Memory, text: str) -> Verdict:
    """The nearest thing the user has already filed.

    Nearest neighbour rather than anything cleverer, for three reasons: it
    needs no training step, it can explain itself by naming the row it
    matched, and it is wrong in ways a person can see.
    """
    wanted = grams(text)
    best_score = 0.0
    best: Example | None = None
    for example in memory.examples:
        score = similarity(wanted, example.features)
        # A tie goes to the lower category id rather than to whichever
        # correction happens to have been made first, so the answer does
        # not depend on the order they arrived in.
        if score > best_score or (
            score == best_score and best is not None and example.category_id < best.category_id
        ):
            best_score, best = score, example
    if best is None:
        return UNDECIDED
    confidence = min(LEARNED_CEILING, round(best_score * 100))
    return Verdict(best.category_id, Layer.LEARNED, confidence, f'like "{best.text}"')


# ---------------------------------------------------------------------------
# The categoriser
# ---------------------------------------------------------------------------


class Categoriser:
    """Rules, then the merchant, then similarity - and then silence."""

    def __init__(
        self,
        engine: RuleEngine | None = None,
        memory: Memory | None = None,
        *,
        min_confidence: int = MIN_CONFIDENCE,
    ) -> None:
        if not 0 <= min_confidence <= 100:
            raise CategoriseError(f"a confidence threshold is 0-100, got {min_confidence}")
        self.engine = engine if engine is not None else RuleEngine([])
        self.memory = memory if memory is not None else Memory()
        self.min_confidence = min_confidence

    # -- deciding ----------------------------------------------------------

    def categorise(self, candidate: Candidate, *, merchant_key: str = "") -> Verdict:
        """The first layer with an answer good enough to offer."""
        for verdict in self._layers(candidate, merchant_key):
            if verdict.decided and verdict.confidence >= self.min_confidence:
                return verdict
        return UNDECIDED

    def _layers(self, candidate: Candidate, merchant_key: str) -> Iterable[Verdict]:
        decision = self.engine.first_match(candidate)
        if decision is not None:
            # A rule that sets only a tag yields a verdict with no
            # category, whose `decided` is False - and every caller
            # filters on that, so the next layer gets its turn.
            yield Verdict(decision.category_id, Layer.RULE, 100, decision.why)
        yield from_merchant(self.memory, merchant_key or candidate.merchant)
        yield from_similarity(self.memory, candidate.merchant or candidate.raw)

    def explain(self, candidate: Candidate, *, merchant_key: str = "") -> list[Verdict]:
        """Every layer's answer, in order, whether or not it was used.

        For the "why this category" pane, and for a test to show that a
        layer was reached rather than merely available.
        """
        return [verdict for verdict in self._layers(candidate, merchant_key) if verdict.decided]

    def categorise_all(
        self, candidates: Sequence[Candidate], *, merchant_keys: Sequence[str] | None = None
    ) -> list[Verdict]:
        keys = merchant_keys if merchant_keys is not None else [""] * len(candidates)
        if len(keys) != len(candidates):
            raise CategoriseError("one merchant key per candidate, or none at all")
        return [
            self.categorise(candidate, merchant_key=key)
            for candidate, key in zip(candidates, keys, strict=True)
        ]

    # -- learning ----------------------------------------------------------

    def correct(self, candidate: Candidate, category_id: int, *, merchant_key: str = "") -> None:
        """Record that the user put this row somewhere.

        The next row from the same merchant goes there, and so does the
        next row that merely looks like it - which is the whole of the
        learning in this program.
        """
        self.memory.learn(
            text=candidate.merchant or candidate.raw,
            category_id=category_id,
            merchant_key=merchant_key or candidate.merchant or candidate.raw,
        )


__all__ = [
    "GRAM",
    "LEARNED_CEILING",
    "MERCHANT_CEILING",
    "MERCHANT_ONCE",
    "MIN_CONFIDENCE",
    "UNDECIDED",
    "CategoriseError",
    "Categoriser",
    "Example",
    "Layer",
    "Memory",
    "Verdict",
    "from_merchant",
    "from_similarity",
    "grams",
    "similarity",
]
