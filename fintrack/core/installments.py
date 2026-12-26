"""Payments deals: finding them, rebuilding them, and the three ways to show one.

An Israeli card statement does not show a ₪1,200 sofa. It shows ₪100 this
month, and it will show ₪100 next month, and the row carries a note saying
`תשלום 3 מתוך 12`. Nothing in the file says the sofa cost ₪1,200, and nothing
says ₪900 is still owed. Both facts have to be rebuilt from the charges.

Three different people want three different answers about that sofa, and all
three are right:

* **What did it cost?** ₪1,200, on the day it was bought. This is the view a
  budget needs - a sofa bought in November is November's decision, however it
  is paid for.
* **What leaves the account this month?** ₪100. This is the view a cash-flow
  forecast needs, and the only one the bank agrees with.
* **What is still owed?** ₪900, over nine more charges. This is the view a
  balance sheet needs, and it is the one that is invisible in every statement.

Showing a plan on the balance sheet is work package S36; this module's job is
to produce the three numbers and the schedule behind them.

**What is a marker and what is a date.** `תשלום 3 מתוך 12` is a marker.
`payment 3 of 12` is a marker. A bare `3/12` sitting in a line of merchant
text is a date - the third of December - and reading it as a twelve-payment
deal would invent a ₪1,100 debt out of nothing. So `find_marker` requires a
word that says "payment"; a bare pair of numbers is only read as a marker by
`read_installment_field`, which is for a column the file has already said is
the installments column, where it cannot be anything else.

**A plan is inferred, not read.** A deal first seen at payment 3 of 12 has two
earlier charges that this ledger may never have held and nine later ones that
have not happened. Every payment the plan projects says so - `Payment.observed`
is the difference between a charge that is in the ledger and a charge this
module believes in - so a caller can show a total without claiming to have seen
it.

Nothing here reads the clock. `remaining_at` takes the day as an argument.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Final

from fintrack.core.dates import Period, add_months
from fintrack.core.identity import normalise_merchant_key
from fintrack.core.models import InstallmentPlan, Transaction
from fintrack.core.money import Money

MINIMUM_PAYMENTS: Final = 2
"""A deal of one payment is a purchase. Reading `1 of 1` as a plan would wrap
every ordinary charge on a card that labels them in a plan with no debt."""

MAXIMUM_PAYMENTS: Final = 120
"""Ten years of monthly charges. Above this the pair of numbers is far more
likely to be something else that happens to be written with a slash."""

_BIDI_MARKS: Final = "\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
"""The invisible direction marks Hebrew exports are full of. They sit between
the keyword and the number often enough to break a regex that ignores them."""


class InstallmentError(ValueError):
    """Charges that cannot belong to one plan were asked to make one."""


# ---------------------------------------------------------------------------
# Reading a marker
# ---------------------------------------------------------------------------

_KEYWORD: Final = r"תשלומים|תשלום|תשלו|תש'|payments|payment|instal{1,2}ments?|pmt\.?"
"""The word that turns a pair of numbers into a deal. The Hebrew singular and
plural, the abbreviations that fit in a narrow column, and both the American
and the British spelling of the English word."""

_OF: Final = r"מתוך|מ[-\u05be]|מ(?=\s)|out\s+of|of|/"
"""What sits between the two numbers. `מ` alone is only a connector when a
space follows it - otherwise it is the first letter of a word."""

_PAIR: Final = rf"(\d{{1,3}})\s*(?:{_OF})\s*(\d{{1,3}})"

_ORDINAL: Final = r"מס'?\s*|no\.?\s*|#\s*"
"""`תשלום מס' 3 מתוך 12` - the issuer that writes "payment number 3"."""

_MARKER: Final = re.compile(
    rf"(?:{_KEYWORD})\s*(?:{_ORDINAL})?{_PAIR}|{_PAIR}\s*(?:{_KEYWORD})",
    re.IGNORECASE,
)
"""The keyword can lead (`תשלום 3 מתוך 12`) or follow (`3 מתוך 12 תשלומים`)."""

_BARE_PAIR: Final = re.compile(rf"^{_PAIR}$")

_TRAILING_JUNK: Final = re.compile(r"^[\s,;:/\-\u2013\u2014]+|[\s,;:/\-\u2013\u2014]+$")


@dataclass(frozen=True, slots=True)
class Marker:
    """A payments marker found in a row's text.

    `rest` is the same text with the marker taken out, which is what makes
    twelve monthly rows group into one deal: without it, `רהיטי עידן תשלום 1
    מתוך 12` and `רהיטי עידן תשלום 2 מתוך 12` are two different merchants.
    """

    number: int
    total: int
    text: str
    rest: str

    def __post_init__(self) -> None:
        if not 1 <= self.number <= self.total:
            raise ValueError(f"payment {self.number} of {self.total} is not a payment")

    @property
    def is_last(self) -> bool:
        return self.number == self.total

    @property
    def remaining_payments(self) -> int:
        """Charges still to come after this one."""
        return self.total - self.number


def clean_text(text: str) -> str:
    """Normalise a row's text to what the patterns here are written against."""
    cleaned = unicodedata.normalize("NFKC", text)
    cleaned = cleaned.translate({ord(ch): None for ch in _BIDI_MARKS})
    return " ".join(cleaned.split())


