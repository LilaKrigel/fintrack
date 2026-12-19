"""Tests for the aggregation engine (work package S34).

The build plan asks for five: totals-match-details as a property test,
purchase versus charge date giving different and correct answers,
splits, transfers excluded, and empty periods.

**The acceptance criterion is checked automatically over every
grouping.** `test_every_report_adds_up` parametrises one awkward ledger
across all six groupings and both date bases - twelve reports - and
asserts `Report.adds_up` on each. A report that only proved itself for
categories would be the usual kind of report.

**Purchase against charge is tested on a month where they disagree.** A
card bought on 20 November and debited on 10 December belongs to
November on one basis and December on the other, and both answers are
asserted - not just that they differ, which a report that lost the row
entirely would also satisfy.

**The tag report is the one that does not add up to the ledger**, and
that is tested as a fact rather than apologised for: a row carrying two
tags is counted once under each, `is_exclusive` is False, and the same
ledger grouped by category has `is_exclusive` True.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from fintrack.core.dates import Period
from fintrack.core.models import (
    Account,
    AccountKind,
    Category,
    CategoryKind,
    Profile,
    Split,
    Transaction,
)
from fintrack.core.money import Money
from fintrack.core.refunds import find_refunds
from fintrack.core.reports import (
    CHARGE,
    NOBODY,
    PURCHASE,
    UNCATEGORISED,
    UNKNOWN_ACCOUNT,
    Basis,
    GroupBy,
    Labels,
    Report,
    ReportError,
    attributions,
    biggest,
    build,
    compare,
    counts,
    date_of,
    only_spending,
    parts_of,
)
from fintrack.services.report_service import (
    ReportService,
    ReportServiceError,
    Request,
)
from fintrack.storage.crypto import KdfParams
from fintrack.storage.db import Database
from fintrack.storage.repositories import Repositories

FAST = KdfParams(time_cost=1, memory_cost=8, parallelism=1)

M = Money.parse

BANK = 1
CARD = 2
THEIR_CARD = 3
ME = 10
THEM = 11

GROCERIES = 1
HOUSEHOLD = 2
CLOTHING = 3

NOVEMBER = Period.of_month(2026, 11)
DECEMBER = Period.of_month(2026, 12)

_COUNTER = {"n": 0}


def an_account(account_id: int, *, profile: int | None = ME, name: str = "") -> Account:
    return Account(
        name=name or f"account {account_id}",
        kind=AccountKind.CHECKING if account_id == BANK else AccountKind.CARD,
        opening_date=date(2026, 1, 1),
        id=account_id,
        profile_id=profile,
    )


def the_labels() -> Labels:
    return Labels.from_accounts(
        [
            an_account(BANK, name="Current"),
            an_account(CARD, name="My card"),
            an_account(THEIR_CARD, profile=THEM, name="Their card"),
        ],
        categories={GROCERIES: "Groceries", HOUSEHOLD: "Household", CLOTHING: "Clothing"},
        merchants={7: "Castro"},
        profiles={ME: "Me", THEM: "Them"},
    )


def a_row(
    amount: str,
    *,
    bought: date = date(2026, 11, 20),
    debited: date | None = None,
    account: int = CARD,
    category: int | None = GROCERIES,
    shop: str = "SHUFERSAL",
    merchant: int | None = None,
    tags: tuple[str, ...] = (),
    splits: tuple[Split, ...] = (),
    transfer: int | None = None,
) -> Transaction:
    _COUNTER["n"] += 1
    return Transaction(
        account_id=account,
        purchase_date=bought,
        charge_date=debited or bought,
        amount=M(amount),
        merchant_raw=shop,
        identity_hash=f"h{_COUNTER['n']}".ljust(16, "0"),
        id=_COUNTER["n"],
        category_id=category,
        merchant_id=merchant,
        tags=frozenset(tags),
        splits=splits,
        transfer_id=transfer,
    )


def a_ledger() -> list[Transaction]:
    """Every awkward case in one month: a split, a transfer, two
    people's cards, a tagged row, an uncategorised row and a card
    purchase whose debit falls in the next month."""
    return [
        a_row("-820", shop="SHUFERSAL", category=GROCERIES),
        a_row(
            "-1400",
            shop="HOME CENTER",
            category=GROCERIES,
            splits=(
                Split(amount=M("-1000"), category_id=GROCERIES),
                Split(amount=M("-400"), category_id=HOUSEHOLD),
            ),
        ),
        a_row("-400", shop="CASTRO", merchant=7, category=CLOTHING, tags=("trip", "work")),
        a_row("-250", shop="PETROL", category=None, account=BANK),
        a_row("-900", shop="ZARA", category=CLOTHING, account=THEIR_CARD),
        a_row("-5000", shop="TO SAVINGS", category=None, account=BANK, transfer=4),
        a_row("18000", shop="EMPLOYER", category=None, account=BANK),
        a_row(
            "-600",
            shop="SUPER-PHARM",
            category=HOUSEHOLD,
            bought=date(2026, 11, 20),
            debited=date(2026, 12, 10),
        ),
    ]


# ---------------------------------------------------------------------------
# The acceptance criterion
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("how", list(GroupBy))
@pytest.mark.parametrize("basis", [PURCHASE, CHARGE])
def test_every_report_adds_up(how: GroupBy, basis: Basis) -> None:
    """Twelve reports over one awkward ledger, each asked to prove
    itself from its own rows."""
    report = build(a_ledger(), how, labels=the_labels(), basis=basis)
    assert report.adds_up()
    assert report.lines


@pytest.mark.parametrize("how", list(GroupBy))
def test_every_line_adds_up_to_its_own_parts(how: GroupBy) -> None:
    report = build(a_ledger(), how, labels=the_labels())
    for line in report.lines:
        assert line.adds_up(), line.label


def test_a_line_that_does_not_add_up_says_so() -> None:
    """The control. Without it, `adds_up` could be `return True`."""
    honest = build(a_ledger(), GroupBy.CATEGORY, labels=the_labels()).lines[0]
    lying = replace(honest, amount=honest.amount + M("1"))
    assert honest.adds_up()
    assert not lying.adds_up()


def test_a_report_whose_lines_do_not_add_up_says_so() -> None:
    """The control for `Report.adds_up`, which would otherwise be
    satisfied by `return True`."""
    honest = build(a_ledger(), GroupBy.CATEGORY, labels=the_labels())
    first, *rest = honest.lines
    lying = replace(honest, lines=(replace(first, amount=first.amount + M("1")), *rest))

    assert honest.adds_up()
    assert not lying.adds_up()


def test_the_total_is_the_ledger_when_every_row_falls_in_one_line() -> None:
    """Groceries, household, clothing, uncategorised and the salary -
    everything but the transfer."""
    report = build(a_ledger(), GroupBy.CATEGORY, labels=the_labels())
    by_hand = M("-820") + M("-1400") + M("-400") + M("-250") + M("-900") + M("18000") + M("-600")
    assert report.total == by_hand
    assert report.is_exclusive


# ---------------------------------------------------------------------------
# Purchase date against charge date
# ---------------------------------------------------------------------------


def a_card_month() -> list[Transaction]:
    """One purchase in November, debited in December."""
    return [
        a_row("-600", bought=date(2026, 11, 20), debited=date(2026, 12, 10)),
        a_row("-250", bought=date(2026, 12, 3), debited=date(2026, 12, 10)),
    ]


def test_november_by_purchase_date() -> None:
    report = build(a_card_month(), GroupBy.CATEGORY, period=NOVEMBER, basis=PURCHASE)
    assert report.total == M("-600")
    assert report.counted == 1


def test_november_by_charge_date_is_empty() -> None:
    report = build(a_card_month(), GroupBy.CATEGORY, period=NOVEMBER, basis=CHARGE)
    assert report.is_empty
    assert report.total == M("0")


def test_december_by_charge_date_holds_both() -> None:
    report = build(a_card_month(), GroupBy.CATEGORY, period=DECEMBER, basis=CHARGE)
    assert report.total == M("-850")
    assert report.counted == 2


def test_december_by_purchase_date_holds_only_the_one_bought_then() -> None:
    report = build(a_card_month(), GroupBy.CATEGORY, period=DECEMBER, basis=PURCHASE)
    assert report.total == M("-250")


def test_the_two_bases_together_account_for_the_whole_row() -> None:
    """The row is in exactly one month on each basis, and they differ.
    A report that lost it would satisfy "they differ" too."""
    rows = a_card_month()
    purchase = [
        build(rows, GroupBy.CATEGORY, period=period, basis=PURCHASE).total
        for period in (NOVEMBER, DECEMBER)
    ]
    charge = [
        build(rows, GroupBy.CATEGORY, period=period, basis=CHARGE).total
        for period in (NOVEMBER, DECEMBER)
    ]
    assert purchase == [M("-600"), M("-250")]
    assert charge == [M("0"), M("-850")]
    assert sum(purchase, Money.zero()) == sum(charge, Money.zero())


def test_grouping_by_period_follows_the_basis() -> None:
    by_purchase = build(a_card_month(), GroupBy.PERIOD, basis=PURCHASE)
    by_charge = build(a_card_month(), GroupBy.PERIOD, basis=CHARGE)

    assert {line.label for line in by_purchase.lines} == {"November 2026", "December 2026"}
    assert {line.label for line in by_charge.lines} == {"December 2026"}


def test_two_days_of_one_month_are_one_period_line() -> None:
    """A period line is the month, not the day it happened on."""
    rows = [
        a_row("-820", bought=date(2026, 11, 3)),
        a_row("-250", bought=date(2026, 11, 9)),
    ]
    report = build(rows, GroupBy.PERIOD)
    assert len(report.lines) == 1
    assert report.lines[0].label == "November 2026"
    assert report.lines[0].amount == M("-1070")


def test_which_date_a_row_is_read_on() -> None:
    row = a_row("-600", bought=date(2026, 11, 20), debited=date(2026, 12, 10))
    assert date_of(row, PURCHASE) == date(2026, 11, 20)
    assert date_of(row, CHARGE) == date(2026, 12, 10)


# ---------------------------------------------------------------------------
# Splits
# ---------------------------------------------------------------------------


def a_split_row() -> Transaction:
    return a_row(
        "-1400",
        category=GROCERIES,
        splits=(
            Split(amount=M("-1000"), category_id=GROCERIES),
            Split(amount=M("-400"), category_id=HOUSEHOLD),
        ),
    )


def test_a_split_lands_in_its_own_categories() -> None:
    report = build([a_split_row()], GroupBy.CATEGORY, labels=the_labels())
    assert report.line(str(GROCERIES)).amount == M("-1000")
    assert report.line(str(HOUSEHOLD)).amount == M("-400")
    assert report.total == M("-1400"), "and the parent is not counted as well"


def test_a_split_row_is_one_row_in_every_line_it_touches() -> None:
    report = build([a_split_row()], GroupBy.CATEGORY, labels=the_labels())
    assert report.line(str(GROCERIES)).count == 1
    assert report.counted == 1


def test_a_row_split_twice_into_one_category_is_still_one_row() -> None:
    """Two parts, one line, one transaction - which is the difference
    between counting rows and counting contributions."""
    row = a_row(
        "-1000",
        splits=(
            Split(amount=M("-600"), category_id=GROCERIES),
            Split(amount=M("-400"), category_id=GROCERIES),
        ),
    )
    line = build([row], GroupBy.CATEGORY, labels=the_labels()).line(str(GROCERIES))

    assert len(line.parts) == 2
    assert line.count == 1
    assert len(line.rows) == 1
    assert line.amount == M("-1000")


def test_a_split_does_not_divide_any_other_grouping() -> None:
    """The split is between categories. By merchant or by account it is
    one purchase for its whole amount."""
    for how in (GroupBy.MERCHANT, GroupBy.ACCOUNT, GroupBy.PERIOD):
        report = build([a_split_row()], how, labels=the_labels())
        assert len(report.lines) == 1
        assert report.lines[0].amount == M("-1400")


def test_a_split_with_no_category_is_still_counted() -> None:
    row = a_row(
        "-900",
        splits=(
            Split(amount=M("-600"), category_id=GROCERIES),
            Split(amount=M("-300"), category_id=None),
        ),
    )
    report = build([row], GroupBy.CATEGORY, labels=the_labels())
    assert report.line("").label == UNCATEGORISED
    assert report.line("").amount == M("-300")


# ---------------------------------------------------------------------------
# Transfers
# ---------------------------------------------------------------------------


def test_a_transfer_is_left_out() -> None:
    rows = [a_row("-820"), a_row("-5000", transfer=4)]
    report = build(rows, GroupBy.CATEGORY, labels=the_labels())
    assert report.total == M("-820")
    assert report.counted == 1
    assert not counts(rows[1])


def test_a_transfer_can_be_asked_for() -> None:
    """A reconciliation screen wants every row the account saw."""
    rows = [a_row("-820"), a_row("-5000", transfer=4)]
    report = build(rows, GroupBy.CATEGORY, labels=the_labels(), include_transfers=True)
    assert report.total == M("-5820")


def test_without_the_exclusion_a_saving_month_looks_like_a_spending_one() -> None:
    """The control."""
    rows = [a_row("-820"), a_row("-5000", transfer=4)]
    with_them = build(rows, GroupBy.CATEGORY, labels=the_labels(), include_transfers=True)
    without = build(rows, GroupBy.CATEGORY, labels=the_labels())
    assert with_them.total != without.total


# ---------------------------------------------------------------------------
# Tags, and reports that do not add up to the ledger
# ---------------------------------------------------------------------------


def test_a_split_report_is_still_exclusive() -> None:
    """A split row is in two lines and its money is divided between
    them, so the total still equals the ledger. Only a row counted at
    its *full* amount twice breaks that."""
    report = build([a_split_row()], GroupBy.CATEGORY, labels=the_labels())
    assert len(report.lines) == 2
    assert report.is_exclusive
    assert report.total == report.ledger == M("-1400")


def test_a_row_with_two_tags_is_counted_under_each() -> None:
    row = a_row("-400", tags=("trip", "work"))
    report = build([row], GroupBy.TAG, labels=the_labels())

    assert report.line("trip").amount == M("-400")
    assert report.line("work").amount == M("-400")
    assert report.total == M("-800"), "which is not the ledger, and is the point"
    assert report.ledger == M("-400")
    assert not report.is_exclusive


def test_the_same_ledger_by_category_does_add_up() -> None:
    row = a_row("-400", tags=("trip", "work"))
    assert build([row], GroupBy.CATEGORY, labels=the_labels()).is_exclusive


def test_rows_with_no_tags_are_bucketed_rather_than_dropped() -> None:
    report = build([a_row("-400")], GroupBy.TAG, labels=the_labels())
    assert report.lines[0].label == "untagged"
    assert report.is_exclusive


def test_a_tag_report_still_adds_up_to_its_own_rows() -> None:
    """Not to the ledger - to itself, which is what `adds_up` claims."""
    assert build(a_ledger(), GroupBy.TAG, labels=the_labels()).adds_up()


# ---------------------------------------------------------------------------
# Refunds
# ---------------------------------------------------------------------------


def a_returned_coat() -> list[Transaction]:
    return [
        a_row("-400", shop="CASTRO", merchant=7, category=CLOTHING, bought=date(2026, 11, 4)),
        a_row("400", shop="CASTRO", merchant=7, category=None, bought=date(2026, 11, 18)),
        a_row("-820", shop="SHUFERSAL", category=GROCERIES, bought=date(2026, 11, 6)),
    ]


def test_a_refund_lands_back_on_the_category_it_was_bought_under() -> None:
    rows = a_returned_coat()
    report = build(rows, GroupBy.CATEGORY, labels=the_labels(), refunds=find_refunds(rows))
    assert report.line(str(CLOTHING)).amount == M("0")
    assert report.line(str(GROCERIES)).amount == M("-820")
    assert report.total == M("-820")


def test_without_netting_the_credit_sits_in_uncategorised() -> None:
    """The control, and what the screen looked like before S26."""
    report = build(a_returned_coat(), GroupBy.CATEGORY, labels=the_labels())
    assert report.line(str(CLOTHING)).amount == M("-400")
    assert report.line("").amount == M("400")


def test_netting_does_not_change_the_ledger_total() -> None:
    rows = a_returned_coat()
    netted = build(rows, GroupBy.CATEGORY, labels=the_labels(), refunds=find_refunds(rows))
    plain = build(rows, GroupBy.CATEGORY, labels=the_labels())
    assert netted.total == plain.total


def test_a_netted_report_still_adds_up() -> None:
    rows = a_returned_coat()
    assert build(rows, GroupBy.CATEGORY, labels=the_labels(), refunds=find_refunds(rows)).adds_up()


def test_the_drill_down_shows_the_credit_as_well_as_the_charge() -> None:
    """A person clicking a netted zero has to be able to see why."""
    rows = a_returned_coat()
    report = build(rows, GroupBy.CATEGORY, labels=the_labels(), refunds=find_refunds(rows))
    line = report.line(str(CLOTHING))
    assert line.count == 2
    assert {row.amount for row in line.rows} == {M("-400"), M("400")}


def test_netting_a_merchant_report_changes_nothing() -> None:
    """The credit was already on the same merchant, so re-attributing
    it is a no-op - which is the check that the rule is general rather
    than a category special case."""
    rows = a_returned_coat()
    netted = build(rows, GroupBy.MERCHANT, labels=the_labels(), refunds=find_refunds(rows))
    plain = build(rows, GroupBy.MERCHANT, labels=the_labels())
    assert [(line.key, line.amount) for line in netted.lines] == [
        (line.key, line.amount) for line in plain.lines
    ]


def test_a_credit_only_partly_explained_keeps_its_remainder() -> None:
    rows = [
        a_row("-200", shop="CASTRO", merchant=7, category=CLOTHING, bought=date(2026, 11, 4)),
        a_row("300", shop="CASTRO", merchant=7, category=None, bought=date(2026, 11, 18)),
    ]
    found = attributions(rows[1], find_refunds(rows))
    assert len(found) == 2
    amounts = [amount for _, amount in found if amount is not None]
    assert sum(amounts, Money.zero()) == M("300"), "200 explained and 100 that is not"
    assert len(amounts) == 2


def test_a_row_with_no_refund_belongs_to_itself() -> None:
    row = a_row("-820")
    assert attributions(row, None) == [(row, None)]
    assert parts_of(row, GroupBy.CATEGORY, labels=the_labels()).__next__().amount == M("-820")


# ---------------------------------------------------------------------------
# Empty periods
# ---------------------------------------------------------------------------


def test_a_period_with_nothing_in_it() -> None:
    report = build(
        a_ledger(), GroupBy.CATEGORY, labels=the_labels(), period=Period.of_month(2020, 1)
    )
    assert report.is_empty
    assert report.total == M("0")
    assert report.counted == 0
    assert report.adds_up()
    assert report.is_exclusive


def test_a_report_over_no_rows_at_all() -> None:
    report = build([], GroupBy.MERCHANT)
    assert report.is_empty
    assert report.lines == ()
    assert report.adds_up()


def test_asking_for_a_line_that_is_not_there() -> None:
    with pytest.raises(ReportError, match="no line"):
        build([], GroupBy.CATEGORY).line("7")


# ---------------------------------------------------------------------------
# The groupings themselves
# ---------------------------------------------------------------------------


def test_grouping_by_merchant_uses_the_resolved_name_when_there_is_one() -> None:
    rows = [
        a_row("-400", shop="CASTRO TLV 441", merchant=7),
        a_row("-300", shop="C A S T R O", merchant=7),
    ]
    report = build(rows, GroupBy.MERCHANT, labels=the_labels())
    assert len(report.lines) == 1
    assert report.lines[0].label == "Castro"
    assert report.lines[0].amount == M("-700")


def test_an_unresolved_merchant_is_grouped_by_its_text() -> None:
    rows = [a_row("-400", shop="SHUFERSAL"), a_row("-300", shop="SHUFERSAL")]
    report = build(rows, GroupBy.MERCHANT)
    assert len(report.lines) == 1
    assert report.lines[0].label == "SHUFERSAL"


def test_grouping_by_account() -> None:
    report = build(a_ledger(), GroupBy.ACCOUNT, labels=the_labels())
    assert report.line(str(THEIR_CARD)).label == "Their card"
    assert report.line(str(THEIR_CARD)).amount == M("-900")


def test_an_account_with_no_name_says_so() -> None:
    report = build([a_row("-400", account=99)], GroupBy.ACCOUNT, labels=the_labels())
    assert report.lines[0].label == UNKNOWN_ACCOUNT


def test_grouping_by_profile() -> None:
    report = build(a_ledger(), GroupBy.PROFILE, labels=the_labels())
    assert report.line(str(THEM)).label == "Them"
    assert report.line(str(THEM)).amount == M("-900")
    assert report.line(str(ME)).amount == M("-820") + M("-1400") + M("-400") + M("-250") + M(
        "18000"
    ) + M("-600")


def test_an_account_with_no_owner_is_unassigned() -> None:
    labels = Labels.from_accounts([an_account(BANK, profile=None)])
    report = build([a_row("-400", account=BANK)], GroupBy.PROFILE, labels=labels)
    assert report.lines[0].label == NOBODY


# ---------------------------------------------------------------------------
# Ordering and presentation
# ---------------------------------------------------------------------------


def test_the_biggest_line_comes_first() -> None:
    report = build(a_ledger(), GroupBy.CATEGORY, labels=the_labels())
    sizes = [abs(line.amount).agorot for line in report.lines]
    assert sizes == sorted(sizes, reverse=True)


def test_two_lines_of_equal_size_are_ordered_by_name() -> None:
    """Or two runs over one ledger would disagree about the order."""
    rows = [
        a_row("-500", category=HOUSEHOLD),
        a_row("-500", category=CLOTHING),
        a_row("-500", category=GROCERIES),
    ]
    report = build(rows, GroupBy.CATEGORY, labels=the_labels())
    assert [line.label for line in report.lines] == ["Clothing", "Groceries", "Household"]


def test_the_top_lines_and_everything_else() -> None:
    report = build(a_ledger(), GroupBy.CATEGORY, labels=the_labels())
    head, rest = biggest(report, limit=2)
    assert len(head) == 2
    assert sum((line.amount for line in head), Money.zero()) + rest == report.total


def test_a_chart_needs_at_least_one_slice() -> None:
    with pytest.raises(ReportError, match="at least one line"):
        biggest(build([], GroupBy.CATEGORY), limit=0)


def test_only_the_lines_where_money_went_out() -> None:
    report = build(a_ledger(), GroupBy.CATEGORY, labels=the_labels())
    assert all(line.amount.is_negative for line in only_spending(report))
    assert len(only_spending(report)) == len(report.lines) - 1


def test_two_months_compared_line_by_line() -> None:
    earlier = build(
        [a_row("-900", category=GROCERIES), a_row("-400", category=CLOTHING)],
        GroupBy.CATEGORY,
        labels=the_labels(),
    )
    later = build([a_row("-500", category=GROCERIES)], GroupBy.CATEGORY, labels=the_labels())
    found = compare(earlier, later)

    by_label = {row[0]: row for row in found}
    assert by_label["Groceries"][3] == M("400")
    assert by_label["Clothing"] == ("Clothing", M("-400"), M("0"), M("400"))


def test_a_line_that_vanished_is_the_interesting_one() -> None:
    """Dropping it is how a comparison flatters you."""
    earlier = build([a_row("-900", category=CLOTHING)], GroupBy.CATEGORY, labels=the_labels())
    later = build([], GroupBy.CATEGORY, labels=the_labels())
    assert [row[0] for row in compare(earlier, later)] == ["Clothing"]


def test_two_reports_grouped_differently_cannot_be_compared() -> None:
    with pytest.raises(ReportError, match="grouped differently"):
        compare(build([], GroupBy.CATEGORY), build([], GroupBy.MERCHANT))


# ---------------------------------------------------------------------------
# Parts
# ---------------------------------------------------------------------------


def test_what_a_row_contributes_where() -> None:
    row = a_row("-400", category=CLOTHING)
    found = list(parts_of(row, GroupBy.CATEGORY, labels=the_labels()))
    assert len(found) == 1
    assert found[0].key == str(CLOTHING)
    assert found[0].label == "Clothing"
    assert found[0].amount == M("-400")


def test_an_overridden_amount_replaces_the_rows_own() -> None:
    """How a refund hands part of a credit to the charge it undoes
    without pretending the charge happened twice."""
    row = a_row("-400", category=CLOTHING)
    found = list(parts_of(row, GroupBy.CATEGORY, labels=the_labels(), amount=M("150")))
    assert found[0].amount == M("150")


def test_an_overridden_amount_is_not_divided_between_the_splits() -> None:
    """Nothing in the data says which part of a split came back."""
    found = list(parts_of(a_split_row(), GroupBy.CATEGORY, labels=the_labels(), amount=M("150")))
    assert len(found) == 1
    assert found[0].amount == M("150")


def test_a_report_knows_what_it_was() -> None:
    report = build(a_ledger(), GroupBy.MERCHANT, labels=the_labels(), basis=CHARGE)
    assert report.group_by is GroupBy.MERCHANT
    assert report.basis == CHARGE
    assert isinstance(report, Report)


# ---------------------------------------------------------------------------
# The service
# ---------------------------------------------------------------------------
#
# Against a real database rather than a stub, because the two things
# the service does that core cannot - asking the right question of the
# filter and reading the answer in pages - are exactly the things a
# stub would be written to agree with.


@pytest.fixture
def repos(tmp_path: Path) -> Iterator[Repositories]:
    db, _ = Database.create(tmp_path / "R.fintrack", "pass", params=FAST)
    yield Repositories(db)
    db.close()


@pytest.fixture
def stocked(repos: Repositories) -> Repositories:
    """One current account, one card, two categories and six rows."""
    me = repos.profiles.add(Profile(name="Me"))
    bank = repos.accounts.add(
        Account(
            name="Current",
            kind=AccountKind.CHECKING,
            opening_date=date(2026, 1, 1),
            profile_id=me.id,
        )
    )
    card = repos.accounts.add(
        Account(
            name="My card",
            kind=AccountKind.CARD,
            opening_date=date(2026, 1, 1),
            profile_id=me.id,
        )
    )
    closed = repos.accounts.add(
        Account(
            name="Old card",
            kind=AccountKind.CARD,
            opening_date=date(2026, 1, 1),
            profile_id=me.id,
            is_closed=True,
        )
    )
    food = repos.categories.add(Category(name="Groceries", kind=CategoryKind.EXPENSE))
    clothes = repos.categories.add(Category(name="Clothing", kind=CategoryKind.EXPENSE))
    wages = repos.categories.add(Category(name="Salary", kind=CategoryKind.INCOME))

    def add(
        amount: str,
        *,
        bought: date,
        debited: date | None = None,
        account: int | None = None,
        category: int | None = None,
        shop: str = "SHUFERSAL",
    ) -> Transaction:
        _COUNTER["n"] += 1
        return repos.transactions.add(
            Transaction(
                account_id=account if account is not None else bank.id or 0,
                purchase_date=bought,
                charge_date=debited or bought,
                amount=M(amount),
                merchant_raw=shop,
                identity_hash=f"db{_COUNTER['n']}".ljust(16, "0"),
                category_id=category,
            )
        )

    add("-820", bought=date(2026, 11, 3), category=food.id)
    add("-250", bought=date(2026, 11, 9), category=food.id)
    add("-400", bought=date(2026, 11, 4), category=clothes.id, shop="CASTRO")
    add("400", bought=date(2026, 11, 18), shop="CASTRO")
    add(
        "-600",
        bought=date(2026, 11, 20),
        debited=date(2026, 12, 10),
        account=card.id,
        category=food.id,
        shop="SUPER-PHARM",
    )
    add("-90", bought=date(2026, 11, 12), account=closed.id, category=food.id)
    add("-300", bought=date(2026, 11, 2), shop="MY EMPLOYER", category=food.id)
    add("18000", bought=date(2026, 11, 28), shop="MY EMPLOYER", category=wages.id)
    return repos


def test_the_service_reports_what_the_core_would(stocked: Repositories) -> None:
    service = ReportService(stocked)
    report = service.report(Request(group_by=GroupBy.CATEGORY, period=NOVEMBER))

    assert report.adds_up()
    assert report.is_exclusive
    assert {line.label for line in report.lines} == {"Groceries", "Clothing", "Salary"}


def test_the_service_nets_a_refund(stocked: Repositories) -> None:
    """The returned coat, through the database this time."""
    service = ReportService(stocked)
    netted = service.report(Request(period=NOVEMBER, net_refunds=True))
    plain = service.report(Request(period=NOVEMBER, net_refunds=False))

    by_label = {line.label: line.amount for line in netted.lines}
    assert by_label["Clothing"] == M("0"), "the coat cost nothing in the end"
    assert by_label["Groceries"] == M("-2060")
    assert netted.total == plain.total, "netting moves money, it does not lose any"

    before = {line.label: line.amount for line in plain.lines}
    assert before["Clothing"] == M("-400"), "and 400 of income before it was matched"
    assert before[UNCATEGORISED] == M("400")


def test_the_service_asks_the_database_to_leave_transfers_out() -> None:
    """Pushed into the filter rather than dropped afterwards, so the
    rows that come back are the rows the report uses and a drill-down
    shows the same list.

    Asserted on the filter rather than on a stocked database because
    `txn.transfer_id` has a foreign key to a `transfer` table that no
    repository writes yet - S07 owns that, and it is recorded as a gap
    rather than worked around with raw SQL here. The exclusion itself
    is proved against the core above."""
    assert Request().to_filter().include_transfers is False
    assert Request(include_transfers=True).to_filter().include_transfers is True


def test_the_filter_carries_the_whole_question() -> None:
    asked = Request(
        group_by=GroupBy.MERCHANT,
        basis=CHARGE,
        period=NOVEMBER,
        account_ids=(1, 2),
        category_ids=(3,),
    )
    built = asked.to_filter()
    assert built.date_basis == CHARGE
    assert built.period == NOVEMBER
    assert built.account_ids == (1, 2)
    assert built.category_ids == (3,)


def test_the_service_answers_both_date_bases(stocked: Repositories) -> None:
    """The card purchase is in November on one basis and December on
    the other, and the difference is exactly that row."""
    service = ReportService(stocked)
    by_purchase, by_charge = service.both_bases(Request(group_by=GroupBy.CATEGORY, period=NOVEMBER))
    assert by_purchase.total != by_charge.total
    assert by_purchase.total - by_charge.total == M("-600")


def test_the_service_names_the_accounts_and_people(stocked: Repositories) -> None:
    service = ReportService(stocked)
    accounts = service.report(Request(group_by=GroupBy.ACCOUNT))
    people = service.report(Request(group_by=GroupBy.PROFILE))
    assert {line.label for line in accounts.lines} == {"Current", "My card", "Old card"}
    assert [line.label for line in people.lines] == ["Me"]


def test_a_closed_account_still_has_a_name(stocked: Repositories) -> None:
    """A card cancelled last year is still where last year's money
    went, and a report that labelled it "Unknown account" would be
    useless for exactly the history somebody is looking at."""
    report = ReportService(stocked).report(Request(group_by=GroupBy.ACCOUNT))
    labels = {line.label for line in report.lines}
    assert "Old card" in labels
    assert UNKNOWN_ACCOUNT not in labels


def test_a_salary_from_a_shop_you_buy_from_is_not_netted(stocked: Repositories) -> None:
    """The service passes the category kinds through, and that is the
    only thing standing between an 18,000 salary and the groceries
    line it would otherwise be subtracted from."""
    report = ReportService(stocked).report(Request(period=NOVEMBER, net_refunds=True))
    by_label = {line.label: line.amount for line in report.lines}

    assert by_label["Salary"] == M("18000")
    assert by_label["Groceries"] == M("-2060")


def test_the_service_reads_a_month(stocked: Repositories) -> None:
    assert ReportService(stocked).month(date(2026, 11, 15)).period == NOVEMBER


def test_the_service_reads_in_pages(stocked: Repositories) -> None:
    """A page of two over six rows: the answer must not depend on it."""
    one_page = ReportService(stocked).report(Request(period=NOVEMBER))
    many = ReportService(stocked, page=2).report(Request(period=NOVEMBER))
    assert [(line.key, line.amount) for line in one_page.lines] == [
        (line.key, line.amount) for line in many.lines
    ]


def test_the_service_refuses_rather_than_truncates(stocked: Repositories) -> None:
    """A report that silently dropped rows would be wrong and look fine."""
    service = ReportService(stocked, page=1, cap=2)
    with pytest.raises(ReportServiceError, match="more than 2"):
        service.report(Request(period=NOVEMBER))


def test_a_page_holds_at_least_one_row(stocked: Repositories) -> None:
    with pytest.raises(ReportServiceError, match="at least one row"):
        ReportService(stocked, page=0)


def test_the_service_over_an_empty_month(stocked: Repositories) -> None:
    report = ReportService(stocked).report(Request(period=Period.of_month(2020, 1)))
    assert report.is_empty
    assert report.adds_up()


def test_the_service_knows_which_categories_are_income(stocked: Repositories) -> None:
    """Passed through to the refund matcher, which is the only thing
    stopping a salary from being read as money coming back."""
    kinds = ReportService(stocked).category_kinds()
    assert set(kinds.values()) == {CategoryKind.EXPENSE, CategoryKind.INCOME}
