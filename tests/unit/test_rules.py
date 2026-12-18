"""Tests for the rules engine (work package S20).

The build plan asks for four: precedence, an invalid regex handled, a
no-match, and performance over 10,000 transactions against 200 rules.

**Precedence is tested against `all_matches`, not against a hope.** A test
that only checked the winning rule would pass on an engine with one rule
in it; these set up rows that several rules match and assert both which
one won and which ones also matched, so "first match wins" is a statement
about an order that was actually there.

**An invalid regex is checked twice: the engine survives, and it says
so.** Surviving alone would be satisfied by swallowing the rule, and a
rule that silently stops matching is worse than one that never matched -
the user goes on believing in it.

The performance case is marked `slow` and `performance`, like the
hundred-thousand-row table in `test_transactions.py`. Its budget is set
against docs/DESIGN.md section 5's three seconds for a five-thousand-row
import preview, which is where this runs.
"""

from __future__ import annotations

import re
import time
from datetime import date
from typing import Any

import pytest

from fintrack.core.models import Rule, RuleField, RuleMatch, Transaction
from fintrack.core.money import Money
from fintrack.core.rules import (
    SUBJECT_CAP,
    BrokenRule,
    Candidate,
    RuleEngine,
    RuleError,
    RuleSpec,
    Window,
    compile_rules,
    describe,
    in_order,
)

M = Money.parse
TODAY = date(2026, 3, 15)

RULE_BUDGET_S = 5.0
"""10,000 rows against 200 rules is two million attempts. The import
preview target in docs/DESIGN.md section 5 is three seconds for five
thousand rows, and categorisation is one part of that; this budget is
loose enough for a tired CI machine and tight enough to fail on an engine
that compiles its patterns per row."""


def a_rule(
    pattern: str,
    *,
    rule_id: int | None = 1,
    field: RuleField = RuleField.MERCHANT,
    match: RuleMatch = RuleMatch.CONTAINS,
    priority: int = 0,
    category: int | None = 7,
    merchant: int | None = None,
    tag: int | None = None,
    amount_min: Money | None = None,
    amount_max: Money | None = None,
    account: int | None = None,
    enabled: bool = True,
) -> Rule:
    return Rule(
        id=rule_id,
        field=field,
        match=match,
        pattern=pattern,
        priority=priority,
        amount_min=amount_min,
        amount_max=amount_max,
        account_id=account,
        set_category_id=category,
        set_merchant_id=merchant,
        set_tag_id=tag,
        enabled=enabled,
    )


def a_candidate(
    merchant: str = "SHUFERSAL DEAL",
    *,
    raw: str = "",
    note: str = "",
    amount: str = "-120.00",
    account: int | None = 1,
    on: date | None = TODAY,
) -> Candidate:
    return Candidate(
        merchant=merchant,
        raw=raw or merchant,
        note=note,
        amount=M(amount),
        account_id=account,
        on=on,
    )


# ---------------------------------------------------------------------------
# Matching on text
# ---------------------------------------------------------------------------


def test_contains_is_a_substring_and_ignores_case() -> None:
    engine = RuleEngine([a_rule("shufersal")])
    assert engine.first_match(a_candidate("SHUFERSAL DEAL 12")) is not None


def test_contains_does_not_match_something_else() -> None:
    engine = RuleEngine([a_rule("shufersal")])
    assert engine.first_match(a_candidate("RAMI LEVY")) is None


def test_equals_is_the_whole_text() -> None:
    engine = RuleEngine([a_rule("shufersal", match=RuleMatch.EQUALS)])
    assert engine.first_match(a_candidate("Shufersal")) is not None
    assert engine.first_match(a_candidate("Shufersal Deal")) is None


def test_a_regex_matches_what_it_describes() -> None:
    engine = RuleEngine([a_rule(r"^paz\s+\d+$", match=RuleMatch.REGEX)])
    assert engine.first_match(a_candidate("PAZ 4421")) is not None
    assert engine.first_match(a_candidate("PAZ YELLOW")) is None


