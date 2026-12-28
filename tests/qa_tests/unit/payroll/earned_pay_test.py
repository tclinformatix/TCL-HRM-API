"""PAY: the salary a month's attendance earned (attendance_rules.earned_pay)."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from types import SimpleNamespace

import pytest
from attendance.models import AttendanceStatus as Status
from service_payroll.utils.utils_payroll import attendance_rules as rules
from unit_fakes import rule

PERIOD = SimpleNamespace(start_date=dt.date(2026, 5, 1), end_date=dt.date(2026, 5, 31))
SALARY = Decimal("30000")


RULES = {Status.ABSENT: rule(0), Status.HALF_DAY: rule(50), Status.LATE: rule(100, rules.MODE_THRESHOLD),
         rules.STATUS_ON_LEAVE_UNPAID: rule(0)}


def earn(working, unpaid_days=0, salary=SALARY):
    return rules.earned_pay(salary, salary / 30, working, RULES, PERIOD, unpaid_days=unpaid_days)


@pytest.mark.parametrize("working", [
    {"days_present": 31}, {"days_present": 26, "weekly_holidays": 5}, {"days_present": 20, "days_on_leave": 2}, {}])
def test_nothing_unpaid_pays_exactly_the_salary(working):
    result = earn(working)
    assert result["earned_base"] == SALARY and result["unpaid_items"] == []


@pytest.mark.parametrize("working, expected", [
    ({"days_present": 29, "days_absent": 1}, 29000),
    ({"days_present": 29, "days_half_day": 2}, 29000),
    ({"days_on_leave": 3, "days_on_leave_unpaid": 3}, 27000),
    ({"days_present": 20, "days_absent": 10}, 20000)])
def test_unpaid_days_come_off_the_salary(working, expected):
    assert earn(working)["earned_base"] == Decimal(expected)


def test_days_before_joining_are_not_paid():
    result = earn({"days_present": 16}, unpaid_days=15)
    assert result["earned_base"] == Decimal("15000")
    assert result["unpaid_items"][0]["description"] == rules.UNPAID_DAYS_DESCRIPTION


def test_one_day_worked_in_a_31_day_month_is_still_paid():
    assert earn({"days_present": 1}, unpaid_days=30)["earned_base"] == Decimal("1000")


def test_absent_the_whole_month_earns_nothing():
    assert earn({"days_absent": 31})["earned_base"] == 0


@pytest.mark.parametrize("absent", range(0, 32, 3))
def test_earned_pay_stays_between_zero_and_the_salary(absent):
    result = earn({"days_present": 31 - absent, "days_absent": absent})
    assert 0 <= result["earned_base"] <= SALARY


def test_late_penalty_is_taken_from_earned_pay_not_listed_as_unpaid():
    result = earn({"days_present": 27, "days_late": 3})
    assert result["earned_base"] == SALARY and result["unpaid_items"] == []
    assert [i["amount"] for i in result["penalty_items"]] == [Decimal("1000")]


@pytest.mark.parametrize("a_rule, percentage", [(None, 100), (rule(0), 0), (rule(50), 50)])
def test_pay_percentage(a_rule, percentage):
    assert rules.pay_percentage_for(a_rule) == percentage
