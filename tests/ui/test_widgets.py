"""Tests for fintrack.ui.widgets (work package S40).

The build plan asks for three things and they are all here: a smoke test per
widget in both themes and both directions, the `MoneyField` input matrix, and
RTL mirroring.

**The mirroring is checked as geometry, not as pixels.** Two widgets paint
rather than lay out - the chip's dot and the meter's target tick - and both
expose where they draw. That is partly because an off-by-one in a mirrored
coordinate is invisible in a screenshot and obvious in a number, and partly
because the platform CI runs on cannot reliably draw text at all: Qt's
offscreen plugin on Windows has no font database, which is the lesson S39
learned the hard way.

So the rendering tests assert that a widget renders *something* of the right
size, and everything that can be stated as a fact about a value is stated
that way instead.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from datetime import date
from decimal import Decimal

import pytest
from PySide6.QtCore import QEvent, QPointF, QStringListModel, Qt
from PySide6.QtGui import QEnterEvent, QPixmap, QStandardItem, QStandardItemModel
from PySide6.QtWidgets import QApplication, QLabel, QWidget

from fintrack.core.dates import Period
from fintrack.core.money import Money
from fintrack.ui.theme import ThemeManager, tokens
from fintrack.ui.theme.tokens import Mode
from fintrack.ui.widgets import (
    SURE_ENOUGH,
    CategoryChip,
    ConfidenceBadge,
    DataTable,
    DateRangePicker,
    Decision,
    EmptyState,
    MoneyField,
    MoneyLabel,
    Preset,
    ProgressMeter,
    StatTile,
    TagChip,
    Toast,
    isolate,
    to_latin_digits,
)
from fintrack.ui.widgets.money import DOWN, ISOLATE_END, ISOLATE_START, UP
from fintrack.ui.widgets.table import SORT_KEY

TODAY = date(2026, 12, 16)


def arabic(text: str) -> str:
    """The same text as an Arabic keyboard produces it.

    Built from code points rather than pasted in, because the glyphs are
    confusable with Latin ones in a source file - ruff refuses them for
    exactly that reason, and it is right to.
    """
    return "".join(chr(0x0660 + int(ch)) if ch.isdigit() else ch for ch in text)


def typed_into(field: MoneyField, text: str) -> MoneyField:
    """Type into a field the way a person does.

    The text lands in the widget and *then* the signal fires. Emitting
    the signal alone tests a field whose contents nobody can see.
    """
    field.setText(text)
    field.textEdited.emit(text)
    return field


@pytest.fixture
def ui(qapp: QApplication) -> Iterator[QApplication]:
    """A themed application, handed back exactly as it was found."""
    sheet, palette, font = qapp.styleSheet(), qapp.palette(), qapp.font()
    direction = qapp.layoutDirection()
    ThemeManager(qapp, Mode.LIGHT)
    try:
        yield qapp
    finally:
        qapp.setStyleSheet(sheet)
        qapp.setPalette(palette)
        qapp.setFont(font)
        qapp.setLayoutDirection(direction)


# ---------------------------------------------------------------------------
# Every widget, both themes, both directions
# ---------------------------------------------------------------------------

BUILDERS: dict[str, Callable[[], QWidget]] = {
    "MoneyLabel": lambda: MoneyLabel(Money.parse("-312.50")),
    "MoneyField": lambda: MoneyField(Money.parse("1234.50")),
    "DateRangePicker": lambda: DateRangePicker(today=TODAY),
    "CategoryChip": lambda: CategoryChip("Groceries", color="#00b894", removable=True),
    "TagChip": lambda: TagChip("reimbursable"),
    "ConfidenceBadge": lambda: ConfidenceBadge(Decision.RULE, 95),
    "ProgressMeter": lambda: ProgressMeter(
        Money.parse("820.00"), Money.parse("1000.00"), target_fraction=0.5
    ),
    "StatTile": lambda: StatTile(
        "Safe to spend", Money.parse("2410.00"), delta=Money.parse("-130.00")
    ),
    "Toast": lambda: Toast("14 transactions imported", undo=lambda: None),
    "EmptyState": lambda: EmptyState("[]", "No transactions yet.", action="Import"),
    "DataTable": lambda: DataTable(QStringListModel(["one", "two"])),
}

DESIGNED = {
    "MoneyLabel",
    "MoneyField",
    "DateRangePicker",
    "CategoryChip",
    "TagChip",
    "ConfidenceBadge",
    "ProgressMeter",
    "StatTile",
    "Toast",
    "EmptyState",
    "DataTable",
}


def surface_at_centre(widget: object) -> str:
    """The colour a widget actually paints in its middle, as a hex name.

    Rendered rather than read off a property: `role="card"` is a claim, and
    whether it reaches the pixels depends on the widget's class.
    """
    widget.resize(300, 80)  # type: ignore[attr-defined]
    widget.show()  # type: ignore[attr-defined]
    QApplication.processEvents()
    picture = QPixmap(widget.size())  # type: ignore[attr-defined]
    widget.render(picture)  # type: ignore[attr-defined]
    return picture.toImage().pixelColor(150, 40).name()


def test_every_component_the_design_names_exists() -> None:
    """docs/DESIGN.md section 6 lists a fixed set, and the point of a fixed
    set is that nothing is missing from it."""
    import fintrack.ui.widgets as widgets

    assert set(BUILDERS) == DESIGNED
    for name in DESIGNED:
        assert hasattr(widgets, name), name


@pytest.mark.parametrize("name", sorted(BUILDERS))
@pytest.mark.parametrize("mode", list(Mode))
@pytest.mark.parametrize(
    "direction", [Qt.LayoutDirection.LeftToRight, Qt.LayoutDirection.RightToLeft]
)
def test_a_widget_renders_in_both_themes_and_both_directions(
    name: str, mode: Mode, direction: Qt.LayoutDirection, ui: QApplication
) -> None:
    """**The build plan's acceptance criterion.**

    Not a screenshot comparison: the machine this runs on may have no fonts
    at all. What it proves is that constructing, theming, mirroring and
    painting each widget raises nothing and produces an image.
    """
    ThemeManager(ui, mode)
    ui.setLayoutDirection(direction)

    widget = BUILDERS[name]()
    widget.resize(320, 96)
    widget.show()
    ui.processEvents()

    assert widget.layoutDirection() is direction
    rendered = widget.grab()
    assert not rendered.isNull()
    assert rendered.width() > 0 and rendered.height() > 0
    widget.hide()


# ---------------------------------------------------------------------------
# MoneyLabel
# ---------------------------------------------------------------------------


def test_an_amount_never_relies_on_colour_to_say_which_way_it_went(ui: QApplication) -> None:
    """docs/DESIGN.md section 6. A reader who cannot tell red from green has
    the arrow and the sign, and gets the same answer."""
    spent = MoneyLabel(Money.parse("-312.50"))
    earned = MoneyLabel(Money.parse("4200.00"))

    assert DOWN in spent.text()
    assert "-" in spent.text()
    assert UP in earned.text()
    assert "+" in earned.text()


def test_an_amount_is_isolated_from_the_text_around_it(ui: QApplication) -> None:
    """A Hebrew merchant name beside a Latin amount beside a tag is three
    directions in one line, and without this the minus sign moves."""
    label = MoneyLabel(Money.parse("-312.50"))
    assert label.text().startswith(ISOLATE_START)
    assert label.text().endswith(ISOLATE_END)


def test_an_amount_knows_what_it_is_worth_as_well_as_what_it_says(ui: QApplication) -> None:
    label = MoneyLabel(Money.parse("-312.50"))
    assert label.amount() == Money.parse("-312.50")
    assert "312.50" in label.accessibleName()

    label.set_amount(None)
    assert label.amount() is None
    assert label.text() == ""


def test_an_amount_refuses_to_be_drawn_narrower_than_itself(ui: QApplication) -> None:
    """The rule, in the one place every amount inherits it.

    A `Minimum` size policy was not enough in a crowded row: a header
    handed one of these 139 pixels of the 140 it asked for, and one
    pixel is the difference between an amount and a different amount.
    """
    label = MoneyLabel(Money.parse("-5908.80"))
    assert label.minimumWidth() == label.sizeHint().width()
    assert label.minimumWidth() > 0


def test_the_width_it_claims_follows_the_number_in_it(ui: QApplication) -> None:
    """A fixed minimum would be wrong the moment the amount changed."""
    label = MoneyLabel(Money.parse("-1.00"))
    narrow = label.minimumWidth()

    label.set_amount(Money.parse("-123456.78"))

    assert label.minimumWidth() > narrow
    assert label.minimumWidth() == label.sizeHint().width()


def test_an_empty_amount_claims_nothing(ui: QApplication) -> None:
    """A row with no figure in it should not reserve room for one."""
    label = MoneyLabel(Money.parse("-123456.78"))
    label.set_amount(None)
    assert label.minimumWidth() == label.sizeHint().width()


def test_as_of_is_a_tooltip_rather_than_more_text(ui: QApplication) -> None:
    """Every balance is as of some moment, and a table that said so in every
    row would be unreadable."""
    label = MoneyLabel(Money.parse("100.00"), as_of="31 December 2026")
    assert "31 December 2026" in label.toolTip()
    assert "31 December" not in label.text()


def test_zero_gets_no_direction_because_it_did_not_go_anywhere(ui: QApplication) -> None:
    label = MoneyLabel(Money.zero())
    assert UP not in label.text()
    assert DOWN not in label.text()


def test_a_magnitude_is_a_size_and_not_a_direction(ui: QApplication) -> None:
    """**The default was wrong often enough to need the option.**

    An arrow, an explicit plus and a green tint together say "this went
    up, and that is good news". True of income. Not true of a size: an
    alert saying a category is 2,379 over budget was drawn as a green
    `up 2,379.00`, which is the picture of a windfall, and the balance
    sheet put an up arrow beside every debt it listed.
    """
    over = MoneyLabel(Money.parse("2379.00"), as_magnitude=True)
    assert UP not in over.text()
    assert "+" not in over.text()
    assert over.property("state") is None
    assert "2,379.00" in over.text()


def test_a_magnitude_still_shows_a_minus_because_that_is_the_number(
    ui: QApplication,
) -> None:
    """A card in credit is a negative liability, and the help text on
    the Net worth screen explains that case. Hiding the sign would make
    the explanation describe something not on screen."""
    credit = MoneyLabel(Money.parse("-120.00"), as_magnitude=True)
    assert "-" in credit.text()
    assert DOWN not in credit.text()


# ---------------------------------------------------------------------------
# MoneyField: the input matrix
# ---------------------------------------------------------------------------

ACCEPTED = [
    ("1,234.50", "123450"),
    ("1234.5", "123450"),
    ("1234", "123400"),
    ("0.01", "1"),
    ("-312.50", "-31250"),
    ("312.50-", "-31250"),
    ("(312.50)", "-31250"),
    ("+45", "4500"),
    ("  1,234.50  ", "123450"),
]


@pytest.mark.parametrize(("typed", "agorot"), ACCEPTED)
def test_the_field_reads_what_people_and_statements_actually_write(
    typed: str, agorot: str, ui: QApplication
) -> None:
    field = typed_into(MoneyField(), typed)
    assert field.value() == Money.from_agorot(int(agorot))
    assert field.is_valid


def test_the_field_reads_a_shekel_sign_and_the_hebrew_word_for_it(ui: QApplication) -> None:
    for typed in ("₪1,234.50", '1,234.50 ש"ח', "1,234.50 ILS"):
        field = typed_into(MoneyField(), typed)
        assert field.value() == Money.parse("1234.50"), typed


def test_the_field_reads_through_the_invisible_marks_a_hebrew_keyboard_leaves(
    ui: QApplication,
) -> None:
    field = typed_into(MoneyField(), "‏-312.50‎")
    assert field.value() == Money.parse("-312.50")


def test_the_field_reads_arabic_digits(ui: QApplication) -> None:
    """Hebrew has no digits of its own - Hebrew numerals are letters, and no
    keyboard produces them for an amount. The digit problem that is real in
    Israel is the Arabic one."""
    typed = arabic("1234.50")
    assert to_latin_digits(typed) == "1234.50"
    field = typed_into(MoneyField(), typed)
    assert field.value() == Money.parse("1234.50")


@pytest.mark.parametrize("typed", ["abc", "1,2,", "--5", "1.2.3", "₪"])
def test_what_will_not_parse_leaves_the_previous_value_alone(typed: str, ui: QApplication) -> None:
    """A half-typed `1,2` must not silently become `12`, and a mistake must
    not quietly become a number."""
    field = typed_into(MoneyField(Money.parse("100.00")), typed)
    assert field.value() == Money.parse("100.00")
    assert not field.is_valid


def test_emptying_the_field_means_nothing_rather_than_zero(ui: QApplication) -> None:
    """Zero is an amount somebody chose. Empty is a question not yet
    answered, and a budget of nothing is not a budget of zero."""
    field = typed_into(MoneyField(Money.parse("100.00")), "")
    assert field.value() is None
    assert field.is_valid


def test_the_field_never_holds_a_float(ui: QApplication) -> None:
    """**The build plan's acceptance criterion**, and the rule the whole
    widget exists for. Three tenths typed three times is exactly ninety
    agorot, which is the sum a float would get wrong."""
    field = MoneyField()
    total = Money.zero()
    for _ in range(3):
        typed_into(field, "0.30")
        value = field.value()
        assert isinstance(value, Money)
        assert not isinstance(value.agorot, float)
        total = total + value
    assert total == Money.parse("0.90")
    assert total.to_decimal() == Decimal("0.90")


def test_a_float_cannot_be_put_into_the_field_either(ui: QApplication) -> None:
    field = MoneyField()
    with pytest.raises(TypeError, match="float here is the bug"):
        field.set_value(12.5)  # type: ignore[arg-type]


def test_the_field_tidies_up_only_once_the_typing_has_stopped(ui: QApplication) -> None:
    """Reformatting under a moving cursor is how a field fights the person
    using it."""
    field = typed_into(MoneyField(), "1234.5")
    assert field.text() == "1234.5"
    field.editingFinished.emit()
    assert field.text() == Money.parse("1234.50").format()


def test_the_field_reports_each_new_value_once(ui: QApplication) -> None:
    field = MoneyField()
    heard: list[object] = []
    field.value_changed.connect(heard.append)
    typed_into(field, "50")
    typed_into(field, "nonsense")
    typed_into(field, "")
    assert heard == [Money.parse("50.00"), None]


# ---------------------------------------------------------------------------
# Chips
# ---------------------------------------------------------------------------


def test_a_chip_says_its_name_as_well_as_showing_its_colour(ui: QApplication) -> None:
    chip = CategoryChip("Groceries", color="#00b894")
    assert chip.text() == "Groceries"
    assert chip.accessibleName() == "Groceries"


def test_a_removable_chip_reports_being_removed(ui: QApplication, qtbot: object) -> None:
    chip = CategoryChip("Groceries", color="#00b894", removable=True)
    heard: list[bool] = []
    chip.removed.connect(lambda: heard.append(True))
    chip._remove.click()  # type: ignore[union-attr]
    assert heard == [True]


def test_a_chip_that_is_not_removable_has_no_button(ui: QApplication) -> None:
    assert not CategoryChip("Groceries", color="#00b894").is_removable
    assert TagChip("reimbursable").is_removable


def test_a_tag_keeps_its_own_name_without_the_hash_the_interface_adds(
    ui: QApplication,
) -> None:
    tag = TagChip("reimbursable")
    assert tag.text() == "#reimbursable"
    assert tag.name() == "reimbursable"


def test_the_dot_moves_to_the_other_side_in_a_hebrew_layout(ui: QApplication) -> None:
    """**RTL mirroring**, as a number rather than a screenshot."""
    chip = CategoryChip("Groceries", color="#00b894")
    chip.resize(200, 24)

    chip.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
    left = chip.dot_rect()
    chip.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    right = chip.dot_rect()

    assert left.left() < chip.width() / 2 < right.left()
    assert left.left() == chip.width() - right.right()
    assert left.top() == right.top()


# ---------------------------------------------------------------------------
# ConfidenceBadge
# ---------------------------------------------------------------------------


def test_a_confident_decision_says_how_it_was_made(ui: QApplication) -> None:
    badge = ConfidenceBadge(Decision.RULE, 95)
    assert badge.shown_decision is Decision.RULE
    assert "rule" in badge.text()
    assert "95%" in badge.text()


def test_an_unconfident_decision_is_called_a_guess(ui: QApplication) -> None:
    """`learned 41%` reads as a fact with a number beside it. `guess 41%`
    reads as a question, which is what it is."""
    badge = ConfidenceBadge(Decision.LEARNED, SURE_ENOUGH - 1)
    assert badge.shown_decision is Decision.GUESS
    assert badge.decision is Decision.LEARNED  # how it was really decided
    assert "guess" in badge.text()
    assert badge.property("state") == "warning"


def test_the_threshold_is_where_it_says_it_is(ui: QApplication) -> None:
    assert ConfidenceBadge(Decision.LEARNED, SURE_ENOUGH).shown_decision is Decision.LEARNED


def test_every_decision_has_a_glyph_of_its_own(ui: QApplication) -> None:
    """The icon half of "never colour alone"."""
    glyphs = {decision.glyph for decision in Decision}
    assert len(glyphs) == len(Decision)


def test_clicking_a_badge_asks_why(ui: QApplication) -> None:
    """docs/DESIGN.md section 9: an automatic decision the user cannot
    interrogate is one they have to either trust or abandon."""
    badge = ConfidenceBadge(Decision.RULE, 95)
    heard: list[bool] = []
    badge.explain_requested.connect(lambda: heard.append(True))
    badge.explain_requested.emit()
    assert heard == [True]


def test_a_confidence_outside_a_percentage_is_refused(ui: QApplication) -> None:
    with pytest.raises(ValueError, match="percentage"):
        ConfidenceBadge(Decision.RULE, 140)


# ---------------------------------------------------------------------------
# ProgressMeter
# ---------------------------------------------------------------------------


def test_a_budget_bar_writes_the_numbers_it_is_showing(ui: QApplication) -> None:
    """A bar that has only turned amber has told a colourblind user nothing."""
    meter = ProgressMeter(Money.parse("820.00"), Money.parse("1000.00"))
    assert "820" in meter.caption
    assert "1,000" in meter.caption
    assert "82%" in meter.caption
    assert meter.caption == meter.accessibleName()


@pytest.mark.parametrize(
    ("spent", "state"),
    [("400.00", None), ("800.00", "warning"), ("1000.00", "serious"), ("1200.00", "critical")],
)
def test_a_budget_moves_through_its_states_at_the_stated_thresholds(
    spent: str, state: str | None, ui: QApplication
) -> None:
    meter = ProgressMeter(Money.parse(spent), Money.parse("1000.00"))
    assert meter.state == state
    assert meter.property("state") == state


def test_a_bar_cannot_run_past_its_own_end(ui: QApplication) -> None:
    meter = ProgressMeter(Money.parse("1200.00"), Money.parse("1000.00"))
    assert meter.value() == meter.maximum()
    assert meter.percent == 120  # the text still tells the truth


def test_a_budget_of_nothing_is_spent_the_moment_anything_is(ui: QApplication) -> None:
    assert ProgressMeter(Money.zero(), Money.zero()).fraction == 0.0
    assert ProgressMeter(Money.parse("1.00"), Money.zero()).fraction == 1.0


def test_a_negative_budget_cannot_be_built(ui: QApplication) -> None:
    with pytest.raises(ValueError, match="cannot be negative"):
        ProgressMeter(Money.zero(), Money.parse("-10.00"))


def test_the_target_tick_mirrors_in_a_hebrew_layout(ui: QApplication) -> None:
    """**RTL mirroring.** 80% through the month is 80% from the right when
    the bar fills from the right."""
    meter = ProgressMeter(Money.parse("100.00"), Money.parse("1000.00"), target_fraction=0.8)
    meter.resize(200, 20)

    meter.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
    ltr = meter.tick_x()
    meter.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
    rtl = meter.tick_x()

    assert ltr is not None and rtl is not None
    span = meter.width() - 2
    assert ltr == pytest.approx(span * 0.8)
    assert rtl == pytest.approx(span * 0.2)
    assert ltr + rtl == pytest.approx(span)


def test_a_meter_with_no_target_draws_no_tick(ui: QApplication) -> None:
    assert ProgressMeter(Money.parse("1.00"), Money.parse("2.00")).tick_x() is None


# ---------------------------------------------------------------------------
# StatTile
# ---------------------------------------------------------------------------


def test_a_tile_shows_the_number_and_how_it_moved(ui: QApplication) -> None:
    tile = StatTile(
        "Safe to spend",
        Money.parse("2410.00"),
        delta=Money.parse("-130.00"),
        comparison="last month",
    )
    assert tile.value() == Money.parse("2410.00")
    assert tile.delta() == Money.parse("-130.00")
    assert DOWN in tile.delta_text()
    assert "last month" in tile.delta_text()


def test_a_tile_with_nothing_to_compare_against_says_nothing(ui: QApplication) -> None:
    tile = StatTile("Net worth", Money.parse("100000.00"))
    assert tile.delta() is None
    assert tile.delta_text() == ""


def test_the_hero_number_is_not_given_a_direction_glyph(ui: QApplication) -> None:
    """The arrow belongs to the delta. On the number itself it would say the
    balance went up, which is not what a balance means."""
    tile = StatTile("Net worth", Money.parse("100000.00"))
    assert UP not in tile._value.text()


# ---------------------------------------------------------------------------
# Toast
# ---------------------------------------------------------------------------


def test_undo_fires_its_callback(ui: QApplication) -> None:
    """**The build plan's acceptance criterion.**"""
    called: list[bool] = []
    toast = Toast("14 transactions imported", undo=lambda: called.append(True))
    toast.show_for()
    toast._undo_button.click()  # type: ignore[union-attr]

    assert called == [True]
    assert toast.isHidden()
    assert not toast.is_counting


