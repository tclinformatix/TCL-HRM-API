"""
Rebuilding attendance records in bulk from stored punches.

This replaces the per-employee loop in ``BiotimeService.process_employee_attendance``,
which issued roughly ten to fifteen point queries for each employee for each day:
an existence check on the employee queryset, two separate guard reads for
``is_locked`` and ``is_regularized``, a work-schedule read, a leave check, a *second*
work-schedule read inside ``calculate_late_minutes``, an ``AttendanceSettings.get`` and
a ``PayPeriod`` lookup per employee inside the hours calculation, an unused
``Permission`` query inside overtime creation, and finally a ``select_for_update`` plus
``save()`` - which itself triggered two more queries in ``AttendanceRecord.save``.
Five hundred employees over a month came to roughly 225,000 queries.

Here the query count is fixed - about a dozen per batch - regardless of how many
employees or days the batch covers. Everything is read once, computed in memory, and
written with ``bulk_create`` / ``bulk_update``.

The protection invariant is unchanged and is the thing to be most careful about: a
record that is locked or regularized must never be touched by an automated process.
That is enforced twice here, once when deciding what to write and once in the query
that writes it, exactly as the original did after the incident that motivated it.
"""

from __future__ import annotations

import datetime as dt
import os
import subprocess
from functools import lru_cache
import logging
from collections import defaultdict
from decimal import Decimal
from typing import Iterable, Sequence

from django.db import transaction
from django.db.models import Q
from django.db.models.functions import Least
from django.utils import timezone

from employee.models import EmployeeBasicInformation
from service_leave_management.models import LeaveRequest
from service_payroll.models import OvertimeRecord, OvertimeType, PayPeriod

from .attendance_calculator import DayContext, Punch, compute_day
from .holiday_calendar import HolidayCalendar
from .ingest_coverage import CoverageIndex
from .models import (
    AttendanceRecomputeQueue,
    AttendanceRecord,
    AttendanceRecordRevision,
    AttendanceRecomputeRun,
    AttendanceSettings,
    AttendanceStatus,
    BiotimePunch,
)
from .shift_resolver import company_tz, ownership_window, owning_dates_for, resolve_windows

logger = logging.getLogger(__name__)

#: Fields the sync is allowed to write. Notably absent: ``is_regularized`` and
#: ``is_locked``. An automated run must never clear a human's regularization or
#: reopen a closed payroll period - writing them here is precisely the bug that the
#: regularization-protection test suite exists to catch.
SYNC_WRITABLE_FIELDS = (
    'check_in_time', 'check_out_time', 'status',
    'check_in_method', 'check_out_method',
    'check_in_location', 'check_out_location',
    'workhours', 'overtime_hours', 'late_minutes', 'notes',
    'data_confidence', 'provisional_reason', 'source_punch_count',
)

#: Why a rebuilt day could not be confirmed. Written onto the record and shown to the
#: user, so the wording is the explanation an HR user reads, not a code.
REASON_NOT_FETCHED = (
    'Raw punch data for this day was never fetched from BioTime, so an absence here '
    'is unproven'
)
REASON_PARTIAL_FETCH = (
    'Part of this shift was never fetched from BioTime, so punches may be missing'
)
REASON_LEADING_CHECKOUT = (
    'The first punch of this day is a check-out, so earlier punches are probably missing'
)

OVERTIME_TYPE_NAME = 'Non-Paid Overtime'
OVERTIME_TYPE_CODE = 'NP-OT'


class RecomputeResult:
    """What one recompute batch did, for logging and for the API response."""

    def __init__(self):
        self.created = 0
        self.updated = 0
        self.unchanged = 0
        self.skipped_protected = 0
        self.errors: list[dict] = []
        self.touched_pairs: set[tuple] = set()
        #: Set by recompute_range - the handle an operator needs to roll this back.
        self.run_id: str = ''

    def as_dict(self) -> dict:
        return {
            'created': self.created,
            'updated': self.updated,
            'unchanged': self.unchanged,
            'skipped_protected': self.skipped_protected,
            'error_count': len(self.errors),
            'errors': self.errors[:100],
            'run_id': self.run_id,
        }

    def merge(self, other: 'RecomputeResult') -> 'RecomputeResult':
        self.created += other.created
        self.updated += other.updated
        self.unchanged += other.unchanged
        self.skipped_protected += other.skipped_protected
        self.errors.extend(other.errors)
        self.touched_pairs |= other.touched_pairs
        return self


