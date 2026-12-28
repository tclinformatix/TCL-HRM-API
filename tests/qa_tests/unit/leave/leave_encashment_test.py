"""ENC: how many leave days can be turned into money (utils_encashment_calculations.py)."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from types import SimpleNamespace

import pytest
from service_leave_management import models as leave_models
from service_leave_management.utils.utils_encashment import utils_encashment_calculations as enc
from service_payroll import models as pay_models
from unit_fakes import table

TODAY = dt.date(2026, 6, 15)


def employee(joined=dt.date(2020, 1, 1), status="Active"):
    return SimpleNamespace(employee_joining_date=joined, employee_status=status, employee_company=None)


def policy(percentage=50, per_year=2, months=12):
    return SimpleNamespace(pk=1, leave_type="Earned", encashment_policy=Decimal(percentage),
                           encashment_requests_per_year=per_year, employee_eligibilty=months)


@pytest.fixture
def world(monkeypatch):
    """The rows the rule reads: change a value, then ask."""
    now = SimpleNamespace(policy=policy(), balance=20, pending=0, requests=[], rate=Decimal(1000))
    monkeypatch.setattr(enc, "timezone", SimpleNamespace(
        localdate=lambda: TODAY, now=lambda: dt.datetime(2026, 6, 15)))
    monkeypatch.setattr(enc, "get_earned_leave_policy", lambda _e: now.policy)
    monkeypatch.setattr(enc, "get_earned_leave_balance", lambda *_a, **_k: None if now.balance is None else
                        SimpleNamespace(get_available_balance=lambda: now.balance))
    monkeypatch.setattr(leave_models.LeaveRequest, "get_pending_days", lambda *_a: now.pending)
    monkeypatch.setattr(leave_models.EncashmentRequest, "objects",
                        SimpleNamespace(filter=lambda **_: table(*now.requests).all()))
    monkeypatch.setattr(enc, "salary_per_day_for", lambda _e: now.rate)
    return now


def request(status, pk=1):
    return SimpleNamespace(pk=pk, status=status)


def test_half_of_the_balance_can_be_encashed(world):
    result = enc.encashment_breakdown(employee())
    assert (result["can_encash"], result["max_encashable_days"]) == (True, 10)
    assert result["estimated_max_amount"] == Decimal(10000)


@pytest.mark.parametrize("balance, pending, percentage, usable, days", [
    (20, 6, 50, 14, 7), (15, 0, 50, 15, 7), (5, 9, 50, 0, 0), (3, 0, 33, 3, 0), (10, 0, 100, 10, 10), (None, 0, 50, 0, 0)])
def test_pending_leave_is_reserved_and_days_round_down(world, balance, pending, percentage, usable, days):
    world.balance, world.pending, world.policy = balance, pending, policy(percentage)
    result = enc.encashment_breakdown(employee())
    assert (result["usable_balance"], result["max_encashable_days"]) == (usable, days)
    assert result["can_encash"] == (days >= 1)


@pytest.mark.parametrize("statuses, used, allowed", [
    ([], 0, True), (["Approved"], 1, True), (["Approved", "Approved"], 2, False),
    (["Rejected", "Rejected", "Rejected"], 0, True), (["Pending"], 1, False), (["Draft"], 0, False)])
def test_yearly_limit_and_one_open_request(world, statuses, used, allowed):
    world.requests = [request(status, pk) for pk, status in enumerate(statuses, 1)]
    result = enc.encashment_breakdown(employee())
    assert (result["requests_used_this_year"], result["can_encash"]) == (used, allowed)
    assert result["requests_remaining"] == 2 - used


def test_editing_a_request_is_not_blocked_by_itself(world):
    world.requests = [request("Pending", pk=7)]
    assert enc.encashment_breakdown(employee(), exclude_pk=7)["can_encash"]


def test_an_open_request_is_named(world):
    world.requests = [request("Pending", pk=7)]
    assert enc.encashment_breakdown(employee())["open_request_id"] == 7


@pytest.mark.parametrize("change, reason", [
    ({"status": "Resigned"}, "only available to active"), ({"joined": None}, "joining date is not set"),
    ({"joined": dt.date(2025, 7, 1)}, "after 12 months of service; 11 months")])
def test_who_cannot_encash(world, change, reason):
    result = enc.encashment_breakdown(employee(**change))
    assert not result["can_encash"] and reason in result["reasons"][0]


def test_service_of_exactly_the_waiting_period_is_enough(world):
    assert enc.encashment_breakdown(employee(joined=dt.date(2025, 6, 15)))["can_encash"]


@pytest.mark.xfail(reason="BUG-05: the day of the month is ignored, so 11 months and 1 day counts as 12 months")
def test_only_completed_months_count(world):
    assert enc.months_since_joining(employee(joined=dt.date(2025, 6, 30)), dt.date(2026, 6, 1)) == 11


def test_no_policy_means_no_encashment(world):
    world.policy = None
    result = enc.encashment_breakdown(employee())
    assert (result["can_encash"], result["max_encashable_days"], result["usable_balance"]) == (False, 0, 20)


def test_policy_of_zero_percent_says_so(world):
    world.policy = policy(percentage=0)
    assert "percentage is 0%" in enc.encashment_breakdown(employee())["reasons"][0]


def test_the_smallest_useful_balance_is_told(world):
    world.balance, world.policy = 2, policy(percentage=30)
    assert "at least 4 days are required" in enc.encashment_breakdown(employee())["reasons"][0]


@pytest.mark.parametrize("days, answer", [
    (1, None), (10, None), (0, "at least 1"), (11, "Maximum eligible: 10"), (20, "Maximum eligible: 10"),
    (21, "Usable balance: 20")])
def test_requested_days(world, days, answer):
    errors = enc.validate_requested_days(employee(), days)
    assert errors == [] if answer is None else answer in errors[0]


@pytest.mark.parametrize("fixed_30, today, salary, expected", [
    (True, TODAY, 30000, 1000), (True, dt.date(2026, 2, 5), 30000, 1000), (False, dt.date(2026, 2, 5), 28000, 1000),
    (False, dt.date(2026, 7, 5), 31000, 1000), (True, TODAY, 20015, 667), (True, TODAY, 45, 2)])
def test_price_of_a_day(monkeypatch, fixed_30, today, salary, expected):
    monkeypatch.setattr(enc, "timezone", SimpleNamespace(localdate=lambda: today))
    monkeypatch.setattr(pay_models.EmployeeSalaryStructure, "objects", table(SimpleNamespace(salary_amount=salary)))
    monkeypatch.setattr(pay_models.PayrollSettings, "objects", table(SimpleNamespace(use_fixed_30_days=fixed_30)))
    assert enc.salary_per_day_for(employee()) == expected


@pytest.mark.parametrize("structures, settings", [
    ([], [SimpleNamespace(use_fixed_30_days=True)]), ([SimpleNamespace(salary_amount=1)], []),
    ([SimpleNamespace(salary_amount=None)], [SimpleNamespace(use_fixed_30_days=True)])])
def test_a_day_without_salary_or_settings_has_no_price(monkeypatch, structures, settings):
    monkeypatch.setattr(pay_models.EmployeeSalaryStructure, "objects", table(*structures))
    monkeypatch.setattr(pay_models.PayrollSettings, "objects", table(*settings))
    assert enc.salary_per_day_for(employee()) is None
