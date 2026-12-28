"""
One company of the tests' own, with its HR account and an ordinary employee (FLOW_OWN_COMPANY=1).

A flow run that includes the onboarding test starts a new company, "SQAFlow Test <date> V<n>": the admin account (FLOW_ADMIN_*) creates
it with its HR user, HR creates the employee, and all of them are written into `.env`. Every other run (smoke,
one flow folder, `--lf`) signs in with what `.env` has. FLOW_NEW_COMPANY=0 keeps the same company for full
runs too. The FLOW_ADMIN_* lines are never written.

Companies cannot be deleted through the application: ask before using this on a server whose data is kept.
"""

from __future__ import annotations

import os
import re
from datetime import date
from pathlib import Path
from typing import Dict

from .api_client import BackendApiClient
from .config import FLOW_TESTS_ROOT, account, writes_allowed
from .entities import BASE
from .people import SELF_SERVICE_ACTIONS, SELF_SERVICE_FEATURES, People, TestOrg, ok

ENV_FILE = FLOW_TESTS_ROOT / ".env"
COMPANY_NAME = "SQAFlow Test"


def save_env(values: Dict[str, str], path: Path = ENV_FILE) -> None:
    """Puts each value where its key already is in `.env` (even if commented out), else at the end."""
    text = path.read_bytes().decode("utf-8") if path.exists() else ""
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.replace("\r\n", "\n").rstrip("\n").split("\n")
    for key, value in values.items():
        active = [i for i, line in enumerate(lines) if re.match(rf"\s*{key}=", line)]
        where = active or [i for i, line in enumerate(lines) if re.match(rf"\s*#\s*{key}=", line)][:1]
        for i in where:
            lines[i] = f"{key}={value}"
        if not where:
            lines.append(f"{key}={value}")
        os.environ[key] = value
    path.write_bytes((newline.join(lines) + newline).encode("utf-8"))


def _signs_in(url: str, username: str, password: str) -> bool:
    return BackendApiClient(url, timeout=60).login(username, password).status_code == 200


def ensure(config, new_company: bool = False) -> None:
    """Points `config` at the tests' own company, creating whatever is still missing, in order:
    the admin makes the company and HR, then HR signs in and hires the employee. Each step is written to
    `.env` as soon as it succeeds, so a run that stops halfway carries on from there.

    new_company=True leaves the company in `.env` behind and makes all three again."""
    url = config.backend_url
    hr, employee = account("HR"), (os.getenv("FLOW_EMPLOYEE_USERNAME", ""), os.getenv("FLOW_EMPLOYEE_PASSWORD", ""))
    new_company = new_company and writes_allowed(url)
    has_hr = not new_company and os.getenv("FLOW_ORG_NAME") and hr[0] != account("ADMIN")[0] and _signs_in(url, *hr)
    has_employee = has_hr and employee[0] and _signs_in(url, *employee)
    if not has_employee:
        if not writes_allowed(url):
            return  # a read-only run uses what `.env` has
        if not has_hr:
            hr = _admin_adds_hr(url, new_company)
        employee = _hr_adds_employee(url, hr)
    config.username, config.password = hr
    config.employee_username, config.employee_password = employee
    os.environ.setdefault("FLOW_AUTO_SETUP", "1")  # build missing setup instead of skipping


def _next_version(admin: BackendApiClient) -> int:
    """One more than the highest "V<n>" any of the tests' companies already carries."""
    found, page = [0], 1
    while True:
        listed = ok(admin.get(f"{BASE}/company/fetch-all/", params={
            "search": COMPANY_NAME, "page": page, "page_size": 100}), "Companies")
        found += [int(m.group(1)) for c in listed["results"]
                  if (m := re.fullmatch(rf"{COMPANY_NAME} .* V(\d+)", c["name"]))]
        if not listed.get("next"):
            return max(found) + 1
        page += 1


def _admin_adds_hr(url: str, new_company: bool = False) -> tuple:
    username, password = account("ADMIN")
    assert username and password, "Set FLOW_ADMIN_USERNAME and FLOW_ADMIN_PASSWORD: they create the company."
    admin = BackendApiClient(url, timeout=60)
    ok(admin.stay_signed_in(username, password), "Admin sign-in")
    name, prefix = ("", "") if new_company else (os.getenv("FLOW_ORG_NAME", ""), os.getenv("FLOW_ORG_PREFIX", ""))
    if not (name and prefix):
        version = _next_version(admin)
        name = f"{COMPANY_NAME} {date.today():%d %b %Y} V{version}"
        prefix = f"SQV{version}"  # employee IDs then show which run made them, e.g. SQV312345
    org = TestOrg(admin, username, name=name, prefix=prefix)
    # The accounts of an earlier company are blanked with it, so `.env` never mixes two companies.
    save_env({"FLOW_ORG_NAME": name, "FLOW_ORG_PREFIX": prefix, "FLOW_COMPANY_ID": str(org.company["id"]),
              "FLOW_HR_USERNAME": "", "FLOW_HR_PASSWORD": "",
              "FLOW_EMPLOYEE_USERNAME": "", "FLOW_EMPLOYEE_PASSWORD": ""})

    staff = People(admin, org)  # never cleaned up: later runs sign in with this account
    hr = staff.hire("hr", employee_first_name="SQAHr")
    staff.grant_everything(hr.employee_id)
    org.give_access(hr.employee_id)
    save_env({"FLOW_HR_USERNAME": hr.employee_id, "FLOW_HR_PASSWORD": hr.password})
    return hr.employee_id, hr.password


def _hr_adds_employee(url: str, hr: tuple) -> tuple:
    client = BackendApiClient(url, timeout=60)
    ok(client.stay_signed_in(*hr), "HR sign-in")
    org = TestOrg(client, hr[0], name=os.environ["FLOW_ORG_NAME"], prefix=os.environ["FLOW_ORG_PREFIX"])
    staff = People(client, org)
    person = staff.hire("employee", employee_first_name="SQAStaff")  # kept, for self-service
    staff.grant(person.employee_id, SELF_SERVICE_FEATURES, SELF_SERVICE_ACTIONS)
    save_env({"FLOW_EMPLOYEE_USERNAME": person.employee_id, "FLOW_EMPLOYEE_PASSWORD": person.password})
    return person.employee_id, person.password
