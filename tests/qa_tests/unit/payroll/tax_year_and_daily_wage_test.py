"""YEAR: how many months are taxed, and what one day is worth (utils_tax.py, attendance_rules.py)."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from types import SimpleNamespace

import pytest
from service_payroll import models as payroll_models
from service_payroll.utils import utils_tax
from service_payroll.utils.utils_payroll import attendance_rules as rules
from service_payroll.utils.utils_tax import TaxCalculationService

D = dt.date
FISCAL = SimpleNamespace(fiscal_start=D(2025, 7, 1), fiscal_end=D(2026, 6, 30))


def one(row):
    return SimpleNamespace(objects=SimpleNamespace(get=lambda **_: row))


@pytest.fixture
def year(monkeypatch):
    def calculate(joined, left=None, salary="50000"):
        leaving = left and SimpleNamespace(last_working_day=left)
        ordered = SimpleNamespace(order_by=lambda *_: SimpleNamespace(first=lambda: leaving))
        monkeypatch.setattr(utils_tax, "PayrollSettings", one(FISCAL))
        monkeypatch.setattr(utils_tax, "CompanyTermination",
                            SimpleNamespace(objects=SimpleNamespace(filter=lambda **_: ordered)))
        return TaxCalculationService.calculate_fiscal_year_amount(
            1, Decimal(salary), SimpleNamespace(employee_joining_date=joined), SimpleNamespace(start_date=D(2025, 9, 1)))
    return calculate


@pytest.mark.parametrize("joined, left, months", [
    (D(2020, 3, 15), None, 12),          # here the whole year
    (D(2025, 7, 1), None, 12),           # joined on the first day of the year
    (D(2025, 10, 15), None, 9),          # joined mid-year: the joining month counts
    (D(2026, 6, 30), None, 1),           # joined on the last day
    (D(2020, 1, 1), D(2025, 9, 30), 3),  # leaving this year
    (D(2025, 8, 10), D(2025, 10, 5), 3),
    (D(2020, 1, 1), D(2024, 5, 1), 12),  # an old termination does not shorten this year
])
def test_taxable_months(year, joined, left, months):
    result = year(joined, left)
    assert (result["months_in_fiscal_year"], result["fiscal_year_amount"]) == (months, 50000 * months)


@pytest.mark.parametrize("fixed, start, end, divisor", [
    (True, D(2026, 2, 1), D(2026, 2, 28), 30), (False, D(2026, 2, 1), D(2026, 2, 28), 28),
    (False, D(2026, 3, 1), D(2026, 3, 31), 31), (None, D(2026, 4, 1), D(2026, 4, 30), 30)])
def test_daily_wage_divisor(monkeypatch, fixed, start, end, divisor):
    row = None if fixed is None else SimpleNamespace(use_fixed_30_days=fixed)
    found = SimpleNamespace(filter=lambda **_: SimpleNamespace(first=lambda: row))
    monkeypatch.setattr(payroll_models.PayrollSettings, "objects", found)
    rate = rules.daily_rate(SimpleNamespace(employee_company=1), SimpleNamespace(salary_amount=84000),
                            SimpleNamespace(start_date=start, end_date=end))
    assert rate == Decimal(84000) / divisor
