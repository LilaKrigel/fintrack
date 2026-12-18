"""Tests for merchant normalisation (work package S19).

The build plan asks for three: a grouping table of a hundred real-world
merchant strings, Hebrew and Latin for the same chain, and two genuinely
different merchants with similar names staying apart. The first one
needed deciding what "no false merges" means as an assertion.

**The table is checked twice, in opposite directions.** Every string must
land on the merchant it belongs to - that catches a grouping that is too
timid. And the number of distinct merchants the table produces must equal
the number it was written with - that catches a grouping that is too
eager, which is the failure that matters, because a merge is money moved
quietly from one merchant to another and the totals still add up.

**The strings are chains' public names, not anybody's statement.**
CONTRIBUTING.md allows no real financial data in the repository; a shop
sign is not financial data, and no amount, date or account appears here.

The skeleton is tested for what it cannot do as well as what it can.
`RAMI LEVY` and the same name in Hebrew do not meet, because the vav in
Levy is a consonant and nothing in the letters says so - and that test is
the reason the chain table exists rather than an embarrassment to be
hidden.
"""

from __future__ import annotations

import pytest

from fintrack.core.identity import normalise_merchant_key
from fintrack.core.merchants import (
    ISRAELI_CHAINS,
    MIN_CONTAINMENT,
    Chain,
    MerchantError,
    MerchantIndex,
    Source,
    clean,
    display_of,
    is_code,
    is_noise,
    key_of,
    meaningful_tokens,
    merge_counts,
    resolve_all,
    skeleton,
    squash,
)

RLM = "‏"
LRM = "‎"


# ---------------------------------------------------------------------------
# The grouping table
# ---------------------------------------------------------------------------

BAKERY = key_of("מאפיית הלחם")
"""Written as a call rather than spelled out: a Hebrew letter changes
shape at the end of a word and `key_of` folds it, so the key is not
the text somebody would type."""

GROUPS: dict[str, tuple[str, ...]] = {
    "superpharm": (
        "SUPER-PHARM 042 REHOVOT",
        "SUPERPHARM TLV",
        "Super-Pharm Branch 51",
        "SUPER PHARM  HOLON",
        "סופר פארם רחובות",
        "סופרפארם",
        f"{RLM}סופר פארם{RLM}",
    ),
    "shufersal": (
        "SHUFERSAL DEAL 123",
        "SHUFERSAL",
        "SHUFERSAL EXPRESS TEL AVIV",
        "שופרסל",
        "שופרסל אונליין",
    ),
    "ramilevy": (
        "RAMI LEVY 51",
        "RAMI LEVI HASHIKMA",
        "Rami Levy  Holon",
        "רמי לוי",
        "רמי לוי שיווק",
    ),
    "yochananof": ("YOCHANANOF", "YOCHANANOF 17 ASHDOD", "יוחננוף"),
    "tivtaam": ("TIV TAAM", "TIVTAAM 9", "טיב טעם"),
    "victory": ("VICTORY 320", "ויקטורי"),
    "osherad": ("OSHER AD", "אושר עד"),
    "machsaneihashuk": ("MACHSANEI HASHUK", "מחסני השוק"),
    "landwer": ("CAFE LANDWER 7", "LANDWER", "קפה לנדוור", "לנדוור הרצליה"),
    "aroma": ("AROMA ESPRESSO BAR", "AROMA 88", "ארומה תל אביב", "ארומה"),
    "cofix": ("COFIX", "COFIX 14 JERUSALEM", "קופיקס"),
    "mcdonalds": ("MCDONALDS 404", "MC DONALDS JERUSALEM", "מקדונלדס"),
    "burgerranch": ("BURGER RANCH", "בורגר ראנץ"),
    "paz": ("PAZ 1234", "PAZ", "פז"),
    "delek": ("DELEK 77", "DELEK", "דלק"),
    "sonol": ("SONOL", "SONOL 8 HAIFA", "סונול"),
    "railways": ("ISRAEL RAILWAYS", "RAKEVET ISRAEL", "רכבת ישראל"),
    "ravkav": ("RAV KAV TEL AVIV", "RAVKAV", "רב קו"),
    "cellcom": ("CELLCOM", "CELLCOM LTD", "סלקום"),
    "partner": ("PARTNER", "PARTNER COMMUNICATIONS", "פרטנר"),
    "hot": ("HOT", "הוט"),
    "bezeq": ("BEZEQ", "BEZEK", "בזק"),
    "electric": ("ISRAEL ELECTRIC", "חברת החשמל"),
    "bankleumi": ("BANK LEUMI", "BANK LEUMI 900", "בנק לאומי"),
    "leumicard": ("LEUMI CARD", "LEUMI CARD 4421", "לאומי קארד"),
    "isracard": ("ISRACARD", "ישראכרט"),
    "ikea": ("IKEA NETANYA", "IKEA", "איקאה"),
    "homecenter": ("HOME CENTER", "HOMECENTER RISHON", "הום סנטר"),
    "steimatzky": ("STEIMATZKY", "סטימצקי"),
    "tzometsfarim": ("TZOMET SFARIM", "צומת ספרים"),
    "castro": ("CASTRO 12", "קסטרו"),
    # Merchants nothing knows about, which still have to group with themselves
    # and apart from everything else.
    "shell": ("SHELL 442", "SHELL 517", "SHELL"),
    "maafiyat halehem": ("MAAFIYAT HALEHEM", "Maafiyat Halehem  Bat Yam"),
    BAKERY: ("מאפיית הלחם", "מאפיית הלחם בעמ"),
    "barbunia": ("BARBUNIA TLV", "BARBUNIA"),
    "hot dog stand": ("HOT DOG STAND", "Hot Dog Stand 3"),
    "קפה קפה": ("קפה קפה", "קפה קפה גבעתיים"),
    "ace": ("ACE 12 HOLON", "ACE"),
    "pazyellow": (),
}
"""Written as merchant -> the ways a statement writes it. The empty entry
is removed below; it is a reminder that `PAZ YELLOW` is deliberately not
Paz - see the containment guard."""

