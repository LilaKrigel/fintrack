"""Tests for fintrack.ingest.normalize (work package S13).

Three things are checked hardest, because each is a way for an import to be
wrong while looking right:

* **Signs.** All three conventions must land on the same ledger meaning -
  negative is money leaving. A file read under the wrong convention imports
  cleanly with every number backwards.
* **Dates.** The format comes from the template and the charge date is derived
  from the billing day, never guessed.
* **Bad rows.** They are reported with a row number and a reason. A file with
  four unreadable lines out of 300 imports 296.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest

from fintrack.core.identity import identity_hash
from fintrack.core.money import Money
from fintrack.ingest.normalize import (
    NormalisationError,
    find_stated_charge_date,
    normalise,
    normalise_row,
)
from fintrack.ingest.readers.base import RawRow
from fintrack.ingest.templates import ColumnMap, SignConvention, Template

# ---------------------------------------------------------------------------
# Templates for each convention
# ---------------------------------------------------------------------------

SIGNED = Template(
    id="signed",
    name="One signed amount column",
    columns=ColumnMap(purchase_date=0, merchant=1, amount=2),
    date_format="%d/%m/%Y",
)

DEBIT_CREDIT = Template(
    id="debit-credit",
    name="Separate debit and credit columns",
    columns=ColumnMap(purchase_date=0, merchant=1, debit=2, credit=3),
    date_format="%d/%m/%Y",
    sign=SignConvention.DEBIT_CREDIT,
)

TYPE_COLUMN = Template(
    id="type-column",
    name="Unsigned amount plus a type column",
    columns=ColumnMap(purchase_date=0, merchant=1, amount=2, kind=3),
    date_format="%d/%m/%Y",
    sign=SignConvention.TYPE_COLUMN,
)

CARD = Template(
    id="card",
    name="A card statement: purchase date only, charges written positive",
    columns=ColumnMap(purchase_date=0, merchant=1, amount=2),
    date_format="%d/%m/%Y",
    expense_is_negative=False,
)

TWO_DATES = Template(
    id="two-dates",
    name="Purchase and charge dates, written differently",
    columns=ColumnMap(purchase_date=0, charge_date=1, merchant=2, amount=3),
    date_format="%d/%m/%Y",
    charge_date_format="%d/%m/%y",
)

FOREIGN = Template(
    id="foreign",
    name="A card statement with the original currency",
    columns=ColumnMap(
        purchase_date=0,
        merchant=1,
        amount=2,
        original_amount=3,
        original_currency=4,
    ),
    date_format="%d/%m/%Y",
)


def row(*cells: str, source_row: int = 1) -> RawRow:
    return RawRow(source_row=source_row, cells=cells)


def one(template: Template, *cells: str, **kwargs: object) -> object:
    return normalise_row(row(*cells), template, account_id=1, **kwargs)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Signs - the acceptance criterion
# ---------------------------------------------------------------------------


def test_a_signed_column_keeps_its_sign() -> None:
    expense = normalise_row(row("20/11/2026", "SUPER PHARM 042", "-142.90"), SIGNED, account_id=1)
    income = normalise_row(row("25/11/2026", "MASKORET", "12400.00"), SIGNED, account_id=1)
    assert expense.amount == Money.parse("-142.90")
    assert expense.is_expense
    assert income.amount == Money.parse("12400.00")
    assert income.is_income


def test_separate_debit_and_credit_columns_resolve_to_one_sign() -> None:
    expense = normalise_row(
        row("20/11/2026", "SUPER PHARM 042", "142.90", ""), DEBIT_CREDIT, account_id=1
    )
    income = normalise_row(
        row("25/11/2026", "MASKORET", "", "12400.00"), DEBIT_CREDIT, account_id=1
    )
    assert expense.amount == Money.parse("-142.90")
    assert income.amount == Money.parse("12400.00")


def test_a_type_column_resolves_to_one_sign() -> None:
    expense = normalise_row(
        row("20/11/2026", "SUPER PHARM 042", "142.90", "חובה"), TYPE_COLUMN, account_id=1
    )
    income = normalise_row(
        row("25/11/2026", "MASKORET", "12400.00", "זכות"), TYPE_COLUMN, account_id=1
    )
    assert expense.amount == Money.parse("-142.90")
    assert income.amount == Money.parse("12400.00")


def test_all_three_conventions_agree_on_the_same_transaction() -> None:
    """The point of the acceptance criterion, stated directly: one purchase,
    written three ways, must become one ledger meaning."""
    from_signed = normalise_row(row("20/11/2026", "AROMA", "-14.00"), SIGNED, account_id=1)
    from_columns = normalise_row(
        row("20/11/2026", "AROMA", "14.00", ""), DEBIT_CREDIT, account_id=1
    )
    from_type = normalise_row(
        row("20/11/2026", "AROMA", "14.00", "חיוב"), TYPE_COLUMN, account_id=1
    )

    amounts = {from_signed.amount, from_columns.amount, from_type.amount}
    assert amounts == {Money.parse("-14.00")}
    # And therefore the same identity: the same purchase, however it was written.
    assert len({t.identity_hash for t in (from_signed, from_columns, from_type)}) == 1


def test_a_card_file_that_writes_charges_positive_is_flipped() -> None:
    """Every row on a card statement is a charge, so many issuers do not
    bother with a sign. The template says so; normalisation applies it."""
    charge = normalise_row(row("20/11/2026", "AROMA", "14.00"), CARD, account_id=1)
    refund = normalise_row(row("21/11/2026", "AROMA", "-14.00"), CARD, account_id=1)
    assert charge.amount == Money.parse("-14.00")
    assert refund.amount == Money.parse("14.00")


def test_english_markers_work_as_well_as_hebrew() -> None:
    expense = normalise_row(row("20/11/2026", "AROMA", "14.00", "Debit"), TYPE_COLUMN, account_id=1)
    assert expense.amount == Money.parse("-14.00")


def test_a_marker_inside_a_longer_phrase_is_recognised() -> None:
    expense = normalise_row(
        row("20/11/2026", "AROMA", "14.00", "חיוב עסקה רגילה"), TYPE_COLUMN, account_id=1
    )
    assert expense.amount == Money.parse("-14.00")


def test_a_single_letter_marker_does_not_match_inside_a_word() -> None:
    """`d` means debit, but the `d` in `Standing order` does not."""
    with pytest.raises(NormalisationError, match="not a debit or credit marker"):
        normalise_row(
            row("20/11/2026", "AROMA", "14.00", "Standing order"), TYPE_COLUMN, account_id=1
        )


def test_a_zero_in_the_unused_column_is_not_a_second_amount() -> None:
    """Plenty of exports write 0.00 rather than leaving the cell empty."""
    expense = normalise_row(row("20/11/2026", "AROMA", "14.00", "0.00"), DEBIT_CREDIT, account_id=1)
    assert expense.amount == Money.parse("-14.00")


def test_both_a_debit_and_a_credit_is_ambiguous_and_reported() -> None:
    with pytest.raises(NormalisationError, match="ambiguous"):
        normalise_row(row("20/11/2026", "AROMA", "14.00", "20.00"), DEBIT_CREDIT, account_id=1)


def test_neither_a_debit_nor_a_credit_is_reported() -> None:
    with pytest.raises(NormalisationError, match="neither"):
        normalise_row(row("20/11/2026", "AROMA", "", ""), DEBIT_CREDIT, account_id=1)


def test_an_unknown_type_marker_is_reported_with_the_word() -> None:
    with pytest.raises(NormalisationError, match="not a debit or credit marker"):
        normalise_row(row("20/11/2026", "AROMA", "14.00", "העברה"), TYPE_COLUMN, account_id=1)


def test_european_separators_come_from_the_template() -> None:
    european = Template(
        id="eu",
        name="European separators",
        columns=ColumnMap(purchase_date=0, merchant=1, amount=2),
        date_format="%d.%m.%Y",
        decimal_sep=",",
        thousands_sep=".",
    )
    result = normalise_row(row("20.11.2026", "IKEA", "-1.899,00"), european, account_id=1)
    assert result.amount == Money.from_agorot(-189900)


# ---------------------------------------------------------------------------
# Dates
# ---------------------------------------------------------------------------


def test_the_date_format_comes_from_the_template_and_is_obeyed() -> None:
    """`03/04/2026` is two different days. The template decides, not a guess."""
    day_first = normalise_row(row("03/04/2026", "AROMA", "-14.00"), SIGNED, account_id=1)
    assert day_first.purchase_date == date(2026, 4, 3)

    american = Template(
        id="us",
        name="Month first",
        columns=ColumnMap(purchase_date=0, merchant=1, amount=2),
        date_format="%m/%d/%Y",
    )
    month_first = normalise_row(row("03/04/2026", "AROMA", "-14.00"), american, account_id=1)
    assert month_first.purchase_date == date(2026, 3, 4)


def test_one_date_in_the_file_sets_both_and_records_that() -> None:
    result = normalise_row(row("20/11/2026", "AROMA", "-14.00"), SIGNED, account_id=1)
    assert result.purchase_date == result.charge_date == date(2026, 11, 20)
    assert result.dates_are_same_source


def test_a_charge_date_is_derived_from_the_billing_day() -> None:
    """A purchase on 20 November on a card billing on the 10th is debited on
    10 December - a different month from the one it was spent in."""
    result = normalise_row(
        row("20/11/2026", "AROMA", "-14.00"), SIGNED, account_id=1, charge_day=10
    )
    assert result.purchase_date == date(2026, 11, 20)
    assert result.charge_date == date(2026, 12, 10)
    assert result.dates_are_same_source


def test_two_dates_in_the_file_are_both_used_and_not_flagged() -> None:
    result = normalise_row(
        row("20/11/2026", "10/12/26", "AROMA", "-14.00"), TWO_DATES, account_id=1
    )
    assert result.purchase_date == date(2026, 11, 20)
    assert result.charge_date == date(2026, 12, 10)
    assert not result.dates_are_same_source
    assert result.dates_differ()


def test_a_blank_charge_date_falls_back_to_the_billing_day() -> None:
    """The column exists; this row does not fill it."""
    result = normalise_row(
        row("20/11/2026", "", "AROMA", "-14.00"), TWO_DATES, account_id=1, charge_day=2
    )
    assert result.charge_date == date(2026, 12, 2)
    assert result.dates_are_same_source


def test_an_unreadable_date_names_the_format_it_was_tried_against() -> None:
    with pytest.raises(NormalisationError, match="%d/%m/%Y"):
        normalise_row(row("2026-11-20", "AROMA", "-14.00"), SIGNED, account_id=1)


def test_a_missing_date_is_reported() -> None:
    with pytest.raises(NormalisationError, match="no date"):
        normalise_row(row("", "AROMA", "-14.00"), SIGNED, account_id=1)


# ---------------------------------------------------------------------------
# Foreign currency
# ---------------------------------------------------------------------------


def test_a_foreign_row_keeps_both_amounts_with_the_shekel_one_primary() -> None:
    """The acceptance criterion. The billed figure is what left the account;
    the original is what the user actually spent."""
    result = normalise_row(
        row("20/11/2026", "AMAZON.COM", "-112.40", "30.00", "USD"), FOREIGN, account_id=1
    )
    assert result.amount == Money.parse("-112.40")
    assert result.currency == "ILS"
    assert result.original_amount == Money.parse("-30.00")
    assert result.original_currency == "USD"
    assert result.is_foreign_currency


def test_a_foreign_refund_keeps_both_signs_aligned() -> None:
    result = normalise_row(
        row("20/11/2026", "AMAZON.COM", "112.40", "30.00", "USD"), FOREIGN, account_id=1
    )
    assert result.amount.is_positive
    assert result.original_amount is not None
    assert result.original_amount.is_positive


@pytest.mark.parametrize(
    ("written", "expected"),
    [("USD", "USD"), ("$", "USD"), ("usd", "USD"), ("EUR", "EUR"), ("€", "EUR")],
)
def test_currency_codes_and_symbols_are_both_understood(written: str, expected: str) -> None:
    result = normalise_row(
        row("20/11/2026", "AMAZON", "-112.40", "30.00", written), FOREIGN, account_id=1
    )
    assert result.original_currency == expected


def test_a_row_in_the_account_currency_is_not_a_foreign_transaction() -> None:
    """Many card exports repeat the shekel amount in the original column."""
    result = normalise_row(
        row("20/11/2026", "SUPER PHARM", "-142.90", "142.90", "ILS"), FOREIGN, account_id=1
    )
    assert result.original_amount is None
    assert result.original_currency is None
    assert not result.is_foreign_currency


def test_a_foreign_amount_with_no_currency_imports_with_a_warning() -> None:
    """The shekel figure is right and the row belongs in the ledger. Dropping
    the original silently would not be honest, so it is reported."""
    result = normalise(
        [row("20/11/2026", "AMAZON", "-112.40", "30.00", "")],
        FOREIGN,
        account_id=1,
    )
    assert result.row_count == 1
    assert result.ok
    assert len(result.warnings) == 1
    assert "no usable currency" in result.warnings[0].reason
    assert result.transactions[0].original_amount is None


# ---------------------------------------------------------------------------
# Bad rows are reported, not raised
# ---------------------------------------------------------------------------


def test_a_file_with_bad_rows_still_imports_the_good_ones() -> None:
    """The acceptance criterion, as a whole file."""
    rows = [
        row("20/11/2026", "SUPER PHARM 042", "-142.90", source_row=5),
        row("not a date", "AROMA", "-14.00", source_row=6),
        row("22/11/2026", "PAZ 442", "-310.55", source_row=7),
        row("23/11/2026", "SHUFERSAL", "N/A", source_row=8),
        row("24/11/2026", "RAMI LEVY", "-233.10", source_row=9),
    ]
    result = normalise(rows, SIGNED, account_id=1)

    assert result.row_count == 3
    assert not result.ok
    assert [p.source_row for p in result.problems] == [6, 8]
    assert "%d/%m/%Y" in result.problems[0].reason
    assert result.problems[0].column == "purchase_date"
    assert result.problems[1].column == "amount"


def test_a_problem_reads_as_a_sentence() -> None:
    result = normalise([row("not a date", "AROMA", "-14.00", source_row=42)], SIGNED, account_id=1)
    text = str(result.problems[0])
    assert text.startswith("row 42")
    assert "purchase_date" in text
    assert "not a date" in text


def test_blank_separator_rows_are_skipped_not_reported_as_broken() -> None:
    rows = [
        row("20/11/2026", "AROMA", "-14.00", source_row=1),
        row("", "", "", source_row=2),
        row("21/11/2026", "PAZ", "-310.55", source_row=3),
    ]
    result = normalise(rows, SIGNED, account_id=1)
    assert result.row_count == 2
    assert result.ok
    assert [s.source_row for s in result.skipped] == [2]


def test_a_totals_row_is_skipped() -> None:
    template = Template(
        id="with-totals",
        name="Has a totals line",
        columns=ColumnMap(purchase_date=0, merchant=1, amount=2),
        date_format="%d/%m/%Y",
        drop_row_markers=('סה"כ',),
    )
    rows = [
        row("20/11/2026", "AROMA", "-14.00", source_row=1),
        row("", 'סה"כ לתשלום', "-14.00", source_row=2),
    ]
    result = normalise(rows, template, account_id=1)
    assert result.row_count == 1
    assert result.ok
    assert len(result.skipped) == 1


def test_a_row_too_narrow_for_the_template_is_reported() -> None:
    result = normalise([row("20/11/2026", "AROMA", source_row=3)], SIGNED, account_id=1)
    assert result.problems[0].source_row == 3
    assert "3 cells" not in result.problems[0].reason
    assert "column 2" in result.problems[0].reason


def test_a_row_with_no_description_is_reported() -> None:
    result = normalise([row("20/11/2026", "", "-14.00", source_row=4)], SIGNED, account_id=1)
    assert result.problems[0].column == "merchant"
    assert "no description" in result.problems[0].reason


def test_an_empty_file_produces_an_empty_result() -> None:
    result = normalise([], SIGNED, account_id=1)
    assert result.row_count == 0
    assert result.ok
    assert result.summary().startswith("0 transactions")


# ---------------------------------------------------------------------------
# What gets carried through
# ---------------------------------------------------------------------------


def test_the_source_row_is_kept_so_a_problem_can_be_found() -> None:
    result = normalise_row(
        row("20/11/2026", "AROMA", "-14.00", source_row=47), SIGNED, account_id=1
    )
    assert result.source_row == 47


def test_the_import_batch_is_carried_through() -> None:
    result = normalise([row("20/11/2026", "AROMA", "-14.00")], SIGNED, account_id=1, import_id=9)
    assert result.transactions[0].import_id == 9


def test_a_note_column_is_kept() -> None:
    template = Template(
        id="noted",
        name="With a note column",
        columns=ColumnMap(purchase_date=0, merchant=1, amount=2, note=3),
        date_format="%d/%m/%Y",
    )
    with_note = normalise_row(
        row("20/11/2026", "AROMA", "-14.00", "paid for Dana"), template, account_id=1
    )
    without = normalise_row(row("20/11/2026", "AROMA", "-14.00", ""), template, account_id=1)
    assert with_note.note == "paid for Dana"
    assert without.note is None


def test_every_transaction_arrives_with_an_identity() -> None:
    result = normalise_row(row("20/11/2026", "AROMA", "-14.00"), SIGNED, account_id=1)
    assert result.identity_hash == identity_hash(
        purchase_date=date(2026, 11, 20),
        amount=Money.parse("-14.00"),
        merchant_raw="AROMA",
        account_ref="1",
    )
    assert result.occurrence_index == 0


def test_the_account_reference_can_be_something_stable_across_databases() -> None:
    by_id = normalise_row(row("20/11/2026", "AROMA", "-14.00"), SIGNED, account_id=1)
    by_card = normalise_row(
        row("20/11/2026", "AROMA", "-14.00"), SIGNED, account_id=1, account_ref="visa-1234"
    )
    assert by_id.identity_hash != by_card.identity_hash
    assert by_card.account_id == 1


def test_two_identical_rows_in_one_file_share_an_identity() -> None:
    """Two real ₪14 coffees on the same day. Telling them apart from one
    re-imported coffee is deduplication's job (S14), not this module's - and
    it needs them to hash alike to do it."""
    result = normalise(
        [
            row("20/11/2026", "AROMA", "-14.00", source_row=1),
            row("20/11/2026", "AROMA", "-14.00", source_row=2),
        ],
        SIGNED,
        account_id=1,
    )
    assert result.row_count == 2
    first, second = result.transactions
    assert first.identity_hash == second.identity_hash
    assert first.source_row != second.source_row


def test_the_currency_comes_from_the_template() -> None:
    euros = Template(
        id="eur",
        name="A euro account",
        columns=ColumnMap(purchase_date=0, merchant=1, amount=2),
        date_format="%d/%m/%Y",
        currency="EUR",
    )
    result = normalise_row(row("20/11/2026", "LIDL", "-14.00"), euros, account_id=1)
    assert result.currency == "EUR"


# ---------------------------------------------------------------------------
# RawRow
# ---------------------------------------------------------------------------


def test_a_missing_cell_reads_as_empty_rather_than_failing() -> None:
    """Statement files are ragged: a row with nothing in its last column is
    often written short rather than with a trailing separator."""
    short = row("20/11/2026", "AROMA")
    assert short.cell(5) == ""
    assert short.cell(None) == ""
    assert short.cell(1) == "AROMA"


def test_cells_are_stripped_on_the_way_out() -> None:
    assert row("  20/11/2026  ", " AROMA ").cell(1) == "AROMA"


def test_row_numbers_are_one_based() -> None:
    with pytest.raises(ValueError, match="1-based"):
        RawRow(source_row=0, cells=("a",))


def test_cells_must_already_be_strings() -> None:
    """A spreadsheet cell can arrive as a float or a date. Converting is the
    reader's job, so that normalisation deals with exactly one kind of value."""
    with pytest.raises(TypeError, match="already be a string"):
        RawRow(source_row=1, cells=("20/11/2026", 14.0))  # type: ignore[arg-type]


