"""Every operation of the backend (`data/operations.json`, built by `tools/api_inventory.py`).

Two checks, chosen so that neither can change data on the server:

1. **Without a login** the operation is refused (401/403).
2. **Signed in, with a request that cannot succeed** (an id that does not exist, or an invalid body) the server
   answers cleanly: never a 5xx, and never "success" for a write.

A write that takes no id and is not a plain `create` could start real work (bulk, sync, send, generate), so it is
never sent: its login check uses `OPTIONS`, which DRF guards like the real call but which runs no handler.

This is breadth (no operation is forgotten). What an operation actually does is tested in the other suites.
Known defects are listed in `data/known_defects.json` as strict xfails.

This is about 3,300 requests, so it only runs when asked: FLOW_API_SWEEP=1. FLOW_API_DELAY_MS (default 0)
waits between requests to go easy on a shared server.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

import pytest

DATA = Path(__file__).parent / "data"
OPERATIONS = json.loads((DATA / "operations.json").read_text(encoding="utf-8"))
_known = DATA / "known_defects.json"
KNOWN = json.loads(_known.read_text(encoding="utf-8")) if _known.exists() else {}

MISSING_ID, MISSING_UUID = "999999999", "00000000-0000-0000-0000-000000000000"
INVALID_BODY = {"company": -1, "company_id": -1, "name": None, "id": -1}
# Open to everyone by design: signing in and out, recovering an account, and the health probe.
# thousands of requests: a shared server gets a pause between them, this machine does not need one
_LOCAL = any(host in os.getenv("FLOW_BACKEND_URL", "") for host in ("localhost", "127.0.0.1"))
DELAY = int(os.getenv("FLOW_API_DELAY_MS") or (0 if _LOCAL else 200)) / 1000
pytestmark = pytest.mark.skipif(
    os.getenv("FLOW_API_SWEEP") != "1", reason="The every-operation sweep is opt-in: set FLOW_API_SWEEP=1.")
PUBLIC = re.compile(r"^/api/auth/(login|signup|health|verify-email|resend-verification|password-reset/(request|confirm)"
                    r"|token/refresh|service/validate-token|logout)/$|^/api/sync_provider/health/$")


# Exist in the code for developers; a server may leave them out.
DEBUG_ROUTES = {"/api/core_hr/notices/test/"}


def _could_do_work(op) -> bool:
    """A write with no id that is not a plain create."""
    takes_an_id = "{}" in op["path"] or "{uuid}" in op["path"]
    return op["method"] != "GET" and not takes_an_id and not op["path"].endswith("/create/")


def _send(api, method: str, path: str, **kwargs):
    body = None if method in ("GET", "DELETE", "OPTIONS") else INVALID_BODY
    url = path.replace("{uuid}", MISSING_UUID).replace("{}", MISSING_ID)
    time.sleep(DELAY)
    return api.request(method, url, json_body=body, **kwargs)


def _describe(resp) -> str:
    if resp.status_code == 404 and "<h1>Not Found</h1>" in resp.text:
        return "HTTP 404: this route is not deployed on this server"
    return f"HTTP {resp.status_code}: {resp.text[:200]}"


def _params(check: str, operations):
    for op in operations:
        name = f"{op['method']} {op['path']}"
        reason = KNOWN.get(f"{check} {name}")
        # "NEVER SEND": the request creates a record on the server, so it is not even run
        run = not (reason or "").startswith("NEVER SEND")
        marks = [pytest.mark.xfail(strict=True, run=run, reason=f"Known defect: {reason}")] if reason else []
        yield pytest.param(op, id=name, marks=marks)


@pytest.mark.readonly
@pytest.mark.api
@pytest.mark.security
@pytest.mark.parametrize("op", _params("auth", [o for o in OPERATIONS if not PUBLIC.match(o["path"])]))
def test_refused_without_login(anon_api, op):
    """Refused with HTTP 401 or 403 when nobody is signed in."""
    method = "OPTIONS" if _could_do_work(op) else op["method"]
    resp = _send(anon_api, method, op["path"], auth=False)
    if op["path"] in DEBUG_ROUTES and resp.status_code == 404:
        pytest.skip("A debug route that this server does not deploy.")
    assert resp.status_code in (401, 403), f"{method} {op['path']} without a login -> {_describe(resp)}"


@pytest.mark.api
@pytest.mark.parametrize("op", _params("safe", [o for o in OPERATIONS
                                                if not _could_do_work(o) and not PUBLIC.match(o["path"])]))
def test_a_request_that_cannot_succeed_is_answered_cleanly(hr_api, op):
    """A request that cannot succeed is refused cleanly: no crash, no missing route, no false success."""
    method, path = op["method"], op["path"]
    resp = _send(hr_api, method, path)
    assert resp.status_code < 500, f"{method} {path} crashed -> {_describe(resp)}"
    assert not (resp.status_code == 404 and "<h1>Not Found</h1>" in resp.text), f"{method} {path} -> {_describe(resp)}"
    if method != "GET":
        assert resp.status_code >= 300, f"{method} {path} accepted an impossible request -> {_describe(resp)}"


@pytest.mark.api
@pytest.mark.parametrize("op", _params("public", [o for o in OPERATIONS if PUBLIC.match(o["path"])]))
def test_public_operation_survives_bad_input(anon_api, op):
    """A public operation answers bad input without crashing (no HTTP 5xx)."""
    resp = _send(anon_api, op["method"], op["path"], auth=False)
    assert resp.status_code < 500, f"{op['method']} {op['path']} crashed -> {_describe(resp)}"
