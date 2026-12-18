"""Tests for the categoriser (work package S21).

The build plan asks for four: each layer in isolation and in precedence,
learning from corrections, the low-confidence abstain path, and
determinism. Two of them needed deciding what would count.

**"Each layer is reachable" is tested by making the ones above it fail.**
A test that fed a row to a categoriser with only one layer loaded proves
the layer works and says nothing about whether it is ever reached. So the
precedence tests load all three, arrange for every one of them to have an
answer, and then remove them one at a time from the top.

**Determinism is tested against insertion order, not against a rerun.**
Calling the same function twice is a weak claim. These build the same
memory from corrections made in a different order and insist on the same
answer, which is the property that actually matters when two people's
databases have the same facts in a different sequence.

The "nothing leaves the machine" promise is not tested here: it is tested
once, for the whole package, by `tests/unit/test_layering.py`, which
walks the import graph and fails if `core` imports anything outside the
standard library.
"""

from __future__ import annotations

from datetime import date

import pytest

from fintrack.core.categorize import (
    LEARNED_CEILING,
    MERCHANT_CEILING,
    MERCHANT_ONCE,
    MIN_CONFIDENCE,
    UNDECIDED,
    CategoriseError,
    Categoriser,
    Example,
    Layer,
    Memory,
    from_merchant,
    from_similarity,
    grams,
    similarity,
)
from fintrack.core.models import CategorySource, Rule, RuleField, RuleMatch
from fintrack.core.money import Money
from fintrack.core.rules import Candidate, RuleEngine

M = Money.parse

GROCERIES = 7
TRANSPORT = 8
COFFEE = 9


def a_rule(pattern: str, category: int, *, rule_id: int = 1) -> Rule:
    return Rule(
        id=rule_id,
        field=RuleField.MERCHANT,
        match=RuleMatch.CONTAINS,
        pattern=pattern,
        set_category_id=category,
    )


def a_candidate(merchant: str = "SHUFERSAL DEAL", *, amount: str = "-120.00") -> Candidate:
    return Candidate(
        merchant=merchant,
        raw=merchant,
        amount=M(amount),
        account_id=1,
        on=date(2026, 3, 15),
    )


def taught(*pairs: tuple[str, int], merchant_key: str = "") -> Memory:
    memory = Memory()
    for text, category in pairs:
        memory.learn(text=text, category_id=category, merchant_key=merchant_key or text)
    return memory


# ---------------------------------------------------------------------------
# Layer 1: rules
# ---------------------------------------------------------------------------


def test_a_rule_decides_and_says_it_was_a_rule() -> None:
    engine = RuleEngine([a_rule("shufersal", GROCERIES)])
    verdict = Categoriser(engine).categorise(a_candidate())
    assert verdict.category_id == GROCERIES
    assert verdict.layer is Layer.RULE
    assert verdict.confidence == 100


def test_a_rule_is_not_a_guess() -> None:
    """Full confidence, because a rule is an instruction and not an
    opinion about what this row probably is."""
    engine = RuleEngine([a_rule("shufersal", GROCERIES)])
    assert Categoriser(engine).categorise(a_candidate()).confidence == 100


def test_a_rule_explains_itself_in_the_rule_s_own_words() -> None:
    engine = RuleEngine([a_rule("SHUFERSAL", GROCERIES)])
    assert Categoriser(engine).categorise(a_candidate()).why == 'merchant contains "SHUFERSAL"'


def test_a_rule_that_sets_no_category_does_not_categorise() -> None:
    """A tag-only rule is a real thing and it is not an answer to this
    question, so the next layer gets its turn."""
    tagging = Rule(
        id=1,
        field=RuleField.MERCHANT,
        match=RuleMatch.CONTAINS,
        pattern="shufersal",
        set_tag_id=3,
    )
    memory = taught(("SHUFERSAL DEAL", GROCERIES))
    verdict = Categoriser(RuleEngine([tagging]), memory).categorise(a_candidate())
    assert verdict.layer is Layer.MERCHANT


# ---------------------------------------------------------------------------
# Layer 2: this merchant, before
# ---------------------------------------------------------------------------


