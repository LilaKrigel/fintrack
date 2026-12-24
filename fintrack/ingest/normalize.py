"""Raw cells plus a template become transactions.

This is where a statement stops being a grid of strings and starts being
money. Four decisions happen here, and each one is a place where an import can
be quietly wrong rather than loudly broken:

1. **The date** is parsed with the format the template names, never inferred.
   `03/04/2026` is two different days and the file does not say which.
2. **The sign** is resolved to one signed amount. Negative is money leaving
   the account, everywhere past this module - banks express that three
   different ways and none of them survives into the ledger.
3. **The charge date** comes from the file when the file says it - a column
   per row, or one sentence above the header - and is derived from the
   billing day only when it does not, because an Israeli card purchase and
   its debit are different events in different months.
4. **A foreign purchase keeps both numbers.** The shekel figure the card
   actually billed is the amount; the original currency and sum are kept
   beside it, because the exchange rate is information the user paid for.

**Bad rows are reported, not raised.** A statement with four unreadable lines
out of 300 should import 296 and hand back four specific complaints with row
numbers, not refuse. The only thing that raises here is a template that cannot
work at all.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Final

from fintrack.core.dates import DateError, israeli_billing_cycle, parse_date
from fintrack.core.identity import identity_hash
from fintrack.core.models import Transaction
from fintrack.core.money import Money
from fintrack.ingest.readers.base import HEADER_SEARCH_DEPTH, RawRow
from fintrack.ingest.templates import SignConvention, Template, normalise_header

_CURRENCY_SYMBOLS: Final[dict[str, str]] = {
    "₪": "ILS",
    'ש"ח': "ILS",
    "$": "USD",
    "€": "EUR",
    "£": "GBP",
    "¥": "JPY",
}

_MIN_CONTAINMENT_LENGTH: Final = 2
"""Markers shorter than this are matched only exactly. `"d"` for debit must
not match the `d` inside a description."""


class NormalisationError(ValueError):
    """One row could not be turned into a transaction."""

    def __init__(self, reason: str, *, column: str | None = None, raw: str = "") -> None:
        super().__init__(reason)
        self.reason = reason
        self.column = column
        self.raw = raw


class _SkipRow(Exception):  # noqa: N818 - control flow, never surfaced
    """This row is deliberately not a transaction: a blank or a totals line."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class RowProblem:
    """Something wrong with one row, described well enough to go and look."""

    source_row: int
    reason: str
    column: str | None = None
    raw: str = ""

    def __str__(self) -> str:
        where = f" ({self.column})" if self.column else ""
        what = f": {self.raw!r}" if self.raw else ""
        return f"row {self.source_row}{where} - {self.reason}{what}"


@dataclass(frozen=True, slots=True)
class NormalisationResult:
    """What a file turned into, including what it did not."""

    transactions: tuple[Transaction, ...] = ()
    problems: tuple[RowProblem, ...] = ()
    skipped: tuple[RowProblem, ...] = ()
    warnings: tuple[RowProblem, ...] = ()
    """Rows that imported, but with something lost or assumed. A foreign
    amount whose currency column was blank lands here: the shekel figure is
    right and the row belongs in the ledger, but the user should know the
    original was dropped."""

    @property
    def ok(self) -> bool:
        return not self.problems

    @property
    def row_count(self) -> int:
        return len(self.transactions)

    def summary(self) -> str:
        return (
            f"{len(self.transactions)} transactions, "
            f"{len(self.problems)} unreadable, "
            f"{len(self.skipped)} skipped, "
            f"{len(self.warnings)} with warnings"
        )


# ---------------------------------------------------------------------------
# The entry point
# ---------------------------------------------------------------------------