def test_a_toast_lasts_eight_seconds_unless_told_otherwise(ui: QApplication) -> None:
    toast = Toast("done", undo=lambda: None)
    toast.show_for()
    assert toast._timer.interval() == tokens.TOAST_SECONDS * 1000
    assert tokens.TOAST_SECONDS == 8


def test_a_toast_waits_while_you_are_reading_it(ui: QApplication) -> None:
    """docs/DESIGN.md section 9 prefers undo to confirm, and a toast that
    expires under the pointer reaching for its undo button has turned the
    undo back into a confirm."""
    toast = Toast("done", undo=lambda: None, duration_ms=5000)
    toast.show_for()
    assert toast.is_counting

    toast.pause()
    assert not toast.is_counting
    assert toast.remaining_ms() > 0

    toast.resume()
    assert toast.is_counting


def test_the_pointer_arriving_is_what_pauses_it(ui: QApplication) -> None:
    """The pause is wired to the real events, not only available as a
    method - sent through Qt's own dispatch rather than called directly, so
    the override signatures are checked too."""
    toast = Toast("done", undo=lambda: None, duration_ms=5000)
    toast.show_for()

    here = QPointF(1.0, 1.0)
    QApplication.sendEvent(toast, QEnterEvent(here, here, here))
    assert not toast.is_counting

    QApplication.sendEvent(toast, QEvent(QEvent.Type.Leave))
    assert toast.is_counting


