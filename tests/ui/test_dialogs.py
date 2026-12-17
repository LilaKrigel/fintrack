"""Tests for the three dialogs (work package S45).

The build plan asks for three: split balancing, tag creation, and the
bulk-apply offer with its undo. Two of them needed deciding how to test at
all.

**"A split cannot be saved unbalanced" is checked twice**, because it is
promised twice. The Save button being disabled is what a person meets, and
`save()` raising is what a caller meets; a test of only the first would
pass on a dialog whose guarantee was one `setEnabled(True)` away from gone,
and a test of only the second would pass on a dialog that let you press it.

**The offer's count is checked against the rows it actually changes.** An
offer that said 23 and wrote 24 would satisfy any test that only read the
sentence, so the tests apply the offer through the service and count what
moved - and then undo it and count what came back.

The arithmetic is tested on its own, without a window, because that is
where it is written and where S22 will find it.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication, QWidget

from fintrack.core.models import (
    Account,
    AccountKind,
    Category,
    CategoryKind,
    Merchant,
    Split,
    Tag,
    Transaction,
)
from fintrack.core.money import Money
from fintrack.services.transactions import TransactionService
from fintrack.storage.crypto import KdfParams
from fintrack.storage.db import Database
from fintrack.storage.repositories import Repositories
from fintrack.ui.theme import ThemeManager
from fintrack.ui.views.dialogs.category_picker import (
    APPLY,
    CHOOSE_FIRST,
    CLEAR_IT,
    MIXED_MERCHANTS,
    NO_OTHERS,
    NOTHING_MATCHES,
    NOTHING_SELECTED,
    UNKNOWN_MERCHANT,
    CategoryPicker,
    Choice,
    look_around,
    offer_in,
    path_of,
)
from fintrack.ui.views.dialogs.split_editor import (
    MINIMUM_PARTS,
    NOT_AN_AMOUNT,
    TOO_MUCH,
    Mode,
    SplitEditor,
)
from fintrack.ui.views.dialogs.splitting import (
    A_PART_OF_NOTHING,
    NOTHING_TO_DIVIDE,
    TOO_FEW,
    WHOLE,
    BalanceState,
    Part,
    SplitError,
    absorb_remainder,
    balance_of,
    even_parts,
    percentage_parts,
    preview_amounts,
    signed_like,
    to_splits,
    validated,
)
from fintrack.ui.views.dialogs.tag_picker import (
    NO_TAGS_YET,
    TagPicker,
    already_exists,
    coverage_sentence,
    create_label,
    normalise,
)
from fintrack.ui.views.dialogs.tag_picker import (
    NOTHING_MATCHES as TAG_NOTHING_MATCHES,
)
from fintrack.ui.widgets import MoneyField

FAST = KdfParams(time_cost=1, memory_cost=8, parallelism=1)
SPEND = Money.parse("-212.40")


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def repos(tmp_path: Path) -> Iterator[Repositories]:
    database, _ = Database.create(tmp_path / "T.fintrack", "pass", params=FAST)
    yield Repositories(database)
    database.close()


@pytest.fixture
def account(repos: Repositories) -> Account:
    return repos.accounts.add(
        Account(
            name="Current",
            kind=AccountKind.CHECKING,
            institution="Test Bank",
            opening_date=date(2026, 1, 1),
        )
    )


@pytest.fixture
def groceries(repos: Repositories) -> Category:
    return repos.categories.add(Category(name="Groceries", kind=CategoryKind.EXPENSE))


@pytest.fixture
def transport(repos: Repositories) -> Category:
    return repos.categories.add(Category(name="Transport", kind=CategoryKind.EXPENSE))


@pytest.fixture
def household(repos: Repositories, groceries: Category) -> Category:
    return repos.categories.add(
        Category(name="Cleaning", kind=CategoryKind.EXPENSE, parent_id=groceries.id)
    )


@pytest.fixture
def pharmacy(repos: Repositories) -> Merchant:
    return repos.merchants.add(Merchant(display_name="Super-Pharm", normalized_key="super-pharm"))


@pytest.fixture
def ui(qapp: QApplication) -> Iterator[QApplication]:
    sheet, palette, font = qapp.styleSheet(), qapp.palette(), qapp.font()
    direction = qapp.layoutDirection()
    ThemeManager(qapp)
    try:
        yield qapp
    finally:
        qapp.setStyleSheet(sheet)
        qapp.setPalette(palette)
        qapp.setFont(font)
        qapp.setLayoutDirection(direction)


def a_transaction(
    account: Account,
    *,
    amount: str = "-212.40",
    merchant: str = "Super-Pharm",
    identity: str = "a",
    merchant_id: int | None = None,
    category_id: int | None = None,
) -> Transaction:
    assert account.id is not None
    return Transaction(
        account_id=account.id,
        purchase_date=date(2026, 3, 1),
        charge_date=date(2026, 3, 1),
        amount=Money.parse(amount),
        merchant_raw=merchant,
        identity_hash=identity.ljust(16, "0"),
        merchant_id=merchant_id,
        category_id=category_id,
    )


@pytest.fixture
def spend(repos: Repositories, account: Account) -> Transaction:
    return repos.transactions.add(a_transaction(account))


def typed_into(field: MoneyField, text: str) -> MoneyField:
    """Type into a field the way a person does: the text lands, then the signal."""
    field.setText(text)
    field.textEdited.emit(text)
    return field


def editor_for(transaction: Transaction, *categories: Category) -> SplitEditor:
    return SplitEditor(transaction, list(categories))


def shown(widget: QWidget, within: QWidget) -> bool:
    """Whether a widget would be on screen if the window were.

    `isVisible()` is false for everything in a window nobody has shown, so
    it cannot tell "hidden on purpose" from "never opened". `isVisibleTo`
    answers the question actually being asked.
    """
    return widget.isVisibleTo(within)


# ---------------------------------------------------------------------------
# The arithmetic, with no window anywhere near it
# ---------------------------------------------------------------------------


def test_a_part_of_a_debit_is_a_debit() -> None:
    assert signed_like(SPEND, Money.parse("50")) == Money.parse("-50")
    assert signed_like(SPEND, Money.parse("-50")) == Money.parse("-50")


def test_a_part_of_income_is_income() -> None:
    income = Money.parse("9500")
    assert signed_like(income, Money.parse("-100")) == Money.parse("100")


def test_the_remainder_is_what_is_still_unplaced() -> None:
    balance = balance_of(SPEND, [Part(Money.parse("-200"))])
    assert balance.remainder == Money.parse("-12.40")
    assert balance.state is BalanceState.SHORT
    assert "12.40" in balance.sentence()
    assert "still to place" in balance.sentence()


def test_over_the_whole_is_told_apart_from_short_of_it() -> None:
    balance = balance_of(SPEND, [Part(Money.parse("-300"))])
    assert balance.state is BalanceState.OVER
    assert "more than the transaction" in balance.sentence()


def test_balanced_says_so_in_words() -> None:
    balance = balance_of(SPEND, [Part(Money.parse("-212.40"))])
    assert balance.is_balanced
    assert balance.state is BalanceState.BALANCED
    assert balance.sentence() == "every agora is placed"


def test_three_equal_parts_of_an_odd_amount_sum_back_exactly() -> None:
    parts = even_parts(Money.parse("-100.01"), [None, None, None])
    assert sum((p.amount for p in parts), Money.zero()) == Money.parse("-100.01")
    assert [p.amount.agorot for p in parts] == [-3334, -3334, -3333]


def test_even_parts_needs_somewhere_to_put_them() -> None:
    with pytest.raises(SplitError, match=TOO_FEW):
        even_parts(SPEND, [])


def test_percentages_must_total_a_hundred() -> None:
    with pytest.raises(SplitError, match="these total 90"):
        percentage_parts(SPEND, [40, 50], [None, None])


def test_percentage_parts_sum_back_exactly() -> None:
    parts = percentage_parts(Money.parse("-100.01"), [33, 33, 34], [1, 2, 3])
    assert sum((p.amount for p in parts), Money.zero()) == Money.parse("-100.01")
    assert [p.category_id for p in parts] == [1, 2, 3]


def test_a_preview_below_the_whole_carries_the_remainder_as_a_weight() -> None:
    previews = preview_amounts(Money.parse("-100.00"), [25, 25])
    assert previews == [Money.parse("-25"), Money.parse("-25")]


def test_a_preview_at_the_whole_is_what_the_save_would_write() -> None:
    total = Money.parse("-100.01")
    previews = preview_amounts(total, [33, 33, 34])
    saved = [part.amount for part in percentage_parts(total, [33, 33, 34], [None, None, None])]
    assert previews == saved


def test_there_is_no_preview_of_more_than_everything() -> None:
    assert preview_amounts(SPEND, [60, 60]) is None


def test_nothing_typed_yet_previews_as_nothing() -> None:
    assert preview_amounts(SPEND, [0, 0]) == [Money.zero(), Money.zero()]


def test_the_remainder_can_be_given_to_one_part() -> None:
    parts = [Part(Money.parse("-200")), Part(Money.parse("-10"))]
    rebalanced = absorb_remainder(SPEND, parts, 1)
    assert balance_of(SPEND, rebalanced).is_balanced
    assert rebalanced[1].amount == Money.parse("-12.40")
    assert rebalanced[0].amount == parts[0].amount


def test_the_remainder_cannot_be_given_to_a_part_that_is_not_there() -> None:
    with pytest.raises(SplitError, match="no part 5"):
        absorb_remainder(SPEND, [Part(SPEND)], 5)


def test_a_transaction_of_nothing_cannot_be_divided() -> None:
    with pytest.raises(SplitError, match=NOTHING_TO_DIVIDE):
        validated(Money.zero(), [Part(Money.zero()), Part(Money.zero())])


def test_one_part_is_not_a_split() -> None:
    with pytest.raises(SplitError, match="at least two parts"):
        validated(SPEND, [Part(SPEND)])


def test_a_part_of_nothing_is_refused() -> None:
    parts = [Part(SPEND), Part(Money.zero())]
    with pytest.raises(SplitError, match="not a part"):
        validated(SPEND, parts)


def test_an_unbalanced_split_is_refused_with_the_remainder_in_the_sentence() -> None:
    parts = [Part(Money.parse("-100")), Part(Money.parse("-100"))]
    with pytest.raises(SplitError, match=r"12\.40"):
        validated(SPEND, parts)


def test_a_balanced_split_comes_back_whole() -> None:
    parts = [Part(Money.parse("-200"), 1), Part(Money.parse("-12.40"), 2)]
    assert validated(SPEND, parts) == tuple(parts)


def test_parts_become_splits_that_remember_where_they_came_from() -> None:
    parts = [Part(Money.parse("-200"), 1, note="chemist"), Part(Money.parse("-12.40"), 2)]
    splits = to_splits(7, parts)
    assert [s.transaction_id for s in splits] == [7, 7]
    assert splits[0].note == "chemist"
    assert splits[0].category_id == 1


@pytest.mark.parametrize("agorot", [1, 7, 99, 100, 10_001, 212_40, 999_999])
@pytest.mark.parametrize("ways", [2, 3, 7])
def test_every_even_division_sums_back_exactly(agorot: int, ways: int) -> None:
    """The property S22 states: the parts always sum to the parent."""
    total = Money.from_agorot(-agorot)
    parts = even_parts(total, [None] * ways)
    assert sum((p.amount for p in parts), Money.zero()) == total


# ---------------------------------------------------------------------------
# The split editor
# ---------------------------------------------------------------------------


def test_it_opens_with_two_empty_parts_and_nothing_to_save(
    ui: QApplication, spend: Transaction, groceries: Category
) -> None:
    editor = editor_for(spend, groceries)
    assert len(editor.rows) == MINIMUM_PARTS
    assert not editor.save_button.isEnabled()
    assert not editor.can_save


def test_the_first_part_starts_on_the_transactions_own_category(
    ui: QApplication, repos: Repositories, account: Account, groceries: Category
) -> None:
    stored = repos.transactions.add(a_transaction(account, category_id=groceries.id))
    editor = editor_for(stored, groceries)
    assert editor.rows[0].category_id() == groceries.id


def test_typing_amounts_that_balance_makes_it_saveable(
    ui: QApplication, spend: Transaction, groceries: Category, transport: Category
) -> None:
    editor = editor_for(spend, groceries, transport)
    typed_into(editor.rows[0].amount, "200")
    typed_into(editor.rows[1].amount, "12.40")
    assert editor.balance().is_balanced
    assert editor.summary.text() == "every agora is placed"
    assert editor.save_button.isEnabled()


def test_the_remainder_is_live(ui: QApplication, spend: Transaction, groceries: Category) -> None:
    editor = editor_for(spend, groceries)
    typed_into(editor.rows[0].amount, "200")
    assert editor.remainder.amount() == Money.parse("-12.40")
    typed_into(editor.rows[0].amount, "100")
    assert editor.remainder.amount() == Money.parse("-112.40")


def test_a_part_typed_as_positive_is_still_part_of_a_purchase(
    ui: QApplication, spend: Transaction, groceries: Category
) -> None:
    editor = editor_for(spend, groceries)
    typed_into(editor.rows[0].amount, "200")
    typed_into(editor.rows[1].amount, "-12.40")
    assert editor.balance().is_balanced
    assert all(part.amount.is_negative for part in editor.parts())


def test_an_unbalanced_split_cannot_be_saved_by_the_button_or_by_the_method(
    ui: QApplication, spend: Transaction, groceries: Category
) -> None:
    editor = editor_for(spend, groceries)
    typed_into(editor.rows[0].amount, "100")
    typed_into(editor.rows[1].amount, "100")
    assert not editor.save_button.isEnabled()
    with pytest.raises(SplitError, match=r"12\.40"):
        editor.save()


def test_an_empty_row_is_a_part_of_nothing_and_blocks_the_save(
    ui: QApplication, spend: Transaction, groceries: Category
) -> None:
    editor = editor_for(spend, groceries)
    typed_into(editor.rows[0].amount, "212.40")
    assert not editor.can_save
    with pytest.raises(SplitError, match=A_PART_OF_NOTHING):
        editor.save()


def test_half_typed_text_cannot_balance_a_split(
    ui: QApplication, spend: Transaction, groceries: Category
) -> None:
    """`MoneyField` keeps the last amount it understood, so the editor has
    to ask whether the field is still readable - not only what it holds."""
    editor = editor_for(spend, groceries)
    typed_into(editor.rows[0].amount, "200")
    typed_into(editor.rows[1].amount, "12.40")
    # Read into a name: mypy narrows `editor.can_save` at the expression and
    # would then call the rest of this test unreachable.
    balanced = editor.can_save
    assert balanced
    typed_into(editor.rows[1].amount, "1,2")
    assert editor.rows[1].typed_amount() == Money.parse("12.40")
    assert not editor.can_save
    assert NOT_AN_AMOUNT in editor.summary.text()


def test_dividing_equally_fills_every_row_exactly(
    ui: QApplication, repos: Repositories, account: Account, groceries: Category
) -> None:
    odd = repos.transactions.add(a_transaction(account, amount="-100.01", identity="b"))
    editor = editor_for(odd, groceries)
    editor.add_part()
    editor.divide_evenly()
    assert editor.balance().is_balanced
    assert [row.typed_amount() for row in editor.rows] == [
        Money.from_agorot(-3334),
        Money.from_agorot(-3334),
        Money.from_agorot(-3333),
    ]


def test_put_the_rest_here_balances_the_split(
    ui: QApplication, spend: Transaction, groceries: Category
) -> None:
    editor = editor_for(spend, groceries)
    typed_into(editor.rows[0].amount, "200")
    typed_into(editor.rows[1].amount, "1")
    editor.rows[1].rest.click()
    assert editor.balance().is_balanced
    assert editor.rows[1].typed_amount() == Money.parse("-12.40")


def test_removing_a_part_moves_the_remainder(
    ui: QApplication, spend: Transaction, groceries: Category
) -> None:
    editor = editor_for(spend, groceries)
    typed_into(editor.rows[0].amount, "200")
    typed_into(editor.rows[1].amount, "12.40")
    editor.rows[1].remove.click()
    assert len(editor.rows) == 1
    assert editor.remainder.amount() == Money.parse("-12.40")
    assert not editor.can_save


def test_adding_a_part_leaves_it_unsaveable_until_it_is_filled(
    ui: QApplication, spend: Transaction, groceries: Category
) -> None:
    editor = editor_for(spend, groceries)
    typed_into(editor.rows[0].amount, "200")
    typed_into(editor.rows[1].amount, "12.40")
    assert editor.can_save
    editor.add_part()
    assert not editor.can_save


def test_the_mode_survives_qts_variant(
    ui: QApplication, spend: Transaction, groceries: Category
) -> None:
    """Qt flattens a StrEnum through QVariant, so the combo holds `.value`
    and the property converts it back. Without that, every comparison in
    this dialog would be false and it would always be in amount mode."""
    editor = editor_for(spend, groceries)
    assert editor.mode is Mode.AMOUNT
    editor.mode = Mode.PERCENT
    assert editor.mode is Mode.PERCENT


def test_percentages_preview_what_they_come_to(
    ui: QApplication, spend: Transaction, groceries: Category
) -> None:
    editor = editor_for(spend, groceries)
    editor.mode = Mode.PERCENT
    editor.rows[0].percent.setValue(50)
    assert editor.rows[0].preview.amount() == Money.parse("-106.20")
    assert editor.summary.text() == "50% still to place"
    assert not editor.can_save


def test_percentages_that_total_a_hundred_can_be_saved(
    ui: QApplication, spend: Transaction, groceries: Category, transport: Category
) -> None:
    editor = editor_for(spend, groceries, transport)
    editor.mode = Mode.PERCENT
    editor.rows[0].set_category_id(groceries.id)
    editor.rows[1].set_category_id(transport.id)
    editor.rows[0].percent.setValue(25)
    editor.rows[1].percent.setValue(WHOLE - 25)
    assert editor.can_save
    splits = editor.save()
    assert sum((s.amount for s in splits), Money.zero()) == spend.amount
    assert [s.category_id for s in splits] == [groceries.id, transport.id]


def test_percentages_below_the_whole_are_no_answer_rather_than_an_error(
    ui: QApplication, spend: Transaction, groceries: Category
) -> None:
    """Half-filled percentages have no parts yet, and asking is not a mistake.

    `percentage_parts` refuses anything that does not total a hundred, so
    without the guard in `parts()` every public read of a half-filled
    editor - `parts`, `balance`, anything a caller might ask - would raise
    instead of saying "nothing yet".
    """
    editor = editor_for(spend, groceries)
    editor.mode = Mode.PERCENT
    editor.rows[0].percent.setValue(50)
    assert editor.parts() == []
    assert editor.balance().remainder == spend.amount


def test_dividing_equally_switches_back_to_amounts(
    ui: QApplication, spend: Transaction, groceries: Category
) -> None:
    """It writes amounts, so it must leave the editor in amount mode.

    Three equal parts cannot be said in whole percentages at all, which is
    what this button is for; leaving the mode on percentages would show
    rows whose numbers nobody typed and whose amounts were not what the
    percentages say.
    """
    editor = editor_for(spend, groceries)
    editor.mode = Mode.PERCENT
    editor.rows[0].percent.setValue(50)
    editor.divide_evenly()
    assert editor.mode is Mode.AMOUNT
    assert editor.balance().is_balanced
    assert [row.typed_amount() for row in editor.rows] == [
        Money.parse("-106.20"),
        Money.parse("-106.20"),
    ]


def test_more_than_the_whole_shows_no_preview_at_all(
    ui: QApplication, spend: Transaction, groceries: Category
) -> None:
    editor = editor_for(spend, groceries)
    editor.mode = Mode.PERCENT
    editor.rows[0].percent.setValue(60)
    editor.rows[1].percent.setValue(60)
    assert editor.summary.text() == TOO_MUCH
    assert editor.rows[0].preview.amount() is None
    assert not editor.can_save


def test_the_remainder_cannot_be_handed_out_in_percentage_mode(
    ui: QApplication, spend: Transaction, groceries: Category
) -> None:
    editor = editor_for(spend, groceries)
    editor.mode = Mode.PERCENT
    editor.rows[0].percent.setValue(25)
    editor.give_remainder_to(0)
    assert editor.rows[0].percent.value() == 25


def test_saving_emits_the_splits_and_closes(
    ui: QApplication, spend: Transaction, groceries: Category, transport: Category
) -> None:
    editor = editor_for(spend, groceries, transport)
    editor.rows[0].set_category_id(groceries.id)
    editor.rows[1].set_category_id(transport.id)
    typed_into(editor.rows[0].amount, "200")
    typed_into(editor.rows[1].amount, "12.40")
    seen: list[tuple[Split, ...]] = []
    editor.saved.connect(seen.append)
    editor.save_button.click()
    assert len(seen) == 1
    assert sum((s.amount for s in seen[0]), Money.zero()) == spend.amount
    assert editor.result() == int(SplitEditor.DialogCode.Accepted)


def test_the_saved_split_satisfies_the_invariant_in_the_database(
    ui: QApplication, repos: Repositories, spend: Transaction, groceries: Category
) -> None:
    """docs/DESIGN.md invariant 3: the splits sum to the transaction."""
    editor = editor_for(spend, groceries)
    typed_into(editor.rows[0].amount, "200")
    typed_into(editor.rows[1].amount, "12.40")
    assert spend.id is not None
    repos.transactions.set_splits(spend.id, editor.save())
    stored = repos.transactions.get(spend.id)
    assert len(stored.splits) == MINIMUM_PARTS
    assert sum((s.amount for s in stored.splits), Money.zero()) == stored.amount


def test_an_existing_split_is_what_the_editor_opens_on(
    ui: QApplication, repos: Repositories, spend: Transaction, groceries: Category
) -> None:
    assert spend.id is not None
    repos.transactions.set_splits(
        spend.id,
        [
            Split(amount=Money.parse("-200"), category_id=groceries.id, note="chemist"),
            Split(amount=Money.parse("-12.40")),
        ],
    )
    editor = editor_for(repos.transactions.get(spend.id), groceries)
    assert [row.typed_amount() for row in editor.rows] == [
        Money.parse("-200"),
        Money.parse("-12.40"),
    ]
    assert editor.rows[0].note.text() == "chemist"
    assert editor.can_save


def test_removing_the_split_is_offered_only_when_there_is_one(
    ui: QApplication, repos: Repositories, spend: Transaction, groceries: Category
) -> None:
    assert spend.id is not None
    fresh = editor_for(spend, groceries)
    assert not shown(fresh.clear_button, fresh)

    repos.transactions.set_splits(
        spend.id,
        [Split(amount=Money.parse("-200")), Split(amount=Money.parse("-12.40"))],
    )
    editor = editor_for(repos.transactions.get(spend.id), groceries)
    taken: list[bool] = []
    editor.cleared.connect(lambda: taken.append(True))
    editor.clear_button.click()
    assert taken == [True]


def test_a_transaction_of_nothing_never_opens_an_editor(
    ui: QApplication, repos: Repositories, account: Account, groceries: Category
) -> None:
    nothing = repos.transactions.add(a_transaction(account, amount="0.00", identity="z"))
    with pytest.raises(SplitError, match=NOTHING_TO_DIVIDE):
        editor_for(nothing, groceries)


def test_enter_saves_a_balanced_split_and_does_nothing_to_an_unbalanced_one(
    ui: QApplication, spend: Transaction, groceries: Category
) -> None:
    editor = editor_for(spend, groceries)
    seen: list[tuple[Split, ...]] = []
    editor.saved.connect(seen.append)

    typed_into(editor.rows[0].amount, "100")
    press_enter(editor)
    assert seen == []

    typed_into(editor.rows[1].amount, "112.40")
    press_enter(editor)
    assert len(seen) == 1


def press_enter(widget: SplitEditor) -> None:
    event = QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(widget, event)


# ---------------------------------------------------------------------------
# The tag picker
# ---------------------------------------------------------------------------


def test_a_tag_typed_with_its_hash_is_the_same_tag() -> None:
    assert normalise("  #trip ") == "trip"
    assert normalise("trip") == "trip"


def test_coverage_is_said_in_words() -> None:
    assert coverage_sentence(0, 5) == "on none of 5"
    assert coverage_sentence(3, 5) == "on 3 of 5"
    assert coverage_sentence(5, 5) == "on all 5"
    assert coverage_sentence(1, 1) == "already on it"
    assert coverage_sentence(0, 1) == ""


def test_an_empty_tag_list_teaches_rather_than_sits_there(ui: QApplication) -> None:
    picker = TagPicker([])
    assert picker.hint.text() == NO_TAGS_YET
    assert picker.visible_names() == []


def test_typing_narrows_the_list(ui: QApplication, repos: Repositories) -> None:
    for name in ("trip", "work", "transport"):
        repos.tags.add(Tag(name=name))
    picker = TagPicker(repos.tags.list_all())
    picker.search.setText("tr")
    assert picker.visible_names() == ["transport", "trip"]


def test_a_word_nobody_has_used_is_offered_as_a_new_tag(ui: QApplication) -> None:
    picker = TagPicker([Tag(id=1, name="trip")])
    picker.search.setText("dentist")
    assert picker.is_new
    assert picker.apply_button.text() == create_label("dentist")
    assert picker.hint.text() == TAG_NOTHING_MATCHES
    assert picker.apply_chosen() == "dentist"


def test_a_tag_that_differs_only_in_case_is_the_one_that_exists(ui: QApplication) -> None:
    picker = TagPicker([Tag(id=1, name="Trip")])
    picker.search.setText("trip")
    assert not picker.is_new
    assert picker.chosen() == "Trip"
    assert picker.hint.text() == already_exists("trip", "Trip")


def test_the_highlighted_row_is_what_gets_applied(ui: QApplication) -> None:
    picker = TagPicker([Tag(id=1, name="trip"), Tag(id=2, name="work")])
    picker.list.setCurrentRow(1)
    seen: list[str] = []
    picker.applied.connect(seen.append)
    assert picker.apply_chosen() == "work"
    assert seen == ["work"]


def test_a_tag_on_nothing_cannot_be_removed(ui: QApplication) -> None:
    picker = TagPicker([Tag(id=1, name="trip")], applied_to={}, selection_size=4)
    picker.list.setCurrentRow(0)
    assert not picker.remove_button.isEnabled()
    assert picker.remove_chosen() is None


def test_a_tag_on_some_of_the_selection_says_how_many(ui: QApplication) -> None:
    picker = TagPicker([Tag(id=1, name="trip")], applied_to={"trip": 3}, selection_size=5)
    picker.list.setCurrentRow(0)
    assert "on 3 of 5" in picker.list.item(0).text()
    assert picker.hint.text() == "on 3 of 5"
    assert picker.remove_button.isEnabled()
    seen: list[str] = []
    picker.removed.connect(seen.append)
    assert picker.remove_chosen() == "trip"
    assert seen == ["trip"]


def test_nothing_typed_and_nothing_highlighted_applies_nothing(ui: QApplication) -> None:
    picker = TagPicker([Tag(id=1, name="trip")])
    picker.list.setCurrentRow(-1)
    seen: list[str] = []
    picker.applied.connect(seen.append)
    assert picker.chosen() is None
    assert not picker.apply_button.isEnabled()
    assert picker.apply_chosen() is None
    assert seen == []
    assert picker.result() == int(TagPicker.DialogCode.Rejected)


def test_creating_a_tag_through_the_service_makes_it_and_attaches_it(
    ui: QApplication, repos: Repositories, spend: Transaction
) -> None:
    """The picker returns a word; the service is what writes anything."""
    picker = TagPicker(repos.tags.list_all())
    picker.search.setText("dentist")
    name = picker.apply_chosen()
    assert name is not None
    assert repos.tags.find_by_name("dentist") is None

    service = TransactionService(repos)
    assert spend.id is not None
    result = service.tag([spend.id], name)
    assert result.changed == 1
    assert repos.tags.find_by_name("dentist") is not None
    assert repos.tags.names_for(spend.id) == frozenset({"dentist"})

    service.undo(result.batch_id)
    assert repos.tags.names_for(spend.id) == frozenset()


# ---------------------------------------------------------------------------
# The category picker and the offer
# ---------------------------------------------------------------------------


def test_a_child_category_is_searched_by_its_parents_name(
    ui: QApplication, repos: Repositories, groceries: Category, household: Category
) -> None:
    by_id = {c.id: c for c in repos.categories.list_all() if c.id is not None}
    assert path_of(household, by_id) == "Groceries / Cleaning"

    picker = CategoryPicker(repos.categories.list_all(), selection=[])
    picker.search.setText("grocer")
    assert "Groceries / Cleaning" in picker.visible_paths()


def test_nothing_matching_says_so(
    ui: QApplication, repos: Repositories, groceries: Category
) -> None:
    picker = CategoryPicker(repos.categories.list_all(), selection=[])
    picker.search.setText("zzz")
    assert picker.visible_paths() == []
    assert picker.note.text() == NOTHING_MATCHES


def test_clearing_the_category_is_the_first_thing_offered(
    ui: QApplication, repos: Repositories, groceries: Category
) -> None:
    picker = CategoryPicker(repos.categories.list_all(), selection=[])
    assert picker.visible_paths()[0] == CLEAR_IT
    picker.list.setCurrentRow(0)
    assert picker.category_id() is None
    assert picker.has_choice


def test_an_offer_needs_a_category_before_it_means_anything(
    ui: QApplication, repos: Repositories, groceries: Category
) -> None:
    picker = CategoryPicker(repos.categories.list_all(), selection=[])
    assert picker.offer().refusal == CHOOSE_FIRST
    assert not shown(picker.also, picker)
    assert not picker.apply_button.isEnabled()


def test_an_offer_cannot_be_made_about_several_merchants_at_once(
    ui: QApplication, repos: Repositories, account: Account, pharmacy: Merchant
) -> None:
    other = repos.merchants.add(Merchant(display_name="Taxi", normalized_key="taxi"))
    rows = [
        repos.transactions.add(a_transaction(account, identity="a", merchant_id=pharmacy.id)),
        repos.transactions.add(a_transaction(account, identity="b", merchant_id=other.id)),
    ]
    assert look_around(repos, rows).refusal == MIXED_MERCHANTS


def test_an_unrecognised_merchant_has_nothing_to_match(
    ui: QApplication, repos: Repositories, spend: Transaction
) -> None:
    assert look_around(repos, [spend]).refusal == UNKNOWN_MERCHANT


def test_no_selection_is_not_an_offer(ui: QApplication, repos: Repositories) -> None:
    assert look_around(repos, []).refusal == NOTHING_SELECTED


@pytest.fixture
def pharmacy_rows(
    repos: Repositories, account: Account, pharmacy: Merchant, groceries: Category
) -> list[Transaction]:
    """Five from one merchant: one already categorised, four not."""
    rows = [
        repos.transactions.add(
            a_transaction(
                account,
                identity=f"p{index}",
                merchant_id=pharmacy.id,
                category_id=groceries.id if index == 4 else None,
            )
        )
        for index in range(5)
    ]
    return rows


def test_the_offer_counts_exactly_the_rows_it_would_change(
    ui: QApplication, repos: Repositories, pharmacy_rows: list[Transaction], groceries: Category
) -> None:
    selection = pharmacy_rows[:1]
    offer = offer_in(look_around(repos, selection), selection, groceries.id)
    assert offer.count == 3
    assert set(offer.ids) == {row.id for row in pharmacy_rows[1:4]}
    assert offer.sentence() == "Also apply to the 3 other Super-Pharm transactions?"


def test_one_other_is_asked_about_in_the_singular(
    ui: QApplication, repos: Repositories, account: Account, pharmacy: Merchant, groceries: Category
) -> None:
    rows = [
        repos.transactions.add(a_transaction(account, identity=f"q{i}", merchant_id=pharmacy.id))
        for i in range(2)
    ]
    offer = offer_in(look_around(repos, rows[:1]), rows[:1], groceries.id)
    assert offer.sentence() == "Also apply to the other Super-Pharm transaction?"


def test_rows_already_in_the_chosen_category_are_not_offered_again(
    ui: QApplication, repos: Repositories, pharmacy_rows: list[Transaction], groceries: Category
) -> None:
    neighbourhood = look_around(repos, pharmacy_rows[:1])
    assert pharmacy_rows[4].id not in offer_in(neighbourhood, pharmacy_rows[:1], groceries.id).ids


def test_an_offer_with_nobody_left_to_offer_says_so(
    ui: QApplication, repos: Repositories, account: Account, pharmacy: Merchant, groceries: Category
) -> None:
    only = repos.transactions.add(a_transaction(account, identity="s", merchant_id=pharmacy.id))
    assert offer_in(look_around(repos, [only]), [only], groceries.id).refusal == NO_OTHERS


def test_too_many_transactions_withdraws_the_offer_and_says_where_to_go(
    ui: QApplication, repos: Repositories, pharmacy_rows: list[Transaction], groceries: Category
) -> None:
    neighbourhood = look_around(repos, pharmacy_rows[:1], cap=2)
    assert neighbourhood.refusal is not None
    assert "more than 2 transactions" in neighbourhood.refusal
    assert "Filter the table" in neighbourhood.refusal

    picker = CategoryPicker(
        repos.categories.list_all(), selection=pharmacy_rows[:1], repos=repos, cap=2
    )
    picker.set_category_id(groceries.id)
    assert not shown(picker.also, picker)
    assert picker.note.text() == neighbourhood.refusal
    assert picker.ids_to_apply() == (pharmacy_rows[0].id,)


def test_the_offer_is_declined_by_default(
    ui: QApplication, repos: Repositories, pharmacy_rows: list[Transaction], groceries: Category
) -> None:
    """docs/DESIGN.md section 9.4: proposed, never assumed."""
    picker = CategoryPicker(repos.categories.list_all(), selection=pharmacy_rows[:1], repos=repos)
    picker.set_category_id(groceries.id)
    assert shown(picker.also, picker)
    assert not picker.also.isChecked()
    assert picker.ids_to_apply() == (pharmacy_rows[0].id,)


def test_accepting_the_offer_widens_what_will_be_written(
    ui: QApplication, repos: Repositories, pharmacy_rows: list[Transaction], groceries: Category
) -> None:
    picker = CategoryPicker(repos.categories.list_all(), selection=pharmacy_rows[:1], repos=repos)
    picker.set_category_id(groceries.id)
    picker.also.setChecked(True)
    assert len(picker.ids_to_apply()) == 4
    assert picker.apply_button.text() == f"{APPLY} to 4"


def test_changing_the_category_recounts_without_touching_the_database(
    ui: QApplication,
    repos: Repositories,
    pharmacy_rows: list[Transaction],
    groceries: Category,
    transport: Category,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Arrowing down a list of forty categories must not be forty queries."""
    picker = CategoryPicker(repos.categories.list_all(), selection=pharmacy_rows[:1], repos=repos)
    picker.set_category_id(groceries.id)
    assert picker.offer().count == 3

    def boom(*_: object, **__: object) -> None:
        raise AssertionError("the picker went back to the database")

    monkeypatch.setattr(repos.transactions, "page", boom)
    picker.set_category_id(transport.id)
    assert picker.offer().count == 4


