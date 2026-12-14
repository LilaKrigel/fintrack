"""Tests for fintrack.core.money (work package S02)."""

from __future__ import annotations

from decimal import Decimal

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from fintrack.core.money import Money, MoneyError

# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "agorot"),
    [
        ("0", 0),
        ("1", 100),
        ("1.5", 150),
        ("1.50", 150),
        ("1234.50", 123450),
        ("1,234.50", 123450),
        ("1,234,567.89", 123456789),
        ("0.01", 1),
        ("0.99", 99),
        (".5", 50),
        ("12.", 1200),
        # negatives, both conventions
        ("-1,234.50", -123450),
        ("(1,234.50)", -123450),
        ("1,234.50-", -123450),
        ("-0.01", -1),
        ("+1,234.50", 123450),
        # currency decoration
        ("₪1,234.50", 123450),
        ("1,234.50 ₪", 123450),
        ("-₪1,234.50", -123450),
        ("₪ 1,234.50", 123450),
        ("1234.50 ILS", 123450),
        ('1234.50 ש"ח', 123450),
        # whitespace, including the non-breaking space spreadsheets emit
        ("  1,234.50  ", 123450),
        ("1 234.50", 123450),
        ("1\u00a0234.50", 123450),  # non-breaking space
    ],
)
def test_parse_the_formats_statements_actually_use(text: str, agorot: int) -> None:
    assert Money.parse(text).agorot == agorot


def test_parse_strips_invisible_bidi_marks() -> None:
    """Hebrew exports are full of these. They are invisible and they break
    naive parsing, which is exactly the kind of bug that is never noticed."""
    assert Money.parse("\u200f-1,234.50\u200e").agorot == -123450
    assert Money.parse("\u2066₪250.00\u2069").agorot == 25000


def test_parse_with_european_separators() -> None:
    """1.234,50 and 1,234.50 are the same amount written two ways. The
    template says which, because guessing is a factor-of-1000 error."""
    assert Money.parse("1.234,50", decimal_sep=",", thousands_sep=".").agorot == 123450
    assert Money.parse("1234,50", decimal_sep=",", thousands_sep=".").agorot == 123450


def test_the_same_text_means_different_things_under_different_separators() -> None:
    assert Money.parse("1.234").agorot == 123
    assert Money.parse("1.234", decimal_sep=",", thousands_sep=".").agorot == 123400


@pytest.mark.parametrize(
    "text", ["", "   ", "₪", "abc", "1.2.3", "--5", "1,2,3.4.5", "N/A", "-", "(5", "5)"]
)
def test_rubbish_is_refused(text: str) -> None:
    with pytest.raises((MoneyError, ValueError)):
        Money.parse(text)


def test_parse_rejects_non_strings() -> None:
    with pytest.raises(TypeError):
        Money.parse(123)  # type: ignore[arg-type]


def test_identical_separators_are_refused() -> None:
    with pytest.raises(ValueError, match="must differ"):
        Money.parse("1.5", decimal_sep=".", thousands_sep=".")


def test_more_than_two_decimals_rounds_half_to_even() -> None:
    assert Money.parse("1.005").agorot == 100
    assert Money.parse("1.015").agorot == 102
    assert Money.parse("1.004").agorot == 100
    assert Money.parse("1.006").agorot == 101


# ---------------------------------------------------------------------------
# Construction and conversion
# ---------------------------------------------------------------------------


def test_from_decimal() -> None:
    assert Money.from_decimal(Decimal("12.34")).agorot == 1234
    assert Money.from_decimal(Decimal("-12.34")).agorot == -1234


def test_to_decimal_round_trips() -> None:
    for agorot in (0, 1, -1, 123450, -999999):
        assert Money.from_decimal(Money.from_agorot(agorot).to_decimal()).agorot == agorot


def test_money_requires_whole_agorot() -> None:
    with pytest.raises(TypeError):
        Money(12.5)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        Money(True)  # type: ignore[arg-type]