def _pair_from(match: re.Match[str]) -> tuple[int, int]:
    """Whichever of the two alternatives matched carries the two numbers."""
    groups = [g for g in match.groups() if g is not None]
    return int(groups[0]), int(groups[1])


def _plausible(number: int, total: int) -> bool:
    """Could these two numbers be payment `number` of `total`?

    `number > total` is the interesting rejection. Hebrew text extracted from a
    PDF arrives in visual order unless something reverses it, and reversed,
    `תשלום 3 מתוך 12` reads as payment 12 of 3. Swapping the numbers back would
    be the friendly thing to do and the wrong one: it would hide the broken
    extraction behind a plan that looks fine.
    """
    return MINIMUM_PAYMENTS <= total <= MAXIMUM_PAYMENTS and 1 <= number <= total


def find_marker(text: str | None) -> Marker | None:
    """The payments marker in this text, if it says it is one.

        >>> find_marker("רהיטי עידן תשלום 3 מתוך 12").number
        3
        >>> find_marker("payment 3 of 12").total
        12
        >>> find_marker("SUPERPHARM 3/12") is None
        True

    The last one is the whole point. `3/12` with nothing else to go on is the
    third of December.
    """
    if not text:
        return None
    cleaned = clean_text(text)
    for match in _MARKER.finditer(cleaned):
        number, total = _pair_from(match)
        if not _plausible(number, total):
            continue
        return Marker(
            number=number,
            total=total,
            text=match.group(),
            rest=_without(cleaned, match),
        )
    return None


def read_installment_field(text: str | None) -> Marker | None:
    """Read a field the file has already said holds the payment number.

    Here `3/12` *is* a marker, because a column headed `מספר תשלום` has nothing
    else to put in it. Anywhere else, use `find_marker`.
    """
    if not text:
        return None
    cleaned = clean_text(text)
    bare = _BARE_PAIR.fullmatch(cleaned)
    if bare is not None:
        number, total = _pair_from(bare)
        if _plausible(number, total):
            return Marker(number=number, total=total, text=cleaned, rest="")
        return None
    return find_marker(cleaned)


def _without(cleaned: str, match: re.Match[str]) -> str:
    """The text with the marker cut out and the seam tidied."""
    remainder = cleaned[: match.start()] + " " + cleaned[match.end() :]
    return _TRAILING_JUNK.sub("", " ".join(remainder.split()))


# ---------------------------------------------------------------------------
# One charge of a deal
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Charge:
    """One installment charge, as the ledger holds it.

    `amount` keeps the ledger's sign: negative is money leaving the account.
    Every amount a plan reports keeps it too, so a plan's total reads as
    spending rather than as a positive number that has to be remembered to be
    a debt.
    """

    account_id: int
    merchant_key: str
    number: int
    total: int
    amount: Money
    charge_date: date
    purchase_date: date
    description: str = ""
    transaction_id: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.amount, Money):
            raise TypeError(f"amount must be Money, not {type(self.amount).__name__}")
        if not 1 <= self.number <= self.total:
            raise ValueError(f"payment {self.number} of {self.total} is not a payment")

    @property
    def start_month(self) -> int:
        """The month this deal's first charge fell in, as a month count.

        This is the plan's fingerprint. Payment 3 charged in November and
        payment 4 charged in December both point at September, so two charges
        of one deal agree on it and two separate twelve-payment deals at the
        same shop, started in different months, do not.
        """
        months = self.charge_date.year * 12 + (self.charge_date.month - 1)
        return months - (self.number - 1)


def find_charges(transactions: Iterable[Transaction]) -> list[Charge]:
    """Every transaction that says it is one payment of a deal.

    The merchant text is searched first and then the note, because the marker
    is usually appended to the description and only sometimes in a field of
    its own. The merchant key has the marker removed, so the twelve rows of
    one deal group together.
    """
    charges: list[Charge] = []
    for txn in transactions:
        marker = find_marker(txn.merchant_raw) or find_marker(txn.note)
        if marker is None:
            continue
        name = marker.rest or clean_text(txn.merchant_raw)
        charges.append(
            Charge(
                account_id=txn.account_id,
                merchant_key=normalise_merchant_key(name),
                number=marker.number,
                total=marker.total,
                amount=txn.amount,
                charge_date=txn.charge_date,
                purchase_date=txn.purchase_date,
                description=name,
                transaction_id=txn.id,
            )
        )
    return charges


