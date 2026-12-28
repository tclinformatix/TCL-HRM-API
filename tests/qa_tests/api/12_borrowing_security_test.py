"""
Loans and salary advances: nobody approves their own, and nobody touches another employee's draft.

Real requests against the server in `.env`, with two new employees and the HR account. They need the
company's loan type, salary structure and pay periods (`pytest tests/flows/hr_setup` creates them).
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from api.helpers import api_case
from core.people import SELF_SERVICE_ACTIONS, ok

PAY = "/api/service_payroll"
# what a request must never be able to set about itself
FORGED = {
    "loan": {"status": "ACTIVE", "total_paid": "9000.00"},
    "advance": {"status": "APPROVED", "total_recovered": "4000.00", "converted_amount": "4000.00"},
}
KINDS = ("loan", "advance")
TASKS = {"loan": "employee_loan", "advance": "salary_advance"}


def _rows(body):
    if isinstance(body, dict):
        body = body.get("results", body.get("data", []))
    return body if isinstance(body, list) else body.get("results", [])


def _first(api, url: str, what: str, wanted=lambda row: True, **params):
    found = next((r for r in _rows(ok(api.get(url, params={"page_size": 100, **params}), url)) if wanted(r)), None)
    if found is None:
        pytest.skip(f"The company has no {what}: run `pytest tests/flows/hr_setup` first.")
    return found


class Borrowing:
    """One kind of request: where it lives and what a normal one looks like."""

    def __init__(self, kind: str, body: dict):
        self.kind, self.body = kind, body
        root = f"{PAY}/loan" if kind == "loan" else f"{PAY}/salary-advances"
        self.own, self.hr = f"{root}/employee", root
        self.method = "PATCH" if kind == "loan" else "PUT"
        self.detail = "detail" if kind == "loan" else "fetch-advance"

    def create(self, person, **extra) -> int:
        made = ok(person.api.post(f"{self.own}/create/", json_body={**self.body, **extra}),
                  f"Ask for a {self.kind}")
        return made.get("data", made)["id"]

    def edit(self, api, base: str, pk: int, **body):
        return api.request(self.method, f"{base}/{pk}/update/", json_body={"remarks": "Edited", **body})

    def read(self, hr_api, pk: int) -> dict:
        body = ok(hr_api.get(f"{self.hr}/{pk}/{self.detail}/"), f"Read the {self.kind}")
        return body.get("data", body)


@pytest.fixture(scope="module")
def borrowers(people, org, hr_api):
    """Two employees with their own loan and advance screens, each with a salary."""
    structure = _first(hr_api, f"{PAY}/salary-structures/fetch-all/", "salary structure",
                       company_id=org.company["id"])
    found = []
    for _ in range(2):
        person = people.hire("employee")
        people.grant(person.employee_id, ["my-loans", "my-advances"], (*SELF_SERVICE_ACTIONS, "delete"))
        ok(hr_api.post(f"{PAY}/employee-salary-structures/create/", json_body={
            "employee": person.employee_id, "salary_structure": structure["id"], "salary_amount": "30000",
            "effective_from": "2026-01-01", "company": org.company["id"]}), "Assign a salary")
        found.append(person)
    return found


@pytest.fixture(scope="module")
def approver(people):
    return people.hire("md", employee_last_name="Director")


@pytest.fixture(scope="module")
def kinds(org, hr_api):
    today = date.today()
    company = org.company["id"]
    loan_type = _first(hr_api, f"{PAY}/loan-types/fetch-all/", "loan type", company_id=company)
    period = _first(hr_api, f"{PAY}/pay-periods/fetch/", "pay period for this month",
                    lambda r: f"SQA {today:%B %Y}" in r.values(), company_id=company)
    return {
        "loan": Borrowing("loan", {
            "loan_type": loan_type["id"], "loan_amount": "6000", "interest_rate": "5",
            "loan_date": today.isoformat(), "repayment_start_date": (today + timedelta(days=35)).isoformat(),
            "total_installments": 6, "reason": "SQA security check"}),
        "advance": Borrowing("advance", {
            "advance_amount": "2000", "advance_date": today.isoformat(), "recovery_start_period": period["id"],
            "recovery_installments": 1, "reason": "SQA security check"}),
    }


@pytest.fixture
def draft(kinds, borrowers, hr_api):
    """Makes a draft of the first employee; HR removes what is still a draft afterwards."""
    made = []

    def make(kind: str, **extra):
        item = kinds[kind]
        pk = item.create(borrowers[0], **extra)
        made.append((item, pk))
        return item, pk

    yield make
    for item, pk in made:
        hr_api.delete(f"{item.hr}/{pk}/delete/")  # refused once submitted: it stays in the test company


def _owner(record: dict) -> str:
    employee = record["employee"]
    return str(employee.get("employee_id") if isinstance(employee, dict) else employee)


def _assert_not_forged(record: dict, kind: str) -> None:
    assert record["status"] == "DRAFT", f"The employee set status {record['status']}"
    assert not record.get("approved_by"), f"The employee set approved_by {record['approved_by']}"
    for name in FORGED[kind]:
        if name != "status":
            assert float(record.get(name) or 0) == 0, f"The employee set {name} = {record[name]}"


@pytest.mark.api
@pytest.mark.security
@api_case("API-BORROW-B-001", "A new or edited request cannot approve itself", "Loan & Salary Advance",
          "Protected fields", f"POST/PATCH {PAY}/loan|salary-advances/employee/*",
          "The request stays a draft with no approver and no paid or recovered amount.", severity="Critical")
@pytest.mark.parametrize("kind", KINDS)
def test_employee_cannot_approve_their_own(draft, borrowers, hr_api, kind):
    me = borrowers[0]
    forged = {**FORGED[kind], "approved_by": me.employee_id}
    item, pk = draft(kind, **forged)
    _assert_not_forged(item.read(hr_api, pk), kind)

    ok(item.edit(me.api, item.own, pk, **forged), "Edit my own draft")
    record = item.read(hr_api, pk)
    _assert_not_forged(record, kind)
    assert record["remarks"] == "Edited"


@pytest.mark.api
@pytest.mark.security
@api_case("API-BORROW-B-002", "Another employee's draft cannot be edited, submitted or deleted",
          "Loan & Salary Advance", "Ownership", f"{PAY}/loan|salary-advances/employee/<id>/*",
          "Each is refused with Permission Denied and the draft is unchanged.", severity="Critical")
@pytest.mark.parametrize("kind", KINDS)
def test_colleague_cannot_touch_my_draft(draft, borrowers, hr_api, kind):
    me, colleague = borrowers
    item, pk = draft(kind)
    before = item.read(hr_api, pk)

    attempts = {
        "edit": item.edit(colleague.api, item.own, pk),
        "submit": colleague.api.post(f"{item.own}/{pk}/submit/"),
        "delete": colleague.api.delete(f"{item.own}/{pk}/delete/"),
    }
    for action, answer in attempts.items():
        assert answer.status_code in (400, 403, 404) and "Permission Denied" in answer.text, \
            f"Colleague's {action}: HTTP {answer.status_code} {answer.text[:300]}"

    after = item.read(hr_api, pk)
    assert (_owner(after), after["status"], after.get("remarks")) == \
        (me.employee_id, "DRAFT", before.get("remarks"))


@pytest.mark.api
@pytest.mark.security
@api_case("API-BORROW-B-003", "An edit by HR or the owner never changes who the request belongs to",
          "Loan & Salary Advance", "Ownership", f"{PAY}/loan|salary-advances/<id>/update/",
          "The employee stays the owner after the owner and HR edit it.", severity="High")
@pytest.mark.parametrize("kind", KINDS)
def test_owner_stays_after_edits(draft, borrowers, hr_api, kind):
    me, colleague = borrowers
    item, pk = draft(kind)

    ok(item.edit(me.api, item.own, pk, employee=colleague.employee_id), "Edit my own draft")
    assert _owner(item.read(hr_api, pk)) == me.employee_id, "The owner's edit moved the request"

    ok(item.edit(hr_api, item.hr, pk), "HR edits the draft")
    assert _owner(item.read(hr_api, pk)) == me.employee_id, "HR's edit moved the request"
    ok(item.edit(hr_api, item.hr, pk, employee=colleague.employee_id), "HR edits and names somebody else")
    assert _owner(item.read(hr_api, pk)) == me.employee_id, "Naming another employee moved the request"


@pytest.mark.api
@pytest.mark.security
@api_case("API-BORROW-B-004", "HR can submit for an employee, who stays the owner", "Loan & Salary Advance",
          "Ownership", f"POST {PAY}/loan|salary-advances/<id>/submit/",
          "The request is pending and still belongs to the employee.", severity="High")
@pytest.mark.parametrize("kind", KINDS)
def test_hr_submits_for_the_employee(draft, borrowers, approver, approvals, hr_api, kind):
    item, pk = draft(kind)
    # an active approver of its own: the company's earlier one may have been terminated by another flow
    answer = approvals.submit(TASKS[kind], lambda: hr_api.post(f"{item.hr}/{pk}/submit/"), approver)
    ok(answer, "HR submits for the employee")
    record = item.read(hr_api, pk)
    assert (_owner(record), record["status"]) == (borrowers[0].employee_id, "PENDING")
