"""
The test company and the people in it, one account per role.

`TestOrg` finds or creates a permanent company with its location, department and
designations. Companies cannot be deleted, so it is reused by every run; its name
does not start with `SQAFlow_`, so `core.cleanup` leaves it alone.

`People` creates employees the way HR does. The backend gives each one a login with
a default password that must be changed first; `hire` does that and returns a signed-in
client. Passwords are random and live only in memory. Everyone is deleted at the end.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Tuple

from .api_client import BackendApiClient
from .entities import BASE, ENTITIES

ORG_PREFIX = "SQT"
ORG_NAME = "SQA HRM Test Company"
PERMISSIONS = "/api/service_permission"
EMPLOYEES = "/api/employee/employee"
FIRST_NAME = "SQAFlow"  # marks an employee as ours, for the sweep after a crashed run
KEPT_NAME = "SQAKept"  # the permanent employee; the sweep must not match it

# HRM features whose screens the MD and the read-only user may open.
HR_FEATURES = (
    "analytics", "hr-analytics", "payroll-analytics", "employee", "employee-hierarchy",
    "attendance", "manual-attendance", "attendance-settings", "workshifts", "holiday", "overtime", "overtime-record", "overtime-type",
    "attendance-regularization", "attendance-reports", "leave-policy", "leave-balance",
    "leave-signatory-layers", "employee-leave-management", "hr-encashment", "leave-reports",
    "employee-resignation-management", "employee-termination-management",
    "company-resignation-policy-settings", "company-termination-policy-settings",
    "mess-fooding-management", "mess-fooding-config", "payroll-run-management", "payroll-record-management",
    "payroll-disbursement", "pay-period", "payroll-group", "salary-grade", "salary-structures",
    "employee-salary-structures", "bonus-types", "bonus-records", "hr-salary-appraisal",
    "employee-salary-increment-management", "company-salary-appraisal-settings",
    "employee-investment-management", "loan-types", "loan-management", "loan-settings", "loan-repayments",
    "loan-reports", "salary-advance-management", "salary-advance-settings",
    "industry", "company", "company-location", "company-department", "designation",
)

# What an employee's own "My ..." pages need.
SELF_SERVICE_FEATURES = (
    "my-attendance-report", "attendance-regularization-request", "my-leave-requests", "leave-balance",
    "employee-encashment", "employee-working-location-transfer-request", "employee-resignation-request",
    "employee-salary-increment-request", "employee-investment-request", "my-loans", "loan-calculator",
    "my-advances", "my-early-payouts", "my-payroll-payment-collection",
)
SELF_SERVICE_ACTIONS = ("view", "create", "update", "submit", "cancel")
SELF_SERVICE_ROLE = "SQA Self Service"
# what the ready-made roles lack: two names, so the HR of the onboarding test still has something it was not given
HR_ROLE = "SQA HR Access"
FULL_ROLE = "SQA Full Access"

# role -> actions granted on HR_FEATURES (None = all of them), on top of the default "General Employee" role
ROLE_ACTIONS: Dict[str, Optional[Tuple[str, ...]]] = {
    "employee": (),
    "manager": (),
    "readonly": ("view",),
    "md": ("view", "approve", "reject", "override", "audit-view", "audit-view-model"),
    "hr": None,  # every action on the HR screens
}
DESIGNATIONS = {"employee": "SQA Operator", "manager": "SQA Line Manager", "readonly": "SQA Auditor",
                "md": "SQA Managing Director", "hr": "SQA HR Manager"}
# Backend bug: location and designation codes are "ABC-<8 hex>-<company id>" in a 20-character column, so a
# company with an 8-digit id can only save names of 2 letters. Remove this when the column is widened.
SHORT_DESIGNATIONS = {"employee": "OP", "manager": "LM", "readonly": "AU", "md": "MD", "hr": "HR"}


@dataclass
class Person:
    role: str
    employee_id: str
    password: str
    api: BackendApiClient
    record: Dict[str, Any] = field(default_factory=dict)


def ok(resp, what: str, *codes: int) -> Any:
    assert resp.status_code in (codes or (200, 201)), f"{what}: HTTP {resp.status_code} {resp.text[:400]}"
    return resp.json() if resp.text else {}


class TestOrg:
    __test__ = False  # not a pytest class

    def __init__(self, hr: BackendApiClient, hr_username: str, name: str = ORG_NAME, prefix: str = ORG_PREFIX):
        self.hr, self.name, self.prefix = hr, name, prefix
        self.company = self._company()
        short = len(str(self.company["id"])) > 7
        head_office, self.branch_name = ("HQ", "BR") if short else ("SQA Head Office", "SQA Branch Office")
        titles = SHORT_DESIGNATIONS if short else DESIGNATIONS
        self.location = self._child("company_location", head_office, {
            "short_name": "SQAHO", "location_type": "HQ", "location_id_prefix": "1",
            "address_line1": "House 1, Road 1, Gulshan", "city": "Dhaka", "country": "BD", "is_active": True,
        })
        self.give_access(hr_username)
        self.department_type = self._child("company_department_type", "SQA General", {})
        self.department = self._child("company_department", "SQA Operations", {
            "department_type": [self.department_type["id"]], "location": self.location["id"]})
        self.designations = {
            role: self._child("designation", title, {"designation_weight": weight})
            for weight, (role, title) in enumerate(titles.items(), start=1)
        }

    def _company(self) -> Dict[str, Any]:
        listed = ok(self.hr.get(f"{BASE}/company/fetch-all/", params={"page_size": 100, "search": self.name}), "Companies")
        found = min((c for c in listed["results"] if c["name"] == self.name and c.get("status") == "ACTIVE"),
                    key=lambda c: c["id"], default=None)
        return found or ok(self.hr.post(f"{BASE}/company/create/", json_body={
            "name": self.name, "short_name": self.prefix, "employee_id_prefix": self.prefix,
            "company_type": "LLC", "status": "ACTIVE"}), "Create the company")

    def _child(self, key: str, name: str, extra: Dict[str, Any]) -> Dict[str, Any]:
        entity = ENTITIES[key]
        params = {"company_id": self.company["id"], "page_size": 100, "paginated": "true"}
        listed = ok(self.hr.get(f"{entity.api}/fetch-all/", params=params), f"List {entity.path}")
        found = next((r for r in listed["results"] if r[entity.name_field] == name), None)
        return found or ok(self.hr.post(f"{entity.api}/create/", json_body={
            "company": self.company["id"], entity.name_field: name, **extra}), f"Create {entity.path}")

    def give_access(self, username: str) -> None:
        """Adds to the account's companies; what it already had stays."""
        scope = ok(self.hr.get(f"{PERMISSIONS}/user-extended-permission/by-user/{username}/"), "Read company access")
        companies = {c for row in scope for c in row["companies"]}
        locations = {x for row in scope for x in row["locations"]}
        if self.company["id"] in companies and self.location["id"] in locations:
            return
        ok(self.hr.post(f"{PERMISSIONS}/user-extended-permission/assign/", json_body={
            "user_id": username, "company_ids": [self.company["id"]], "location_ids": [self.location["id"]],
        }), "Give the HR account access to the test company")


