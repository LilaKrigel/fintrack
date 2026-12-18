"""Tests for tags (work package S23).

The build plan asks for four: tag totals with and without splits, a
transaction with several tags counted once per tag, and renaming and
merging.

**The acceptance criterion is that a tag total equals the sum of its
transactions including split portions, and the interesting half of that
is "including".** A split divides a transaction between categories; it
does not divide it between tags, because the tag is on the row. So the
test asserts that splitting a tagged transaction three ways changes its
tag total by nothing at all - and, separately, that the *breakdown by
category* does change, because that is the one place a split has to
show through.

**Overlap is tested as a property, not apologised for.** A row tagged
twice is counted once under each tag, so the lines do not add up to the
ledger. `is_exclusive` is how a caller asks whether, for this particular
set of rows, they happen to - and both answers are tested, because a
report that printed a total when the tags overlapped would be printing a
number that is simply wrong.
"""

from __future__ import annotations

from datetime import date

import pytest

from fintrack.core.models import Split, Transaction
from fintrack.core.money import Money
from fintrack.core.tags import (
    UNCATEGORISED,
    UNTAGGED,
    TagError,
    by_category,
    canonical,
    carries,
    count_for,
    display_of,
    is_usable,
    merged,
    names_in,
    rename_all,
    renamed,
    report,
    tags_of,
    total_for,
    totals,
)

M = Money.parse

FLIGHTS = 1
HOTELS = 2
FOOD = 3
NAMES = {FLIGHTS: "Flights", HOTELS: "Hotels", FOOD: "Food"}

_COUNTER = {"n": 0}


def a_row(
    amount: str,
    *,
    tags: tuple[str, ...] = (),
    category: int | None = None,
    splits: tuple[Split, ...] = (),
    merchant: str = "SHOP",
) -> Transaction:
    _COUNTER["n"] += 1
    return Transaction(
        account_id=1,
        purchase_date=date(2026, 3, 1),
        charge_date=date(2026, 3, 1),
        amount=M(amount),
        merchant_raw=merchant,
        identity_hash=f"h{_COUNTER['n']}".ljust(16, "0"),
        category_id=category,
        tags=frozenset(tags),
        splits=splits,
    )


def a_trip() -> list[Transaction]:
    """Flights, a hotel and dinner, all tagged `trip`."""
    return [
        a_row("-1200", tags=("trip",), category=FLIGHTS, merchant="EL AL"),
        a_row("-800", tags=("trip",), category=HOTELS, merchant="HOTEL"),
        a_row("-210", tags=("trip", "work"), category=FOOD, merchant="DINNER"),
        a_row("-55", category=FOOD, merchant="LUNCH AT HOME"),
    ]


# ---------------------------------------------------------------------------
# Names
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("typed", "expected"),
    [
        ("trip", "trip"),
        ("#trip", "trip"),
        ("  #trip  ", "trip"),
        ("Trip", "trip"),
        ("TRIP", "trip"),
        ("summer  trip", "summer trip"),
    ],
)
def test_names_that_mean_the_same_tag(typed: str, expected: str) -> None:
    assert canonical(typed) == expected


def test_the_displayed_name_keeps_the_spelling_somebody_typed() -> None:
    assert display_of("  #Summer  Trip ") == "Summer Trip"


def test_a_name_of_nothing_is_not_a_tag() -> None:
    assert not is_usable("   ")
    assert not is_usable("#")


def test_the_first_spelling_seen_is_the_one_shown() -> None:
    rows = [a_row("-1", tags=("Trip",)), a_row("-1", tags=("trip",)), a_row("-1", tags=("TRIP",))]
    assert names_in(rows) == ["Trip"]


def test_every_tag_in_use_is_listed_alphabetically() -> None:
    """Written so that alphabetical and first-seen disagree: `work`
    arrives first and `trip` is still listed first."""
    rows = [a_row("-1", tags=("work",)), a_row("-1", tags=("trip",))]
    assert names_in(rows) == ["trip", "work"]
    assert names_in(a_trip()) == ["trip", "work"]


def test_a_row_knows_which_tags_it_carries() -> None:
    row = a_row("-1", tags=("#Trip", "work"))
    assert tags_of(row) == {"trip", "work"}
    assert carries(row, "TRIP")
    assert not carries(row, "holiday")


def test_an_unusable_tag_is_ignored_rather_than_counted() -> None:
    assert tags_of(a_row("-1", tags=("trip", "  ", "#"))) == {"trip"}


# ---------------------------------------------------------------------------
# Totals
# ---------------------------------------------------------------------------


def test_a_tag_total_is_the_sum_of_its_transactions() -> None:
    """**The build plan's acceptance criterion.**"""
    assert total_for("trip", a_trip()) == M("-2210")


