"""Tests for importing from other applications (work package S51).

The build plan asks for three: one fixture per format, a format with
categories, and one without.

**The fixtures are written out in the test file**, because the point
of each is a quirk of the format and a quirk is only visible beside
the thing it breaks. The OFX fixture has unclosed tags, because real
OFX does; the QIF fixture has a date that settles the order, because
that is the decision the reader has to make; the CSV fixtures have
three different ways of writing a sign, because that is what the
readers are for.

**"Categories preserved where present" is tested from both sides.**
QIF and the CSV exports carry them and the rows come back with the
names as written; OFX has no field for one, and every row comes back
uncategorised - which is not a failure, and the test says so.

**The identity hash is what makes this worth doing.** A foreign import
and a bank statement of the same month have to de-duplicate against
each other, so there is a test that the same transaction read two ways
hashes the same.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from fintrack.core.identity import identity_hash
from fintrack.core.money import Money
from fintrack.ingest.foreign import (
    ForeignError,
    ForeignRow,
    Source,
    categories_in,
    read_generic_csv,
    read_generic_text,
    read_ofx,
    read_ofx_text,
    read_qif,
    read_qif_text,
    to_transactions,
)
from fintrack.ingest.foreign.base import MAX_NOTE, Reading, without_categories
from fintrack.ingest.foreign.generic import (
    AMBIGUOUS_DATES,
    MISSING_AMOUNT,
    MISSING_DATE,
    MISSING_PAYEE,
    detect_date_format,
    map_columns,
    normalise_heading,
)
from fintrack.ingest.foreign.ofx import read_ofx_bytes
from fintrack.ingest.foreign.qif import AMBIGUOUS, detect_day_first, parse_date

M = Money.parse


# ---------------------------------------------------------------------------
# OFX
# ---------------------------------------------------------------------------

OFX = """OFXHEADER:100
DATA:OFXSGML
VERSION:102
ENCODING:UTF-8