def test_a_merchant_filed_before_is_filed_the_same_way() -> None:
    memory = taught(*[("SHUFERSAL DEAL", GROCERIES)] * 3)
    verdict = Categoriser(memory=memory).categorise(a_candidate())
    assert verdict.category_id == GROCERIES
    assert verdict.layer is Layer.MERCHANT


def test_the_confidence_is_how_consistent_the_history_is() -> None:
    memory = Memory()
    for _ in range(9):
        memory.learn(text="SHUFERSAL", category_id=GROCERIES, merchant_key="shufersal")
    memory.learn(text="SHUFERSAL", category_id=COFFEE, merchant_key="shufersal")
    verdict = from_merchant(memory, "shufersal")
    assert verdict.category_id == GROCERIES
    assert verdict.confidence == 90


def test_the_merchant_layer_says_how_often_and_out_of_how_many() -> None:
    """The detail pane's "why this category". A layer that only said
    "filed here before" would hide the difference between nine times out
    of ten and one time out of two."""
    memory = Memory()
    for _ in range(9):
        memory.learn(text="SHUFERSAL", category_id=GROCERIES, merchant_key="shufersal")
    memory.learn(text="SHUFERSAL", category_id=COFFEE, merchant_key="shufersal")
    assert from_merchant(memory, "shufersal").why == "filed here 9 of 10 times before"


def test_one_sighting_says_once_rather_than_one_of_one() -> None:
    memory = taught(("BARBUNIA", COFFEE), merchant_key="barbunia")
    assert from_merchant(memory, "barbunia").why == "filed here once before"


def test_one_sighting_is_unanimous_and_thin_at_the_same_time() -> None:
    memory = taught(("BARBUNIA", COFFEE), merchant_key="barbunia")
    verdict = from_merchant(memory, "barbunia")
    assert verdict.confidence == MERCHANT_ONCE
    assert verdict.confidence < MERCHANT_CEILING


def test_an_unbroken_history_still_does_not_reach_a_rule() -> None:
    memory = Memory()
    for _ in range(20):
        memory.learn(text="SHUFERSAL", category_id=GROCERIES, merchant_key="shufersal")
    assert from_merchant(memory, "shufersal").confidence == MERCHANT_CEILING


def test_a_merchant_filed_three_different_ways_does_not_decide() -> None:
    """The case the layer exists to be careful about: an even split is
    not knowledge, and flooring its confidence would push exactly this
    over the threshold."""
    memory = Memory()
    for category in (GROCERIES, TRANSPORT, COFFEE):
        memory.learn(text="MIXED", category_id=category, merchant_key="mixed")
    verdict = from_merchant(memory, "mixed")
    assert verdict.confidence < MIN_CONFIDENCE


def test_a_tie_goes_to_the_lower_category_id() -> None:
    memory = Memory()
    memory.learn(text="X", category_id=COFFEE, merchant_key="x")
    memory.learn(text="X", category_id=GROCERIES, merchant_key="x")
    assert from_merchant(memory, "x").category_id == GROCERIES


def test_a_merchant_nobody_has_filed_says_nothing() -> None:
    assert from_merchant(Memory(), "unknown") == UNDECIDED


def test_the_merchant_key_can_be_given_separately_from_the_text() -> None:
    """S19 resolves four spellings to one merchant, and the history
    belongs to the merchant, not to the spelling."""
    memory = taught(*[("SUPER-PHARM 042", GROCERIES)] * 3, merchant_key="superpharm")
    verdict = Categoriser(memory=memory).categorise(
        a_candidate("סופר פארם"),
        merchant_key="superpharm",
    )
    assert verdict.category_id == GROCERIES
    assert verdict.layer is Layer.MERCHANT


def test_a_merchant_can_be_forgotten() -> None:
    memory = taught(*[("SHUFERSAL DEAL", GROCERIES)] * 3)
    memory.forget_merchant("SHUFERSAL DEAL")
    assert from_merchant(memory, "SHUFERSAL DEAL") == UNDECIDED


def test_the_history_can_be_read_out() -> None:
    memory = taught(("X", GROCERIES), ("X", GROCERIES), merchant_key="x")
    assert memory.history_of("x") == {GROCERIES: 2}


# ---------------------------------------------------------------------------
# Layer 3: something like this
# ---------------------------------------------------------------------------


