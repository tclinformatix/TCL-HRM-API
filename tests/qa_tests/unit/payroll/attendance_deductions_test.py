"""DED: what attendance costs in pay (service_payroll/utils/utils_payroll/attendance_rules.py)."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from types import SimpleNamespace

import pytest
from attendance.models import AttendanceStatus as Status
from service_payroll.utils.utils_payroll import attendance_rules as rules
from unit_fakes import rule

PERIOD = SimpleNamespace(start_date=dt.date(2026, 6, 1), end_date=dt.date(2026, 6, 30))
RATE = Decimal("1000")


LATE_RULE = rule(pay=100, mode=rules.MODE_THRESHOLD)


def company_rules():
    return {Status.ABSENT: rule(0), Status.HALF_DAY: rule(50), Status.LATE: LATE_RULE,
            rules.STATUS_ON_LEAVE_UNPAID: rule(0)}


def amount(*args):
    computed = rules.deduction_for(*args)
    return None if computed is None else computed[0]


@pytest.mark.parametrize("pay, days, expected", [
    (0, 1, 1000), (0, 3, 3000), (50, 1, 500), (50, 3, 1500), (75, 2, 500)])
def test_per_day_deduction(pay, days, expected):
    assert amount(rule(pay), RATE, days) == Decimal(expected)


@pytest.mark.parametrize("a_rule, days", [(rule(0), 0), (rule(0), -1), (rule(100), 5)])
def test_nothing_is_deducted_for_no_days_or_full_pay(a_rule, days):
    assert amount(a_rule, RATE, days) is None


@pytest.mark.parametrize("late_days, expected", [(1, None), (2, None), (3, 1000), (5, 1000), (6, 2000), (9, 3000)])
def test_every_third_late_day_costs_a_day(late_days, expected):
    assert amount(LATE_RULE, RATE, late_days) == (None if expected is None else Decimal(expected))


def test_amounts_are_whole_taka_rounded_once():
    assert amount(rule(0), Decimal("29000") / 30, 11) == Decimal("10633")


def test_late_is_a_penalty_not_unearned_salary():
    stored = {rules.ATTENDANCE_DEDUCTION_DESCRIPTIONS[Status.ABSENT]: 1000,
              rules.ATTENDANCE_DEDUCTION_DESCRIPTIONS[Status.LATE]: 500, "Typed by HR": "not a number"}
    assert rules.unearned_amount(stored) == Decimal("1000")


@pytest.mark.parametrize("stored", [None, {}])
def test_no_stored_deductions(stored):
    assert rules.unearned_amount(stored) == 0


def test_each_day_is_counted_once():
    counts = rules.counts_for_rules({"days_present": 20, "days_absent": 2, "days_on_leave": 3,
                                     "days_on_leave_unpaid": 1, "status_counts": {Status.HOLIDAY: 2,
                                                                                   Status.EXCHANGED_LEAVE: 1}})
    assert counts[Status.PRESENT] == 17 and counts[Status.ON_LEAVE] == 2
    assert counts[rules.STATUS_ON_LEAVE_UNPAID] == 1


@pytest.mark.parametrize("working", [
    {}, {"days_present": "x", "days_absent": None, "days_late": -4},
    {"days_on_leave": 1, "days_on_leave_unpaid": 9},
    {"days_present": 1, "status_counts": {Status.HOLIDAY: 5}}])
def test_bad_or_partial_input_never_gives_a_negative_count(working):
    counts = rules.counts_for_rules(working)
    assert all(value >= 0 for value in counts.values())
    assert counts[rules.STATUS_ON_LEAVE_UNPAID] <= int(working.get("days_on_leave") or 0)


def test_line_items_are_capped_at_the_salary():
    items = rules.build_attendance_line_items(RATE, {"days_absent": 40}, company_rules(), PERIOD, budget=30000)
    assert sum(i["amount"] for i in items) == Decimal("30000") and "Capped" in items[0]["explanation"]


def test_line_item_type_names_the_status_and_period():
    assert rules.line_item_type(Status.HALF_DAY, PERIOD) == "MONTHLY-ATTENDANCE-HALF-DAY-DEDUCTION-June-2026"
