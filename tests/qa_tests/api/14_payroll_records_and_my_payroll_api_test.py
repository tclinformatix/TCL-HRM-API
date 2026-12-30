"""
Live Backend API Contract Suite: the rebuilt Payroll Records pages and My Payroll.

`/api/service_payroll/payroll-records/browse/...` (by period, run or employee, compare two periods, payslip)
and `/api/service_payroll/payroll-records/mine/...` (the logged-in employee's own). Nothing here writes.
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from api.helpers import api_case, assert_json_ok, assert_unauthenticated_blocked, company_id_of

RECORDS = "/api/service_payroll/payroll-records"
BROWSE = f"{RECORDS}/browse"
MINE = f"{RECORDS}/mine"
NOBODY = 999999999
READS = [f"{BROWSE}/", f"{BROWSE}/utils/", f"{BROWSE}/compare/", f"{BROWSE}/runs/", f"{BROWSE}/forecast/",
         f"{BROWSE}/{NOBODY}/", f"{MINE}/", f"{MINE}/{NOBODY}/", f"{MINE}/reports/payroll-history/preview/",
         f"{MINE}/reports/payroll-history/pdf/"]


def _case(n: int, title: str, endpoint: str, expected: str, severity: str = "High"):
    return api_case(f"API-PREC-B-{n:03d}", title, "Payroll", "Payroll Records", endpoint, expected, severity=severity)


@pytest.fixture(scope="module")
def company(hr_api):
    company_id = company_id_of(hr_api)
    if not company_id:
        pytest.skip("The HR account has no company.")
    return company_id


@pytest.fixture(scope="module")
def periods(hr_api, company):
    """Pay periods that have records this user may see, newest first."""
    body = assert_json_ok(hr_api, f"{BROWSE}/utils/", params={"company_id": company, "pay_period": "true"})
    rows = body.get("payperiods") or body.get("data", {}).get("payperiods") or []
    rows = rows.get("results", []) if isinstance(rows, dict) else rows
    if not rows:
        pytest.skip("No pay period of this company has payroll records.")
    return [row.get("id", row.get("value")) for row in rows]


def _browse(api, company, **params):
    return assert_json_ok(api, f"{BROWSE}/", params={"company_id": company, **params})


@pytest.mark.api
@pytest.mark.security
@_case(1, "Payroll record reads need a sign-in", f"GET {RECORDS}/browse|mine", "401 or 403", "Critical")
@pytest.mark.parametrize("path", READS)
def test_reads_need_a_sign_in(anon_api, path):
    assert_unauthenticated_blocked(anon_api, path)


@pytest.mark.api
@_case(2, "A missing choice is refused, not crashed", f"GET {BROWSE}/", "400 saying what to choose", "Medium")
@pytest.mark.parametrize("path, params", [
    ("/", {}), ("/runs/", {}), ("/compare/", {}), ("/", {"company_id": "COMPANY"}),
    ("/compare/", {"company_id": "COMPANY"}),
])
def test_missing_choice_is_a_400(hr_api, company, path, params):
    params = {key: company if value == "COMPANY" else value for key, value in params.items()}
    response = hr_api.get(f"{BROWSE}{path}", params=params)
    assert response.status_code == 400, f"{response.status_code}: {response.text[:200]}"


@pytest.mark.api
@_case(3, "Text where a number belongs is refused, not crashed", f"GET {BROWSE}/", "400 or 404, never 500", "Medium")
@pytest.mark.parametrize("path, params", [
    ("/", {"company_id": "abc"}), ("/", {"pay_period_id": "abc"}), ("/", {"payroll_run_id": "abc"}),
    ("/runs/", {"pay_period_id": "abc"}), ("/runs/", {"run_status": "nonsense"}),
    ("/compare/", {"pay_period_id": "abc"}), ("/forecast/", {"employee_id": "no-such-person"}),
])
def test_wrong_values_are_not_a_crash(hr_api, company, path, params):
    response = hr_api.get(f"{BROWSE}{path}", params={"company_id": company, **params})
    assert response.status_code in (400, 404), f"{response.status_code}: {response.text[:200]}"


@pytest.mark.api
@pytest.mark.smoke
@_case(4, "A pay period's records come a page at a time with totals and flags", f"GET {BROWSE}/",
       "200 with count, results, totals, flags")
def test_browse_a_period(hr_api, company, periods):
    body = _browse(hr_api, company, pay_period_id=periods[0], page_size=5)
    assert {"count", "results", "totals", "flags"} <= set(body), sorted(body)
    assert len(body["results"]) <= 5


@pytest.mark.api
@_case(5, "Each row's money adds up", f"GET {BROWSE}/", "Net payable = monthly total - deductions; paid + outstanding = net")
def test_row_money_adds_up(hr_api, company, periods):
    rows = _browse(hr_api, company, pay_period_id=periods[0], page_size=100)["results"]
    wrong = []
    for row in rows:
        monthly, deductions, net = (Decimal(str(row[k])) for k in ("monthly_total", "deductions_total", "net_payable"))
        if abs(monthly - deductions - net) > Decimal("0.01"):
            wrong.append((row["employee_id"], "net", str(monthly), str(deductions), str(net)))
        settled = Decimal(str(row["paid"])) + Decimal(str(row["outstanding"]))
        if abs(settled - net) > Decimal("0.01"):
            wrong.append((row["employee_id"], "paid+outstanding", str(settled), str(net)))
    assert not wrong, wrong[:5]


@pytest.mark.api
@_case(6, "Comparing two periods: the change is the difference", f"GET {BROWSE}/compare/", "change = net - earlier_net")
def test_compare_change_is_the_difference(hr_api, company, periods):
    if len(periods) < 2:
        pytest.skip("Only one pay period has records.")
    body = assert_json_ok(hr_api, f"{BROWSE}/compare/", params={
        "company_id": company, "pay_period_id": periods[0], "compare_period_id": periods[1], "page_size": 100})
    wrong = [r["employee_id"] for r in body["results"]
             if abs(Decimal(str(r["net"])) - Decimal(str(r["earlier_net"])) - Decimal(str(r["change"]))) > Decimal("0.01")]
    assert not wrong, wrong[:5]


@pytest.mark.api
@_case(7, "A period cannot be compared with itself or a stranger", f"GET {BROWSE}/compare/", "400 and 404", "Medium")
def test_compare_refuses_impossible_pairs(hr_api, company, periods):
    same = hr_api.get(f"{BROWSE}/compare/", params={
        "company_id": company, "pay_period_id": periods[0], "compare_period_id": periods[0]})
    unknown = hr_api.get(f"{BROWSE}/compare/", params={"company_id": company, "pay_period_id": NOBODY})
    assert (same.status_code, unknown.status_code) == (400, 404), (same.text[:150], unknown.text[:150])


@pytest.mark.api
@_case(8, "A payslip opens from its row; an unknown one is 404", f"GET {BROWSE}/<id>/", "200 with the same net; 404")
def test_payslip_matches_its_row(hr_api, company, periods):
    rows = _browse(hr_api, company, pay_period_id=periods[0], page_size=1)["results"]
    if not rows:
        pytest.skip("No record in the newest period.")
    slip = assert_json_ok(hr_api, f"{BROWSE}/{rows[0]['id']}/")
    assert str(slip["record"]["net_payable"]) == str(rows[0]["net_payable"])
    assert hr_api.get(f"{BROWSE}/{NOBODY}/").status_code == 404


@pytest.mark.api
@pytest.mark.security
@_case(9, "My Payroll is always the logged-in person's", f"GET {MINE}/?employee_id=<other>",
       "The same answer with or without employee_id", "Critical")
def test_my_payroll_ignores_a_named_employee(hr_api, company, periods):
    plain = hr_api.get(f"{MINE}/")
    if plain.status_code == 404:
        pytest.skip("This login has no employee record.")
    assert plain.status_code == 200, plain.text[:200]
    mine = {row["employee_id"] for row in plain.json()["results"]}
    others = [r["employee_id"] for r in _browse(hr_api, company, pay_period_id=periods[0], page_size=100)["results"]
              if r["employee_id"] not in mine]
    if not others:
        pytest.skip("No other employee has a record.")
    named = assert_json_ok(hr_api, f"{MINE}/", params={"employee_id": others[0]})
    assert {row["employee_id"] for row in named["results"]} == mine


@pytest.mark.api
@pytest.mark.security
@_case(10, "Someone else's payslip does not open under My Payroll", f"GET {MINE}/<their id>/", "404", "Critical")
def test_my_payslip_refuses_another_persons_record(hr_api, company, periods):
    plain = hr_api.get(f"{MINE}/", params={"page_size": 100})
    mine = {row["employee_id"] for row in plain.json().get("results", [])} if plain.status_code == 200 else set()
    theirs = [r for r in _browse(hr_api, company, pay_period_id=periods[0], page_size=100)["results"]
              if r["employee_id"] not in mine]
    if not theirs:
        pytest.skip("No other employee has a record.")
    assert hr_api.get(f"{MINE}/{theirs[0]['id']}/").status_code == 404


@pytest.mark.api
@_case(11, "My Payroll shows only approved payroll and hides HR's notes", f"GET {MINE}/",
       "Every run is final; the payslip has no remarks")
def test_my_payroll_shows_only_final_runs(hr_api):
    response = hr_api.get(f"{MINE}/", params={"page_size": 100})
    if response.status_code == 404 or not response.json().get("results"):
        pytest.skip("This login has no approved payroll.")
    rows = response.json()["results"]
    assert all(row["run"]["is_final"] for row in rows), [r["run"]["status"] for r in rows if not r["run"]["is_final"]]
    slip = assert_json_ok(hr_api, f"{MINE}/{rows[0]['id']}/")
    assert "remarks" not in slip
