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
from dataclasses import dataclass, replace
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


@dataclass(frozen=True)
class PunchPolicy:
    """
    Which punches a shift accepts, from AttendanceSettings or a location's override.

    This used to be a hardcoded three hours either side of the shift, and a punch
    outside every window was dropped without trace: a 00:03 punch against a 10:00-18:00
    shift belonged to no day at all, and the day was marked absent.
    """

    #: ``None`` means any time - the limit is the neighbouring day's boundary.
    before: Optional[dt.timedelta] = None
    after: Optional[dt.timedelta] = None
    #: Where one attendance day hands over to the next, for shifts that do not cross it.
    day_start: dt.time = dt.time(0, 0)

    @classmethod
    def from_settings(cls, settings_obj) -> 'PunchPolicy':
        if settings_obj is None:
            return cls()

        def minutes(value):
            return None if value is None else dt.timedelta(minutes=value)

        return cls(
            before=minutes(settings_obj.punch_before_shift_minutes),
            after=minutes(settings_obj.punch_after_shift_minutes),
            day_start=settings_obj.day_start_time or dt.time(0, 0),
        )


DEFAULT_POLICY = PunchPolicy()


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
    #: The punch times this shift owns, set by :func:`resolve_windows` from the
    #: neighbouring days and the punch policy. ``None`` on a bare ``build_window``.
    own_lower: Optional[dt.datetime] = None
    own_upper: Optional[dt.datetime] = None
    policy: PunchPolicy = DEFAULT_POLICY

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


def _day_boundary(earlier: ShiftWindow, later: ShiftWindow, policy: PunchPolicy,
                  tz: dt.tzinfo) -> dt.datetime:
    """
    Where ``earlier``'s day hands over to ``later``'s, for consecutive dates.

    The configured day start when it falls in the gap between the two shifts - so a
    00:03 punch after a 10:00-18:00 shift is the next day's, as BioTime shows it. When
    the day start falls *inside* a shift (a 22:00-06:00 night shift, a 24-hour shift)
    the shift keeps its own punches and the handover moves to the middle of the gap
    instead, which keeps the 06:00 check-out on the shift's start date.
    """
    cutoff = make_aware_in(dt.datetime.combine(later.date, policy.day_start), tz)
    if earlier.end_dt <= cutoff <= later.start_dt:
        return cutoff
    if earlier.end_dt >= later.start_dt:
        return later.start_dt
    return earlier.end_dt + (later.start_dt - earlier.end_dt) / 2


def _with_ownership(window: ShiftWindow, previous: ShiftWindow, following: ShiftWindow,
                    policy: PunchPolicy, tz: dt.tzinfo) -> ShiftWindow:
    lower = _day_boundary(previous, window, policy, tz)
    upper = _day_boundary(window, following, policy, tz)
    if policy.before is not None:
        lower = max(lower, window.start_dt - policy.before)
    if policy.after is not None:
        upper = min(upper, window.end_dt + policy.after)
    return replace(window, own_lower=lower, own_upper=max(upper, lower), policy=policy)


def ownership_window(window: ShiftWindow) -> tuple[dt.datetime, dt.datetime]:
    """
    The half-open interval ``[start, end)`` of punch times that belong to this shift.

    An attendance record is filed under its **shift start date** (the confirmed
    convention), so a 22:00 Mar-3 -> 06:00 Mar-4 shift owns its 06:00 punch as a
    check-out rather than letting it become Mar-4's check-in.

    With no limits configured, consecutive days' windows meet exactly, so every punch
    belongs to one day and none to two. Limits from the punch policy cut each window
    back to that far either side of the shift; punches left outside are ignored, which
    is now an admin's choice rather than a hardcoded three hours.
    """
    if window.own_lower is not None and window.own_upper is not None:
        return window.own_lower, window.own_upper

    # A window built on its own has no neighbours to meet, so assume the same shift
    # either side - the common case, and what an unchanged schedule means.
    tz = window.start_dt.tzinfo
    if getattr(tz, 'zone', None):
        tz = pytz.timezone(tz.zone)  # the zone, not the fixed offset pytz attached
    previous = build_window(window.employee_id, window.date - dt.timedelta(days=1), window.workshift, tz)
    following = build_window(window.employee_id, window.date + dt.timedelta(days=1), window.workshift, tz)
    resolved = _with_ownership(window, previous, following, window.policy, tz)
    return resolved.own_lower, resolved.own_upper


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

    source_company = company or getattr(employees[0], 'employee_company', None)
    if tz is None:
        tz = company_tz(source_company) if source_company else timezone.get_default_timezone()

    company_policy, location_policies = load_punch_policies(source_company)

    # Each day's ownership ends where the next day's begins, so the shifts either side
    # of the requested range are resolved too - read in the same query.
    one_day = dt.timedelta(days=1)
    employee_ids = [e.pk for e in employees]
    schedules_by_employee: dict[int, list] = {}
    for schedule in (
        EmployeeWorkSchedule.objects
        .filter(_overlap_q(dates[0] - one_day, dates[-1] + one_day), employee_id__in=employee_ids)
        .select_related('workshift')
    ):
        schedules_by_employee.setdefault(schedule.employee_id, []).append(schedule)

    for candidates in schedules_by_employee.values():
        candidates.sort(key=_schedule_sort_key, reverse=True)

    def window_for(employee, candidates, date):
        workshift = None
        for schedule in candidates:
            if _covers(schedule, date) and schedule.workshift_id:
                workshift = schedule.workshift
                break
        return build_window(employee.pk, date, workshift, tz)

    windows = {}
    for employee in employees:
        candidates = schedules_by_employee.get(employee.pk, ())
        policy = location_policies.get(
            getattr(employee, 'employee_working_location_id', None), company_policy,
        )
        bare = {}
        for date in dates:
            for day in (date - one_day, date, date + one_day):
                if day not in bare:
                    bare[day] = window_for(employee, candidates, day)
        for date in dates:
            windows[(employee.pk, date)] = _with_ownership(
                bare[date], bare[date - one_day], bare[date + one_day], policy, tz,
            )

    return windows


def load_punch_policies(company) -> tuple[PunchPolicy, dict]:
    """
    ``(company_policy, {location_id: policy})`` for one company.

    The company's AttendanceSettings is usually already cached on the instance by
    :func:`company_tz`, so this is normally one query for the location overrides.
    """
    if company is None:
        return DEFAULT_POLICY, {}

    from attendance.models import AttendanceSettings, LocationAttendanceSettings

    try:
        company_policy = PunchPolicy.from_settings(company.attendance_settings)
    except AttendanceSettings.DoesNotExist:
        company_policy = DEFAULT_POLICY

    location_policies = {
        row.location_id: PunchPolicy.from_settings(row)
        for row in LocationAttendanceSettings.objects.filter(company=company)
    }
    return company_policy, location_policies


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
