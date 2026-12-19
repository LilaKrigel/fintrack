"""Mortgage tracks, their schedules, and what repaying early would save.

An Israeli mortgage is not one loan. It is three or four tracks taken
together - some fixed, some tied to the prime rate, some indexed to
the consumer price index - each with its own rate, its own term and
its own amortisation, and the monthly payment is their sum. Modelling
it as a single loan at a blended rate gives an answer that is roughly
right every month and wrong by tens of thousands over the term.

**This is the most intricate arithmetic in the application and the
likeliest place for a silent error**, which is why docs/BUILD_PLAN.md
says the package is not accepted until a schedule has been checked
against a real lender statement. That check has not been done. What
has been done is the next best thing available without one: the
closed-form annuity payment is asserted against published figures,
the equal-principal schedule against arithmetic anybody can do on
paper, and every schedule against the invariants below. **Treat the
figures as unverified until somebody has held a statement next to
them.**

**Three invariants hold for every schedule, whatever the track.**
Principal repaid sums to exactly the principal borrowed; the closing
balance of the last payment is exactly zero; and every payment is its
own interest plus its own principal. They are asserted as a property
over every track, every method and every awkward rate, because an
amortisation that is a few agorot out each month is wrong in a way
that looks right for twenty years.

**The last payment absorbs the rounding.** A monthly payment is
rounded to the agora, so the schedule cannot land on zero by itself;
the final payment is whatever clears the balance. Lenders do this too,
and the alternative - a loan that ends owing fourteen agorot - is not
a loan.

**Linkage multiplies the debt, it does not add interest.** A CPI-linked
track's balance is restated by the index before interest is charged on
it, which is why a 3 % linked track can cost more than a 4 % unlinked
one and why the two cannot be compared by their rates.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, localcontext
from enum import StrEnum
from typing import Final

from fintrack.core.dates import add_months
from fintrack.core.money import Money

MONTHS_IN_YEAR: Final = 12
PRECISION: Final = 40
"""Decimal digits for the rate arithmetic. Rates are not money and are
not agorot; they are ratios, and they are rounded to money exactly
once, at the point a figure becomes an amount."""

MAX_MONTHS: Final = 600
"""Fifty years. Longer than any mortgage anybody is offered, and a
limit rather than an unbounded loop."""


class TrackKind(StrEnum):
    """The four tracks an Israeli mortgage is built from."""

    PRIME = "prime"
    """Follows the Bank of Israel rate plus a margin. Not index-linked."""

    FIXED_UNLINKED = "fixed_unlinked"
    """One rate for the whole term, and nothing else moves. The only
    track whose schedule is knowable on the day it is signed."""

    FIXED_LINKED = "fixed_linked"
    """A fixed *real* rate on a balance the index restates."""

    VARIABLE = "variable"
    """Resets on a stated cycle, linked or not."""

    @property
    def is_linked(self) -> bool:
        return self is TrackKind.FIXED_LINKED


class Method(StrEnum):
    """How the debt is paid down."""

    SPITZER = "spitzer"
    """Equal monthly payments, interest-heavy at the start. What almost
    every Israeli mortgage uses."""

    EQUAL_PRINCIPAL = "equal_principal"
    """The same principal every month, so the payment falls. Less
    interest over the term and a harder first year."""


class LoanError(ValueError):
    """A loan that cannot be modelled as given."""


# ---------------------------------------------------------------------------
# Rates
# ---------------------------------------------------------------------------


def monthly_rate(annual: Decimal) -> Decimal:
    """The monthly rate, as a twelfth of the annual one.

    Simple division, not the twelfth root of the annual compound,
    because that is how a lender quotes and charges it. Using the
    compound-equivalent here would disagree with every statement by a
    little, every month.
    """
    if annual < 0:
        raise LoanError("a negative interest rate is not a mortgage")
    return annual / Decimal(MONTHS_IN_YEAR)


def annuity_payment(principal: Money, rate: Decimal, months: int) -> Money:
    """The level payment that clears `principal` in `months` at `rate`.

    The closed form, rounded to the agora once at the end. At a rate
    of nothing it degenerates to the principal divided by the term,
    which the formula cannot compute and a person can.
    """
    if months < 1:
        raise LoanError("a loan runs for at least one month")
    if months > MAX_MONTHS:
        raise LoanError(f"{months} months is longer than this models")
    if not principal.is_positive:
        raise LoanError("a loan is for a positive amount")
    if rate == 0:
        return Money.from_agorot(-(-principal.agorot // months))
    with localcontext() as context:
        context.prec = PRECISION
        growth = (Decimal(1) + rate) ** months
        return Money.from_decimal(principal.to_decimal() * rate * growth / (growth - 1))


def rate_on(changes: Mapping[int, Decimal], month: int, opening: Decimal) -> Decimal:
    """The annual rate in force for a given payment number.

    `changes` maps a payment number to the rate from that payment on.
    A prime track whose rate moved three times in twenty years has
    three entries, and every month between them takes the last one set.
    """
    found = opening
    for when in sorted(changes):
        if when <= month:
            found = changes[when]
    return found


def index_factor(index: Mapping[int, Decimal], month: int, base: Decimal) -> Decimal:
    """How much the index has restated the debt by a given payment.

    `index` maps a payment number to the index reading published for
    it. Months with no reading take the last one published, which is
    what a lender does between releases.
    """
    if base <= 0:
        raise LoanError("a base index of nothing cannot restate anything")
    found = base
    for when in sorted(index):
        if when <= month:
            found = index[when]
    return found / base


# ---------------------------------------------------------------------------
# A track
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Track:
    """One slice of a mortgage, on its own terms."""

    name: str
    kind: TrackKind
    principal: Money
    annual_rate: Decimal
    months: int
    first_payment: date
    method: Method = Method.SPITZER
    rate_changes: Mapping[int, Decimal] = field(default_factory=dict)
    """Payment number to the annual rate from then on. A fixed track
    has none; a prime track has one per move the central bank made."""

    index: Mapping[int, Decimal] = field(default_factory=dict)
    """Payment number to the CPI reading for it. Ignored unless the
    track is linked."""

    base_index: Decimal = Decimal(100)

    def __post_init__(self) -> None:
        if not self.principal.is_positive:
            raise LoanError(f"{self.name}: a track is for a positive amount")
        if self.months < 1:
            raise LoanError(f"{self.name}: a track runs for at least one month")
        if self.months > MAX_MONTHS:
            raise LoanError(f"{self.name}: {self.months} months is longer than this models")
        if self.annual_rate < 0:
            raise LoanError(f"{self.name}: a negative interest rate is not a mortgage")

    @property
    def is_linked(self) -> bool:
        return self.kind.is_linked

    @property
    def last_payment(self) -> date:
        return add_months(self.first_payment, self.months - 1)

    def rate_for(self, month: int) -> Decimal:
        return rate_on(self.rate_changes, month, self.annual_rate)

    def factor_for(self, month: int) -> Decimal:
        if not self.is_linked:
            return Decimal(1)
        return index_factor(self.index, month, self.base_index)


@dataclass(frozen=True, slots=True)
class Payment:
    """One month of a schedule, with both halves of the payment."""

    number: int
    due: date
    opening: Money
    amount: Money
    interest: Money
    principal: Money
    closing: Money
    indexation: Money = field(default_factory=Money.zero)
    """What the index added to the debt this month. Zero on an
    unlinked track, and a line of its own because it is neither
    interest nor principal and a schedule that buried it in one of
    them would not reconcile."""

    annual_rate: Decimal = Decimal(0)

    @property
    def adds_up(self) -> bool:
        """Interest plus principal is the payment, every month."""
        return self.amount == self.interest + self.principal

    @property
    def balance_moves(self) -> bool:
        """Opening, plus what the index added, less principal, is closing."""
        return self.closing == self.opening + self.indexation - self.principal


# ---------------------------------------------------------------------------
# Building a schedule
# ---------------------------------------------------------------------------


def schedule(track: Track) -> list[Payment]:
    """Every payment of a track, first to last.

    Recomputed from the opening balance each time rather than cached,
    so a rate change or an index reading added later simply produces a
    different schedule with nothing to invalidate.
    """
    balance = track.principal
    previous_factor = Decimal(1)
    previous_rate: Decimal | None = None
    level = Money.zero()
    payments: list[Payment] = []

    for number in range(1, track.months + 1):
        opening = balance

        factor = track.factor_for(number)
        restated = _restate(balance, factor, previous_factor)
        indexation = restated - balance
        previous_factor = factor
        balance = restated

        annual = track.rate_for(number)
        rate = monthly_rate(annual)
        interest = _interest_on(balance, rate)
        left = track.months - number + 1

        # The level payment is recomputed only when something has
        # changed it: the first month, a rate that moved, or an
        # indexation. Recomputing it every month on a balance rounded
        # to the agora makes the payment wobble by an agora either
        # way, which is arithmetically harmless and does not happen on
        # a statement - a lender sets a payment and keeps it until it
        # has a reason not to.
        if previous_rate != annual or not indexation.is_zero:
            level = annuity_payment(balance, rate, left) if balance.is_positive else Money.zero()
        previous_rate = annual

        principal = (
            Money.from_agorot(-(-balance.agorot // left))
            if track.method is Method.EQUAL_PRINCIPAL
            else level - interest
        )

        if number == track.months or principal >= balance:
            principal = balance
        amount = principal + interest
        balance = balance - principal

        payments.append(
            Payment(
                number=number,
                due=add_months(track.first_payment, number - 1),
                opening=opening,
                amount=amount,
                interest=interest,
                principal=principal,
                closing=balance,
                indexation=indexation,
                annual_rate=annual,
            )
        )
        if not balance.is_positive:
            # A schedule does not contain payments of nothing. The
            # balance can reach zero before the stated term when a
            # lump sum has been repaid against it, and the months
            # after that are not months anybody pays.
            break
    return payments


def _restate(balance: Money, factor: Decimal, previous: Decimal) -> Money:
    """The balance after this month's indexation.

    Applied as the *step* between two readings rather than against the
    base each time, so that a balance already paid down is restated
    from where it is rather than from where it started.
    """
    # No short-circuit for a month with no new reading: the
    # arithmetic below returns the balance unchanged when the two
    # factors are equal, so the check was indistinguishable from no
    # check.
    with localcontext() as context:
        context.prec = PRECISION
        return Money.from_decimal(balance.to_decimal() * factor / previous)


def _interest_on(balance: Money, rate: Decimal) -> Money:
    if rate == 0:
        return Money.zero()
    with localcontext() as context:
        context.prec = PRECISION
        return Money.from_decimal(balance.to_decimal() * rate)


# ---------------------------------------------------------------------------
# Reading a schedule
# ---------------------------------------------------------------------------


def total_interest(payments: Iterable[Payment]) -> Money:
    return sum((item.interest for item in payments), Money.zero())


def total_indexation(payments: Iterable[Payment]) -> Money:
    return sum((item.indexation for item in payments), Money.zero())


def total_paid(payments: Iterable[Payment]) -> Money:
    return sum((item.amount for item in payments), Money.zero())


def total_principal(payments: Iterable[Payment]) -> Money:
    return sum((item.principal for item in payments), Money.zero())


def balance_at(payments: Sequence[Payment], when: date) -> Money:
    """What is left after the last payment due on or before a date."""
    found = [item for item in payments if item.due <= when]
    if not found:
        return payments[0].opening if payments else Money.zero()
    return found[-1].closing


def payment_in(payments: Sequence[Payment], when: date) -> Payment | None:
    for item in payments:
        if item.due.year == when.year and item.due.month == when.month:
            return item
    return None


# ---------------------------------------------------------------------------
# A whole mortgage
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Mortgage:
    """Several tracks taken together, which is what a mortgage is."""

    tracks: tuple[Track, ...] = ()

    @property
    def principal(self) -> Money:
        return sum((track.principal for track in self.tracks), Money.zero())

    def schedules(self) -> dict[str, list[Payment]]:
        return {track.name: schedule(track) for track in self.tracks}

    def total_interest(self) -> Money:
        return sum((total_interest(found) for found in self.schedules().values()), Money.zero())

    def monthly(self, when: date) -> Money:
        """What the whole mortgage costs in one month.

        The sum of the tracks, which is the number that lands in the
        account - and is not what a single blended-rate model would
        give, because the tracks amortise at different speeds.
        """
        found = self.schedules().values()
        return sum(
            (item.amount for payments in found if (item := payment_in(payments, when)) is not None),
            Money.zero(),
        )

    @property
    def last_payment(self) -> date | None:
        if not self.tracks:
            return None
        return max(track.last_payment for track in self.tracks)


# ---------------------------------------------------------------------------
# Repaying early
# ---------------------------------------------------------------------------


class Strategy(StrEnum):
    """What a lump sum buys you. The choice is real and the answers differ."""

    SHORTEN_TERM = "shorten_term"
    """Keep paying the same each month and finish sooner. Saves more."""

    REDUCE_PAYMENT = "reduce_payment"
    """Keep the end date and pay less each month. Saves less, and
    helps a household that is short now rather than later."""


@dataclass(frozen=True, slots=True)
class Repayment:
    """What repaying early would do, against what would happen anyway."""

    strategy: Strategy
    at_payment: int
    lump: Money
    before: tuple[Payment, ...]
    after: tuple[Payment, ...]

    @property
    def interest_before(self) -> Money:
        return total_interest(self.before)

    @property
    def interest_after(self) -> Money:
        return total_interest(self.after)

    @property
    def interest_saved(self) -> Money:
        return self.interest_before - self.interest_after

    @property
    def months_saved(self) -> int:
        return len(self.before) - len(self.after)

    @property
    def ends_before(self) -> date | None:
        return self.before[-1].due if self.before else None

    @property
    def ends_after(self) -> date | None:
        return self.after[-1].due if self.after else None

    @property
    def sentence(self) -> str:
        if self.months_saved:
            return (
                f"{self.lump.format()} now saves {self.interest_saved.format()} "
                f"and {self.months_saved} months"
            )
        return f"{self.lump.format()} now saves {self.interest_saved.format()}"


def repay_early(track: Track, lump: Money, *, at_payment: int, strategy: Strategy) -> Repayment:
    """Model a lump sum paid after a given payment.

    The schedule before the lump is kept exactly as it was and a new
    one is built for the rest, so the comparison is between two real
    schedules rather than between a schedule and a formula.
    """
    if not lump.is_positive:
        raise LoanError("repaying nothing early is not repaying early")
    before = schedule(track)
    if not 1 <= at_payment <= len(before):
        raise LoanError(f"there is no payment {at_payment} to repay after")

    kept = before[:at_payment]
    left = kept[-1].closing - lump
    if not left.is_positive:
        return Repayment(strategy, at_payment, lump, tuple(before), tuple(kept))

    months_left = len(before) - at_payment
    if strategy is Strategy.SHORTEN_TERM:
        months_left = months_to_clear(left, track, at_payment, before[at_payment].amount)

    rest = schedule(
        Track(
            name=track.name,
            kind=track.kind,
            principal=left,
            annual_rate=track.rate_for(at_payment + 1),
            months=months_left,
            first_payment=add_months(track.first_payment, at_payment),
            method=track.method,
            rate_changes=_shifted(track.rate_changes, at_payment),
            index=_shifted(track.index, at_payment),
            base_index=track.base_index * track.factor_for(at_payment),
        )
    )
    return Repayment(
        strategy, at_payment, lump, tuple(before), (*kept, *_renumbered(rest, at_payment))
    )


def _shifted(values: Mapping[int, Decimal], by: int) -> dict[int, Decimal]:
    return {when - by: value for when, value in values.items() if when > by}


def _renumbered(payments: Sequence[Payment], by: int) -> list[Payment]:
    return [
        Payment(
            number=item.number + by,
            due=item.due,
            opening=item.opening,
            amount=item.amount,
            interest=item.interest,
            principal=item.principal,
            closing=item.closing,
            indexation=item.indexation,
            annual_rate=item.annual_rate,
        )
        for item in payments
    ]


def months_to_clear(balance: Money, track: Track, after: int, keeping: Money) -> int:
    """How many months a balance takes at a payment you choose to keep.

    Counted by walking rather than by the closed form, because the
    closed form needs a logarithm and this has to agree with the
    schedule built from it.

    An upper bound by at most one month: this counts strictly, while a
    schedule's last payment absorbs whatever is left, so a balance
    that ends a few agorot short here is cleared a month earlier
    there. `schedule` stops when the balance reaches zero, so the
    extra month costs nothing but a slightly long guess.
    """
    rate = monthly_rate(track.rate_for(after + 1))
    if not keeping.is_positive:
        raise LoanError("a payment of nothing never clears a balance")
    left = balance
    months = 0
    while left.is_positive:
        months += 1
        if months > MAX_MONTHS:
            raise LoanError("this payment never clears the balance")
        interest = _interest_on(left, rate)
        if keeping <= interest:
            raise LoanError("this payment does not cover the interest")
        left = left - (keeping - interest)
    return months


__all__ = [
    "MAX_MONTHS",
    "MONTHS_IN_YEAR",
    "PRECISION",
    "LoanError",
    "Method",
    "Mortgage",
    "Payment",
    "Repayment",
    "Strategy",
    "Track",
    "TrackKind",
    "annuity_payment",
    "balance_at",
    "index_factor",
    "monthly_rate",
    "months_to_clear",
    "payment_in",
    "rate_on",
    "repay_early",
    "schedule",
    "total_indexation",
    "total_interest",
    "total_paid",
    "total_principal",
]
