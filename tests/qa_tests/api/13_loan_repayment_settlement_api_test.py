"""
Live Backend API Contract Suite: the rebuilt Loan Repayments page.

`/api/service_payroll/loan-repayments/` (list, totals, open loans, Excel) and
`/api/service_payroll/loan-settlements/` + `loan/employee/settlements/` (paying a loan outside payroll).

Nothing here writes. The approve, receive and void journey is in the site repo:
`tests/hrm-system-tests/tests/flows/loan_settlement`.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from api.helpers import api_case, assert_json_ok, assert_unauthenticated_blocked

PAY = "/api/service_payroll"
REPAID = f"{PAY}/loan-repayments"
HR = f"{PAY}/loan-settlements"
MINE = f"{PAY}/loan/employee/settlements"
NOBODY = 999999999

GETS = [f"{REPAID}/utils/", f"{REPAID}/browse/", f"{REPAID}/summary/", f"{REPAID}/open-loans/", f"{REPAID}/export/",
        f"{HR}/fetch-all/", f"{HR}/quote/", f"{HR}/{NOBODY}/details/", f"{MINE}/fetch-all/", f"{MINE}/quote/"]
POSTS = [f"{HR}/create/", f"{HR}/{NOBODY}/submit/", f"{HR}/{NOBODY}/receive/", f"{HR}/{NOBODY}/close-short/",
         f"{HR}/{NOBODY}/cancel/", f"{HR}/{NOBODY}/receipts/{NOBODY}/void/", f"{MINE}/create/"]


def _case(n: int, title: str, endpoint: str, expected: str, severity: str = "High"):
    return api_case(f"API-LREP-B-{n:03d}", title, "Loan & Salary Advance", "Loan Repayments", endpoint, expected,
                    severity=severity)


def _every_repayment(api) -> list:
    rows, page = [], 1
    while True:
        body = assert_json_ok(api, f"{REPAID}/browse/", params={"page_size": 100, "page": page})
        rows += body["results"]
        if page >= body["total_pages"]:
            return rows
        page += 1


@pytest.mark.api
@pytest.mark.security
@_case(1, "Repayment and settlement reads need a sign-in", f"GET {PAY}/loan-repayments|loan-settlements", "401 or 403", "Critical")
@pytest.mark.parametrize("path", GETS)
def test_reads_need_a_sign_in(anon_api, path):
    assert_unauthenticated_blocked(anon_api, path)


@pytest.mark.api
@pytest.mark.security
@_case(2, "Settlement writes need a sign-in", f"POST {HR}", "401 or 403", "Critical")
@pytest.mark.parametrize("path", POSTS)
def test_writes_need_a_sign_in(anon_api, path):
    assert_unauthenticated_blocked(anon_api, path, method="POST")


@pytest.mark.api
@pytest.mark.smoke
@_case(3, "The three tabs answer one page at a time", f"GET {REPAID}/browse/", "200 with count, total_pages and at most page_size rows")
@pytest.mark.parametrize("path", [f"{REPAID}/browse/", f"{REPAID}/open-loans/", f"{HR}/fetch-all/"])
def test_tabs_are_paged(hr_api, path):
    body = assert_json_ok(hr_api, path, params={"page_size": 5})
    assert {"count", "total_pages", "results"} <= set(body), sorted(body)
    assert len(body["results"]) <= 5


@pytest.mark.api
@_case(4, "The totals cards agree with the list", f"GET {REPAID}/summary/", "Counts and amounts match browse and open-loans")
def test_totals_agree_with_the_lists(hr_api):
    summary = assert_json_ok(hr_api, f"{REPAID}/summary/")
    listed = assert_json_ok(hr_api, f"{REPAID}/browse/", params={"page_size": 1})
    loans = assert_json_ok(hr_api, f"{REPAID}/open-loans/", params={"page_size": 1})
    assert summary["repayments"]["count"] == listed["count"]
    assert summary["open_loans"]["count"] == loans["count"]
    by_source = sum(Decimal(row["amount"]) for row in summary["by_source"])
    assert by_source == Decimal(summary["repayments"]["amount"])


@pytest.mark.api
@_case(5, "The source filter keeps only that source", f"GET {REPAID}/browse/?source=", "Every row has the asked source")
@pytest.mark.parametrize("source", ["PAYROLL", "SETTLEMENT", "MANUAL"])
def test_source_filter(hr_api, source):
    body = assert_json_ok(hr_api, f"{REPAID}/browse/", params={"source": source, "page_size": 100})
    assert {row["source"] for row in body["results"]} <= {source}


@pytest.mark.api
@_case(6, "Open loans add up", f"GET {REPAID}/open-loans/", "Loan amount less paid equals what remains, and it is above zero")
def test_open_loans_add_up(hr_api):
    for loan in assert_json_ok(hr_api, f"{REPAID}/open-loans/", params={"page_size": 100})["results"]:
        left = Decimal(loan["remaining_balance"])
        assert left > 0, loan["id"]
        assert Decimal(loan["loan_amount"]) - Decimal(loan["total_paid"]) == left, loan["id"]


@pytest.mark.api
@_case(7, "Export gives an Excel file", f"GET {REPAID}/export/", "200, an .xlsx attachment")
def test_export_is_a_spreadsheet(admin_api):  # export is its own permission; the HR account has none
    resp = admin_api.get(f"{REPAID}/export/")
    assert resp.status_code == 200, resp.text[:300]
    assert "spreadsheetml" in resp.headers.get("content-type", "")
    assert "Loan_Repayments_" in resp.headers.get("content-disposition", "")


@pytest.mark.api
@_case(8, "Bad filters and quotes are refused with a clear message", f"GET {HR}/quote/", "400, never 500")
@pytest.mark.parametrize("path,params", [
    (f"{REPAID}/browse/", {"date_from": "nonsense"}),
    (f"{REPAID}/browse/", {"company_id": 999999999}),
    (f"{HR}/quote/", {}),
    (f"{HR}/quote/", {"loan_id": NOBODY}),
    (f"{HR}/quote/", {"loan_id": "abc"}),
    (f"{HR}/{NOBODY}/details/", {}),
])
def test_bad_input_is_refused(hr_api, path, params):
    resp = hr_api.get(path, params=params)
    assert resp.status_code in (400, 403, 404), f"HTTP {resp.status_code} {resp.text[:300]}"


@pytest.mark.api
@_case(9, "A settlement cannot be made without a loan", f"POST {HR}/create/", "400 (403 without the permission)")
@pytest.mark.parametrize("body", [{}, {"loan": NOBODY}, {"loan": "abc"}])
def test_settlement_needs_a_real_loan(hr_api, body):
    resp = hr_api.post(f"{HR}/create/", json_body=body)
    assert resp.status_code in (400, 403), f"HTTP {resp.status_code} {resp.text[:300]}"


@pytest.mark.api
@pytest.mark.security
@_case(10, "Repayments cannot be typed in by hand any more", f"POST {REPAID}/create/", "404: the old write routes are gone", "Critical")
@pytest.mark.parametrize("method,path", [("POST", "create/"), ("DELETE", f"{NOBODY}/delete/"), ("PATCH", f"{NOBODY}/update/")])
def test_old_write_routes_are_gone(hr_api, method, path):
    assert hr_api.request(method, f"{REPAID}/{path}", json_body={}).status_code in (404, 405)


def _unbalanced(rows) -> list:
    return [r for r in rows if Decimal(r["principal_amount"]) + Decimal(r["interest_amount"]) != Decimal(r["amount_paid"])]


def _sample(rows) -> str:
    return "; ".join(f"#{r['id']} {r['employee_id']} paid {r['amount_paid']} but principal {r['principal_amount']}"
                     for r in rows[:5])


@pytest.mark.api
@_case(11, "Repayments the system writes add up", f"GET {REPAID}/browse/",
       "Every payroll and settlement row: principal plus interest is the amount paid", "Critical")
def test_every_repayment_adds_up(hr_api):
    rows = [r for r in _every_repayment(hr_api) if r["source"] != "MANUAL"]
    wrong = _unbalanced(rows)
    assert not wrong, f"{len(wrong)} of {len(rows)} repayments do not add up. {_sample(wrong)}"


@pytest.mark.api
@pytest.mark.xfail(reason="BE-02: old manual rows on staging do not add up. Data repair, not a code fault.")
@_case(13, "Old manually typed repayments add up", f"GET {REPAID}/browse/",
       "No manual row where the split differs from the amount", "Medium")
def test_old_manual_repayments_add_up(hr_api):
    rows = [r for r in _every_repayment(hr_api) if r["source"] == "MANUAL"]
    wrong = _unbalanced(rows)
    assert not wrong, f"{len(wrong)} of {len(rows)} manual repayments do not add up. {_sample(wrong)}"


@pytest.mark.api
@pytest.mark.xfail(reason="BE-05: the request is refused correctly; only the wording needs work")
@_case(12, "A bad loan number does not show a database message", f"GET {REPAID}/browse/?loan_id=abc",
       "400 with a message about the filter, not about the database field", "Low")
def test_bad_loan_number_message(hr_api):
    resp = hr_api.get(f"{REPAID}/browse/", params={"loan_id": "abc"})
    assert resp.status_code == 400
    assert "Field 'id'" not in resp.text, resp.text[:200]
