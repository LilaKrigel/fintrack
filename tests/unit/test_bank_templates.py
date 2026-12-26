"""Tests for the shipped bank templates (work package S16).

A template is the one piece of this project that is data rather than code,
and the one most likely to rot: an institution renames a column and the next
import of that bank's file matches nothing, or worse, matches something else.
The golden test below is what turns that from a silent failure into a red
test with the institution's name on it.

Each fixture is read as a real file, through the real pipeline: content
sniffing picks the reader, the registry picks the template, and the result is
compared against what a person reading the file would write down. Nothing is
stubbed, because the thing being tested is precisely that those steps agree.

**Most layouts are modelled, not measured.** They come from public
descriptions of these exports rather than from files in hand, and the real
thing will correct them. What the test guarantees today is that the chain
holds together and that a change to any link is caught; what it cannot
guarantee is that Leumi's November export looks like `leumi_current.xls`.
That distinction is recorded in the build log too, so it does not get
lost in a passing test run.

`cal-card-xlsx` is the first one measured from a real export, and its
fixture is the only one here whose *shape* came from a file somebody
actually downloaded - typed date cells, newlines inside the header cells,
three rows above the header and a footer sentence below the data. The data
in it is invented like all the rest.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import pytest

from fintrack.core.money import Money
from fintrack.ingest.banks import TEMPLATE_DIR, shipped_templates, template_ids
from fintrack.ingest.normalize import find_stated_charge_date, normalise
from fintrack.ingest.readers.base import find_header, select_data_rows
from fintrack.ingest.readers.csv_reader import read_csv
from fintrack.ingest.readers.html_xls import read_html_xls
from fintrack.ingest.readers.xls import read_xls
from fintrack.ingest.readers.xlsx import read_xlsx
from fintrack.ingest.sniff import FileFormat, sniff
from fintrack.ingest.templates import (
    FileFingerprint,
    SignConvention,
    Template,
    TemplateError,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "statements"

READERS = {
    FileFormat.CSV: read_csv,
    FileFormat.XLSX: read_xlsx,
    FileFormat.XLS: read_xls,
    FileFormat.HTML: read_html_xls,
}


@dataclass(frozen=True)
class Expected:
    """What a person reading the fixture would write down."""

    fixture: str
    template_id: str
    file_format: FileFormat
    rows: tuple[tuple[date, str, str], ...]
    charge_day: int | None = None
    charge_dates: tuple[date, ...] | None = None
    original: tuple[tuple[str, str], ...] | None = None
    charge_date_is_stated: bool = False
    """The file prints its charge date above the header instead of carrying
    a column of them. Cal does; nobody else here does."""


SPENDING = (
    (date(2026, 11, 3), "קפה לנדוור תל אביב", "-14.00"),
    (date(2026, 11, 4), "סופר פארם רחובות", "-42.90"),
    (date(2026, 11, 5), "רמי לוי שיווק השקמה", "-212.40"),
    (date(2026, 11, 6), "פז יעלים 442", "-310.55"),
)
SALARY = (date(2026, 11, 8), "משכורת", "12500.00")

REFUND = (date(2026, 11, 7), "זיכוי - רמי לוי שיווק השקמה", "38.60")
"""A return: money coming back. Positive once imported, whichever way
round the file that carried it writes its purchases - which is the whole
reason the three fixtures below exist."""

BANK_ROWS = (*SPENDING, SALARY)

CASES = (
    Expected("leumi_current.xls", "leumi-current", FileFormat.HTML, BANK_ROWS),
    Expected("hapoalim_current.xlsx", "hapoalim-current", FileFormat.XLSX, BANK_ROWS),
    Expected("discount_current.csv", "discount-current", FileFormat.CSV, BANK_ROWS),
    Expected("mizrahi_current.xls", "mizrahi-current", FileFormat.HTML, BANK_ROWS),
    Expected(
        "isracard_card.xlsx",
        "isracard-card",
        FileFormat.XLSX,
        SPENDING,
        charge_day=10,
        charge_dates=(date(2026, 11, 10),) * 4,
    ),
    Expected("cal_card.csv", "cal-card", FileFormat.CSV, SPENDING),
    Expected(
        "cal_card_xlsx.xlsx",
        "cal-card-xlsx",
        FileFormat.XLSX,
        SPENDING,
        charge_day=10,
        charge_dates=(date(2026, 12, 2),) * 4,
        charge_date_is_stated=True,
    ),
    Expected(
        "max_card.xlsx",
        "max-card",
        FileFormat.XLSX,
        (*SPENDING[:3], (date(2026, 11, 7), "AMAZON", "-72.30")),
        original=(("", ""), ("", ""), ("", ""), ("19.99", "USD")),
    ),
    Expected("amex_card.csv", "amex-card", FileFormat.CSV, SPENDING),
    # The three below exist for the conventions issuers disagree about
    # rather than for the institutions themselves. See the table in
    # `fintrack/ingest/banks/__init__.py`.
    Expected(
        "fibi_current.xls",
        "fibi-current",
        FileFormat.XLS,
        (*SPENDING, REFUND, SALARY),
    ),
    Expected(
        "onezero_current.csv",
        "onezero-current",
        FileFormat.CSV,
        (*SPENDING, REFUND, SALARY),
    ),
    Expected(
        "diners_card.xlsx",
        "diners-card",
        FileFormat.XLSX,
        (*SPENDING, REFUND),
        charge_day=10,
        charge_dates=(date(2026, 11, 10),) * 5,
    ),
)


def read_fixture(name: str, template: Template | None = None) -> tuple[list, FileFormat]:
    path = FIXTURES / name
    sniffed = sniff(path)
    reader = READERS[sniffed.file_format]
    return reader(path, template, sniffed=sniffed), sniffed.file_format


def ids(case: Expected) -> str:
    return case.template_id


# ---------------------------------------------------------------------------
# The golden test
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("case", CASES, ids=ids)
def test_a_fixture_imports_to_exactly_its_expected_rows(case: Expected) -> None:
    """One institution, one file, one known-correct answer."""
    raw, file_format = read_fixture(case.fixture)
    assert file_format is case.file_format

    header = find_header(raw)
    match = shipped_templates().best_match(
        FileFingerprint.of(sniff(FIXTURES / case.fixture), header.cells if header else ())
    )
    assert match is not None, f"{case.fixture} matched no template"
    assert match.template.id == case.template_id

    template = match.template
    rows, _ = read_fixture(case.fixture, template)
    result = normalise(
        select_data_rows(rows, template),
        template,
        account_id=1,
        charge_day=case.charge_day,
    )

    assert result.problems == (), f"unreadable rows: {[str(p) for p in result.problems]}"
    assert [(t.purchase_date, t.merchant_raw, t.amount) for t in result.transactions] == [
        (day, merchant, Money.parse(amount)) for day, merchant, amount in case.rows
    ]


@pytest.mark.parametrize("case", CASES, ids=ids)
def test_the_charge_date_is_right_for_the_kind_of_account(case: Expected) -> None:
    """Three sources, and `dates_are_same_source` says which was used.

    A bank file carries its own value date in a column. Cal's Excel export
    carries none, but prints the date once above the header. Everything else
    carries none and says nothing, so the account's billing day supplies it
    and the flag goes up to say the date is inferred.
    """
    template = shipped_templates().get(case.template_id)
    rows, _ = read_fixture(case.fixture, template)
    result = normalise(
        select_data_rows(rows, template),
        template,
        account_id=1,
        charge_day=case.charge_day,
        stated_charge_date=find_stated_charge_date(rows, template),
    )

    if case.charge_dates is not None:
        assert [t.charge_date for t in result.transactions] == list(case.charge_dates)
        assert all(
            t.dates_are_same_source is not case.charge_date_is_stated for t in result.transactions
        )
    elif template.columns.charge_date is not None:
        assert all(not t.dates_are_same_source for t in result.transactions)
    else:
        assert all(t.dates_are_same_source for t in result.transactions)


def test_a_stated_charge_date_beats_the_billing_day() -> None:
    """The reason this feature exists, as a difference rather than a value.

    The Cal fixture is read twice against the same account: once as the
    application reads it, and once with the stated line withheld. Cal's
    statement says 2 December; a billing day of the 10th says 10 November.
    Without the line the import is a month out, and nothing in the file is
    wrong - the model is.
    """
    template = shipped_templates().get("cal-card-xlsx")
    rows, _ = read_fixture("cal_card_xlsx.xlsx", template)
    data = select_data_rows(rows, template)

    stated = normalise(
        data,
        template,
        account_id=1,
        charge_day=10,
        stated_charge_date=find_stated_charge_date(rows, template),
    )
    derived = normalise(data, template, account_id=1, charge_day=10)

    assert {t.charge_date for t in stated.transactions} == {date(2026, 12, 2)}
    assert {t.charge_date for t in derived.transactions} == {date(2026, 11, 10)}
    assert not any(t.dates_are_same_source for t in stated.transactions)
    assert all(t.dates_are_same_source for t in derived.transactions)


def test_only_the_cal_export_states_its_charge_date() -> None:
    """A count, so that adding the field to another template is a decision
    somebody makes rather than something that happens. Every other fixture
    here must give nothing, including the ones whose title block is full of
    dates."""
    stating = []
    for case in CASES:
        template = shipped_templates().get(case.template_id)
        rows, _ = read_fixture(case.fixture, template)
        if find_stated_charge_date(rows, template) is not None:
            stating.append(case.template_id)
    assert stating == ["cal-card-xlsx"]


@pytest.mark.parametrize("case", CASES, ids=ids)
def test_a_totals_or_separator_row_never_becomes_a_transaction(case: Expected) -> None:
    """Every one of these files has something in it that is not a
    transaction: a totals line, a blank separator, three rows of branch
    details. None of them may reach the ledger."""
    template = shipped_templates().get(case.template_id)
    rows, _ = read_fixture(case.fixture, template)
    result = normalise(
        select_data_rows(rows, template), template, account_id=1, charge_day=case.charge_day
    )
    assert len(result.transactions) == len(case.rows)
    assert all('סה"כ' not in t.merchant_raw for t in result.transactions)


def test_a_foreign_purchase_keeps_both_figures() -> None:
    """The max fixture has one: 19.99 dollars charged as 72.30 shekels. The
    shekel figure is what the account moved by; the original is what the
    person actually bought."""
    case = next(c for c in CASES if c.template_id == "max-card")
    template = shipped_templates().get(case.template_id)
    rows, _ = read_fixture(case.fixture, template)
    result = normalise(select_data_rows(rows, template), template, account_id=1)

    foreign = [t for t in result.transactions if t.is_foreign_currency]
    assert len(foreign) == 1
    assert foreign[0].amount == Money.parse("-72.30")
    assert foreign[0].original_amount == Money.parse("-19.99"), (
        "the original follows the direction of the billed amount: a refund in "
        "dollars is a refund in shekels"
    )
    assert foreign[0].original_currency == "USD"


# ---------------------------------------------------------------------------
# The templates themselves
# ---------------------------------------------------------------------------


def test_every_institution_in_the_plan_has_a_template() -> None:
    """The ones the build plan names, plus the three added for the
    conventions. A test that only checked "some templates load" would
    pass with one."""
    expected = {
        "leumi-current",
        "hapoalim-current",
        "discount-current",
        "mizrahi-current",
        "isracard-card",
        "cal-card",
        "cal-card-xlsx",
        "max-card",
        "amex-card",
        "fibi-current",
        "onezero-current",
        "diners-card",
    }
    assert set(template_ids()) == expected


@pytest.mark.parametrize("path", sorted(TEMPLATE_DIR.glob("*.json")), ids=lambda p: p.stem)
def test_a_shipped_template_round_trips_through_its_own_file(path: Path) -> None:
    """What loads must be what was written, or editing a template by hand
    would quietly drop a field."""
    loaded = Template.from_file(path)
    assert Template.from_json(loaded.to_json()) == loaded
    assert loaded.id == path.stem


@pytest.mark.parametrize("path", sorted(TEMPLATE_DIR.glob("*.json")), ids=lambda p: p.stem)
def test_a_shipped_template_says_where_its_layout_came_from(path: Path) -> None:
    """Modelled from a public description, or measured from a real export -
    every template has to say which, because the two deserve very different
    amounts of trust. All but one of these are modelled; `cal-card-xlsx`
    is the one taken from a file in hand, and saying so is the whole
    point of the word."""
    loaded = Template.from_file(path)
    assert loaded.notes is not None
    assert "modelled" in loaded.notes or "Measured" in loaded.notes
    assert loaded.institution


# ---------------------------------------------------------------------------
# The conventions issuers disagree about
# ---------------------------------------------------------------------------


def test_a_card_writes_a_purchase_positive_and_an_account_writes_it_negative() -> None:
    """The difference that imports cleanly and is wrong.

    A card statement is a bill - it lists what you owe, so a purchase is
    `100`. A bank export is a ledger - money out is already gone, so the
    same purchase is `-100`. Reading one with the other's convention
    inverts every amount in the file while every total still adds up,
    and nothing downstream can tell. So the rule is pinned here rather
    than left to whoever writes the next template.
    """
    cards, accounts = [], []
    for template in shipped_templates():
        if template.sign is not SignConvention.SIGNED:
            continue
        # By "card" anywhere in the id, not by the suffix: `cal-card-xlsx`
        # ends in the file format, and classing it as a bank account is
        # how this test first failed on a template that was correct.
        (cards if "card" in template.id else accounts).append(
            (template.id, template.expense_is_negative)
        )

    assert cards and accounts, "both kinds have to be present for this to mean anything"
    assert all(not negative for _, negative in cards), f"a card writing spending negative: {cards}"
    assert all(negative for _, negative in accounts), f"an account writing it positive: {accounts}"


def test_the_sign_conventions_that_ship_are_the_ones_a_file_exercises() -> None:
    """**This test used to assert all three, and a real file took one away.**

    `SignConvention` has three members and the parser has three
    branches. `fibi-current` was the only template claiming
    `type_column` - one unsigned amount column beside a column of words
    saying חובה or זכות - and that claim was guesswork. The institution's
    real export has a debit column and a credit column, so the template
    was corrected and the convention lost its only shipped user.

    The honest assertion is therefore this one, and it is a tripwire
    rather than a celebration: `type_column` is implemented and covered
    by a unit test of the parser, and no file in this repository
    exercises it. Whoever ships a template that does will have to come
    here and say so deliberately, which is the point.
    """
    shipped = {template.sign for template in shipped_templates()}
    assert shipped == {SignConvention.SIGNED, SignConvention.DEBIT_CREDIT}
    assert SignConvention.TYPE_COLUMN not in shipped, (
        "a template now uses type_column - add its fixture to CASES and "
        "assert the convention here rather than deleting this line"
    )

    tested = {
        shipped_templates().get(case.template_id).sign  # type: ignore[union-attr]
        for case in CASES
    }
    assert tested == shipped, "a shipped convention that no fixture reads"


@pytest.mark.parametrize("case", [c for c in CASES if REFUND in c.rows], ids=ids)
def test_a_refund_comes_back_positive_whichever_way_the_file_writes_it(
    case: Expected,
) -> None:
    """The row whose sign is not the file's usual sign.

    `diners_card.xlsx` writes its purchases positive and its refund
    negative. `onezero_current.csv` writes purchases negative and the
    refund positive. `fibi_current.xls` writes neither - it has a debit
    column and a credit column, and which one is filled is the answer.
    Three conventions, and the ledger has to end up with the same row.
    """
    template = shipped_templates().get(case.template_id)
    assert template is not None
    rows, _ = read_fixture(case.fixture, template)
    result = normalise(
        select_data_rows(rows, template),
        template,
        account_id=1,
        account_ref="probe",
        charge_day=case.charge_day,
        stated_charge_date=find_stated_charge_date(rows, template),
    )
    refunds = [t for t in result.transactions if t.merchant_raw == REFUND[1]]
    assert len(refunds) == 1, f"{case.fixture} should carry exactly one refund"
    assert refunds[0].purchase_date == REFUND[0]
    assert refunds[0].amount == Money.parse(REFUND[2])
    assert refunds[0].amount.is_positive


def test_an_instalment_keeps_the_note_that_says_it_is_one() -> None:
    """The amount on an instalment row is that month's share, not the
    whole purchase - Isracard's own help says so. Nothing here does
    arithmetic about that, and nothing should: the note is the only
    honest record that the row is part of something larger, so losing it
    would lose the fact entirely.
    """
    template = shipped_templates().get("diners-card")
    assert template is not None
    rows, _ = read_fixture("diners_card.xlsx", template)
    result = normalise(
        select_data_rows(rows, template),
        template,
        account_id=1,
        account_ref="probe",
        charge_day=10,
    )
    notes = [t.note for t in result.transactions if t.note]
    assert notes == ["תשלום 2 מתוך 12"]


def test_a_two_digit_year_lands_in_this_century() -> None:
    """`%d/%m/%y`. Python reads 69-99 as 1969-1999 and 00-68 as 2000-2068,
    which is right for a statement and worth one test, because a
    statement misread as 1926 sorts to the top of every screen and looks
    like data corruption rather than a date format."""
    template = shipped_templates().get("diners-card")
    assert template is not None
    assert template.date_format == "%d/%m/%y"
    rows, _ = read_fixture("diners_card.xlsx", template)
    result = normalise(
        select_data_rows(rows, template),
        template,
        account_id=1,
        account_ref="probe",
        charge_day=10,
    )
    assert {t.purchase_date.year for t in result.transactions} == {2026}


def test_exactly_one_shipped_template_was_measured_from_a_real_file() -> None:
    """A count, not a search. If a second template is ever measured this
    fails and somebody updates the sentence in `banks/__init__.py` that
    still says all of them are modelled - which is the thing that would
    otherwise quietly stop being true."""
    measured = [t.id for t in shipped_templates() if t.notes and "Measured" in t.notes]
    assert measured == ["cal-card-xlsx"]


def test_no_two_templates_claim_the_same_file() -> None:
    """The margin rule in action. Four of these are bank current accounts
    with nearly the same columns; if two of them scored alike on one file,
    matching would be a coin toss and the import would land in the wrong
    account's shape."""
    for case in CASES:
        header = find_header(read_fixture(case.fixture)[0])
        ranked = shipped_templates().score_all(
            FileFingerprint.of(sniff(FIXTURES / case.fixture), header.cells if header else ())
        )
        winner, runner_up = ranked[0], ranked[1]
        assert winner.template.id == case.template_id
        assert winner.score - runner_up.score >= 0.15, (
            f"{case.fixture}: {winner.template.id} at {winner.score:.2f} is too close to "
            f"{runner_up.template.id} at {runner_up.score:.2f}"
        )


