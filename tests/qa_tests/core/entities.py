"""
The Business & Company entities: how to create, update and remove each one
through the API, and what each depends on.

`Factory` creates prerequisites on demand, so every test runs on its own, and
removes only what it created, in reverse order.

Records are created inside the test account's OWN company (or FLOW_COMPANY_ID):
for a non-superuser, history and several lists are limited to the companies in
its grant, and a company created during the run is not in it. One inactive-safe
"fixture" company is reused as the other side of a relationship, because the
backend does not allow companies to be deleted.
"""

from __future__ import annotations

import os
import re
import secrets
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple

import pytest

from .api_client import BackendApiClient
from .config import FLOW_TESTS_ROOT

PREFIX = "SQAFlow_"
FIXTURE_COMPANY = f"{PREFIX}Fixture Co B"
BASE = "/api/business_company"
# Ids of nameless records, so `core.cleanup` can find them after a crashed run.
JOURNAL = FLOW_TESTS_ROOT / ".cleanup" / "nameless_records.txt"


@dataclass(frozen=True)
class Entity:
    key: str                      # key in core.contract_registry.CONTRACTS
    path: str                     # API path segment
    payload: Callable[["Factory", str], Dict[str, Any]]
    update: Tuple[str, Any]       # (field, new value) for the edit test
    name_field: Optional[str] = "name"
    company_scoped: bool = False  # fetch-all requires ?company_id=
    deletable: bool = True
    detail: Optional[str] = None  # "details" | "detail" | None
    one_per_run: bool = False  # the backend allows only one per company (or company pair)

    @property
    def api(self) -> str:
        return f"{BASE}/{self.path}"


def _location(f: "Factory", tag: str) -> Dict[str, Any]:
    return {
        "company": f.company()["id"], "name": f"{PREFIX}Loc {tag}", "short_name": f"L{tag[:5]}",
        "location_type": "HQ", "location_id_prefix": "101", "address_line1": "House 12, Road 5, Gulshan",
        "city": "Dhaka", "country": "BD", "is_active": True,
    }


ENTITIES: Dict[str, Entity] = {
    e.key: e
    for e in (
        Entity("industry", "industry",
               lambda f, t: {"name": f"{PREFIX}Industry {t}", "industry_type": "IT", "description": "flow test"},
               update=("description", "edited by flow test")),
        Entity("company_group", "company-group",
               lambda f, t: {"name": f"{PREFIX}Group {t}", "description": "flow test"},
               update=("description", "edited by flow test"), detail="detail"),
        Entity("company", "company",
               lambda f, t: {"name": f"{PREFIX}Company {t}", "short_name": f"S{t}", "employee_id_prefix": t,
                             "company_type": "LLC", "status": "ACTIVE"},
               update=("legal_name", f"{PREFIX}Legal Name"), deletable=False, detail="details"),
        Entity("company_location", "company-location", _location,
               update=("short_name", "EDITED"), company_scoped=True, detail="details"),
        Entity("company_department_type", "company-department-type",
               lambda f, t: {"company": f.company()["id"], "department_type": f"{PREFIX}Type {t}",
                             "description": "flow test"},
               update=("description", "edited by flow test"), name_field="department_type", company_scoped=True),
        Entity("company_department", "company-department",
               lambda f, t: {"company": f.company()["id"], "name": f"{PREFIX}Dept {t}",
                             "department_type": [f.parent("company_department_type")["id"]],
                             "description": "flow test"},
               update=("description", "edited by flow test"), company_scoped=True, detail="details"),
        Entity("designation", "company-designation",
               lambda f, t: {"company": f.company()["id"], "title": f"{PREFIX}Title {t}", "designation_weight": 5},
               update=("description", "edited by flow test"), name_field="title", company_scoped=True,
               detail="details"),
        Entity("employee_id_settings", "company-employee-id-settings",
               lambda f, t: {"company": f.company_without_id_settings()["id"], "id_length": 4, "starting_number": 1},
               update=("starting_number", 7), name_field=None, company_scoped=True, detail="details",
               one_per_run=True),
        Entity("company_relationship", "company-relationship",
               lambda f, t: {"from_company": f.company()["id"], "to_company": f.other_company()["id"],
                             "relationship_type": "PARTNER", "description": "flow test"},
               update=("description", "edited by flow test"), name_field=None, detail="details",
               one_per_run=True),
    )
}