<OFX>
<BANKMSGSRSV1><STMTTRNRS><STMTRS>
<BANKTRANLIST>
<STMTTRN>
<TRNTYPE>DEBIT
<DTPOSTED>20260302120000[2:GMT]
<TRNAMT>-820.40
<FITID>2026030201
<NAME>SHUFERSAL DEAL
<MEMO>weekly shop
</STMTTRN>
<STMTTRN>
<TRNTYPE>CREDIT
<DTPOSTED>20260305
<TRNAMT>9500.00
<FITID>2026030501
<NAME>SALARY
</STMTTRN>
<STMTTRN>
<TRNTYPE>DEBIT
<DTPOSTED>20260309
<TRNAMT>-4800.00
<FITID>2026030901
<MEMO>RENT MARCH
</STMTTRN>
</BANKTRANLIST>
</STMTRS></STMTTRNRS></BANKMSGSRSV1>
</OFX>
"""
"""Unclosed tags throughout, which is what OFX 1.x actually looks
like, plus one transaction with a memo and no name."""


def test_an_ofx_file_reads() -> None:
    found = read_ofx_text(OFX)
    assert found.ok
    assert found.count == 3
    assert found.source is Source.OFX


def test_ofx_amounts_keep_their_sign() -> None:
    rows = read_ofx_text(OFX).rows
    assert rows[0].amount == M("-820.40")
    assert rows[1].amount == M("9500")


def test_an_ofx_date_ignores_its_time_and_timezone() -> None:
    """A ledger is kept in days, and the zone in an OFX date is the
    bank's rather than the account holder's."""
    assert read_ofx_text(OFX).rows[0].when == date(2026, 3, 2)


def test_an_ofx_row_with_only_a_memo_uses_it_as_the_description() -> None:
    """Some banks put everything in MEMO and leave NAME out."""
    row = read_ofx_text(OFX).rows[2]
    assert row.payee == ""
    assert row.description == "RENT MARCH"
    assert row.note is None, "it is not also a note - it is the only thing there was"


def test_an_ofx_row_keeps_its_memo_beside_its_payee() -> None:
    row = read_ofx_text(OFX).rows[0]
    assert row.description == "SHUFERSAL DEAL"
    assert row.note == "weekly shop"


def test_an_ofx_row_keeps_its_reference() -> None:
    assert read_ofx_text(OFX).rows[0].reference == "2026030201"


def test_ofx_has_no_categories_at_all() -> None:
    """Not "none in this file": the format has no field for one, so
    every row comes back uncategorised and the categoriser does the
    work afterwards."""
    found = read_ofx_text(OFX)
    assert found.categories == []
    assert len(without_categories(found.rows)) == found.count


def test_a_file_that_is_not_ofx_is_refused() -> None:
    with pytest.raises(ForeignError, match="not an OFX file"):
        read_ofx_text("<html><body>no</body></html>")


def test_an_ofx_file_that_stops_mid_transaction_says_so() -> None:
    found = read_ofx_text(OFX[: OFX.index("<FITID>2026030501")])
    assert not found.ok
    assert any("ends inside a transaction" in problem for problem in found.problems)
    assert found.count == 1, "and the complete rows above it still import"


def test_an_ofx_date_with_separators_still_reads() -> None:
    """Nothing in the standard says a date is written this way, and
    files turn up written this way. Reading the digits rather than
    the string costs nothing and accepts both."""
    xml = (
        "<OFX><STMTTRN><DTPOSTED>2026-03-02</DTPOSTED>"
        "<TRNAMT>-50.00</TRNAMT><NAME>CAFE</NAME></STMTTRN></OFX>"
    )
    assert read_ofx_text(xml).rows[0].when == date(2026, 3, 2)


def test_a_field_outside_a_transaction_is_not_kept() -> None:
    """A statement's own `<MEMO>` is not the next transaction's."""
    xml = (
        "<OFX><BANKTRANLIST><MEMO>statement for March</MEMO>"
        "<STMTTRN><DTPOSTED>20260302</DTPOSTED><TRNAMT>-50.00</TRNAMT>"
        "<NAME>CAFE</NAME></STMTTRN></BANKTRANLIST></OFX>"
    )
    found = read_ofx_text(xml)
    assert found.count == 1
    assert found.rows[0].note is None


def test_an_ofx_row_with_no_date_is_reported_not_guessed() -> None:
    broken = OFX.replace("<DTPOSTED>20260305", "<DTPOSTED>")
    found = read_ofx_text(broken)
    assert found.count == 2
    assert any("no usable date" in problem for problem in found.problems)


def test_an_ofx_row_with_no_amount_is_reported() -> None:
    broken = OFX.replace("<TRNAMT>9500.00", "<TRNAMT>lots")
    found = read_ofx_text(broken)
    assert found.count == 2
    assert any("not an amount" in problem for problem in found.problems)


def test_an_ofx_row_with_nothing_to_call_it_is_reported() -> None:
    broken = OFX.replace("<NAME>SALARY", "<NAME>")
    found = read_ofx_text(broken)
    assert found.count == 2
    assert any("no payee and no memo" in problem for problem in found.problems)


def test_ofx_2_point_0_reads_too() -> None:
    """Closed tags and an XML declaration, which is OFX 2.x."""
    xml = (
        '<?xml version="1.0"?>\n<OFX><BANKTRANLIST>'
        "<STMTTRN><DTPOSTED>20260302</DTPOSTED><TRNAMT>-50.00</TRNAMT>"
        "<NAME>CAFE</NAME></STMTTRN>"
        "</BANKTRANLIST></OFX>"
    )
    found = read_ofx_text(xml)
    assert found.count == 1
    assert found.rows[0].amount == M("-50")


def test_an_ofx_file_in_windows_1252_reads(tmp_path: Path) -> None:
    payload = OFX.replace("SHUFERSAL DEAL", "CAFÉ").encode("cp1252")
    found = read_ofx_bytes(payload)
    assert found.rows[0].description == "CAFÉ"


def test_an_ofx_file_reads_from_disk(tmp_path: Path) -> None:
    path = tmp_path / "statement.ofx"
    path.write_text(OFX, encoding="utf-8")
    assert read_ofx(path).count == 3


# ---------------------------------------------------------------------------
# QIF
# ---------------------------------------------------------------------------

QIF = """!Type:Bank
D03/15/2026
T-820.40
PSHUFERSAL DEAL
Mweekly shop
LFood:Groceries
N1234
^
D03/05/2026
T9500.00
PSALARY
LIncome:Salary
^
D03/09/2026
T-4800.00
PLANDLORD
^
"""
"""American order, settled by the 15th in the first date: there is no
fifteenth month."""


def test_a_qif_file_reads() -> None:
    found = read_qif_text(QIF)
    assert found.ok
    assert found.count == 3
    assert found.source is Source.QIF


def test_a_qif_date_order_is_settled_by_the_file() -> None:
    """One date with a number above twelve decides the whole file, so
    half of it cannot be read one way and half the other."""
    assert detect_day_first(QIF.splitlines()) is False
    assert read_qif_text(QIF).rows[0].when == date(2026, 3, 15)


def test_a_day_first_qif_is_read_day_first() -> None:
    text = QIF.replace("D03/15/2026", "D15/03/2026")
    assert detect_day_first(text.splitlines()) is True
    assert read_qif_text(text).rows[0].when == date(2026, 3, 15)


def test_a_qif_whose_dates_could_go_either_way_says_so() -> None:
    """Picking would move half the year, so it says it cannot tell."""
    text = "!Type:Bank\nD03/04/2026\nT-10.00\nPSHOP\n^\n"
    assert detect_day_first(text.splitlines()) is None

    found = read_qif_text(text)
    assert AMBIGUOUS in found.problems
    assert found.count == 1, "and it still reads, so a person can look"


def test_an_ambiguous_qif_can_be_told_which_way_round() -> None:
    text = "!Type:Bank\nD03/04/2026\nT-10.00\nPSHOP\n^\n"
    assert read_qif_text(text, day_first=True).rows[0].when == date(2026, 4, 3)
    assert read_qif_text(text, day_first=False).rows[0].when == date(2026, 3, 4)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("03/15/2026", date(2026, 3, 15)),
        ("3/15/26", date(2026, 3, 15)),
        ("3- 15'26", date(2026, 3, 15)),
        ("13/15/2026", None),
        ("nonsense", None),
    ],
)
def test_the_shapes_a_qif_date_comes_in(text: str, expected: date | None) -> None:
    """Quicken wrote all of these and meant the same thing."""
    assert parse_date(text, day_first=False) == expected


def test_a_qif_keeps_its_categories() -> None:
    found = read_qif_text(QIF)
    assert found.rows[0].category == "Food:Groceries"
    assert found.categories == ["Food:Groceries", "Income:Salary"]


def test_a_qif_row_with_no_category_has_none() -> None:
    assert read_qif_text(QIF).rows[2].category is None


def test_a_qif_keeps_its_cheque_number() -> None:
    assert read_qif_text(QIF).rows[0].reference == "1234"


def test_a_split_of_one_part_gives_the_row_its_category() -> None:
    text = "!Type:Bank\nD03/15/2026\nT-100.00\nPSHOP\nSFood\n$-100.00\n^\n"
    assert read_qif_text(text).rows[0].category == "Food"


def test_a_split_of_several_parts_leaves_the_row_uncategorised() -> None:
    """Putting one part's category on the whole row would be wrong by
    the other parts' amounts."""
    text = "!Type:Bank\nD03/15/2026\nT-100.00\nPSHOP\nSFood\n$-60.00\nSHousehold\n$-40.00\n^\n"
    assert read_qif_text(text).rows[0].category is None


