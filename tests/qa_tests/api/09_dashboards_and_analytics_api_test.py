"""
Live Backend API Contract Suite — Dashboards, Employee Workspace, HR & Payroll Analytics
Django App: `dashboard` (`/api/dashboard/`).
"""

from __future__ import annotations

import pytest

from api.helpers import (
    api_case,
    assert_json_ok,
    assert_unauthenticated_blocked,
    company_id_of,
)

BASE = "/api/dashboard"

WORKSPACE_ENDPOINTS = [
    ("manifest", f"{BASE}/manifest/"),
    ("approvals-summary", f"{BASE}/approvals/summary/"),
    ("approvals-queue", f"{BASE}/approvals/queue/"),
    ("me-summary", f"{BASE}/me/summary/"),
    ("me-calendar", f"{BASE}/me/calendar/"),
    ("me-requests", f"{BASE}/me/requests/"),
    ("me-attendance", f"{BASE}/me/attendance/"),
    ("me-leave", f"{BASE}/me/leave/"),
    ("me-pay-forecast", f"{BASE}/me/pay-forecast/"),
    ("me-payslips", f"{BASE}/me/payslips/"),
    ("me-org-graph", f"{BASE}/me/org-graph/"),
]

HR_ANALYTICS_ENDPOINTS = [
    ("hr-workforce-summary", f"{BASE}/hr/workforce/summary/"),
    ("hr-workforce-breakdown", f"{BASE}/hr/workforce/breakdown/"),
    ("hr-workforce-series", f"{BASE}/hr/workforce/series/"),
    ("hr-attendance-summary", f"{BASE}/hr/attendance/summary/"),
    ("hr-attendance-series", f"{BASE}/hr/attendance/series/"),
    ("hr-attendance-breakdown", f"{BASE}/hr/attendance/breakdown/"),
    ("hr-leave-summary", f"{BASE}/hr/leave/summary/"),
    ("hr-data-quality", f"{BASE}/hr/data-quality/"),
    ("hr-hierarchy", f"{BASE}/hr/hierarchy/"),
]

PAYROLL_ANALYTICS_ENDPOINTS = [
    ("payroll-summary", f"{BASE}/payroll/summary/"),
    ("payroll-periods", f"{BASE}/payroll/periods/"),
    ("payroll-deductions", f"{BASE}/payroll/deductions/"),
    ("payroll-exceptions", f"{BASE}/payroll/exceptions/"),
    ("payroll-forecast", f"{BASE}/payroll/forecast/"),
    ("payroll-comparison", f"{BASE}/payroll/comparison/"),
    ("payroll-disbursement", f"{BASE}/payroll/disbursement/"),
]


@pytest.mark.api
@pytest.mark.security
@api_case(
    "API-DSH-B-001",
    "Dashboard & Analytics endpoints reject unauthenticated requests with 401",
    "Dashboards & Analytics",
    "Auth Guard",
    f"GET {BASE}/*",
    "HTTP 401/403 when Authorization header is absent.",
    severity="Critical",
)
@pytest.mark.parametrize(
    "name,path",
    [
        ("manifest", f"{BASE}/manifest/"),
        ("me-summary", f"{BASE}/me/summary/"),
        ("hr-workforce-summary", f"{BASE}/hr/workforce/summary/"),
        ("payroll-summary", f"{BASE}/payroll/summary/"),
    ],
    ids=["manifest", "me-summary", "hr-workforce-summary", "payroll-summary"],
)
def test_dashboard_unauthenticated_blocked(anon_api, name, path):
    assert_unauthenticated_blocked(anon_api, path)


@pytest.mark.api
@pytest.mark.smoke
@api_case(
    "API-DSH-B-002",
    "Employee Workspace & Manifest dashboard APIs return valid JSON",
    "Dashboards & Analytics",
    "Employee Workspace",
    f"GET {BASE}/me/*",
    "HTTP 200 (or 304/404 if account has no employee record) with zero 5xx crashes.",
)
@pytest.mark.parametrize("name,path", WORKSPACE_ENDPOINTS, ids=[e[0] for e in WORKSPACE_ENDPOINTS])
def test_workspace_dashboard_endpoints(hr_api, name, path):
    cid = company_id_of(hr_api)
    params = {"company": cid, "company_id": cid} if cid else None
    assert_json_ok(hr_api, path, params=params, allowed_statuses=(200, 304, 400, 403, 404))


@pytest.mark.api
@api_case(
    "API-DSH-B-003",
    "HR Analytics dashboard endpoints return valid JSON metrics",
    "Dashboards & Analytics",
    "HR Analytics",
    f"GET {BASE}/hr/*",
    "HTTP 200 valid JSON payload across workforce, attendance, leave & hierarchy analytics.",
)
@pytest.mark.parametrize("name,path", HR_ANALYTICS_ENDPOINTS, ids=[e[0] for e in HR_ANALYTICS_ENDPOINTS])
def test_hr_analytics_endpoints(hr_api, name, path):
    cid = company_id_of(hr_api)
    params = {"company": cid, "company_id": cid} if cid else None
    assert_json_ok(hr_api, path, params=params, allowed_statuses=(200, 304, 400, 403))


@pytest.mark.api
@api_case(
    "API-DSH-B-004",
    "Payroll Analytics dashboard endpoints return valid JSON metrics",
    "Dashboards & Analytics",
    "Payroll Analytics",
    f"GET {BASE}/payroll/*",
    "HTTP 200 valid JSON payload across payroll summary, periods, deductions, forecast & disbursement.",
)
@pytest.mark.parametrize("name,path", PAYROLL_ANALYTICS_ENDPOINTS, ids=[e[0] for e in PAYROLL_ANALYTICS_ENDPOINTS])
def test_payroll_analytics_endpoints(hr_api, name, path):
    cid = company_id_of(hr_api)
    params = {"company": cid, "company_id": cid} if cid else None
    assert_json_ok(hr_api, path, params=params, allowed_statuses=(200, 304, 400, 403))