def test_a_regex_matches_part_of_the_text_not_only_all_of_it() -> None:
    """`search`, not `fullmatch`. A pattern somebody types is nearly
    always a fragment of a merchant line, and anchoring it silently
    would make every unanchored rule stop firing."""
    engine = RuleEngine([a_rule("shufersal", match=RuleMatch.REGEX)])
    assert engine.first_match(a_candidate("SHUFERSAL DEAL 12")) is not None


def test_a_regex_ignores_case_like_the_other_two() -> None:
    engine = RuleEngine([a_rule("shufersal", match=RuleMatch.REGEX)])
    assert engine.first_match(a_candidate("SHUFERSAL")) is not None


@pytest.mark.parametrize(
    ("which", "candidate"),
    [
        (RuleField.MERCHANT, a_candidate("SHUFERSAL", raw="SUPERMARKET", note="x")),
        (RuleField.RAW, a_candidate("x", raw="SHUFERSAL", note="y")),
        (RuleField.NOTE, a_candidate("x", raw="y", note="SHUFERSAL")),
    ],
)
def test_each_field_is_read_from_its_own_place(which: RuleField, candidate: Candidate) -> None:
    engine = RuleEngine([a_rule("shufersal", field=which)])
    assert engine.first_match(candidate) is not None


def test_the_merchant_field_falls_back_to_the_raw_text() -> None:
    """Before S19 has resolved anything there is only what the statement
    said, and a rule on the merchant has to see it."""
    engine = RuleEngine([a_rule("shufersal")])
    assert engine.first_match(Candidate(raw="SHUFERSAL 12")) is not None


def test_text_is_capped_before_a_pattern_sees_it() -> None:
    engine = RuleEngine([a_rule("needle")])
    buried = "x" * SUBJECT_CAP + "NEEDLE"
    assert engine.first_match(a_candidate(buried)) is None
    assert engine.first_match(a_candidate("NEEDLE" + "x" * SUBJECT_CAP)) is not None


# ---------------------------------------------------------------------------
# Matching on everything else
# ---------------------------------------------------------------------------


def test_an_amount_range_is_compared_signed() -> None:
    """Like `TransactionFilter`, and deliberately: two conventions for the
    same word would be wrong on whichever screen you are not looking at."""
    rule = a_rule("shufersal", amount_min=M("-200"), amount_max=M("-100"))
    engine = RuleEngine([rule])
    assert engine.first_match(a_candidate(amount="-120")) is not None
    assert engine.first_match(a_candidate(amount="-80")) is None
    assert engine.first_match(a_candidate(amount="-300")) is None


def test_an_amount_range_includes_both_ends() -> None:
    engine = RuleEngine([a_rule("shufersal", amount_min=M("-200"), amount_max=M("-100"))])
    assert engine.first_match(a_candidate(amount="-200")) is not None
    assert engine.first_match(a_candidate(amount="-100")) is not None


def test_only_a_minimum_leaves_the_other_end_open() -> None:
    engine = RuleEngine([a_rule("shufersal", amount_min=M("-200"))])
    assert engine.first_match(a_candidate(amount="-120")) is not None
    assert engine.first_match(a_candidate(amount="-900")) is None


def test_a_rule_can_be_tied_to_one_account() -> None:
    engine = RuleEngine([a_rule("shufersal", account=2)])
    assert engine.first_match(a_candidate(account=2)) is not None
    assert engine.first_match(a_candidate(account=1)) is None


def test_a_window_covers_both_of_its_ends() -> None:
    spec = RuleSpec(a_rule("shufersal"), Window(date(2026, 3, 1), date(2026, 3, 31)))
    engine = RuleEngine([spec])
    assert engine.first_match(a_candidate(on=date(2026, 3, 1))) is not None
    assert engine.first_match(a_candidate(on=date(2026, 3, 31))) is not None
    assert engine.first_match(a_candidate(on=date(2026, 4, 1))) is None


def test_a_window_open_at_one_end() -> None:
    engine = RuleEngine([RuleSpec(a_rule("shufersal"), Window(start=date(2026, 3, 1)))])
    assert engine.first_match(a_candidate(on=date(2030, 1, 1))) is not None
    assert engine.first_match(a_candidate(on=date(2026, 2, 28))) is None