def test_a_tag_total_ignores_the_rows_that_do_not_carry_it() -> None:
    assert total_for("work", a_trip()) == M("-210")


def test_a_tag_nobody_has_used_costs_nothing() -> None:
    assert total_for("holiday", a_trip()) == Money.zero()


def test_the_total_does_not_care_how_the_name_was_typed() -> None:
    assert total_for("#TRIP", a_trip()) == total_for("trip", a_trip())


def test_a_tag_counts_its_rows() -> None:
    assert count_for("trip", a_trip()) == 3
    assert count_for("work", a_trip()) == 1


# ---------------------------------------------------------------------------
# Splits
# ---------------------------------------------------------------------------


def test_splitting_a_tagged_transaction_does_not_change_its_tag_total() -> None:
    """**The half of the criterion that needed deciding.** A split
    divides a transaction between categories. The tag is on the row, so
    the row contributes its whole amount either way."""
    whole = a_row("-900", tags=("trip",), category=HOTELS)
    split = a_row(
        "-900",
        tags=("trip",),
        category=HOTELS,
        splits=(
            Split(amount=M("-600"), category_id=HOTELS),
            Split(amount=M("-300"), category_id=FOOD),
        ),
    )
    assert total_for("trip", [whole]) == total_for("trip", [split]) == M("-900")


def test_a_split_row_is_counted_once_not_once_per_part() -> None:
    split = a_row(
        "-900",
        tags=("trip",),
        splits=(Split(amount=M("-600")), Split(amount=M("-300"))),
    )
    assert count_for("trip", [split]) == 1


def test_the_breakdown_by_category_does_follow_the_splits() -> None:
    """The one place a split changes a tag's answer, and the place it
    has to: a hotel bill split with dinner is two lines of the trip."""
    rows = [
        a_row(
            "-900",
            tags=("trip",),
            category=HOTELS,
            splits=(
                Split(amount=M("-600"), category_id=HOTELS),
                Split(amount=M("-300"), category_id=FOOD),
            ),
        )
    ]
    assert by_category("trip", rows, names=NAMES) == {"Hotels": M("-600"), "Food": M("-300")}


def test_the_breakdown_of_an_unsplit_row_is_its_own_category() -> None:
    assert by_category("trip", a_trip(), names=NAMES) == {
        "Flights": M("-1200"),
        "Hotels": M("-800"),
        "Food": M("-210"),
    }


def test_the_breakdown_adds_back_up_to_the_total() -> None:
    """The property that makes a tag report as trustworthy as a category
    report: the drill-down equals the figure above it."""
    rows = [
        a_row(
            "-900",
            tags=("trip",),
            category=HOTELS,
            splits=(
                Split(amount=M("-600"), category_id=HOTELS),
                Split(amount=M("-300"), category_id=FOOD),
            ),
        ),
        *a_trip(),
    ]
    lines = by_category("trip", rows, names=NAMES)
    assert sum(lines.values(), Money.zero()) == total_for("trip", rows)


def test_a_row_with_no_category_lands_in_uncategorised() -> None:
    rows = [a_row("-100", tags=("trip",))]
    assert by_category("trip", rows) == {UNCATEGORISED: M("-100")}


def test_a_split_part_with_no_category_lands_there_too() -> None:
    rows = [
        a_row(
            "-100",
            tags=("trip",),
            splits=(Split(amount=M("-60"), category_id=FOOD), Split(amount=M("-40"))),
        )
    ]
    assert by_category("trip", rows, names=NAMES) == {
        "Food": M("-60"),
        UNCATEGORISED: M("-40"),
    }


def test_a_category_with_no_name_given_is_not_invented() -> None:
    rows = [a_row("-100", tags=("trip",), category=FLIGHTS)]
    assert by_category("trip", rows) == {UNCATEGORISED: M("-100")}


# ---------------------------------------------------------------------------
# Several tags on one row
# ---------------------------------------------------------------------------


def test_a_row_with_two_tags_is_counted_once_under_each() -> None:
    """**The build plan's named case.**"""
    rows = [a_row("-210", tags=("trip", "work"))]
    assert totals(rows) == {"trip": M("-210"), "work": M("-210")}


def test_the_tag_lines_do_not_add_up_to_the_ledger_when_tags_overlap() -> None:
    """Not a bug to be fixed by dividing the row between its tags: a row
    is not half a trip. The report says so instead."""
    answer = report([a_row("-210", tags=("trip", "work"))])
    assert not answer.is_exclusive
    assert answer.total == M("-420")
    assert answer.rows == 1


def test_the_lines_do_add_up_when_no_row_carries_two_tags() -> None:
    rows = [a_row("-100", tags=("trip",)), a_row("-50", tags=("work",))]
    answer = report(rows)
    assert answer.is_exclusive
    assert answer.total == M("-150")