# ---------------------------------------------------------------------------
# Employee scoping
# ---------------------------------------------------------------------------

def employees_in_scope(company, start: dt.date, end: dt.date, location=None):
    """
    Employees who were actually employed at some point in ``[start, end]``.

    Joined on or before the date, and not terminated, resigned, retired or made
    inactive on or before it - expressed once instead of being rebuilt per date. An
    exit date is the first day gone; the last working day is the day before it.
    """
    queryset = EmployeeBasicInformation.objects.filter(
        employee_company=company,
        employee_joining_date__isnull=False,
        employee_joining_date__lte=end,
    )

    if location is not None:
        queryset = queryset.filter(employee_working_location=location)

    return queryset.annotate(
        employment_end_date=Least(
            'employee_termination_date',
            'employee_resigned_date',
            'employee_retired_date',
            'employee_inactive_date',
        )
    ).filter(
        Q(employment_end_date__isnull=True) | Q(employment_end_date__gt=start)
    )


def _employed_on(employee, date: dt.date) -> bool:
    if employee.employee_joining_date and employee.employee_joining_date > date:
        return False
    end = getattr(employee, 'employment_end_date', None)
    return end is None or end > date


# ---------------------------------------------------------------------------
# The engine
# ---------------------------------------------------------------------------

@transaction.atomic
def recompute_days(company, pairs: Iterable[tuple], *, mark_absent: bool = True,
                   run: 'AttendanceRecomputeRun' = None) -> RecomputeResult:
    """
    Rebuild attendance for a set of ``(employee, date)`` pairs.

    ``pairs`` may contain employee objects or pks. ``mark_absent`` controls whether
    employees with no punches get an absent/leave/holiday record written; the
    real-time poller sets it False (it only ever knows about people who *did* punch),
    while range syncs set it True.
    """
    result = RecomputeResult()
    if run is not None:
        # So a caller that passed its own run - the real-time drain does - gets the handle
        # back in the result, which is what makes a bad batch findable afterwards.
        result.run_id = str(run.run_id)

    normalised = _normalise_pairs(pairs)
    if not normalised:
        return result

    employee_ids = {pk for pk, _ in normalised}
    dates = sorted({date for _, date in normalised})
    start, end = dates[0], dates[-1]

    employees = list(
        EmployeeBasicInformation.objects
        .filter(pk__in=employee_ids)
        .select_related('employee_company', 'employee_working_location')
        .annotate(
            employment_end_date=Least(
                'employee_termination_date',
                'employee_resigned_date',
                'employee_retired_date',
                'employee_inactive_date',
            )
        )
    )
    if not employees:
        return result

    employees_by_id = {e.pk: e for e in employees}
    settings_obj = AttendanceSettings.objects.filter(company=company).first()
    strict = bool(settings_obj and settings_obj.strict_attendance)
    overtime_enabled = bool(settings_obj and settings_obj.overtime_enabled)
    tz = company_tz(company)
    now = timezone.now()
    today = timezone.localtime(now, tz).date()

    # --- everything the calculation needs, read exactly once ---------------
    windows = resolve_windows(employees, dates, tz=tz, company=company)

    calendar = HolidayCalendar(
        company, start, end,
        locations={e.employee_working_location for e in employees if e.employee_working_location},
    ).load_employee_specific(employees)

    punches_by_pair = _load_punches(company, employees, dates, windows)
    leave_days = _load_leave_days(employees, start, end, calendar)
    existing = _load_existing_records(employee_ids, start, end)
    # Locking is a per-row flag, so a closed day is recognised by the company's other
    # locked rows on that date. No new row may appear inside it.
    locked_dates = set(
        AttendanceRecord.objects.filter(
            employee__employee_company=company, date__in=dates, is_locked=True
        ).values_list('date', flat=True)
    )

    # One coverage read for the whole batch. Looking this up per record would reintroduce
    # exactly the per-employee-day query pattern the engine was built to remove, so the
    # windows are loaded once and answered from memory.
    coverage = _coverage_for(company, windows.values())

    # --- compute ----------------------------------------------------------
    to_create: list[AttendanceRecord] = []
    to_update: list[AttendanceRecord] = []
    overtime_rows: list[tuple] = []
    no_overtime_pairs: list[tuple] = []
    pending_deltas: dict = {}

    for employee_id, date in sorted(normalised):
        employee = employees_by_id.get(employee_id)
        if employee is None or not _employed_on(employee, date):
            continue

        record = existing.get((employee_id, date))

        # Guard once, here, rather than with two separate queries per employee.
        if record is not None and record.is_protected:
            result.skipped_protected += 1
            result.errors.append({
                'employee_id': employee.employee_id,
                'date': str(date),
                'error': f"Attendance for {date} is locked or regularized - not modified.",
            })
            continue

        if record is None and date in locked_dates:
            result.skipped_protected += 1
            continue

        window = windows[(employee_id, date)]
        punches = punches_by_pair.get((employee_id, date), ())

        if not punches and window.start_dt > now:
            # The shift has not started (a future day, or later today): nobody is absent yet.
            continue

        moved_away = record is not None and bool(record.source_punch_count)
        if not punches and not mark_absent and not moved_away:
            # ``mark_absent=False`` means "only rewrite days we can actually see punches
            # for". The `record is not None` clause that used to be here inverted that
            # for days with no record yet: a repair pass over history would *create* an
            # absent row for every un-ingested employee-day it touched.
            #
            # A record built from punches that no longer land on this day is the
            # exception: its punches are on disk, a punch-window change filed them under
            # another day, and keeping it would count the same punches twice.
            continue

        location = employee.employee_working_location
        ctx = DayContext(
            now=now,
            today=today,
            is_holiday=calendar.is_off_for(employee, date, location),
            on_leave=date in leave_days.get(employee_id, ()),
            overtime_enabled=overtime_enabled,
            strict=strict,
            # Punches come back from the database in UTC. Without the company zone the
            # notes rendered every punch at UTC wall-clock - six hours early here.
            tz=tz,
        )

        day = compute_day(punches, window, ctx)

        # An automated run must not demote a record a human deliberately set to
        # 'exchanged leave', and must not overwrite an approved leave day.
        if record is not None and record.status == AttendanceStatus.EXCHANGED_LEAVE:
            day.status = AttendanceStatus.EXCHANGED_LEAVE
        elif record is not None and record.status == AttendanceStatus.ON_LEAVE and not punches:
            continue

        if overtime_enabled and day.overtime_hours > 0:
            overtime_rows.append((employee, date, day.overtime_hours))
        else:
            no_overtime_pairs.append((employee_id, date))

        confidence, reason = _confidence_for(window, day, coverage, now)

        if record is None:
            to_create.append(
                _build_record(employee, date, day, punches, confidence, reason)
            )
            result.created += 1
            result.touched_pairs.add((employee_id, date))
        else:
            deltas = _apply(record, day, punches, confidence, reason)
            if deltas:
                to_update.append(record)
                pending_deltas[record.pk] = deltas
                result.updated += 1
                result.touched_pairs.add((employee_id, date))
            else:
                result.unchanged += 1

    # --- write ------------------------------------------------------------
    created_records: list[AttendanceRecord] = []
    if to_create:
        created_records = AttendanceRecord.objects.bulk_create(
            to_create, batch_size=500, ignore_conflicts=True,
        )
        if any(r.pk is None for r in created_records):
            # ignore_conflicts returns instances without primary keys, and the revisions
            # written below are keyed on them. Look the rows up again by employee and date.
            fresh = {
                (r.employee_id, r.date): r
                for r in AttendanceRecord.objects.filter(
                    employee_id__in={r.employee_id for r in created_records},
                    date__in={r.date for r in created_records},
                )
            }
            created_records = [
                fresh[(r.employee_id, r.date)] for r in created_records
                if (r.employee_id, r.date) in fresh
            ]

    safe: list[AttendanceRecord] = []
    if to_update:
        # .mutable() is the second line of defence. Even if the branch above regressed,
        # the SQL itself cannot reach a locked or regularized row - and because
        # bulk_update does not accept a filtered queryset, the ids are narrowed first.
        writable = set(
            AttendanceRecord.objects.mutable()
            .filter(pk__in=[r.pk for r in to_update])
            .values_list('pk', flat=True)
        )
        safe = [r for r in to_update if r.pk in writable]
        result.updated -= (len(to_update) - len(safe))
        result.skipped_protected += (len(to_update) - len(safe))
        if safe:
            AttendanceRecord.objects.bulk_update(safe, list(SYNC_WRITABLE_FIELDS), batch_size=500)

    # Attendance drives pay, and until this existed an automated rebuild could change a
    # day's hours and status leaving no evidence the old values had ever been different:
    # bulk_update fires no signals and reaches no audit trail. One bulk insert per batch
    # buys "what did that run do, and can we undo it".
    _write_revisions(run, created_records, safe, pending_deltas)

    # A calculated payroll run covering these days is now stale. Only rows whose pay
    # fields moved: a confidence or location change alone does not alter pay.
    from service_payroll.payroll_sync.tracking import ATTENDANCE_PAY_FIELDS, flag_attendance
    flag_attendance(created_records, 'CREATED')
    flag_attendance([
        r for r in safe if ATTENDANCE_PAY_FIELDS.intersection(pending_deltas.get(r.pk) or ())
    ])

    if overtime_rows:
        _sync_overtime(company, overtime_rows)
    if no_overtime_pairs:
        _drop_stale_overtime(company, no_overtime_pairs)

    return result


