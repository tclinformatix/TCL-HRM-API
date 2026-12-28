"""
In-Code Test Documentation Decorator (`@flow_case`).

Eliminates separate per-module manual design markdown files by embedding structured
SQA test metadata directly on every automated test function:
  - Unique Test ID with layer tag (`<SUBMODULE>-<B|F|BF>-<NNN>`)
  - Layer classification: `B` (Backend), `F` (Frontend), `BF` (Backend + Frontend)
  - 3-5 line description, environment preconditions, manual step-by-step reproduction,
    and expected result — automatically used by `core/report.py` for the Markdown results.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Sequence

import pytest


@dataclass(frozen=True)
class FlowCaseMeta:
    tc_id: str
    title: str
    layer: str  # "B" | "F" | "BF"
    module: str
    submodule: str
    severity: str  # "Critical" | "High" | "Medium" | "Low"
    description: str
    preconditions: Sequence[str] = field(default_factory=tuple)
    steps: Sequence[str] = field(default_factory=tuple)
    expected: str = ""
    api_endpoint: str = ""
    route: str = ""

    @property
    def layer_label(self) -> str:
        return {
            "B": "Backend (B)",
            "F": "Frontend (F)",
            "BF": "Full-Stack Backend + Frontend (BF)",
        }.get(self.layer.upper(), self.layer)

    @property
    def suggested_owner(self) -> str:
        return {
            "B": "Backend Engineer (Django / DRF)",
            "F": "Frontend Engineer (Next.js / React)",
            "BF": "Full-Stack / API + Frontend Integration",
        }.get(self.layer.upper(), "Engineering")


def flow_case(
    *,
    tc_id: str,
    title: str,
    layer: str,
    module: str,
    submodule: str,
    severity: str = "High",
    description: str,
    preconditions: Sequence[str] = (),
    steps: Sequence[str] = (),
    expected: str = "",
    api_endpoint: str = "",
    route: str = "",
) -> Callable:
    """
    Attach structured in-code documentation and auto-apply pytest layer marker (`B`, `F`, `BF`).

    Example:
        @flow_case(
            tc_id="IND-BF-008",
            title="Create Industry via UI persists in Backend DB and appears in list",
            layer="BF",
            module="Business & Company",
            submodule="Industry",
            severity="Critical",
            description="...",
            preconditions=[...],
            steps=[...],
            expected="...",
        )
        def test_ind_bf_008_create_industry(...):
            ...
    """
    normalized_layer = layer.strip().upper()
    if normalized_layer not in {"B", "F", "BF"}:
        raise ValueError(f"Invalid layer {layer!r} for {tc_id}. Must be 'B', 'F', or 'BF'.")

    meta = FlowCaseMeta(
        tc_id=tc_id,
        title=title,
        layer=normalized_layer,
        module=module,
        submodule=submodule,
        severity=severity,
        description=description.strip(),
        preconditions=tuple(preconditions),
        steps=tuple(steps),
        expected=expected.strip(),
        api_endpoint=api_endpoint,
        route=route,
    )

    def decorator(func: Callable) -> Callable:
        func._flow_case_meta = meta
        # Apply pytest layer marker automatically so `-m B`, `-m F`, `-m BF` work out of the box
        layer_mark = getattr(pytest.mark, normalized_layer)
        return layer_mark(func)

    return decorator


def get_flow_case_meta(item) -> FlowCaseMeta:
    """Extract FlowCaseMeta from a pytest test item, with safe fallback for undecorated tests."""
    func = getattr(item, "obj", None)
    meta = getattr(func, "_flow_case_meta", None) if func is not None else None
    if isinstance(meta, FlowCaseMeta):
        return meta

    nodeid = getattr(item, "nodeid", "unknown")
    return FlowCaseMeta(
        tc_id=getattr(item, "name", "UNKNOWN"),
        title=getattr(item, "name", nodeid),
        layer="BF",
        module="Full Flow",
        submodule=nodeid.split("::")[0],
        severity="Medium",
        description="Automated full-flow test execution check.",
        preconditions=("Frontend and Backend servers are running and reachable.",),
        steps=(f"Run test `{nodeid}` and inspect the failing assertion.",),
        expected="All assertions pass without runtime, contract, or UI errors.",
    )
