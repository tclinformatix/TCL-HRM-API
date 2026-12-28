"""
The three result levels of the suite.

  Defect      a plain `assert`. The test fails and so does the build.
  Parity diff the new frontend behaves differently from the old one. Fails the build.
  Advisory    a UX or hardening observation that is not a written requirement.
              Listed in the report, never fails anything.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List


@dataclass(frozen=True)
class Advisory:
    code: str
    message: str
    where: str  # "Backend" or a frontend key


class AdvisoryLog:
    def __init__(self) -> None:
        self._items: List[Advisory] = []

    def add(self, code: str, message: str, where: str = "Backend") -> None:
        item = Advisory(code, message, where)
        if item not in self._items:
            self._items.append(item)

    @property
    def items(self) -> List[Advisory]:
        return list(self._items)


advisories = AdvisoryLog()
