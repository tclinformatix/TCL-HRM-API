"""
Everything that needs the ERP: requests are approved there, and payroll books live there.

The clients are in `core/approvals.py` and `core/payroll_books.py`. A test that uses `approvals`, directly
or through another fixture, is marked `erp`: `pytest -m erp` or `pytest -m "not erp"`.
"""

from __future__ import annotations

import pytest

from core.api_client import BackendApiClient
from core.approvals import ApprovalRoutes
from core.config import FlowConfig
from core.people import TestOrg


def mark_erp_tests(items: list) -> None:
    """A flow is one class (or one file): when any step needs the ERP, all its steps do."""
    def flow_of(item):
        return getattr(item, "cls", None) or getattr(item, "module", None)

    needing = {flow_of(item) for item in items if "approvals" in getattr(item, "fixturenames", ())}
    for item in items:
        in_flow = "flows" in item.path.parts and flow_of(item) in needing
        if in_flow or "approvals" in getattr(item, "fixturenames", ()):
            item.add_marker(pytest.mark.erp)


@pytest.fixture(scope="session")
def approvals(hr_api: BackendApiClient, org: TestOrg, flow_config: FlowConfig) -> ApprovalRoutes:
    if not flow_config.erp_url:
        pytest.skip("Set FLOW_ERP_URL: requests are approved through the ERP.")
    erp = BackendApiClient(flow_config.erp_url, timeout=flow_config.timeout_ms // 1000)
    erp.access_token = hr_api.access_token  # the ERP accepts the HRM sign-in

    def renew():
        hr_api.renew()
        return hr_api.access_token
    erp.renew = renew
    return ApprovalRoutes(erp, org.company["id"])
