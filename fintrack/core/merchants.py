"""One merchant out of the many ways a statement writes its name.

`SUPER-PHARM 042 REHOVOT`, `SUPERPHARM TLV`, `סופר פארם רחובות` and
`סופרפארם` are one shop, and a report that shows them as four is a report
nobody can read. This module decides which of them are the same merchant.

**Grouping is not identity.** `core/identity.py` deliberately keeps the
digits, because `SHELL 442` and `SHELL 517` are two different purchases and
folding them together there would lose one of them for ever. Here the digits
go, because for a report they are two visits to the same petrol company.
Two jobs, two answers, and neither one is allowed to be used for the other.

**Nothing merges across scripts without evidence.** The tempting trick is a
transliteration skeleton - drop the vowels, map the letters, compare what is
left - and it does make `סופר פארם` meet `SUPER-PHARM`. It also merges
`LEVY` with `LIMA`, and splits `רמי לוי` from `RAMI LEVY`: the vav in
`לוי` is a consonant and the vav in `סופר` is a vowel, and nothing in the
letters says which. A wrong merge is money quietly moved between merchants
and it is invisible: the number still adds up. So a cross-script merge needs
one of exactly two pieces of evidence:

* a **chain** - a name this module is told about, with its spellings; or
* an **alias** - a correction somebody made, which is remembered.

The skeleton is still here, but only to *suggest*. `suggest()` offers
candidates for a person to confirm, and confirming teaches an alias. Nothing
it returns is ever applied on its own.

**Everything else is text tidying**, and it is conservative in one specific
way: a token is only dropped as noise while something meaningful survives.
`מכולת חיפה` keeps Haifa if Haifa is all there is, because a merchant called
nothing at all is worse than a merchant called by its city.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Final

BIDI_MARKS: Final = "‎‏‪‫‬‭‮⁦⁧⁨⁩"
"""The invisible direction marks a Hebrew export is full of."""

_FINALS: Final = "ךםןףץ"
_REGULARS: Final = "כמנפצ"
FINAL_FORMS: Final = dict(zip(_FINALS, _REGULARS, strict=True))
"""Folded, because a letter changes shape at the end of a word and
`סופר פארם` has to meet `סופרפארם` once the space is gone."""

MIN_CONTAINMENT: Final = 5
"""How long a chain's name must be before it may match part of a longer
one. Below it, the name has to be the whole thing: `PAZ` is the petrol
company and `PAZ YELLOW` is not, `HOT` is the cable company and `HOT DOG
STAND` is not."""

MIN_SUGGESTION: Final = 4
"""A skeleton shorter than this suggests everything, which is no help."""


class Source(StrEnum):
    """What decided this merchant, for the detail pane to say out loud."""

    ALIAS = "alias"
    """Somebody corrected it once and this is that correction."""

    CHAIN = "chain"
    """A name this module knows, with its spellings."""

    TEXT = "text"
    """Nothing knew it; this is the cleaned-up text itself."""


class MerchantError(ValueError):
    """A merchant name that cannot be used as given."""


# ---------------------------------------------------------------------------
# Cleaning
# ---------------------------------------------------------------------------


_PUNCTUATION_KEPT: Final = frozenset({"&"})
"""`M&S` is a name. Everything else that is not a letter or a digit becomes
a space, including the hyphen in `SUPER-PHARM`."""


def clean(raw: str) -> str:
    """Tidy the text without deciding anything about it.

    Unicode normal form, no direction marks, no vowel points, Hebrew final
    letters folded, punctuation turned into spaces, whitespace collapsed,
    case folded.
    """
    text = unicodedata.normalize("NFKC", raw)
    text = text.translate({ord(mark): None for mark in BIDI_MARKS})
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Mn")
    text = "".join(FINAL_FORMS.get(ch, ch) for ch in text)
    text = "".join(ch if ch.isalnum() or ch in _PUNCTUATION_KEPT else " " for ch in text)
    return " ".join(text.split()).casefold()


def is_code(token: str) -> bool:
    """A branch or terminal code rather than part of the name.

    All digits, or a short mix of letters and digits like `t042` - but not a
    name that happens to contain a digit, such as `7eleven`, where the
    letters are most of it.
    """
    if not token:
        return False
    if token.isdigit():
        return True
    digits = sum(ch.isdigit() for ch in token)
    return digits > 0 and len(token) <= 4


# ---------------------------------------------------------------------------
# Noise
# ---------------------------------------------------------------------------

_CITY_NAMES: Final = (
    "tel aviv",
    "telaviv",
    "tlv",
    "jerusalem",
    "haifa",
    "rehovot",
    "netanya",
    "beer sheva",
    "beersheva",
    "ramat gan",
    "ramatgan",
    "herzliya",
    "hertzliya",
    "petah tikva",
    "petach tikva",
    "rishon lezion",
    "rishon",
    "ashdod",
    "ashkelon",
    "eilat",
    "holon",
    "bat yam",
    "modiin",
    "raanana",
    "kfar saba",
    "bnei brak",
    "givatayim",
    "hod hasharon",
    "nahariya",
    "tiberias",
    "afula",
    "hadera",
    "תל אביב",
    "ירושלים",
    "חיפה",
    "רחובות",
    "נתניה",
    "באר שבע",
    "רמת גן",
    "הרצליה",
    "פתח תקווה",
    "ראשון לציון",
    "אשדוד",
    "אשקלון",
    "אילת",
    "חולון",
    "בת ים",
    "מודיעין",
    "רעננה",
    "כפר סבא",
    "בני ברק",
    "גבעתיים",
    "הוד השרון",
    "נהריה",
    "טבריה",
    "עפולה",
    "חדרה",
)

_BRANCH_WORDS: Final = (
    "branch",
    "store",
    "shop",
    "fil",
    "filial",
    "kiosk",
    "סניף",
    "חנות",
    "קיוסק",
)

_LEGAL_SUFFIXES: Final = (
    "ltd",
    "limited",
    "inc",
    "llc",
    "plc",
    "co",
    "corp",
    "gmbh",
    "sa",
    "bv",
    "בעמ",
    "חברה",
    "שותפות",
)

_PAYMENT_NOISE: Final = (
    "visa",
    "mastercard",
    "amex",
    "pos",
    "nfc",
    "emv",
    "terminal",
    "כרטיס",
    "תשלום",
    "תשלומים",
    "עסקה",
    "חיוב",
    "אשראי",
)

CITIES: Final = frozenset(clean(name) for name in _CITY_NAMES)
"""Where the branch is, which is not which merchant it is. Cleaned at
import: a Hebrew name is written with its final letters and `clean` folds
them, so a set of raw spellings would never match anything."""

BRANCH_WORDS: Final = frozenset(clean(word) for word in _BRANCH_WORDS)
LEGAL_SUFFIXES: Final = frozenset(clean(word) for word in _LEGAL_SUFFIXES)
PAYMENT_NOISE: Final = frozenset(clean(word) for word in _PAYMENT_NOISE)
"""What the terminal wrote about itself rather than about the shop."""

NOISE_WORDS: Final = BRANCH_WORDS | LEGAL_SUFFIXES | PAYMENT_NOISE


def _drop_city_phrases(text: str) -> str:
    """Remove the multi-word cities before the text becomes tokens.

    `tel aviv` is two tokens and neither is a city on its own, so this has
    to happen while the words are still next to each other.
    """
    for city in sorted(CITIES, key=len, reverse=True):
        if " " not in city:
            continue
        text = text.replace(f" {city} ", " ")
        for edge in (f"{city} ", f" {city}"):
            if text.startswith(edge) or text.endswith(edge):
                text = text.replace(edge, " ", 1)
    return " ".join(text.split())


def is_noise(token: str) -> bool:
    """Whether a token says something about the shop or about the branch.

    Takes a token that has already been through `clean`, which is where
    the noise lists come from too: a Hebrew word ends in a letter of a
    different shape, and comparing a raw word against a folded list
    would quietly match nothing.
    """
    return token in NOISE_WORDS or token in CITIES or is_code(token) or len(token) == 1


def meaningful_tokens(raw: str) -> list[str]:
    """The words that say which merchant this is.

    Noise is only dropped while something survives it: a row whose entire
    description is a city or a terminal number still has to be called
    something, and calling it nothing would merge every such row into one.
    """
    text = _drop_city_phrases(clean(raw))
    tokens = text.split()
    kept = [token for token in tokens if not is_noise(token)]
    return kept or tokens


def key_of(raw: str) -> str:
    """The grouping key for text nothing else recognises.

    Not the identity key: `core/identity.py` keeps the digits on purpose and
    this drops them, because the two questions are "is this the same row"
    and "is this the same shop".
    """
    return " ".join(meaningful_tokens(raw))


def squash(key: str) -> str:
    return key.replace(" ", "")


def display_of(raw: str) -> str:
    """What to show somebody, in the script it was written in.

    Latin words are capitalised because statements shout; Hebrew has no case
    and is left exactly as it was.
    """
    words = meaningful_tokens(raw)
    return " ".join(word.capitalize() if word.isascii() else word for word in words)


# ---------------------------------------------------------------------------
# The skeleton - for suggesting, never for deciding
# ---------------------------------------------------------------------------

_LATIN_DIGRAPHS: Final = (("sh", "$"), ("ch", "k"), ("ts", "C"), ("tz", "C"), ("ph", "p"))
"""Two sounds Hebrew spells with one letter. The replacements are
characters no casefolded name can contain, so they survive the letter
mapping below instead of being folded into something else."""

_MARKS: Final = {"$": "$", "C": "C"}

_LATIN_SOUNDS: Final = {
    "b": "b",
    "v": "b",
    "w": "b",
    "p": "p",
    "f": "p",
    "k": "k",
    "c": "k",
    "q": "k",
    "g": "g",
    "d": "d",
    "t": "t",
    "s": "s",
    "z": "z",
    "l": "l",
    "m": "m",
    "n": "n",
    "r": "r",
    "j": "y",
    **_MARKS,
}
"""Latin letters folded onto the sound Hebrew spells with one letter."""

_HEBREW_LETTERS: Final = "בפכקחגדתטסשצזלמנר"
_HEBREW_SOUNDS: Final = "bpkkkgdtts$Czlmnr"

_CONSONANTS: Final = {
    **_LATIN_SOUNDS,
    **dict(zip(_HEBREW_LETTERS, _HEBREW_SOUNDS, strict=True)),
}
"""Vav and yod are missing on purpose: each is a consonant in one word
and a vowel in the next, and a skeleton that guessed would be a skeleton
that merged two merchants. They are dropped, which is what makes this a
suggestion and not an answer."""


def skeleton(raw: str) -> str:
    """A rough cross-script shape of a name, for offering candidates.

    Lossy by design and never applied on its own: see the module docstring.
    """
    text = squash(key_of(raw))
    for digraph, replacement in _LATIN_DIGRAPHS:
        text = text.replace(digraph, replacement)
    return "".join(_CONSONANTS.get(ch, "") for ch in text)


# ---------------------------------------------------------------------------
# Chains
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Chain:
    """A merchant that writes its name several ways."""

    key: str
    display: str
    spellings: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.key or " " in self.key:
            raise MerchantError(f"a chain key is one word, got {self.key!r}")
        if not self.spellings:
            raise MerchantError(f"chain {self.key} has no spellings to match")

    @property
    def keys(self) -> tuple[str, ...]:
        return tuple(key_of(spelling) for spelling in self.spellings)


ISRAELI_CHAINS: Final[tuple[Chain, ...]] = (
    Chain(
        "superpharm",
        "Super-Pharm",
        ("SUPER-PHARM", "SUPERPHARM", "סופר פארם", "סופרפארם"),
    ),
    Chain("shufersal", "Shufersal", ("SHUFERSAL", "שופרסל")),
    Chain("ramilevy", "Rami Levy", ("RAMI LEVY", "RAMI LEVI", "רמי לוי")),
    Chain("yochananof", "Yochananof", ("YOCHANANOF", "יוחננוף")),
    Chain("tivtaam", "Tiv Taam", ("TIV TAAM", "TIVTAAM", "טיב טעם")),
    Chain("victory", "Victory", ("VICTORY", "ויקטורי")),
    Chain("osherad", "Osher Ad", ("OSHER AD", "אושר עד")),
    Chain("machsaneihashuk", "Machsanei HaShuk", ("MACHSANEI HASHUK", "מחסני השוק")),
    Chain("landwer", "Landwer", ("CAFE LANDWER", "LANDWER", "קפה לנדוור", "לנדוור")),
    Chain("aroma", "Aroma", ("AROMA", "ארומה")),
    Chain("cofix", "Cofix", ("COFIX", "קופיקס")),
    Chain("mcdonalds", "McDonald's", ("MCDONALDS", "MC DONALDS", "מקדונלדס")),
    Chain("burgerranch", "Burger Ranch", ("BURGER RANCH", "בורגר ראנץ")),
    Chain("paz", "Paz", ("PAZ", "פז")),
    Chain("delek", "Delek", ("DELEK", "דלק")),
    Chain("sonol", "Sonol", ("SONOL", "סונול")),
    Chain("railways", "Israel Railways", ("ISRAEL RAILWAYS", "RAKEVET ISRAEL", "רכבת ישראל")),
    Chain("ravkav", "Rav-Kav", ("RAV KAV", "RAVKAV", "רב קו")),
    Chain("cellcom", "Cellcom", ("CELLCOM", "סלקום")),
    Chain("partner", "Partner", ("PARTNER", "פרטנר")),
    Chain("hot", "HOT", ("HOT", "הוט")),
    Chain("bezeq", "Bezeq", ("BEZEQ", "BEZEK", "בזק")),
    Chain("electric", "Israel Electric", ("ISRAEL ELECTRIC", "חברת החשמל")),
    Chain("bankleumi", "Bank Leumi", ("BANK LEUMI", "בנק לאומי")),
    Chain("bankhapoalim", "Bank Hapoalim", ("BANK HAPOALIM", "בנק הפועלים")),
    Chain("isracard", "Isracard", ("ISRACARD", "ישראכרט")),
    Chain("leumicard", "Leumi Card", ("LEUMI CARD", "לאומי קארד")),
    Chain("ikea", "IKEA", ("IKEA", "איקאה")),
    Chain("homecenter", "Home Center", ("HOME CENTER", "HOMECENTER", "הום סנטר")),
    Chain("steimatzky", "Steimatzky", ("STEIMATZKY", "סטימצקי")),
    Chain("tzometsfarim", "Tzomet Sfarim", ("TZOMET SFARIM", "צומת ספרים")),
    Chain("castro", "Castro", ("CASTRO", "קסטרו")),
)
"""The chains this module is told about. Public business names, not
anybody's data - the one place a cross-script merge is allowed to happen
without somebody having confirmed it, because here somebody already has."""


# ---------------------------------------------------------------------------
# Resolving
# ---------------------------------------------------------------------------


def _contains_run(words: Sequence[str], run: Sequence[str]) -> bool:
    """Whether `run` appears in `words` as a contiguous run of whole words."""
    if not run or len(run) > len(words):
        return False
    return any(
        tuple(words[start : start + len(run)]) == tuple(run)
        for start in range(len(words) - len(run) + 1)
    )


@dataclass(frozen=True, slots=True)
class Resolution:
    """Which merchant this text is, and what said so."""

    key: str
    display: str
    source: Source
    matched: str = ""
    """The spelling or alias that decided it, for "why this merchant"."""

    @property
    def is_known(self) -> bool:
        return self.source is not Source.TEXT


@dataclass(frozen=True, slots=True)
class Suggestion:
    """A merchant this text might be. Never applied without confirmation."""

    key: str
    display: str
    reason: str


@dataclass
class MerchantIndex:
    """The chains, plus whatever corrections have been remembered.

    An alias beats a chain. Somebody who said "this is not Super-Pharm" is
    better informed than a table written a year ago, and a correction that
    could be overruled by the thing it was correcting is not a correction.
    """

    chains: tuple[Chain, ...] = ISRAELI_CHAINS
    aliases: dict[str, str] = field(default_factory=dict)
    displays: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self._exact: dict[str, Chain] = {}
        self._runs: list[tuple[tuple[str, ...], Chain]] = []
        seen: set[str] = set()
        for chain in self.chains:
            if chain.key in seen:
                raise MerchantError(f"two chains share the key {chain.key!r}")
            seen.add(chain.key)
            for key in chain.keys:
                self._exact.setdefault(key, chain)
                if len(squash(key)) >= MIN_CONTAINMENT:
                    self._runs.append((tuple(key.split()), chain))
        # Longest first, so `LEUMI CARD` is Leumi Card and not Bank Leumi.
        self._runs.sort(key=lambda pair: len(squash(" ".join(pair[0]))), reverse=True)

    # -- teaching ----------------------------------------------------------

    def teach(self, raw: str, key: str, *, display: str | None = None) -> None:
        """Remember a correction, by the key of the text rather than the text.

        `SUPER-PHARM 042 REHOVOT` teaches `super pharm`, so the next row from
        branch 51 in another town is covered by the same correction - which
        is the difference between teaching a mapping and recording one row.
        """
        if not key:
            raise MerchantError("a correction needs a merchant to point at")
        self.aliases[key_of(raw)] = key
        if display:
            self.displays[key] = display

    def forget(self, raw: str) -> None:
        self.aliases.pop(key_of(raw), None)

    # -- resolving ---------------------------------------------------------

    def resolve(self, raw: str) -> Resolution:
        text_key = key_of(raw)

        learned = self.aliases.get(text_key)
        if learned is not None:
            return Resolution(
                learned, self.displays.get(learned, display_of(learned)), Source.ALIAS, text_key
            )

        chain = self._exact.get(text_key)
        if chain is not None:
            return Resolution(chain.key, chain.display, Source.CHAIN, text_key)

        # Whole words, never a substring. `AROMATHERAPY CENTER` begins
        # with the five letters of `AROMA` and is a different shop; the
        # only safe way to recognise a chain inside a longer name is to
        # find its words, in order, as words.
        words = text_key.split()
        for run, candidate in self._runs:
            if _contains_run(words, run):
                return Resolution(candidate.key, candidate.display, Source.CHAIN, " ".join(run))

        return Resolution(text_key, display_of(raw), Source.TEXT, text_key)

    def group(self, names: Iterable[str]) -> dict[str, list[str]]:
        """Every name, under the merchant it resolves to."""
        grouped: dict[str, list[str]] = {}
        for name in names:
            grouped.setdefault(self.resolve(name).key, []).append(name)
        return grouped

    # -- suggesting --------------------------------------------------------

    def suggest(self, raw: str, *, limit: int = 3) -> list[Suggestion]:
        """Merchants this might be, for somebody to confirm.

        This is where the transliteration skeleton is allowed to speak. It
        is wrong often enough that nothing here may be applied without a
        person saying so - and saying so calls `teach`.
        """
        shape = skeleton(raw)
        if len(shape) < MIN_SUGGESTION:
            return []
        mine = key_of(raw)
        found: list[Suggestion] = []
        for chain in self.chains:
            if chain.key == mine:
                continue
            for spelling in chain.spellings:
                if skeleton(spelling) == shape:
                    found.append(Suggestion(chain.key, chain.display, f"sounds like {spelling}"))
                    break
            if len(found) >= limit:
                break
        return found


def resolve_all(names: Sequence[str], index: MerchantIndex | None = None) -> list[Resolution]:
    book = index if index is not None else MerchantIndex()
    return [book.resolve(name) for name in names]


def merge_counts(resolutions: Iterable[Resolution]) -> Mapping[str, int]:
    """How many rows landed on each merchant. Used to check a grouping."""
    counts: dict[str, int] = {}
    for item in resolutions:
        counts[item.key] = counts.get(item.key, 0) + 1
    return counts


__all__ = [
    "BIDI_MARKS",
    "BRANCH_WORDS",
    "CITIES",
    "ISRAELI_CHAINS",
    "LEGAL_SUFFIXES",
    "MIN_CONTAINMENT",
    "MIN_SUGGESTION",
    "NOISE_WORDS",
    "PAYMENT_NOISE",
    "Chain",
    "MerchantError",
    "MerchantIndex",
    "Resolution",
    "Source",
    "Suggestion",
    "clean",
    "display_of",
    "is_code",
    "is_noise",
    "key_of",
    "meaningful_tokens",
    "merge_counts",
    "resolve_all",
    "skeleton",
    "squash",
]