def test_from_decimal_rejects_floats() -> None:
    with pytest.raises(TypeError):
        Money.from_decimal(12.34)  # type: ignore[arg-type]


def test_money_is_immutable() -> None:
    amount = Money.from_agorot(100)
    with pytest.raises(AttributeError):
        amount._agorot = 200  # type: ignore[misc]


# ---------------------------------------------------------------------------
# Arithmetic
# ---------------------------------------------------------------------------


def test_the_classic_floating_point_failure_does_not_happen() -> None:
    """0.1 + 0.2 == 0.30000000000000004 in floats. Not here."""
    assert Money.parse("0.1") + Money.parse("0.2") == Money.parse("0.3")


def test_adding_a_thousand_tenths_is_exact() -> None:
    total = Money.zero()
    for _ in range(1000):
        total += Money.parse("0.10")
    assert total == Money.parse("100.00")


def test_arithmetic() -> None:
    a, b = Money.from_agorot(1000), Money.from_agorot(250)
    assert (a + b).agorot == 1250
    assert (a - b).agorot == 750
    assert (-a).agorot == -1000
    assert abs(Money.from_agorot(-1000)).agorot == 1000
    assert (a * 3).agorot == 3000
    assert (3 * a).agorot == 3000


def test_multiplying_by_a_float_is_refused() -> None:
    """The acceptance criterion: a float must not get in by the back door."""
    with pytest.raises(TypeError):
        Money.from_agorot(100) * 1.5  # type: ignore[operator]
    with pytest.raises(TypeError):
        Money.from_agorot(100) * Decimal("1.5")  # type: ignore[operator]


def test_adding_a_bare_number_is_refused() -> None:
    with pytest.raises(TypeError):
        Money.from_agorot(100) + 100  # type: ignore[operator]


def test_comparison_and_ordering() -> None:
    assert Money.from_agorot(100) < Money.from_agorot(200)
    assert Money.from_agorot(200) >= Money.from_agorot(200)
    assert Money.from_agorot(-100) < Money.zero()
    assert sorted([Money.from_agorot(5), Money.from_agorot(-5), Money.zero()]) == [
        Money.from_agorot(-5),
        Money.zero(),
        Money.from_agorot(5),
    ]


def test_equality_and_hashing() -> None:
    assert Money.from_agorot(100) == Money.from_agorot(100)
    assert Money.from_agorot(100) != 100
    assert len({Money.from_agorot(100), Money.from_agorot(100)}) == 1


def test_truthiness_follows_zero() -> None:
    assert not Money.zero()
    assert Money.from_agorot(1)
    assert Money.from_agorot(-1)


def test_percent_of() -> None:
    assert Money.from_agorot(2500).percent_of(Money.from_agorot(10000)) == Decimal(25)
    with pytest.raises(ZeroDivisionError):
        Money.from_agorot(100).percent_of(Money.zero())


# ---------------------------------------------------------------------------
# Splitting - the part that must lose nothing
# ---------------------------------------------------------------------------


def test_splitting_an_odd_amount_three_ways_loses_nothing() -> None:
    parts = Money.parse("100.01").split_evenly(3)
    assert sum(p.agorot for p in parts) == 10001
    assert [p.agorot for p in parts] == [3334, 3334, 3333]


def test_split_by_weight() -> None:
    parts = Money.parse("100.00").split([1, 3])
    assert [p.agorot for p in parts] == [2500, 7500]


def test_splitting_a_negative_amount_loses_nothing() -> None:
    parts = Money.parse("-100.01").split_evenly(3)
    assert sum(p.agorot for p in parts) == -10001
    assert all(p.is_negative for p in parts)


def test_split_is_deterministic() -> None:
    first = Money.parse("10.00").split([1, 1, 1, 1, 1, 1, 7])
    second = Money.parse("10.00").split([1, 1, 1, 1, 1, 1, 7])
    assert first == second


