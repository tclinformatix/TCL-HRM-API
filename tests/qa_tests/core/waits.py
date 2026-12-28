"""Waits tied to what the app is doing: its API calls and its loading spinners."""

from __future__ import annotations

import time
from typing import Callable
from weakref import WeakKeyDictionary

from playwright.sync_api import Page, Request, Response, expect

QUIET_MS = 500  # no API call for this long: the screen's follow-up requests have all started and ended
_pending: "WeakKeyDictionary[Page, set]" = WeakKeyDictionary()


def track_api_calls(page: Page) -> None:
    """Start counting in-flight API calls. Call before the first navigation."""
    if page in _pending:
        return
    calls: set = set()
    _pending[page] = calls

    def started(request: Request) -> None:
        if "/api/" in request.url and request.resource_type in ("fetch", "xhr"):
            calls.add(request)

    page.on("request", started)
    page.on("requestfinished", calls.discard)
    page.on("requestfailed", calls.discard)


def wait_for_idle_ui(page: Page, timeout_ms: int = 30000) -> None:
    """
    Return once the splash screen is gone, the API has been quiet for `QUIET_MS`
    and no spinner is visible.

    Behind the splash screen the app has not made a call yet, so "quiet" means
    nothing there. "No spinner" alone is also true before one appears, and screens change their
    columns and toolbar once the company filter applies. Unrelated traffic
    (images, sockets) is ignored.
    """
    track_api_calls(page)
    calls = _pending[page]
    page.wait_for_load_state("domcontentloaded", timeout=timeout_ms)
    expect(page.locator("#splash-screen")).to_be_hidden(timeout=timeout_ms)
    deadline = time.monotonic() + timeout_ms / 1000
    quiet_since = None
    while time.monotonic() < deadline:
        now = time.monotonic()
        quiet_since = None if calls else (quiet_since or now)
        if quiet_since and (now - quiet_since) * 1000 >= QUIET_MS:
            break
        page.wait_for_timeout(50)  # lets Playwright deliver network events
    else:
        raise AssertionError(f"API calls still pending after {timeout_ms}ms: {sorted(r.url for r in calls)}")
    expect(page.locator(".spinner-border:visible")).to_have_count(0, timeout=timeout_ms)


def poll(check: Callable[[], bool], *, timeout: float, what: str, every: float = 1.0) -> None:
    """Wait for something another service does in the background."""
    deadline = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < deadline, f"Waited {timeout:.0f}s for {what}."
        time.sleep(every)


def is_api_call(path: str, method: str = "GET") -> Callable[[Response], bool]:
    """Predicate for `page.expect_response`."""
    return lambda r: path in r.url and r.request.method == method