def test_a_near_miss_finds_the_row_it_looks_like() -> None:
    memory = taught(("SHUFERSAL DEAL TEL AVIV", GROCERIES), merchant_key="shufersal")
    verdict = from_similarity(memory, "SHUFERSAL DEAL RAMAT GAN")
    assert verdict.category_id == GROCERIES
    assert verdict.layer is Layer.LEARNED


def test_a_typo_still_finds_its_neighbour() -> None:
    memory = taught(("SHUFERSAL", GROCERIES), merchant_key="shufersal")
    assert from_similarity(memory, "SHUFRSAL").category_id == GROCERIES


def test_the_similarity_layer_explains_which_row_it_matched() -> None:
    memory = taught(("SHUFERSAL DEAL", GROCERIES), merchant_key="shufersal")
    assert 'like "SHUFERSAL DEAL"' in from_similarity(memory, "SHUFERSAL DEALS").why


def test_similarity_never_sounds_as_sure_as_a_rule() -> None:
    memory = taught(("SHUFERSAL", GROCERIES), merchant_key="shufersal")
    assert from_similarity(memory, "SHUFERSAL").confidence == LEARNED_CEILING


def test_nothing_like_it_says_nothing() -> None:
    memory = taught(("SHUFERSAL", GROCERIES), merchant_key="shufersal")
    assert from_similarity(memory, "בזק") == UNDECIDED


def test_an_empty_memory_says_nothing() -> None:
    assert from_similarity(Memory(), "anything") == UNDECIDED


def test_the_model_forgets_the_oldest_corrections_first() -> None:
    memory = Memory(limit=3)
    for index in range(5):
        memory.learn(text=f"SHOP {index}", category_id=index, merchant_key=f"shop{index}")
    assert memory.size == 3
    assert [example.text for example in memory.examples] == ["SHOP 2", "SHOP 3", "SHOP 4"]


# ---------------------------------------------------------------------------
# The n-grams underneath
# ---------------------------------------------------------------------------


def test_a_short_name_still_has_features() -> None:
    """Unpadded, `PAZ` is a single trigram and matches nothing at all."""
    assert len(grams("PAZ")) == 3
    assert similarity(grams("PAZ"), grams("PAZZ")) > 0.0


def test_grams_ignore_case_and_surrounding_space() -> None:
    assert grams("  Shufersal ") == grams("SHUFERSAL")


def test_a_thing_is_identical_to_itself() -> None:
    assert similarity(grams("SHUFERSAL"), grams("SHUFERSAL")) == pytest.approx(1.0)


def test_two_unrelated_names_share_nothing() -> None:
    assert similarity(grams("SHUFERSAL"), grams("בזק")) == 0.0


def test_similarity_with_nothing_is_nothing() -> None:
    assert similarity(grams("X"), {}) == 0.0  # type: ignore[arg-type]


def test_a_closer_name_scores_higher() -> None:
    wanted = grams("SHUFERSAL DEAL")
    close = similarity(wanted, grams("SHUFERSAL DEALS"))
    far = similarity(wanted, grams("RAMI LEVY"))
    assert close > far


# ---------------------------------------------------------------------------
# Precedence: the layers in order
# ---------------------------------------------------------------------------


def three_layer_setup() -> tuple[RuleEngine, Memory]:
    """A row every layer has an answer for, so removing one proves the
    next was reached rather than merely present."""
    engine = RuleEngine([a_rule("shufersal", COFFEE)])
    memory = taught(*[("SHUFERSAL DEAL", GROCERIES)] * 4, merchant_key="shufersal")
    memory.learn(text="SHUFERSAL DEAL", category_id=GROCERIES, merchant_key="shufersal")
    return engine, memory


def test_a_rule_beats_the_merchant_history() -> None:
    engine, memory = three_layer_setup()
    verdict = Categoriser(engine, memory).categorise(a_candidate(), merchant_key="shufersal")
    assert verdict.layer is Layer.RULE
    assert verdict.category_id == COFFEE


def test_without_a_rule_the_merchant_history_decides() -> None:
    _, memory = three_layer_setup()
    verdict = Categoriser(RuleEngine([]), memory).categorise(
        a_candidate(), merchant_key="shufersal"
    )
    assert verdict.layer is Layer.MERCHANT
    assert verdict.category_id == GROCERIES