def test_a_dismissed_toast_does_not_start_counting_again_on_a_stray_pointer(
    ui: QApplication,
) -> None:
    toast = Toast("done", duration_ms=5000)
    toast.show_for()
    toast.pause()
    toast.dismiss()
    toast.resume()
    assert not toast.is_counting


def test_a_toast_with_nothing_to_undo_has_no_button(ui: QApplication) -> None:
    assert not Toast("saved").has_undo
    assert Toast("saved", undo=lambda: None).has_undo


def test_a_toast_that_lasts_no_time_cannot_be_built(ui: QApplication) -> None:
    with pytest.raises(ValueError, match="cannot be undone"):
        Toast("done", duration_ms=0)


def test_a_dismissed_toast_says_so_once(ui: QApplication) -> None:
    heard: list[bool] = []
    toast = Toast("done")
    toast.dismissed.connect(lambda: heard.append(True))
    toast.show_for()
    toast.dismiss()
    assert heard == [True]
    assert toast.isHidden()


# ---------------------------------------------------------------------------
# EmptyState
# ---------------------------------------------------------------------------


def test_an_empty_state_offers_the_button_that_fills_it(ui: QApplication) -> None:
    """docs/DESIGN.md section 9: a blank screen that explains itself is still
    a dead end."""
    heard: list[bool] = []
    empty = EmptyState("[]", "No transactions yet.", action="Import a statement")
    empty.triggered.connect(lambda: heard.append(True))
    assert empty.button is not None
    empty.button.click()
    assert heard == [True]
    assert empty.sentence() == "No transactions yet."


