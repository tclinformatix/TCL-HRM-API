"""
Successful-read coverage: every GET operation without an id (lists, utils, summaries, previews,
history, downloads) that test_01 to test_10 do not already call, signed in, with real parameters.

The list comes from `data/operations.json`, so a new backend endpoint is picked up by rebuilding the
inventory (`python tools/api_inventory.py`). `data/reads_already_tested.json` names the ones the
other files cover.

Each endpoint is asked with the company only. If it answers 400 or 404 it is asked again with real
record ids and dates looked up on the server (`known_ids`); if it answers 403 the admin account asks.

  pass  the server answered 2xx with JSON (or, for a download, a file)
  skip  still 400/403/404, removed on purpose (410), or meant for a service token: NOT verified
  fail  5xx, 401, a route that is not deployed, or a 2xx that is not what it should be

GET only, so nothing is created or changed. Downloads build real files on the server, so they run
only when asked: FLOW_API_DOWNLOADS=1.
"""

from __future__ import annotations

import json
import os
import re
import time
from datetime import date, timedelta
from pathlib import Path

import pytest

from api.helpers import api_case, company_id_of

DATA = Path(__file__).parent / "data"
ALREADY = set(json.loads((DATA / "reads_already_tested.json").read_text(encoding="utf-8")))
READS = [
    o["path"]
    for o in json.loads((DATA / "operations.json").read_text(encoding="utf-8"))
    if o["method"] == "GET" and "{}" not in o["path"] and "{uuid}" not in o["path"] and o["path"] not in ALREADY
]
pytestmark = pytest.mark.readonly  # GET requests only

# Product defects (strict: the run turns red when one is fixed, then delete its entry).
KNOWN = json.loads((DATA / "read_known_defects.json").read_text(encoding="utf-8"))
# Exist in the code for developers; a server may leave them out.
DEBUG_ROUTES = {"/api/core_hr/notices/test/"}


def _params(download: bool) -> list:
    params = []
    for path in (p for p in READS if bool(DOWNLOAD.search(p)) == download):
        bug = KNOWN.get(path)
        marks = [pytest.mark.xfail(strict=bug["strict"], reason=f"Known defect: {bug['reason']}")] if bug else []
        params.append(pytest.param(path, id=path, marks=marks))
    return params


DOWNLOAD = re.compile(
    r"(excel|pdf|csv)/$|/template/json/|download|export-(?!formats|preview)"
    r"|/export/$"  # an Excel file
    r"|/(loan|salary-advances)/reports/(company|employee|pay-period)/$"  # these answer with a PDF
)
# Called by another service with a service token; a person's login is refused by design.
SERVICE_ONLY = (
    "/api/sync_provider/",
    "/api/service_permission/permission-check/access-snapshot/",
    "/api/service_permission/permission-check/user-permissions/",
    "/api/service_permission/permission-check/users-with-permission/",
)
EMPTY_OK = {"/api/auth/health/"}
_LOCAL = any(host in os.getenv("FLOW_BACKEND_URL", "") for host in ("localhost", "127.0.0.1"))
DELAY = int(os.getenv("FLOW_API_DELAY_MS") or (0 if _LOCAL else 200)) / 1000

# parameter name(s) -> the list whose first record supplies the value
SOURCES = {
    ("employee_id", "manager_id"): "/api/employee/employee/fetch-employees/",
    ("location_id", "location"): "/api/business_company/company-location/fetch-all/",
    ("department_id", "department"): "/api/business_company/company-department/fetch-all/",
    ("pay_period_id", "pay_period"): "/api/service_payroll/pay-periods/fetch-all/",
    ("payroll_run_id", "base_payroll_run"): "/api/service_payroll/payroll-runs/fetch-all/",
    ("loan_id",): "/api/service_payroll/loan/fetch/",
    ("loan_type",): "/api/service_payroll/loan-types/fetch-all/",
    ("advance_id",): "/api/service_payroll/salary-advances/fetch-all/",
    ("leave_policy_id",): "/api/service_leave_management/leave-policies/fetch/",
    ("bonus_type_id",): "/api/service_payroll/bonus-types/fetch-all/",
    ("job_id", "job_posting_id"): "/api/service_recruitment_management/job_posting/fetch_all/",
}


def _first_record(body):
    """The first object of the first non-empty list in a response, however it is wrapped."""
    if isinstance(body, list):
        return body[0] if body and isinstance(body[0], dict) else None
    if isinstance(body, dict):
        for key in ("results", "data", *body):
            found = _first_record(body.get(key))
            if found:
                return found
    return None