def test_without_a_history_for_this_merchant_similarity_decides() -> None:
    _, memory = three_layer_setup()
    verdict = Categoriser(RuleEngine([]), memory).categorise(
        a_candidate("SHUFERSAL DEALS"), merchant_key="somewhere-else"
    )
    assert verdict.layer is Layer.LEARNED
    assert verdict.category_id == GROCERIES


def test_with_nothing_at_all_it_says_nothing() -> None:
    assert Categoriser().categorise(a_candidate()) == UNDECIDED


def test_every_layer_that_has_an_answer_can_be_listed() -> None:
    """The "why this category" pane, and the proof that the layers below
    the winner did have answers of their own."""
    engine, memory = three_layer_setup()
    verdicts = Categoriser(engine, memory).explain(a_candidate(), merchant_key="shufersal")
    assert [verdict.layer for verdict in verdicts] == [
        Layer.RULE,
        Layer.MERCHANT,
        Layer.LEARNED,
    ]


# ---------------------------------------------------------------------------
# Learning from corrections
# ---------------------------------------------------------------------------


def test_a_correction_changes_the_next_row_from_that_merchant() -> None:
    """**The build plan's acceptance criterion.**"""
    categoriser = Categoriser()
    assert categoriser.categorise(a_candidate()) == UNDECIDED
    categoriser.correct(a_candidate(), GROCERIES, merchant_key="shufersal")
    verdict = categoriser.categorise(a_candidate(), merchant_key="shufersal")
    assert verdict.category_id == GROCERIES
    assert verdict.layer is Layer.MERCHANT


def test_a_correction_also_reaches_a_merchant_that_merely_looks_similar() -> None:
    categoriser = Categoriser()
    categoriser.correct(a_candidate("SHUFERSAL DEAL TEL AVIV"), GROCERIES, merchant_key="a")
    verdict = categoriser.categorise(a_candidate("SHUFERSAL DEAL HAIFA"), merchant_key="b")
    assert verdict.category_id == GROCERIES
    assert verdict.layer is Layer.LEARNED


def test_a_later_correction_outweighs_an_earlier_one() -> None:
    categoriser = Categoriser()
    for _ in range(3):
        categoriser.correct(a_candidate(), COFFEE, merchant_key="shufersal")
    for _ in range(7):
        categoriser.correct(a_candidate(), GROCERIES, merchant_key="shufersal")
    verdict = categoriser.categorise(a_candidate(), merchant_key="shufersal")
    assert verdict.category_id == GROCERIES
    assert verdict.confidence == 70


def test_a_rule_still_wins_after_a_correction() -> None:
    """Correcting one row does not quietly repeal a rule the user wrote;
    changing the rule does."""
    categoriser = Categoriser(RuleEngine([a_rule("shufersal", COFFEE)]))
    categoriser.correct(a_candidate(), GROCERIES, merchant_key="shufersal")
    assert categoriser.categorise(a_candidate(), merchant_key="shufersal").layer is Layer.RULE


# ---------------------------------------------------------------------------
# Abstaining
# ---------------------------------------------------------------------------


def test_a_weak_resemblance_is_not_offered() -> None:
    """**The build plan's abstain path.** An uncategorised row is a job
    somebody can see; a wrong one is a wrong number nobody looks for."""
    memory = taught(("RAMI LEVY HOLON", GROCERIES), merchant_key="ramilevy")
    verdict = Categoriser(memory=memory).categorise(a_candidate("BEZEQ BINLEUMI"))
    assert verdict == UNDECIDED
    assert not verdict.decided


def test_the_threshold_can_be_raised_and_then_nothing_is_offered() -> None:
    memory = taught(("SHUFERSAL DEAL", GROCERIES), merchant_key="shufersal")
    strict = Categoriser(memory=memory, min_confidence=99)
    assert strict.categorise(a_candidate(), merchant_key="shufersal") == UNDECIDED


def test_the_threshold_can_be_lowered_and_then_a_guess_is_offered() -> None:
    memory = taught(("RAMI LEVY HOLON", GROCERIES), merchant_key="ramilevy")
    loose = Categoriser(memory=memory, min_confidence=1)
    assert loose.categorise(a_candidate("RAMI LEVY NETANYA")).decided


