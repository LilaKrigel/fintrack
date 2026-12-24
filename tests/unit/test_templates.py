"""Tests for fintrack.ingest.templates (work package S10).

The matching tests carry the weight here. A template registry that always
answers is worse than one that often says "I don't know", because the wrong
template produces an import that looks fine and is wrong in every row. So the
tests check both halves: that a clear match is found among twelve candidates,
and that near-identical candidates produce nothing at all.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from fintrack.ingest.sniff import FileFormat, sniff_bytes
from fintrack.ingest.templates import (
    DEFAULT_CREDIT_MARKERS,
    DEFAULT_DEBIT_MARKERS,
    ColumnMap,
    FileFingerprint,
    SignConvention,
    Template,
    TemplateError,
    TemplateRegistry,
    normalise_header,
    score_template,
)

NBSP = "\u00a0"
RLM = "\u200f"
LRM = "\u200e"
"""Written as escapes on purpose. These characters are invisible, and a test
whose intent rests on a character nobody can see in the diff is a test nobody
can review."""

# ---------------------------------------------------------------------------
# Material
# ---------------------------------------------------------------------------


def simple_template(**overrides: object) -> Template:
    defaults: dict[str, object] = {
        "id": "test",
        "name": "A test template",
        "columns": ColumnMap(purchase_date=0, merchant=1, amount=2),
        "date_format": "%d/%m/%Y",
    }
    defaults.update(overrides)
    return Template(**defaults)  # type: ignore[arg-type]


FULL = Template(
    id="isracard-csv",
    name="Isracard, CSV export",
    columns=ColumnMap(
        purchase_date=0,
        charge_date=1,
        merchant=2,
        amount=3,
        original_amount=4,
        original_currency=5,
        note=6,
    ),
    date_format="%d/%m/%Y",
    charge_date_format="%d/%m/%y",
    decimal_sep=".",
    thousands_sep=",",
    sign=SignConvention.SIGNED,
    expense_is_negative=False,
    file_format=FileFormat.CSV,
    encoding="cp1255",
    delimiter=",",
    header_row=3,
    skip_rows=3,
    skip_trailing_rows=2,
    drop_row_markers=('סה"כ', "TOTAL"),
    currency="ILS",
    institution="Isracard",
    header_signature=("תאריך עסקה", "תאריך חיוב", "שם בית עסק", "סכום חיוב"),
    notes="The header sits on row 4 under three rows of card details.",
)


# ---------------------------------------------------------------------------
# Column maps
# ---------------------------------------------------------------------------


def test_a_column_map_knows_the_narrowest_file_it_fits() -> None:
    columns = ColumnMap(purchase_date=0, merchant=1, amount=7)
    assert columns.highest_position == 7
    assert simple_template(columns=columns).minimum_columns == 8


def test_negative_positions_are_refused() -> None:
    with pytest.raises(TemplateError, match="positions start at 0"):
        ColumnMap(purchase_date=-1, merchant=1, amount=2)


def test_a_column_map_needs_a_date_and_a_description() -> None:
    with pytest.raises(TemplateError, match="purchase_date"):
        ColumnMap.from_dict({"merchant": 1, "amount": 2})


def test_unknown_column_names_are_refused() -> None:
    with pytest.raises(TemplateError, match="unknown column names"):
        ColumnMap.from_dict({"purchase_date": 0, "merchant": 1, "vendor": 2})


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def test_a_date_format_that_is_not_a_pattern_is_refused() -> None:
    with pytest.raises(TemplateError, match="never guessed"):
        simple_template(date_format="dd/mm/yyyy")


def test_identical_separators_are_refused() -> None:
    with pytest.raises(TemplateError, match="must differ"):
        simple_template(decimal_sep=".", thousands_sep=".")


def test_a_bad_currency_is_refused() -> None:
    with pytest.raises(TemplateError, match="three-letter"):
        simple_template(currency="shekel")


def test_a_template_needs_a_name_and_an_id() -> None:
    with pytest.raises(TemplateError, match="needs an id"):
        simple_template(id="  ")
    with pytest.raises(TemplateError, match="needs a name"):
        simple_template(name="")


def test_a_signed_template_without_an_amount_column_is_refused() -> None:
    with pytest.raises(TemplateError, match="needs an amount column"):
        simple_template(columns=ColumnMap(purchase_date=0, merchant=1))


def test_a_debit_credit_template_needs_both_columns() -> None:
    with pytest.raises(TemplateError, match="both columns"):
        Template(
            id="t",
            name="t",
            columns=ColumnMap(purchase_date=0, merchant=1, debit=2),
            date_format="%d/%m/%Y",
            sign=SignConvention.DEBIT_CREDIT,
        )


def test_a_type_column_template_needs_the_column_that_says_which() -> None:
    with pytest.raises(TemplateError, match="says which"):
        Template(
            id="t",
            name="t",
            columns=ColumnMap(purchase_date=0, merchant=1, amount=2),
            date_format="%d/%m/%Y",
            sign=SignConvention.TYPE_COLUMN,
        )


def test_a_type_column_template_needs_markers() -> None:
    with pytest.raises(TemplateError, match="markers"):
        Template(
            id="t",
            name="t",
            columns=ColumnMap(purchase_date=0, merchant=1, amount=2, kind=3),
            date_format="%d/%m/%Y",
            sign=SignConvention.TYPE_COLUMN,
            debit_markers=(),
            credit_markers=(),
        )


def test_negative_skips_are_refused() -> None:
    with pytest.raises(TemplateError, match="cannot be negative"):
        simple_template(skip_rows=-1)


# ---------------------------------------------------------------------------
# Serialisation
# ---------------------------------------------------------------------------


def test_a_fully_specified_template_round_trips_through_json() -> None:
    """The acceptance criterion. Every field, not just the easy ones."""
    restored = Template.from_json(FULL.to_json())
    assert restored == FULL


def test_a_minimal_template_round_trips() -> None:
    minimal = simple_template()
    assert Template.from_json(minimal.to_json()) == minimal


def test_json_keeps_hebrew_readable() -> None:
    """A template file a person may have to open and fix by hand."""
    text = FULL.to_json()
    assert "תאריך עסקה" in text
    assert "\\u05ea" not in text


def test_the_json_is_stable_between_runs() -> None:
    """Sorted keys, so a template in git does not churn."""
    assert FULL.to_json() == FULL.to_json()
    assert list(json.loads(FULL.to_json())) == sorted(json.loads(FULL.to_json()))


def test_unknown_template_keys_are_refused() -> None:
    data = FULL.to_dict()
    data["bank_logo"] = "leumi.png"
    with pytest.raises(TemplateError, match="unknown template keys"):
        Template.from_dict(data)


@pytest.mark.parametrize("missing", ["id", "name", "columns", "date_format"])
def test_a_template_missing_a_required_key_is_refused(missing: str) -> None:
    data = FULL.to_dict()
    del data[missing]
    with pytest.raises(TemplateError, match=f"needs '{missing}'"):
        Template.from_dict(data)


def test_rubbish_json_is_refused_clearly() -> None:
    with pytest.raises(TemplateError, match="not valid JSON"):
        Template.from_json("{not json")
    with pytest.raises(TemplateError, match="one JSON object"):
        Template.from_json("[1, 2, 3]")


def test_a_template_loads_from_a_file(tmp_path: Path) -> None:
    path = tmp_path / "isracard.json"
    path.write_text(FULL.to_json(), encoding="utf-8")
    assert Template.from_file(path) == FULL


def test_a_bad_template_file_names_itself(tmp_path: Path) -> None:
    path = tmp_path / "broken.json"
    path.write_text("{", encoding="utf-8")
    with pytest.raises(TemplateError, match=r"broken\.json"):
        Template.from_file(path)


def test_a_missing_template_file_says_so(tmp_path: Path) -> None:
    with pytest.raises(TemplateError, match="could not read"):
        Template.from_file(tmp_path / "absent.json")


# ---------------------------------------------------------------------------
# Header normalisation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("  Date  ", "date"),
        ("DATE", "date"),
        ("תאריך", "תאריך"),
        (RLM + "תאריך" + LRM, "תאריך"),
        ("תאריך" + NBSP + "עסקה", "תאריך עסקה"),
        ("Charge   Date", "charge date"),
        ("", ""),
    ],
)
def test_header_cells_normalise_to_something_comparable(raw: str, expected: str) -> None:
    assert normalise_header(raw) == expected


# ---------------------------------------------------------------------------
# Dropped rows
# ---------------------------------------------------------------------------


def test_a_totals_row_is_recognised() -> None:
    template = simple_template(drop_row_markers=('סה"כ', "TOTAL"))
    assert template.is_dropped_row(['סה"כ לתשלום', "", "4,120.50"])
    assert template.is_dropped_row(["Total", "", "4120.50"])
    assert not template.is_dropped_row(["01/11/2026", "SUPER PHARM", "-142.90"])


def test_a_template_with_no_markers_drops_nothing() -> None:
    assert not simple_template().is_dropped_row(['סה"כ', "", ""])


# ---------------------------------------------------------------------------
# Matching
# ---------------------------------------------------------------------------

BANKS: dict[str, tuple[str, ...]] = {
    "leumi": ("תאריך", "תיאור", "חובה", "זכות", "יתרה", "אסמכתא"),
    "hapoalim": ("תאריך", "פעולה", "סכום חובה", "סכום זכות", "יתרה בשח"),
    "discount": ("תאריך ערך", "תיאור התנועה", "סכום", "יתרה לאחר"),
    "mizrahi": ("תאריך", "סוג תנועה", "סכום התנועה", "יתרת חשבון"),
    "isracard": ("תאריך עסקה", "תאריך חיוב", "שם בית עסק", "סכום חיוב"),
    "cal": ("תאריך רכישה", "בית עסק", "סכום עסקה", "סכום חיוב", "מטבע"),
    "max": ("תאריך עסקה", "שם בית העסק", "קטגוריה", "סכום חיוב", "הערות"),
    "amex": ("תאריך", "פירוט", "סכום במטבע מקור", "סכום לחיוב"),
    "paypal": ("Date", "Name", "Type", "Status", "Currency", "Gross", "Fee", "Net"),
    "wise": ("Date", "Merchant", "Amount", "Currency", "Exchange rate"),
    "revolut": ("Started Date", "Description", "Amount", "Fee", "Balance"),
    "generic": ("Date", "Description", "Amount"),
}


def registry_of_twelve() -> TemplateRegistry:
    return TemplateRegistry(
        simple_template(
            id=name,
            name=name.title(),
            header_signature=signature,
            columns=ColumnMap(purchase_date=0, merchant=1, amount=2),
        )
        for name, signature in BANKS.items()
    )


def test_there_really_are_twelve_candidates() -> None:
    """So the matching tests below cannot pass by having nothing to choose from."""
    assert len(registry_of_twelve()) == 12


def test_the_right_template_is_picked_among_twelve() -> None:
    registry = registry_of_twelve()
    fingerprint = FileFingerprint(
        file_format=FileFormat.CSV,
        header=BANKS["isracard"],
        column_count=4,
    )
    match = registry.best_match(fingerprint)
    assert match is not None
    assert match.template.id == "isracard"
    assert match.score == 1.0


def test_matching_survives_cosmetic_differences_in_the_header() -> None:
    registry = registry_of_twelve()
    messy = tuple(f"‏ {cell.upper()} ‎" for cell in BANKS["revolut"])
    match = registry.best_match(
        FileFingerprint(file_format=FileFormat.CSV, header=messy, column_count=5)
    )
    assert match is not None
    assert match.template.id == "revolut"


def test_near_identical_candidates_produce_no_match() -> None:
    """The acceptance criterion: nothing, rather than a wrong guess.

    A bank's current-account and savings exports share their header. Picking
    one would be a coin flip presented as a decision.
    """
    shared = ("תאריך", "תיאור", "סכום", "יתרה")
    registry = TemplateRegistry(
        [
            simple_template(id="bank-current", name="Current", header_signature=shared),
            simple_template(id="bank-savings", name="Savings", header_signature=shared),
        ]
    )
    assert (
        registry.best_match(
            FileFingerprint(file_format=FileFormat.CSV, header=shared, column_count=4)
        )
        is None
    )


def test_a_file_nothing_recognises_produces_no_match() -> None:
    registry = registry_of_twelve()
    assert (
        registry.best_match(
            FileFingerprint(
                file_format=FileFormat.CSV,
                header=("Zeitpunkt", "Empfanger", "Betrag"),
                column_count=3,
            )
        )
        is None
    )


def test_a_partial_header_match_is_not_enough() -> None:
    """One cell in common out of six is a coincidence, not a template."""
    registry = registry_of_twelve()
    assert (
        registry.best_match(
            FileFingerprint(
                file_format=FileFormat.CSV, header=("תאריך", "משהו", "אחר"), column_count=3
            )
        )
        is None
    )


def test_the_wrong_format_disqualifies_whatever_the_header_says() -> None:
    template = simple_template(
        id="csv-only", header_signature=BANKS["generic"], file_format=FileFormat.CSV
    )
    result = score_template(
        template,
        FileFingerprint(file_format=FileFormat.PDF, header=BANKS["generic"], column_count=3),
    )
    assert result.score == 0.0
    assert "pdf" in result.reason


def test_a_file_too_narrow_for_the_columns_disqualifies() -> None:
    template = simple_template(
        id="wide",
        header_signature=("Date", "Description", "Amount"),
        columns=ColumnMap(purchase_date=0, merchant=1, amount=9),
    )
    result = score_template(
        template,
        FileFingerprint(file_format=FileFormat.CSV, header=BANKS["generic"], column_count=3),
    )
    assert result.score == 0.0
    assert "has 3" in result.reason


def test_a_template_with_no_signature_never_matches_by_accident() -> None:
    registry = TemplateRegistry([simple_template(id="blank")])
    assert (
        registry.best_match(
            FileFingerprint(file_format=FileFormat.CSV, header=("Date",), column_count=1)
        )
        is None
    )


def test_a_file_with_no_header_matches_nothing() -> None:
    registry = registry_of_twelve()
    assert registry.best_match(FileFingerprint(file_format=FileFormat.CSV)) is None


def test_scores_come_back_best_first() -> None:
    registry = registry_of_twelve()
    ranked = registry.score_all(
        FileFingerprint(file_format=FileFormat.CSV, header=BANKS["wise"], column_count=5)
    )
    assert len(ranked) == 12
    assert ranked[0].template.id == "wise"
    assert all(ranked[i].score >= ranked[i + 1].score for i in range(len(ranked) - 1))


def test_an_empty_registry_matches_nothing() -> None:
    assert (
        TemplateRegistry().best_match(
            FileFingerprint(file_format=FileFormat.CSV, header=("Date",), column_count=1)
        )
        is None
    )


# ---------------------------------------------------------------------------
# The registry
# ---------------------------------------------------------------------------


def test_two_templates_cannot_share_an_id() -> None:
    registry = TemplateRegistry([simple_template(id="one")])
    with pytest.raises(TemplateError, match="already a template"):
        registry.add(simple_template(id="one"))


def test_asking_for_a_template_that_is_not_there() -> None:
    with pytest.raises(TemplateError, match="no template with id"):
        TemplateRegistry().get("absent")


def test_the_registry_behaves_like_a_collection() -> None:
    registry = registry_of_twelve()
    assert "leumi" in registry
    assert "barclays" not in registry
    assert {t.id for t in registry} == set(BANKS)
    assert registry.get("cal").name == "Cal"


def test_a_registry_loads_from_a_directory(tmp_path: Path) -> None:
    for name in ("leumi", "cal"):
        template = simple_template(id=name, name=name.title(), header_signature=BANKS[name])
        (tmp_path / f"{name}.json").write_text(template.to_json(), encoding="utf-8")
    (tmp_path / "notes.txt").write_text("ignored", encoding="utf-8")

    registry = TemplateRegistry.from_directory(tmp_path)
    assert len(registry) == 2
    assert "leumi" in registry


def test_loading_from_somewhere_that_is_not_a_directory(tmp_path: Path) -> None:
    with pytest.raises(TemplateError, match="not a directory"):
        TemplateRegistry.from_directory(tmp_path / "nowhere")


# ---------------------------------------------------------------------------
# Fingerprints from real files
# ---------------------------------------------------------------------------


def test_a_fingerprint_is_built_from_a_sniffed_file() -> None:
    data = b"Date,Description,Amount\n01/11/2026,SUPER PHARM,-142.90\n"
    sniffed = sniff_bytes(data, name="statement.csv")
    fingerprint = FileFingerprint.of(sniffed, ["Date", "Description", "Amount"])
    assert fingerprint.file_format is FileFormat.CSV
    assert fingerprint.column_count == 3
    assert fingerprint.normalised_header == {"date", "description", "amount"}


def test_blank_header_cells_do_not_count_as_columns_to_match() -> None:
    fingerprint = FileFingerprint(
        file_format=FileFormat.CSV, header=("Date", "", "  ", "Amount"), column_count=4
    )
    assert fingerprint.normalised_header == {"date", "amount"}


def test_the_default_markers_are_not_empty() -> None:
    """A type-column template relies on these, so an empty default would be a
    silent failure for every file that uses one."""
    assert DEFAULT_DEBIT_MARKERS and DEFAULT_CREDIT_MARKERS
    assert not set(DEFAULT_DEBIT_MARKERS) & set(DEFAULT_CREDIT_MARKERS)


# ---------------------------------------------------------------------------
# The charge-date line
# ---------------------------------------------------------------------------


def test_a_charge_date_line_needs_exactly_one_group() -> None:
    """Zero groups and `group(1)` raises on the first file that matches;
    two and it is anybody's guess which one is the date. Caught when the
    template is built, so the error names the template rather than a row of
    somebody's statement.
    """
    with pytest.raises(TemplateError, match="exactly one"):
        simple_template(charge_date_line=r"charged on \d{2}/\d{2}/\d{4}")
    with pytest.raises(TemplateError, match="exactly one"):
        simple_template(charge_date_line=r"(\d{2})/(\d{2})/\d{4}")


def test_a_charge_date_line_that_is_not_a_regular_expression_is_refused() -> None:
    with pytest.raises(TemplateError, match="not a regular expression"):
        simple_template(charge_date_line=r"charged on (\d{2}")


def test_one_group_is_accepted_and_kept() -> None:
    """The control for the two above, and for the round trip: a pattern is
    a string in a JSON file, and backslashes are where strings in JSON files
    go wrong."""
    template = simple_template(charge_date_line=r"charged on (\d{2}/\d{2}/\d{4})")
    assert template.charge_date_line == r"charged on (\d{2}/\d{2}/\d{4})"
    assert Template.from_json(template.to_json()) == template


def test_a_template_without_one_says_nothing_about_charge_date_lines() -> None:
    """Most templates have no such sentence to read, and the field has to
    stay out of their files rather than appear as a null."""
    assert simple_template().charge_date_line is None
    assert "charge_date_line" not in simple_template().to_dict()
