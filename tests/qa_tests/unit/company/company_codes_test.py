"""CODE: the codes generated for a company's locations and departments (business_company/models.py)."""

from __future__ import annotations

import pytest
from business_company.models import (
    CompanyDepartment,
    CompanyLocation,
    generate_company_department_code,
    generate_company_location_code,
)

LOCATION_LIMIT = CompanyLocation._meta.get_field("location_code").max_length
DEPARTMENT_LIMIT = CompanyDepartment._meta.get_field("department_code").max_length


@pytest.mark.parametrize("company", [1, 999, 9999999])
def test_location_code_fits_its_column(company):
    assert len(generate_company_location_code(company, "Head Office")) <= LOCATION_LIMIT


@pytest.mark.xfail(reason="BUG-02: a company with an 8-digit id cannot save a location named with 3+ letters")
def test_location_code_fits_for_an_8_digit_company_id():
    assert len(generate_company_location_code(10000005, "Head Office")) <= LOCATION_LIMIT


def test_department_code_fits_for_8_digit_ids():
    assert len(generate_company_department_code(10000005, 10000025, "Operations")) <= DEPARTMENT_LIMIT


def test_codes_do_not_repeat():
    assert len({generate_company_location_code(1, "Head Office") for _ in range(200)}) == 200
