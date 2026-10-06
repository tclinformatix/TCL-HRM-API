"""
One-shot repair for attendance records that the BioTime sync wrongly de-regularized.

Background
----------
``process_employee_attendance`` guarded its "refine non-punching employees" branch
with ``not existing.is_locked or not existing.is_regularized``. De Morgan says that
protective ``else`` is only reachable when a row is locked *and* regularized at the
same time, so an ordinary manual record (regularized, not yet locked) fell straight
into the destructive mass-UPDATE, which set::

    status='absent', check_in_method='', check_out_method='',
    check_in_location='N/A', check_out_location='N/A',
    workhours=0, overtime_hours=0, late_minutes=0,
    is_regularized=False, notes='Auto-marked absent - No punch records found'

Two columns it never touched are the reason recovery is possible at all:
``manually_attendance_notes`` (so the manual evidence survived) and
``check_in_time`` / ``check_out_time`` (so the entered times survived).

What this module does
---------------------
Finds rows that carry manual evidence but read ``is_regularized=False``, restores as
much of their content as the surviving evidence allows, and re-flags them.
Restoration is best-effort and tiered:

``crud_log``      the ``manual-attendance/update`` endpoint logs full ``new_values``;
                  restore from the newest such entry. Fully faithful.
``regularization`` an approved AttendanceRegularizationRequest holds the approved
                  values; restore from those.
``recomputed``    only the surviving check-in/out times remain: recompute status and
                  hours from them and the employee's workshift.
``flag_only``     nothing recoverable. The row is re-flagged as regularized so no
                  further automated run can touch it, and it is reported for manual
                  re-entry by HR.

Note that ``manual-attendance``'s create, bulk-update and bulk-upload endpoints log
only ``{action, employee_id, date}`` with no values, so records from those paths
land in ``recomputed`` or ``flag_only`` rather than ``crud_log``.
"""

import logging
from datetime import datetime, timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

logger = logging.getLogger(__name__)

BATCH_SIZE = 500

#: The exact shape the destructive mass-UPDATE left behind.
CLOBBER_NOTE_PREFIX = 'Auto-marked absent'

TIER_CRUD_LOG = 'crud_log'
TIER_REGULARIZATION = 'regularization'
TIER_RECOMPUTED = 'recomputed'
TIER_FLAG_ONLY = 'flag_only'

#: Shared with the audit writers so a log payload and a restore can never drift.
from attendance.audit_snapshot import ATTENDANCE_RESTORABLE_FIELDS as _RESTORABLE_FIELDS


def _parse_datetime(value):
    """Parse a datetime out of a CRUDLog JSON payload, which stores ``str(value)``."""
    if not value or value in ('None', 'null'):
        return None
    if isinstance(value, datetime):
        return value
    for fmt in ('%Y-%m-%d %H:%M:%S%z', '%Y-%m-%d %H:%M:%S.%f%z',
                '%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M:%S.%f'):
        try:
            parsed = datetime.strptime(str(value), fmt)
        except ValueError:
            continue
        if timezone.is_naive(parsed):
            parsed = timezone.make_aware(parsed)
        return parsed
    return None


def _canonical_status(value):
    """
    Map a status recovered from historical evidence onto the canonical spelling.

    Audit-log payloads were written when the legacy space-separated spellings were
    still in use, so restoring them verbatim would reintroduce 'on leave' /
    'half day' / 'exchanged leave' immediately after the normalisation migration
    cleaned them up.
    """
    from attendance.models import LEGACY_ATTENDANCE_STATUS_MAP

    if not value:
        return value
    return LEGACY_ATTENDANCE_STATUS_MAP.get(str(value).strip(), value)


def _parse_decimal(value):
    if value in (None, '', 'None', 'null'):
        return None
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return None


def _window_for(record):
    """
    The shift window this record falls in, via the shared resolver.

    Was an inline EmployeeWorkSchedule lookup that ignored NULL ``effective_to``, so a
    repaired record belonging to an employee on an open-ended schedule was recomputed
    against a default day shift rather than their real one.
    """
    from attendance.shift_resolver import resolve_window

    return resolve_window(record.employee, record.date)


