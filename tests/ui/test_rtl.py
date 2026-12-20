"""Hebrew and right-to-left (work package S53).

The build plan asks for four: layout direction per screen,
mixed-direction strings, chart axis mirroring, and no untranslated
strings. The fourth is the one that would rot without a test, so it
is the one with the most machinery behind it.

**"No untranslated strings" is checked against the source, not by
clicking.** `ui/i18n/audit.py` walks the AST of every screen the way
S39's style guard walks it for hex colours, and this file holds two
claims over the result: every user-visible literal has gone through
`tr`, and every one of them is in `he.ts`. A screen added next month
fails this without anybody remembering to extend a list.

**The audit has a control, because a scanner that finds nothing and
a scanner that looks nowhere are the same green.** `OFFENDING` is a
little screen with an untranslated label on it, and the test insists
the audit finds exactly that one.

**Mixed direction is tested with real statement data.** A Hebrew
merchant name beside a Latin amount beside a `#tag` is three
directions in one line, and it looks fine until it does not. The
cases here are taken from the kind of row an Israeli bank statement
actually produces - "שופרסל דיל", "רמי לוי" - beside negative
amounts, because a minus sign is the character that moves.

**Numbers stay Latin, and that is checked over the whole catalogue
rather than over a sample.** A translator typing one figure in
Eastern Arabic numerals is the realistic way that rule breaks, and
it breaks silently.

Not covered here: whether a screen *looks* right. See the S53 note.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import ClassVar

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QWidget

from fintrack.core.money import Money
from fintrack.ui.i18n import (
    ISOLATE_END,
    ISOLATE_START,
    Catalogue,
    CatalogueError,
    Language,
    apply,
    current,
    direction_for,
    first_strong,
    has_foreign_digits,
    has_hebrew,
    install,
    is_neutral,
    isolate,
    isolated,
    load,
    mirrored,
    mirrored_columns,
    missing_from,
    parse,
    strip_isolates,
    tr,
    untranslated_in,
    with_foreign_digits,
)
from fintrack.ui.i18n.audit import (
    NOT_PROSE,
    files_in,
    is_prose,
    relative_to_ui,
    sources_in,
    translated_enum_members,
    unwrapped,
    visible_strings,
)
from fintrack.ui.theme import ThemeManager
from fintrack.ui.widgets.money import MoneyLabel

UI = Path(__file__).resolve().parents[2] / "fintrack" / "ui"
LOCALE = Path(__file__).resolve().parents[2] / "fintrack" / "locale"

SHUFERSAL = "שופרסל דיל"
RAMI_LEVY = "רמי לוי"
M = Money.parse


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def ui(qapp: QApplication) -> Iterator[QApplication]:
    sheet, pal, font = qapp.styleSheet(), qapp.palette(), qapp.font()
    direction = qapp.layoutDirection()
    ThemeManager(qapp)
    try:
        yield qapp
    finally:
        qapp.setStyleSheet(sheet)
        qapp.setPalette(pal)
        qapp.setFont(font)
        qapp.setLayoutDirection(direction)


@pytest.fixture
def english() -> Iterator[None]:
    """Put the catalogue back however the test left it.

    `install` is global state, which is right for an application that
    picks a language once and wrong for a test file that picks two.
    """
    before = current()
    try:
        yield
    finally:
        install(before)


@pytest.fixture
def hebrew(english: None) -> Catalogue:
    catalogue = load(Language.HEBREW)
    install(catalogue)
    return catalogue


# ---------------------------------------------------------------------------
# Direction
# ---------------------------------------------------------------------------


def test_hebrew_runs_right_to_left() -> None:
    assert direction_for(Language.HEBREW) is Qt.LayoutDirection.RightToLeft
    assert direction_for(Language.ENGLISH) is Qt.LayoutDirection.LeftToRight
    assert Language.HEBREW.is_rtl
    assert not Language.ENGLISH.is_rtl


def test_a_language_is_offered_in_its_own_name() -> None:
    """Somebody who cannot read the current language cannot read
    "Hebrew" either."""
    assert Language.HEBREW.endonym == "עברית"
    assert has_hebrew(Language.HEBREW.endonym)


def test_applying_a_language_sets_the_strings_and_the_direction_together(
    ui: QApplication, english: None
) -> None:
    """One call, because they are one decision: Hebrew strings in a
    left-to-right layout is worse than either half alone."""
    apply(ui, Language.HEBREW)
    assert ui.layoutDirection() is Qt.LayoutDirection.RightToLeft
    assert current().language is Language.HEBREW
    assert has_hebrew(tr("Accounts") if current().has("Accounts") else tr("Amount"))

    apply(ui, Language.ENGLISH)
    assert ui.layoutDirection() is Qt.LayoutDirection.LeftToRight
    assert tr("Amount") == "Amount"


@pytest.mark.parametrize(
    ("alignment", "expected"),
    [
        (Qt.AlignmentFlag.AlignLeft, Qt.AlignmentFlag.AlignRight),
        (Qt.AlignmentFlag.AlignRight, Qt.AlignmentFlag.AlignLeft),
        (Qt.AlignmentFlag.AlignHCenter, Qt.AlignmentFlag.AlignHCenter),
    ],
)
def test_alignment_mirrors(alignment: Qt.AlignmentFlag, expected: Qt.AlignmentFlag) -> None:
    """Qt mirrors what it lays out itself. A custom-painted widget
    that worked out its own geometry gets no such help, which is why
    section 10 says every one of those must be checked."""
    assert mirrored(alignment) & expected


def test_mirroring_an_alignment_twice_gives_it_back() -> None:
    for alignment in (Qt.AlignmentFlag.AlignLeft, Qt.AlignmentFlag.AlignRight):
        assert mirrored(mirrored(alignment)) == alignment


def test_a_vertical_alignment_survives_mirroring() -> None:
    """Mirroring is horizontal. A flag that also said AlignVCenter
    must come back still saying it."""
    both = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
    assert mirrored(both) & Qt.AlignmentFlag.AlignVCenter
    assert mirrored(both) & Qt.AlignmentFlag.AlignRight


def test_mirroring_keeps_the_rest_of_the_flag_either_way() -> None:
    """Both directions, because a mirror that returned a bare
    `AlignRight` would pass a test that only went left."""
    for horizontal in (Qt.AlignmentFlag.AlignLeft, Qt.AlignmentFlag.AlignRight):
        combined = horizontal | Qt.AlignmentFlag.AlignTop
        assert mirrored(combined) & Qt.AlignmentFlag.AlignTop


def test_columns_reverse_for_rtl() -> None:
    """A table's column order and a chart's category axis are the
    same question, so they get one answer."""
    assert mirrored_columns((0, 1, 2, 3)) == (3, 2, 1, 0)
    assert mirrored_columns(mirrored_columns((0, 1, 2))) == (0, 1, 2)


def test_one_column_mirrors_to_itself() -> None:
    assert mirrored_columns((0,)) == (0,)
    assert mirrored_columns(()) == ()


# ---------------------------------------------------------------------------
# Mixed direction
# ---------------------------------------------------------------------------


def test_an_amount_has_no_direction_of_its_own() -> None:
    """Which is the whole problem. A run with no strong character
    takes its direction from whatever is around it, so in a Hebrew
    sentence the minus sign drifts to the far side of the number."""
    assert is_neutral(M("-250").format())
    assert first_strong(M("-250").format()) is None


def test_a_hebrew_merchant_name_runs_right_to_left() -> None:
    assert first_strong(SHUFERSAL) is Qt.LayoutDirection.RightToLeft


def test_latin_text_runs_left_to_right() -> None:
    """The other half of `first_strong`. Without it, a function that
    answered RightToLeft to everything would pass every test above."""
    assert first_strong("Groceries") is Qt.LayoutDirection.LeftToRight
    assert first_strong("  Groceries") is Qt.LayoutDirection.LeftToRight


def test_an_already_isolated_amount_is_still_neutral_inside() -> None:
    """`is_neutral` asks about the text, not about the wrapper. The
    isolate characters carry no direction of their own, and a check
    that did not strip them would call every wrapped run directional
    and stop anybody noticing an unwrapped one."""
    assert is_neutral(isolate(M("-250").format()))
    # And the other way, or a function that answered True to
    # everything would pass both halves.
    assert not is_neutral(isolate(SHUFERSAL))
    assert not is_neutral("Groceries")


def test_an_isolated_amount_keeps_its_own_direction() -> None:
    wrapped = isolate(M("-250").format())
    assert isolated(wrapped)
    assert wrapped.startswith(ISOLATE_START)
    assert wrapped.endswith(ISOLATE_END)
    assert strip_isolates(wrapped) == M("-250").format()


def test_a_half_isolated_string_is_not_isolated() -> None:
    """Both ends or neither. A string that opens an isolate and never
    closes it reorders everything after it, which is worse than not
    wrapping at all."""
    assert not isolated(ISOLATE_START + "x")
    assert not isolated("x" + ISOLATE_END)
    assert isolated(ISOLATE_START + "x" + ISOLATE_END)


def test_wrapping_twice_does_not_nest() -> None:
    """Harmless to a renderer and confusing to a test that reads the
    string back, so it is refused."""
    once = isolate("x")
    assert isolate(once) == once


def test_an_empty_string_is_not_wrapped() -> None:
    assert isolate("") == ""


@pytest.mark.parametrize("merchant", [SHUFERSAL, RAMI_LEVY])
@pytest.mark.parametrize("amount", ["-250", "1234.50", "-8204.37"])
def test_a_real_statement_line_keeps_its_amount_together(merchant: str, amount: str) -> None:
    """The case the plan asks for: a Hebrew merchant name, a Latin
    amount and a tag in one line, with real statement values.

    The claim is narrow and checkable - the amount's characters stay
    contiguous and in order inside the isolate, whatever is around
    them.
    """
    money = M(amount).format()
    line = f"{merchant} {isolate(money)} {isolate('#groceries')}"
    assert isolate(money) in line
    assert strip_isolates(line) == f"{merchant} {money} #groceries"


def test_a_money_label_isolates_what_it_shows(ui: QApplication) -> None:
    """S41 already does this. The test is here because S53 is where
    it would be noticed if it stopped."""
    label = MoneyLabel(M("-250"))
    assert isolated(label.text())


def test_a_money_label_beside_hebrew_still_reads_as_one_amount(
    ui: QApplication,
) -> None:
    label = MoneyLabel(M("-8204.37"))
    sentence = f"{SHUFERSAL}: {label.text()}"
    shown = strip_isolates(sentence)
    # The arrow is S41's direction glyph. What matters here is that the
    # amount survives whole, with its minus sign still in front of it.
    assert shown.endswith(M("-8204.37").format())
    assert shown.startswith(f"{SHUFERSAL}: ")


def test_a_date_is_isolated_because_it_is_two_numbers_and_a_slash() -> None:
    from fintrack.ui.i18n import day

    assert strip_isolates(day("12/03/2026")) == "12/03/2026"
    assert isolated(day("12/03/2026"))


def test_a_tag_is_isolated_because_its_hash_is_neutral() -> None:
    from fintrack.ui.i18n import tag

    assert isolated(tag("#groceries"))


# ---------------------------------------------------------------------------
# Numbers stay Latin
# ---------------------------------------------------------------------------


def test_an_amount_is_the_same_in_both_languages(hebrew: Catalogue) -> None:
    """Section 10: `₪1,234.50`, not Hebrew numerals. Formatting money
    is `core`'s job and has no language in it at all, which is the
    structural reason this holds."""
    assert M("1234.50").format() == "₪1,234.50"
    assert not has_foreign_digits(M("1234.50").format())


def test_the_catalogue_smuggles_in_no_foreign_digits(hebrew: Catalogue) -> None:
    """The realistic way the rule breaks, and it breaks silently."""
    assert with_foreign_digits(hebrew) == []


def test_the_digit_check_would_find_one() -> None:
    """The control."""
    bad = Catalogue(language=Language.HEBREW, entries={"Total": "סך הכול ١٢٣"})
    assert with_foreign_digits(bad) == ["Total"]
    assert has_foreign_digits("١٢٣")
    assert not has_foreign_digits("123")


# ---------------------------------------------------------------------------
# The catalogue
# ---------------------------------------------------------------------------


def test_the_hebrew_catalogue_loads() -> None:
    catalogue = load(Language.HEBREW)
    assert catalogue.language is Language.HEBREW
    assert len(catalogue) > 200


def test_english_has_no_file_because_it_is_the_source() -> None:
    """A file translating every English string to itself would be a
    second copy of the interface, able to disagree with the first."""
    assert len(load(Language.ENGLISH)) == 0
    assert not (LOCALE / "en.ts").exists()


def test_a_missing_translation_falls_back_to_the_source(hebrew: Catalogue) -> None:
    """Not an empty string and not a marker: an interface with one
    English word among the Hebrew is readable, and one with
    `!!Accounts!!` is a bug report written to the wrong audience."""
    assert tr("a string nobody has ever translated") == "a string nobody has ever translated"


def test_an_unfinished_entry_counts_as_missing() -> None:
    """A half-typed translation on screen is worse than the English."""
    catalogue = parse(
        """<?xml version="1.0"?><TS><context><name>X</name>
        <message><source>Done</source><translation>בוצע</translation></message>
        <message><source>Half</source><translation type="unfinished"></translation></message>
        <message><source>Blank</source><translation>   </translation></message>
        </context></TS>""",
        language=Language.HEBREW,
    )
    assert catalogue.get("Done") == "בוצע"
    assert catalogue.get("Half") == "Half"
    assert set(untranslated_in(catalogue)) == {"Half", "Blank"}


def test_an_entry_marked_unfinished_is_missing_even_with_words_in_it() -> None:
    """The dangerous case: a translator left a draft in the box and
    marked it unfinished. The words are there, so a check that only
    looked for an empty translation would ship the draft."""
    catalogue = parse(
        """<?xml version="1.0"?><TS><context><name>X</name>
        <message><source>Draft</source>
        <translation type="unfinished">טיוטה</translation></message>
        </context></TS>""",
        language=Language.HEBREW,
    )
    assert catalogue.get("Draft") == "Draft"
    assert untranslated_in(catalogue) == ("Draft",)


def test_a_message_with_no_translation_element_is_missing() -> None:
    """What `lupdate` writes for a string nobody has looked at yet."""
    catalogue = parse(
        """<?xml version="1.0"?><TS><context><name>X</name>
        <message><source>Untouched</source></message>
        </context></TS>""",
        language=Language.HEBREW,
    )
    assert untranslated_in(catalogue) == ("Untouched",)
    assert not catalogue.has("Untouched")


def test_installing_a_catalogue_hands_back_the_one_it_replaced() -> None:
    """Which is the only way a test, or a language picker that failed
    half way, can put things back."""
    first = Catalogue(language=Language.ENGLISH)
    second = Catalogue(language=Language.HEBREW, entries={"Amount": "סכום"})
    previous = install(first)
    try:
        assert install(second) is first
        assert current() is second
        assert install(first) is second
    finally:
        install(previous)


def test_a_broken_file_says_so_rather_than_coming_up_empty() -> None:
    with pytest.raises(CatalogueError):
        parse("<TS><context>", language=Language.HEBREW)


def test_a_language_with_no_file_says_so(tmp_path: Path) -> None:
    with pytest.raises(CatalogueError):
        load(Language.HEBREW, folder=tmp_path)


def test_the_catalogue_admits_nothing_unfinished() -> None:
    """The shipped file, not a sample. An entry Qt Linguist marked
    unfinished is one nobody did."""
    assert untranslated_in(load(Language.HEBREW)) == ()


# ---------------------------------------------------------------------------
# No untranslated strings
# ---------------------------------------------------------------------------


def test_every_visible_string_is_in_the_hebrew_catalogue() -> None:
    """The claim the work package names, over the whole of `ui/`.

    A screen added next month fails this without anybody remembering
    to extend a list, which is the only form of the rule that
    survives a busy week.
    """
    catalogue = load(Language.HEBREW)
    missing = missing_from(catalogue, sources_in(UI))
    assert missing == [], f"{len(missing)} strings have no Hebrew: {missing[:10]}"


def test_the_coverage_check_would_notice_a_gap() -> None:
    """The control for the test above. `missing_from` returning an
    empty list for everything would make that assertion green for
    ever, and a catalogue could lose half its entries unnoticed."""
    catalogue = Catalogue(language=Language.HEBREW, entries={"Amount": "סכום"})
    assert missing_from(catalogue, {"Amount"}) == []
    assert missing_from(catalogue, {"Amount", "Account", "Merchant"}) == [
        "Account",
        "Merchant",
    ]


def test_the_catalogue_holds_nothing_the_interface_does_not_say() -> None:
    """The other direction. A catalogue that kept entries for strings
    nobody shows is a catalogue a translator wastes time on, and a
    rename that silently stopped translating something looks exactly
    like this."""
    catalogue = load(Language.HEBREW)
    shown = sources_in(UI)
    stale = sorted(source for source in catalogue.entries if source not in shown)
    assert stale == [], f"{len(stale)} entries nothing shows: {stale[:10]}"


def test_every_visible_string_went_through_tr() -> None:
    """Being in the catalogue is not enough: a call site that never
    asks is a string that stays English however good the file is."""
    missed: list[str] = []
    for path in files_in(UI):
        relative = relative_to_ui(path, UI)
        missed += unwrapped(path.read_text(encoding="utf-8"), relative, relative)
    assert missed == [], f"{len(missed)} unwrapped: {missed[:10]}"


def test_a_label_read_out_of_a_table_is_translated_too(ui: QApplication, hebrew: Catalogue) -> None:
    """The gap S54 found. A constant holding a *table* of strings -
    column headings, the (value, label) pairs behind a combo box - is
    read through a loop or a subscript, and neither looks like a
    string to a reader of the AST. Six of them were in the catalogue
    and never looked up, so they stayed English however complete the
    file was.

    Checked by building the widget and reading what is on it, which
    is the only form of the claim that cannot be satisfied by an
    entry sitting unused in he.ts.
    """
    from fintrack.ui.models.transaction_model import HEADINGS, Column
    from fintrack.ui.views.reports import BASES, GROUPINGS, headers
    from fintrack.ui.views.settings import MemorySettings, Settings, SettingsView

    screen = SettingsView(Settings(MemorySettings()))
    shown = [screen.text_size.itemText(i) for i in range(screen.text_size.count())]
    assert shown, "the picker offers nothing"
    assert all(has_hebrew(text) for text in shown), shown

    assert all(has_hebrew(name) for name in headers()), headers()
    assert has_hebrew(tr(HEADINGS[Column.MERCHANT]))
    assert all(has_hebrew(tr(label)) for _how, label in GROUPINGS)
    assert all(has_hebrew(tr(label)) for _basis, label in BASES)


def test_the_report_screens_pickers_are_translated(
    ui: QApplication, hebrew: Catalogue, tmp_path: Path
) -> None:
    """Read off the built combo boxes rather than off the constants.
    `tr(label)` being Hebrew says the catalogue has the entry; only
    the widget says the screen asked for it."""
    from fintrack.services.report_service import ReportService
    from fintrack.storage.crypto import KdfParams
    from fintrack.storage.db import Database
    from fintrack.storage.repositories import Repositories
    from fintrack.ui.views.reports import ReportsView

    database, _ = Database.create(
        tmp_path / "R.fintrack",
        "a passphrase long enough",
        params=KdfParams(time_cost=1, memory_cost=8, parallelism=1),
    )
    try:
        screen = ReportsView(ReportService(Repositories(database)), today=date(2026, 3, 15))
        grouping = [screen.grouping.itemText(i) for i in range(screen.grouping.count())]
        basis = [screen.basis.itemText(i) for i in range(screen.basis.count())]
        assert grouping and basis
        assert all(has_hebrew(text) for text in grouping), grouping
        assert all(has_hebrew(text) for text in basis), basis
        assert screen.grouping.accessibleName() and has_hebrew(screen.grouping.accessibleName())
    finally:
        database.close()


def test_the_english_run_is_left_in_english(ui: QApplication, english: None) -> None:
    """The control. Every assertion above would pass on a screen that
    was Hebrew whatever the catalogue said."""
    from fintrack.ui.views.reports import headers
    from fintrack.ui.views.settings import MemorySettings, Settings, SettingsView

    install(Catalogue(language=Language.ENGLISH))
    screen = SettingsView(Settings(MemorySettings()))
    shown = [screen.text_size.itemText(i) for i in range(screen.text_size.count())]
    assert not any(has_hebrew(text) for text in shown), shown
    assert headers() == ("Name", "Amount", "Transactions")


def visible_text(root: QWidget) -> list[str]:
    """Every string a person can read on this screen.

    Labels, buttons, checkboxes and the entries of every combo box.
    Collected off the built widgets, which is the only place that
    knows what a loop or a table lookup finally put on screen.
    """
    from PySide6.QtWidgets import QAbstractButton, QComboBox, QLabel

    found: list[str] = []
    for widget in root.findChildren(QWidget):
        if isinstance(widget, QComboBox):
            found += [widget.itemText(i) for i in range(widget.count())]
        elif isinstance(widget, QLabel | QAbstractButton):
            found.append(widget.text())
    return [strip_isolates(text).strip() for text in found if strip_isolates(text).strip()]


LATIN_IS_FINE = re.compile(r"^[\W\d_]+$")
"""A string with no letters in it - a number, a currency symbol, a
separator - is the same in both languages and is not a translation
failure."""


def english_on(root: QWidget) -> list[str]:
    """Chrome that is still in English."""
    return [
        text
        for text in visible_text(root)
        if not has_hebrew(text) and not LATIN_IS_FINE.match(text)
    ]


@pytest.fixture
def empty_repos(tmp_path: Path) -> Iterator[object]:
    """A database with nothing in it.

    Empty on purpose: a screen with transactions on it shows merchant
    names, which are a household's own words and must never be
    translated. With no data, every string on the screen is the
    application's own - so "is any of this still English" becomes a
    question with a clean answer.
    """
    from fintrack.storage.crypto import KdfParams
    from fintrack.storage.db import Database
    from fintrack.storage.repositories import Repositories

    database, _ = Database.create(
        tmp_path / "Empty.fintrack",
        "a passphrase long enough",
        params=KdfParams(time_cost=1, memory_cost=8, parallelism=1),
    )
    try:
        yield Repositories(database)
    finally:
        database.close()


def build_screens(repos: object) -> dict[str, QWidget]:
    from datetime import date

    from fintrack.services.alert_service import AlertService
    from fintrack.services.report_service import ReportService
    from fintrack.services.session import Session
    from fintrack.ui.views.accounts import AccountsView
    from fintrack.ui.views.alerts import AlertsView
    from fintrack.ui.views.reports import ReportsView
    from fintrack.ui.views.settings import MemorySettings, Settings, SettingsView
    from fintrack.ui.wizards.onboarding import AccountsPage, OnboardingWizard, PassphrasePage

    class Nothing:
        alerts: ClassVar[list[object]] = []

    class Service(AlertService):
        def current(self, source: object, *, today: date) -> object:
            return self.filter([], today=today)

    when = date(2026, 3, 15)
    return {
        "accounts": AccountsView(repos, today=when),  # type: ignore[arg-type]
        "alerts": AlertsView(Service(), Nothing(), today=when),  # type: ignore[arg-type]
        "reports": ReportsView(ReportService(repos), today=when),  # type: ignore[arg-type]
        "settings": SettingsView(Settings(MemorySettings())),
        "onboarding": OnboardingWizard(Session(), today=when),
        "passphrase": PassphrasePage(),
        "new accounts": AccountsPage(),
    }


HEBREW_SCREENS = (
    "accounts",
    "alerts",
    "reports",
    "settings",
    "onboarding",
    "passphrase",
    "new accounts",
)


@pytest.mark.parametrize("name", HEBREW_SCREENS)
def test_no_english_survives_on_a_hebrew_screen(
    ui: QApplication, hebrew: Catalogue, empty_repos: object, name: str
) -> None:
    """The test that would have caught every translation gap found so
    far, and the one the others kept failing to be.

    An AST guard can see a literal handed to a widget. It cannot see a
    label that came out of a dict, out of a loop, or through a helper
    nobody added to its list - and each of those has hidden a real gap
    in this application: nine `_labelled` captions, six table lookups,
    four section headings. This builds the screen and reads what is on
    it, which is the one question a person asks.
    """
    screen = build_screens(empty_repos)[name]
    left = english_on(screen)
    assert left == [], f"{name}: {len(left)} still English: {left}"


def test_an_english_screen_is_all_english(
    ui: QApplication, english: None, empty_repos: object
) -> None:
    """The control. Every assertion above would pass on a reader that
    found no text at all, or on an application hard-wired to Hebrew."""
    install(Catalogue(language=Language.ENGLISH))
    screen = build_screens(empty_repos)["settings"]
    shown = visible_text(screen)
    assert shown, "the reader found nothing to check"
    assert not any(has_hebrew(text) for text in shown)
    assert "Appearance" in shown


OFFENDING = '''
"""A screen with a label nobody wrapped."""
from PySide6.QtWidgets import QLabel

from fintrack.ui.i18n import tr

GREETING = "Good evening"


def build() -> QLabel:
    label = QLabel("Nothing to show yet")
    label.setToolTip(tr("why there is nothing"))
    label.setAccessibleName(GREETING)
    return label
'''

INNOCENT = '''
"""A screen built the way S53 asks."""
from PySide6.QtWidgets import QLabel

from fintrack.ui.i18n import tr

GREETING = "Good evening"


def build() -> QLabel:
    label = QLabel(tr("Nothing to show yet"))
    label.setToolTip(tr("why there is nothing"))
    label.setAccessibleName(tr(GREETING))
    return label
'''


def test_the_audit_catches_a_screen_that_forgot() -> None:
    """The control. Without it, a broken scanner and a translated
    interface look exactly the same from here."""
    found = unwrapped(OFFENDING, "sample.py")
    assert len(found) == 2, found
    assert any("Nothing to show yet" in line for line in found)
    # The second kind, and the one a reader misses: the constant's
    # definition is correct English and the call site forgot to ask.
    assert any("GREETING read without tr()" in line for line in found)


def test_the_audit_passes_a_screen_that_wrapped_everything() -> None:
    assert unwrapped(INNOCENT, "sample.py") == []


def test_the_audit_sees_the_strings_a_translator_needs() -> None:
    assert visible_strings(INNOCENT) == {
        "Nothing to show yet",
        "why there is nothing",
        "Good evening",
    }


def test_an_f_string_is_one_entry_rather_than_its_fragments() -> None:
    """`f"{n} of {total}"` is a sentence whose word order a translator
    may have to change, and handing them `" of "` on its own gives
    them no way to do it."""
    source = """
