"""Tests for alerts (work package S33).

The build plan asks for one positive and one negative case per kind,
dismissal persistence, and no duplicate alerts for one cause.

**Every kind is tested in a pair, and the pair is the point.** An
alerts system's only failure that matters is crying wolf: a screen with
eleven orange badges is a screen nobody reads, and after a fortnight of
that the real warning arrives somewhere the person has stopped looking.
So each near-miss here is one condition away from a real alert - 79 %
of a budget, a second charge for a different amount, a charge that is
large for the ledger and ordinary for that merchant - and each has to
be silent.

**Dismissal is keyed on the cause.** Alerts are rebuilt from the ledger
every sweep, so the object a person dismissed no longer exists when
they look again; the cause does, and the test for that runs the sweep
twice with a dismissal in between. A second test dismisses one
duplicate charge and checks the other still shows, because a dismissal
per kind rather than per occurrence would silence the next real one.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from fintrack.core.alerts import (
    DUPLICATE_DAYS,
    UNUSUAL_MULTIPLE,
    WARNING_PERCENT,
    Alert,
    AlertError,
    Kind,
    Severity,
    Sweep,
    budget_alerts,
    by_severity,
    deduplicated,
    duplicate_alerts,
    forecast_alerts,
    missing_payment_alerts,
    price_rise_alerts,
    reconciliation_alerts,
    snooze_until,
    sweep,
    unparsed_alerts,
    unusual_alerts,
    usual_amount,
)
from fintrack.core.budget import CapRow, cap_rows
from fintrack.core.dates import Period
from fintrack.core.forecast import Expected as Item
from fintrack.core.forecast import Forecast, build, income, safe_to_spend, scheduled
from fintrack.core.goals import Cadence
from fintrack.core.models import Budget, BudgetPeriod, Transaction
from fintrack.core.money import Money
from fintrack.core.reconcile import Cause, CauseKind, Reconciliation
from fintrack.core.recurring import expected_dates, find_recurring
from fintrack.services.alert_service import (
    AlertService,
    AlertServiceError,
    Dismissal,
    MemoryStore,
)

M = Money.parse

TODAY = date(2026, 3, 20)
MARCH = Period.of_month(2026, 3)
GROCERIES = 1
NAMES = {GROCERIES: "Groceries"}

_COUNTER = {"n": 0}


def a_row(
    amount: str,
    on: date = date(2026, 3, 10),
    *,
    shop: str = "SHUFERSAL",
    category: int | None = GROCERIES,
) -> Transaction:
    _COUNTER["n"] += 1
    return Transaction(
        account_id=1,
        purchase_date=on,
        charge_date=on,
        amount=M(amount),
        merchant_raw=shop,
        identity_hash=f"h{_COUNTER['n']}".ljust(16, "0"),
        id=_COUNTER["n"],
        category_id=category,
    )


def a_cap(amount: str) -> Budget:
    return Budget(
        category_id=GROCERIES,
        period=BudgetPeriod.MONTH,
        period_start=MARCH.start,
        amount=M(amount),
    )


def caps_for(spent: str, *, cap: str = "2000", today: date = TODAY) -> list[CapRow]:
    return cap_rows([a_cap(cap)], [a_row(spent)], MARCH, names=NAMES, today=today)


def an_alert(cause: str = "x", severity: Severity = Severity.WARNING) -> Alert:
    return Alert(
        kind=Kind.BUDGET_WARNING,
        severity=severity,
        cause=cause,
        title="t",
        explanation="e",
    )


# ---------------------------------------------------------------------------
# Budget thresholds
# ---------------------------------------------------------------------------


def test_a_budget_at_eighty_percent_warns() -> None:
    found = budget_alerts(caps_for("-1600"))
    assert len(found) == 1
    assert found[0].kind is Kind.BUDGET_WARNING
    assert found[0].severity is Severity.WARNING
    assert "80%" in found[0].title
    assert found[0].amount == M("400")
    assert found[0].action


def test_a_budget_at_seventy_nine_percent_does_not() -> None:
    """One per cent away, and silent. The whole discipline in one test.

    Looked at on the last day of the month so that the pace rule has
    nothing to say either - at 79 % on the 20th it would rightly point
    out that the month is not over."""
    assert budget_alerts(caps_for("-1580", today=date(2026, 3, 31))) == []
    assert WARNING_PERCENT == 80


def test_a_budget_passed_is_more_than_a_warning() -> None:
    found = budget_alerts(caps_for("-2400"))
    assert len(found) == 1
    assert found[0].kind is Kind.BUDGET_EXCEEDED
    assert found[0].severity is Severity.SERIOUS
    assert found[0].amount == M("400")


def test_a_budget_exactly_met_is_not_passed() -> None:
    found = budget_alerts(caps_for("-2000"))
    assert found[0].kind is Kind.BUDGET_WARNING


def test_a_budget_on_course_to_overrun_says_so_quietly() -> None:
    """Half the month gone and 1,500 of a 2,000 cap spent: on course,
    and not yet a problem, so it is information rather than a warning."""
    found = budget_alerts(caps_for("-1200", cap="2000", today=date(2026, 3, 10)))
    assert len(found) == 1
    assert found[0].kind is Kind.PROJECTED_OVERRUN
    assert found[0].severity is Severity.INFORMATION


def test_a_budget_on_course_to_come_in_under_says_nothing() -> None:
    assert budget_alerts(caps_for("-500", cap="2000", today=date(2026, 3, 20))) == []


def test_a_category_with_no_cap_cannot_be_over_it() -> None:
    assert budget_alerts(cap_rows([a_cap("0")], [a_row("-2400")], MARCH)) == []


def test_two_categories_over_budget_are_two_alerts() -> None:
    """Each cause names its own category, or dismissing one would
    silence the other."""
    other = 2
    caps = [
        a_cap("2000"),
        Budget(
            category_id=other,
            period=BudgetPeriod.MONTH,
            period_start=MARCH.start,
            amount=M("500"),
        ),
    ]
    rows = [a_row("-2400"), a_row("-900", category=other)]
    found = budget_alerts(cap_rows(caps, rows, MARCH, names=NAMES, today=TODAY))

    assert len(found) == 2
    assert len({alert.cause for alert in found}) == 2


def test_only_one_budget_alert_per_category() -> None:
    """Over the cap *and* on course to overrun is one problem."""
    found = budget_alerts(caps_for("-2400", today=date(2026, 3, 10)))
    assert len(found) == 1


# ---------------------------------------------------------------------------
# Duplicate charges
# ---------------------------------------------------------------------------


def test_the_same_charge_twice_in_three_days() -> None:
    rows = [a_row("-250", date(2026, 3, 10)), a_row("-250", date(2026, 3, 12))]
    found = duplicate_alerts(rows)

    assert len(found) == 1
    assert found[0].kind is Kind.DUPLICATE_CHARGE
    assert found[0].amount == M("250")
    assert len(found[0].transaction_ids) == 2


def test_the_same_charge_a_week_apart_is_a_habit() -> None:
    rows = [
        a_row("-250", date(2026, 3, 10)),
        a_row("-250", date(2026, 3, 10) + timedelta(days=DUPLICATE_DAYS + 1)),
    ]
    assert duplicate_alerts(rows) == []


def test_the_same_charge_exactly_at_the_edge_of_the_window() -> None:
    rows = [
        a_row("-250", date(2026, 3, 10)),
        a_row("-250", date(2026, 3, 10) + timedelta(days=DUPLICATE_DAYS)),
    ]
    assert len(duplicate_alerts(rows)) == 1


def test_a_duplicate_has_the_same_cause_whichever_order_it_arrives_in() -> None:
    """Causes are compared across sweeps, and a sweep is not obliged to
    hand the ledger over in date order."""
    earlier = a_row("-250", date(2026, 3, 10))
    later = a_row("-250", date(2026, 3, 12))
    forwards = duplicate_alerts([earlier, later])[0]
    backwards = duplicate_alerts([later, earlier])[0]
    assert forwards.cause == backwards.cause


def test_two_charges_for_different_amounts_are_not_duplicates() -> None:
    rows = [a_row("-250", date(2026, 3, 10)), a_row("-251", date(2026, 3, 11))]
    assert duplicate_alerts(rows) == []


def test_two_shops_charging_the_same_are_not_duplicates() -> None:
    rows = [
        a_row("-250", date(2026, 3, 10), shop="SHUFERSAL"),
        a_row("-250", date(2026, 3, 11), shop="RAMI LEVY"),
    ]
    assert duplicate_alerts(rows) == []


def test_two_credits_are_not_a_duplicate_charge() -> None:
    rows = [a_row("250", date(2026, 3, 10)), a_row("250", date(2026, 3, 11))]
    assert duplicate_alerts(rows) == []


def test_three_identical_charges_are_three_pairs() -> None:
    """Each pair is its own cause, so dismissing one leaves the rest."""
    rows = [a_row("-250", date(2026, 3, 10 + offset)) for offset in range(3)]
    found = duplicate_alerts(rows)
    assert len(found) == 3
    assert len({alert.cause for alert in found}) == 3


# ---------------------------------------------------------------------------
# Price rises
# ---------------------------------------------------------------------------


def a_subscription(*amounts: str, shop: str = "NETFLIX") -> list[Transaction]:
    return [
        a_row(amount, when, shop=shop, category=None)
        for amount, when in zip(
            amounts,
            expected_dates(date(2025, 12, 12), Cadence.MONTHLY, len(amounts)),
            strict=True,
        )
    ]


def test_a_subscription_that_went_up() -> None:
    rows = a_subscription("-29.90", "-29.90", "-34.90", "-34.90")
    found = price_rise_alerts(find_recurring(rows))

    assert len(found) == 1
    assert found[0].kind is Kind.PRICE_RISE
    assert found[0].amount == M("5")
    assert "16% more" in found[0].explanation


def test_a_subscription_that_did_not_is_silent() -> None:
    rows = a_subscription("-29.90", "-29.90", "-29.90", "-29.90")
    assert price_rise_alerts(find_recurring(rows)) == []


def test_a_rise_too_small_to_be_a_rise_at_all() -> None:
    """Three per cent is rounding, and S30 never even calls it a rise:
    two charges within a tenth of each other are one price. That is
    why there is no second threshold here - it could never fire."""
    rows = a_subscription("-100", "-100", "-103", "-103")
    assert find_recurring(rows).series[0].rises == []
    assert price_rise_alerts(find_recurring(rows)) == []


def test_the_smallest_rise_that_can_be_reported_is_over_a_tenth() -> None:
    """The claim the paragraph above rests on, asserted rather than
    argued: 100 to 111 is one price, 100 to 112 is two."""
    quiet = a_subscription("-100", "-100", "-111", "-111")
    loud = a_subscription("-100", "-100", "-112", "-112")

    assert price_rise_alerts(find_recurring(quiet)) == []
    assert price_rise_alerts(find_recurring(loud))[0].amount == M("12")


def test_only_the_latest_rise_is_news() -> None:
    """Three rises over four years is one conversation, not three."""
    rows = a_subscription("-20", "-20", "-30", "-30", "-45", "-45")
    found = price_rise_alerts(find_recurring(rows))
    assert len(found) == 1
    assert found[0].amount == M("15")


# ---------------------------------------------------------------------------
# A payment that did not arrive
# ---------------------------------------------------------------------------


def test_a_subscription_that_has_not_come_out() -> None:
    rows = a_subscription("-49.90", "-49.90", "-49.90")
    found = missing_payment_alerts(find_recurring(rows), today=date(2026, 3, 20))

    assert len(found) == 1
    assert found[0].kind is Kind.MISSING_PAYMENT
    assert found[0].when == date(2026, 3, 12)
    assert found[0].amount == M("49.90")


def test_a_subscription_that_is_not_due_yet_is_silent() -> None:
    rows = a_subscription("-49.90", "-49.90", "-49.90")
    assert missing_payment_alerts(find_recurring(rows), today=date(2026, 2, 20)) == []


def test_a_subscription_cancelled_months_ago_is_silent() -> None:
    """Telling somebody their gym membership is overdue six months
    after they left it is the noise that gets a screen ignored."""
    rows = a_subscription("-49.90", "-49.90", "-49.90")
    assert missing_payment_alerts(find_recurring(rows), today=date(2026, 9, 1)) == []


# ---------------------------------------------------------------------------
# Unusual amounts
# ---------------------------------------------------------------------------


def test_what_a_merchant_usually_costs_is_the_middle_charge() -> None:
    """A median, because one 3,000 purchase drags a mean up far enough
    to hide the next one."""
    assert usual_amount([M("-100"), M("-120"), M("-3000")]) == M("120")
    assert usual_amount([M("-100"), M("-200")]) == M("150")
    assert usual_amount([M("-100")]) == M("100")


def test_a_merchant_with_no_charges_has_no_usual_amount() -> None:
    with pytest.raises(AlertError, match="no usual amount"):
        usual_amount([])


def test_a_charge_far_above_that_merchants_usual_one() -> None:
    rows = [
        a_row("-120", date(2026, 3, 1), shop="NEWSAGENT"),
        a_row("-110", date(2026, 3, 2), shop="NEWSAGENT"),
        a_row("-130", date(2026, 3, 3), shop="NEWSAGENT"),
        a_row("-900", date(2026, 3, 4), shop="NEWSAGENT"),
    ]
    found = unusual_alerts(rows)

    assert len(found) == 1
    assert found[0].kind is Kind.UNUSUAL_AMOUNT
    assert found[0].amount == M("900")
    assert found[0].when == date(2026, 3, 4)


def test_a_charge_large_for_the_ledger_and_ordinary_for_the_shop() -> None:
    """900 at the supermarket is a Friday and 900 at the newsagent is a
    mistake, and a rule that only knew the ledger could not tell them
    apart."""
    rows = [
        a_row("-820", date(2026, 3, 1), shop="SHUFERSAL"),
        a_row("-910", date(2026, 3, 8), shop="SHUFERSAL"),
        a_row("-760", date(2026, 3, 15), shop="SHUFERSAL"),
        a_row("-900", date(2026, 3, 22), shop="SHUFERSAL"),
    ]
    assert unusual_alerts(rows) == []


def test_a_refund_from_a_shop_you_use_is_not_an_unusual_charge() -> None:
    """Money arriving is not a charge, however far above the usual one
    it is."""
    rows = [
        a_row("-120", date(2026, 3, 1), shop="NEWSAGENT"),
        a_row("-120", date(2026, 3, 2), shop="NEWSAGENT"),
        a_row("-120", date(2026, 3, 3), shop="NEWSAGENT"),
        a_row("-120", date(2026, 3, 4), shop="NEWSAGENT"),
        a_row("900", date(2026, 3, 5), shop="NEWSAGENT"),
    ]
    assert unusual_alerts(rows) == []


def test_a_charge_is_judged_against_the_others_and_not_itself() -> None:
    """Two large charges among four. Counting a charge in its own
    history drags the middle up far enough to hide it, which is the
    failure this rule exists to prevent."""
    rows = [
        a_row("-100", date(2026, 3, 1), shop="NEWSAGENT"),
        a_row("-100", date(2026, 3, 2), shop="NEWSAGENT"),
        a_row("-900", date(2026, 3, 3), shop="NEWSAGENT"),
        a_row("-900", date(2026, 3, 4), shop="NEWSAGENT"),
    ]
    found = unusual_alerts(rows)
    assert len(found) == 2
    assert {alert.amount for alert in found} == {M("900")}


def test_a_merchant_without_enough_history_is_left_alone() -> None:
    """Three charges is not a usual amount, and the first big one at a
    new shop is not evidence of anything."""
    rows = [
        a_row("-120", date(2026, 3, 1), shop="NEWSAGENT"),
        a_row("-110", date(2026, 3, 2), shop="NEWSAGENT"),
        a_row("-900", date(2026, 3, 4), shop="NEWSAGENT"),
    ]
    assert unusual_alerts(rows) == []


def test_three_times_a_very_small_usual_amount_is_not_unusual() -> None:
    """Three times usual is three coffees."""
    rows = [
        a_row("-12", date(2026, 3, 1), shop="CAFE"),
        a_row("-14", date(2026, 3, 2), shop="CAFE"),
        a_row("-13", date(2026, 3, 3), shop="CAFE"),
        a_row("-60", date(2026, 3, 4), shop="CAFE"),
    ]
    assert unusual_alerts(rows) == []


def test_just_under_the_multiple_is_silent() -> None:
    rows = [
        a_row("-120", date(2026, 3, 1), shop="NEWSAGENT"),
        a_row("-120", date(2026, 3, 2), shop="NEWSAGENT"),
        a_row("-120", date(2026, 3, 3), shop="NEWSAGENT"),
        a_row("-359", date(2026, 3, 4), shop="NEWSAGENT"),
    ]
    assert unusual_alerts(rows) == []
    assert UNUSUAL_MULTIPLE == 3


# ---------------------------------------------------------------------------
# Reconciliation
# ---------------------------------------------------------------------------


def a_reconciliation(*, gap: str, window: str, causes: tuple[Cause, ...] = ()) -> Reconciliation:
    return Reconciliation(
        account_id=1,
        as_of=date(2026, 3, 31),
        expected=M(gap) + M("1000"),
        computed=M("1000"),
        counted=42,
        since=date(2026, 2, 28),
        window_gap=M(window),
        causes=causes,
    )


def test_a_statement_that_does_not_match() -> None:
    found = reconciliation_alerts([a_reconciliation(gap="-250", window="-250")])
    assert len(found) == 1
    assert found[0].kind is Kind.RECONCILIATION_GAP
    assert found[0].severity is Severity.SERIOUS
    assert found[0].amount == M("-250")


def test_a_statement_that_matches_is_silent() -> None:
    assert reconciliation_alerts([a_reconciliation(gap="0", window="0")]) == []


def test_a_gap_inherited_from_an_earlier_statement_is_silent() -> None:
    """One missing row in March must not be reported every month for
    the rest of the year."""
    assert reconciliation_alerts([a_reconciliation(gap="-250", window="0")]) == []


def test_a_gap_with_a_candidate_cause_says_what_it_might_be() -> None:
    cause = Cause(kind=CauseKind.SUSPECTED_DUPLICATE, explanation="two rows of 250 repeat")
    found = reconciliation_alerts([a_reconciliation(gap="-250", window="-250", causes=(cause,))])
    assert "two rows of 250 repeat" in found[0].explanation


# ---------------------------------------------------------------------------
# Unparsed rows
# ---------------------------------------------------------------------------


def test_rows_that_could_not_be_read() -> None:
    found = unparsed_alerts({"bank-march.csv": 4})
    assert len(found) == 1
    assert found[0].kind is Kind.UNPARSED_ROWS
    assert found[0].severity is Severity.SERIOUS
    assert "4 rows" in found[0].title
    assert "bank-march.csv" in found[0].explanation


def test_an_import_that_read_everything_is_silent() -> None:
    assert unparsed_alerts({"bank-march.csv": 0}) == []
    assert unparsed_alerts({}) == []


def test_one_unread_row_is_not_described_in_the_plural() -> None:
    assert "1 row " in unparsed_alerts({"f.csv": 1})[0].title


# ---------------------------------------------------------------------------
# The forecast
# ---------------------------------------------------------------------------


def a_forecast(opening: str, *, outgoing: str = "-5000") -> Forecast:
    return build(
        opening=M(opening),
        today=TODAY,
        until=date(2026, 3, 31),
        parts=[
            scheduled([Item(date(2026, 3, 25), M(outgoing), "Rent")]),
            income([(date(2026, 3, 28), M("18000"), "Salary")]),
        ],
    )


def test_a_balance_projected_to_go_under() -> None:
    forecast = a_forecast("1000")
    found = forecast_alerts(forecast, safe_to_spend(forecast))
    kinds = {alert.kind for alert in found}

    assert Kind.PROJECTED_NEGATIVE in kinds
    assert any(alert.severity is Severity.CRITICAL for alert in found)


def test_a_balance_that_stays_up_is_silent() -> None:
    forecast = a_forecast("9000")
    assert forecast_alerts(forecast, safe_to_spend(forecast)) == []


def test_committing_more_than_there_is() -> None:
    forecast = a_forecast("4000")
    found = forecast_alerts(forecast, safe_to_spend(forecast))
    assert any("committed" in alert.title for alert in found)


# ---------------------------------------------------------------------------
# Ordering and deduplication
# ---------------------------------------------------------------------------


def test_the_loudest_alert_comes_first() -> None:
    ordered = by_severity(
        [
            an_alert("a", Severity.INFORMATION),
            an_alert("b", Severity.CRITICAL),
            an_alert("c", Severity.WARNING),
        ]
    )
    assert [alert.cause for alert in ordered] == ["b", "c", "a"]


def test_alerts_of_one_severity_are_ordered_by_cause() -> None:
    ordered = by_severity([an_alert("z"), an_alert("a")])
    assert [alert.cause for alert in ordered] == ["a", "z"]


def test_one_cause_gives_one_alert_and_it_is_the_loudest() -> None:
    found = deduplicated(
        [
            an_alert("same", Severity.INFORMATION),
            an_alert("same", Severity.CRITICAL),
            an_alert("other", Severity.WARNING),
        ]
    )
    assert len(found) == 2
    assert found[0].cause == "same"
    assert found[0].severity is Severity.CRITICAL


def test_an_alert_says_what_it_is_in_one_line() -> None:
    alert = Alert(
        kind=Kind.BUDGET_EXCEEDED,
        severity=Severity.SERIOUS,
        cause="c",
        title="Groceries is over budget",
        explanation="400.00 more than planned",
        amount=M("400"),
    )
    assert "Groceries is over budget" in alert.sentence
    assert "400.00" in alert.sentence


# ---------------------------------------------------------------------------
# A whole sweep
# ---------------------------------------------------------------------------


def a_sweep() -> Sweep:
    rows = [
        a_row("-250", date(2026, 3, 10)),
        a_row("-250", date(2026, 3, 11)),
        a_row("-1600", date(2026, 3, 5)),
    ]
    return Sweep(
        caps=cap_rows([a_cap("2000")], rows, MARCH, names=NAMES, today=TODAY),
        transactions=rows,
        reconciliations=[a_reconciliation(gap="-250", window="-250")],
        unparsed={"march.csv": 2},
    )


def test_a_sweep_finds_every_kind_it_was_given() -> None:
    found = sweep(a_sweep(), today=TODAY)
    kinds = {alert.kind for alert in found}
    assert Kind.BUDGET_EXCEEDED in kinds
    assert Kind.DUPLICATE_CHARGE in kinds
    assert Kind.RECONCILIATION_GAP in kinds
    assert Kind.UNPARSED_ROWS in kinds


def test_a_sweep_is_loudest_first() -> None:
    found = sweep(a_sweep(), today=TODAY)
    ranks = [alert.severity.rank for alert in found]
    assert ranks == sorted(ranks, reverse=True)


def test_a_sweep_over_nothing_finds_nothing() -> None:
    assert sweep(Sweep(), today=TODAY) == []


def test_two_sweeps_over_one_ledger_give_the_same_causes() -> None:
    """What makes "do not show me this again" possible at all."""
    source = a_sweep()
    first = [alert.cause for alert in sweep(source, today=TODAY)]
    second = [alert.cause for alert in sweep(source, today=TODAY)]
    assert first == second
    assert first, "and there is something to agree about"


# ---------------------------------------------------------------------------
# Dismissal and snoozing
# ---------------------------------------------------------------------------


def test_a_dismissed_alert_does_not_come_back() -> None:
    service = AlertService()
    first = service.current(a_sweep(), today=TODAY)
    chosen = first.alerts[0]

    service.dismiss(chosen, today=TODAY)
    second = service.current(a_sweep(), today=TODAY)

    assert chosen.cause in {alert.cause for alert in first.alerts}
    assert chosen.cause not in {alert.cause for alert in second.alerts}
    assert chosen.cause in {alert.cause for alert in second.hidden}
    assert second.count == first.count - 1


def test_dismissing_one_duplicate_leaves_the_others() -> None:
    """A dismissal per kind rather than per occurrence would silence
    the next real one."""
    rows = [a_row("-250", date(2026, 3, 10 + offset)) for offset in range(3)]
    alerts = duplicate_alerts(rows)
    service = AlertService()
    service.dismiss(alerts[0], today=TODAY)

    shown = service.filter(alerts, today=TODAY)
    assert shown.count == 2
    assert alerts[0].cause not in {alert.cause for alert in shown.alerts}


def test_a_snoozed_alert_comes_back_on_the_day() -> None:
    service = AlertService()
    alert = an_alert("snoozed")
    service.snooze(alert, today=TODAY, days=7)

    assert service.is_hidden(alert, today=TODAY)
    assert service.is_hidden(alert, today=TODAY + timedelta(days=6))
    assert not service.is_hidden(alert, today=TODAY + timedelta(days=7))


def test_a_dismissal_for_good_never_comes_back() -> None:
    service = AlertService()
    alert = an_alert("gone")
    service.dismiss(alert, today=TODAY)
    assert service.is_hidden(alert, today=TODAY + timedelta(days=3650))


def test_a_dismissal_can_be_undone() -> None:
    service = AlertService()
    alert = an_alert("oops")
    service.dismiss(alert, today=TODAY)
    assert service.restore(alert)
    assert not service.is_hidden(alert, today=TODAY)
    assert not service.restore(alert), "there is nothing left to undo"


def test_dismissing_the_same_thing_twice_is_one_record() -> None:
    """A person clicking twice is not two decisions."""
    service = AlertService()
    alert = an_alert("twice")
    service.dismiss(alert, today=TODAY)
    service.dismiss(alert, today=TODAY + timedelta(days=1))
    assert len(service.dismissals()) == 1


def test_a_snooze_is_a_dismissal_with_a_date_on_it() -> None:
    service = AlertService()
    record = service.snooze(an_alert("s"), today=TODAY, days=3)
    assert record.is_snooze
    assert record.until == TODAY + timedelta(days=3)
    assert not Dismissal("x", TODAY).is_snooze


def test_a_snooze_of_less_than_a_day_is_refused() -> None:
    with pytest.raises(AlertError, match="at least a day"):
        snooze_until(TODAY, days=0)


def test_a_snooze_can_be_pushed_further_out() -> None:
    service = AlertService()
    record = service.snooze(an_alert("s"), today=TODAY, days=3)
    extended = service.extend(record, days=4)
    assert extended.until == TODAY + timedelta(days=7)
    assert extended.on == TODAY, "the day it was first made is kept"


def test_a_dismissal_for_good_has_nothing_to_extend() -> None:
    service = AlertService()
    record = service.dismiss(an_alert("g"), today=TODAY)
    with pytest.raises(AlertServiceError, match="nothing to extend"):
        service.extend(record, days=4)


def test_extending_by_less_than_a_day_is_refused() -> None:
    service = AlertService()
    record = service.snooze(an_alert("s"), today=TODAY)
    with pytest.raises(AlertServiceError, match="at least a day"):
        service.extend(record, days=0)


def test_snoozes_that_have_come_round_can_be_listed() -> None:
    service = AlertService()
    service.snooze(an_alert("a"), today=TODAY, days=3)
    service.dismiss(an_alert("b"), today=TODAY)

    assert service.expired(today=TODAY) == []
    expired = service.expired(today=TODAY + timedelta(days=3))
    assert [item.cause for item in expired] == ["a"]


def test_the_badge_says_the_loudest_thing_on_the_screen() -> None:
    service = AlertService()
    shown = service.filter(
        [an_alert("a", Severity.INFORMATION), an_alert("b", Severity.SERIOUS)], today=TODAY
    )
    assert shown.loudest is Severity.SERIOUS
    assert len(shown.of_severity(Severity.INFORMATION)) == 1
    assert service.filter([], today=TODAY).loudest is None


def test_a_store_can_be_handed_in() -> None:
    store = MemoryStore()
    service = AlertService(store)
    service.dismiss(an_alert("kept"), today=TODAY)
    assert "kept" in store.records
    assert service.store is store


def test_a_cause_can_be_restored_without_the_alert() -> None:
    """The screen has the cause string long after the alert object is
    gone, which is the whole reason dismissal is keyed on it."""
    service = AlertService()
    service.dismiss(an_alert("by-name"), today=TODAY)
    assert service.restore_cause("by-name")
    assert not service.restore_cause("by-name")
