"""LOAN: instalments, interest and the repayment schedule (service_payroll/utils/utils_loan.py)."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from types import SimpleNamespace

import pytest
from service_payroll.utils.utils_loan import MAX_INSTALLMENTS, LoanCalculator

METHODS = ["simple", "compound"]
CASES = [("100000", "0", 12), ("100000", "12", 12), ("50000", "9.5", 7), ("1000", "0", 3),
         ("999999.99", "18", 60), ("100", "36", 1), ("250000", "8", 240)]
START = dt.date(2026, 1, 31)


def money(value):
    return Decimal(str(value))


def test_flat_interest_is_principal_times_annual_rate_times_years():
    assert LoanCalculator.total_interest_for(money(12000), money(10), 24, "simple") == money("2400.00")
    assert LoanCalculator.calculate_installment_amount(money(12000), money(10), 24, "simple") == money("600.00")


def test_reducing_balance_emi_matches_the_standard_formula():
    assert LoanCalculator.calculate_installment_amount(money(100000), money(12), 12, "compound") == money("8884.88")


@pytest.mark.parametrize("method", METHODS)
@pytest.mark.parametrize("amount, rate, months", CASES)
def test_schedule_repays_exactly_the_loan(method, amount, rate, months):
    rows = LoanCalculator.generate_amortization_schedule(money(amount), money(rate), months, START, method)
    assert len(rows) == months
    assert sum(r["principal_amount"] for r in rows) == money(amount)
    assert rows[-1]["balance_after"] == 0
    assert all(r["principal_amount"] >= 0 and r["interest_amount"] >= 0 for r in rows)


@pytest.mark.parametrize("method", METHODS)
@pytest.mark.parametrize("amount, rate, months", [c for c in CASES if c[1] != "0"])
def test_schedule_interest_matches_the_quoted_interest(method, amount, rate, months):
    rows = LoanCalculator.generate_amortization_schedule(money(amount), money(rate), months, START, method)
    quoted = LoanCalculator.total_interest_for(money(amount), money(rate), months, method)
    assert sum(r["interest_amount"] for r in rows) == quoted


def test_due_dates_are_monthly_and_stay_at_month_end():
    rows = LoanCalculator.generate_amortization_schedule(money(300), money(0), 3, START)
    assert [r["due_date"] for r in rows] == [dt.date(2026, 1, 31), dt.date(2026, 2, 28), dt.date(2026, 3, 31)]


@pytest.mark.parametrize("amount, rate, months", [("1000", "0", 3), ("100", "0", 7)])
@pytest.mark.xfail(reason="BUG-03: an interest-free reducing-balance loan reports interest (-0.01 or +0.03)")
def test_an_interest_free_loan_has_no_interest(amount, rate, months):
    assert LoanCalculator.total_interest_for(money(amount), money(rate), months, "compound") == 0


@pytest.mark.parametrize("amount, rate, months, message", [
    (0, 5, 12, "amount"), (-1, 5, 12, "amount"), (None, 5, 12, "amount"), (1000, -1, 12, "rate"),
    (1000, None, 12, "rate"), (1000, 5, 0, "installments"), (1000, 5, -3, "installments"),
    (1000, 5, MAX_INSTALLMENTS + 1, "exceed")])
def test_invalid_input_is_refused(amount, rate, months, message):
    with pytest.raises(ValueError, match=message):
        LoanCalculator.calculate_installment_amount(
            None if amount is None else money(amount), None if rate is None else money(rate), months)


def test_unknown_method_is_refused():
    with pytest.raises(ValueError, match="calculation_method"):
        LoanCalculator.calculate_installment_amount(money(1000), money(5), 12, "daily")


def loan(balance="10000", rate="12", paid_on=None):
    repayments = SimpleNamespace(order_by=lambda *_: SimpleNamespace(
        first=lambda: paid_on and SimpleNamespace(repayment_date=paid_on)))
    return SimpleNamespace(remaining_balance=money(balance), interest_rate=money(rate),
                           loan_date=dt.date(2026, 1, 1), repayments=repayments)


def test_early_settlement_adds_a_month_of_interest_and_the_penalty():
    quote = LoanCalculator.calculate_early_settlement_amount(loan(), dt.date(2026, 1, 31), money(2))
    assert (quote["accrued_interest"], quote["penalty_amount"]) == (money("100.00"), money("200.00"))
    assert quote["total_settlement_amount"] == money("10300.00")


def test_settling_before_the_last_payment_never_reduces_the_balance():
    quote = LoanCalculator.calculate_early_settlement_amount(loan(paid_on=dt.date(2026, 3, 1)), dt.date(2026, 2, 1))
    assert quote["total_settlement_amount"] == money("10000.00") and quote["days_since_last_payment"] == 0


def test_negative_penalty_is_refused():
    with pytest.raises(ValueError, match="Penalty"):
        LoanCalculator.calculate_early_settlement_amount(loan(), dt.date(2026, 2, 1), money(-1))