def test_a_template_file_that_is_not_a_template_is_refused(tmp_path: Path) -> None:
    broken = tmp_path / "broken.json"
    broken.write_text('{"id": "x", "name": "x"}', encoding="utf-8")
    with pytest.raises(TemplateError):
        Template.from_file(broken)


# ---------------------------------------------------------------------------
# No real financial data
# ---------------------------------------------------------------------------

_LONG_NUMBER = re.compile(r"\d{9,}")
_IBAN = re.compile(r"\bIL\d{2}[A-Z0-9]{10,}\b", re.IGNORECASE)
_EMAIL = re.compile(r"[^\s@]+@[^\s@]+\.[a-z]{2,}", re.IGNORECASE)

FIXTURE_FILES = sorted(p for p in FIXTURES.iterdir() if p.suffix not in (".py", ".md"))

PDF_FIXTURES = (
    "pdf_unruled_two_pages.pdf",
    "pdf_unruled_two_pages.csv",
    "pdf_ruled_one_page.pdf",
    "pdf_english_one_page.pdf",
    "pdf_letter_no_table.pdf",
    "pdf_scanned.pdf",
)
"""The PDF reader's fixtures (work package S12), tested in
tests/unit/test_pdf_reader.py. Named here so that the scan below covers them
and so that no file can appear in this directory without somebody listing
it."""


