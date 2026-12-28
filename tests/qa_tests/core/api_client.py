"""
Live Backend HTTP API Client for Full-Flow (Backend + Frontend) Verification.

Talks directly to the real Django REST Framework backend (`TCL-HRM-API`) to:
  - Authenticate via `POST /api/auth/login/` and hold real JWT tokens
  - Query user details & RBAC feature permissions
  - Verify live DB persistence after Frontend UI actions
  - Execute direct Backend negative validation tests (HTTP 400 / 403)
  - Record recent API calls for rich diagnostic evidence in auto-generated bug reports
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Tuple

import requests


@dataclass
class ApiCallTrace:
    method: str
    url: str
    status_code: int
    elapsed_ms: int
    request_payload: Any = None
    response_preview: str = ""

    def format_line(self) -> str:
        return f"`{self.method} {self.url}` -> **HTTP {self.status_code}** ({self.elapsed_ms}ms)"


class BackendApiClient:
    """Thin, diagnostic-friendly wrapper around `requests.Session` for `TCL-HRM-API`."""

    def __init__(self, base_url: str, timeout: int = 20):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.session = requests.Session()
        self.access_token: Optional[str] = None
        self.refresh_token: Optional[str] = None
        self.user: Dict[str, Any] = {}
        self.is_superuser: bool = False
        self.feature_permissions: Dict[str, Any] = {}
        self._perm_cache: Dict[Tuple[str, str], bool] = {}
        self.recent_calls: List[ApiCallTrace] = []
        # Returns a new access token. Set on clients that outlive a token (30 minutes);
        # left out in authentication tests, where a 401 is the result.
        self.renew: Optional[Callable[[], Optional[str]]] = None

    def clear_recent_calls(self) -> None:
        self.recent_calls.clear()

    def _headers(self, extra: Optional[Dict[str, str]] = None, is_json: bool = True,
                 auth: bool = True) -> Dict[str, str]:
        headers: Dict[str, str] = {"Accept": "application/json"}
        if is_json:
            headers["Content-Type"] = "application/json"
        if auth and self.access_token:
            headers["Authorization"] = f"Bearer {self.access_token}"
        if extra:
            headers.update(extra)
        return headers

    def _url(self, path: str) -> str:
        if path.startswith("http://") or path.startswith("https://"):
            return path
        return f"{self.base_url}/{path.lstrip('/')}"

    def request(
        self,
        method: str,
        path: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        json_body: Any = None,
        data: Any = None,
        files: Any = None,
        headers: Optional[Dict[str, str]] = None,
        auth: bool = True,
    ) -> requests.Response:
        url = self._url(path)
        # auth=False leaves out this client's own token; one passed in `headers` is still sent.
        req_headers = self._headers(extra=headers, is_json=(files is None and data is None), auth=auth)

        start = time.perf_counter()
        resp = self.session.request(
            method=method.upper(),
            url=url,
            params=params,
            json=json_body,
            data=data,
            files=files,
            headers=req_headers,
            timeout=self.timeout,
        )
        elapsed_ms = int((time.perf_counter() - start) * 1000)

        preview = (resp.text or "")[:600].replace("\n", " ")
        trace = ApiCallTrace(
            method=method.upper(),
            url=resp.url,
            status_code=resp.status_code,
            elapsed_ms=elapsed_ms,
            request_payload=self._sanitize_payload(json_body or data),
            response_preview=preview,
        )
        self.recent_calls.append(trace)
        if len(self.recent_calls) > 25:
            self.recent_calls = self.recent_calls[-25:]
        if resp.status_code == 401 and auth and self.renew and "Authorization" not in (headers or {}):
            renew, self.renew = self.renew, None  # once: a second 401 is a real one
            try:
                self.access_token = renew()
                return self.request(method, path, params=params, json_body=json_body, data=data,
                                    files=files, headers=headers)
            finally:
                self.renew = renew
        return resp

    @staticmethod
    def _sanitize_payload(payload: Any) -> Any:
        if isinstance(payload, dict):
            return {
                k: ("***REDACTED***" if "password" in k.lower() or "token" in k.lower() else v)
                for k, v in payload.items()
            }
        return payload

    def get(self, path: str, **kwargs) -> requests.Response:
        return self.request("GET", path, **kwargs)

    def post(self, path: str, **kwargs) -> requests.Response:
        return self.request("POST", path, **kwargs)

    def patch(self, path: str, **kwargs) -> requests.Response:
        return self.request("PATCH", path, **kwargs)

    def delete(self, path: str, **kwargs) -> requests.Response:
        return self.request("DELETE", path, **kwargs)

    # ------------------------------------------------------------------
    # Authentication & RBAC Permission Helpers
    # ------------------------------------------------------------------

    def login(self, identifier: str, password: str) -> requests.Response:
        resp = self.post(
            "/api/auth/login/",
            json_body={"identifier": identifier, "password": password},
            auth=False,
        )
        if resp.status_code == 200:
            body = resp.json()
            self.access_token = body.get("access")
            self.refresh_token = body.get("refresh")
            self.user = body.get("user") or {}
            self.is_superuser = bool(body.get("super_user") or self.user.get("is_superuser"))
        return resp

    def stay_signed_in(self, identifier: str, password: str) -> requests.Response:
        """Sign in, and again whenever the token runs out."""
        def renew() -> Optional[str]:
            again = self.login(identifier, password)
            assert again.status_code == 200, f"Could not sign in again: HTTP {again.status_code} {again.text[:300]}"
            return self.access_token
        self.renew = renew
        return self.login(identifier, password)

    def fetch_user_details(self) -> requests.Response:
        return self.get("/api/auth/get-user-details/")

    def own_details(self) -> Dict[str, Any]:
        """The signed-in account. A superuser's answer is under "user", anyone else's under "user_information"."""
        body = self.fetch_user_details().json()
        return body.get("user_information") or body.get("user") or {}

    def fetch_feature_permissions(self, username: Optional[str] = None) -> requests.Response:
        uname = username or self.user.get("username") or self.user.get("employee_id") or ""
        resp = self.get(
            "/api/service_permission/permission-check/feature-permissions/",
            params={"user_id": uname} if uname else None,
        )
        if resp.status_code == 200:
            body = resp.json()
            self.feature_permissions = body.get("feature_permissions") or body or {}
        return resp

    def has_permission(self, feature_key: str, action: str) -> bool:
        """
        Evaluate whether the logged-in user holds `feature_key:action` using the authoritative
        Backend endpoint `POST /api/service_permission/permission-check/bulk-check/` (with cache).
        Superusers automatically hold full access.
        """
        if self.is_superuser:
            return True

        cache_key = (feature_key, action)
        if cache_key in self._perm_cache:
            return self._perm_cache[cache_key]

        uname = self.user.get("username") or self.user.get("employee_id") or ""
        try:
            resp = self.post(
                "/api/service_permission/permission-check/bulk-check/",
                json_body={
                    "user_name": uname,
                    "checks": [{"feature_name": feature_key, "action_name": action}],
                },
            )
            if resp.status_code == 200:
                results = resp.json().get("results") or []
                if results:
                    allowed = bool(results[0].get("has_permission"))
                    self._perm_cache[cache_key] = allowed
                    return allowed
        except Exception:
            pass

        return False

    # ------------------------------------------------------------------
    # Shared Response Envelope Assertions
    # ------------------------------------------------------------------

    @staticmethod
    def assert_paginated_envelope(body: Dict[str, Any], context: str = "") -> List[Dict[str, Any]]:
        """Validate standard `system_manager.utils.pagination.Pagination` JSON envelope."""
        required_keys = {"count", "total_pages", "current_page", "page_size", "results"}
        missing = required_keys - set(body.keys())
        assert not missing, (
            f"{context}: Paginated API response missing required keys {sorted(missing)}. "
            f"Got keys: {sorted(body.keys())}"
        )
        assert isinstance(body["count"], int) and body["count"] >= 0, (
            f"{context}: Expected non-negative integer 'count', got {body['count']!r}"
        )
        assert isinstance(body["results"], list), (
            f"{context}: Expected list 'results', got {type(body['results']).__name__}"
        )
        return body["results"]