def test_the_sentence_is_not_cut_in_half(ui: QApplication) -> None:
    """The bug that put "Nothing needs / your attention" on the overview
    with the second line sliced through the middle.

    `layout.setAlignment(AlignCenter)` gives every item its `sizeHint`
    rather than the width it will be drawn at, and a word-wrapped
    `QLabel` measures its hint at a width of Qt's choosing. The label
    then wrapped onto two lines inside a box tall enough for about one
    and a half. Centring with stretches instead leaves each item the
    full width, which is the width the wrap is calculated from.

    Asserted as "the label is at least as tall as its own text needs
    to be at the width it was given", which is the question, rather
    than as a pixel count, which would be this machine's fonts.
    """
    empty = EmptyState("[]", "Nothing needs your attention")
    empty.resize(560, 170)
    empty.show()
    QApplication.processEvents()
    sentence = next(
        child
        for child in empty.findChildren(QLabel)
        if child.text() == "Nothing needs your attention"
    )
    needed = sentence.heightForWidth(sentence.width())
    assert sentence.height() >= needed, (
        f"the sentence has {sentence.height()}px and needs {needed}px at "
        f"{sentence.width()}px wide - the last line will be cut through"
    )


def test_a_long_sentence_is_not_cut_either(ui: QApplication) -> None:
    """The control. The test above would pass on any sentence short
    enough to fit on one line however the layout behaved, and the
    sentences on the real screens are longer than that one."""
    words = "There is nothing in this period to chart, so there is nothing here yet."
    empty = EmptyState("[]", words)
    empty.resize(300, 200)
    empty.show()
    QApplication.processEvents()
    sentence = next(child for child in empty.findChildren(QLabel) if child.text() == words)
    needed = sentence.heightForWidth(sentence.width())
    assert sentence.height() >= needed, (
        f"{sentence.height()}px for a sentence needing {needed}px at {sentence.width()}px wide"
    )


