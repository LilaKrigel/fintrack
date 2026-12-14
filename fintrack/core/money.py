"""Money as whole agorot, never as a floating-point number.

`0.1 + 0.2 != 0.3` is a curiosity in most programs and a defect in a ledger.
Over ten thousand transactions the drift is real, and a reconciliation that has
to say "close enough" cannot catch a missing row. So every amount here is an
`int` count of agorot, and the only way to get a fraction is to ask for one.

Amounts are **signed**: negative means money left the account. There are no
separate debit and credit fields past the ingest layer.

    >>> Money.parse("1,234.50")
    Money.from_agorot(123450)
    >>> Money.parse("(45.00)")          # accountants' negative
    Money.from_agorot(-4500)
    >>> Money.parse("1,234.50").split([1, 1, 1])
    [Money.from_agorot(41150), Money.from_agorot(41150), Money.from_agorot(41150)]
"""

from __future__ import annotations

import re
import unicodedata
from decimal import ROUND_HALF_EVEN, Decimal, InvalidOperation
from typing import Any, Final, Literal

AGOROT_PER_UNIT: Final = 100

CURRENCY_SYMBOLS: Final = frozenset("₪$€£¥")
"""Stripped during parsing. The currency a number is *in* is the column's
business, not something to infer from a glyph."""

_CURRENCY_WORDS: Final = ("ILS", "NIS", "USD", "EUR", "GBP", "ש״ח", 'ש"ח', "שח")

# Characters that appear in Hebrew statement exports and carry no numeric
# meaning: the bidirectional marks that tell a renderer which way to lay text
# out. They are invisible, and they will silently break a naive parser.
_BIDI_MARKS: Final = "\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"

_MINUS_SIGNS: Final = "-\u2212\u2012\u2013\u2014\ufe63\uff0d"
"""ASCII hyphen plus the real minus sign and the dashes spreadsheets emit."""

_DIGITS = re.compile(r"\d")


class MoneyError(ValueError):
    """A value could not be read as an amount of money."""


