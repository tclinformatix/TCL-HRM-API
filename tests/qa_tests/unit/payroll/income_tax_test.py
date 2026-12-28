"""TAX: slab tax and the bracket structure (service_payroll/utils/utils_tax.py)."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from types import SimpleNamespace

import pytest
from service_payroll.utils import utils_tax
from service_payroll.utils.utils_tax import TaxCalculationService


class Rows(list):
    """Stands in for a queryset: the filters the code asks for are really applied."""

    def filter(self, *_args, **wanted):
        def keep(row):
            for key, value in wanted.items():
                field, _, lookup = key.partition("__")
                if field in ("company", "company_id") or not hasattr(row, field):
                    continue
                actual = getattr(row, field)
                if lookup == "lte" and not actual <= value:
                    return False
                if not lookup and actual != value:
                    return False
            return True
        return Rows(r for r in self if keep(r))

    def order_by(self, field):
        return Rows(sorted(self, key=lambda r: getattr(r, field)))

    def exclude(self, **wanted):
        return Rows(r for r in self if r.id != wanted.get("id"))


def bracket(low, high, rate, pk=1, gender="male", active=True, name=None):
    return SimpleNamespace(id=pk, bracket_name=name or f"{rate}%", gender=gender, is_active=active,
                           min_amount=Decimal(str(low)), max_amount=None if high is None else Decimal(str(high)),
                           tax_rate=Decimal(str(rate)), effective_from=dt.date(2020, 1, 1))


SLABS = [bracket(0, 350000, 0, 1), bracket(350001, 450000, 5, 2), bracket(450001, 750000, 10, 3),
         bracket(750001, None, 15, 4)]


@pytest.fixture
def configured(monkeypatch):
    def use(rows, gender="male"):
        monkeypatch.setattr(utils_tax, "TaxBracket", SimpleNamespace(objects=Rows(rows)))
        person = SimpleNamespace(employee_gender=gender)
        monkeypatch.setattr(utils_tax, "EmployeePersonalInformation",
                            SimpleNamespace(objects=SimpleNamespace(get=lambda **_: person)))
    return use


def tax_on(amount):
    company = SimpleNamespace(id=1, name="Unit Ltd")
    return TaxCalculationService.calculate_progressive_tax(1, amount, company)["total_tax"]


@pytest.mark.parametrize("income, tax", [
    (0, 0), (1, 0), (350000, 0), (350001, 1), (450000, 5000), (450001, 5001), (750000, 35000),
    (750001, 35001), (1000000, 72500)])
def test_slab_boundaries(configured, income, tax):
    configured(SLABS)
    assert tax_on(income) == Decimal(tax)


def test_breakdown_adds_up_to_the_total_and_the_income(configured):
    configured(SLABS)
    result = TaxCalculationService.calculate_progressive_tax(1, 900000, SimpleNamespace(id=1))
    assert sum(r["tax_amount"] for r in result["bracket_breakdown"]) == result["total_tax"]
    assert sum(r["taxable_amount"] for r in result["bracket_breakdown"]) == 900000


def test_no_brackets_is_an_error_not_zero_tax(configured):
    configured([])
    with pytest.raises(ValueError, match="No tax brackets"):
        tax_on(500000)


def test_income_above_the_top_slab_is_an_error_not_untaxed(configured):
    configured([bracket(0, 100, 5)])
    with pytest.raises(ValueError, match="do not cover"):
        tax_on(500)


@pytest.mark.xfail(reason="BUG-04: payroll tax also uses brackets that are switched off")
def test_an_inactive_bracket_is_not_applied(configured):
    configured([bracket(0, None, 50, 9, active=False), *SLABS])
    assert tax_on(450000) == Decimal(5000)


def checked(monkeypatch, rows):
    monkeypatch.setattr(utils_tax, "TaxBracket", SimpleNamespace(objects=Rows(rows)))
    return TaxCalculationService.validate_tax_bracket_structure(1)


def test_clean_structure_is_valid(monkeypatch):
    result = checked(monkeypatch, [bracket(0, "100.00", 0, 1), bracket("100.01", None, 5, 2)])
    assert result == {"is_valid": True, "errors": [], "warnings": []}


def test_overlap_is_an_error(monkeypatch):
    result = checked(monkeypatch, [bracket(0, 100, 0, 1), bracket(100, None, 5, 2)])
    assert not result["is_valid"] and "overlaps" in result["errors"][0]


def test_open_ended_bracket_below_the_top_is_an_error(monkeypatch):
    assert not checked(monkeypatch, [bracket(0, None, 0, 1), bracket(100, None, 5, 2)])["is_valid"]


@pytest.mark.parametrize("rows, warning", [
    ([bracket(50, None, 5)], "start at 0"), ([bracket(0, 100, 5)], "no maximum"),
    ([bracket(0, 100, 0, 1), bracket(200, None, 5, 2)], "Gap"), ([], "No active")])
def test_warnings(monkeypatch, rows, warning):
    result = checked(monkeypatch, rows)
    assert result["is_valid"] and any(warning in w for w in result["warnings"])