@pytest.fixture(scope="session")
def known_ids(hr_api):
    """Real values for the parameters endpoints ask for. A list that is empty or refused adds nothing."""
    today = date.today()
    values = {
        "date": today.isoformat(),
        "start_date": (today - timedelta(days=30)).isoformat(),
        "end_date": today.isoformat(),
        "selected_date": today.isoformat(),
        "year": today.year,
        "fiscal_start_year": today.year - 1,
        "fiscal_end_year": today.year,
        "period": "monthly",
        "q": "a",
    }
    company = company_id_of(hr_api)
    for names, path in SOURCES.items():
        time.sleep(DELAY)
        resp = hr_api.get(path, params={"company": company, "company_id": company, "page_size": 1})
        record = _first_record(resp.json()) if resp.status_code == 200 else None
        if record:
            value = record.get("employee_id" if "employee_id" in names else "id")
            if value:
                values.update(dict.fromkeys(names, value))
    return values


def _get(api, path: str, params: dict):
    time.sleep(DELAY)
    return api.get(path, params=params)


def _read(request, hr_api, path: str):
    cid = company_id_of(hr_api)
    params = {"page": 1, "page_size": 5}
    if cid:
        params.update(company=cid, company_id=cid)

    if path.startswith(SERVICE_ONLY):
        status = _get(hr_api, path, params).status_code
        assert status in (401, 403), f"GET {path}: a user login should be refused, got HTTP {status}"
        pytest.skip("Service-token endpoint: a user login is refused, as it should be. Its data is not verified.")

    api, resp = hr_api, _get(hr_api, path, params)
    if resp.status_code == 403:
        try:
            api = request.getfixturevalue("admin_api")
        except AssertionError as error:  # the admin login does not work on this server
            pytest.skip(f"Not verified, HR is refused and the admin cannot sign in: {error}")
        resp = _get(api, path, params)

    missing_route = resp.status_code == 404 and "<h1>Not Found</h1>" in resp.text
    if missing_route and path in DEBUG_ROUTES:
        pytest.skip("A debug route that this server does not deploy.")
    assert not missing_route, f"GET {path}: route not deployed on this server"

    if resp.status_code in (400, 404):
        month = date.today().strftime("%Y-%m") if "attendance" in path or "/employee/" in path else date.today().month
        params = {**request.getfixturevalue("known_ids"), "month": month, **params}
        resp = _get(api, path, params)

    status, short = resp.status_code, resp.text[:250]
    if status == 410:
        pytest.skip(f"Removed on purpose: {short}")
    if "/erp-" in path and status in (502, 503):
        pytest.skip(f"ERP is not reachable from this backend, not verified: HTTP {status}")
    if status in (400, 403, 404):
        pytest.skip(f"Not verified, HTTP {status}: {short}")
    assert 200 <= status < 300, f"GET {path} -> HTTP {status}: {short} (sent {params})"
    return resp


@pytest.mark.api
@api_case(
    "API-READ-B-001",
    "Every list, utils, summary and preview endpoint answers a valid read with JSON",
    "All modules",
    "Read & Utils Coverage",
    "GET /api/*",
    "HTTP 2xx with a JSON body.",
)
@pytest.mark.parametrize("path", _params(download=False))
def test_read_returns_json(request, hr_api, path):
    resp = _read(request, hr_api, path)
    if resp.status_code == 204 or (path in EMPTY_OK and not resp.content):
        return
    assert "json" in resp.headers.get("Content-Type", ""), (
        f"GET {path}: expected JSON, got {resp.headers.get('Content-Type')}"
    )
    resp.json()


@pytest.mark.api
@pytest.mark.skipif(os.getenv("FLOW_API_DOWNLOADS") != "1", reason="Downloads are opt-in: set FLOW_API_DOWNLOADS=1.")
@api_case(
    "API-READ-B-002",
    "Every export, report file and bulk template downloads a non-empty file",
    "All modules",
    "Download Coverage",
    "GET /api/*/(excel|pdf|csv|template|export)",
    "HTTP 2xx with a non-empty body that is not an HTML error page.",
)
@pytest.mark.parametrize("path", _params(download=True))
def test_download_returns_a_file(request, hr_api, path):
    resp = _read(request, hr_api, path)
    assert resp.content, f"GET {path}: empty download"
    assert "text/html" not in resp.headers.get("Content-Type", ""), f"GET {path}: an HTML page, not a file"