def recompute_range(company, start: dt.date, end: dt.date, location=None,
                    employees=None, *, mark_absent: bool = True,
                    trigger: str = AttendanceRecomputeRun.TRIGGER_SYNC,
                    reason: str = '', actor=None) -> RecomputeResult:
    """
    Rebuild every employee/day in ``[start, end]``, in weekly chunks.

    Chunking bounds peak memory (a month for a large company is otherwise hundreds of
    thousands of in-flight objects) and keeps each transaction short enough not to
    hold row locks across the whole run.

    ``mark_absent`` decides what a day with no stored punches means, and the answer is
    not the same in both directions:

    * **True** - "no punch" means the person did not come in, so write an absence. Right
      after ingesting a range, when the punches on disk are known to be complete.
    * **False** - "no punch" means we have nothing to say about that day, so leave it
      alone. Right for repairing history, where ``BiotimePunch`` only goes back as far
      as the first ingest: with ``True`` every day before that has no punches, and a
      recompute would rewrite months of real attendance to 'absent' and null out the
      check-in and check-out times. Recovering from that needs a restore, not a re-run.

    Callers that have just filled the range themselves (``backfill_biotime_punches``,
    ``sync_biotime``) should pass True. Anything sweeping over history should pass False
    unless it has verified the punches are there.
    """
    result = RecomputeResult()
    if start > end:
        return result

    scope = employees if employees is not None else employees_in_scope(company, start, end, location)
    employee_list = list(scope)
    if not employee_list:
        return result

    # One run row for the whole range, not one per weekly chunk: the operator ran a
    # single command and needs a single thing to point at - and to roll back.
    run = start_run(
        company, trigger=trigger, reason=reason, actor=actor,
        range_start=start, range_end=end, mark_absent=mark_absent,
    )

    chunk_start = start
    while chunk_start <= end:
        chunk_end = min(chunk_start + dt.timedelta(days=6), end)
        chunk_dates = [chunk_start + dt.timedelta(days=i)
                       for i in range((chunk_end - chunk_start).days + 1)]
        pairs = [(e.pk, d) for e in employee_list for d in chunk_dates]
        result.merge(recompute_days(company, pairs, mark_absent=mark_absent, run=run))
        chunk_start = chunk_end + dt.timedelta(days=1)

    finish_run(run, result)
    result.run_id = str(run.run_id)
    return result