def test_every_fixture_is_accounted_for() -> None:
    """So the scan below cannot pass by finding nothing, and so that a file
    dropped into this directory by hand is noticed rather than scanned by
    accident or not at all."""
    assert {path.name for path in FIXTURE_FILES} == {c.fixture for c in CASES} | set(PDF_FIXTURES)


@pytest.mark.parametrize("path", FIXTURE_FILES, ids=lambda p: p.name)
def test_a_fixture_carries_nothing_that_looks_personal(path: Path) -> None:
    """The rule from docs/CONTRIBUTING.md, checked mechanically.

    An account number, an ID number, an IBAN or an email address in a test
    fixture is how a real statement ends up in a public repository, and the
    person who commits it is never the person who notices. Card numbers in
    these files are four zeros; nothing else should carry nine digits in a
    row.
    """
    text = _readable_text(path)

    assert not _LONG_NUMBER.search(text), f"{path.name} contains a long run of digits"
    assert not _IBAN.search(text), f"{path.name} contains something shaped like an IBAN"
    assert not _EMAIL.search(text), f"{path.name} contains something shaped like an email"


def _readable_text(path: Path) -> str:
    """Everything in this file a person could read, whatever it is made of.

    Three formats, three answers. Text files are themselves. A workbook is a
    ZIP, so its strings live in the XML inside it. A PDF keeps its text
    compressed, which makes it the one format where reading the bytes finds
    nothing and a real statement would sail through this scan.
    """
    if path.suffix == ".pdf":
        import pdfplumber

        with pdfplumber.open(path) as document:
            return " ".join(page.extract_text() or "" for page in document.pages)

    text = path.read_bytes().decode("utf-8", errors="replace")
    if "\x00" in text:  # a spreadsheet: search the strings inside it
        text = " ".join(_strings_in(path))
    return text