del GROUPS["pazyellow"]

TABLE: tuple[tuple[str, str], ...] = tuple(
    (raw, key) for key, raws in GROUPS.items() for raw in raws
)


def test_the_table_is_the_size_the_build_plan_asks_for() -> None:
    assert len(TABLE) >= 100, f"the acceptance criterion wants 100 strings, got {len(TABLE)}"


@pytest.mark.parametrize(("raw", "expected"), TABLE)
def test_every_string_lands_on_its_merchant(raw: str, expected: str) -> None:
    assert MerchantIndex().resolve(raw).key == expected


def test_the_table_makes_no_merchant_it_was_not_given() -> None:
    """The other direction, and the one that catches a false merge.

    Every string landing somewhere sensible is satisfied by a grouping
    that is too timid. Only counting the merchants catches one that is
    too eager, and an over-eager grouping is the dangerous one: the money
    moves between merchants and every total still adds up.
    """
    resolved = resolve_all([raw for raw, _ in TABLE])
    counts = merge_counts(resolved)
    assert set(counts) == set(GROUPS)
    assert counts == {key: len(raws) for key, raws in GROUPS.items()}, (
        "every merchant must have collected exactly the strings written for it"
    )


def test_no_two_merchants_in_the_table_collide() -> None:
    keys = [MerchantIndex().resolve(raws[0]).key for raws in GROUPS.values()]
    assert len(set(keys)) == len(GROUPS)


# ---------------------------------------------------------------------------
# Hebrew and Latin for one chain
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("chain", ISRAELI_CHAINS, ids=lambda chain: chain.key)
def test_every_spelling_of_a_chain_resolves_to_it(chain: Chain) -> None:
    index = MerchantIndex()
    for spelling in chain.spellings:
        resolution = index.resolve(spelling)
        assert resolution.key == chain.key, spelling
        assert resolution.display == chain.display
        assert resolution.source is Source.CHAIN


def test_a_chain_is_found_across_scripts_through_the_table_not_the_letters() -> None:
    index = MerchantIndex()
    latin = index.resolve("SUPER-PHARM 042 REHOVOT")
    hebrew = index.resolve("סופר פארם רחובות")
    assert latin.key == hebrew.key == "superpharm"
    assert latin.source is hebrew.source is Source.CHAIN


def test_the_display_name_is_the_chain_s_own_whichever_script_was_read() -> None:
    index = MerchantIndex()
    assert index.resolve("סופרפארם").display == "Super-Pharm"
    assert index.resolve("superpharm 12").display == "Super-Pharm"