# ---------------------------------------------------------------------------
# The reconstructed plan
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Payment:
    """One charge of the deal, whether or not the ledger has ever seen it."""

    number: int
    due_date: date
    amount: Money
    observed: bool

    @property
    def is_projected(self) -> bool:
        return not self.observed


@dataclass(frozen=True, slots=True)
class PurchaseView:
    """The deal as the single purchase it was."""

    on: date
    amount: Money


@dataclass(frozen=True, slots=True)
class Remaining:
    """What is still owed on a given day, and the charges that will take it."""

    as_of: date
    amount: Money
    payments_made: int
    payments_left: int
    schedule: tuple[Payment, ...]

    @property
    def is_settled(self) -> bool:
        return self.payments_left == 0


@dataclass(frozen=True, slots=True)
class Plan:
    """A payments deal rebuilt from the charges that gave it away.

    `payments` is always the full schedule, first to last, however few of them
    the ledger actually holds.
    """

    account_id: int
    merchant_key: str
    purchase_date: date
    payments: tuple[Payment, ...]
    description: str = ""

    def __post_init__(self) -> None:
        if not self.payments:
            raise ValueError("a plan with no payments is not a plan")

    # -- what it adds up to ------------------------------------------------

    @property
    def total_payments(self) -> int:
        return len(self.payments)

    @property
    def original_amount(self) -> Money:
        """What the thing cost: every charge of the deal, added up."""
        return sum((payment.amount for payment in self.payments), Money.zero())

    @property
    def first_charge_date(self) -> date:
        return self.payments[0].due_date

    @property
    def last_charge_date(self) -> date:
        return self.payments[-1].due_date

    @property
    def observed_payments(self) -> int:
        return sum(1 for payment in self.payments if payment.observed)

    @property
    def is_fully_observed(self) -> bool:
        """True when every charge of the deal is in the ledger.

        While this is false the total is an estimate built from the charges
        that are, and a screen that shows it should say so.
        """
        return self.observed_payments == self.total_payments

    # -- the three views ---------------------------------------------------

    def as_purchase(self) -> PurchaseView:
        """The whole deal, on the day it was bought.

        What a budget wants: a sofa bought in November belongs to November
        whatever the card does with it afterwards.
        """
        return PurchaseView(on=self.purchase_date, amount=self.original_amount)

    def cash_flow(self, period: Period) -> Money:
        """What actually leaves the account inside this period.

        What a forecast wants, and the only one the bank agrees with.
        """
        return sum(
            (p.amount for p in self.payments if period.contains(p.due_date)),
            Money.zero(),
        )

    def remaining_at(self, as_of: date) -> Remaining:
        """The debt still outstanding, and the charges that will clear it.

        A payment due on `as_of` has been taken: the money is gone that day,
        so it counts as made rather than remaining.
        """
        future = tuple(p for p in self.payments if p.due_date > as_of)
        return Remaining(
            as_of=as_of,
            amount=sum((p.amount for p in future), Money.zero()),
            payments_made=self.total_payments - len(future),
            payments_left=len(future),
            schedule=future,
        )

    @property
    def schedule_survives_storage(self) -> bool:
        """True when storing this plan and reading it back gives these amounts.

        False for an uneven deal whose odd agorot are not on the earliest
        charges. Nothing is lost when it is false - the charges themselves
        carry the exact amounts - but a screen that draws the schedule from
        the stored plan rather than from the ledger will be slightly wrong,
        and this is how it can know.
        """
        stored = self.original_amount.split_evenly(self.total_payments)
        return stored == [payment.amount for payment in self.payments]

    # -- storage -----------------------------------------------------------

    def as_model(self, *, merchant_id: int | None = None) -> InstallmentPlan:
        """The row this plan would be stored as.

        **Nothing in the application calls this.** A deal is inferred from the
        charges on every read - `plans_from_transactions` is what the balance
        sheet uses - so the amounts and dates a screen shows are the observed
        ones, to the agora, and no rounding happens anywhere. The method and
        the `installment_plan` table are here for S36, which will cache a plan
        rather than re-infer it; until then this is the shape that cache would
        take, and the warning below is the one S36 has to answer.

        **The stored row cannot hold an uneven schedule.** A plan is stored as
        an amount, a count and a first date, and `payment_amounts()` divides
        the amount evenly again on the way out, putting whatever will not
        divide on the earliest charges. For a deal whose issuer put the odd
        agorot somewhere else, that is a few agorot per payment away from what
        was observed - and the observed amounts are still exact, on the
        transactions themselves. `schedule_survives_storage` says whether this
        particular plan round-trips.
        """
        return InstallmentPlan(
            account_id=self.account_id,
            original_amount=self.original_amount,
            total_payments=self.total_payments,
            first_charge_date=self.first_charge_date,
            merchant_id=merchant_id,
            description=self.description or None,
        )


