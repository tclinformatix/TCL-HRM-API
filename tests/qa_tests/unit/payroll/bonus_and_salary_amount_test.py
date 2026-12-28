"""BON: what a bonus is worth, and which salary it is worked out from (service_payroll/models.py)."""

from __future__ import annotations

from decimal import Decimal

import pytest
from business_company.models import Company
from employee.models import EmployeeBasicInformation
from service_payroll import models as pay

COMPANY = Company(id=1, name="Unit Ltd")


def bonus(kind="PERCENTAGE", percentage=None, default=None, entered=None):
    return pay.BonusRecord(bonus_type=pay.BonusType(calculation_type=kind, percentage=percentage, default_amount=default),
                           bonus_amount=entered)


@pytest.mark.parametrize("percentage, salary, amount", [(10, 30000, 3000), (50, 25001, 12501), ("12.5", 1000, 125),
                                                        (None, 1000, 0)])
def test_percentage_bonus_is_rounded_to_whole_taka(percentage, salary, amount):
    assert bonus(percentage=percentage).calculate_bonus_amount(salary) == amount


@pytest.mark.parametrize("salary", [0, Decimal(0)])
def test_a_percentage_bonus_needs_a_salary(salary):
    with pytest.raises(ValueError, match="salary required"):
        bonus(percentage=10).calculate_bonus_amount(salary)


@pytest.mark.parametrize("kind", ["FIXED", "PERFORMANCE"])
@pytest.mark.parametrize("default, amount", [("500.50", 501), (None, 0), (0, 0)])
def test_fixed_bonus_is_the_types_amount(kind, default, amount):
    assert bonus(kind, default=default).calculate_bonus_amount() == amount


def test_the_amount_typed_by_the_user_is_what_is_paid():
    assert bonus("FIXED", default=500, entered=Decimal("750.50")).get_bonus_amount() == 751
    assert bonus("FIXED", default=500).get_bonus_amount() == 500


def salary(custom_base=None, custom_hourly=None, base=None, hourly=None):
    structure = pay.SalaryStructure(company=COMPANY, structure_name="S", base_salary=base, hourly_rate=hourly)
    person = EmployeeBasicInformation(employee_company=COMPANY)
    return pay.EmployeeSalaryStructure(employee=person, salary_structure=structure, custom_base_salary=custom_base,
                                       custom_hourly_rate=custom_hourly)


@pytest.mark.parametrize("values, amount", [
    ({"custom_base": 30000, "custom_hourly": 100, "base": 20000}, 30000),
    ({"custom_hourly": 100, "base": 20000}, 20800),
    ({"base": 20000, "hourly": 100}, 20000),
    ({"hourly": 100}, 20800),
    ({"custom_base": 0, "base": 20000}, 20000),
    ({}, None)])
def test_which_salary_counts(monkeypatch, values, amount):
    monkeypatch.setattr(pay, "get_working_hours_per_month", lambda _company: 208)
    money = {key: None if value is None else Decimal(value) for key, value in values.items()}
    assert salary(**money).salary_amount == (None if amount is None else Decimal(amount))
