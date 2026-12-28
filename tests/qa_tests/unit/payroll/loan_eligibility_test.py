"""ELIG: who may take a loan, and how much (LoanEligibilityChecker in utils_loan.py)."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from types import SimpleNamespace

import pytest
from employee.models import EmployeeBasicInformation
from service_payroll.models import EmployeeLoan, LoanType
from service_payroll.reports.base import recovery
from service_payroll.utils.utils_loan import LoanEligibilityChecker
from unit_fakes import table


@pytest.fixture
def check(monkeypatch):
    """check(amount, months, ...) -> the names of the checks that failed, and the full answer."""
    def run(amount=12000, months=12, status="Active", service_days=400, maximum=100000, gross=50000, loans=()):
        joined = None if service_days is None else dt.date.today() - dt.timedelta(days=service_days)
        person = SimpleNamespace(pk=1, employee_status=status, employee_joining_date=joined)
        kind = SimpleNamespace(loan_name="House", interest_rate=Decimal(0), max_repayment_period_months=24,
                               get_max_loan_amount_for_employee=lambda _e: maximum)
        monkeypatch.setattr(EmployeeBasicInformation, "objects", table(person))
        monkeypatch.setattr(LoanType, "objects", table(kind))
        monkeypatch.setattr(EmployeeLoan, "objects", table(*loans))
        monkeypatch.setattr(recovery, "monthly_gross_map", lambda _pks: {1: gross})
        answer = LoanEligibilityChecker.check_eligibility("E1", 1, Decimal(amount), months)
        failed = [c["check"] for c in answer["checks"] if not c["passed"]]
        assert answer["eligible"] == (not failed)
        return failed, answer
    return run


def loan(status, installment=1000):
    return SimpleNamespace(status=status, installment_amount=Decimal(installment))


def test_a_good_applicant_passes_every_check(check):
    failed, answer = check()
    assert failed == [] and len(answer["checks"]) == 5 and answer["estimated_installment"] == 1000


@pytest.mark.parametrize("change, failing", [
    ({"status": "Resigned"}, "Employee Status"),
    ({"maximum": 11999}, "Loan Amount"), ({"maximum": None}, "Loan Amount"), ({"maximum": 0}, "Loan Amount"),
    ({"service_days": 179}, "Employment Duration"), ({"service_days": None}, "Employment Duration"),
    ({"gross": None}, "Debt-to-Income Ratio"), ({"gross": 0}, "Debt-to-Income Ratio"),
    ({"gross": 2499}, "Debt-to-Income Ratio")])
def test_one_bad_fact_fails_exactly_its_own_check(check, change, failing):
    assert check(**change)[0] == [failing]


@pytest.mark.parametrize("edge", [{"maximum": 12000}, {"service_days": 180}, {"gross": 2500}])
def test_exactly_on_the_limit_is_allowed(check, edge):
    assert check(**edge)[0] == []


@pytest.mark.parametrize("statuses, failed", [
    (["DISBURSED"] * 2, []), (["PENDING", "APPROVED", "DISBURSED"], ["Concurrent Loans"]),
    (["REJECTED", "COMPLETED", "REJECTED", "COMPLETED"], [])])
def test_three_open_loans_is_the_most(check, statuses, failed):
    assert check(loans=[loan(s, 0) for s in statuses])[0] == failed


def test_running_instalments_count_and_pending_ones_do_not(check):
    failed, answer = check(gross=10000, loans=[loan("DISBURSED", 3001), loan("PENDING", 9000)])
    assert answer["total_monthly_obligations"] == 4001 and failed == ["Debt-to-Income Ratio"]


def test_the_asked_months_are_priced_not_the_longest_term(check):
    assert check(months=6)[1]["estimated_installment"] == 2000
    assert check(months=None)[1]["estimated_installment"] == 500


@pytest.mark.parametrize("maximum, recommended", [(5000, 5000), (90000, 12000), (None, 12000)])
def test_recommended_amount_never_passes_the_maximum(check, maximum, recommended):
    assert check(maximum=maximum)[1]["recommended_amount"] == recommended