def find_stated_charge_date(rows: Sequence[RawRow], template: Template) -> date | None:
    """The one charge date a statement prints above its header, if it does.

    Cal's Excel download says `עסקאות לחיוב ב-02/01/2027` in the title block
    and gives no charge-date column at all. That sentence is the file's own
    answer to a question this module would otherwise have to model, so it is
    worth the few lines it takes to read.

    Only the rows above the header are searched. Below it every row holds a
    date, and a pattern loose enough to find a sentence would find one of
    those instead; the title block is where a statement talks about itself.

    A pattern that matches but whose date will not parse raises. That is the
    "template that cannot work at all" case from this module's docstring: the
    alternative is to fall back to the billing day and give every row of the
    file a date that is quietly wrong, which is the failure this whole
    function exists to prevent.
    """
    if template.charge_date_line is None:
        return None

    limit = template.header_row if template.header_row is not None else HEADER_SEARCH_DEPTH
    pattern = re.compile(template.charge_date_line)
    fmt = template.charge_date_format or template.date_format

    for row in rows[:limit]:
        found = pattern.search(normalise_header(" ".join(row.cells)))
        if found is None:
            continue
        text = found.group(1)
        try:
            return parse_date(text, fmt)
        except DateError as exc:
            raise NormalisationError(
                f"the statement says it is charged on {text!r}, which is not "
                f"a date in the format {fmt!r} this template expects",
                column="charge_date_line",
                raw=text,
            ) from exc
    return None


def normalise(
    rows: Iterable[RawRow],
    template: Template,
    *,
    account_id: int,
    account_ref: str | None = None,
    charge_day: int | None = None,
    cutoff_days: int = 0,
    stated_charge_date: date | None = None,
    import_id: int | None = None,
) -> NormalisationResult:
    """Turn every readable row into a transaction and describe the rest.

    `charge_day` is the account's billing day and is what lets a card file
    carrying one date per row produce a correct charge date. Without it, a
    single-date file sets both dates to the one it has, which is honest but
    less useful - and `dates_are_same_source` records that either way.

    `stated_charge_date` is the date the file printed above its header, from
    `find_stated_charge_date`. It beats the billing day, because a statement
    saying when it is charged is a fact and a billing cycle is a model.

    `account_ref` is what the identity hash is computed against. It defaults
    to the account id, which is right for a single database; passing a stable
    external reference instead (a masked card number, say) makes hashes
    comparable across databases.
    """
    reference = account_ref if account_ref is not None else str(account_id)

    transactions: list[Transaction] = []
    problems: list[RowProblem] = []
    skipped: list[RowProblem] = []
    warnings: list[RowProblem] = []

    for row in rows:
        try:
            transaction, row_warnings = _normalise_one(
                row,
                template,
                account_id=account_id,
                account_ref=reference,
                charge_day=charge_day,
                cutoff_days=cutoff_days,
                stated_charge_date=stated_charge_date,
                import_id=import_id,
            )
        except _SkipRow as skip:
            skipped.append(RowProblem(row.source_row, skip.reason))
        except NormalisationError as problem:
            problems.append(RowProblem(row.source_row, problem.reason, problem.column, problem.raw))
        else:
            transactions.append(transaction)
            warnings.extend(row_warnings)

    return NormalisationResult(
        transactions=tuple(transactions),
        problems=tuple(problems),
        skipped=tuple(skipped),
        warnings=tuple(warnings),
    )


def normalise_row(
    row: RawRow,
    template: Template,
    *,
    account_id: int,
    account_ref: str | None = None,
    charge_day: int | None = None,
    cutoff_days: int = 0,
    stated_charge_date: date | None = None,
    import_id: int | None = None,
) -> Transaction:
    """One row, raising on anything wrong. Convenient in tests; `normalise`
    is what an import uses."""
    transaction, _ = _normalise_one(
        row,
        template,
        account_id=account_id,
        account_ref=account_ref if account_ref is not None else str(account_id),
        charge_day=charge_day,
        cutoff_days=cutoff_days,
        stated_charge_date=stated_charge_date,
        import_id=import_id,
    )
    return transaction


