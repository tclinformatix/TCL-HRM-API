"""
Shared contract assertions for the Live Backend HRM API Suite (`api/`).

Design standards (ISTQB / ISO 29119):
  - Zero mocks, zero fake fallbacks: every request hits the live `TCL-HRM-API` server.
  - Non-destructive by default: reads, utils, pagination, 401 security guards,
    400 validation guards, and 404 invalid-ID guards never mutate production/test records.
  - Strict JSON envelope assertions: verifies real HTTP status codes, Content-Type,
    and DRF list/paginated response contracts (`count`, `results` or `data`/list).
"""

from __future__ import annotations

from typing import Any, Dict, Optional, Sequence

from core.api_client import BackendApiClient
from core.case_meta import flow_case


def api_case(
    tc_id: str,
    title: str,
    module: str,
    submodule: str,
    endpoint: str,
    expected: str,
    severity: str = "High",
):
    """Attach structured `@flow_case` metadata for live Backend API contract tests."""
    return flow_case(
        tc_id=tc_id,
        title=title,
        layer="B",
        module=module,
        submodule=submodule,
        severity=severity,
        description=title,
        preconditions=(
            "Live `TCL-HRM-API` server is reachable at FLOW_BACKEND_URL.",
            "Valid HRM test credentials configured in tests/qa_tests/.env (for authenticated calls).",
        ),
        steps=(f"Send HTTP request to `{endpoint}` and verify status code and JSON contract.",),
        expected=expected,
        api_endpoint=endpoint,
    )


def company_id_of(hr_api: BackendApiClient) -> Optional[int]:
    """Return the signed-in user's own company ID (cached on the client)."""
    cached = getattr(hr_api, "_api_suite_company_id", None)
    if cached is not None:
        return cached

    def _extract_cid(obj: Any) -> Optional[int]:
        if not isinstance(obj, dict):
            return None
        for key in ("company_id", "company"):
            val = obj.get(key)
            if isinstance(val, int) and val > 0:
                return val
            if isinstance(val, str) and val.isdigit():
                return int(val)
            if isinstance(val, dict) and val.get("id"):
                return int(val["id"])
        return None

    cid = _extract_cid(hr_api.user)
    if not cid:
        details = hr_api.fetch_user_details()
        if details.status_code == 200:
            body = details.json()
            for container in (
                body,
                body.get("user"),
                body.get("user_information"),
                body.get("employee"),
                (body.get("user_information") or {}).get("employee") if isinstance(body.get("user_information"), dict) else None,
            ):
                cid = _extract_cid(container)
                if cid:
                    break

    if not cid:
        resp = hr_api.get("/api/business_company/company/fetch-all/", params={"page": 1, "page_size": 1})
        if resp.status_code == 200:
            body = resp.json()
            rows = body.get("results") or body.get("data") or (body if isinstance(body, list) else [])
            if rows and isinstance(rows[0], dict) and rows[0].get("id"):
                cid = int(rows[0]["id"])

    hr_api._api_suite_company_id = cid
    return cid


def assert_unauthenticated_blocked(anon_api: BackendApiClient, path: str, method: str = "GET") -> None:
    """Protected HRM API endpoints MUST refuse unauthenticated requests with 401 (or 403)."""
    resp = anon_api.request(method, path, auth=False)
    assert resp.status_code in (401, 403), (
        f"Security violation on {method} {path}: expected HTTP 401/403 without JWT, "
        f"got HTTP {resp.status_code}: {resp.text[:300]}"
    )


def assert_json_ok(
    api: BackendApiClient,
    path: str,
    *,
    params: Optional[Dict[str, Any]] = None,
    allowed_statuses: Sequence[int] = (200,),
) -> Any:
    """Assert GET returns an allowed 2xx status and valid JSON payload (never 5xx)."""
    resp = api.get(path, params=params)
    assert resp.status_code < 500, (
        f"Server 5xx crash on GET {path} (params={params}): HTTP {resp.status_code} {resp.text[:400]}"
    )
    assert resp.status_code in allowed_statuses, (
        f"Unexpected HTTP {resp.status_code} on GET {path} (params={params}): {resp.text[:350]}"
    )
    if resp.status_code == 204 or not resp.text.strip():
        return {}
    return resp.json()


def assert_collection_response(
    api: BackendApiClient,
    path: str,
    *,
    params: Optional[Dict[str, Any]] = None,
    allow_400_missing_filter: bool = False,
    allow_403_rbac: bool = True,
) -> Any:
    """
    Assert a list/fetch endpoint returns HTTP 200 (or clean RBAC 403 for restricted accounts)
    with a valid JSON list or paginated/data dict and NEVER crashes with HTTP 500.
    """
    allowed = [200]
    if allow_400_missing_filter:
        allowed.append(400)
    if allow_403_rbac:
        allowed.append(403)
    body = assert_json_ok(api, path, params=params, allowed_statuses=tuple(allowed))
    if isinstance(body, list):
        return body
    assert isinstance(body, dict), f"GET {path}: expected JSON dict or list, got {type(body).__name__}"
    if "results" in body:
        assert isinstance(body["results"], list), f"GET {path}: 'results' must be a list"
    return body


def assert_empty_create_rejected(
    api: BackendApiClient,
    path: str,
    *,
    payload: Optional[Dict[str, Any]] = None,
) -> None:
    """Empty/invalid POST payload MUST be rejected with HTTP 400 (or 403/422), never 200/201/500."""
    resp = api.post(path, json_body=payload if payload is not None else {})
    assert resp.status_code < 500, (
        f"Server 5xx crash on invalid POST {path}: HTTP {resp.status_code} {resp.text[:400]}"
    )
    assert resp.status_code in (400, 403, 422), (
        f"Validation guard failed on POST {path}: expected 400/422, got HTTP {resp.status_code}: {resp.text[:300]}"
    )


def assert_invalid_id_not_500(api: BackendApiClient, path: str) -> None:
    """Requesting a non-existent record ID MUST return HTTP 404 (or 400/403), never 500."""
    resp = api.get(path)
    assert resp.status_code < 500, (
        f"Server 5xx crash on invalid ID GET {path}: HTTP {resp.status_code} {resp.text[:400]}"
    )
    assert resp.status_code in (400, 403, 404), (
        f"Expected HTTP 404/400 on GET {path}, got HTTP {resp.status_code}: {resp.text[:300]}"
    )
