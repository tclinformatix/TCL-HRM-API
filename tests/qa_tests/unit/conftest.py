"""
Unit tests of the HRM backend's business rules: no database, no network, no browser.

The backend is read from HRM_API_DIR (default: the TCL-HRM-API folder beside this repository)
and is never written to. Where the backend cannot be imported (the flow tests' environment),
this folder is skipped, so the other suites are unaffected.
"""

from __future__ import annotations

import os
import socket
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
API = Path(os.getenv("HRM_API_DIR") or HERE.parents[2]).resolve()

collect_ignore_glob: list = []
try:
    import django
    import rest_framework  # noqa: F401
except ImportError:
    django = None

if django is None or not (API / "manage.py").exists():
    collect_ignore_glob = ["*"]
    if os.getenv("HRM_UNIT_REQUIRED"):  # set in CI: a missing backend must fail, not pass with no tests
        raise RuntimeError(f"The HRM backend cannot be imported from {API}.")
else:
    sys.path[:0] = [str(HERE), str(API)]
    sys.dont_write_bytecode = True  # leave no files in the developers' folder
    for key, value in (("SECRET_KEY", "unit-tests-only-" + "0" * 50), ("SERVICE_AUTH_SECRET", "unit-tests-only")):
        os.environ.setdefault(key, value)
    os.environ["DJANGO_SETTINGS_MODULE"] = "unit_settings"
    django.setup()


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*_args, **_kwargs):
        raise AssertionError("A unit test tried to open a network connection.")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", refuse)


@pytest.fixture(scope="session")
def own_company():
    """Replaces tests/conftest.py's sign-in fixture: unit tests have no server."""
    return None