def _normalise_one(
    row: RawRow,
    template: Template,
    *,
    account_id: int,
    account_ref: str,
    charge_day: int | None,
    cutoff_days: int,
    stated_charge_date: date | None,
    import_id: int | None,
) -> tuple[Transaction, list[RowProblem]]:
    if row.is_blank:
        raise _SkipRow("a blank separator row")
    if template.is_dropped_row(row.cells):
        raise _SkipRow("matches one of the template's drop markers")
    if row.width < template.minimum_columns:
        raise NormalisationError(
            f"the row has {row.width} cells but the template reads "
            f"column {template.columns.highest_position}"
        )

    merchant_raw = row.cell(template.columns.merchant)
    if not merchant_raw:
        raise NormalisationError("no description", column="merchant")

    purchase, charge, same_source = _resolve_dates(
        row,
        template,
        charge_day=charge_day,
        cutoff_days=cutoff_days,
        stated_charge_date=stated_charge_date,
    )
    amount = _resolve_amount(row, template)
    original_amount, original_currency, warnings = _resolve_original(row, template, amount)

    note = row.cell(template.columns.note) or None

    transaction = Transaction(
        account_id=account_id,
        purchase_date=purchase,
        charge_date=charge,
        amount=amount,
        merchant_raw=merchant_raw,
        identity_hash=identity_hash(
            purchase_date=purchase,
            amount=amount,
            merchant_raw=merchant_raw,
            account_ref=account_ref,
        ),
        dates_are_same_source=same_source,
        currency=template.currency,
        original_amount=original_amount,
        original_currency=original_currency,
        note=note,
        import_id=import_id,
        source_row=row.source_row,
    )
    return transaction, [RowProblem(row.source_row, reason) for reason in warnings]


# ---------------------------------------------------------------------------
# Dates
# ---------------------------------------------------------------------------


def _resolve_dates(
    row: RawRow,
    template: Template,
    *,
    charge_day: int | None,
    cutoff_days: int,
    stated_charge_date: date | None = None,
) -> tuple[date, date, bool]:
    """Both dates, and whether the file actually distinguished them.

    Three places a charge date can come from, in this order, and the order is
    the whole point: the row's own column, the sentence the statement printed
    above its header, and - only when the file said nothing either way - the
    account's billing day. A file that states the answer is never overruled
    by a model of it.

    `dates_are_same_source` means the file carried one date, not that the two
    dates are equal. It is False for both of the first two, because in both
    the file said when the money moves; it is True only for the derived case,
    where the second date is inferred - which a report needs to know before
    it claims precision it does not have.
    """
    purchase_text = row.cell(template.columns.purchase_date)
    if not purchase_text:
        raise NormalisationError("no date", column="purchase_date")
    try:
        purchase = parse_date(purchase_text, template.date_format)
    except DateError as exc:
        raise NormalisationError(
            f"unreadable as {template.date_format}: {exc}",
            column="purchase_date",
            raw=purchase_text,
        ) from exc

    charge_text = row.cell(template.columns.charge_date)
    if charge_text:
        fmt = template.charge_date_format or template.date_format
        try:
            return purchase, parse_date(charge_text, fmt), False
        except DateError as exc:
            raise NormalisationError(
                f"unreadable as {fmt}: {exc}", column="charge_date", raw=charge_text
            ) from exc

    if stated_charge_date is not None:
        return purchase, stated_charge_date, False

    if charge_day is not None:
        cycle = israeli_billing_cycle(purchase, charge_day, cutoff_days=cutoff_days)
        return purchase, cycle.charge_date, True

    return purchase, purchase, True


# ---------------------------------------------------------------------------
# Signs
# ---------------------------------------------------------------------------


def _parse_money(text: str, template: Template, column: str) -> Money:
    try:
        return Money.parse(
            text, decimal_sep=template.decimal_sep, thousands_sep=template.thousands_sep
        )
    except (ValueError, TypeError) as exc:
        raise NormalisationError(
            f"unreadable as an amount: {exc}", column=column, raw=text
        ) from exc


def _resolve_amount(row: RawRow, template: Template) -> Money:
    """One signed amount, whichever of the three conventions the file uses."""
    if template.sign is SignConvention.SIGNED:
        return _signed_amount(row, template)
    if template.sign is SignConvention.DEBIT_CREDIT:
        return _debit_credit_amount(row, template)
    return _type_column_amount(row, template)


def _signed_amount(row: RawRow, template: Template) -> Money:
    text = row.cell(template.columns.amount)
    if not text:
        raise NormalisationError("no amount", column="amount")
    amount = _parse_money(text, template, "amount")
    # A card statement often writes every charge as a positive number, because
    # every row on it is a charge. The template says which way round it is.
    return amount if template.expense_is_negative else -amount


