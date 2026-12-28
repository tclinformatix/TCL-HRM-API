"""
Typed runtime configuration for the Nexora HRM Full-Flow Automation Suite.

Priority order (highest -> lowest):
  1. Pytest CLI options (--frontend-url, --backend-url, --username, --password, --headed, --keep-data)
  2. Environment variables (FLOW_FRONTEND_URL, FLOW_BACKEND_URL, E2E_USERNAME, etc.)
  3. Local `tests/qa_tests/.env` file (if present)
  4. Safe local defaults (`http://localhost:3001` FE, `http://127.0.0.1:8000` BE)
"""

from __future__ import annotations

import json
import os
import re
import secrets
import subprocess
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import List, Optional
from urllib.parse import urlparse

from .profiles import FrontendProfile, resolve_profiles

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover
    def load_dotenv(*_args, **_kwargs):
        return False


FLOW_TESTS_ROOT = Path(__file__).resolve().parent.parent
REPORTS_DIR = FLOW_TESTS_ROOT / "reports"

# Server addresses by name, shared with the browser tests
ENVIRONMENTS_FILE = FLOW_TESTS_ROOT / "environments.json"


def target_urls(name: str) -> dict:
    """The FLOW_* addresses of one entry in environments.json."""
    table = json.loads(ENVIRONMENTS_FILE.read_text(encoding="utf-8"))
    entry = table.get(name.strip().lower())
    if entry is None:
        raise ValueError(f"E2E_TARGET={name!r} is unknown. Use one of: {', '.join(table)}.")
    return {"FLOW_FRONTEND_URL": entry["frontend"], "FLOW_BACKEND_URL": entry["backend"],
            "FLOW_ERP_URL": entry["erp"]}


# Load local .env if present (never overrides already-exported env vars)
_from_shell = set(os.environ)
load_dotenv(FLOW_TESTS_ROOT / ".env", override=False)

# E2E_TARGET picks all three addresses at once. It wins over .env, not over the shell.
if os.getenv("E2E_TARGET"):
    os.environ.update({k: v for k, v in target_urls(os.environ["E2E_TARGET"]).items() if k not in _from_shell})


def _as_bool(value: Optional[str], default: bool = False) -> bool:
    if value is None:
        return default
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def detect_git_branch(cwd: Optional[Path] = None) -> str:
    """Return active Git branch name for bug report traceability."""
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=str(cwd or FLOW_TESTS_ROOT.parent),
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        branch = (proc.stdout or "").strip()
        return branch if branch else "unknown"
    except Exception:
        return "unknown"


def account(role: str) -> tuple:
    """FLOW_<role>_USERNAME/PASSWORD, else the single FLOW_USERNAME (CI secrets use that)."""
    user = os.getenv(f"FLOW_{role}_USERNAME", "").strip()
    if user:
        return user, os.getenv(f"FLOW_{role}_PASSWORD", "")
    return ((os.getenv("FLOW_USERNAME") or os.getenv("E2E_USERNAME") or "").strip(),
            os.getenv("FLOW_PASSWORD") or os.getenv("E2E_PASSWORD") or "")


def backup_account() -> tuple:
    """FLOW_EMPLOYEE_BACKUP_*: who opens a screen the usual account is refused. ("", "") when not set."""
    return os.getenv("FLOW_EMPLOYEE_BACKUP_USERNAME", "").strip(), os.getenv("FLOW_EMPLOYEE_BACKUP_PASSWORD", "")