# ---------------------------------------------------------------------------
# Not merging
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("one", "other"),
    [
        ("BANK LEUMI", "LEUMI CARD"),
        ("קפה קפה", "קפה לנדוור"),
        ("HOT", "HOT DOG STAND"),
        ("MAAFIYAT HALEHEM", "מאפיית הלחם"),
        ("ACE", "PALACE TICKETS"),
        ("AROMA", "AROMATHERAPY CENTER"),
    ],
)
def test_two_different_merchants_stay_two(one: str, other: str) -> None:
    index = MerchantIndex()
    assert index.resolve(one).key != index.resolve(other).key


def test_the_longest_chain_name_wins() -> None:
    """`LEUMI CARD` contains `leumi` and so does `BANK LEUMI`; the card
    company is not the bank."""
    assert MerchantIndex().resolve("LEUMI CARD 4421").key == "leumicard"


def test_a_short_chain_name_never_matches_inside_a_longer_one() -> None:
    """`PAZ` is three letters, so it has to be the whole name."""
    index = MerchantIndex()
    assert index.resolve("PAZ").key == "paz"
    assert index.resolve("PAZ YELLOW").key == "paz yellow"
    assert index.resolve("PAZ YELLOW").source is Source.TEXT


def test_a_chain_is_found_by_its_words_inside_a_longer_name() -> None:
    assert len(squash("aroma")) >= MIN_CONTAINMENT
    assert MerchantIndex().resolve("AROMA ESPRESSO BAR").key == "aroma"


def test_a_chain_is_not_found_inside_a_word_that_merely_starts_with_it() -> None:
    """The reason matching is on whole words. `AROMATHERAPY` begins with
    the five letters of `AROMA` and is a different shop, and a substring
    rule cannot tell the two apart - so a glued-up spelling has to be
    listed as a spelling instead of being guessed at."""
    index = MerchantIndex()
    assert index.resolve("AROMATHERAPY CENTER").key != "aroma"
    assert index.resolve("SUPERPHARMONLINE").key == "superpharmonline"
    assert index.resolve("SUPERPHARM ONLINE").key == "superpharm"


def test_a_chain_s_words_have_to_be_next_to_each_other() -> None:
    """`SUPER FOOD PHARM` holds both of Super-Pharm's words and is not
    Super-Pharm. A rule that only asked whether the words were present
    would merge it."""
    assert MerchantIndex().resolve("SUPER FOOD PHARM").key == "super food pharm"


def test_the_longer_chain_name_wins_when_both_would_match() -> None:
    """Built on purpose, because the shipped table has no chain whose
    name contains another's - and the day it does, this is the rule."""
    chains = (
        Chain("alpha", "Alpha", ("ALPHA BETA",)),
        Chain("alphabetagamma", "Alpha Beta Gamma", ("ALPHA BETA GAMMA",)),
    )
    # Not an exact match of either name, or the exact lookup would
    # answer first and the ordering would never be consulted.
    index = MerchantIndex(chains=chains)
    assert index.resolve("ALPHA BETA GAMMA DELTA").key == "alphabetagamma"


def test_two_unknown_merchants_that_differ_only_by_city_still_differ() -> None:
    """The city is dropped from the name, not from the comparison: what
    is left has to be different, and here it is."""
    index = MerchantIndex()
    assert index.resolve("MAKOLET HASHKED HAIFA").key != index.resolve("MAKOLET HAROSH").key


# ---------------------------------------------------------------------------
# Cleaning
# ---------------------------------------------------------------------------


def test_direction_marks_are_removed() -> None:
    assert clean(f"{RLM}שופרסל{LRM}") == "שופרסל"


def test_a_direction_mark_inside_a_word_does_not_split_it() -> None:
    """At the edges a mark could be dropped or turned into a space and
    nobody would see the difference. In the middle of a word the two
    answers are `barbunia` and `bar bunia`, which are two merchants."""
    assert clean(f"BAR{RLM}BUNIA") == "barbunia"


def test_vowel_points_are_removed() -> None:
    assert clean("שׁוּפֶרְסָל") == clean("שופרסל")


def test_a_final_letter_is_the_same_letter() -> None:
    assert clean("פארם") == clean("פארמ")


def test_punctuation_becomes_a_space_but_an_ampersand_survives() -> None:
    assert clean("SUPER-PHARM") == "super pharm"
    assert clean("M&S FOOD") == "m&s food"


def test_case_and_whitespace_are_folded() -> None:
    assert clean("  Cafe\tLANDWER\n") == "cafe landwer"


@pytest.mark.parametrize("token", ["042", "7", "t12", "12a", "1234567"])
def test_a_branch_code_is_a_code(token: str) -> None:
    assert is_code(token)


