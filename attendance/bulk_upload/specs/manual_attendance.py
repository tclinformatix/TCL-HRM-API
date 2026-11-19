"""
Bulk upload spec: Manual Attendance.

One row sets one employee's attendance for one day — created when the day has
no record yet, updated when it does. Replaces the one-off
`ManualAttendanceUtils.generate_bulk_upload_template` /
`bulk_upload_attendance_record` pair.

A locked day is refused with "Attendance is Locked." exactly as the manual
screen refuses it: an existing record that is locked, or a new record on a day
the company has already closed (any of its records locked on that date). The
check runs when the file is validated and again when each row is written, so a
day locked in between is still refused.
"""
import logging
from datetime import date

from django.contrib.auth import get_user_model
from django.utils import timezone
from django.utils.dateparse import parse_date

from attendance.audit_snapshot import attendance_snapshot
from attendance.models import AttendanceRecord, AttendanceSettings, AttendanceStatus
from attendance.utils.utils_manual_attendance.bulk_row import (
    LOCKED_MESSAGE,
    apply_bulk_attendance_row,
    aware_times,
    company_locked_dates,
    is_locked,
    parse_time,
)
from attendance.utils.utils_manual_attendance.utils_manual_attendance import is_holiday_for_employee
from bulk_operations.registry import register_spec
from bulk_operations.spec import (
    KIND_CHOICE,
    KIND_DATE,
    KIND_LOOKUP,
    KIND_TEXT,
    BulkUploadSpec,
    ColumnSpec,
    ReferenceSpec,
    RowErrors,
)
from bulk_operations.utils.audit import log_bulk_action
from employee.models import EmployeeBasicInformation
from service_leave_management.models import CompanyLeavePolicy

logger = logging.getLogger(__name__)

FEATURE = 'manual-attendance'

#: 'holiday' is never typed in: a holiday for the employee always wins on its own.
STATUS_CHOICES = tuple(
    (code, label) for code, label in AttendanceStatus.choices if code != AttendanceStatus.HOLIDAY
)
STATUS_LABEL_TO_CODE = {label.lower(): code for code, label in STATUS_CHOICES}


