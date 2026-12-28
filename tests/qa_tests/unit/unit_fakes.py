"""Stand-ins the unit tests share, so a rule is described in one place only."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

from service_payroll.models import AttendancePayrollRule


def rule(pay=0, mode=AttendancePayrollRule.MODE_PER_OCCURRENCE, threshold=3, penalty_days=1, penalty_percentage=100, **more):
    """The backend's own rule model, never saved, so its real properties are what gets tested."""
    return AttendancePayrollRule(**{"mode": mode, "pay_percentage": Decimal(str(pay)), "occurrence_threshold": threshold,
                                    "penalty_days": Decimal(str(penalty_days)),
                                    "penalty_percentage": Decimal(str(penalty_percentage)), "status": "absent", **more})


class Rows(list):
    """A list that answers the few queryset calls the rules make. Plain filters are really applied."""

    def filter(self, *_q, **wanted):
        def keeps(row):
            for name, value in wanted.items():
                field, _, test = name.partition("__")
                if test in ("", "in") and hasattr(row, field):
                    actual = getattr(row, field)
                    if (actual not in value) if test else (actual != value):
                        return False
            return True
        return Rows(row for row in self if keeps(row))

    def exclude(self, pk):
        return Rows(row for row in self if row.pk != pk)

    def order_by(self, *_fields):
        return self

    def first(self):
        return self[0] if self else None

    def count(self):  # a queryset's count() takes no argument, a list's does
        return len(self)

    def aggregate(self, _sum):
        return {"installment_amount__sum": sum((row.installment_amount for row in self), Decimal(0)) or None}


def table(*rows):
    """Use as ``monkeypatch.setattr(Model, "objects", table(...))``."""
    found = Rows(rows)
    return SimpleNamespace(filter=found.filter, all=lambda: found, get=lambda **_: found[0])