from PySide6.QtWidgets import QLabel

from fintrack.ui.i18n import tr


def build(n: int, total: int) -> QLabel:
    return QLabel(tr("{} of {}").format(n, total))
"""
    assert visible_strings(source) == {"{} of {}"}
    assert unwrapped(source, "sample.py") == []


def test_a_method_call_counts_as_wrapping_too() -> None:
    """Qt's own idiom is `self.tr("...")`. A guard that only knew the
    bare function would report every Qt-style call site as a miss and
    be switched off within a week."""
    source = """
from PySide6.QtWidgets import QLabel, QWidget


class Screen(QWidget):
    def build(self) -> QLabel:
        return QLabel(self.tr("Nothing to show yet"))
"""
    assert unwrapped(source, "sample.py") == []
    assert visible_strings(source) == {"Nothing to show yet"}


def test_the_guard_reads_the_sentence_of_an_empty_state_not_its_glyph() -> None:
    """`EmptyState(glyph, sentence)` carries its words second.

    A guard that read argument zero collected a box-drawing character
    and passed the sentence beside it, which is exactly what happened:
    five empty states were still in English on screens this had
    approved.
    """
    source = """
from fintrack.ui.i18n import tr
from fintrack.ui.widgets import EmptyState

EMPTY_GLYPH = chr(0x25A1)


