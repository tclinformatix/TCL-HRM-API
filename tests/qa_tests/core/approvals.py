"""
Approval routing in the ERP for requests made in HRM.

HRM sends a submitted request to the ERP, which needs an active engine for that
company and request type. `ApprovalRoutes` sets one up for the test company and puts
this run's approvers on it, one per layer. The engine stays between runs; its
approvers do not, because every run hires new people.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

import requests

from .api_client import BackendApiClient
from .people import Person, ok
from .waits import poll

SM = "/api/system-manager"
ENGINES = f"{SM}/signatory-engine"
LAYERS = f"{SM}/signatory-layer"
UTILS = f"{SM}/signatory-utils"


class ApprovalRoutes:
    def __init__(self, erp: BackendApiClient, hrm_company_id: int):
        self.erp = erp
        found: List[int] = []

        def known() -> bool:  # a new company reaches the ERP through a background job
            companies = ok(erp.get(f"{UTILS}/engine/", params={"static": "true"}), "ERP companies")["companies"]
            found.extend(c["id"] for c in companies if c["reference_id"] == str(hrm_company_id))
            return bool(found)

        poll(known, timeout=180, what=f"company {hrm_company_id} to reach the ERP")
        self.company = found[0]

    def submit(self, task_type: str, send: Callable[[], requests.Response], *approvers: Person) -> requests.Response:
        """Route `task_type` to `approvers` (first layer first), then submit the request.

        The ERP learns a request type from its first submission, and that one is refused
        because no engine can exist yet. On a fresh backend it is sent once for that.
        """
        kind = self._kind(task_type)
        if kind is None:
            first = send()
            assert first.status_code == 400 and "engine" in first.text, \
                f"First `{task_type}` was not refused for want of an engine: HTTP {first.status_code} {first.text[:300]}"
            kind = self._kind(task_type)
            assert kind, f"The ERP did not register `{task_type}`."
        self._route(task_type, kind, approvers)
        return send()

    def knows(self, task_type: str) -> bool:
        return self._kind(task_type) is not None

    def route(self, task_type: str, *approvers: Person, override: bool = False,
              time_limit: Optional[str] = None) -> Dict[str, Any]:
        """Route `task_type` to `approvers` (first layer first) before someone submits on the screen.

        The engine's switches are set every time, so a run never inherits another run's:
        `override` lets a higher layer act on a lower one still pending, and `time_limit`
        ("HH:MM:SS") is how long a signatory may change a decision. Returns the engine.
        """
        kind = self._kind(task_type)
        assert kind, f"The ERP has not seen a `{task_type}` request yet; submit one once to register it."
        engine = self._route(task_type, kind, approvers)
        return ok(self.erp.patch(f"{ENGINES}/{engine['id']}/update-erp-signatory-engine/", json_body={
            "allow_roles_to_override": override, "allow_time_limit": time_limit is not None,
            "time_limit": time_limit}), f"Set the {task_type} engine's rules")

    def _kind(self, task_type: str) -> Optional[Dict[str, Any]]:
        label = task_type.replace("_", " ").title()
        rows = ok(self.erp.get(f"{UTILS}/engine/", params={"content_type": "true"}), "ERP request types")
        return next((r for r in rows["content_type"]["results"] if r["task_type_id"] and r["label"] == label), None)

    def _route(self, task_type: str, kind: Dict[str, Any], approvers) -> Dict[str, Any]:
        engines = ok(self.erp.get(f"{ENGINES}/fetch-erp-signatory-engine/", params={
            "company_id": self.company, "page_size": 100}), "ERP engines")["results"]
        engine = next((e for e in engines if e["task_type"] == kind["label"] and not e["location"]), None) or ok(
            self.erp.post(f"{ENGINES}/create-erp-signatory-engine/", json_body={
                "company": self.company, "task_content_type": kind["id"], "task_type": kind["task_type_id"],
                "name": f"SQA {task_type}", "is_active": True}), f"Create the {task_type} engine")

        for person in approvers:
            self._wait_until_synced(person.employee_id)
        layers = sorted(ok(self.erp.get(f"{LAYERS}/fetch-erp-signatory-layers/", params={
            "engine_pk": engine["id"], "page_size": 100}), "ERP layers")["results"], key=lambda x: x["layer_number"])
        for extra in reversed(layers[len(approvers):]):
            ok(self.erp.delete(f"{LAYERS}/{extra['id']}/delete-erp-signatory-layer/"), "Delete a layer", 200, 204)
        for number, person in enumerate(approvers, start=1):
            body = {"name": f"Layer {number}", "can_override": number == len(approvers),
                    "signatories": [person.employee_id]}
            if number <= len(layers):
                ok(self.erp.patch(f"{LAYERS}/{layers[number - 1]['id']}/update-erp-signatory-layer/", json_body=body),
                   "Update a layer")
            else:
                ok(self.erp.post(f"{LAYERS}/create-erp-signatory-layer/", json_body={
                    "engine": engine["id"], "layer_number": number, **body}), "Create a layer")
        return engine

    def _wait_until_synced(self, employee_id: str) -> None:
        """Employees reach the ERP through a background job."""
        def known() -> bool:
            found = ok(self.erp.get(f"{UTILS}/signatory-layer/", params={
                "employee": "true", "company_id": self.company, "search": employee_id}), "ERP employees")
            return any(e["employee_id"] == employee_id for e in found["employees"]["results"])
        poll(known, timeout=180, what=f"employee {employee_id} to reach the ERP")


def steps_of(record: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Approval steps of a request's details, in order, as the signed-in user sees them."""
    layers = (record.get("signatory_details") or {}).get("data") or {}
    return [step for number in sorted(layers, key=int) for step in layers[number]]


def decide(person: Person, step: Dict[str, Any], action: str, comments: str = "SQA flow test") -> requests.Response:
    """`action` is approve or reject."""
    return person.api.post(f"/api/signatory/{step['pk']}/{action}/", json_body={"comments": comments})