def start_run(company, *, trigger, reason='', actor=None,
              range_start=None, range_end=None, mark_absent=True) -> AttendanceRecomputeRun:
    """Open a run so everything it writes is attributable to one reviewable operation."""
    return AttendanceRecomputeRun.objects.create(
        company=company,
        trigger=trigger,
        reason=reason[:255],
        actor=actor,
        range_start=range_start,
        range_end=range_end,
        mark_absent=mark_absent,
        code_version=code_version(),
    )


def finish_run(run: AttendanceRecomputeRun, result: 'RecomputeResult') -> None:
    run.created_count = result.created
    run.updated_count = result.updated
    run.unchanged_count = result.unchanged
    run.skipped_protected_count = result.skipped_protected
    run.finished_at = timezone.now()
    run.save(update_fields=['created_count', 'updated_count', 'unchanged_count',
                            'skipped_protected_count', 'finished_at'])


@lru_cache(maxsize=1)
def code_version() -> str:
    """
    Short identifier of the build that is running.

    Recorded on every run because Celery workers do not reload code: a worker started
    before a fix keeps writing records with the old logic indefinitely, and there was
    previously no way to tell those records apart from correct ones. Observed in
    practice - a worker held a pre-fix calculator for two hours while the fix looked
    deployed.
    """
    try:
        return subprocess.check_output(
            ['git', 'rev-parse', '--short', 'HEAD'],
            cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            stderr=subprocess.DEVNULL, text=True,
        ).strip()[:64]
    except Exception:
        return ''