# ---------------------------------------------------------------------------
# Rebuilding a plan from charges
# ---------------------------------------------------------------------------


def _regular_amount(observed: dict[int, Charge]) -> Money:
    """What an unobserved charge of this deal is most likely to be.

    The commonest observed amount wins. An uneven deal has one odd payment and
    the rest regular, so the odd one never carries the vote; when two amounts
    are seen equally often the later one wins, because an Israeli issuer puts
    the agora that will not divide on the first charge and the rest are the
    regular ones.
    """
    counts = Counter(charge.amount for charge in observed.values())
    latest = {
        amount: max(n for n, charge in observed.items() if charge.amount == amount)
        for amount in counts
    }
    return max(counts, key=lambda amount: (counts[amount], latest[amount]))


def _anchor_for(number: int, observed: dict[int, Charge]) -> Charge:
    """The observed charge to count months from. Nearest, later on a tie."""
    return observed[min(observed, key=lambda n: (abs(n - number), -n))]


def infer_plan(charges: Sequence[Charge]) -> Plan:
    """Rebuild the whole deal from the charges of it that exist.

    The acceptance case: one charge saying payment 3 of 12 produces a plan of
    twelve, two of them projected backwards, nine projected forwards, and one
    observed.

    Raises `InstallmentError` when the charges cannot be one deal: two
    different accounts, two different totals, two different amounts claiming
    to be the same payment, or amounts pointing in both directions.
    """
    if not charges:
        raise InstallmentError("no charges to build a plan from")

    accounts = {charge.account_id for charge in charges}
    if len(accounts) > 1:
        raise InstallmentError(f"one plan cannot span accounts {sorted(accounts)}")
    totals = {charge.total for charge in charges}
    if len(totals) > 1:
        raise InstallmentError(f"charges disagree on the number of payments: {sorted(totals)}")
    signs = {charge.amount.is_negative for charge in charges if not charge.amount.is_zero}
    if len(signs) > 1:
        raise InstallmentError("a plan's charges cannot point in both directions")

    observed: dict[int, Charge] = {}
    for charge in charges:
        seen = observed.get(charge.number)
        if seen is not None and seen.amount != charge.amount:
            raise InstallmentError(
                f"payment {charge.number} appears as both {seen.amount} and {charge.amount}"
            )
        observed[charge.number] = charge

    total = totals.pop()
    regular = _regular_amount(observed)
    payments: list[Payment] = []
    for number in range(1, total + 1):
        seen_here = observed.get(number)
        if seen_here is not None:
            payments.append(
                Payment(
                    number=number,
                    due_date=seen_here.charge_date,
                    amount=seen_here.amount,
                    observed=True,
                )
            )
            continue
        anchor = _anchor_for(number, observed)
        payments.append(
            Payment(
                number=number,
                due_date=add_months(anchor.charge_date, number - anchor.number),
                amount=regular,
                observed=False,
            )
        )

    earliest = min(observed.values(), key=lambda charge: charge.number)
    return Plan(
        account_id=earliest.account_id,
        merchant_key=earliest.merchant_key,
        purchase_date=min(charge.purchase_date for charge in charges),
        payments=tuple(payments),
        description=earliest.description,
    )


def group_charges(charges: Iterable[Charge]) -> list[Plan]:
    """Sort loose charges into the deals they belong to, and rebuild each.

    A deal is identified by its account, its merchant, how many payments it
    has and the month its first charge fell in. The last of those is what
    separates two twelve-payment deals at the same shop bought in different
    months, and what joins payment 3 in November to payment 4 in December.

    A deal whose charges drift across a month boundary - a charge pushed into
    the next month by a weekend, say - splits into two plans rather than one
    wrong one. Two plans on screen is a question the user can answer; a plan
    with the wrong total is not.
    """
    groups: dict[tuple[int, str, int, int], list[Charge]] = {}
    for charge in charges:
        key = (charge.account_id, charge.merchant_key, charge.total, charge.start_month)
        groups.setdefault(key, []).append(charge)
    plans = [infer_plan(group) for group in groups.values()]
    return sorted(plans, key=lambda plan: (plan.first_charge_date, plan.merchant_key))


def plans_from_transactions(transactions: Iterable[Transaction]) -> list[Plan]:
    """Every payments deal visible in these transactions."""
    return group_charges(find_charges(transactions))