def test_a_blank_row_knows_it_is_blank() -> None:
    assert row("", "  ", "\t").is_blank
    assert not row("", "AROMA", "").is_blank
    assert row("a", "b", "c").width == 3


# ---------------------------------------------------------------------------
# A charge date stated once, above the header
# ---------------------------------------------------------------------------

STATES_ITS_CHARGE_DATE = Template(
    id="states-charge-date",
    name="A card statement that prints its charge date in the title block",
    columns=ColumnMap(purchase_date=0, merchant=1, amount=2),
    date_format="%d/%m/%Y",
    expense_is_negative=False,
    header_row=3,
    charge_date_line=r"לחיוב ב-(\d{2}/\d{2}/\d{4})",
)

TITLE_BLOCK = (
    row("פירוט עסקאות לכרטיס ויזה המסתיים ב-0000", source_row=1),
    row("", source_row=2),
    row("עסקאות לחיוב ב-02/01/2027: 5,276.53 ₪", source_row=3),
    row("תאריך עסקה", "שם בית עסק", "סכום חיוב", source_row=4),
)


def test_the_charge_date_is_read_out_of_the_sentence_that_states_it() -> None:
    assert find_stated_charge_date(TITLE_BLOCK, STATES_ITS_CHARGE_DATE) == date(2027, 1, 2)