# ---------------------------------------------------------------------------
# Bulk loaders
# ---------------------------------------------------------------------------

def _normalise_pairs(pairs) -> set[tuple]:
    normalised = set()
    for employee, date in pairs:
        pk = getattr(employee, 'pk', employee)
        if pk is not None and date is not None:
            normalised.add((pk, date))
    return normalised


def _load_punches(company, employees, dates, windows) -> dict:
    """
    Fetch every punch that could belong to any window in this batch, in one query,
    then file each punch under the shift that owns it.

    Filing is by *ownership window*, not by calendar date. That distinction is the
    whole point: a 06:00 punch closing a 22:00 night shift belongs to the previous
    day's record, and the old date-equality filter made it either vanish or become
    the next day's phantom check-in.
    """
    if not windows:
        return {}

    earliest = min(ownership_window(w)[0] for w in windows.values())
    latest = max(ownership_window(w)[1] for w in windows.values())

    rows = (
        BiotimePunch.objects
        .filter(company=company,
                employee_id__in=[e.pk for e in employees],
                punch_time__gte=earliest,
                punch_time__lt=latest)
        .values_list('employee_id', 'punch_time', 'punch_state',
                     'area_alias', 'terminal_alias', 'biotime_id')
        .order_by('punch_time', 'biotime_id')
    )

    windows_by_employee = defaultdict(list)
    for (employee_id, _date), window in windows.items():
        windows_by_employee[employee_id].append(window)

    by_pair = defaultdict(list)
    for employee_id, punch_time, punch_state, area, terminal, biotime_id in rows:
        # Normally one window owns the punch; where adjacent windows overlap the
        # resolver picks the shift the person is most plausibly working.
        for window in owning_dates_for(punch_time, windows_by_employee.get(employee_id, ())):
            by_pair[(employee_id, window.date)].append(Punch(
                punch_time=punch_time,
                punch_state=punch_state,
                area_alias=area or '',
                terminal_alias=terminal or '',
                biotime_id=biotime_id,
            ))

    return by_pair


def _load_leave_days(employees, start: dt.date, end: dt.date, calendar) -> dict:
    """Approved leave, expanded to a per-employee set of dates, in one query.

    A policy that does not count holidays does not charge them, so a day off inside
    such a leave stays a holiday rather than turning into on_leave (the approval
    writes it as a holiday too; the engine must agree).
    """
    leave_days = defaultdict(set)
    by_pk = {e.pk: e for e in employees}
    rows = LeaveRequest.objects.filter(
        employee_id__in=list(by_pk),
        leave_start_date__lte=end,
        leave_end_date__gte=start,
        status='Approved',
    ).values_list('employee_id', 'leave_start_date', 'leave_end_date', 'leave_policy__include_holidays')

    for employee_id, leave_start, leave_end, include_holidays in rows:
        employee = by_pk[employee_id]
        location = employee.employee_working_location
        cursor = max(leave_start, start)
        stop = min(leave_end, end)
        while cursor <= stop:
            if include_holidays or not calendar.is_off_for(employee, cursor, location):
                leave_days[employee_id].add(cursor)
            cursor += dt.timedelta(days=1)

    return leave_days


def _load_existing_records(employee_ids, start: dt.date, end: dt.date) -> dict:
    return {
        (record.employee_id, record.date): record
        for record in AttendanceRecord.objects.filter(
            employee_id__in=employee_ids, date__range=(start, end)
        )
    }


# ---------------------------------------------------------------------------
# Writing
# ---------------------------------------------------------------------------

def _method_for(punches) -> str:
    return 'biometric' if punches else ''


def _coverage_for(company, windows) -> CoverageIndex:
    """Coverage across every ownership window in this batch, in one query."""
    bounds = [ownership_window(w) for w in windows]
    if not bounds:
        return CoverageIndex(company, timezone.now(), timezone.now())
    return CoverageIndex(company, min(b[0] for b in bounds), max(b[1] for b in bounds))