def test_a_long_terminal_number_is_still_a_code() -> None:
    """Short mixed codes are caught by their length; a seven-digit
    terminal number is caught only by being all digits."""
    assert is_code("1234567")
    assert MerchantIndex().resolve("SHUFERSAL 1234567").key == "shufersal"


@pytest.mark.parametrize("token", ["7eleven", "superpharm", "landwer"])
def test_a_name_with_a_digit_in_it_is_not_a_code(token: str) -> None:
    assert not is_code(token)


@pytest.mark.parametrize("word", ["ltd", "בעמ", "סניף", "haifa", "visa", "x"])
def test_noise_is_noise(word: str) -> None:
    """Cleaned first, because `is_noise` reads tokens that have already
    been through `clean` - a Hebrew word ends in a letter of a different
    shape and the noise lists hold the folded form."""
    assert is_noise(clean(word))


def test_a_two_word_city_is_removed_as_a_phrase() -> None:
    """Neither `tel` nor `aviv` is a city on its own, so this has to
    happen while the words are still next to each other."""
    assert meaningful_tokens("CAFE LANDWER TEL AVIV") == ["cafe", "landwer"]


def test_a_city_at_either_end_is_removed() -> None:
    assert meaningful_tokens("HAIFA LANDWER") == ["landwer"]
    assert meaningful_tokens("LANDWER HAIFA") == ["landwer"]


def test_a_merchant_that_is_nothing_but_noise_keeps_its_words() -> None:
    """A row called only by its city is still better than a row called
    nothing, and calling it nothing would merge every such row into one."""
    assert meaningful_tokens("HAIFA") == ["haifa"]
    assert key_of("042") == "042"


def test_the_grouping_key_drops_digits_where_the_identity_key_keeps_them() -> None:
    """The two questions are "is this the same row" and "is this the same
    shop", and `core/identity.py` says so in its own docstring."""
    assert normalise_merchant_key("SHELL 442") != normalise_merchant_key("SHELL 517")
    assert key_of("SHELL 442") == key_of("SHELL 517") == "shell"


def test_the_display_name_capitalises_latin_and_leaves_hebrew_alone() -> None:
    assert display_of("CAFE LANDWER 7") == "Cafe Landwer"
    assert display_of("שופרסל 12") == "שופרסל"


# ---------------------------------------------------------------------------
# Aliases - what a correction teaches
# ---------------------------------------------------------------------------


def test_a_correction_is_remembered() -> None:
    index = MerchantIndex()
    assert index.resolve("PAZ YELLOW").source is Source.TEXT
    index.teach("PAZ YELLOW", "paz", display="Paz")
    resolution = index.resolve("PAZ YELLOW")
    assert resolution.key == "paz"
    assert resolution.display == "Paz"
    assert resolution.source is Source.ALIAS


def test_a_correction_covers_another_branch_of_the_same_shop() -> None:
    """Taught by key, not by the exact string: otherwise a correction
    would be a note about one row rather than a rule about a shop."""
    index = MerchantIndex()
    index.teach("MAKOLET HASHKED 12 HAIFA", "makolet")
    assert index.resolve("MAKOLET HASHKED 88 HOLON").key == "makolet"


def test_a_correction_beats_the_chain_table() -> None:
    """Somebody who says this is not Super-Pharm knows more than a table
    written a year ago.

    It covers the other branches too, because a correction is taught by
    key and the branch number is not part of the key. That is the same
    property as the test above and it is worth stating here as well: a
    correction that beat the table for one branch and lost to it for the
    next would be the worst of both.
    """
    index = MerchantIndex()
    index.teach("SUPER-PHARM 042", "pharmacy")
    assert index.resolve("SUPER-PHARM 042").key == "pharmacy"
    assert index.resolve("SUPER-PHARM 051").key == "pharmacy"
    assert index.resolve("SHUFERSAL").key == "shufersal", "nothing else moved"


def test_a_correction_can_be_taken_back() -> None:
    index = MerchantIndex()
    index.teach("COFIX", "coffee")
    index.forget("COFIX")
    assert index.resolve("COFIX").key == "cofix"


def test_a_correction_needs_somewhere_to_point() -> None:
    with pytest.raises(MerchantError, match="needs a merchant"):
        MerchantIndex().teach("COFIX", "")


# ---------------------------------------------------------------------------
# The skeleton - offered, never applied
# ---------------------------------------------------------------------------