def _recompute_hours(record, window):
    """
    Net work hours and overtime from the surviving times.

    Mirrors the rule used when the entry was originally made
    (``ManualAttendanceUtils.create_attendance_record``): gross minutes less the
    shift's break, with overtime measured against the shift's standard length.
    """
    from attendance.shift_resolver import (
        FALLBACK_BREAK_MINUTES, FALLBACK_STANDARD_HOURS, standard_hours_for,
    )

    if not (record.check_in_time and record.check_out_time):
        return 0.0, 0.0

    total_minutes = int((record.check_out_time - record.check_in_time).total_seconds() / 60)

    if window is not None and window.workshift is not None:
        break_minutes = window.break_minutes
        standard_hours = standard_hours_for(window)
    else:
        break_minutes = FALLBACK_BREAK_MINUTES
        standard_hours = FALLBACK_STANDARD_HOURS

    work_hours = round(max(0, total_minutes - break_minutes) / 60, 2)
    return work_hours, round(max(0, work_hours - standard_hours), 2)


def _recompute_status(record, window):
    from attendance.attendance_calculator import late_minutes_for
    from attendance.models import AttendanceStatus

    if not record.check_in_time:
        return None
    if window is None or window.workshift is None or window.flexible:
        return AttendanceStatus.PRESENT

    # Was rebuilt from ``localtime(check_in).replace(hour=..., minute=...)``, which
    # pins the grace cutoff to the *check-in's* calendar day. For a night shift whose
    # check-out lands after midnight that is the wrong day, so the comparison was made
    # against a cutoff up to 24 hours out.
    return (
        AttendanceStatus.LATE
        if late_minutes_for(record.check_in_time, window) > 0
        else AttendanceStatus.PRESENT
    )


def get_candidates():
    """
    Records that bear manual evidence yet read ``is_regularized=False``.

    ``created_by``, ``updated_by`` and ``manually_attendance_notes`` are written
    *only* by the three manual-attendance utils, every one of which also sets
    ``is_regularized=True``. So finding one of them on a row that reads
    ``is_regularized=False`` is conclusive: an automated path cleared the flag.

    ``check_in_method='manual'`` deliberately is *not* a marker. The leave rollout
    writes it too, so it would sweep in ordinary leave days that were never manually
    entered and freeze them against future syncs.

    Rows whose flag was legitimately cleared by a *rejected* regularization request
    are excluded - that revert is intentional.
    """
    from attendance.models import AttendanceRecord, AttendanceRegularizationRequest

    reverted = AttendanceRegularizationRequest.objects.filter(
        status='rejected'
    ).values_list('employee_id', 'date')
    reverted_keys = set(reverted)

    # A locked day belongs to a closed payroll period; repair must not rewrite it.
    candidates = AttendanceRecord.objects.filter(is_regularized=False, is_locked=False).filter(
        Q(manually_attendance_notes__isnull=False) & ~Q(manually_attendance_notes='')
        | Q(created_by__isnull=False)
        | Q(updated_by__isnull=False)
    ).order_by('pk')

    return candidates, reverted_keys


def _restore_from_crud_log(record):
    from audit.models import CRUDLog

    entry = CRUDLog.objects.filter(
        model_name='AttendanceRecord',
        record_id=str(record.pk),
        action='UPDATE',
    ).order_by('-timestamp').first()

    if not entry or not isinstance(entry.changes, dict):
        return False
    new_values = entry.changes.get('new_values')
    if not isinstance(new_values, dict):
        return False

    applied = False
    for field in _RESTORABLE_FIELDS:
        if field not in new_values:
            continue
        value = new_values[field]
        if field in ('check_in_time', 'check_out_time'):
            value = _parse_datetime(value)
        elif field in ('workhours', 'overtime_hours'):
            value = _parse_decimal(value)
        elif field == 'status':
            value = _canonical_status(value)
        elif value in ('None', 'null'):
            value = None
        setattr(record, field, value)
        applied = True

    return applied


def _restore_from_regularization(record):
    from attendance.models import AttendanceRegularizationRequest

    request = AttendanceRegularizationRequest.objects.filter(
        employee_id=record.employee_id,
        date=record.date,
        status='approved',
    ).order_by('-updated_at').first()

    if not request or not request.approved_requested_status:
        return False

    record.status = _canonical_status(request.approved_requested_status)
    if request.approved_check_in_time:
        record.check_in_time = request.approved_check_in_time
    if request.approved_check_out_time:
        record.check_out_time = request.approved_check_out_time
    return True


def _looks_clobbered(record):
    """The fingerprint the destructive mass-UPDATE leaves on a manual record."""
    from attendance.models import AttendanceStatus

    return (
        record.check_in_time is not None
        and record.status == AttendanceStatus.ABSENT
        and not record.check_in_method
        and (record.notes or '').startswith(CLOBBER_NOTE_PREFIX)
    )