def _confidence_for(window, day, coverage: CoverageIndex, now):
    """
    How far this rebuilt day can be trusted, and why.

    The distinction that matters is between "nobody punched" and "we never asked". They
    are identical in the punch table and lead to opposite conclusions - the second is how
    a whole company was recorded as arriving after lunch on 31 Aug 2026, when a rolling
    48-hour reconcile was the deepest ingest that had ever run.
    """
    lower, upper = ownership_window(window)

    # Only ever ask for coverage of time that has actually happened. A shift window runs
    # to three hours past shift end, so for any day still in progress part of it is in
    # the future - and demanding coverage of the future would mark every current day
    # provisional, turning the flag into background noise on exactly the screen people
    # look at most.
    upper = min(upper, now)
    if upper <= lower:
        return AttendanceRecord.CONFIDENCE_CONFIRMED, ''

    if coverage.predates_tracking(lower, upper):
        # Entirely older than the first fetch this company ever recorded, so its
        # completeness is unknown rather than known-bad. Flagging every pre-tracking
        # record as suspect would drown the flag that matters.
        return AttendanceRecord.CONFIDENCE_UNVERIFIED, ''

    if not coverage.covers(lower, upper):
        reason = REASON_NOT_FETCHED if not day.check_in_time else REASON_PARTIAL_FETCH
        return AttendanceRecord.CONFIDENCE_PROVISIONAL, reason

    if day.leading_checkout:
        return AttendanceRecord.CONFIDENCE_PROVISIONAL, REASON_LEADING_CHECKOUT

    return AttendanceRecord.CONFIDENCE_CONFIRMED, ''


def _build_record(employee, date, day, punches, confidence, reason) -> AttendanceRecord:
    return AttendanceRecord(
        employee=employee,
        date=date,
        check_in_time=day.check_in_time,
        check_out_time=day.check_out_time,
        status=day.status,
        check_in_method=_method_for(punches),
        check_out_method=_method_for(punches) if day.check_out_time else '',
        check_in_location=day.check_in_location or 'N/A',
        check_out_location=day.check_out_location or 'N/A',
        workhours=day.workhours,
        overtime_hours=day.overtime_hours,
        late_minutes=day.late_minutes,
        is_regularized=False,
        notes=day.notes,
        data_confidence=confidence,
        provisional_reason=reason,
        source_punch_count=len(punches),
    )


def _write_revisions(run, created, updated, deltas_by_pk) -> None:
    """Append one revision row per record this run actually changed."""
    if run is None:
        return

    rows = [
        AttendanceRecordRevision(record=record, run=run, created_record=True, deltas={})
        for record in created if record.pk is not None
    ]
    rows.extend(
        AttendanceRecordRevision(
            record=record, run=run, created_record=False,
            deltas=deltas_by_pk.get(record.pk, {}),
        )
        for record in updated
    )

    if rows:
        AttendanceRecordRevision.objects.bulk_create(rows, batch_size=500)


def _apply(record: AttendanceRecord, day, punches, confidence, reason) -> dict:
    """
    Copy the computed day onto an existing record; return the fields that moved.

    Returning the diff rather than a bool serves two purposes. Emptiness still means
    "do not write" - every ``AttendanceRecord`` save fires a ``sync_provider`` signal
    that writes a SyncOutbox row, queues a Celery task and opens an individual HTTPS
    POST to the ERP, so a thousand-employee sync that rewrote unchanged rows produced a
    thousand of each on the same queue the sync was running on. And the diff itself is
    what gets stored as the revision, so the audit trail costs no extra comparison.

    Values are rendered with ``_jsonable`` because the diff is persisted as JSON.
    """
    desired = {
        'check_in_time': day.check_in_time,
        'check_out_time': day.check_out_time,
        'status': day.status,
        'check_in_method': _method_for(punches),
        'check_out_method': _method_for(punches) if day.check_out_time else '',
        'check_in_location': day.check_in_location or 'N/A',
        'check_out_location': day.check_out_location or 'N/A',
        'workhours': day.workhours,
        'overtime_hours': day.overtime_hours,
        'late_minutes': day.late_minutes,
        'notes': day.notes,
        'data_confidence': confidence,
        'provisional_reason': reason,
        'source_punch_count': len(punches),
    }

    deltas: dict = {}
    for field, value in desired.items():
        current = getattr(record, field)
        if field in ('workhours', 'overtime_hours'):
            # Stored as Decimal, computed as float - compare numerically or every
            # record looks changed on every run.
            if current is None or abs(Decimal(str(value)) - current) > Decimal('0.005'):
                deltas[field] = [_jsonable(current), _jsonable(value)]
                setattr(record, field, value)
            continue
        if current != value:
            deltas[field] = [_jsonable(current), _jsonable(value)]
            setattr(record, field, value)

    return deltas