def _strings_in(path: Path) -> list[str]:
    """Every string a workbook holds, including its shared-string table."""
    import zipfile

    if not zipfile.is_zipfile(path):
        return []
    with zipfile.ZipFile(path) as archive:
        return [
            archive.read(name).decode("utf-8", errors="replace")
            for name in archive.namelist()
            if name.endswith(".xml")
        ]


def test_the_only_picture_in_the_fixtures_is_one_we_rendered() -> None:
    """A scan cannot be searched for an account number, so there is exactly
    one, and it is built by rendering another fixture rather than by anybody
    scanning anything. A second image-only PDF appearing here would mean a
    real statement had been dropped in, and the scan above would pass it.
    """
    import pdfplumber

    pictures = []
    for path in FIXTURE_FILES:
        if path.suffix != ".pdf":
            continue
        with pdfplumber.open(path) as document:
            if not any(page.chars for page in document.pages):
                pictures.append(path.name)

    assert pictures == ["pdf_scanned.pdf"]
    source = (FIXTURES / "build_pdf_fixtures.py").read_text(encoding="utf-8")
    assert "def build_scanned" in source


def test_the_fixture_builder_describes_what_it_builds() -> None:
    """The fixtures are committed bytes, two of them binary. The builder
    beside them is what makes that reviewable."""
    for name in ("build_fixtures.py", "build_pdf_fixtures.py"):
        builder = FIXTURES / name
        assert builder.exists()
        source = builder.read_text(encoding="utf-8")
        assert "Nothing here is a real statement" in source


def test_every_template_file_is_readable_json() -> None:
    """Not `Template.from_file` this time - plain JSON, so a file that is
    valid-but-wrong is told apart from a file that is not JSON at all."""
    for path in TEMPLATE_DIR.glob("*.json"):
        json.loads(path.read_text(encoding="utf-8"))
