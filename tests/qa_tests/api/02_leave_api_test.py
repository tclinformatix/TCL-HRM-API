"""
Live Backend API Contract Suite — Leave Management
Django App: `service_leave_management` (`/api/service_leave_management/`).
"""

from __future__ import annotations

import pytest

from api.helpers import (
    api_case,
    assert_collection_response,
    assert_empty_create_rejected,
    assert_invalid_id_not_500,
    assert_json_ok,
    assert_unauthenticated_blocked,
    company_id_of,
)

BASE = "/api/service_leave_management"

RESOURCES = [
    ("leave-policies", f"{BASE}/leave-policies"),
    ("leave-signatory-layers", f"{BASE}/leave-signatory-layers"),
    ("employee-leave-balances", f"{BASE}/employee-leave-balances"),
    ("leave-management", f"{BASE}/leave-management"),
    ("employee-leave-request", f"{BASE}/employee-leave-request"),
    ("leave-encashment-management", f"{BASE}/leave-encashment-management"),
    ("leave-encashment-requests", f"{BASE}/leave-encashment-requests"),
]


@pytest.mark.api
@pytest.mark.security
@api_case(
    "API-LEV-B-001",
    "Leave Management endpoints reject unauthenticated requests with 401/403",
    "Leave Management",
    "Auth Guard",
    f"GET {BASE}/*/fetch/",
    "HTTP 401 or 403 when Authorization header is absent.",
    severity="Critical",
)
@pytest.mark.parametrize("name,prefix", RESOURCES, ids=[r[0] for r in RESOURCES])
def test_leave_unauthenticated_blocked(anon_api, name, prefix):
    assert_unauthenticated_blocked(anon_api, f"{prefix}/fetch/")


@pytest.mark.api
@pytest.mark.smoke
@api_case(
    "API-LEV-B-002",
    "Leave Management utils & report catalogue endpoints return HTTP 200 JSON",
    "Leave Management",
    "Utils & Reports",
    f"GET {BASE}/*/utils/",
    "HTTP 200 JSON payload across all 7 leave resources and leave reports catalogue.",
)
@pytest.mark.parametrize(
    "name,path",
    [(r[0], f"{r[1]}/utils/") for r in RESOURCES]
    + [
        ("signatory-fetch-companies", f"{BASE}/leave-signatory-layers/fetch-companies/"),
        ("reports-catalogue-list", f"{BASE}/reports/catalogue/list/"),
        ("reports-catalogue-utils", f"{BASE}/reports/catalogue/utils/"),
    ],
    ids=[r[0] for r in RESOURCES] + ["signatory-fetch-companies", "reports-catalogue-list", "reports-catalogue-utils"],
)
def test_leave_utils_and_catalogue(hr_api, name, path):
    cid = company_id_of(hr_api)
    params = {"company": cid, "company_id": cid} if cid else None
    assert_json_ok(hr_api, path, params=params)


@pytest.mark.api
@api_case(
    "API-LEV-B-003",
    "Leave Management fetch list endpoints return valid paginated collections",
    "Leave Management",
    "List Contracts",
    f"GET {BASE}/*/fetch/",
    "HTTP 200 valid collection JSON (or 400 if filter required), never 500.",
)
@pytest.mark.parametrize("name,prefix", RESOURCES, ids=[r[0] for r in RESOURCES])
def test_leave_fetch_contracts(hr_api, name, prefix):
    cid = company_id_of(hr_api)
    params = {"page": 1, "page_size": 10}
    if cid:
        params["company"] = cid
        params["company_id"] = cid
    assert_collection_response(hr_api, f"{prefix}/fetch/", params=params, allow_400_missing_filter=True)


@pytest.mark.api
@api_case(
    "API-LEV-B-004",
    "Leave Management create endpoints reject empty payloads with HTTP 400",
    "Leave Management",
    "Validation Guards",
    f"POST {BASE}/*/create/",
    "HTTP 400/422 validation rejection with zero server 5xx errors.",
)
@pytest.mark.parametrize("name,prefix", RESOURCES, ids=[r[0] for r in RESOURCES])
def test_leave_empty_create_rejected(hr_api, name, prefix):
    assert_empty_create_rejected(hr_api, f"{prefix}/create/")


@pytest.mark.api
@api_case(
    "API-LEV-B-005",
    "Leave Management invalid record IDs return HTTP 404 cleanly (never 500)",
    "Leave Management",
    "404 Resilience",
    f"GET {BASE}/leave-policies/999999999/detail/",
    "HTTP 404/400 on non-existent leave policy and leave balance IDs.",
)
def test_leave_invalid_id_returns_404(hr_api):
    assert_invalid_id_not_500(hr_api, f"{BASE}/leave-policies/999999999/detail/")
    assert_invalid_id_not_500(hr_api, f"{BASE}/employee-leave-balances/999999999/detail/")
