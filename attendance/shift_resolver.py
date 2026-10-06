"""
Resolving *which shift an employee is on* for a given date, and *which date owns a
given punch*.

Before this module the same lookup was copy-pasted into eight places (the BioTime
service twice, six report/export sites), each with slightly different bugs, and each
issuing its own query per employee per day. All of them shared three defects:

1. ``effective_to__gte=date`` with no ``isnull`` branch. ``EmployeeWorkSchedule.effective_to``
   is nullable, so an open-ended current schedule matched *nothing* and the employee
   silently fell through to a hardcoded 10:00-18:00 day shift. For a night-shift
   employee that is not a small error - every punch lands outside the assumed window.
2. Night shifts were detected from the ``is_night_shift`` flag alone. A 22:00-06:00
   shift with the flag unticked produced ``end - start = -16 hours``, which the reports
   rendered as a negative duty duration.
3. 24-hour shifts (``start_time == end_time``) were detected in the sync layer and not
   in the reporting layer, so the same shift was 24 hours in one place and 0 hours in
   another.

Everything here derives shift shape from the *times*, treats the flag as a hint rather
than the truth, and resolves in bulk.
"""

from __future__ import annotations

import datetime as dt
import logging
from dataclasses import dataclass
from typing import Iterable, Optional

import pytz
from django.db.models import Q
from django.utils import timezone

from employee.models import EmployeeWorkSchedule

logger = logging.getLogger(__name__)


#: Used when an employee has no resolvable work schedule. Matches the fallback the
#: old code applied inline, kept so behaviour does not change for those employees.
DEFAULT_START_TIME = dt.time(10, 0)
DEFAULT_END_TIME = dt.time(18, 0)
DEFAULT_GRACE_MINUTES = 15
DEFAULT_BREAK_MINUTES = 60

#: How far either side of a shift a punch may fall and still belong to that shift.
#: Someone who arrives an hour early or lingers an hour after their shift is still
#: punching for *that* shift, not the next one. Both are clamped so that consecutive
#: days can never claim the same punch - see :func:`ownership_window`.
DEFAULT_LOOKBACK = dt.timedelta(hours=3)
DEFAULT_LOOKAHEAD = dt.timedelta(hours=3)


def company_tz(company) -> dt.tzinfo:
    """
    The one timezone the whole attendance pipeline works in.

    This previously differed *within a single comparison*: punches were made aware
    with ``timezone.make_aware`` (Django's ``TIME_ZONE``) while the expected shift
    start was built with ``pytz.timezone(attendance_settings.time_zone)``. Whenever
    those two differed, lateness was computed against the wrong clock.
    """
    tz_name = None
    settings_obj = getattr(company, 'attendance_settings', None)
    if settings_obj is not None:
        tz_name = settings_obj.time_zone

    if not tz_name:
        return timezone.get_default_timezone()

    try:
        return pytz.timezone(tz_name)
    except pytz.UnknownTimeZoneError:
        logger.warning(
            "Company %s has an unusable attendance timezone %r; falling back to %s",
            getattr(company, 'pk', '?'), tz_name, timezone.get_default_timezone_name(),
        )
        return timezone.get_default_timezone()


def make_aware_in(naive: dt.datetime, tz: dt.tzinfo) -> dt.datetime:
    """Localise a naive datetime, tolerating DST gaps rather than raising mid-sync."""
    if timezone.is_aware(naive):
        return naive.astimezone(tz)
    if hasattr(tz, 'localize'):
        # pytz: is_dst=None would raise on ambiguous/non-existent local times, which
        # happens twice a year and must not take a sync down.
        return tz.localize(naive, is_dst=False)
    return naive.replace(tzinfo=tz)


@dataclass(frozen=True)
class ShiftWindow:
    """One employee's working window on one calendar date, fully resolved."""

    employee_id: int
    date: dt.date
    start_dt: dt.datetime
    end_dt: dt.datetime
    grace_dt: dt.datetime
    break_minutes: int
    is_night: bool
    is_24h: bool
    flexible: bool
    workshift: object = None
    #: ``'assigned'`` when a real EmployeeWorkSchedule backed this, ``'default'`` when
    #: we fell back. Surfacing this is what makes a misconfigured schedule visible
    #: instead of silently producing plausible-looking wrong numbers.
    source: str = 'assigned'

    @property
    def duration_hours(self) -> float:
        return (self.end_dt - self.start_dt).total_seconds() / 3600

    @property
    def crosses_midnight(self) -> bool:
        return self.end_dt.date() > self.start_dt.date()