def _restore_by_recompute(record):
    if not _looks_clobbered(record):
        return False

    window = _window_for(record)
    status = _recompute_status(record, window)
    if status is None:
        return False

    work_hours, overtime_hours = _recompute_hours(record, window)
    record.status = status
    record.workhours = work_hours
    record.overtime_hours = overtime_hours
    record.check_in_method = 'manual'
    record.check_out_method = 'manual' if record.check_out_time else ''
    record.check_in_location = 'Manual Entry'
    record.check_out_location = 'Manual Entry' if record.check_out_time else ''
    record.notes = (
        f'{record.notes}\n[repair] Values reconstructed from surviving check-in/out '
        f'times after an automated sync overwrote this manual entry.'
    ).strip()
    return True


def repair_regularized_attendance(dry_run=False, log=None):
    """
    Repair every de-regularized manual attendance record.

    Returns a summary dict with per-tier counts and the list of rows that could not
    be restored, so callers (migration or management command) can report them.
    """
    emit = log or logger.info

    candidates, reverted_keys = get_candidates()
    total = candidates.count()
    emit(f'[repair] {total} candidate attendance record(s) with manual evidence but is_regularized=False')

    summary = {
        'total_candidates': total,
        'skipped_reverted': 0,
        TIER_CRUD_LOG: 0,
        TIER_REGULARIZATION: 0,
        TIER_RECOMPUTED: 0,
        TIER_FLAG_ONLY: 0,
        'rows': [],
    }

    batch = []

    for record in candidates.iterator(chunk_size=BATCH_SIZE):
        if (record.employee_id, record.date) in reverted_keys:
            summary['skipped_reverted'] += 1
            continue

        if _restore_from_crud_log(record):
            tier = TIER_CRUD_LOG
        elif _restore_from_regularization(record):
            tier = TIER_REGULARIZATION
        elif _restore_by_recompute(record):
            tier = TIER_RECOMPUTED
        else:
            tier = TIER_FLAG_ONLY

        record.is_regularized = True
        summary[tier] += 1
        summary['rows'].append({
            'id': record.pk,
            'employee_id': record.employee_id,
            'date': str(record.date),
            'tier': tier,
            'status': record.status,
            'manually_attendance_notes': record.manually_attendance_notes or '',
        })

        if not dry_run:
            batch.append(record)
            if len(batch) >= BATCH_SIZE:
                _save_batch(batch)
                batch = []

    if batch and not dry_run:
        _save_batch(batch)

    emit(
        f"[repair] restored from audit log: {summary[TIER_CRUD_LOG]}, "
        f"from regularization requests: {summary[TIER_REGULARIZATION]}, "
        f"recomputed from surviving times: {summary[TIER_RECOMPUTED]}, "
        f"re-flagged only (values unrecoverable, needs manual re-entry): {summary[TIER_FLAG_ONLY]}, "
        f"skipped as legitimately reverted: {summary['skipped_reverted']}"
    )

    if summary[TIER_FLAG_ONLY]:
        unrecoverable = [r['id'] for r in summary['rows'] if r['tier'] == TIER_FLAG_ONLY]
        emit(f'[repair] attendance record ids needing manual re-entry: {unrecoverable}')

    if not dry_run and summary['total_candidates']:
        # A mass correction of this size must itself be auditable - otherwise the
        # repair becomes another unexplained bulk change to attendance data.
        from audit.utils import log_system_action

        log_system_action(
            action='UPDATE',
            model_name='AttendanceRecord',
            record_id='regularization-repair',
            operation='Restored attendance records de-regularized by the BioTime sync',
            actor_label='Regularization Repair',
            changes={
                'action': 'REGULARIZATION_REPAIR',
                'total_candidates': summary['total_candidates'],
                'restored_from_audit_log': summary[TIER_CRUD_LOG],
                'restored_from_regularization': summary[TIER_REGULARIZATION],
                'recomputed_from_times': summary[TIER_RECOMPUTED],
                'flagged_only_needs_manual_entry': summary[TIER_FLAG_ONLY],
                'skipped_reverted': summary['skipped_reverted'],
                'rows': summary['rows'],
            },
        )

    return summary


def _save_batch(batch):
    # Saved one by one rather than bulk_update: AttendanceRecord.save() recomputes
    # late_minutes, and the post_save hook pushes the corrected row to the ERP sync
    # outbox. Both are skipped by bulk paths - which is part of how the original
    # corruption went unnoticed downstream.
    with transaction.atomic():
        for record in batch:
            record.save()