def test_applying_the_offer_is_one_batch_and_one_undo(
    ui: QApplication, repos: Repositories, pharmacy_rows: list[Transaction], groceries: Category
) -> None:
    """The plan's "the bulk-apply offer and its undo", read back from the rows."""
    picker = CategoryPicker(repos.categories.list_all(), selection=pharmacy_rows[:1], repos=repos)
    picker.set_category_id(groceries.id)
    picker.also.setChecked(True)
    seen: list[Choice] = []
    picker.chosen.connect(seen.append)
    choice = picker.apply_chosen()
    assert choice is not None
    assert seen == [choice]
    assert choice.others == 3
    assert choice.sentence() == "1 selected and 3 others"

    service = TransactionService(repos)
    result = service.categorise(choice.ids, choice.category_id)
    assert result.changed == 4
    assert all(repos.transactions.get(row_id).category_id == groceries.id for row_id in choice.ids)

    service.undo(result.batch_id)
    after = [repos.transactions.get(row.id).category_id for row in pharmacy_rows if row.id]
    assert after == [None, None, None, None, groceries.id]


def test_the_choice_counts_only_the_selection_when_the_offer_is_declined(
    ui: QApplication, repos: Repositories, pharmacy_rows: list[Transaction], groceries: Category
) -> None:
    picker = CategoryPicker(repos.categories.list_all(), selection=pharmacy_rows[:1], repos=repos)
    picker.set_category_id(groceries.id)
    choice = picker.apply_chosen()
    assert choice is not None
    assert choice.others == 0
    assert choice.sentence() == "1 selected"
    assert choice.ids == (pharmacy_rows[0].id,)


def test_nothing_highlighted_applies_nothing(
    ui: QApplication, repos: Repositories, groceries: Category
) -> None:
    picker = CategoryPicker(repos.categories.list_all(), selection=[])
    picker.list.setCurrentRow(-1)
    assert picker.apply_chosen() is None