@dataclass
class FlowConfig:
    frontend_url: str
    backend_url: str
    username: str
    password: str
    erp_url: str = ""
    # `username`/`password` are the HR account, which does the daily work of the suites
    admin_username: str = ""
    admin_password: str = ""
    employee_username: str = ""
    employee_password: str = ""
    headless: bool = True
    slow_mo_ms: int = 0
    viewport_width: int = 1440
    viewport_height: int = 900
    timeout_ms: int = 20000
    keep_data: bool = False
    frontends: List[FrontendProfile] = field(default_factory=list)
    run_id: str = field(default_factory=lambda: secrets.token_hex(3).upper())
    started_at: str = field(default_factory=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    git_branch: str = field(default_factory=detect_git_branch)

    @property
    def frontend_arch_label(self) -> str:
        return "; ".join(p.label for p in self.frontends)

    @classmethod
    def from_pytest_config(cls, pytest_config) -> "FlowConfig":
        explicit_fe = pytest_config.getoption("--frontend-url", default=None)
        frontends = resolve_profiles(
            fe=pytest_config.getoption("--fe", default="") or "",
            old_url=pytest_config.getoption("--fe-old-url", default="") or "",
            new_url=pytest_config.getoption("--fe-new-url", default="") or "",
        )
        if explicit_fe:
            frontends = [FrontendProfile("target", explicit_fe.rstrip("/"))]
        fe = frontends[0].url

        be = (
            pytest_config.getoption("--backend-url", default=None)
            or os.getenv("FLOW_BACKEND_URL")
            or os.getenv("NEXT_PUBLIC_BACKEND_API_URL")
            or "http://127.0.0.1:8000"
        ).rstrip("/")

        hr_user, hr_password = account("HR")
        username = (pytest_config.getoption("--username", default=None) or hr_user).strip()
        password = pytest_config.getoption("--password", default=None) or hr_password
        admin_username, admin_password = account("ADMIN")
        employee_username = os.getenv("FLOW_EMPLOYEE_USERNAME", "").strip()
        employee_password = os.getenv("FLOW_EMPLOYEE_PASSWORD", "")

        headed_flag = bool(pytest_config.getoption("--headed-browser", default=False))
        headless = False if headed_flag else _as_bool(os.getenv("FLOW_HEADLESS"), default=True)
        keep_data = bool(pytest_config.getoption("--keep-data", default=False)) or _as_bool(
            os.getenv("FLOW_KEEP_DATA"), default=False
        )
        return cls(
            frontend_url=fe,
            frontends=frontends,
            backend_url=be,
            username=username,
            password=password,
            admin_username=admin_username,
            admin_password=admin_password,
            employee_username=employee_username,
            employee_password=employee_password,
            erp_url=os.getenv("FLOW_ERP_URL", "").rstrip("/"),
            headless=headless,
            slow_mo_ms=int(os.getenv("FLOW_SLOW_MO_MS", "0")),
            viewport_width=int(os.getenv("FLOW_VIEWPORT_WIDTH", "1440")),
            viewport_height=int(os.getenv("FLOW_VIEWPORT_HEIGHT", "900")),
            timeout_ms=int(os.getenv("FLOW_TIMEOUT_MS", "20000")),
            keep_data=keep_data,
        )


def is_local(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return host in {"localhost", "127.0.0.1", "::1"} or host.endswith(".localhost")


def writes_allowed(backend_url: str, environ=os.environ) -> bool:
    """Records may be created on this machine only. A shared server (staging) needs FLOW_ALLOW_WRITES=1."""
    return is_local(backend_url) or environ.get("FLOW_ALLOW_WRITES") == "1"


def assert_safe_target(url: str, environ=os.environ) -> None:
    """These tests create and change records, so they must never run against a live system.

    Allowed: this machine, or a host with staging, test or dev as a whole word of its name. Anything else
    (for example a production address) stops the run before a single request is sent.
    Override only for a throw-away host: FLOW_ALLOW_ANY_HOST=1.
    """
    host = (urlparse(url).hostname or "").lower()
    local = is_local(url)
    # whole words only: "latest-prod.com" and "contest.com" are not test hosts
    named = bool({"staging", "stage", "test", "dev", "sandbox"} & set(re.split(r"[.-]", host)))
    if not (local or named or environ.get("FLOW_ALLOW_ANY_HOST") == "1"):
        raise RuntimeError(
            f"Refusing to run: {host!r} does not look like staging or a local stack. System tests create and "
            "change real records. Use staging, or set FLOW_ALLOW_ANY_HOST=1 for a throw-away host."
        )
