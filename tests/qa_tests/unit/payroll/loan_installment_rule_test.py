"""LOAN INSTALLMENTS: every month takes the installment, the last one takes what is left.

    1,000 over 3 months  ->  333.33, 333.33, 333.34   (total exactly 1,000, in exactly 3 months)

Made-up loans, no database.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from types import SimpleNamespace

import pytest
from service_payroll.utils._utils_loan import utils_loan_amortization as schedule
from service_payroll.utils.utils_loan import LoanCalculator
from service_payroll.utils.utils_payroll.utils_payroll import PayrollUtils

LOANS = [("1000", 3), ("100", 7), ("50000", 12), ("100000", 12), ("10000", 3), ("20000", 6)]


@pytest.mark.parametrize("amount, months", LOANS)
def test_the_loan_schedule_ends_with_the_remainder(amount, months):
    """The schedule written when a loan is paid out."""
    rows = [principal for principal, _ in schedule._principal_only(Decimal(amount), months)]
    assert len(rows) == months
    assert rows[-1] == Decimal(amount) - sum(rows[:-1])


@pytest.mark.xfail(reason="BE-06: the calculator shows rounding as interest on a 0% loan")
@pytest.mark.parametrize("amount, months", LOANS)
def test_the_calculator_ends_with_the_remainder(amount, months):
    amount = Decimal(amount)
    rows = LoanCalculator.generate_amortization_schedule(
        amount, Decimal("0"), months, dt.date(2027, 1, 1), "compound")
    paid = [row["installment_amount"] for row in rows]
    assert LoanCalculator.total_interest_for(amount, Decimal("0"), months, "compound") == 0
    assert paid[-1] == amount - sum(paid[:-1])


def deductions(amount: str, months: int) -> list:
    """What payroll takes, month after month, for a loan with no interest schedule."""
    company = SimpleNamespace(payroll_settings=SimpleNamespace(payroll_frequency="MONTHLY"))
    loan = SimpleNamespace(
        remaining_balance=Decimal(amount), total_installments=months,
        installment_amount=(Decimal(amount) / months).quantize(Decimal("0.01")),
        loan_type=SimpleNamespace(repayment_type="MONTHLY"), employee=SimpleNamespace(employee_company=company))
    taken = []
    while loan.remaining_balance > 0 and len(taken) < months + 3:
        taken.append(PayrollUtils._calculate_monthly_loan_deduction(loan, None))
        loan.remaining_balance -= taken[-1]
    return taken


@pytest.mark.xfail(reason="BE-07: payroll rounds every month and needs an extra month for the leftover")
@pytest.mark.parametrize("amount, months", [loan for loan in LOANS if loan[0] != "50000"])
def test_payroll_finishes_the_loan_on_time(monkeypatch, amount, months):
    monkeypatch.setattr(PayrollUtils, "_scheduled_loan_installment", staticmethod(lambda *_: None))
    taken = deductions(amount, months)
    assert len(taken) == months, f"{len(taken)} months: {[str(x) for x in taken]}"
    assert sum(taken) == Decimal(amount)


def test_payroll_takes_a_smaller_last_month_when_rounding_went_up(monkeypatch):
    monkeypatch.setattr(PayrollUtils, "_scheduled_loan_installment", staticmethod(lambda *_: None))
    taken = deductions("50000", 12)
    assert len(taken) == 12 and taken[-1] == Decimal(4163) and sum(taken) == Decimal(50000)
