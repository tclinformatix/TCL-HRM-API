"""
Sign in through the API and hand the session to a browser context.

Both frontends keep the access token in `sessionStorage`, which Playwright's
`storageState` does not capture, so it is seeded by an init script. The login
goes through `context.request`, so the HttpOnly refresh cookie also lands in the
context's cookie jar.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any, Dict

from playwright.sync_api import BrowserContext, Page

from .config import is_local


@dataclass(frozen=True)
class Session:
    access_token: str
    user: Dict[str, Any]
    is_superuser: bool


_SEED_JS = """(s => {
  // Seed once per tab, so a logout or a token refresh in the app is not undone on
  // the next navigation.
  if (location.origin !== s.origin || window.name === 'sqa-seeded') return;
  window.name = 'sqa-seeded';
  sessionStorage.setItem('sec_access_token', s.token);
  sessionStorage.setItem('sec_access_token_time', String(Date.now()));
  for (const [key, value] of Object.entries(s.local)) localStorage.setItem(key, value);
})(%s)"""


def redirect_api(context: BrowserContext, backend_url: str) -> None:
    """Sends a running frontend's API calls to the backend under test (tools/local_stack.py sets
    FLOW_REDIRECT_API to the addresses that frontend was built to call)."""
    if is_local(backend_url):  # a frontend built for a shared server must not write to it from this run
        context.route(lambda url: "/api/" in url and not is_local(url), lambda route: route.abort())
    for origin in filter(None, os.getenv("FLOW_REDIRECT_API", "").split(",")):
        context.route(f"{origin}/**", lambda route, request, origin=origin: route.continue_(
            url=backend_url + request.url[len(origin):]))


def _sign_in(context: BrowserContext, backend_url: str, frontend_url: str,
             username: str, password: str) -> tuple:
    resp = context.request.post(
        f"{backend_url}/api/auth/login/", data={"identifier": username, "password": password}
    )
    assert resp.status == 200, f"API login failed: HTTP {resp.status} {resp.text()[:300]}"
    body = resp.json()
    user = body.get("user") or {}

    # Mirrors what the sign-in page itself stores (useSignIn.js).
    local = {"auth_session": "1", "user_data": json.dumps(user)}
    if body.get("super_user"):
        local["super_user"] = "true"
    for store_key, user_key in (("employee_id", "employee_id"), ("user_id", "id"), ("username", "username")):
        if user.get(user_key):
            local[store_key] = str(user[user_key])

    seed = {"origin": frontend_url, "token": body["access"], "local": local}
    return Session(body["access"], user, bool(body.get("super_user"))), seed


def sign_in_context(context: BrowserContext, backend_url: str, frontend_url: str,
                    username: str, password: str) -> Session:
    session, seed = _sign_in(context, backend_url, frontend_url, username, password)
    context.add_init_script(_SEED_JS % json.dumps(seed))
    return session


def switch_account(page: Page, backend_url: str, frontend_url: str, username: str, password: str) -> None:
    """The open tab carries on as another account; open a screen afterwards."""
    _, seed = _sign_in(page.context, backend_url, frontend_url, username, password)
    page.evaluate("() => { window.name = ''; localStorage.clear(); sessionStorage.clear(); }")
    page.evaluate(_SEED_JS % json.dumps(seed))
