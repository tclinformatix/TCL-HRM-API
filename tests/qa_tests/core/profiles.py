"""
Which frontend(s) a run targets.

A frontend is always named explicitly (old | new | target). It is never guessed
from the port in the URL.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import List

DEFAULT_OLD_URL = "http://localhost:3000"
DEFAULT_NEW_URL = "http://localhost:3001"
LABELS = {
    "old": "Old stable frontend (TCL-HRM-SITE)",
    "new": "New architecture frontend (TCL-HRM-SITE-TEST)",
    "target": "Single target frontend (architecture not declared)",
}


@dataclass(frozen=True)
class FrontendProfile:
    key: str  # "old" | "new" | "target"
    url: str

    @property
    def label(self) -> str:
        return f"{LABELS[self.key]} @ {self.url}"


def resolve_profiles(fe: str = "", old_url: str = "", new_url: str = "") -> List[FrontendProfile]:
    """
    Order of precedence: CLI argument, then environment.

    FLOW_FE=old|new|both selects explicitly. Without it, FLOW_FRONTEND_URL is used
    as one "target" frontend, which keeps existing `.env` files working.
    """
    fe = (fe or os.getenv("FLOW_FE") or "").strip().lower()
    old_url = (old_url or os.getenv("FLOW_FE_OLD_URL") or DEFAULT_OLD_URL).rstrip("/")
    new_url = (new_url or os.getenv("FLOW_FE_NEW_URL") or DEFAULT_NEW_URL).rstrip("/")

    if fe == "old":
        return [FrontendProfile("old", old_url)]
    if fe == "new":
        return [FrontendProfile("new", new_url)]
    if fe == "both":
        return [FrontendProfile("old", old_url), FrontendProfile("new", new_url)]
    if fe:
        raise ValueError(f"FLOW_FE / --fe must be old, new or both (got {fe!r}).")

    single = (os.getenv("FLOW_FRONTEND_URL") or "").rstrip("/")
    if single:
        return [FrontendProfile("target", single)]
    return [FrontendProfile("new", new_url)]