class Money:
    """An exact amount, held as whole agorot.

    Immutable and hashable. Arithmetic with another `Money` is exact;
    multiplication is by whole numbers only, because multiplying money by a
    float is how rounding errors enter a ledger.
    """

    __slots__ = ("_agorot",)

    _agorot: int

    def __init__(self, agorot: int) -> None:
        if isinstance(agorot, bool) or not isinstance(agorot, int):
            raise TypeError(
                f"Money takes a whole number of agorot, not {type(agorot).__name__}. "
                "Use Money.parse() for text or Money.from_decimal() for a Decimal."
            )
        object.__setattr__(self, "_agorot", agorot)

    # -- construction ------------------------------------------------------

    @classmethod
    def from_agorot(cls, agorot: int) -> Money:
        return cls(agorot)

    @classmethod
    def zero(cls) -> Money:
        return cls(0)

    @classmethod
    def from_decimal(cls, value: Decimal) -> Money:
        """Round a `Decimal` to agorot, half-to-even."""
        if not isinstance(value, Decimal):
            raise TypeError(f"expected Decimal, got {type(value).__name__}")
        try:
            scaled = (value * AGOROT_PER_UNIT).quantize(Decimal(1), rounding=ROUND_HALF_EVEN)
        except InvalidOperation as exc:
            raise MoneyError(f"{value!r} is not an amount that can be stored") from exc
        return cls(int(scaled))

    @classmethod
    def parse(
        cls,
        text: str,
        *,
        decimal_sep: str = ".",
        thousands_sep: str = ",",
    ) -> Money:
        """Read an amount as a statement file writes it.

        Handles currency symbols, both negative conventions banks use (a
        leading or trailing minus, and parentheses), the invisible
        bidirectional marks that Hebrew exports are full of, and separators
        that differ by locale.

        The separators are supplied by the import template rather than guessed:
        `1.234,50` and `1,234.50` are the same amount written two ways, and
        guessing wrong is a factor-of-a-thousand error.
        """
        if not isinstance(text, str):
            raise TypeError(f"expected str, got {type(text).__name__}")
        if decimal_sep == thousands_sep:
            raise ValueError("decimal and thousands separators must differ")

        cleaned = unicodedata.normalize("NFKC", text)
        cleaned = cleaned.translate({ord(ch): None for ch in _BIDI_MARKS})
        cleaned = "".join(ch for ch in cleaned if ch not in CURRENCY_SYMBOLS)
        for word in _CURRENCY_WORDS:
            cleaned = cleaned.replace(word, "")
        cleaned = cleaned.strip()

        if not cleaned:
            raise MoneyError(f"{text!r} is empty once the currency is removed")

        negative = False
        if cleaned.startswith("(") and cleaned.endswith(")"):
            negative = True
            cleaned = cleaned[1:-1].strip()

        # A sign can lead or trail: some issuers write "123.45-".
        for sign in _MINUS_SIGNS:
            if cleaned.startswith(sign):
                negative = not negative
                cleaned = cleaned[1:].strip()
                break
            if cleaned.endswith(sign):
                negative = not negative
                cleaned = cleaned[:-1].strip()
                break
        cleaned = cleaned.removeprefix("+").strip()

        if thousands_sep:
            cleaned = cleaned.replace(thousands_sep, "")
        cleaned = cleaned.replace(" ", "").replace("\u00a0", "")  # ordinary and non-breaking
        if decimal_sep != ".":
            cleaned = cleaned.replace(decimal_sep, ".")

        if not cleaned or not _DIGITS.search(cleaned):
            raise MoneyError(f"{text!r} contains no digits")
        if not re.fullmatch(r"\d*\.?\d*", cleaned):
            raise MoneyError(f"{text!r} is not a number once cleaned up ({cleaned!r})")

        try:
            value = Decimal(cleaned)
        except InvalidOperation as exc:
            raise MoneyError(f"{text!r} is not a valid amount") from exc

        amount = cls.from_decimal(value)
        return -amount if negative else amount

    # -- access ------------------------------------------------------------

    @property
    def agorot(self) -> int:
        return self._agorot

    def to_decimal(self) -> Decimal:
        return Decimal(self._agorot) / AGOROT_PER_UNIT

    @property
    def is_zero(self) -> bool:
        return self._agorot == 0

    @property
    def is_negative(self) -> bool:
        return self._agorot < 0

    @property
    def is_positive(self) -> bool:
        return self._agorot > 0

    # -- arithmetic --------------------------------------------------------

    def __add__(self, other: Money) -> Money:
        if not isinstance(other, Money):
            return NotImplemented
        return Money(self._agorot + other._agorot)

    def __sub__(self, other: Money) -> Money:
        if not isinstance(other, Money):
            return NotImplemented
        return Money(self._agorot - other._agorot)

    def __neg__(self) -> Money:
        return Money(-self._agorot)

    def __abs__(self) -> Money:
        return Money(abs(self._agorot))

    def __mul__(self, count: int) -> Money:
        """Multiply by a whole number only.

        A float here would reintroduce exactly the error this class exists to
        prevent. For a share of an amount use `split`, which is exact.
        """
        if isinstance(count, bool) or not isinstance(count, int):
            return NotImplemented
        return Money(self._agorot * count)

    __rmul__ = __mul__

    def percent_of(self, other: Money) -> Decimal:
        """This amount as a percentage of another. Returns a `Decimal`."""
        if other._agorot == 0:
            raise ZeroDivisionError("cannot take a percentage of zero")
        return (Decimal(self._agorot) / Decimal(other._agorot)) * 100

    # -- splitting ---------------------------------------------------------

    def split(self, weights: list[int] | tuple[int, ...]) -> list[Money]:
        """Divide into parts by weight, losing nothing.

        The parts always sum back to this amount exactly. Whatever cannot
        divide evenly - at most one agora per part - goes to the largest
        weights first, and to the earliest of equal weights, so the result is
        deterministic rather than merely close.
        """
        weights = list(weights)
        if not weights:
            raise ValueError("need at least one weight")
        if any(isinstance(w, bool) or not isinstance(w, int) for w in weights):
            raise TypeError("weights must be whole numbers")
        if any(w < 0 for w in weights):
            raise ValueError("weights cannot be negative")

        total_weight = sum(weights)
        if total_weight == 0:
            raise ValueError("weights cannot all be zero")

        # Work on the magnitude, then reapply the sign, so that splitting a
        # negative amount distributes the remainder the same way as a positive
        # one instead of rounding in the opposite direction.
        sign = -1 if self._agorot < 0 else 1
        magnitude = abs(self._agorot)

        base = [magnitude * w // total_weight for w in weights]
        remainder = magnitude - sum(base)

        # Largest fractional part first; ties broken by the larger weight, then
        # by position, so the outcome never depends on dictionary ordering.
        order = sorted(
            range(len(weights)),
            key=lambda i: (-((magnitude * weights[i]) % total_weight), -weights[i], i),
        )
        for i in order[:remainder]:
            base[i] += 1

        return [Money(sign * part) for part in base]

    def split_evenly(self, parts: int) -> list[Money]:
        """Divide into equal parts, losing nothing."""
        if isinstance(parts, bool) or not isinstance(parts, int):
            raise TypeError("parts must be a whole number")
        if parts < 1:
            raise ValueError("need at least one part")
        return self.split([1] * parts)

    def allocate_percentages(self, percentages: list[Decimal]) -> list[Money]:
        """Divide by percentages that must add up to 100, losing nothing."""
        if sum(percentages) != Decimal(100):
            raise ValueError(f"percentages must total 100, got {sum(percentages)}")
        # Scale to whole numbers so the exact split machinery can be reused.
        scaled = [int((p * 10000).to_integral_value(ROUND_HALF_EVEN)) for p in percentages]
        return self.split(scaled)

    # -- comparison and display -------------------------------------------

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Money) and self._agorot == other._agorot

    def __lt__(self, other: Money) -> bool:
        if not isinstance(other, Money):
            return NotImplemented
        return self._agorot < other._agorot

    def __le__(self, other: Money) -> bool:
        if not isinstance(other, Money):
            return NotImplemented
        return self._agorot <= other._agorot

    def __gt__(self, other: Money) -> bool:
        if not isinstance(other, Money):
            return NotImplemented
        return self._agorot > other._agorot

    def __ge__(self, other: Money) -> bool:
        if not isinstance(other, Money):
            return NotImplemented
        return self._agorot >= other._agorot

    def __hash__(self) -> int:
        return hash((Money, self._agorot))

    def __bool__(self) -> bool:
        return self._agorot != 0

    def __setattr__(self, name: str, value: Any) -> None:
        raise AttributeError("Money is immutable")

    def __repr__(self) -> str:
        return f"Money.from_agorot({self._agorot})"

    def __str__(self) -> str:
        return self.format()

    def format(
        self,
        *,
        currency: str = "ILS",
        sign: Literal["auto", "always", "never"] = "auto",
        group: bool = True,
    ) -> str:
        """Render for display, e.g. ``-₪1,234.50``.

        The sign leads, because a column of amounts is read down its left edge.
        Nothing here conveys meaning by colour; that is the UI's job, and the
        sign is what carries it (docs/DESIGN.md section 6).
        """
        symbol = {"ILS": "₪", "USD": "$", "EUR": "€", "GBP": "£"}.get(currency, currency + " ")
        whole, agorot = divmod(abs(self._agorot), AGOROT_PER_UNIT)
        digits = f"{whole:,}" if group else str(whole)
        body = f"{symbol}{digits}.{agorot:02d}"

        if self._agorot < 0:
            return body if sign == "never" else f"-{body}"
        if sign == "always":
            return f"+{body}"
        return body


ZERO: Final = Money(0)