def test_the_remainder_goes_to_the_largest_weights() -> None:
    parts = Money.from_agorot(10).split([1, 1, 8])
    assert sum(p.agorot for p in parts) == 10
    assert parts[2].agorot == 8


@given(
    agorot=st.integers(min_value=-10_000_000, max_value=10_000_000),
    weights=st.lists(st.integers(min_value=0, max_value=1000), min_size=1, max_size=12).filter(
        lambda ws: sum(ws) > 0
    ),
)
@settings(max_examples=2000, deadline=None)
def test_split_always_sums_back_exactly(agorot: int, weights: list[int]) -> None:
    """The acceptance criterion, as a property over thousands of cases."""
    amount = Money.from_agorot(agorot)
    parts = amount.split(weights)
    assert len(parts) == len(weights)
    assert sum(p.agorot for p in parts) == agorot


@given(
    agorot=st.integers(min_value=-1_000_000, max_value=1_000_000),
    parts=st.integers(min_value=1, max_value=50),
)
@settings(max_examples=500, deadline=None)
def test_even_split_always_sums_back_exactly(agorot: int, parts: int) -> None:
    pieces = Money.from_agorot(agorot).split_evenly(parts)
    assert sum(p.agorot for p in pieces) == agorot
    # No two pieces differ by more than one agora.
    assert max(p.agorot for p in pieces) - min(p.agorot for p in pieces) <= 1


def test_percentage_allocation_sums_back_exactly() -> None:
    """A pharmacy receipt split across three categories by percentage."""
    parts = Money.parse("100.01").allocate_percentages(
        [Decimal("33.33"), Decimal("33.33"), Decimal("33.34")]
    )
    assert sum(p.agorot for p in parts) == 10001


def test_percentages_must_total_one_hundred() -> None:
    with pytest.raises(ValueError, match="must total 100"):
        Money.parse("100.00").allocate_percentages([Decimal(50), Decimal(40)])


@pytest.mark.parametrize("weights", [[], [0], [0, 0], [-1, 2]])
def test_invalid_weights_are_refused(weights: list[int]) -> None:
    with pytest.raises(ValueError):
        Money.from_agorot(100).split(weights)


def test_weights_must_be_whole_numbers() -> None:
    with pytest.raises(TypeError):
        Money.from_agorot(100).split([1.5, 1.5])  # type: ignore[list-item]


@pytest.mark.parametrize("parts", [0, -1])
def test_split_evenly_needs_a_positive_count(parts: int) -> None:
    with pytest.raises(ValueError):
        Money.from_agorot(100).split_evenly(parts)


# ---------------------------------------------------------------------------
# Display
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("agorot", "expected"),
    [
        (123450, "₪1,234.50"),
        (-123450, "-₪1,234.50"),
        (0, "₪0.00"),
        (5, "₪0.05"),
        (-5, "-₪0.05"),
        (100000000, "₪1,000,000.00"),
    ],
)
def test_formatting(agorot: int, expected: str) -> None:
    assert Money.from_agorot(agorot).format() == expected


def test_formatting_options() -> None:
    amount = Money.from_agorot(123450)
    assert amount.format(sign="always") == "+₪1,234.50"
    assert Money.from_agorot(-123450).format(sign="never") == "₪1,234.50"
    assert amount.format(group=False) == "₪1234.50"
    assert amount.format(currency="USD") == "$1,234.50"
    assert amount.format(currency="CHF").startswith("CHF")


def test_repr_round_trips() -> None:
    amount = Money.from_agorot(-4242)
    assert eval(repr(amount)) == amount


@given(agorot=st.integers(min_value=-(10**12), max_value=10**12))
@settings(max_examples=300, deadline=None)
def test_formatting_can_always_be_parsed_back(agorot: int) -> None:
    amount = Money.from_agorot(agorot)
    assert Money.parse(amount.format()) == amount