def test_the_skeleton_crosses_scripts_where_it_can() -> None:
    assert skeleton("SHUFERSAL") == skeleton("שופרסל")
    assert skeleton("SUPER-PHARM") == skeleton("סופר פארם")
    assert skeleton("CASTRO") == skeleton("קסטרו")


def test_the_skeleton_fails_on_a_consonantal_vav_and_that_is_why_it_only_suggests() -> None:
    """`לוי` is Levy and the vav is a consonant; in `סופר` the same letter
    is a vowel. Nothing in the letters says which, so the skeleton is
    wrong here - and a module that merged on it would be wrong quietly."""
    assert skeleton("RAMI LEVY") != skeleton("רמי לוי")
    assert MerchantIndex().resolve("רמי לוי").key == "ramilevy", "the table knows"


def test_a_misspelling_is_offered_rather_than_applied() -> None:
    index = MerchantIndex()
    assert index.resolve("SHOPERSAL").key == "shopersal", "nothing was merged"
    offered = index.suggest("SHOPERSAL")
    assert [item.key for item in offered] == ["shufersal"]
    assert "SHUFERSAL" in offered[0].reason


def test_confirming_a_suggestion_is_what_teaches_it() -> None:
    index = MerchantIndex()
    offer = index.suggest("SHOPERSAL")[0]
    index.teach("SHOPERSAL", offer.key, display=offer.display)
    assert index.resolve("SHOPERSAL").key == "shufersal"


def test_a_name_too_short_to_be_distinctive_suggests_nothing() -> None:
    """Two letters match half the world once the vowels are gone, so the
    guard refuses before the comparison rather than offering noise."""
    noisy = (Chain("tot", "Tot", ("TOT",)), Chain("tit", "Tit", ("TIT",)))
    index = MerchantIndex(chains=noisy)
    assert index.suggest("TAT") == []
    assert MerchantIndex().suggest("AB") == []


def test_a_suggestion_list_is_bounded() -> None:
    crowd = (
        Chain("totalmart", "Total Mart", ("TOTAL MART",)),
        Chain("titlemirt", "Title Mirt", ("TITLE MIRT",)),
        Chain("tutulmort", "Tutul Mort", ("TUTUL MORT",)),
    )
    index = MerchantIndex(chains=crowd)
    assert len(index.suggest("TETEL MERET")) == 3, "all three share one skeleton"
    assert len(index.suggest("TETEL MERET", limit=1)) == 1


def test_a_merchant_does_not_suggest_itself() -> None:
    assert MerchantIndex().suggest("SHUFERSAL") == []


# ---------------------------------------------------------------------------
# The index itself
# ---------------------------------------------------------------------------


def test_a_chain_key_is_one_word() -> None:
    with pytest.raises(MerchantError, match="one word"):
        Chain("two words", "Two Words", ("TWO WORDS",))


def test_a_chain_needs_something_to_match() -> None:
    with pytest.raises(MerchantError, match="no spellings"):
        Chain("empty", "Empty", ())


def test_two_chains_cannot_share_a_key() -> None:
    twice = (Chain("a", "A", ("AAAAA",)), Chain("a", "A again", ("BBBBB",)))
    with pytest.raises(MerchantError, match="share the key"):
        MerchantIndex(chains=twice)


def test_an_index_can_be_built_with_no_chains_at_all() -> None:
    index = MerchantIndex(chains=())
    assert index.resolve("SUPER-PHARM 042").key == "super pharm"
    assert index.resolve("SUPER-PHARM 042").source is Source.TEXT


def test_grouping_returns_the_names_under_their_merchant() -> None:
    grouped = MerchantIndex().group(["SUPERPHARM 1", "סופר פארם", "COFIX"])
    assert sorted(grouped) == ["cofix", "superpharm"]
    assert len(grouped["superpharm"]) == 2


def test_resolving_is_deterministic() -> None:
    index = MerchantIndex()
    once = [index.resolve(raw) for raw, _ in TABLE]
    twice = [index.resolve(raw) for raw, _ in TABLE]
    assert once == twice


def test_a_resolution_says_whether_anything_knew_the_name() -> None:
    index = MerchantIndex()
    assert index.resolve("COFIX").is_known
    assert not index.resolve("BARBUNIA").is_known


def test_a_resolution_says_what_matched() -> None:
    """The detail pane's "why this merchant"."""
    assert MerchantIndex().resolve("SUPER-PHARM ONLINE 12").matched == "super pharm"