def _shift_shape(start_time: dt.time, end_time: dt.time, is_night_flag: bool):
    """
    Classify a shift from its times.

    Returns ``(is_night, is_24h)``. The ``is_night_shift`` flag is honoured but never
    required: a shift whose end is at or before its start demonstrably crosses
    midnight regardless of what the flag says.
    """
    if start_time == end_time:
        # A zero-length shift is meaningless; BioTime installations use this to mean
        # "on duty for the full 24 hours from start_time".
        return False, True
    is_night = bool(is_night_flag) or end_time < start_time
    return is_night, False


def build_window(employee_id: int, date: dt.date, workshift, tz: dt.tzinfo) -> ShiftWindow:
    """Construct the window for one employee/date from a (possibly missing) workshift."""
    if workshift is not None:
        start_time = workshift.start_time
        end_time = workshift.end_time
        grace = workshift.grace_period_minutes or 0
        break_minutes = workshift.break_duration_minutes or 0
        flexible = bool(getattr(workshift, 'flexible_hours', False))
        is_night, is_24h = _shift_shape(start_time, end_time, workshift.is_night_shift)
        source = 'assigned'
    else:
        start_time, end_time = DEFAULT_START_TIME, DEFAULT_END_TIME
        grace = DEFAULT_GRACE_MINUTES
        break_minutes = DEFAULT_BREAK_MINUTES
        flexible = False
        is_night, is_24h = False, False
        source = 'default'

    start_dt = make_aware_in(dt.datetime.combine(date, start_time), tz)

    if is_24h:
        end_dt = start_dt + dt.timedelta(hours=24)
    else:
        end_dt = make_aware_in(dt.datetime.combine(date, end_time), tz)
        if is_night and end_dt <= start_dt:
            end_dt += dt.timedelta(days=1)

    return ShiftWindow(
        employee_id=employee_id,
        date=date,
        start_dt=start_dt,
        end_dt=end_dt,
        grace_dt=start_dt + dt.timedelta(minutes=grace),
        break_minutes=break_minutes,
        is_night=is_night,
        is_24h=is_24h,
        flexible=flexible,
        workshift=workshift,
        source=source,
    )


def ownership_window(window: ShiftWindow) -> tuple[dt.datetime, dt.datetime]:
    """
    The half-open interval ``[start, end)`` of punch times that belong to this shift.

    An attendance record is filed under its **shift start date** (the confirmed
    convention), so a 22:00 Mar-3 -> 06:00 Mar-4 shift owns punches from ~19:00 Mar-3
    to ~09:00 Mar-4, and the 06:00 punch is that shift's check-out rather than Mar-4's
    check-in.

    The old code approximated this with two overlapping conditions where the second
    was a strict superset of the first, and nothing stopped the following day from
    claiming the previous night's early-morning punches.

    A 24-hour shift owns exactly ``[start, start + 24h)`` - no slack, because any
    slack would overlap the adjacent day's identical window.
    """
    if window.is_24h:
        return window.start_dt, window.end_dt

    lookback = DEFAULT_LOOKBACK
    lookahead = DEFAULT_LOOKAHEAD

    # Never let the slack reach halfway into the neighbouring day's window, or two
    # consecutive days would both claim the same punch.
    gap = dt.timedelta(days=1) - (window.end_dt - window.start_dt)
    if gap < (lookback + lookahead):
        half = max(gap / 2, dt.timedelta(0))
        lookback = lookahead = half

    return window.start_dt - lookback, window.end_dt + lookahead


def _schedule_sort_key(schedule):
    """
    Rank overlapping schedules: current first, then latest start, then newest row.

    ``bulk_employee_workshift`` writes ``is_current=False`` unless the caller passes
    the literal string ``"true"``, so relying on ``is_current`` alone would drop a
    correctly-assigned shift. Preferring it while still falling back keeps both the
    tidy and the untidy data working.
    """
    return (
        1 if schedule.is_current else 0,
        schedule.effective_from or dt.date.min,
        schedule.pk or 0,
    )


def _overlap_q(start: dt.date, end: dt.date) -> Q:
    """Schedules covering any part of ``[start, end]``, treating NULL bounds as open."""
    return (
        (Q(effective_from__isnull=True) | Q(effective_from__lte=end))
        & (Q(effective_to__isnull=True) | Q(effective_to__gte=start))
    )


def _covers(schedule, date: dt.date) -> bool:
    if schedule.effective_from and schedule.effective_from > date:
        return False
    if schedule.effective_to and schedule.effective_to < date:
        return False
    return True


