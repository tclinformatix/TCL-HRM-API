"""
Live Backend API Contract Suite — Permissions, Notifications, Audit, Signatory Bridge,
Recruitment, AI Access, Sync Provider & System Manager
Django Apps: `manage_permissions`, `notification`, `audit`, `signatory_bridge`,
`service_recruitment_management`, `ai_access`, `sync_provider`, `system_manager`.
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

PERMISSION_ENDPOINTS = [
    ("features", "/api/service_permission/feature/fetch-all/"),
    ("actions", "/api/service_permission/action/fetch-all/"),
    ("permissions", "/api/service_permission/permission/fetch-all/"),
    ("roles", "/api/service_permission/role/fetch-all/"),
    ("role-permissions", "/api/service_permission/role-permission/fetch-all/"),
    ("user-roles", "/api/service_permission/user-role/fetch-all/"),
    ("user-permissions", "/api/service_permission/user-permission/fetch-all/"),
    ("role-extended-permissions", "/api/service_permission/role-extended-permission/fetch-all/"),
    ("user-extended-permissions", "/api/service_permission/user-extended-permission/fetch-all/"),
]

NOTIFICATION_ENDPOINTS = [
    ("all-notifications", "/api/service_notification/notification/fetch-all-notifications/"),
    ("user-notifications", "/api/service_notification/notification/fetch-user-notifications/"),
    ("unread-notifications", "/api/service_notification/notification/fetch-user-unread-notifications/"),
]

PLATFORM_ENDPOINTS = [
    ("audit-logs", "/api/audit/logs/"),
    ("system-common-properties", "/api/system_manager/common-properties/common-properties/"),
    ("system-my-profile", "/api/system_manager/common-properties/my-profile/"),
    ("system-view-permissions", "/api/system_manager/common-properties/view-permissions/"),
    ("recruitment-job-postings", "/api/service_recruitment_management/job_posting/fetch_all/"),
    ("recruitment-statistics", "/api/service_recruitment_management/job_posting/statistics/"),
    ("recruitment-published-jobs", "/api/service_recruitment_management/applicant/fetch_all_published_jobs/"),
    ("recruitment-recruiter-cards", "/api/service_recruitment_management/recruiter/fetch_job_cards/"),
    ("ai-access-datasets", "/api/ai-access/datasets/"),
]


@pytest.mark.api
@pytest.mark.security
@api_case(
    "API-PLT-B-001",
    "Permissions, Notifications, Audit, Signatory & Platform APIs block unauthenticated access",
    "Platform Services",
    "Auth Guard",
    "GET /api/service_permission/*, /api/service_notification/*, /api/audit/*, /api/signatory/*",
    "HTTP 401 or 403 when Authorization header is absent.",
    severity="Critical",
)
@pytest.mark.parametrize(
    "name,method,path",
    [
        ("permission-roles", "GET", "/api/service_permission/role/fetch-all/"),
        ("permission-bulk-check", "POST", "/api/service_permission/permission-check/bulk-check/"),
        ("notifications-user", "GET", "/api/service_notification/notification/fetch-user-notifications/"),
        ("audit-logs", "GET", "/api/audit/logs/"),
        ("system-my-profile", "GET", "/api/system_manager/common-properties/my-profile/"),
        ("signatory-override-approve", "POST", "/api/signatory/override-approve/"),
        ("ai-access-datasets", "GET", "/api/ai-access/datasets/"),
    ],
    ids=[
        "permission-roles",
        "permission-bulk-check",
        "notifications-user",
        "audit-logs",
        "system-my-profile",
        "signatory-override-approve",
        "ai-access-datasets",
    ],
)
def test_platform_services_unauthenticated_blocked(anon_api, name, method, path):
    assert_unauthenticated_blocked(anon_api, path, method=method)


@pytest.mark.api
@pytest.mark.smoke
@api_case(
    "API-PLT-B-002",
    "RBAC Permission Service list endpoints return valid JSON collections",
    "Permissions (RBAC)",
    "List Contracts",
    "GET /api/service_permission/*/fetch-all/",
    "HTTP 200 valid JSON collection across roles, features, actions & assignments.",
)
@pytest.mark.parametrize("name,path", PERMISSION_ENDPOINTS, ids=[e[0] for e in PERMISSION_ENDPOINTS])
def test_permission_service_lists(hr_api, name, path):
    cid = company_id_of(hr_api)
    params = {"page": 1, "page_size": 10}
    if cid:
        params["company"] = cid
        params["company_id"] = cid
    assert_collection_response(hr_api, path, params=params, allow_400_missing_filter=True)


@pytest.mark.api
@pytest.mark.smoke
@api_case(
    "API-PLT-B-003",
    "Notification Service endpoints return valid JSON without 5xx crashes",
    "Notifications",
    "User & Unread Feeds",
    "GET /api/service_notification/notification/*",
    "HTTP 200 valid JSON response for all, user, and unread notification feeds.",
)
@pytest.mark.parametrize("name,path", NOTIFICATION_ENDPOINTS, ids=[e[0] for e in NOTIFICATION_ENDPOINTS])
def test_notification_service_lists(hr_api, name, path):
    assert_json_ok(hr_api, path, params={"page": 1, "page_size": 10}, allowed_statuses=(200, 400, 403))


@pytest.mark.api
@api_case(
    "API-PLT-B-004",
    "Audit, System Manager, Recruitment & AI Access endpoints respond cleanly without 5xx",
    "Platform Services",
    "Audit / Recruitment / System / AI",
    "GET /api/audit/, /api/system_manager/, /api/service_recruitment_management/, /api/ai-access/",
    "HTTP 200 (or 403 for restricted admin/service scopes), never HTTP 500.",
)
@pytest.mark.parametrize("name,path", PLATFORM_ENDPOINTS, ids=[e[0] for e in PLATFORM_ENDPOINTS])
def test_platform_service_reads(hr_api, name, path):
    cid = company_id_of(hr_api)
    params = {"page": 1, "page_size": 10}
    if cid:
        params["company"] = cid
        params["company_id"] = cid
    assert_json_ok(hr_api, path, params=params, allowed_statuses=(200, 400, 403, 404))


@pytest.mark.api
@pytest.mark.smoke
@api_case(
    "API-PLT-B-005",
    "Sync Provider health endpoint responds cleanly and protected sync endpoints require auth",
    "Sync Provider",
    "Health & Guard",
    "GET /api/sync_provider/health/",
    "Health check returns 200/401/403 (zero 500); companies sync rejects unauthenticated calls.",
)
def test_sync_provider_health_and_guard(anon_api):
    resp = anon_api.get("/api/sync_provider/health/", auth=False)
    assert resp.status_code < 500, f"Sync provider health crashed with HTTP {resp.status_code}: {resp.text[:300]}"
    assert_unauthenticated_blocked(anon_api, "/api/sync_provider/companies/")


@pytest.mark.api
@api_case(
    "API-PLT-B-006",
    "Signatory Bridge & RBAC Role create endpoints reject empty payloads with HTTP 400",
    "Platform Services",
    "Validation Guards",
    "POST /api/service_permission/role/create/ & /api/signatory/override-approve/",
    "HTTP 400/403/422 validation error with zero 5xx crashes.",
)
@pytest.mark.parametrize(
    "name,path",
    [
        ("role-create", "/api/service_permission/role/create/"),
        ("signatory-override-approve", "/api/signatory/override-approve/"),
        ("signatory-override-reject", "/api/signatory/override-reject/"),
        ("signatory-reset", "/api/signatory/reset/"),
    ],
    ids=["role-create", "signatory-override-approve", "signatory-override-reject", "signatory-reset"],
)
def test_platform_empty_post_rejected(hr_api, name, path):
    assert_empty_create_rejected(hr_api, path)
