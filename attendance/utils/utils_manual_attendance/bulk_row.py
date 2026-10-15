"""
One row of a manual attendance bulk upload, written without an HTTP request.

The bulk upload runs as a `bulk_operations` job, so nothing here may reach for
`request` — the acting user is passed in. The rules are the ones the manual
attendance screen applies: a manual entry is always regularized and
manual-method, an 'on_leave' day is backed by a one-day Approved leave request
charged to the balance, moving a day off 'on_leave' gives the day back, and a
locked day is never touched.
"""
from datetime import datetime, time as dtime

import pytz
from django.utils import timezone
from django.utils.timezone import localtime, now as n
from rest_framework.exceptions import ValidationError

from attendance.audit_snapshot import attendance_snapshot
from attendance.models import AttendanceRecord
from attendance.shift_resolver import shift_metrics
from service_leave_management.models import EmployeeLeaveBalance, LeaveRequest

from .utils_manual_attendance import ManualAttendanceUtils

LOCKED_MESSAGE = 'Attendance is Locked.'


def parse_time(value):
    """HH:MM[:SS] text (or a time/datetime from a time-formatted cell) → time."""
    if value in (None, ''):
        return None
    if isinstance(value, datetime):
        return value.time()
    if isinstance(value, dtime):
        return value
    text = str(value).strip()
    for fmt in ('%H:%M:%S', '%H:%M'):
        try:
            return datetime.strptime(text, fmt).time()
        except ValueError:
            continue
    raise ValueError(f"Invalid time '{value}'. Use HH:MM:SS (24-hour).")


def aware_times(employee, target_date, check_in, check_out, time_zone):
    """Combine the row's times with its date in the company's time zone."""
    tz = pytz.timezone(time_zone)
    check_in_time = timezone.make_aware(datetime.combine(target_date, check_in), tz) if check_in else None
    check_out_time = timezone.make_aware(datetime.combine(target_date, check_out), tz) if check_out else None
    check_out_time = ManualAttendanceUtils._roll_night_checkout(employee, target_date, check_in_time, check_out_time)
    return check_in_time, check_out_time


def company_locked_dates(company_id):
    """
    Dates the company has closed. Locking is a per-row flag, so a closed day is
    recognised by the company's other locked rows on that date.
    """
    return set(
        AttendanceRecord.objects.filter(
            employee__employee_company_id=company_id, is_locked=True
        ).values_list('date', flat=True).distinct()
    )


def is_locked(existing_record, target_date, locked_dates):
    """An existing locked record, or a new record inside a closed day."""
    if existing_record is not None:
        return existing_record.is_locked
    return target_date in locked_dates


def calculate_work_hours(employee, target_date, check_in_time, check_out_time):
    work_hours = 0.0
    overtime_hours = 0.0

    if check_in_time and check_out_time:
        total_minutes = int((check_out_time - check_in_time).total_seconds() / 60)
        standard_hours, break_minutes = shift_metrics(employee, target_date)

        net_working_minutes = max(0, total_minutes - break_minutes)
        work_hours = round(net_working_minutes / 60, 2)
        overtime_hours = max(0, work_hours - standard_hours)

    return work_hours, overtime_hours


def apply_bulk_attendance_row(employee, target_date, check_in_time, check_out_time,
                              status_code, leave_policy, remarks, user):
    """
    Create or update the employee's record for `target_date`.

    Re-checks the lock at write time — the day may have been closed since the
    file was validated. Returns `(record, created, previous_values)`; raises
    ValidationError to fail just this row.
    """
    existing_record = AttendanceRecord.objects.select_for_update().filter(
        employee=employee, date=target_date
    ).first()
    locked_dates = set() if existing_record else company_locked_dates(employee.employee_company_id)
    if is_locked(existing_record, target_date, locked_dates):
        raise ValidationError(LOCKED_MESSAGE)

    # Release a same-day approved leave request when the row moves the
    # employee off 'on_leave' status.
    if existing_record and existing_record.status == 'on_leave' and status_code != 'on_leave':
        released_leave_request = LeaveRequest.objects.filter(
            employee=employee, leave_start_date=target_date, leave_end_date=target_date, status='Approved'
        ).first()
        if released_leave_request:
            released_balance, _created = EmployeeLeaveBalance.objects.get_or_create(
                employee=employee, leave_policy=released_leave_request.leave_policy, year=target_date.year
            )
            released_balance.total_used_days = max(0, released_balance.total_used_days - released_leave_request.leave_days)
            released_balance.save()
            released_leave_request.delete()

    if status_code == 'on_leave' and not (existing_record and existing_record.status == 'on_leave'):
        employee_leave_balance = ManualAttendanceUtils._validate_manual_leave_balance(
            employee=employee,
            leave_policy=leave_policy,
            target_date=target_date,
            requested_days=1
        )

        leave_request = LeaveRequest(
            employee=employee,
            leave_policy=leave_policy,
            leave_start_date=target_date,
            leave_end_date=target_date,
            leave_days=1,
            status='Approved',
            balance_already_updated=True
        )
        leave_request.save(skip_custom_logic=True)
        employee_leave_balance.total_used_days += 1
        employee_leave_balance.save()

    work_hours, overtime_hours = calculate_work_hours(employee, target_date, check_in_time, check_out_time)

    created = existing_record is None
    attendance_record = existing_record or AttendanceRecord(employee=employee, date=target_date)
    # Captured before mutation, so the audit entry records what this upload
    # replaced as well as what it wrote.
    previous_values = None if created else attendance_snapshot(existing_record)
    attendance_record.check_in_time = check_in_time
    attendance_record.check_out_time = check_out_time
    attendance_record.status = status_code
    attendance_record.check_in_method = 'manual'
    attendance_record.check_out_method = 'manual'
    attendance_record.check_in_location = 'Manual Entry'
    attendance_record.check_out_location = 'Manual Entry'
    attendance_record.workhours = work_hours
    attendance_record.overtime_hours = overtime_hours

    if created:
        attendance_record.manually_attendance_notes = remarks or 'Bulk Upload'
        attendance_record.created_by = user
    else:
        if remarks:
            timestamp = localtime(n()).strftime('%Y-%m-%d %H:%M:%S')
            entry = f"[{timestamp}] Bulk Upload: {remarks}"
            existing_remarks = attendance_record.manually_attendance_notes or ''
            attendance_record.manually_attendance_notes = (
                f"{existing_remarks}\n{entry}" if existing_remarks else entry
            )
        attendance_record.updated_by = user
    attendance_record.is_regularized = True
    attendance_record.save()
    attendance_record.recompute_late_minutes()

    return attendance_record, created, previous_values