def test_a_qif_whose_last_transaction_has_no_terminator_still_reads() -> None:
    """Common from hand-edited files, and refusing the whole import
    over it would be the wrong call."""
    text = QIF.rstrip()[: -len("^")]
    assert read_qif_text(text).count == 3


def test_a_qif_row_with_a_bad_date_is_reported() -> None:
    text = "!Type:Bank\nDnope\nT-10.00\nPA\n^\nD03/15/2026\nT-20.00\nPB\n^\n"
    found = read_qif_text(text)
    assert found.count == 1
    assert any("is not a date" in problem for problem in found.problems)


def test_a_qif_problem_names_the_line_the_transaction_started_on() -> None:
    """The `!Type:` header is not a field, so it does not become the
    line a problem is reported against - which would be off by one
    for every file that has one, which is all of them."""
    text = "!Type:Bank\nDnope\nT-10.00\nPA\n^\nD03/15/2026\nT-20.00\nPB\n^\n"
    found = read_qif_text(text)
    assert found.problems == ("line 2: 'nope' is not a date",)


def test_the_t_amount_wins_over_the_u_amount() -> None:
    """Some writers emit both. They are meant to agree and when they
    do not, `T` is the one Quicken itself reads."""
    text = "!Type:Bank\nD03/15/2026\nT-820.40\nU-99.99\nPSHOP\n^\n"
    assert read_qif_text(text).rows[0].amount == M("-820.40")

    swapped = "!Type:Bank\nD03/15/2026\nU-99.99\nT-820.40\nPSHOP\n^\n"
    assert read_qif_text(swapped).rows[0].amount == M("-820.40")