def _debit_credit_amount(row: RawRow, template: Template) -> Money:
    debit_text = row.cell(template.columns.debit)
    credit_text = row.cell(template.columns.credit)

    debit = _parse_money(debit_text, template, "debit") if debit_text else None
    credit = _parse_money(credit_text, template, "credit") if credit_text else None

    # Some exports fill the unused side with a zero rather than leaving it
    # empty, which is not the same as the row having two amounts.
    if debit is not None and debit.is_zero:
        debit = None
    if credit is not None and credit.is_zero:
        credit = None

    if debit is not None and credit is not None:
        raise NormalisationError(
            f"both a debit ({debit_text}) and a credit ({credit_text}); the direction is ambiguous",
            column="debit/credit",
        )
    if debit is not None:
        return -abs(debit)
    if credit is not None:
        return abs(credit)
    raise NormalisationError("neither a debit nor a credit amount", column="debit/credit")


def _type_column_amount(row: RawRow, template: Template) -> Money:
    text = row.cell(template.columns.amount)
    if not text:
        raise NormalisationError("no amount", column="amount")
    amount = abs(_parse_money(text, template, "amount"))

    marker_raw = row.cell(template.columns.kind)
    if not marker_raw:
        raise NormalisationError("no debit or credit marker", column="kind")

    is_debit = _matches_marker(marker_raw, template.debit_markers)
    is_credit = _matches_marker(marker_raw, template.credit_markers)

    if is_debit and is_credit:
        raise NormalisationError(
            "matches both a debit and a credit marker", column="kind", raw=marker_raw
        )
    if is_debit:
        return -amount
    if is_credit:
        return amount
    raise NormalisationError(
        "not a debit or credit marker this template knows", column="kind", raw=marker_raw
    )


def _matches_marker(text: str, markers: Iterable[str]) -> bool:
    """Exact match, or containment for markers long enough to be unambiguous."""
    value = normalise_header(text)
    if not value:
        return False
    for marker in markers:
        normalised = normalise_header(marker)
        if not normalised:
            continue
        if value == normalised:
            return True
        if len(normalised) >= _MIN_CONTAINMENT_LENGTH and normalised in value:
            return True
    return False


# ---------------------------------------------------------------------------
# Foreign currency
# ---------------------------------------------------------------------------


def _resolve_original(
    row: RawRow, template: Template, amount: Money
) -> tuple[Money | None, str | None, list[str]]:
    """The pre-conversion amount, when the file carries one.

    The shekel figure stays the primary amount: it is what actually left the
    account, and a report that summed original amounts would be adding dollars
    to euros. The original is kept beside it because the user paid for that
    conversion and may want to see the rate they got.
    """
    warnings: list[str] = []
    amount_text = row.cell(template.columns.original_amount)
    currency_text = row.cell(template.columns.original_currency)

    if not amount_text and not currency_text:
        return None, None, warnings

    if not amount_text:
        return None, None, warnings

    currency = _currency_code(currency_text)
    if currency is None:
        warnings.append(
            f"an original amount of {amount_text!r} with no usable currency "
            f"({currency_text!r}); keeping only the billed amount"
        )
        return None, None, warnings

    if currency == template.currency:
        # Not a foreign transaction at all: the file simply repeats the sum.
        return None, None, warnings

    original = _parse_money(amount_text, template, "original_amount")
    # The original follows the direction of the billed amount: a refund in
    # dollars is a refund in shekels.
    signed = -abs(original) if amount.is_negative else abs(original)
    return signed, currency, warnings


def _currency_code(text: str) -> str | None:
    cleaned = text.strip()
    if not cleaned:
        return None
    if cleaned in _CURRENCY_SYMBOLS:
        return _CURRENCY_SYMBOLS[cleaned]
    for symbol, code in _CURRENCY_SYMBOLS.items():
        if symbol in cleaned:
            return code
    letters = "".join(ch for ch in cleaned if ch.isalpha()).upper()
    if len(letters) == 3:
        return letters
    return None