def test_a_verdict_exactly_on_the_threshold_is_offered() -> None:
    """One of two is a confidence of fifty, which is `MIN_CONFIDENCE`
    itself. The boundary has to be decided and this is the decision:
    the threshold is the lowest confidence that still counts."""
    memory = Memory()
    memory.learn(text="MIXED", category_id=GROCERIES, merchant_key="mixed")
    memory.learn(text="MIXED", category_id=COFFEE, merchant_key="mixed")
    verdict = from_merchant(memory, "mixed")
    assert verdict.confidence == MIN_CONFIDENCE
    # The layer, not only `decided`: without it the similarity layer
    # below would answer for the same row and this would pass while the
    # boundary moved under it.
    offered = Categoriser(memory=memory).categorise(a_candidate("MIXED"), merchant_key="mixed")
    assert offered.layer is Layer.MERCHANT
    assert offered.confidence == MIN_CONFIDENCE


def test_a_threshold_outside_nought_to_a_hundred_is_refused() -> None:
    with pytest.raises(CategoriseError, match="0-100"):
        Categoriser(min_confidence=101)


def test_an_undecided_verdict_has_nothing_to_store() -> None:
    assert UNDECIDED.source is None
    assert UNDECIDED.layer is Layer.NONE


@pytest.mark.parametrize(
    ("layer", "stored"),
    [
        (Layer.RULE, CategorySource.RULE),
        (Layer.MERCHANT, CategorySource.MERCHANT),
        (Layer.LEARNED, CategorySource.LEARNED),
        (Layer.NONE, None),
    ],
)
def test_each_layer_maps_to_how_it_will_be_stored(
    layer: Layer, stored: CategorySource | None
) -> None:
    assert layer.source == stored


# ---------------------------------------------------------------------------
# Determinism
# ---------------------------------------------------------------------------


def test_the_same_question_twice_gets_the_same_answer() -> None:
    _, memory = three_layer_setup()
    categoriser = Categoriser(memory=memory)
    once = categoriser.categorise(a_candidate("SHUFERSAL DEALS"))
    twice = categoriser.categorise(a_candidate("SHUFERSAL DEALS"))
    assert once == twice


def test_the_order_corrections_arrived_in_does_not_change_the_answer() -> None:
    """The property that matters: two databases holding the same facts in
    a different sequence must agree, or one of them is wrong."""
    pairs = [
        ("AROMA TEL AVIV", COFFEE),
        ("SHUFERSAL DEAL", GROCERIES),
        ("RAV KAV", TRANSPORT),
        ("SHUFERSAL EXPRESS", GROCERIES),
    ]
    forwards = Memory()
    backwards = Memory()
    for text, category in pairs:
        forwards.learn(text=text, category_id=category, merchant_key=text)
    for text, category in reversed(pairs):
        backwards.learn(text=text, category_id=category, merchant_key=text)

    asked = "SHUFERSAL DEALS"
    assert (
        from_similarity(forwards, asked).category_id
        == from_similarity(backwards, asked).category_id
    )


def test_an_equal_neighbour_does_not_depend_on_which_came_first() -> None:
    one = Memory(examples=[Example("ABCD", COFFEE), Example("ABCD", GROCERIES)])
    other = Memory(examples=[Example("ABCD", GROCERIES), Example("ABCD", COFFEE)])
    assert from_similarity(one, "ABCD").category_id == from_similarity(other, "ABCD").category_id


# ---------------------------------------------------------------------------
# Many rows at once
# ---------------------------------------------------------------------------


def test_many_rows_keep_their_order_and_their_gaps() -> None:
    memory = taught(*[("SHUFERSAL DEAL", GROCERIES)] * 3, merchant_key="shufersal")
    categoriser = Categoriser(memory=memory)
    rows = [a_candidate(), a_candidate("בזק"), a_candidate()]
    verdicts = categoriser.categorise_all(rows, merchant_keys=["shufersal", "bezeq", "shufersal"])
    assert [verdict.decided for verdict in verdicts] == [True, False, True]


def test_merchant_keys_are_optional() -> None:
    categoriser = Categoriser()
    assert len(categoriser.categorise_all([a_candidate(), a_candidate()])) == 2


def test_a_key_per_row_or_none_at_all() -> None:
    with pytest.raises(CategoriseError, match="one merchant key per candidate"):
        Categoriser().categorise_all([a_candidate()], merchant_keys=["a", "b"])