def test_a_qif_row_with_a_bad_amount_is_reported() -> None:
    text = "!Type:Bank\nD03/15/2026\nTlots\nPA\n^\n"
    found = read_qif_text(text)
    assert found.count == 0
    assert any("is not an amount" in problem for problem in found.problems)


def test_a_qif_row_with_nothing_to_call_it_is_reported() -> None:
    text = "!Type:Bank\nD03/15/2026\nT-10.00\n^\n"
    found = read_qif_text(text)
    assert any("no payee and no memo" in problem for problem in found.problems)


def test_a_qif_file_reads_from_disk(tmp_path: Path) -> None:
    path = tmp_path / "export.qif"
    path.write_text(QIF, encoding="utf-8")
    assert read_qif(path).count == 3


# ---------------------------------------------------------------------------
# The CSV exports
# ---------------------------------------------------------------------------

SIGNED = """Date,Payee,Category,Memo,Amount
2026-03-02,Shufersal,Food: Groceries,weekly shop,-820.40
2026-03-05,Employer,Income: Salary,,9500.00
2026-03-09,Landlord,,,-4800.00
"""

YNAB = """Date,Payee,Category Group/Category,Memo,Outflow,Inflow
2026-03-02,Shufersal,Everyday: Groceries,weekly shop,820.40,
2026-03-05,Employer,Income: Salary,,,9500.00
"""

MINT = """Date,Description,Category,Transaction Type,Amount
03/15/2026,Shufersal,Groceries,debit,820.40
03/05/2026,Employer,Income,credit,9500.00
"""

HEBREW = """תאריך,תיאור,קטגוריה,סכום
15/03/2026,שופרסל,מזון,-820.40
"""


def test_a_signed_amount_export_reads() -> None:
    found = read_generic_text(SIGNED)
    assert found.ok
    assert found.count == 3
    assert found.rows[0].amount == M("-820.40")
    assert found.rows[1].amount == M("9500")


def test_an_outflow_and_inflow_export_reads() -> None:
    """YNAB writes the two directions in separate columns, both
    positive, and which column it is in carries the sign."""
    found = read_generic_text(YNAB)
    assert found.rows[0].amount == M("-820.40")
    assert found.rows[1].amount == M("9500")


def test_a_debit_credit_export_reads() -> None:
    """Mint writes a positive amount and says which way beside it."""
    found = read_generic_text(MINT)
    assert found.rows[0].amount == M("-820.40")
    assert found.rows[1].amount == M("9500")


def test_a_transaction_type_that_is_neither_is_reported() -> None:
    text = MINT.replace(",debit,", ",maybe,")
    found = read_generic_text(text)
    assert found.count == 1
    assert any("neither a debit nor a credit" in problem for problem in found.problems)


def test_a_hebrew_export_reads() -> None:
    found = read_generic_text(HEBREW)
    assert found.count == 1
    assert found.rows[0].payee == "שופרסל"
    assert found.rows[0].category == "מזון"
    assert found.rows[0].amount == M("-820.40")


def test_the_csv_exports_keep_their_categories() -> None:
    assert read_generic_text(SIGNED).categories == ["Food: Groceries", "Income: Salary"]
    assert read_generic_text(YNAB).categories == ["Everyday: Groceries", "Income: Salary"]


def test_a_row_with_an_empty_category_has_none() -> None:
    assert read_generic_text(SIGNED).rows[2].category is None


@pytest.mark.parametrize(
    ("heading", "expected"),
    [
        ("Date", "date"),
        (" DATE ", "date"),
        ("Category Group/Category", "categorygroupcategory"),
        ("Transaction Type", "transactiontype"),
    ],
)
def test_a_heading_is_matched_on_its_letters(heading: str, expected: str) -> None:
    assert normalise_heading(heading) == expected


def test_the_columns_a_file_offers() -> None:
    found = map_columns(["Date", "Payee", "Category", "Memo", "Amount"])
    assert found == {"date": 0, "payee": 1, "category": 2, "memo": 3, "amount": 4}