class ManualAttendanceBulkUploadSpec(BulkUploadSpec):
    key = 'manual-attendance'
    feature = FEATURE
    label = 'Manual Attendance'
    description = 'Record or correct attendance — one row per employee per day.'

    instructions = (
        'Employee ID, Date and Status are required. Pick the employee and status from the dropdowns.',
        'Check In / Check Out use HH:MM:SS (24-hour). Leave them blank if not applicable.',
        'Leave Type is required only when Status is "On Leave"; the day is charged to that leave balance.',
        'If the employee already has a record on that date it is updated; otherwise a new record is created.',
        'Locked attendance cannot be changed: a row on a locked record, or on a day already locked '
        'for the company, is rejected with "Attendance is Locked."',
        'Dates that are holidays for the employee (company/location holidays or the employee weekly '
        'off days) are always saved as "Holiday", whatever status the row carries.',
        'Uploaded records are marked as regularized. Remarks are appended to any existing remarks.',
        'Dates cannot be in the future. Each employee and date may appear only once per file.',
    )

    unique_within_file = (('employee_id', 'date'),)

    columns = (
        ColumnSpec('employee_id', 'Employee ID', KIND_LOOKUP, required=True,
                   reference='employees', width=30),
        ColumnSpec('date', 'Date', KIND_DATE, required=True, width=18),
        ColumnSpec('check_in', 'Check In (HH:MM:SS)', KIND_TEXT, width=20),
        ColumnSpec('check_out', 'Check Out (HH:MM:SS)', KIND_TEXT, width=20),
        ColumnSpec('status', 'Status', KIND_CHOICE, required=True, width=18,
                   choices=tuple(label for _code, label in STATUS_CHOICES)),
        ColumnSpec('leave_type', 'Leave Type', KIND_LOOKUP, reference='leave_types', width=24,
                   help_text='Required when Status is On Leave.'),
        ColumnSpec('remarks', 'Remarks', KIND_TEXT, width=40),
    )

    references = (
        ReferenceSpec(
            'employees', 'Ref - Employees', columns=('code', 'name'),
            loader=lambda ctx: (
                {'code': employee.employee_id, 'name': employee.employee_full_name()}
                for employee in EmployeeBasicInformation.objects
                .filter(employee_company=ctx.company, employee_status='Active')
                .order_by('employee_id')
            ),
        ),
        ReferenceSpec(
            'leave_types', 'Ref - Leave Types', columns=('code',),
            loader=lambda ctx: (
                {'code': policy.leave_type}
                for policy in CompanyLeavePolicy.objects
                .filter(company=ctx.company, is_active=True)
                .order_by('leave_type')
            ),
        ),
    )

    def sample_row(self, ctx):
        return {
            'employee_id': 'TCL0001',
            'date': timezone.localdate(),
            'check_in': '09:00:00',
            'check_out': '18:00:00',
            'status': 'Present',
            'leave_type': '',
            'remarks': '',
        }

    # ── Lookups (cached per job) ─────────────────────────────────────────────

    @staticmethod
    def _cached(ctx, key, loader):
        if key not in ctx.cache:
            ctx.cache[key] = loader()
        return ctx.cache[key]

    def _settings(self, ctx):
        return self._cached(
            ctx, '_attendance_settings',
            lambda: AttendanceSettings.objects.filter(company=ctx.company).first(),
        )

    def _employee_map(self, ctx):
        return self._cached(ctx, '_employee_map', lambda: {
            str(employee.employee_id).strip().lower(): employee
            for employee in EmployeeBasicInformation.objects
            .select_related('employee_company', 'employee_working_location')
            .filter(employee_company=ctx.company)
        })

    def _leave_policy_map(self, ctx):
        return self._cached(ctx, '_leave_policy_map', lambda: {
            policy.leave_type.strip().lower(): policy
            for policy in CompanyLeavePolicy.objects.filter(company=ctx.company)
        })

    def _locked_dates(self, ctx):
        return self._cached(ctx, '_locked_dates', lambda: company_locked_dates(ctx.company_id))

    def _is_holiday(self, ctx, employee, target_date):
        return is_holiday_for_employee(
            employee, target_date,
            ctx.cache.setdefault('_date_off_cache', {}),
            ctx.cache.setdefault('_holiday_days_cache', {}),
        )

    @staticmethod
    def _acting_user(ctx):
        """The uploader, for created_by/updated_by — even without an employee profile."""
        user = getattr(ctx.request_stub, 'user', None)
        if user is None and ctx.job is not None and ctx.job.requested_by_username:
            user = get_user_model().objects.filter(username=ctx.job.requested_by_username).first()
        return user

    # ── Resolve one row ──────────────────────────────────────────────────────

    def _resolve(self, ctx, row, errors):
        """
        Everything a row needs to be written, or errors explaining why it can't be.

        Shared by validation and commit so the two can never disagree.
        """
        settings = self._settings(ctx)
        if settings is None:
            errors.add('No attendance settings are configured for this company.')
            return None

        employee_code = str(row.get('employee_id') or '').strip()
        employee = self._employee_map(ctx).get(employee_code.lower())
        if employee is None:
            errors.add(f'Employee ID "{employee_code}" was not found in this company.', 'employee_id')
            return None

        target_date = row.get('date')
        if not isinstance(target_date, date):
            target_date = parse_date(str(target_date or '')[:10])
        if target_date is None:
            errors.add('Date is not a valid date.', 'date')
            return None
        if target_date > timezone.localdate():
            errors.add('Date cannot be in the future.', 'date')
            return None

        try:
            check_in = parse_time(row.get('check_in'))
        except ValueError as exc:
            errors.add(str(exc), 'check_in')
            return None
        try:
            check_out = parse_time(row.get('check_out'))
        except ValueError as exc:
            errors.add(str(exc), 'check_out')
            return None

        status_label = str(row.get('status') or '').strip()
        status_code = STATUS_LABEL_TO_CODE.get(status_label.lower())
        if status_code is None:
            errors.add(f'Invalid status "{status_label}".', 'status')
            return None

        # A holiday for this employee always wins over the status in the sheet,
        # so no leave is consumed and no working status is written on an off day.
        holiday_override = self._is_holiday(ctx, employee, target_date)
        if holiday_override:
            status_code = AttendanceStatus.HOLIDAY

        leave_policy = None
        if status_code == AttendanceStatus.ON_LEAVE:
            leave_name = str(row.get('leave_type') or '').strip()
            if not leave_name:
                errors.add('Leave Type is required when Status is On Leave.', 'leave_type')
                return None
            leave_policy = self._leave_policy_map(ctx).get(leave_name.lower())
            if leave_policy is None:
                errors.add(f'Invalid leave type "{leave_name}".', 'leave_type')
                return None

        check_in_time, check_out_time = aware_times(
            employee, target_date, check_in, check_out, settings.time_zone,
        )
        if check_in_time and check_out_time and check_in_time >= check_out_time:
            errors.add('Check-out time must be after check-in time.', 'check_out')
            return None

        return {
            'employee': employee,
            'date': target_date,
            'check_in': check_in,
            'check_out': check_out,
            'check_in_time': check_in_time,
            'check_out_time': check_out_time,
            'status_code': status_code,
            'holiday_override': holiday_override and status_label.lower() != 'holiday',
            'leave_policy': leave_policy,
            'remarks': str(row.get('remarks') or '').strip(),
        }

    # ── Validate / commit ────────────────────────────────────────────────────

    def validate_row(self, ctx, row, errors):
        resolved = self._resolve(ctx, row, errors)
        if resolved is None:
            return row

        existing_record = AttendanceRecord.objects.filter(
            employee=resolved['employee'], date=resolved['date'],
        ).only('id', 'is_locked').first()
        if is_locked(existing_record, resolved['date'], self._locked_dates(ctx)):
            errors.add(LOCKED_MESSAGE, 'date')
            return row

        # Canonical values, so the in-file duplicate check and commit see the
        # same thing however the cell was typed.
        row['employee_id'] = resolved['employee'].employee_id
        row['date'] = resolved['date'].isoformat()
        row['check_in'] = resolved['check_in'].strftime('%H:%M:%S') if resolved['check_in'] else None
        row['check_out'] = resolved['check_out'].strftime('%H:%M:%S') if resolved['check_out'] else None
        row['leave_type'] = resolved['leave_policy'].leave_type if resolved['leave_policy'] else None
        return row

    def commit_row(self, ctx, normalized):
        errors = RowErrors()
        resolved = self._resolve(ctx, normalized, errors)
        if errors:
            raise ValueError('; '.join(error['message'] for error in errors))

        employee = resolved['employee']
        target_date = resolved['date']
        record, created, previous_values = apply_bulk_attendance_row(
            employee=employee,
            target_date=target_date,
            check_in_time=resolved['check_in_time'],
            check_out_time=resolved['check_out_time'],
            status_code=resolved['status_code'],
            leave_policy=resolved['leave_policy'],
            remarks=resolved['remarks'],
            user=self._acting_user(ctx),
        )

        if ctx.job is not None:
            log_bulk_action(
                ctx.job, 'CREATE' if created else 'UPDATE', record,
                changes={
                    'action': 'BULK_UPLOAD',
                    'employee_id': employee.employee_id,
                    'date': str(target_date),
                    'new_values': attendance_snapshot(record),
                    'original_values': previous_values,
                },
                record_id=record.pk,
            )

        label = f'{employee.employee_id} — {target_date.isoformat()}'
        if resolved['holiday_override']:
            label += ' (saved as Holiday)'
        return record, label


attendance_bulk_spec = register_spec(ManualAttendanceBulkUploadSpec())
