"""
Old-vs-new frontend comparison.

A test records what a frontend actually did (`observe`). When the same
observation exists for both "old" and "new", the values must be equal. The old
frontend is the reference.

Record only stable facts: messages, paths, payload keys, column names. Never
ids, timestamps or tokens.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Tuple


@dataclass(frozen=True)
class ParityDiff:
    scenario: str
    key: str
    old: Any
    new: Any


class ParityLog:
    def __init__(self) -> None:
        self._seen: Dict[Tuple[str, str], Dict[str, Any]] = {}

    def observe(self, scenario: str, frontend: str, key: str, value: Any) -> None:
        self._seen.setdefault((scenario, key), {})[frontend] = value

    @property
    def compared(self) -> int:
        return sum(1 for seen in self._seen.values() if {"old", "new"} <= seen.keys())

    def diffs(self) -> List[ParityDiff]:
        return [
            ParityDiff(scenario, key, seen["old"], seen["new"])
            for (scenario, key), seen in self._seen.items()
            if {"old", "new"} <= seen.keys() and seen["old"] != seen["new"]
        ]


parity = ParityLog()