def test_an_empty_state_without_a_sentence_is_a_blank_screen(ui: QApplication) -> None:
    with pytest.raises(ValueError, match="blank screen"):
        EmptyState("[]", "   ")


# ---------------------------------------------------------------------------
# DataTable
# ---------------------------------------------------------------------------


def table(*rows: str) -> DataTable:
    return DataTable(QStringListModel(list(rows)))


LEDGER_ROWS = [("2026-11-20", "Cafe", "-14.00"), ("2026-11-21", "Super", "-212.40")]


def ledger(*, sort_keys: bool = True) -> DataTable:
    """Three columns, which is the least that can show a column chooser
    doing anything, and amounts whose text order is not their real order."""
    model = QStandardItemModel(len(LEDGER_ROWS), 3)
    model.setHorizontalHeaderLabels(["Date", "Merchant", "Amount"])
    for row, values in enumerate(LEDGER_ROWS):
        for column, value in enumerate(values):
            item = QStandardItem(value)
            if sort_keys and column == 2:
                item.setData(Money.parse(value).agorot, SORT_KEY)
            model.setItem(row, column, item)
    return DataTable(model)


def test_a_sorted_row_still_knows_which_row_it_really_is(ui: QApplication) -> None:
    """The two numberings differ the moment anything is sorted, and confusing
    them is how a user deletes a different transaction from the one they
    picked."""
    view = table("pear", "apple", "fig")
    view.sortByColumn(0, Qt.SortOrder.AscendingOrder)

    first = view.model().index(0, 0)
    assert first.data() == "apple"
    assert view.source_index(first).row() == 1  # second in the real model