def test_a_rule_with_no_window_does_not_care_about_the_date() -> None:
    engine = RuleEngine([a_rule("shufersal")])
    assert engine.first_match(a_candidate(on=None)) is not None


def test_a_dated_rule_refuses_an_undated_row() -> None:
    """Guessing either way would be worse: a rule has a window precisely
    because the date matters to it."""
    engine = RuleEngine([RuleSpec(a_rule("shufersal"), Window(date(2026, 1, 1)))])
    assert engine.first_match(a_candidate(on=None)) is None


def test_a_window_cannot_end_before_it_starts() -> None:
    with pytest.raises(RuleError, match="cannot end"):
        Window(date(2026, 3, 31), date(2026, 3, 1))


def test_a_disabled_rule_is_not_even_compiled() -> None:
    engine = RuleEngine([a_rule("shufersal", enabled=False)])
    assert engine.size == 0
    assert engine.first_match(a_candidate()) is None


# ---------------------------------------------------------------------------
# Order
# ---------------------------------------------------------------------------


def test_the_highest_priority_wins() -> None:
    low = a_rule("shufersal", rule_id=1, priority=0, category=7)
    high = a_rule("shufersal", rule_id=2, priority=10, category=9)
    decision = RuleEngine([low, high]).first_match(a_candidate())
    assert decision is not None
    assert decision.category_id == 9
    assert decision.rule_id == 2


def test_equal_priority_is_broken_by_the_older_rule() -> None:
    first = a_rule("shufersal", rule_id=1, category=7)
    second = a_rule("shufersal", rule_id=2, category=9)
    decision = RuleEngine([second, first]).first_match(a_candidate())
    assert decision is not None
    assert decision.rule_id == 1


def test_a_rule_with_no_id_yet_goes_last_among_its_priority() -> None:
    """It is the one being typed, and it should not quietly take over the
    rules that are already saved."""
    saved = a_rule("shufersal", rule_id=3, category=7)
    unsaved = a_rule("shufersal", rule_id=None, category=9)
    order = in_order([unsaved, saved])
    assert [spec.rule.set_category_id for spec in order] == [7, 9]


def test_the_order_can_be_left_exactly_as_given() -> None:
    """A rule editor showing a dragged list has already decided the
    order, and re-sorting it under the user would be a bug."""
    low = a_rule("shufersal", rule_id=1, priority=0, category=7)
    high = a_rule("shufersal", rule_id=2, priority=10, category=9)
    decision = RuleEngine([low, high], sort=False).first_match(a_candidate())
    assert decision is not None
    assert decision.category_id == 7


def test_every_rule_that_matches_is_reported_even_though_one_wins() -> None:
    rules = [
        a_rule("shufersal", rule_id=1, priority=5, category=7),
        a_rule("deal", rule_id=2, priority=3, category=8),
        a_rule("rami", rule_id=3, priority=9, category=9),
    ]
    engine = RuleEngine(rules)
    matches = engine.all_matches(a_candidate("SHUFERSAL DEAL"))
    assert [decision.rule_id for decision in matches] == [1, 2]
    winner = engine.first_match(a_candidate("SHUFERSAL DEAL"))
    assert winner is not None
    assert winner.rule_id == 1


def test_a_rule_that_never_wins_can_be_found() -> None:
    rules = [
        a_rule("shufersal", rule_id=1, priority=5, category=7),
        a_rule("deal", rule_id=2, priority=3, category=8),
    ]
    rows = [a_candidate("SHUFERSAL DEAL"), a_candidate("SHUFERSAL EXPRESS")]
    assert [rule.id for rule in RuleEngine(rules).shadowed(rows)] == [2]


def test_a_rule_that_does_win_is_not_called_shadowed() -> None:
    rules = [
        a_rule("shufersal", rule_id=1, priority=5, category=7),
        a_rule("deal", rule_id=2, priority=3, category=8),
    ]
    rows = [a_candidate("SHUFERSAL DEAL"), a_candidate("WEEKEND DEAL")]
    assert RuleEngine(rules).shadowed(rows) == []


# ---------------------------------------------------------------------------
# What a match says
# ---------------------------------------------------------------------------


