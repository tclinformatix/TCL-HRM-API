"""
Command-line options, the Playwright browser and the Markdown results (core/report.py).
Test fixtures (API clients, test data) are in `api/conftest.py`.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Generator, Optional

import pytest
from playwright.sync_api import Browser, Page, Playwright, sync_playwright

from core.api_client import BackendApiClient
from core.config import FlowConfig, assert_safe_target
from core.parity import parity
from core.report import PARITY_PATH, Result, result_of, update_full_result, write_file_reports
from core.session import redirect_api
from core.verdicts import advisories

# ==============================================================================
# 1. Pytest CLI Options
# ==============================================================================


def pytest_addoption(parser: pytest.Parser) -> None:
    group = parser.getgroup("nexora-flow", "Nexora Full-Flow (Backend + Frontend) Options")
    group.addoption("--frontend-url", action="store", default=None, help="Target Frontend URL (e.g. http://localhost:3001 or :3000)")
    group.addoption("--fe", action="store", default=None, choices=["old", "new", "both"], help="Which frontend(s) to test; 'both' also compares them")
    group.addoption("--fe-old-url", action="store", default=None, help="Old frontend URL (default http://localhost:3000)")
    group.addoption("--fe-new-url", action="store", default=None, help="New frontend URL (default http://localhost:3001)")
    group.addoption("--backend-url", action="store", default=None, help="Target Backend API URL (e.g. http://127.0.0.1:8000)")
    group.addoption("--username", action="store", default=None, help="Login identifier (Employee ID, username, or email)")
    group.addoption("--password", action="store", default=None, help="Login password")
    group.addoption("--headed-browser", action="store_true", default=False, help="Run Chromium in visible headed mode")
    group.addoption("--keep-data", action="store_true", default=False, help="Skip post-run test data cleanup")


# ==============================================================================
# 2. Results
# ==============================================================================


def pytest_configure(config: pytest.Config) -> None:
    flow_cfg = FlowConfig.from_pytest_config(config)
    # every server the run writes to or signs in on
    for url in (flow_cfg.backend_url, flow_cfg.erp_url, *(p.url for p in flow_cfg.frontends)):
        if url:
            assert_safe_target(url)
    config._flow_config = flow_cfg  # type: ignore[attr-defined]
    chosen_fe = config.getoption("--fe", default=None)
    if chosen_fe:
        os.environ["FLOW_FE"] = chosen_fe  # a child run (auto setup) tests the same frontend
    config._results = {}  # type: ignore[attr-defined]
    config._active_page = None  # type: ignore[attr-defined]
    config._active_api = None  # type: ignore[attr-defined]


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo):
    outcome = yield
    report = outcome.get_result()
    if report.outcome == "rerun" or item.nodeid.startswith("framework_tests"):
        return  # offline framework tests are not part of the results
    # the test itself, or a setup that stopped it, or a clean-up that broke after it passed
    if not (report.when == "call" or (report.when == "setup" and not report.passed)
            or (report.when == "teardown" and report.failed)):
        return
    page_url = ""
    page: Optional[Page] = item.config._active_page  # type: ignore[attr-defined]
    if page is not None and not page.is_closed():
        page_url = page.url
    result = result_of(item, call, report, item.config._flow_config, page_url)  # type: ignore[attr-defined]
    item.config._results[item.nodeid] = result  # type: ignore[attr-defined]


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    results = list(getattr(session.config, "_results", {}).values())
    if not results:  # --collect-only, or only framework tests
        return
    written = write_file_reports(results)
    parity_rows = None
    if parity.compared:
        parity_rows = [Result(f"{d.scenario}: {d.key}", PARITY_PATH, d.scenario, "failed", "",
                              f"Old frontend: {d.old}", f"New frontend: {d.new}") for d in parity.diffs()]
    full = update_full_result(results, parity_rows)
    if advisories.items:
        notes = "".join(f"- **{a.code}** ({a.where}): {a.message}\n" for a in advisories.items)
        (written[0].parent / "advisories.md").write_text(f"# Advisories (not failures)\n\n{notes}", encoding="utf-8")
    tr = session.config.pluginmanager.get_plugin("terminalreporter")
    if tr is not None:
        tr.write_sep("=", "results")
        tr.write_line(f"  Per test file : {written[0].parent}")
        tr.write_line(f"  Failed only   : {full}")


# ==============================================================================
# 3. Core Fixtures (Config, Playwright Browser)
# ==============================================================================


@pytest.fixture(scope="session")
def flow_config(pytestconfig: pytest.Config) -> FlowConfig:
    return pytestconfig._flow_config  # type: ignore[attr-defined]


@pytest.fixture(scope="session")
def playwright_instance() -> Generator[Playwright, None, None]:
    with sync_playwright() as p:
        yield p


@pytest.fixture(scope="session")
def browser(playwright_instance: Playwright, flow_config: FlowConfig) -> Generator[Browser, None, None]:
    b = playwright_instance.chromium.launch(
        headless=flow_config.headless,
        slow_mo=flow_config.slow_mo_ms,
    )
    open_context = b.new_context

    def new_context(**kwargs):
        context = open_context(**kwargs)
        redirect_api(context, flow_config.backend_url)
        return context

    b.new_context = new_context
    yield b
    b.close()


@pytest.fixture(autouse=True)
def _reset_per_test_diagnostics(pytestconfig: pytest.Config):
    """Each test reports only its own API calls."""
    api: Optional[BackendApiClient] = getattr(pytestconfig, "_active_api", None)
    if api is not None:
        api.clear_recent_calls()
    yield


def pytest_terminal_summary(terminalreporter) -> None:
    """One line per failure, whole message included (--tb=no hides pytest's own blocks)."""
    failed = [r for key in ("failed", "error") for r in terminalreporter.stats.get(key, [])]
    if not failed:
        return
    terminalreporter.section(f"{len(failed)} failure(s), one per line")
    for report in failed:
        crash = getattr(report.longrepr, "reprcrash", None)
        message = str(crash.message if crash else report.longrepr)
        where = f"{Path(crash.path).name}:{crash.lineno}" if crash else report.when
        text = " ".join(part.strip() for part in message.splitlines() if part.strip())
        terminalreporter.write_line(f"✘ {report.nodeid} ({where}) :: {text}", red=True)