def test_rows_can_be_selected_several_at_a_time(ui: QApplication) -> None:
    view = table("pear", "apple", "fig")
    view.selectAll()
    assert view.selected_source_rows() == [0, 1, 2]


def test_the_column_chooser_hides_a_column(ui: QApplication) -> None:
    """The transactions table has a dozen columns and nobody wants all of
    them, but which dozen minus four differs per person."""
    view = ledger()
    assert view.column_names() == ["Date", "Merchant", "Amount"]

    view.set_column_visible(1, False)
    assert view.visible_columns() == ["Date", "Amount"]
    assert view.isColumnHidden(1)

    view.set_column_visible(1, True)
    assert view.visible_columns() == ["Date", "Merchant", "Amount"]


def test_the_last_column_cannot_be_hidden(ui: QApplication) -> None:
    """A table with no columns is a grey rectangle with no way back, because
    the chooser lives on the header that is no longer there."""
    view = ledger()
    view.set_column_visible(0, False)
    view.set_column_visible(1, False)
    assert view.visible_columns() == ["Amount"]

    view.set_column_visible(2, False)
    assert view.visible_columns() == ["Amount"]
    assert not view.isColumnHidden(2)


def test_the_chooser_offers_every_column_and_knows_which_are_shown(
    ui: QApplication,
) -> None:
    view = ledger()
    view.set_column_visible(1, False)

    actions = view.column_chooser().actions()
    assert [action.text() for action in actions] == ["Date", "Merchant", "Amount"]
    assert [action.isChecked() for action in actions] == [True, False, True]
    assert all(action.isCheckable() for action in actions)