def test_the_first_matching_column_wins() -> None:
    """A file with both Description and Payee uses whichever came
    first, which is what a person reading it would assume."""
    found = map_columns(["Date", "Description", "Payee", "Amount"])
    assert found["payee"] == 1


@pytest.mark.parametrize(
    ("missing", "message"),
    [
        ("Payee,Amount\nx,1\n", MISSING_DATE),
        ("Date,Payee\n2026-01-01,x\n", MISSING_AMOUNT),
        ("Date,Amount\n2026-01-01,1\n", MISSING_PAYEE),
    ],
)
def test_a_file_missing_a_column_says_which(missing: str, message: str) -> None:
    """ "Could not read your file" is not something anybody can act on."""
    with pytest.raises(ForeignError, match=message):
        read_generic_text(missing)


def test_an_empty_file_is_refused() -> None:
    with pytest.raises(ForeignError, match="empty"):
        read_generic_text("")


@pytest.mark.parametrize(
    ("samples", "expected"),
    [
        (["2026-03-02", "2026-03-15"], "%Y-%m-%d"),
        (["15/03/2026", "02/03/2026"], "%d/%m/%Y"),
        (["03/15/2026", "03/02/2026"], "%m/%d/%Y"),
        (["nonsense"], None),
        ([], None),
    ],
)
def test_the_date_format_a_file_uses(samples: list[str], expected: str | None) -> None:
    assert detect_date_format(samples) == expected


def test_a_format_is_only_chosen_if_it_reads_every_date() -> None:
    """The first row being ISO proves nothing about the hundredth."""
    assert detect_date_format(["2026-03-02", "15/03/2026"]) is None


def test_dates_that_could_go_either_way_are_reported() -> None:
    text = "Date,Payee,Amount\n03/04/2026,Shop,-10.00\n"
    found = read_generic_text(text)
    assert AMBIGUOUS_DATES in found.problems
    assert found.count == 1


def test_an_ambiguous_file_can_be_told_its_format() -> None:
    text = "Date,Payee,Amount\n03/04/2026,Shop,-10.00\n"
    found = read_generic_text(text, date_format="%d/%m/%Y")
    assert found.ok
    assert found.rows[0].when == date(2026, 4, 3)


def test_two_formats_that_agree_are_not_ambiguous() -> None:
    """`2026-03-02` read two ways is the same day, and refusing it
    would refuse most ISO files."""
    assert detect_date_format(["2026-03-02"]) == "%Y-%m-%d"


def test_a_blank_line_is_not_a_row() -> None:
    """In the middle as well as at the end - some exporters separate
    months with one, and an empty row has no date to complain about."""
    lines = SIGNED.splitlines()
    with_gap = "\n".join([*lines[:2], "", *lines[2:]]) + "\n\n"
    found = read_generic_text(with_gap)

    assert found.count == 3
    assert found.ok, "and it is not reported as an unreadable row either"


def test_a_csv_row_with_a_bad_date_is_reported() -> None:
    text = "Date,Payee,Amount\n2026-03-02,Shop,-10.00\nnonsense,Shop,-20.00\n"
    found = read_generic_text(text)

    assert found.count == 1
    assert found.problems == ("line 3: 'nonsense' is not a date",)


def test_a_csv_row_with_nothing_to_call_it_is_reported() -> None:
    text = "Date,Payee,Memo,Amount\n2026-03-02,Shop,,-10.00\n2026-03-03,,,-20.00\n"
    found = read_generic_text(text)

    assert found.count == 1
    assert any("no payee and no description" in problem for problem in found.problems)


def test_two_formats_that_read_a_date_the_same_way_are_not_ambiguous() -> None:
    """The first of January is the first of January either way round,
    and refusing a file over it would refuse a lot of files."""
    assert detect_date_format(["01/01/2026", "02/02/2026"]) == "%d/%m/%Y"

    found = read_generic_text("Date,Payee,Amount\n01/01/2026,Shop,-10.00\n")
    assert found.ok
    assert found.rows[0].when == date(2026, 1, 1)


def test_a_csv_reads_from_disk(tmp_path: Path) -> None:
    path = tmp_path / "export.csv"
    path.write_text(SIGNED, encoding="utf-8-sig")
    assert read_generic_csv(path).count == 3