def test_a_match_reports_which_rule_fired() -> None:
    engine = RuleEngine([a_rule("shufersal", rule_id=42)])
    decision = engine.first_match(a_candidate())
    assert decision is not None
    assert decision.rule_id == 42
    assert decision.rule.pattern == "shufersal"


def test_a_match_can_be_read_out_loud() -> None:
    decision = RuleEngine([a_rule("SHUFERSAL")]).first_match(a_candidate())
    assert decision is not None
    assert decision.why == 'merchant contains "SHUFERSAL"'


def test_a_rule_can_set_a_merchant_or_a_tag_rather_than_a_category() -> None:
    engine = RuleEngine([a_rule("shufersal", category=None, merchant=4, tag=5)])
    decision = engine.first_match(a_candidate())
    assert decision is not None
    assert (decision.category_id, decision.merchant_id, decision.tag_id) == (None, 4, 5)


def test_describe_names_the_field_and_the_test() -> None:
    assert describe(a_rule("x", field=RuleField.NOTE, match=RuleMatch.REGEX)) == 'note regex "x"'


# ---------------------------------------------------------------------------
# Nothing matches
# ---------------------------------------------------------------------------


def test_no_rules_at_all_is_not_an_error() -> None:
    engine = RuleEngine([])
    assert engine.size == 0
    assert engine.first_match(a_candidate()) is None
    assert engine.all_matches(a_candidate()) == []


def test_a_row_nothing_matches_gets_nothing() -> None:
    engine = RuleEngine([a_rule("shufersal"), a_rule("rami levy", rule_id=2)])
    assert engine.first_match(a_candidate("BARBUNIA")) is None


def test_applying_to_many_rows_keeps_their_order_and_their_gaps() -> None:
    engine = RuleEngine([a_rule("shufersal")])
    rows = [a_candidate("SHUFERSAL"), a_candidate("BARBUNIA"), a_candidate("SHUFERSAL 2")]
    answers = engine.apply_to(rows)
    assert [answer is not None for answer in answers] == [True, False, True]


# ---------------------------------------------------------------------------
# A regex that will not compile
# ---------------------------------------------------------------------------


def test_an_invalid_regex_does_not_stop_the_engine_being_built() -> None:
    engine = RuleEngine([a_rule("(unclosed", rule_id=1, match=RuleMatch.REGEX)])
    assert engine.size == 0


def test_an_invalid_regex_does_not_stop_the_other_rules_working() -> None:
    rules = [
        a_rule("(unclosed", rule_id=1, priority=10, match=RuleMatch.REGEX),
        a_rule("shufersal", rule_id=2, priority=5, category=9),
    ]
    decision = RuleEngine(rules).first_match(a_candidate())
    assert decision is not None
    assert decision.category_id == 9


def test_an_invalid_regex_is_reported_rather_than_swallowed() -> None:
    """A rule that silently stopped matching is worse than one that never
    matched: the user goes on believing in it."""
    engine = RuleEngine([a_rule("(unclosed", rule_id=1, match=RuleMatch.REGEX)])
    assert len(engine.broken) == 1
    assert engine.broken[0].rule.id == 1
    assert "rule 1" in engine.broken[0].sentence


def test_an_unsaved_broken_rule_still_has_something_to_say() -> None:
    broken = BrokenRule(a_rule("(", rule_id=None, match=RuleMatch.REGEX), "bad")
    assert broken.sentence.startswith("a rule has a pattern")


@pytest.mark.parametrize("pattern", ["(", "[", "*", "a{2,1}", "(?P<x>a)(?P<x>b)"])
def test_patterns_people_actually_type_wrongly(pattern: str) -> None:
    engine = RuleEngine([a_rule(pattern, match=RuleMatch.REGEX)])
    assert engine.size == 0
    assert len(engine.broken) == 1


def test_a_broken_contains_rule_is_impossible_so_it_is_not_treated_as_one() -> None:
    """`(` is only a problem to a regex. As a substring it is a bracket."""
    engine = RuleEngine([a_rule("(", match=RuleMatch.CONTAINS)])
    assert engine.broken == ()
    assert engine.first_match(a_candidate("CAFE (TLV)")) is not None