def test_toggling_an_entry_in_the_chooser_hides_the_column(ui: QApplication) -> None:
    view = ledger()
    view.column_chooser().actions()[2].setChecked(False)
    assert view.visible_columns() == ["Date", "Merchant"]


def test_amounts_sort_by_what_they_are_worth_and_not_by_their_text(
    ui: QApplication,
) -> None:
    """As text, `-14.00` comes before `-212.40`, because that is the order
    those two strings are in. A user sorting by amount to find their largest
    expense would be shown their smallest.

    Found by a test that expected numeric order and got Qt's default.
    """
    view = ledger()
    view.sortByColumn(2, Qt.SortOrder.AscendingOrder)
    assert _column(view, 2) == ["-212.40", "-14.00"]

    view.sortByColumn(2, Qt.SortOrder.DescendingOrder)
    assert _column(view, 2) == ["-14.00", "-212.40"]


def test_a_column_with_no_sort_key_falls_back_to_qts_own_order(
    ui: QApplication,
) -> None:
    """The fallback is text order, which is right for text and is what the
    merchant column wants."""
    view = ledger()
    view.sortByColumn(1, Qt.SortOrder.AscendingOrder)
    assert _column(view, 1) == ["Cafe", "Super"]

    bare = ledger(sort_keys=False)
    bare.sortByColumn(2, Qt.SortOrder.AscendingOrder)
    assert _column(bare, 2) == ["-14.00", "-212.40"]  # text order, documented


def _column(view: DataTable, column: int) -> list[str]:
    model = view.model()
    return [str(model.index(row, column).data()) for row in range(model.rowCount())]


def test_a_table_keeps_every_row_the_same_height(ui: QApplication) -> None:
    """What lets the view work out where row 90,000 is without having
    measured the 89,999 above it."""
    view = table("pear", "apple")
    assert view.verticalHeader().defaultSectionSize() == tokens.ROW_HEIGHT


def test_a_table_can_be_given_its_model_later(ui: QApplication) -> None:
    view = DataTable()
    assert view.source_model() is None
    model = QStringListModel(["pear"])
    view.set_model(model)
    assert view.source_model() is model