class People:
    def __init__(self, hr: BackendApiClient, org: TestOrg):
        self.hr, self.org = hr, org
        self.log: List[str] = []
        self._hired: List[str] = []
        self._permission_ids: Optional[Dict[Tuple[str, str], int]] = None

    def create(self, role: str = "employee", **overrides: Any) -> Dict[str, Any]:
        """HR creates the employee. Their login still has the default password."""
        place = self.org.location["id"]
        for _attempt in range(5):  # a random ID can belong to an employee an earlier run could not delete
            employee_id = f"{self.org.prefix}{secrets.randbelow(90000) + 10000}"
            body = {
                "employee_id": employee_id, "employee_first_name": FIRST_NAME, "employee_last_name": role.title(),
                "employee_company": self.org.company["id"], "employee_department": self.org.department["id"],
                "employee_designation": self.org.designations[role]["id"],
                "employee_appointment_location": place, "employee_working_location": place,
                "employee_salary_location": place, "employee_status": "Active",
                "employee_hiring_date": "2026-01-01", "employee_joining_date": "2026-01-01", **overrides,
            }
            resp = self.hr.post(f"{EMPLOYEES}/create-basic-information/", json_body=body)
            if "Employee ID already exists" not in resp.text or "employee_id" in overrides:
                break
        record = ok(resp, f"Create the {role}")
        employee_id = body["employee_id"]
        self._hired.append(employee_id)
        return {**record, "employee_id": employee_id}

    def default_password(self, employee_id: str) -> str:
        """The backend's rule: the company's employee ID prefix, "@", the employee ID."""
        return f"{self.org.company.get('employee_id_prefix') or self.org.prefix}@{employee_id}"

    def hire(self, role: str = "employee", **overrides: Any) -> Person:
        """An employee whose password is changed, with the role's permissions, signed in."""
        record = self.create(role, **overrides)
        employee_id, password = record["employee_id"], f"Sq!{secrets.token_urlsafe(12)}7a"
        client = BackendApiClient(self.hr.base_url, timeout=self.hr.timeout)
        first = client.login(employee_id, self.default_password(employee_id))
        assert first.status_code == 200 and first.json().get("password_change_required"), \
            f"First login did not ask for a new password: HTTP {first.status_code} {first.text[:300]}"
        ok(client.post("/api/auth/change-password/", auth=False, json_body={
            "current_password": self.default_password(employee_id), "new_password": password,
            "confirm_new_password": password}, headers={"Authorization": f"Bearer {first.json()['access']}"}),
            "Change the first password")
        if ROLE_ACTIONS[role] != ():
            self.grant(employee_id, HR_FEATURES, ROLE_ACTIONS[role])
        ok(client.stay_signed_in(employee_id, password), f"Sign in as the {role}")
        return Person(role, employee_id, password, client, record)

    def self_service(self) -> Person:
        """Who files the self-service requests: with FLOW_OWN_COMPANY=1 the employee HR added to the
        tests' company (FLOW_EMPLOYEE_* in `.env`, never cleaned up), otherwise a new hire."""
        username, password = os.getenv("FLOW_EMPLOYEE_USERNAME", ""), os.getenv("FLOW_EMPLOYEE_PASSWORD", "")
        if os.getenv("FLOW_OWN_COMPANY") != "1" or not username:
            return self.hire("employee")
        client = BackendApiClient(self.hr.base_url, timeout=self.hr.timeout)
        ok(client.stay_signed_in(username, password), "Sign in as the employee from .env")
        return Person("employee", username, password, client, {"employee_id": username})

    def kept(self, secret: str) -> Person:
        """The one permanent employee, for flows that need history a new hire cannot have (nightly
        attendance, earned leave, an approved payroll). Created once and never cleaned up; the
        password is derived from `secret` (HR's), so there is nothing new to store."""
        found = ok(self.hr.get(f"{EMPLOYEES}/fetch-employees/", params={
            "company_id": self.org.company["id"], "search": KEPT_NAME, "page_size": 20}), "Find the kept employee")
        record = next((e for e in found["results"] if e["employee_full_name"].split()[:1] == [KEPT_NAME]), None)
        if record is None:
            record = self.create("employee", employee_first_name=KEPT_NAME)
            self.forget(record["employee_id"])
        employee_id = record["employee_id"]
        password = "Sq!" + hmac.new(secret.encode(), employee_id.encode(), hashlib.sha256).hexdigest()[:20] + "7a"
        client = BackendApiClient(self.hr.base_url, timeout=self.hr.timeout)
        first = client.login(employee_id, self.default_password(employee_id))
        if first.status_code == 200 and first.json().get("password_change_required"):
            ok(client.post("/api/auth/change-password/", auth=False, json_body={
                "current_password": self.default_password(employee_id), "new_password": password,
                "confirm_new_password": password}, headers={"Authorization": f"Bearer {first.json()['access']}"}),
                "Set the kept employee's password")
        ok(client.stay_signed_in(employee_id, password), "Sign in as the kept employee")
        return Person("employee", employee_id, password, client, record)

    def permission_ids(self) -> Dict[Tuple[str, str], int]:
        """Every permission as (feature, action). Where the permission list is not served (staging),
        they are read from what the roles hold."""
        if self._permission_ids is None:
            listed = self.hr.get(f"{PERMISSIONS}/permission/fetch-all/")
            if listed.status_code != 404:
                rows = ok(listed, "Permissions")
            else:
                roles = ok(self.hr.get(f"{PERMISSIONS}/role/fetch-all/"), "Roles")
                rows = [row for role in (roles["results"] if isinstance(roles, dict) else roles)
                        for row in ok(self.hr.get(f"{PERMISSIONS}/role/{role['id']}/permissions/"),
                                      "Role permissions")["permissions"]]
            self._permission_ids = {_permission_key(r): r["id"] for r in rows}
        return self._permission_ids

    def grant_everything(self, employee_id: str) -> None:
        listed = {feature for feature, _action in self.permission_ids()}
        self.grant(employee_id, listed | set(HR_FEATURES) | set(SELF_SERVICE_FEATURES), None)

    def grant(self, employee_id: str, features: Iterable[str], actions: Optional[Iterable[str]]) -> None:
        """`actions=None` grants every action the features have."""
        features = tuple(features)
        wanted = set(features)
        ids = [pk for (feature, action), pk in self.permission_ids().items()
               if feature in wanted and (actions is None or action in actions)]
        # staging lists only what some role holds, so there an empty list still goes on to grant by name
        given = self.hr.post(f"{PERMISSIONS}/user-permission/assign/", json_body={
            "user_id": employee_id, "permission_ids": ids, "permission_type": "GRANT", "reason": "SQA flow tests",
        })
        if given.status_code != 404:
            ok(given, f"Grant permissions to {employee_id}")
            return
        # staging serves no single grants, only roles
        names = tuple(actions) if actions is not None else tuple(sorted({a for _f, a in self.permission_ids()}))
        pairs = [(feature, action) for feature in sorted(wanted) for action in names]
        if actions is None:  # the two roles, then whatever they lack
            self._add_role(employee_id, actions)
            self._add_own_role(employee_id, pairs, HR_ROLE if features == HR_FEATURES else FULL_ROLE,
                               ("Company Admin", "HR Manager", "General Employee"))
        elif "approve" in names:
            self._add_role(employee_id, actions)
        else:
            self._add_own_role(employee_id, pairs, SELF_SERVICE_ROLE, ("General Employee",))

    def _add_role(self, employee_id: str, actions: Optional[Iterable[str]]) -> None:
        """An approver gets the ready-made HR Manager; "everything" also gets Company Admin."""
        names = ("Company Admin", "HR Manager") if actions is None else ("HR Manager",)
        roles = self._roles()
        assert all(n in roles for n in names), f"This server lacks one of the roles {names}."
        self._add_roles(employee_id, [roles[n] for n in names], f"Give {employee_id} {names}")

    def _add_own_role(self, employee_id: str, pairs: List[Tuple[str, str]], name: str, base: Iterable[str]) -> None:
        """What the ready-made roles in `base` lack goes on a role of the tests' own. Pairs the server does
        not have come back as "not_grantable" and are ignored."""
        roles = self._roles()
        held = {key for n in base if n in roles for key in self._held(roles[n]).values()}
        missing = [{"feature": feature, "action": action} for feature, action in pairs if (feature, action) not in held]
        role = roles.get(name)
        if role is None:
            made = ok(self.hr.post(f"{PERMISSIONS}/role/create/", json_body={
                "name": name, "description": "Access used by the SQA tests."}), "Create the role")
            role = made.get("data", made)["id"]
        if missing:
            ok(self.hr.post(f"{PERMISSIONS}/role-permission/set-matrix/", json_body={
                "role_id": role, "grants": missing, "revokes": []}), f"Set what {name} holds")
        self._add_roles(employee_id, [role], f"Give {employee_id} {name}")

    def role_beyond(self, employee_id: str, features: Iterable[str]) -> Tuple[int, List[str]]:
        """A role holding something this person was not given (not one of `features`), and what that is."""
        roles = self._roles()
        mine = ok(self.hr.get(f"{PERMISSIONS}/user-role/by-user/{employee_id}/"), "The account's roles")
        held = {pk for row in mine for role in row["role"] for pk in self._held(role)}
        given, found = set(features), []
        for name, role in roles.items():
            extra = [key for pk, key in self._held(role).items() if pk not in held and key[0] not in given]
            if extra:  # a role adding more than "view" first: parents of a given screen are view-only
                found.append((all(action == "view" for _f, action in extra), len(extra), name, role, extra))
        assert found, f"No role holds more than {employee_id} already has."
        *_, role, extra = min(found)
        return role, [f"{feature}:{action}" for feature, action in extra]

    def _roles(self) -> Dict[str, int]:
        listed = ok(self.hr.get(f"{PERMISSIONS}/role/fetch-all/"), "Roles")
        return {r["name"]: r["id"] for r in (listed["results"] if isinstance(listed, dict) else listed)}

    def _held(self, role_id: int) -> Dict[int, Tuple[str, str]]:
        rows = ok(self.hr.get(f"{PERMISSIONS}/role/{role_id}/permissions/"), "Role permissions")["permissions"]
        return {r["id"]: _permission_key(r) for r in rows}

    def _add_roles(self, employee_id: str, role_ids: List[int], what: str) -> None:
        ok(self.hr.post(f"{PERMISSIONS}/user-role/add-roles/", json_body={
            "user_id": employee_id, "role_ids": role_ids}), what)

    def forget(self, employee_id: str) -> None:
        """The test deleted this employee itself; the end-of-run cleanup need not."""
        if employee_id in self._hired:
            self._hired.remove(employee_id)

    def cleanup(self, keep_data: bool = False) -> List[str]:
        if keep_data:
            self.log.append(f"Cleanup skipped (--keep-data): {len(self._hired)} employee(s) left.")
            return self.log
        for employee_id in reversed(self._hired):
            resp = self.hr.delete(f"{EMPLOYEES}/{employee_id}/delete/")
            outcome = "ok" if resp.status_code < 300 else f"FAILED {resp.text[:200]}"
            self.log.append(f"DELETE employee {employee_id} -> HTTP {resp.status_code} {outcome}")
        self._hired.clear()
        return self.log


def _permission_key(row: Dict[str, Any]) -> Tuple[str, str]:
    name = row.get("permission_name") or ""
    if ":" in name:  # how a role lists what it holds
        feature, _, action = name.partition(":")
        return feature, action
    feature = row.get("feature_name") or (row.get("feature_detail") or row.get("feature") or {}).get("name")
    action = row.get("action_name") or (row.get("action_detail") or row.get("action") or {}).get("name")
    return str(feature), str(action)