def resolve_windows(employees, dates, tz: Optional[dt.tzinfo] = None, company=None) -> dict:
    """
    Resolve every ``(employee, date)`` window in **one** query.

    ``employees`` is any iterable of EmployeeBasicInformation; ``dates`` any iterable
    of dates. Returns ``{(employee_id, date): ShiftWindow}``.

    This replaces one ``EmployeeWorkSchedule.objects.filter(...).first()`` per employee
    per day - the single largest contributor to the old sync's query count.
    """
    employees = list(employees)
    dates = sorted(set(dates))
    if not employees or not dates:
        return {}

    if tz is None:
        source_company = company or getattr(employees[0], 'employee_company', None)
        tz = company_tz(source_company) if source_company else timezone.get_default_timezone()

    employee_ids = [e.pk for e in employees]
    schedules_by_employee: dict[int, list] = {}
    for schedule in (
        EmployeeWorkSchedule.objects
        .filter(_overlap_q(dates[0], dates[-1]), employee_id__in=employee_ids)
        .select_related('workshift')
    ):
        schedules_by_employee.setdefault(schedule.employee_id, []).append(schedule)

    for candidates in schedules_by_employee.values():
        candidates.sort(key=_schedule_sort_key, reverse=True)

    windows = {}
    for employee in employees:
        candidates = schedules_by_employee.get(employee.pk, ())
        for date in dates:
            workshift = None
            for schedule in candidates:
                if _covers(schedule, date) and schedule.workshift_id:
                    workshift = schedule.workshift
                    break
            windows[(employee.pk, date)] = build_window(employee.pk, date, workshift, tz)

    return windows


def resolve_window(employee, date: dt.date) -> ShiftWindow:
    """Single-pair convenience wrapper. Prefer :func:`resolve_windows` in any loop."""
    return resolve_windows([employee], [date])[(employee.pk, date)]


#: Used when no work schedule can be resolved, matching the fallbacks the manual-entry
#: paths applied inline.
FALLBACK_STANDARD_HOURS = 8.0
FALLBACK_BREAK_MINUTES = 60


def standard_hours_for(window: ShiftWindow) -> float:
    """Contracted hours for a shift, net of its break."""
    return max(0.0, window.duration_hours - (window.break_minutes / 60))


def shift_metrics(employee, date: dt.date) -> tuple[float, int]:
    """
    ``(standard_hours, break_minutes)`` for one employee on one date.

    The pair every manual-entry, bulk-upload and regularization path needs. Each of
    them used to inline its own copy of this, and every copy shared two defects: the
    schedule lookup ignored NULL ``effective_to`` (so open-ended schedules were
    invisible), and the duration only rolled past midnight when ``is_night_shift`` was
    explicitly ticked - leaving a 24-hour shift at ``start == end`` computing a
    duration of zero, and therefore counting every worked hour as overtime.
    """
    try:
        window = resolve_window(employee, date)
    except Exception:
        logger.exception("Could not resolve a shift for employee %s on %s",
                         getattr(employee, 'pk', employee), date)
        return FALLBACK_STANDARD_HOURS, FALLBACK_BREAK_MINUTES

    if window.workshift is None:
        return FALLBACK_STANDARD_HOURS, FALLBACK_BREAK_MINUTES

    return standard_hours_for(window), window.break_minutes


def owning_dates_for(punch_time: dt.datetime, candidate_windows: Iterable[ShiftWindow]):
    """
    Which of ``candidate_windows`` owns ``punch_time``.

    Normally exactly one. If the slack windows of two adjacent days still overlap
    (possible for shifts longer than ~21 hours), the punch goes to the shift whose
    start is nearest at or before it - the shift the person is most plausibly working.
    """
    matches = [
        window for window in candidate_windows
        if ownership_window(window)[0] <= punch_time < ownership_window(window)[1]
    ]
    if len(matches) <= 1:
        return matches

    started = [w for w in matches if w.start_dt <= punch_time]
    if started:
        return [max(started, key=lambda w: w.start_dt)]
    return [min(matches, key=lambda w: w.start_dt)]


def allowed_checkout_dates(employee, date):
    """
    Calendar dates a check-out for ``date`` may fall on: the date itself, plus the
    next day when the employee's shift that day crosses midnight.
    """
    allowed = {date}
    try:
        window = resolve_window(employee, date)
    except Exception:
        return allowed
    if window.workshift is not None and window.end_dt.date() > date:
        allowed.add(window.end_dt.date())
    return allowed
