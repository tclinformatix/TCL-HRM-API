"""
Remove test records left on a backend by a run that crashed before cleaning up.

    python -m core.cleanup            # list what would be removed
    python -m core.cleanup --apply    # remove it

Only records whose name starts with `SQAFlow_` are touched. Do not run it while
a test run is in progress. Companies cannot be deleted, so they are set INACTIVE.
Employees of the test company whose first name is `SQAFlow` are deleted with their logins.
Employee ID settings carry no name: they are removed from `SQAFlow_` companies, or
when this machine's journal says a run created them (`reports/nameless_records.txt`).
A CI runner loses that journal with the job.
"""

from __future__ import annotations

import argparse
import os
import sys

from .api_client import BackendApiClient
from .config import FLOW_TESTS_ROOT, account, assert_safe_target  # noqa: F401  (loads .env)
from .entities import ENTITIES, FIXTURE_COMPANY, JOURNAL, PREFIX
from .people import EMPLOYEES, FIRST_NAME, ORG_NAME

# Children before parents.
ORDER = (
    "company_relationship", "employee_id_settings", "designation", "company_department",
    "company_location", "company_department_type", "company_group", "industry",
)


def _name_of(value) -> str:
    if isinstance(value, dict):
        return str(value.get("name") or "")
    return str(value or "")


def _journaled(api) -> set:
    """(path, id) pairs this machine created on this backend."""
    if not JOURNAL.exists():
        return set()
    rows = (line.split() for line in JOURNAL.read_text(encoding="utf-8").splitlines())
    return {(path, int(rid)) for base, path, rid in rows if base == api.base_url}


def _is_ours(key, record, company, journal) -> bool:
    entity = ENTITIES[key]
    if (entity.path, record["id"]) in journal:
        return True
    if key == "employee_id_settings":
        return company["name"].startswith(PREFIX)
    if key == "company_relationship":
        names = [_name_of(record.get(f"{side}_company_name") or record.get(f"{side}_company"))
                 for side in ("from", "to")]
        return any(n.startswith(PREFIX) for n in names)
    return str(record.get(entity.name_field, "")).startswith(PREFIX)


def _list(api, entity, company_id=None):
    params = {"page_size": 100}
    if company_id:
        params["company_id"] = company_id
    if entity.key == "designation":
        params["paginated"] = "true"
    page = 1
    while True:
        resp = api.get(f"{entity.api}/fetch-all/", params={**params, "page": page})
        if resp.status_code != 200:
            return
        body = resp.json()
        yield from body.get("results", [])
        if page >= body.get("total_pages", 1):
            return
        page += 1


def _sweep_employees(api, company_id, apply: bool) -> int:
    ids, page = [], 1
    while True:
        resp = api.get(f"{EMPLOYEES}/fetch-employees/", params={"company_id": company_id, "page_size": 100, "page": page})
        assert resp.status_code == 200, f"List employees: HTTP {resp.status_code} {resp.text[:200]}"
        body = resp.json()
        ids += [e["employee_id"] for e in body["results"] if e["employee_full_name"].split()[:1] == [FIRST_NAME]]
        if page >= body["total_pages"]:
            break
        page += 1
    for employee_id in ids:
        line = f"employee {employee_id}"
        if apply:
            resp = api.delete(f"{EMPLOYEES}/{employee_id}/delete/")
            # an employee with an approved request cannot be deleted; say why instead of only the status
            line += f" -> HTTP {resp.status_code}" + ("" if resp.status_code < 300 else f" {resp.text[:160]}")
        print(line)
    return len(ids)


def sweep(api: BackendApiClient, apply: bool) -> int:
    companies = list(_list(api, ENTITIES["company"]))
    journal = _journaled(api)
    found = sum(_sweep_employees(api, c["id"], apply) for c in companies if c["name"] in (ORG_NAME, FIXTURE_COMPANY) and c.get("status") == "ACTIVE")
    for key in ORDER:
        entity = ENTITIES[key]
        scopes = companies if entity.company_scoped else [{"id": None, "name": ""}]
        records = [r for c in scopes for r in _list(api, entity, c["id"]) if _is_ours(key, r, c, journal)]
        for record in records:
            found += 1
            line = f"{entity.path} #{record['id']}"
            if apply:
                url = f"{entity.api}/{record['id']}/delete/"
                line += f" -> HTTP {api.delete(url).status_code}"
            print(line)
    for company in companies:
        name = company["name"]
        if name.startswith(PREFIX) and name != FIXTURE_COMPANY and company.get("status") != "INACTIVE":
            found += 1
            line = f"company #{company['id']} {name} -> INACTIVE"
            if apply:
                resp = api.patch(f"{ENTITIES['company'].api}/{company['id']}/update/",
                                 json_body={"status": "INACTIVE", "industries": []})
                line += f" HTTP {resp.status_code}"
            print(line)
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="remove, instead of only listing")
    args = parser.parse_args()
    backend = os.getenv("FLOW_BACKEND_URL", "http://127.0.0.1:8000")
    assert_safe_target(backend)
    api = BackendApiClient(backend, timeout=60)
    resp = api.login(*account("HR"))
    if resp.status_code != 200:
        print(f"Login to {backend} failed: HTTP {resp.status_code} {resp.text[:200]}")
        return 1
    count = sweep(api, args.apply)
    print(f"{count} leftover record(s) {'processed' if args.apply else 'found (use --apply to remove)'}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