def test_a_template_that_names_no_such_sentence_looks_for_none() -> None:
    """The control. Same rows, a template without the field: nothing is
    found, and no amount of date-shaped text in a title block changes that."""
    assert find_stated_charge_date(TITLE_BLOCK, CARD) is None


def test_only_the_rows_above_the_header_are_searched() -> None:
    """A data row holds a date on every statement ever written. If the
    search ran past the header, the first transaction of a file would be
    read as the whole file's charge date - and it would look right.
    """
    rows = (
        *TITLE_BLOCK[:2],
        row("", source_row=3),  # the sentence is gone from the title block
        row("תאריך עסקה", "שם בית עסק", "סכום חיוב", source_row=4),
        row("20/12/2026", "לחיוב ב-31/12/2026", "64.20", source_row=5),
    )
    assert find_stated_charge_date(rows, STATES_ITS_CHARGE_DATE) is None


def test_a_sentence_that_is_there_but_unreadable_stops_the_import() -> None:
    """Not a fallback to the billing day. A pattern that matched means the
    template believes this file states its charge date, and a date it cannot
    parse means the template is wrong about this file - which is worth
    saying rather than papering over with a plausible substitute.
    """
    template = replace(STATES_ITS_CHARGE_DATE, charge_date_format="%Y-%m-%d")
    with pytest.raises(NormalisationError, match="02/01/2027"):
        find_stated_charge_date(TITLE_BLOCK, template)


