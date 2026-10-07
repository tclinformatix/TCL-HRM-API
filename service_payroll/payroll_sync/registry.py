"""
What payroll reads, and how a change to it maps onto calculated payroll records.

Each module whose rows feed the payroll calculation registers a :class:`PayrollSource`
(see ``sources.py``). The tracker in ``tracking.py`` listens to saves and deletes of those
models and, when a change matters to payroll, asks the source which employee and which pay
periods it touches. Anything that lands on a record in a CALCULATED or FINALIZED run becomes
an open :class:`~service_payroll.models.PayrollSyncIssue`.

A source answers three questions:

* ``is_live(obj)`` — does payroll read this row in its current state at all? A DRAFT
  advance or an inactive allowance does not, so creating or deleting one changes nothing.
  A change that flips liveness (an advance becoming DISBURSED) always matters.
* ``tracked_fields`` — the fields payroll reads. An edit that touches none of them (a
  remark, an approval timestamp) is ignored. ``None`` means every concrete field except
  bookkeeping ones.
* ``impacts(obj)`` — which ``(employee, period window)`` pairs the row affects. A window is
  either an explicit pay period or a date range; an open end means "from here on".

Optionally, ``pending(obj)`` — the change is still not something payroll can pick up, so
recalculating does not resolve it. Most inputs are read by the calculation, so a recalculation
takes them in and the warning is done. An emergency advance is not: until it is migrated and
the advance disbursed, recalculating leaves it out exactly as before.
"""

from dataclasses import dataclass
from datetime import date
from typing import Callable, Iterable, Optional

#: Fields never worth flagging: they move on every save or say nothing about money.
BOOKKEEPING_FIELDS = frozenset({
    'id', 'created_at', 'updated_at', 'created_by', 'updated_by',
    'remarks', 'reason', 'approved_at', 'approved_by',
})


@dataclass(frozen=True)
class Impact:
    """One employee, and the pay periods of theirs a change reaches.

    Give ``pay_period_id`` for a row tied to one period, or ``start``/``end`` for a row with
    a validity window; ``None`` on either end leaves it open.
    """

    employee_id: int
    pay_period_id: Optional[int] = None
    start: Optional[date] = None
    end: Optional[date] = None


@dataclass
class PayrollSource:
    key: str
    label: str
    model: type
    impacts: Callable[[object], Iterable[Impact]]
    is_live: Callable[[object], bool] = lambda obj: True
    tracked_fields: Optional[tuple] = None
    describe: Callable[[object], str] = lambda obj: str(obj)
    pending: Optional[Callable[[object], bool]] = None

    def field_names(self):
        """Fields whose change matters. ``status`` is left out on purpose: it matters only
        through ``is_live``, so APPROVED -> PAID on an overtime row (both read by payroll)
        is not a change, while DRAFT -> DISBURSED on an advance is."""
        if self.tracked_fields is not None:
            return self.tracked_fields
        return tuple(
            f.attname for f in self.model._meta.concrete_fields
            if f.name not in BOOKKEEPING_FIELDS and f.attname not in BOOKKEEPING_FIELDS
            and f.name != 'status'
        )


#: model class -> PayrollSource
SOURCES = {}


def register_source(source):
    SOURCES[source.model] = source
    return source


def source_for(model):
    return SOURCES.get(model)


def source_by_key(key):
    return next((s for s in SOURCES.values() if s.key == key), None)
