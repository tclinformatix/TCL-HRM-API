"""
Live Backend API Contract Suite — Salary Architecture & Components
Django App: `service_payroll` (`/api/service_payroll/` — Salary Grades, Structures,
Allowances, Deductions, Bonuses, and Employee Salary Assignments).
"""

from __future__ import annotations

import pytest

from api.helpers import (
    api_case,
    assert_collection_response,
    assert_empty_create_rejected,
    assert_json_ok,
    assert_unauthenticated_blocked,
    company_id_of,
)

BASE = "/api/service_payroll"

SALARY_RESOURCES = [
    ("salary-grades", f"{BASE}/salary-grades"),
    ("salary-structures", f"{BASE}/salary-structures"),
    ("allowance-types", f"{BASE}/allowance-types"),
    ("deduction-types", f"{BASE}/deduction-types"),
    ("bonus-types", f"{BASE}/bonus-types"),
    ("bonus-records", f"{BASE}/bonus-records"),
    ("employee-salary-structures", f"{BASE}/employee-salary-structures"),
    ("employee-allowances", f"{BASE}/employee-allowances"),
    ("employee-deductions", f"{BASE}/employee-deductions"),
]


@pytest.mark.api
@pytest.mark.security
@api_case(
    "API-SAL-B-001",
    "Salary API endpoints reject unauthenticated requests with 401/403",
    "Salary",
    "Auth Guard",
    f"GET {BASE}/*/fetch-all/",
    "HTTP 401 or 403 when Authorization header is absent.",
    severity="Critical",
)
@pytest.mark.parametrize("name,prefix", SALARY_RESOURCES, ids=[r[0] for r in SALARY_RESOURCES])
def test_salary_unauthenticated_blocked(anon_api, name, prefix):
    assert_unauthenticated_blocked(anon_api, f"{prefix}/fetch-all/")


@pytest.mark.api
@pytest.mark.smoke
@api_case(
    "API-SAL-B-002",
    "Salary utils endpoints return HTTP 200 JSON metadata",
    "Salary",
    "Utils Contracts",
    f"GET {BASE}/*/utils/",
    "HTTP 200 JSON payload across all 9 salary resources.",
)
@pytest.mark.parametrize("name,prefix", SALARY_RESOURCES, ids=[r[0] for r in SALARY_RESOURCES])
def test_salary_utils(hr_api, name, prefix):
    cid = company_id_of(hr_api)
    params = {"company": cid, "company_id": cid} if cid else None
    assert_json_ok(hr_api, f"{prefix}/utils/", params=params)


@pytest.mark.api
@api_case(
    "API-SAL-B-003",
    "Salary fetch-all list endpoints return valid paginated JSON collections",
    "Salary",
    "List Contracts",
    f"GET {BASE}/*/fetch-all/",
    "HTTP 200 valid list/paginated JSON with zero server errors.",
)
@pytest.mark.parametrize("name,prefix", SALARY_RESOURCES, ids=[r[0] for r in SALARY_RESOURCES])
def test_salary_fetch_all(hr_api, name, prefix):
    cid = company_id_of(hr_api)
    params = {"page": 1, "page_size": 10}
    if cid:
        params["company"] = cid
        params["company_id"] = cid
    assert_collection_response(hr_api, f"{prefix}/fetch-all/", params=params, allow_400_missing_filter=True)


@pytest.mark.api
@api_case(
    "API-SAL-B-004",
    "Salary create endpoints reject empty payloads with HTTP 400",
    "Salary",
    "Validation Guards",
    f"POST {BASE}/*/create/",
    "HTTP 400/422 validation rejection; never creates invalid salary records.",
)
@pytest.mark.parametrize("name,prefix", SALARY_RESOURCES, ids=[r[0] for r in SALARY_RESOURCES])
def test_salary_empty_create_rejected(hr_api, name, prefix):
    assert_empty_create_rejected(hr_api, f"{prefix}/create/")