def test_a_stated_date_overrules_the_billing_day() -> None:
    purchase = row("20/12/2026", "מכולת הפינה", "64.20", source_row=5)
    stated = normalise_row(
        purchase,
        STATES_ITS_CHARGE_DATE,
        account_id=1,
        charge_day=10,
        stated_charge_date=date(2027, 1, 2),
    )
    derived = normalise_row(purchase, STATES_ITS_CHARGE_DATE, account_id=1, charge_day=10)

    assert stated.charge_date == date(2027, 1, 2)
    assert derived.charge_date == date(2027, 1, 10)
    assert not stated.dates_are_same_source, "the file said it, so it was not inferred"
    assert derived.dates_are_same_source


def test_a_charge_date_column_still_beats_a_stated_date() -> None:
    """Per row is more specific than once per file. A statement carrying
    both would be unusual, but the order has to be decided rather than
    discovered.
    """
    transaction = normalise_row(
        row("20/11/2026", "01/12/26", "מכולת הפינה", "64.20"),
        TWO_DATES,
        account_id=1,
        stated_charge_date=date(2027, 1, 2),
    )
    assert transaction.charge_date == date(2026, 12, 1)


def test_the_sentence_is_found_through_bidi_marks_and_hard_spaces() -> None:
    """Written as escapes, because these characters are invisible.

    A right-to-left sentence with a Latin-digit date in it is where a
    program that wrote the file puts a right-to-left mark: around the
    number, so that it reads the right way round. A no-break space turns up
    for the same reason. Neither is visible to the person who wrote the
    pattern, so the row is normalised before it is searched - and a pattern
    that only ever matched clean text would be a pattern that works on the
    fixture and not on the file.
    """
    rlm = "\u200f"
    nbsp = "\u00a0"
    rows = (
        *TITLE_BLOCK[:2],
        row(f"עסקאות{nbsp}לחיוב ב-{rlm}02/01/2027: 5,276.53 ₪", source_row=3),
        TITLE_BLOCK[3],
    )
    assert find_stated_charge_date(rows, STATES_ITS_CHARGE_DATE) == date(2027, 1, 2)
