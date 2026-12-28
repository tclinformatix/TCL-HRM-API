"""
Live Backend API Contract Suite — Promotion & Salary Appraisal
Django App: `salary_appraisal` (`/api/salary_appraisal/`).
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

BASE = "/api/salary_appraisal"

RESOURCES = [
    ("appraisal-settings", f"{BASE}/company-salary-appraisal-settings"),
    ("company-salary-appraisal", f"{BASE}/company-salary-appraisal"),
    ("salary-increment-management", f"{BASE}/salary-increment-management"),
    ("hr-salary-appraisal", f"{BASE}/hr-salary-appraisal"),
]

CREATE_RESOURCES = [
    ("appraisal-settings", f"{BASE}/company-salary-appraisal-settings"),
    ("salary-increment-management", f"{BASE}/salary-increment-management"),
    ("hr-salary-appraisal", f"{BASE}/hr-salary-appraisal"),
]


@pytest.mark.api
@pytest.mark.security
@api_case(
    "API-APP-B-001",
    "Salary Appraisal endpoints reject unauthenticated requests with 401/403",
    "Promotion & Appraisal",
    "Auth Guard",
    f"GET {BASE}/*/fetch/",
    "HTTP 401 or 403 when Authorization header is absent.",
    severity="Critical",
)
@pytest.mark.parametrize("name,prefix", RESOURCES, ids=[r[0] for r in RESOURCES])
def test_appraisal_unauthenticated_blocked(anon_api, name, prefix):
    assert_unauthenticated_blocked(anon_api, f"{prefix}/fetch/")


@pytest.mark.api
@pytest.mark.smoke
@api_case(
    "API-APP-B-002",
    "Salary Appraisal utils endpoints return HTTP 200 JSON",
    "Promotion & Appraisal",
    "Utils Contracts",
    f"GET {BASE}/*/utils/",
    "HTTP 200 valid JSON metadata across all appraisal submodules.",
)
@pytest.mark.parametrize("name,prefix", RESOURCES, ids=[r[0] for r in RESOURCES])
def test_appraisal_utils(hr_api, name, prefix):
    cid = company_id_of(hr_api)
    params = {"company": cid, "company_id": cid} if cid else None
    assert_json_ok(hr_api, f"{prefix}/utils/", params=params)


@pytest.mark.api
@api_case(
    "API-APP-B-003",
    "Salary Appraisal fetch endpoints return valid paginated collections",
    "Promotion & Appraisal",
    "List Contracts",
    f"GET {BASE}/*/fetch/",
    "HTTP 200 valid list/paginated JSON envelope.",
)
@pytest.mark.parametrize("name,prefix", RESOURCES, ids=[r[0] for r in RESOURCES])
def test_appraisal_fetch(hr_api, name, prefix):
    cid = company_id_of(hr_api)
    params = {"page": 1, "page_size": 10}
    if cid:
        params["company"] = cid
        params["company_id"] = cid
    assert_collection_response(hr_api, f"{prefix}/fetch/", params=params, allow_400_missing_filter=True)


@pytest.mark.api
@api_case(
    "API-APP-B-004",
    "Salary Appraisal create endpoints reject empty payloads with HTTP 400",
    "Promotion & Appraisal",
    "Validation Guards",
    f"POST {BASE}/*/create/",
    "HTTP 400/422 validation error with zero 5xx crashes.",
)
@pytest.mark.parametrize("name,prefix", CREATE_RESOURCES, ids=[r[0] for r in CREATE_RESOURCES])
def test_appraisal_empty_create_rejected(hr_api, name, prefix):
    assert_empty_create_rejected(hr_api, f"{prefix}/create/")