def test_compiling_reports_both_halves() -> None:
    ready, broken = compile_rules(
        [a_rule("ok", rule_id=1), a_rule("(", rule_id=2, match=RuleMatch.REGEX)]
    )
    assert len(ready) == 1
    assert len(broken) == 1


# ---------------------------------------------------------------------------
# From a transaction
# ---------------------------------------------------------------------------


def a_transaction(**changes: object) -> Transaction:
    base = {
        "account_id": 1,
        "purchase_date": date(2026, 3, 1),
        "charge_date": date(2026, 3, 10),
        "amount": M("-55.00"),
        "merchant_raw": "SHUFERSAL DEAL 12",
        "identity_hash": "a" * 16,
        "note": "weekly shop",
    }
    base.update(changes)
    return Transaction(**base)  # type: ignore[arg-type]


def test_a_candidate_can_be_read_off_a_transaction() -> None:
    candidate = Candidate.from_transaction(a_transaction())
    assert candidate.raw == "SHUFERSAL DEAL 12"
    assert candidate.merchant == "SHUFERSAL DEAL 12"
    assert candidate.note == "weekly shop"
    assert candidate.amount == M("-55.00")
    assert candidate.account_id == 1


def test_a_candidate_uses_the_purchase_date_not_the_charge_date() -> None:
    """A window is about when the money was spent, not when the card
    company got round to charging for it."""
    assert Candidate.from_transaction(a_transaction()).on == date(2026, 3, 1)


def test_a_resolved_merchant_name_can_be_handed_in() -> None:
    candidate = Candidate.from_transaction(a_transaction(), merchant="Shufersal")
    assert candidate.merchant == "Shufersal"
    assert candidate.raw == "SHUFERSAL DEAL 12"


def test_a_transaction_with_no_note_gives_an_empty_one() -> None:
    assert Candidate.from_transaction(a_transaction(note=None)).note == ""


# ---------------------------------------------------------------------------
# Performance
# ---------------------------------------------------------------------------


@pytest.mark.slow
@pytest.mark.performance
def test_ten_thousand_rows_against_two_hundred_rules() -> None:
    """**The build plan's performance case.**

    Two million attempts. Half the rules are regexes, because a regex
    compiled per row rather than per engine is exactly the mistake this
    is here to catch, and it would not show up against plain substrings.
    """
    rules = [
        a_rule(
            f"merchant{index:03d}",
            rule_id=index,
            priority=index % 7,
            match=RuleMatch.REGEX if index % 2 else RuleMatch.CONTAINS,
            amount_min=M("-1000") if index % 3 else None,
        )
        for index in range(1, 201)
    ]
    rows = [
        a_candidate(f"SHOP {index % 997} MERCHANT{index % 250:03d}", amount="-120.00")
        for index in range(10_000)
    ]
    engine = RuleEngine(rules)
    assert engine.size == 200

    started = time.perf_counter()
    answers = engine.apply_to(rows)
    elapsed = time.perf_counter() - started

    assert len(answers) == 10_000
    assert any(answer is not None for answer in answers), "the fixture must actually match"
    assert elapsed < RULE_BUDGET_S, f"took {elapsed:.2f}s for 2,000,000 attempts"


@pytest.mark.slow
@pytest.mark.performance
def test_patterns_are_compiled_once_and_not_per_row(monkeypatch: pytest.MonkeyPatch) -> None:
    """The structural half of the performance claim.

    A timing budget alone passes on a fast machine with a slow engine, so
    this counts instead: building the engine compiles each regex exactly
    once, and matching a thousand rows compiles none.
    """
    seen: list[str] = []
    original = re.compile

    def counting(pattern: Any, flags: Any = 0) -> Any:
        if isinstance(pattern, str):
            seen.append(pattern)
        return original(pattern, flags)

    rules = [a_rule(f"shop{index}", rule_id=index, match=RuleMatch.REGEX) for index in range(1, 51)]
    monkeypatch.setattr(re, "compile", counting)
    engine = RuleEngine(rules)
    at_build = len(seen)
    engine.apply_to([a_candidate(f"SHOP{index}") for index in range(1000)])

    assert at_build == 50
    assert len(seen) == at_build, "matching compiled a pattern again"
