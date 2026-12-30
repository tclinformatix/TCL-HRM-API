"""
Every payroll GET that needs a record number, asked for a record that really exists. Read-only.

test_00 asks each operation with a number that does not exist and test_11 reads every list. This file takes
the first record of the matching list and opens it. The addresses come from `data/operations.json`, so a new
one is picked up when the inventory is rebuilt. Downloads run only with FLOW_API_DOWNLOADS=1.

  pass  2xx
  skip  the company has no such record, or the server wants something else (400/403): NOT verified
  fail  5xx, or "not found" for a record the list has just shown
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import pytest

from api.helpers import api_case, company_id_of

pytestmark = pytest.mark.readonly

PAY = "/api/service_payroll/"
OPERATIONS = json.loads((Path(__file__).parent / "data" / "operations.json").read_text(encoding="utf-8"))
GETS = {o["path"] for o in OPERATIONS if o["method"] == "GET"}
DOWNLOAD = re.compile(r"/pdf/$|export-")
# one number only: an attachment needs two records, which no list gives
READS = sorted(p for p in GETS if p.startswith(PAY) and p.count("{}") == 1)
# where the list is not at "<the part before the number>/fetch-all/"
LISTS = {
    "loan-repayments/": "loan-repayments/browse/",
    "loan/employee/": "loan/employee/fetch-employee-loan/",
    "loan/reports/": "loan/fetch/",
    "loan/settings/": "loan/settings/",
    "salary-advances/employee/": "salary-advances/employee/fetch-employee-salary-advance/",
    "payroll/disbursement/": "payroll/disbursement/runs/",
    "payroll-settings/": "payroll-settings/company-payroll-settings/",
    "salary-advances/reports/": "salary-advances/fetch-all/",
    "payroll-records/browse/": "payroll-records/browse/",
    "payroll-records/": "payroll-records/browse/",
    "payroll/disbursement-settings/": "payroll/disbursement/settings/",
    "tax/": "payroll-runs/fetch/",
}


# export crashes reported as BE-08; strict, so a fix shows up as XPASS
CRASHES = ("tax/{}/export-payroll-run-summary/", "tax/export-employee-tax-details/")


def _marked(paths):
    return [pytest.param(p, marks=pytest.mark.xfail(strict=True, reason="BE-08: export crashes with HTTP 500"))
            if p[len(PAY):] in CRASHES else p for p in paths]


def _first_id(body):
    if isinstance(body, dict):
        for key in ("results", "data", *body):
            found = _first_id(body.get(key))
            if found:
                return found
        return body.get("id")
    if isinstance(body, list):
        return next((row["id"] for row in body if isinstance(row, dict) and row.get("id")), None)
    return None


def _record_id(api, path: str, company):
    before = path[len(PAY):].split("{}")[0]
    lists = [LISTS[before]] if before in LISTS else [before + "fetch-all/", before + "fetch/", before + "browse/", before]
    params = {"company": company, "company_id": company, "page_size": 5}
    if "payroll-records" in before:  # this list wants a pay period
        periods = api.get(f"{PAY}payroll-records/browse/utils/", params={**params, "pay_period": "true"})
        first = _first_id(periods.json().get("payperiods")) if periods.status_code == 200 else None
        params["pay_period_id"] = first
    for name in lists:
        if PAY + name not in GETS:
            continue
        resp = api.get(PAY + name, params=params)
        if resp.status_code == 200:
            found = _first_id(resp.json())
            if found:
                return found
    return None


@pytest.mark.api
@api_case("API-ONE-B-001", "Every payroll record read answers for a record that exists", "Payroll",
          "Single record reads", "GET /api/service_payroll/.../{id}/...", "HTTP 2xx", severity="High")
@pytest.mark.parametrize("path", _marked(READS))
def test_a_real_record_can_be_read(hr_api, path):
    if DOWNLOAD.search(path) and os.getenv("FLOW_API_DOWNLOADS") != "1":
        pytest.skip("A download: set FLOW_API_DOWNLOADS=1.")
    company = company_id_of(hr_api)
    record = _record_id(hr_api, path, company)
    if not record:
        pytest.skip("Not verified: no such record in this company.")
    url = path.replace("{}", str(record))
    resp = hr_api.get(url, params={"company": company, "company_id": company})
    if resp.status_code in (400, 403):
        pytest.skip(f"Not verified, HTTP {resp.status_code}: {resp.text[:200]}")
    assert 200 <= resp.status_code < 300, f"GET {url} -> HTTP {resp.status_code}: {resp.text[:250]}"


@pytest.mark.api
@api_case("API-ONE-B-002", "Payroll reports and exports work for a real payroll run", "Payroll",
          "Reports", "GET /api/service_payroll/payroll-runs/...?payroll_run=", "HTTP 2xx", severity="High")
@pytest.mark.parametrize("name", ["get-tax-report-by-location/", "export-main-report/", "export-payroll/"])
def test_a_report_works_for_a_real_payroll_run(hr_api, name):
    company = company_id_of(hr_api)
    run = _record_id(hr_api, PAY + "payroll-runs/{}/detail/", company)
    if not run:
        pytest.skip("Not verified: no payroll run in this company.")
    url = f"{PAY}payroll-runs/{name}"
    resp = hr_api.get(url, params={"company": company, "company_id": company, "payroll_run": run})
    assert 200 <= resp.status_code < 300, f"GET {url} run {run} -> HTTP {resp.status_code}: {resp.text[:250]}"


EXPORTS = sorted(p for p in GETS if p.startswith(PAY) and "{}" not in p
                 and re.search(r"export|/(pdf|excel|csv)/|template/(csv|excel)", p))


@pytest.fixture(scope="module")
def real_values(hr_api):
    """One real payroll run, its pay period, an employee on it and its fiscal year."""
    company = company_id_of(hr_api)
    params = {"company": company, "company_id": company, "page_size": 5}
    def listed(name, **more):
        resp = hr_api.get(PAY + name, params={**params, **more})
        body = resp.json() if resp.status_code == 200 else {}
        return body.get("results", []) if isinstance(body, dict) else body

    runs = listed("payroll-runs/fetch/")
    if not runs:
        pytest.skip("Not verified: no payroll run in this company.")
    run = runs[0]
    values = {"company": company, "company_id": company, "payroll_run": run["id"], "payroll_run_id": run["id"],
              # the tax exports want dates here, not years
              "fiscal_start_year": run.get("fiscal_start_year"), "fiscal_end_year": run.get("fiscal_end_year"),
              "month": 12, "year": 2026}
    # this list is keyed by the employee code
    people = hr_api.get(f"{PAY}payroll-runs/payroll-employees/", params={**params, "payroll_run_id": run["id"]})
    if people.status_code == 200 and people.json():
        values["employee_id"] = next(iter(people.json()))
    periods = [r["id"] for r in listed("pay-periods/fetch-all/")]
    if periods:
        values.update(pay_period=periods[0], pay_period_id=periods[0], compare_period_id=periods[-1], year=2026)
    values["compare_run_id"] = runs[-1]["id"]
    for key, name in (("loan_id", "loan/fetch/"), ("advance_id", "salary-advances/fetch-all/")):
        rows = listed(name)
        if rows:
            values[key] = rows[0]["id"]
    return values


@pytest.mark.api
@api_case("API-ONE-B-003", "Payroll exports do not crash when real values are sent", "Payroll",
          "Exports", "GET /api/service_payroll/.../export", "No HTTP 5xx", severity="High")
@pytest.mark.parametrize("path", _marked(EXPORTS))
def test_an_export_does_not_crash_with_real_values(hr_api, real_values, path):
    kind = "pdf" if "pdf" in path else "excel"
    resp = hr_api.get(path, params={**real_values, "export_format": kind})
    assert resp.status_code < 500, f"GET {path} -> HTTP {resp.status_code}: {resp.text[:250]}"
    if resp.status_code >= 400:
        pytest.skip(f"Not verified, HTTP {resp.status_code}: {resp.text[:200]}")