def test_a_row_with_no_tags_at_all_is_untagged() -> None:
    answer = report([a_row("-55")])
    assert answer.amounts == {UNTAGGED: M("-55")}
    assert answer.is_exclusive


def test_untagged_is_a_bucket_and_not_a_hole() -> None:
    assert totals(a_trip())[UNTAGGED] == M("-55")


def test_the_report_puts_the_biggest_tag_first() -> None:
    answer = report(a_trip())
    assert answer.tags[0] == "trip"


def test_tags_of_equal_size_are_ordered_by_name() -> None:
    rows = [a_row("-100", tags=("beta",)), a_row("-100", tags=("alpha",))]
    assert report(rows).tags == ("alpha", "beta")


def test_the_report_counts_rows_once_however_many_tags_they_carry() -> None:
    answer = report(a_trip())
    assert answer.rows == 4
    assert sum(answer.counts.values()) == 5


# ---------------------------------------------------------------------------
# Renaming
# ---------------------------------------------------------------------------


def test_renaming_a_tag_moves_every_row_that_carried_it() -> None:
    rows = rename_all(a_trip(), "trip", "holiday")
    assert total_for("holiday", rows) == M("-2210")
    assert total_for("trip", rows) == Money.zero()


def test_renaming_leaves_the_other_tags_alone() -> None:
    rows = rename_all(a_trip(), "trip", "holiday")
    assert total_for("work", rows) == M("-210")


def test_renaming_keeps_the_new_spelling() -> None:
    rows = rename_all([a_row("-1", tags=("trip",))], "trip", "#Summer Trip")
    assert names_in(rows) == ["Summer Trip"]


def test_renaming_a_row_that_does_not_carry_the_tag_changes_nothing() -> None:
    row = a_row("-1", tags=("work",))
    assert renamed(row, "trip", "holiday") is row


def test_renaming_a_tag_to_itself_changes_nothing() -> None:
    row = a_row("-1", tags=("trip",))
    assert renamed(row, "trip", "#TRIP") is row


def test_renaming_to_nothing_is_refused() -> None:
    with pytest.raises(TagError, match="needs a name"):
        renamed(a_row("-1", tags=("trip",)), "trip", "  ")


def test_renaming_does_not_change_anything_else_about_the_row() -> None:
    row = a_row("-210", tags=("trip",), category=FOOD, merchant="DINNER")
    moved = renamed(row, "trip", "holiday")
    assert moved.amount == row.amount
    assert moved.category_id == row.category_id
    assert moved.identity_hash == row.identity_hash


# ---------------------------------------------------------------------------
# Merging
# ---------------------------------------------------------------------------


def test_merging_folds_several_tags_into_one() -> None:
    rows = [
        a_row("-100", tags=("trip",)),
        a_row("-50", tags=("holiday",)),
        a_row("-25", tags=("vacation",)),
    ]
    folded = merged(rows, ["holiday", "vacation"], "trip")
    assert total_for("trip", folded) == M("-175")
    assert names_in(folded) == ["trip"]


def test_a_row_carrying_two_of_the_merged_tags_ends_up_with_one() -> None:
    """A set is a set, which is what makes merging safe to repeat."""
    rows = [a_row("-100", tags=("trip", "holiday"))]
    folded = merged(rows, ["holiday"], "trip")
    assert tags_of(folded[0]) == {"trip"}
    assert total_for("trip", folded) == M("-100")


def test_merging_is_safe_to_repeat() -> None:
    rows = [a_row("-100", tags=("trip", "holiday"))]
    once = merged(rows, ["holiday"], "trip")
    twice = merged(once, ["holiday"], "trip")
    assert [tags_of(row) for row in once] == [tags_of(row) for row in twice]


def test_merging_a_tag_into_itself_changes_nothing() -> None:
    rows = [a_row("-100", tags=("trip",))]
    assert tags_of(merged(rows, ["trip"], "#TRIP")[0]) == {"trip"}


def test_merging_into_nothing_is_refused() -> None:
    with pytest.raises(TagError, match="merge into"):
        merged([a_row("-1", tags=("trip",))], ["trip"], "  ")


def test_merging_does_not_change_the_total_of_the_rows() -> None:
    """Tags move; money does not."""
    rows = a_trip()
    before = sum((row.amount for row in rows), Money.zero())
    after = merged(rows, ["work"], "trip")
    assert sum((row.amount for row in after), Money.zero()) == before


def test_merging_two_overlapping_tags_does_not_double_the_total() -> None:
    rows = [a_row("-210", tags=("trip", "work"))]
    assert report(rows).total == M("-420")
    folded = merged(rows, ["work"], "trip")
    assert report(folded).total == M("-210")
    assert report(folded).is_exclusive
