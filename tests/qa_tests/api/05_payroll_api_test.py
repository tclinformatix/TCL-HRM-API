"""
Live Backend API Contract Suite — Payroll Processing, Disbursement, Bank Advice & Tax
Django App: `service_payroll` (`/api/service_payroll/`).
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

PAYROLL_LIST_ENDPOINTS = [
    ("payroll-settings", f"{BASE}/payroll-settings/fetch-all/"),
    ("pay-periods", f"{BASE}/pay-periods/fetch-all/"),
    ("payroll-groups", f"{BASE}/payroll-groups/fetch-all/"),
    ("payroll-runs", f"{BASE}/payroll-runs/fetch-all/"),
    ("payroll-records", f"{BASE}/payroll-records/fetch-all/"),
    ("payment-methods", f"{BASE}/payment-methods/fetch-all/"),
    ("tax", f"{BASE}/tax/fetch-all/"),
    ("tax-brackets", f"{BASE}/tax-brackets/fetch-all/"),
    ("manual-tax", f"{BASE}/manual-tax/fetch-all/"),
    ("bank-advice-templates", f"{BASE}/payroll/bank-advice-templates/"),
]

PAYROLL_META_ENDPOINTS = [
    ("payroll-settings-utils", f"{BASE}/payroll-settings/utils/"),
    ("payroll-frequency-choices", f"{BASE}/payroll-settings/frequency-choices/"),
    ("payroll-currency-choices", f"{BASE}/payroll-settings/currency-choices/"),
    ("pay-periods-utils", f"{BASE}/pay-periods/utils/"),
    ("payroll-groups-utils", f"{BASE}/payroll-groups/utils/"),
    ("payroll-runs-utils", f"{BASE}/payroll-runs/utils/"),
    ("payroll-runs-status-summary", f"{BASE}/payroll-runs/status-summary/"),
    ("payroll-records-utils", f"{BASE}/payroll-records/utils/"),
    ("payroll-disbursement-utils", f"{BASE}/payroll/disbursement/utils/"),
    ("payroll-disbursement-settings", f"{BASE}/payroll/disbursement/settings/"),
    ("bank-advice-templates-list", f"{BASE}/payroll/bank-advice/templates/"),
    ("tax-utils", f"{BASE}/tax/utils/"),
    ("tax-brackets-utils", f"{BASE}/tax-brackets/utils/"),
    ("manual-tax-utils", f"{BASE}/manual-tax/utils/"),
    ("payroll-reports-catalogue", f"{BASE}/payroll/reports/catalogue/list/"),
]

PAYROLL_CREATE_ENDPOINTS = [
    ("payroll-settings-create", f"{BASE}/payroll-settings/create/"),
    ("pay-periods-create", f"{BASE}/pay-periods/create/"),
    ("payroll-groups-create", f"{BASE}/payroll-groups/create/"),
    ("payroll-runs-create", f"{BASE}/payroll-runs/create/"),
    ("tax-brackets-create", f"{BASE}/tax-brackets/create/"),
    pytest.param(
        "manual-tax-create",
        f"{BASE}/manual-tax/create/",
        marks=pytest.mark.xfail(
            strict=True,
            reason=(
                "PRODUCT BUG (TCL-HRM-API): POST /api/service_payroll/manual-tax/create/ catches "
                "PermissionDenied inside broad except Exception and returns HTTP 500 instead of 400/403."
            ),
        ),
        id="manual-tax-create",
    ),
]


@pytest.mark.api
@pytest.mark.security
@api_case(
    "API-PAY-B-001",
    "Payroll & Tax endpoints reject unauthenticated requests with 401/403",
    "Payroll",
    "Auth Guard",
    f"GET {BASE}/payroll-*",
    "HTTP 401 or 403 when Authorization header is absent.",
    severity="Critical",
)
@pytest.mark.parametrize("name,path", PAYROLL_LIST_ENDPOINTS, ids=[e[0] for e in PAYROLL_LIST_ENDPOINTS])
def test_payroll_unauthenticated_blocked(anon_api, name, path):
    assert_unauthenticated_blocked(anon_api, path)


@pytest.mark.api
@pytest.mark.smoke
@api_case(
    "API-PAY-B-002",
    "Payroll settings, choices, disbursement & tax utils return HTTP 200 JSON",
    "Payroll",
    "Utils & Choices",
    f"GET {BASE}/*/utils/",
    "HTTP 200 valid JSON (or 400 if company param required), zero 5xx errors.",
)
@pytest.mark.parametrize("name,path", PAYROLL_META_ENDPOINTS, ids=[e[0] for e in PAYROLL_META_ENDPOINTS])
def test_payroll_meta_and_utils(hr_api, name, path):
    cid = company_id_of(hr_api)
    params = {"company": cid, "company_id": cid} if cid else None
    assert_json_ok(hr_api, path, params=params, allowed_statuses=(200, 400))


@pytest.mark.api
@api_case(
    "API-PAY-B-003",
    "Payroll, Bank Advice & Tax list endpoints return valid collections",
    "Payroll",
    "List Contracts",
    f"GET {BASE}/*/fetch-all/",
    "HTTP 200 valid list/paginated JSON envelope.",
)
@pytest.mark.parametrize("name,path", PAYROLL_LIST_ENDPOINTS, ids=[e[0] for e in PAYROLL_LIST_ENDPOINTS])
def test_payroll_list_contracts(hr_api, name, path):
    cid = company_id_of(hr_api)
    params = {"page": 1, "page_size": 10}
    if cid:
        params["company"] = cid
        params["company_id"] = cid
    assert_collection_response(hr_api, path, params=params, allow_400_missing_filter=True)


@pytest.mark.api
@api_case(
    "API-PAY-B-004",
    "Payroll & Tax create endpoints reject empty payloads with HTTP 400",
    "Payroll",
    "Validation Guards",
    f"POST {BASE}/*/create/",
    "HTTP 400/422 validation error; never creates empty payroll objects or returns 500.",
)
@pytest.mark.parametrize(
    "name,path",
    PAYROLL_CREATE_ENDPOINTS,
    ids=[e.id if hasattr(e, "id") else e[0] for e in PAYROLL_CREATE_ENDPOINTS],
)
def test_payroll_empty_create_rejected(hr_api, name, path):
    assert_empty_create_rejected(hr_api, path)