def build() -> EmptyState:
    return EmptyState(EMPTY_GLYPH, "No accounts yet. Add one.")
"""
    assert visible_strings(source) == {"No accounts yet. Add one."}
    found = unwrapped(source, "sample.py")
    assert len(found) == 1
    assert "No accounts yet" in found[0]


def test_the_guard_knows_this_codebases_own_label_helpers() -> None:
    """`_labelled` and `_section` put words on screen. Each of them
    hid a set of untranslated labels - nine captions and four section
    headings - by not being in the list."""
    source = """
from PySide6.QtWidgets import QLineEdit, QWidget

from fintrack.ui.i18n import tr


def _labelled(text: str, widget: QWidget) -> QWidget:
    return widget


def _section(title: str) -> QWidget:
    return QWidget()


def build() -> QWidget:
    _section("Appearance")
    return _labelled("Theme", QLineEdit())
"""
    found = unwrapped(source, "sample.py")
    assert len(found) == 2, found
    assert any("Appearance" in line for line in found)
    assert any("Theme" in line for line in found)


def test_an_enum_member_may_not_be_translated() -> None:
    """A `StrEnum` value is what gets written to the database and to a
    settings file. Translating it makes the identifier depend on the
    language, and it is invisible in English, where most translations
    are the source text - which is how one shipped in S53."""
    offending = """
