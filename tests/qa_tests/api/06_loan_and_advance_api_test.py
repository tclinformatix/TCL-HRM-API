"""
Live Backend API Contract Suite — Loans, Salary Advances, Early & Emergency Payouts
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

LIST_ENDPOINTS = [
    ("loan-types", f"{BASE}/loan-types/fetch-all/"),
    ("loans", f"{BASE}/loan/fetch/"),
    ("loan-repayments", f"{BASE}/loan-repayments/fetch-all/"),
    ("salary-advances", f"{BASE}/salary-advances/fetch-all/"),
    ("my-early-payouts", f"{BASE}/my-payroll-payment-collection/fetch-all/"),
    ("employee-early-payouts", f"{BASE}/payroll-payment-collection/fetch-all/"),
    ("emergency-advance-payouts", f"{BASE}/emergency-advance-payouts/fetch-all/"),
    ("application-templates", f"{BASE}/application-templates/"),
]

UTILS_AND_ANALYTICS = [
    ("loan-types-utils", f"{BASE}/loan-types/utils/"),
    ("loan-utils", f"{BASE}/loan/utils/"),
    ("employee-loan-utils", f"{BASE}/loan/employee/utils/"),
    ("employee-loan-portfolio", f"{BASE}/loan/employee/my-portfolio/"),
    ("loan-calculator-utils", f"{BASE}/calculator/utils/"),
    ("loan-portfolio-summary", f"{BASE}/analytics/portfolio-summary/"),
    ("loan-reports-catalogue", f"{BASE}/loan/reports/catalogue/list/"),
    ("salary-advances-utils", f"{BASE}/salary-advances/utils/"),
    ("salary-advances-employee-utils", f"{BASE}/salary-advances/employee/fetch-employee-utils/"),
    ("salary-advances-my-portfolio", f"{BASE}/salary-advances/employee/my-portfolio/"),
    ("salary-advances-reports-catalogue", f"{BASE}/salary-advances/reports/catalogue/list/"),
    ("my-early-payouts-utils", f"{BASE}/my-payroll-payment-collection/utils/"),
    ("employee-early-payouts-utils", f"{BASE}/payroll-payment-collection/utils/"),
    ("emergency-payouts-utils", f"{BASE}/emergency-advance-payouts/utils/"),
    ("emergency-payouts-summary", f"{BASE}/emergency-advance-payouts/summary/"),
]

CREATE_ENDPOINTS = [
    ("loan-types-create", f"{BASE}/loan-types/create/"),
    ("loan-create", f"{BASE}/loan/create/"),
    ("loan-repayments-create", f"{BASE}/loan-repayments/create/"),
    ("loan-calculator-calc", f"{BASE}/calculator/calculate-installment/"),
    ("salary-advances-create", f"{BASE}/salary-advances/create/"),
    ("early-payout-create", f"{BASE}/payroll-payment-collection/create/"),
    ("emergency-payout-create", f"{BASE}/emergency-advance-payouts/create/"),
]


@pytest.mark.api
@pytest.mark.security
@api_case(
    "API-LOAN-B-001",
    "Loan, Salary Advance & Payout endpoints reject unauthenticated requests",
    "Loan & Salary Advance",
    "Auth Guard",
    f"GET {BASE}/loan|salary-advances/*",
    "HTTP 401 or 403 when Authorization header is absent.",
    severity="Critical",
)
@pytest.mark.parametrize("name,path", LIST_ENDPOINTS, ids=[e[0] for e in LIST_ENDPOINTS])
def test_loan_advance_unauthenticated_blocked(anon_api, name, path):
    assert_unauthenticated_blocked(anon_api, path)


@pytest.mark.api
@pytest.mark.smoke
@api_case(
    "API-LOAN-B-002",
    "Loan, Salary Advance, Calculator & Payout utils/catalogues return HTTP 200 JSON",
    "Loan & Salary Advance",
    "Utils & Analytics",
    f"GET {BASE}/*/utils/",
    "HTTP 200 valid JSON (or 400/404 if employee profile not linked), zero 5xx errors.",
)
@pytest.mark.parametrize("name,path", UTILS_AND_ANALYTICS, ids=[e[0] for e in UTILS_AND_ANALYTICS])
def test_loan_advance_utils_and_analytics(hr_api, name, path):
    cid = company_id_of(hr_api)
    params = {"company": cid, "company_id": cid} if cid else None
    assert_json_ok(hr_api, path, params=params, allowed_statuses=(200, 400, 403, 404))


@pytest.mark.api
@api_case(
    "API-LOAN-B-003",
    "Loan, Salary Advance & Payout list endpoints return valid collections",
    "Loan & Salary Advance",
    "List Contracts",
    f"GET {BASE}/*/fetch-all/",
    "HTTP 200 valid list/paginated JSON envelope.",
)
@pytest.mark.parametrize("name,path", LIST_ENDPOINTS, ids=[e[0] for e in LIST_ENDPOINTS])
def test_loan_advance_list_contracts(hr_api, name, path):
    cid = company_id_of(hr_api)
    params = {"page": 1, "page_size": 10}
    if cid:
        params["company"] = cid
        params["company_id"] = cid
    assert_collection_response(hr_api, path, params=params, allow_400_missing_filter=True)


@pytest.mark.api
@api_case(
    "API-LOAN-B-004",
    "Loan, Calculator, Salary Advance & Payout POST endpoints reject empty payloads",
    "Loan & Salary Advance",
    "Validation Guards",
    f"POST {BASE}/*/create/",
    "HTTP 400/422 validation rejection with zero 5xx server crashes.",
)
@pytest.mark.parametrize("name,path", CREATE_ENDPOINTS, ids=[e[0] for e in CREATE_ENDPOINTS])
def test_loan_advance_empty_create_rejected(hr_api, name, path):
    assert_empty_create_rejected(hr_api, path)