def _jsonable(value):
    """Render a field value for storage in the revision's JSON diff."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (dt.datetime, dt.date)):
        return value.isoformat()
    return str(value)


def _drop_stale_overtime(company, pairs: Sequence[tuple]) -> None:
    """
    A day that no longer has overtime must not keep the pending record an earlier
    computation created for it. Approved or paid records are someone's decision and stay.
    """
    wanted = set(pairs)
    # employee/date __in is a superset of the pairs; the exact match is made in Python
    # rather than with one OR per pair, which does not scale to a month of a large company.
    candidates = OvertimeRecord.objects.filter(
        employee_id__in={e for e, _ in wanted},
        overtime_date__in={d for _, d in wanted},
        overtime_type__company=company, overtime_type__overtime_code=OVERTIME_TYPE_CODE,
        status='PENDING',
    ).values_list('pk', 'employee_id', 'overtime_date')
    stale = [pk for pk, emp, day in candidates if (emp, day) in wanted]
    if stale:
        OvertimeRecord.objects.filter(pk__in=stale).delete()


def _sync_overtime(company, rows: Sequence[tuple]) -> None:
    """
    Create or update overtime records for the batch.

    The old per-employee version also ran a ``Permission`` query and a
    ``get_users_with_permission`` call whose result it never read - pure cost, once per
    employee per day.
    """
    overtime_type, _ = OvertimeType.objects.get_or_create(
        company=company,
        overtime_code=OVERTIME_TYPE_CODE,
        defaults={'overtime_name': OVERTIME_TYPE_NAME},
    )

    dates = [date for _, date, _ in rows]
    periods = list(PayPeriod.objects.filter(
        company=company, status='OPEN',
        start_date__lte=max(dates), end_date__gte=min(dates),
    ))

    def period_for(date):
        for period in periods:
            if period.start_date <= date <= period.end_date:
                return period
        return None

    existing = {
        (record.employee_id, record.overtime_date): record
        for record in OvertimeRecord.objects.filter(
            employee_id__in={e.pk for e, _, _ in rows},
            overtime_type=overtime_type,
            overtime_date__in=set(dates),
        )
    }

    to_create, to_update = [], []
    for employee, date, hours in rows:
        period = period_for(date)
        if period is None:
            # No open pay period covers this day; overtime is recorded when one opens.
            continue

        record = existing.get((employee.pk, date))
        value = Decimal(str(round(hours, 2)))

        if record is None:
            to_create.append(OvertimeRecord(
                employee=employee,
                overtime_type=overtime_type,
                pay_period=period,
                overtime_date=date,
                hours_worked=value,
                hourly_rate=Decimal('0'),
                total_amount=Decimal('0'),
            ))
        elif record.status in ('APPROVED', 'PAID'):
            # Someone signed off on these hours; an automated recompute does not
            # silently rewrite them back to pending.
            continue
        elif record.hours_worked != value:
            record.hours_worked = value
            record.hourly_rate = Decimal('0')
            record.approved_at = None
            record.approved_by = None
            to_update.append(record)

    if to_create:
        OvertimeRecord.objects.bulk_create(to_create, batch_size=500, ignore_conflicts=True)
    if to_update:
        OvertimeRecord.objects.bulk_update(
            to_update, ['hours_worked', 'hourly_rate', 'approved_at', 'approved_by'],
            batch_size=500,
        )


# ---------------------------------------------------------------------------
# Dirty-set queue
# ---------------------------------------------------------------------------

def enqueue_recompute(pairs: Iterable[tuple], reason: str = '') -> int:
    """Mark ``(employee, date)`` pairs as needing a rebuild. Idempotent."""
    normalised = _normalise_pairs(pairs)
    if not normalised:
        return 0

    AttendanceRecomputeQueue.objects.bulk_create(
        [AttendanceRecomputeQueue(employee_id=pk, date=date, reason=reason[:100])
         for pk, date in normalised],
        ignore_conflicts=True,
        batch_size=1000,
    )
    return len(normalised)