from enum import StrEnum

from fintrack.ui.i18n import tr

CHART = "chart"


class View(StrEnum):
    CHART = tr(CHART)
"""
    innocent = """
from enum import StrEnum

CHART = "chart"


class View(StrEnum):
    CHART = CHART
"""
    found = translated_enum_members(offending, "sample.py")
    assert len(found) == 1, found
    assert "View" in found[0]
    assert translated_enum_members(innocent, "sample.py") == []


def test_no_enum_in_the_interface_has_a_translated_value() -> None:
    """Over the real tree, not a sample."""
    offenders: list[str] = []
    for path in files_in(UI):
        relative = relative_to_ui(path, UI)
        offenders += translated_enum_members(path.read_text(encoding="utf-8"), relative)
    assert offenders == [], offenders


def test_the_words_inside_the_machinery_are_audited() -> None:
    """`i18n/names.py` is the one file in the package that holds
    English. Skipping the whole package would leave forty display
    names out of `he.ts` with nothing to say so."""
    audited = {path.name for path in files_in(UI) if "i18n" in path.parts}
    assert audited == {"names.py"}

    catalogue = load(Language.HEBREW)
    from fintrack.ui.i18n import names

    for table in (names.ACCOUNT_KINDS, names.THEMES, names.CADENCES):
        for word in table.values():
            assert catalogue.has(word), f"{word!r} is not in he.ts"
    for word in (*names.WEEKDAYS, *names.PRESETS.values()):
        assert catalogue.has(word), f"{word!r} is not in he.ts"


def test_a_glyph_is_not_asked_of_a_translator() -> None:
    """A string with no letter in it is a separator or a symbol, and
    putting those in a catalogue fills it with entries nobody can
    translate."""
    assert not is_prose("[]")
    assert not is_prose(" / ")
    assert not is_prose("{}")
    assert is_prose("off by")


def test_every_denied_constant_still_exists() -> None:
    """The deny-list names constants that look like prose and are not
    - settings keys, Qt states, `strftime` patterns. A renamed
    constant has to show up as a failure here rather than as a string
    quietly dropping out of the catalogue."""
    for relative, names in NOT_PROSE.items():
        source = (UI / relative).read_text(encoding="utf-8")
        for name in names:
            assert f"\n{name}" in source, f"{relative} no longer defines {name}"


def test_a_denied_constant_is_denied_however_it_is_written() -> None:
    """The deny-list names a constant, not a syntax. Every entry
    today is written `X: Final = ...`, and a file that dropped the
    annotation would otherwise start handing settings keys to a
    translator."""
    annotated = """
from typing import Final

THEME: Final = "appearance/theme"
HEADING: Final = "Appearance"
"""
    plain = """
THEME = "appearance/theme"
HEADING = "Appearance"
"""
    for source in (annotated, plain):
        assert visible_strings(source, "views/settings.py") == {"Appearance"}


def test_the_machinery_is_not_mistaken_for_a_screen() -> None:
    """`ui/i18n` holds isolate characters and language codes, not
    sentences."""
    inside = [p for p in files_in(UI) if "i18n" in p.parts]
    assert [p.name for p in inside] == ["names.py"], inside