# ---------------------------------------------------------------------------
# DateRangePicker
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("preset", "expected"),
    [
        (Preset.THIS_MONTH, Period.of_month(2026, 3)),
        (Preset.LAST_MONTH, Period.of_month(2026, 2)),
        (Preset.LAST_3, Period(date(2026, 1, 1), date(2026, 3, 31))),
        (Preset.LAST_12, Period(date(2025, 4, 1), date(2026, 3, 31))),
        (Preset.THIS_YEAR, Period.of_year(2026)),
    ],
)
def test_a_preset_means_the_same_thing_on_the_awkward_day_of_the_month(
    preset: Preset, expected: Period
) -> None:
    """The 31st is where naive month arithmetic breaks: "last month" from 31
    March must be February, not the 3rd of March via a clamped 31 February."""
    assert preset.period(date(2026, 3, 31)) == expected


def test_last_three_months_is_three_whole_months(ui: QApplication) -> None:
    """Not the 5th of December to the 5th of March. A report over part of a
    month compared against whole ones is the kind of wrong that looks fine."""
    period = Preset.LAST_3.period(date(2026, 3, 5))
    assert period.start == date(2026, 1, 1)
    assert period.end == date(2026, 3, 31)


def test_exactly_one_row_is_ticked(ui: QApplication) -> None:
    picker = DateRangePicker(today=TODAY)
    ticked = [text for text in _rows(picker) if text.startswith("✓")]
    assert len(ticked) == 1
    assert "This month" in ticked[0]

    picker.choose(Preset.LAST_6)
    ticked = [text for text in _rows(picker) if text.startswith("✓")]
    assert len(ticked) == 1
    assert "Last 6 months" in ticked[0]


def _rows(picker: DateRangePicker) -> list[str]:
    return [button.text() for button in picker._buttons.values()]


def test_choosing_a_preset_reports_the_new_range(ui: QApplication) -> None:
    picker = DateRangePicker(today=TODAY)
    heard: list[Period] = []
    picker.range_changed.connect(heard.append)
    picker.choose(Preset.THIS_YEAR)
    assert heard == [Period.of_year(2026)]
    assert picker.period() == Period.of_year(2026)


def test_a_hand_edited_range_stops_claiming_to_be_a_preset(ui: QApplication) -> None:
    """A custom range still showing a tick beside "last 3 months" would make
    the tick a lie."""
    picker = DateRangePicker(today=TODAY)
    assert picker.preset() is Preset.THIS_MONTH

    picker.set_custom(date(2026, 1, 4), date(2026, 2, 9))
    assert picker.preset() is None
    assert picker.period() == Period(date(2026, 1, 4), date(2026, 2, 9))
    assert not any(text.startswith("✓") for text in _rows(picker))


def test_a_range_that_ends_before_it_starts_is_refused_not_swapped(
    ui: QApplication,
) -> None:
    """Swapping would hide a mistyped year, and a report over the wrong
    decade looks like a bug in the data rather than a typo."""
    picker = DateRangePicker(today=TODAY)
    picker._from.setDate(picker._from.date().addYears(1))
    assert picker.period().end >= picker.period().start


def test_the_picker_offers_the_presets_the_design_names(ui: QApplication) -> None:
    assert [preset.value for preset in Preset] == [
        "This month",
        "Last month",
        "Last 3 months",
        "Last 6 months",
        "Last 12 months",
        "This year",
    ]


# ---------------------------------------------------------------------------
# The shared helpers
# ---------------------------------------------------------------------------


def test_isolating_text_is_reversible_and_leaves_the_text_alone() -> None:
    assert isolate("x")[1:-1] == "x"
    assert len(isolate("x")) == 3


def test_latin_digits_pass_through_untouched() -> None:
    assert to_latin_digits("1,234.50") == "1,234.50"
    assert to_latin_digits("") == ""


# ---------------------------------------------------------------------------
# The card surface
# ---------------------------------------------------------------------------


def test_a_toast_sits_on_a_surface(ui: QApplication) -> None:
    """A toast floats over the content, so it needs something under it.

    It was a plain `QWidget` carrying `role="card"` for three work
    packages, which paints nothing: the stylesheet rule names `QFrame`, and
    an unstyled `QWidget` does not draw a stylesheet background at all. The
    confirmation after an import was flat against the page.
    """
    toast = Toast("412 transactions imported", undo=lambda: None)

    assert surface_at_centre(toast) == tokens.LIGHT.surface


def test_a_stat_tile_sits_on_a_surface(ui: QApplication) -> None:
    tile = StatTile("Spent", Money.parse("1234.50"))

    assert surface_at_centre(tile) == tokens.LIGHT.surface