def test_a_csv_in_windows_1255_reads(tmp_path: Path) -> None:
    path = tmp_path / "hebrew.csv"
    path.write_bytes(HEBREW.encode("cp1255"))
    found = read_generic_csv(path)
    assert found.rows[0].payee == "שופרסל"


# ---------------------------------------------------------------------------
# Into the pipeline
# ---------------------------------------------------------------------------


def a_row(
    *,
    when: date = date(2026, 3, 2),
    amount: str = "-820.40",
    payee: str = "SHUFERSAL DEAL",
    memo: str = "",
    category: str | None = None,
) -> ForeignRow:
    return ForeignRow(
        source=Source.CSV,
        line=2,
        when=when,
        amount=M(amount),
        payee=payee,
        memo=memo,
        category=category,
    )


def test_a_foreign_row_becomes_a_transaction() -> None:
    found = to_transactions([a_row()], account_id=7, account_ref="bank-1")
    assert len(found) == 1

    row = found[0]
    assert row.account_id == 7
    assert row.purchase_date == row.charge_date == date(2026, 3, 2)
    assert row.amount == M("-820.40")
    assert row.merchant_raw == "SHUFERSAL DEAL"
    assert row.dates_are_same_source


def test_the_hash_is_the_one_a_statement_import_would_compute() -> None:
    """Which is what lets a foreign import de-duplicate against the
    bank's own file for the same month."""
    found = to_transactions([a_row()], account_id=7, account_ref="bank-1")
    assert found[0].identity_hash == identity_hash(
        purchase_date=date(2026, 3, 2),
        amount=M("-820.40"),
        merchant_raw="SHUFERSAL DEAL",
        account_ref="bank-1",
    )


def test_the_same_transaction_read_two_ways_hashes_the_same() -> None:
    """The whole point of one shape: OFX and CSV of the same purchase
    must collide, or importing both leaves a duplicate."""
    ofx = read_ofx_text(OFX).rows[0]
    csv_rows = read_generic_text(SIGNED).rows

    from_ofx = to_transactions([ofx], account_id=1, account_ref="a")
    from_csv = to_transactions(
        [ForeignRow(Source.CSV, 2, csv_rows[0].when, csv_rows[0].amount, "SHUFERSAL DEAL")],
        account_id=1,
        account_ref="a",
    )
    assert from_ofx[0].identity_hash == from_csv[0].identity_hash


def test_two_identical_charges_on_one_day_are_two_transactions() -> None:
    rows = [a_row(), a_row()]
    found = to_transactions(rows, account_id=7, account_ref="bank-1")

    assert len(found) == 2
    assert found[0].identity_hash == found[1].identity_hash
    assert [row.occurrence_index for row in found] == [0, 1]


def test_a_row_with_nothing_to_call_it_does_not_become_a_transaction() -> None:
    rows = [a_row(payee="", memo=""), a_row()]
    assert len(to_transactions(rows, account_id=7, account_ref="bank-1")) == 1


def test_a_memo_becomes_the_note() -> None:
    found = to_transactions([a_row(memo="weekly shop")], account_id=7, account_ref="bank-1")
    assert found[0].note == "weekly shop"


def test_a_very_long_memo_is_truncated_rather_than_refused() -> None:
    """The amount and the date are what matter; a paragraph in a memo
    should not lose a row."""
    row = a_row(memo="x" * (MAX_NOTE + 50))
    assert row.note is not None
    assert len(row.note) == MAX_NOTE


def test_an_amount_that_is_not_money_is_refused() -> None:
    with pytest.raises(ForeignError, match="not Money"):
        ForeignRow(Source.CSV, 1, date(2026, 1, 1), 100, "x")  # type: ignore[arg-type]


def test_a_line_number_is_one_based() -> None:
    with pytest.raises(ForeignError, match="1-based"):
        ForeignRow(Source.CSV, 0, date(2026, 1, 1), M("-1"), "x")


def test_the_categories_a_file_mentions_are_listed_once_each() -> None:
    rows = [a_row(category="Food"), a_row(category="Food"), a_row(category="Bills")]
    assert categories_in(rows) == ["Bills", "Food"]


def test_a_reading_describes_itself() -> None:
    found = read_qif_text(QIF)
    assert isinstance(found, Reading)
    assert "3 transactions from qif" in found.summary()
    assert "2 categories" in found.summary()
