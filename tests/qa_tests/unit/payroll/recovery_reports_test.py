"""REP: who is behind on a loan or advance, and what is still to come (reports/base/recovery.py)."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from types import SimpleNamespace

import pytest
from service_payroll.reports.base import recovery

MONTHS = [SimpleNamespace(pk=month, start_date=dt.date(2026, month, 1)) for month in range(1, 13)]
JAN, APRIL = dt.date(2026, 1, 1), dt.date(2026, 4, 1)


@pytest.mark.parametrize("anchor, as_of, count", [(JAN, APRIL, 4), (APRIL, APRIL, 1), (APRIL, JAN, 0), (None, APRIL, 0)])
def test_periods_since_the_first_deduction(anchor, as_of, count):
    assert recovery.elapsed_periods(None, anchor, as_of=as_of, periods=MONTHS) == count


@pytest.mark.parametrize("principal, installment, periods, expected", [
    (10000, 1000, 4, 4000), (3000, 1000, 9, 3000), (3000, 0, 9, 0), (3000, 1000, 0, 0), (3000, 1000, -1, 0)])
def test_expected_recovery_never_passes_the_loan(principal, installment, periods, expected):
    assert recovery.expected_recovered_to_date(principal, installment, periods) == expected


@pytest.mark.parametrize("behind, label", [(0, "Current"), (1, "1 period"), (3, "3 periods"), (4, "4+ periods"),
                                           (40, "4+ periods")])
def test_ageing(behind, label):
    assert recovery.ageing_bucket(behind) == label


def position(recovered=1000, is_open=True, principal=10000, installment=1000, skips=None):
    return recovery.arrears(None, principal=principal, recovered=recovered, installment=installment, anchor=JAN,
                            employee_id="E1", is_open=is_open, periods=MONTHS, as_of=APRIL, skips=skips,
                            record_key=recovery.loan_skip_key(5))


def test_behind_is_counted_in_instalments():
    result = position()
    assert (result["expected"], result["shortfall"], result["periods_behind"], result["in_arrears"]) == (4000, 3000, 3, True)
    assert result["ageing_bucket"] == "3 periods"


@pytest.mark.parametrize("skips, skipped, genuine", [
    ({2: {"E1"}}, 1, 2), ({2: {("loan", 5)}, 3: {"E1"}}, 2, 1), ({2: {"E2"}, 9: {"E1"}}, 0, 3),
    ({1: {"E1"}, 2: {"E1"}, 3: {"E1"}, 4: {"E1"}}, 3, 0)])
def test_months_the_company_skipped_are_not_the_borrowers_fault(skips, skipped, genuine):
    result = position(skips=skips)
    assert (result["skip_periods"], result["genuine_periods"], result["in_arrears"]) == (skipped, genuine, genuine > 0)


@pytest.mark.parametrize("case", [{"is_open": False}, {"recovered": 10000}, {"recovered": 4000}, {"recovered": 9000}])
def test_settled_or_ahead_is_never_in_arrears(case):
    result = position(**case)
    assert (result["shortfall"], result["in_arrears"], result["ageing_bucket"]) == (0, False, "Current")


def test_the_schedule_adds_up_to_exactly_what_is_owed():
    records = [SimpleNamespace(remaining_balance=2500, installment_amount=1000),
               SimpleNamespace(remaining_balance=300, installment_amount=1000),
               SimpleNamespace(remaining_balance=0, installment_amount=1000),
               SimpleNamespace(remaining_balance=500, installment_amount=0)]
    schedule = recovery.loan_forward_schedule(records, MONTHS[:4])
    assert [slot["total"] for slot in schedule] == [1300, 1000, 500, 0]
    assert [row["installment_no"] for slot in schedule for row in slot["rows"]] == [1, 1, 2, 3]
    assert recovery.advance_forward_schedule(records, []) == []


@pytest.mark.parametrize("installment, outstanding, over_installment, over_exposure", [
    (3300, 30000, False, False), (3301, 30000, True, False), (1000, "30000.01", False, True)])
def test_affordability_flags(installment, outstanding, over_installment, over_exposure):
    result = recovery.affordability(installment, outstanding, 10000)
    assert (result["over_installment"], result["over_exposure"]) == (over_installment, over_exposure)
    assert result["installment_pct"] == Decimal(installment) / 100


@pytest.mark.parametrize("gross", [None, 0])
def test_an_unknown_salary_gives_no_ratio_rather_than_zero(gross):
    result = recovery.affordability(1000, 1000, gross)
    assert result["installment_pct"] is None and result["monthly_gross"] is None


@pytest.mark.parametrize("status, late, verdict", [
    ("COMPLETED", True, "Cleared"), ("REJECTED", False, "Rejected"), ("DISBURSED", True, "In Arrears"),
    ("DISBURSED", False, "Running"), ("PENDING", False, "Pending")])
def test_one_word_history(status, late, verdict):
    loan = SimpleNamespace(status=status, get_status_display=lambda: status.title())
    assert recovery.loan_conduct(loan, {"in_arrears": late}) == verdict