def tag() -> str:
    return secrets.token_hex(3).upper()


def required_fields(api: BackendApiClient, entity: Entity) -> List[str]:
    """Ask the live backend which fields it requires, by submitting nothing."""
    resp = api.post(f"{entity.api}/create/", json_body={})
    assert resp.status_code == 400, f"Empty create on {entity.path} returned HTTP {resp.status_code}, not 400."
    return sorted(set(re.findall(r"(\w+): This field is required", resp.text)))


class Factory:
    def __init__(self, api: BackendApiClient):
        self.api = api
        self.log: List[str] = []
        self._created: List[Tuple[Entity, int]] = []
        self._parents: Dict[str, Dict[str, Any]] = {}
        self._company: Optional[Dict[str, Any]] = None
        self._free_company: Optional[Dict[str, Any]] = None
        self._other_company: Optional[Dict[str, Any]] = None

    # -- lookups ------------------------------------------------------------

    def list_params(self, entity: Entity, company_id: Optional[int] = None, **extra: Any) -> Dict[str, Any]:
        params: Dict[str, Any] = {"page": 1, "page_size": 100, **extra}
        if entity.company_scoped:
            params["company_id"] = company_id or self.company()["id"]
        if entity.key == "designation":
            params["paginated"] = "true"
        return params

    def find(self, entity: Entity, record_id: int, search: str = "",
             company_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
        extra = {"search": search} if search else {}
        resp = self.api.get(f"{entity.api}/fetch-all/", params=self.list_params(entity, company_id, **extra))
        assert resp.status_code == 200, f"fetch-all {entity.path}: HTTP {resp.status_code} {resp.text[:300]}"
        results = self.api.assert_paginated_envelope(resp.json(), context=entity.path)
        return next((r for r in results if r.get("id") == record_id), None)

    # -- creation -----------------------------------------------------------

    def company(self) -> Dict[str, Any]:
        """The company records are created in: inside the test account's grant."""
        if self._company is None:
            wanted = os.getenv("FLOW_COMPANY_ID")
            if not wanted:
                wanted = self.api.own_details().get("company_id")
            assert wanted, "The test account has no company. Set FLOW_COMPANY_ID."
            resp = self.api.get(f"{BASE}/company/{int(wanted)}/details/")
            assert resp.status_code == 200, f"Company {wanted} is not readable: HTTP {resp.status_code}"
            self._company = resp.json()
        return self._company

    def all_companies(self, **params: Any) -> List[Dict[str, Any]]:
        """Every company the account may list, across all pages."""
        found, page = [], 1
        while True:
            resp = self.api.get(f"{BASE}/company/fetch-all/", params={"page_size": 100, "page": page, **params})
            assert resp.status_code == 200, f"Company list failed: HTTP {resp.status_code}"
            body = resp.json()
            found += body["results"]
            if page >= body["total_pages"]:
                return found
            page += 1

    def in_grant(self, company_id: int) -> bool:
        """Audit history is served only for companies the caller has been granted."""
        return self.api.get(f"{BASE}/company/{company_id}/history/").status_code == 200

    def offered_location(self) -> Dict[str, Any]:
        """
        A location the department form offers. The form lists only locations the
        account has access to, which a location created during the run is not.
        """
        resp = self.api.get(f"{BASE}/company-department/utils/",
                            params={"company_id": self.company()["id"], "location": "true"})
        assert resp.status_code == 200, f"Department options: HTTP {resp.status_code} {resp.text[:300]}"
        rows = resp.json()["locations"]["results"]
        if not rows:
            pytest.skip("The account has access to no location of its company.")
        return rows[0]

    def company_without_id_settings(self) -> Dict[str, Any]:
        """Settings are one per company. Existing ones are never touched."""
        if self._free_company is None:
            for company in self.all_companies():
                if company.get("status") != "ACTIVE" or not self.in_grant(company["id"]):
                    continue
                resp = self.api.get(f"{BASE}/company-employee-id-settings/fetch-all/",
                                    params={"company_id": company["id"]})
                if resp.status_code == 200 and resp.json().get("count") == 0:
                    self._free_company = company
                    break
            else:
                pytest.skip("Every granted company already has Employee ID settings.")
        return self._free_company

    def other_company(self) -> Dict[str, Any]:
        """A second company for relationships; reused across runs."""
        if self._other_company is None:
            copies = [c for c in self.all_companies(search=FIXTURE_COMPANY)
                      if c["name"] == FIXTURE_COMPANY and c.get("status") == "ACTIVE"]
            found = min(copies, key=lambda c: c["id"], default=None)
            if found is None:
                created = self.api.post(f"{BASE}/company/create/", json_body={
                    "name": FIXTURE_COMPANY, "short_name": "SQAFXB", "employee_id_prefix": "SQAFXB",
                    "company_type": "LLC", "status": "ACTIVE",
                })
                assert created.status_code in (200, 201), f"Fixture company: {created.status_code} {created.text[:300]}"
                found = created.json()
            self._other_company = found
        return self._other_company

    def parent(self, key: str) -> Dict[str, Any]:
        """One shared prerequisite record per run."""
        if key not in self._parents:
            self._parents[key] = self.create(key)
        return self._parents[key]

    def recycle_company(self, payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Companies cannot be deleted, so a new one every run would pile up (170+ on staging so far).
        Instead, take an archived `SQAFlow_Company ...` left by an earlier run, rename it and make it ACTIVE.
        Cleanup archives it again. The pool therefore stays as small as the most companies one run needs.
        Returns None when there is none to reuse (the caller creates one)."""
        pool = [c for c in self.all_companies(search=f"{PREFIX}Company ")
                if c["name"].startswith(f"{PREFIX}Company ") and c.get("status") == "INACTIVE"]
        for old in sorted(pool, key=lambda c: c["id"]):
            resp = self.api.patch(f"{BASE}/company/{old['id']}/update/",
                                  json_body={**payload, "industries": []})
            if resp.status_code < 300:
                return resp.json() if resp.text else {**old, **payload}
        return None

    def create(self, key: str) -> Dict[str, Any]:
        entity = ENTITIES[key]
        self.release(key)
        if key == "company" and os.getenv("FLOW_CREATE_COMPANIES") != "1":
            recycled = self.recycle_company(entity.payload(self, tag()))
            if recycled is not None and recycled.get("id"):
                self.track(key, recycled["id"])
                return recycled
        resp = self.api.post(f"{entity.api}/create/", json_body=entity.payload(self, tag()))
        assert resp.status_code in (200, 201), f"Create {entity.path}: HTTP {resp.status_code} {resp.text[:400]}"
        body = resp.json()
        self.track(key, body["id"])
        return body

    def release(self, key: str) -> None:
        """
        Delete records of a one-per-company entity that THIS run made earlier, so
        the next test can create one. Records that existed before are never touched.
        """
        entity = ENTITIES[key]
        if not entity.one_per_run:
            return
        for tracked in [item for item in self._created if item[0] is entity]:
            resp = self.api.delete(f"{entity.api}/{tracked[1]}/delete/")
            assert resp.status_code < 300 or resp.status_code == 404, f"Release {entity.path}: HTTP {resp.status_code}"
            self._created.remove(tracked)

    def track(self, key: str, record_id: int) -> None:
        entity = ENTITIES[key]
        self._created.append((entity, int(record_id)))
        if not entity.name_field:
            JOURNAL.parent.mkdir(parents=True, exist_ok=True)
            with JOURNAL.open("a", encoding="utf-8") as journal:
                journal.write(f"{self.api.base_url} {entity.path} {int(record_id)}\n")

    def forget(self, key: str, record_id: int) -> None:
        self._created.remove((ENTITIES[key], int(record_id)))

    # -- removal ------------------------------------------------------------

    def cleanup(self, keep_data: bool = False) -> List[str]:
        if keep_data:
            self.log.append(f"Cleanup skipped (--keep-data): {len(self._created)} record(s) left.")
            return self.log
        for entity, record_id in reversed(self._created):
            if entity.deletable:
                resp = self.api.delete(f"{entity.api}/{record_id}/delete/")
                verb = "DELETE"
            else:
                resp = self.api.patch(f"{entity.api}/{record_id}/update/",
                                      json_body={"status": "INACTIVE", "industries": []})
                verb = "ARCHIVE"
            outcome = "ok" if resp.status_code < 300 else f"FAILED {resp.text[:200]}"
            self.log.append(f"{verb} {entity.path} #{record_id} -> HTTP {resp.status_code} {outcome}")
        self._created.clear()
        return self.log
