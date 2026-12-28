"""
Live Backend API Contract Suite — Attendance Management
Django App: `attendance` (`/api/service_attendance/`).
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

BASE = "/api/service_attendance"

LIST_ENDPOINTS = [
    ("workshifts", f"{BASE}/workshifts/fetch-all/"),
    ("attendance-settings", f"{BASE}/attendance-settings/get-attendance-settings/"),
    ("attendance-location-settings", f"{BASE}/attendance-location-settings/list/"),
    ("attendance-records", f"{BASE}/attendance-records/list-attendance-records/"),
    ("manual-attendance", f"{BASE}/manual-attendance/list-employees/"),
    ("company-holiday", f"{BASE}/company-holiday/fetch-all/"),
    ("employee-specific-holiday", f"{BASE}/employee-specific-holiday/fetch-employee-specific-holidays/"),
    ("overtime-type", f"{BASE}/overtime-type/fetch-all/"),
    ("overtime-record", f"{BASE}/overtime-record/fetch-all/"),
    ("employee-regularization", f"{BASE}/employee-regularization/fetch-all/"),
    ("my-regularization-request", f"{BASE}/my-regularization-request/fetch-all/"),
]

UTILS_ENDPOINTS = [
    ("workshifts-utils", f"{BASE}/workshifts/utils/"),
    ("attendance-settings-utils", f"{BASE}/attendance-settings/utils/"),
    ("attendance-records-utils", f"{BASE}/attendance-records/utils/"),
    ("manual-attendance-utils", f"{BASE}/manual-attendance/utils/"),
    ("company-holiday-utils", f"{BASE}/company-holiday/utils/"),
    ("overtime-type-utils", f"{BASE}/overtime-type/utils/"),
    ("overtime-record-utils", f"{BASE}/overtime-record/utils/"),
    ("employee-regularization-utils", f"{BASE}/employee-regularization/utils/"),
    ("my-regularization-utils", f"{BASE}/my-regularization-request/utils/"),
    ("reports-catalogue-list", f"{BASE}/reports/catalogue/list/"),
    ("reports-catalogue-utils", f"{BASE}/reports/catalogue/utils/"),
]

CREATE_ENDPOINTS = [
    ("workshifts-create", f"{BASE}/workshifts/create/"),
    ("attendance-settings-create", f"{BASE}/attendance-settings/create/"),
    ("company-holiday-create", f"{BASE}/company-holiday/create/"),
    ("overtime-type-create", f"{BASE}/overtime-type/create/"),
    ("overtime-record-create", f"{BASE}/overtime-record/create/"),
    ("manual-attendance-create", f"{BASE}/manual-attendance/create/"),
    ("my-regularization-create", f"{BASE}/my-regularization-request/create/"),
]


@pytest.mark.api
@pytest.mark.security
@api_case(
    "API-ATT-B-001",
    "Attendance endpoints reject unauthenticated requests with 401/403",
    "Attendance",
    "Auth Guard",
    f"GET {BASE}/*",
    "HTTP 401 or 403 when Authorization header is absent.",
    severity="Critical",
)
@pytest.mark.parametrize("name,path", LIST_ENDPOINTS, ids=[e[0] for e in LIST_ENDPOINTS])
def test_attendance_unauthenticated_blocked(anon_api, name, path):
    assert_unauthenticated_blocked(anon_api, path)


@pytest.mark.api
@pytest.mark.smoke
@api_case(
    "API-ATT-B-002",
    "Attendance utils & report catalogue endpoints return HTTP 200 JSON",
    "Attendance",
    "Utils & Catalogue",
    f"GET {BASE}/*/utils/",
    "HTTP 200 JSON metadata with zero 5xx errors.",
)
@pytest.mark.parametrize("name,path", UTILS_ENDPOINTS, ids=[e[0] for e in UTILS_ENDPOINTS])
def test_attendance_utils_and_catalogue(hr_api, name, path):
    cid = company_id_of(hr_api)
    params = {"company": cid, "company_id": cid} if cid else None
    assert_json_ok(hr_api, path, params=params)


@pytest.mark.api
@api_case(
    "API-ATT-B-003",
    "Attendance list/fetch endpoints return valid paginated or list JSON",
    "Attendance",
    "List Contracts",
    f"GET {BASE}/*/fetch-all/",
    "HTTP 200 valid collection JSON (or 400 when mandatory date/filter omitted), never 500.",
)
@pytest.mark.parametrize("name,path", LIST_ENDPOINTS, ids=[e[0] for e in LIST_ENDPOINTS])
def test_attendance_list_contracts(hr_api, name, path):
    cid = company_id_of(hr_api)
    params = {"page": 1, "page_size": 10}
    if cid:
        params["company"] = cid
        params["company_id"] = cid
    if name == "attendance-settings":  # a single record, not a list: 404 until the company has one
        resp = hr_api.get(path, params=params)
        assert resp.status_code in (200, 404), f"HTTP {resp.status_code}: {resp.text[:300]}"
        return
    assert_collection_response(hr_api, path, params=params, allow_400_missing_filter=True)


@pytest.mark.api
@api_case(
    "API-ATT-B-004",
    "Attendance create endpoints reject empty payloads with HTTP 400",
    "Attendance",
    "Validation Guards",
    f"POST {BASE}/*/create/",
    "HTTP 400/422 validation rejection; never creates blank records or crashes with 500.",
)
@pytest.mark.parametrize("name,path", CREATE_ENDPOINTS, ids=[e[0] for e in CREATE_ENDPOINTS])
def test_attendance_empty_create_rejected(hr_api, name, path):
    assert_empty_create_rejected(hr_api, path)


@pytest.mark.api
@api_case(
    "API-ATT-B-005",
    "Attendance BioTime ingest-health & invalid record ID return clean status codes",
    "Attendance",
    "Health & 404 Resilience",
    f"GET {BASE}/attendance-records/ingest-health/",
    "Ingest health returns 200/403 (never 500); non-existent record ID returns 404.",
)
def test_attendance_health_and_invalid_id(hr_api):
    assert_json_ok(hr_api, f"{BASE}/attendance-records/ingest-health/", allowed_statuses=(200, 403))
    assert_invalid_id_not_500(hr_api, f"{BASE}/attendance-records/999999999/detail/")
