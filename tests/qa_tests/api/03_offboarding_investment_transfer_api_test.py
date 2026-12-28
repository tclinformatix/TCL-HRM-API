"""
Live Backend API Contract Suite — Offboarding, Investment & Working Location Transfers
Django App: `employee` (`/api/employee/employee/...` sub-domains not covered by `modules/employee`).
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

BASE = "/api/employee/employee"

UTILS_AND_FETCH_RESOURCES = [
    ("resignation-policy", f"{BASE}/company-resignation-policy-settings"),
    ("termination-policy", f"{BASE}/company-termination-policy-settings"),
    ("resignation-requests", f"{BASE}/employee-resignation-requests"),
    ("resignation-management", f"{BASE}/employee-resignation-management"),
    ("termination-management", f"{BASE}/employee-termination-management"),
    ("investment-requests", f"{BASE}/employee-investment-requests"),
    ("investment-management", f"{BASE}/employee-investment-management"),
    ("transfer-requests", f"{BASE}/employee-working-location-transfer-requests"),
    ("transfer-management", f"{BASE}/employee-working-location-transfer-management"),
]


@pytest.mark.api
@pytest.mark.security
@api_case(
    "API-OFF-B-001",
    "Offboarding, Investment & Transfer endpoints reject unauthenticated requests",
    "Employee Lifecycle",
    "Offboarding / Investment / Transfers",
    f"GET {BASE}/*/fetch/",
    "HTTP 401/403 on every protected sub-domain without JWT.",
    severity="Critical",
)
@pytest.mark.parametrize("name,prefix", UTILS_AND_FETCH_RESOURCES, ids=[r[0] for r in UTILS_AND_FETCH_RESOURCES])
def test_offboarding_investment_transfer_unauth_blocked(anon_api, name, prefix):
    assert_unauthenticated_blocked(anon_api, f"{prefix}/fetch/")


@pytest.mark.api
@pytest.mark.smoke
@api_case(
    "API-OFF-B-002",
    "Offboarding, Investment & Transfer utils endpoints return HTTP 200 JSON",
    "Employee Lifecycle",
    "Offboarding / Investment / Transfers",
    f"GET {BASE}/*/utils/",
    "HTTP 200 JSON payload with filter/dropdown metadata.",
)
@pytest.mark.parametrize("name,prefix", UTILS_AND_FETCH_RESOURCES, ids=[r[0] for r in UTILS_AND_FETCH_RESOURCES])
def test_offboarding_investment_transfer_utils(hr_api, name, prefix):
    cid = company_id_of(hr_api)
    params = {"company": cid, "company_id": cid} if cid else None
    assert_json_ok(hr_api, f"{prefix}/utils/", params=params, allowed_statuses=(200, 403))


@pytest.mark.api
@api_case(
    "API-OFF-B-003",
    "Offboarding, Investment & Transfer fetch list endpoints return valid collections",
    "Employee Lifecycle",
    "Offboarding / Investment / Transfers",
    f"GET {BASE}/*/fetch/",
    "HTTP 200 valid list or paginated JSON envelope (zero 5xx).",
)
@pytest.mark.parametrize("name,prefix", UTILS_AND_FETCH_RESOURCES, ids=[r[0] for r in UTILS_AND_FETCH_RESOURCES])
def test_offboarding_investment_transfer_fetch(hr_api, name, prefix):
    cid = company_id_of(hr_api)
    params = {"page": 1, "page_size": 10}
    if cid:
        params["company"] = cid
        params["company_id"] = cid
    assert_collection_response(hr_api, f"{prefix}/fetch/", params=params, allow_400_missing_filter=True)


@pytest.mark.api
@api_case(
    "API-OFF-B-004",
    "Offboarding, Investment & Transfer create endpoints reject empty payloads (HTTP 400)",
    "Employee Lifecycle",
    "Offboarding / Investment / Transfers",
    f"POST {BASE}/*/create/",
    "HTTP 400/422 validation error; never creates empty records or crashes with 500.",
)
@pytest.mark.parametrize(
    "name,prefix",
    [
        ("resignation-policy", f"{BASE}/company-resignation-policy-settings"),
        ("termination-policy", f"{BASE}/company-termination-policy-settings"),
        ("resignation-management", f"{BASE}/employee-resignation-management"),
        ("termination-management", f"{BASE}/employee-termination-management"),
        ("investment-management", f"{BASE}/employee-investment-management"),
        ("transfer-management", f"{BASE}/employee-working-location-transfer-management"),
    ],
    ids=[
        "resignation-policy",
        "termination-policy",
        "resignation-management",
        "termination-management",
        "investment-management",
        "transfer-management",
    ],
)
def test_offboarding_investment_transfer_empty_create_rejected(hr_api, name, prefix):
    assert_empty_create_rejected(hr_api, f"{prefix}/create/")
