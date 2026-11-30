"""
Manual attendance (attendance/utils/utils_manual_attendance) through its API.

Pins the rules the HR screen relies on: a manual entry is always regularized and
manual-method; an 'on_leave' day is always backed by a one-day Approved leave request
charged to the balance -- and refused when the balance, pending requests or an
existing leave say it cannot be taken; moving a day off 'on_leave' gives the day back;
holidays always win over the requested status in the bulk flows; locked days are never
touched -- including by the bulk upload, at validation and again at commit.
"""
import datetime as dt
import io
import shutil
import tempfile
from decimal import Decimal

from django.core.files.base import ContentFile
from django.test import override_settings
from openpyxl import load_workbook

from attendance.bulk_upload.specs.manual_attendance import attendance_bulk_spec
from attendance.models import AttendanceRecord, AttendanceSettings
from bulk_operations import jobs
from bulk_operations.constants import BulkJobKind, BulkJobStatus, RowCommitState
from bulk_operations.models import BulkUploadJob, BulkUploadJobRow
from bulk_operations.spec import SpecContext
from bulk_operations.templates_engine import build_template
from bulk_operations.templates_engine.xlsx_builder import DATA_START_ROW, HEADER_ROW
from business_company.models import Holiday
from service_leave_management.models import CompanyLeavePolicy, EmployeeLeaveBalance, LeaveRequest

from ..dashboard_test_cases.test_workspace_foundation import WorkspaceTestBase

BASE = '/api/service_attendance/manual-attendance/'
MONDAY = dt.date(2026, 7, 6)
FRIDAY = MONDAY + dt.timedelta(days=4)
MEDIA_ROOT = tempfile.mkdtemp(prefix='manual-attendance-bulk-tests-')


class ManualAttendanceTestBase(WorkspaceTestBase):

    def setUp(self):
        super().setUp()
        AttendanceSettings.objects.create(
            company=self.alpha,
            tracking_methods=['biometric'],
            working_days=['sunday', 'monday', 'tuesday', 'wednesday', 'thursday'],
            standard_work_hours=Decimal('8.00'),
            time_zone='Asia/Dhaka',
        )
        Holiday.objects.create(
            company=self.alpha, location=self.alpha_hq, name='Weekend',
            is_recurring_weekly=True, non_working_days='friday,saturday',
        )

        self.casual = CompanyLeavePolicy.objects.create(
            company=self.alpha, leave_type='Casual Leave', leave_days_per_year=10,
        )
        self.subject = self.employee(self.alpha, self.alpha_hq)
        self.hr = self.user('hr', superuser=True)
        self.client = self.api(self.hr)

    # ---------------------------------------------------------------- helpers
    def create(self, day=MONDAY, status='present', **extra):
        payload = {
            'company_id': self.alpha.pk,
            'employee_id': self.subject.employee_id,
            'date': day.isoformat(),
            'status': status,
            **extra,
        }
        return self.client.post(f'{BASE}create/', payload, format='json')

    def update(self, day=MONDAY, **payload):
        payload = {'employee_id': self.subject.employee_id, 'date': day.isoformat(), **payload}
        return self.client.patch(f'{BASE}update/', payload, format='json')

    def bulk_update(self, start, end, status=None, **extra):
        payload = {
            'employee_ids': [self.subject.employee_id],
            'start_date': start.isoformat(),
            'end_date': end.isoformat(),
            **({'status': status} if status else {}),
            **extra,
        }
        return self.client.patch(f'{BASE}bulk-update/', payload, format='json')

    def balance(self, policy=None, year=MONDAY.year):
        return EmployeeLeaveBalance.objects.filter(
            employee=self.subject, leave_policy=policy or self.casual, year=year,
        ).first()

    def seed_balance(self, used, policy=None, **fields):
        return EmployeeLeaveBalance.objects.create(
            employee=self.subject, leave_policy=policy or self.casual, year=MONDAY.year,
            total_used_days=used, **fields,
        )

    def record(self, day=MONDAY):
        return AttendanceRecord.objects.filter(employee=self.subject, date=day).first()

    def leave_on(self, day=MONDAY):
        return LeaveRequest.objects.filter(
            employee=self.subject, leave_start_date=day, leave_end_date=day,
        ).first()


class CreateManualAttendanceTest(ManualAttendanceTestBase):

    def test_creates_a_regularized_manual_record_with_worked_hours(self):
        response = self.create(check_in_time='09:00:00', check_out_time='18:00:00')

        self.assertEqual(response.status_code, 200, response.data)
        record = self.record()
        self.assertEqual(record.status, 'present')
        self.assertTrue(record.is_regularized)
        self.assertEqual((record.check_in_method, record.check_out_method), ('manual', 'manual'))
        # 9h on the clock less the 60 minute fallback break, against an 8h standard day.
        self.assertEqual(float(record.workhours), 8.0)
        self.assertEqual(float(record.overtime_hours), 0.0)

    def test_a_second_record_for_the_same_day_is_refused(self):
        self.create()
        response = self.create()

        self.assertEqual(response.status_code, 400)
        self.assertEqual(AttendanceRecord.objects.filter(employee=self.subject).count(), 1)

    def test_check_out_must_be_after_check_in(self):
        response = self.create(check_in_time='18:00:00', check_out_time='09:00:00')

        self.assertEqual(response.status_code, 400)
        self.assertIsNone(self.record())

    def test_company_without_attendance_settings_is_refused(self):
        AttendanceSettings.objects.filter(company=self.alpha).delete()

        self.assertEqual(self.create().status_code, 400)

    def test_company_is_required(self):
        response = self.client.post(f'{BASE}create/', {
            'employee_id': self.subject.employee_id, 'date': MONDAY.isoformat(),
        }, format='json')

        self.assertEqual(response.status_code, 400)

    def test_cannot_create_for_a_company_outside_the_users_scope(self):
        clerk = self.user('clerk', self.employee(self.alpha, self.alpha_hq))
        self.grant(clerk, ('manual-attendance', 'create'))
        outsider = self.employee(self.beta, self.beta_hq)

        response = self.api(clerk).post(f'{BASE}create/', {
            'company_id': self.beta.pk, 'employee_id': outsider.employee_id,
            'date': MONDAY.isoformat(), 'status': 'present',
        }, format='json')

        self.assertEqual(response.status_code, 400)
        self.assertFalse(AttendanceRecord.objects.filter(employee=outsider).exists())

    def test_without_the_create_permission_the_request_is_forbidden(self):
        clerk = self.user('clerk', self.employee(self.alpha, self.alpha_hq))
        self.grant(clerk, ('manual-attendance', 'view'))

        response = self.api(clerk).post(f'{BASE}create/', {
            'company_id': self.alpha.pk, 'employee_id': self.subject.employee_id,
            'date': MONDAY.isoformat(),
        }, format='json')

        self.assertEqual(response.status_code, 403)


class CreateManualLeaveTest(ManualAttendanceTestBase):

    def test_on_leave_is_backed_by_an_approved_one_day_request_and_charged(self):
        response = self.create(status='on_leave', leave_id=self.casual.pk)

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(self.record().status, 'on_leave')
        leave = self.leave_on()
        self.assertEqual((leave.status, leave.leave_days, leave.leave_policy), ('Approved', 1, self.casual))
        self.assertEqual(self.balance().total_used_days, 1)
        self.assertEqual(self.balance().get_available_balance(), 9)

    def test_leave_type_is_required(self):
        response = self.create(status='on_leave')

        self.assertEqual(response.status_code, 400)
        self.assertIsNone(self.record())

    def test_refused_once_the_balance_is_used_up_and_nothing_is_written(self):
        self.seed_balance(used=10)

        response = self.create(status='on_leave', leave_id=self.casual.pk)

        self.assertEqual(response.status_code, 400)
        self.assertIn('Insufficient leave balance', str(response.data))
        self.assertIsNone(self.record())
        self.assertIsNone(self.leave_on())
        self.assertEqual(self.balance().total_used_days, 10)

    def test_pending_requests_reserve_the_remaining_balance(self):
        self.seed_balance(used=8)
        pending = LeaveRequest(
            employee=self.subject, leave_policy=self.casual, status='Pending',
            leave_start_date=MONDAY + dt.timedelta(days=14),
            leave_end_date=MONDAY + dt.timedelta(days=15), leave_days=2,
        )
        pending.save(skip_custom_logic=True)

        response = self.create(status='on_leave', leave_id=self.casual.pk)

        self.assertEqual(response.status_code, 400)
        self.assertIn('pending', str(response.data).lower())
        self.assertEqual(self.balance().total_used_days, 8)

    def test_refused_on_a_day_already_covered_by_a_leave_request(self):
        existing = LeaveRequest(
            employee=self.subject, leave_policy=self.casual, status='Pending',
            leave_start_date=MONDAY, leave_end_date=MONDAY + dt.timedelta(days=1), leave_days=2,
        )
        existing.save(skip_custom_logic=True)

        response = self.create(status='on_leave', leave_id=self.casual.pk)

        self.assertEqual(response.status_code, 400)
        self.assertEqual(LeaveRequest.objects.filter(employee=self.subject).count(), 1)

    def test_inactive_policy_is_refused(self):
        self.casual.is_active = False
        self.casual.save()

        self.assertEqual(self.create(status='on_leave', leave_id=self.casual.pk).status_code, 400)

    def test_special_leave_is_refused_while_regular_leave_is_still_usable(self):
        special = CompanyLeavePolicy.objects.create(
            company=self.alpha, leave_type='Special Leave', leave_days_per_year=5, is_special_leave=True,
        )
        self.seed_balance(used=3)

        response = self.create(status='on_leave', leave_id=special.pk)

        self.assertEqual(response.status_code, 400)
        self.assertIn('special leave', str(response.data).lower())

    def test_special_leave_is_allowed_once_regular_leave_is_exhausted(self):
        special = CompanyLeavePolicy.objects.create(
            company=self.alpha, leave_type='Special Leave', leave_days_per_year=5, is_special_leave=True,
        )
        self.seed_balance(used=10)

        response = self.create(status='on_leave', leave_id=special.pk)

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(self.balance(special).total_used_days, 1)


class ManualEarnedLeaveTest(ManualAttendanceTestBase):
    """Earned leave keeps its balance in leave_balance (set by the monthly accrual), so
    every manual day must come off that figure as it is charged."""

    def setUp(self):
        super().setUp()
        self.earned = CompanyLeavePolicy.objects.create(
            company=self.alpha, leave_type='Earned Leave', include_earned_leave=True,
            employee_eligibilty=6,
        )

    def test_each_manual_day_reduces_the_earned_balance(self):
        self.seed_balance(used=0, policy=self.earned, leave_balance=2)

        response = self.create(status='on_leave', leave_id=self.earned.pk)

        self.assertEqual(response.status_code, 200, response.data)
        balance = self.balance(self.earned)
        self.assertEqual(balance.total_used_days, 1)
        self.assertEqual(balance.get_available_balance(), 1)

    def test_cannot_take_more_earned_leave_than_was_earned(self):
        self.seed_balance(used=0, policy=self.earned, leave_balance=1)
        self.assertEqual(self.create(status='on_leave', leave_id=self.earned.pk).status_code, 200)

        response = self.create(day=MONDAY + dt.timedelta(days=1), status='on_leave', leave_id=self.earned.pk)

        self.assertEqual(response.status_code, 400)
        self.assertIn('Insufficient leave balance', str(response.data))
        self.assertEqual(self.balance(self.earned).total_used_days, 1)

    def test_employee_inside_the_eligibility_period_is_refused(self):
        self.subject.employee_joining_date = dt.date.today() - dt.timedelta(days=30)
        self.subject.save()
        self.seed_balance(used=0, policy=self.earned, leave_balance=5)

        response = self.create(status='on_leave', leave_id=self.earned.pk)

        self.assertEqual(response.status_code, 400)
        self.assertIn('Not eligible', str(response.data))


class UpdateManualAttendanceTest(ManualAttendanceTestBase):

    def test_moving_off_leave_releases_the_day(self):
        self.create(status='on_leave', leave_id=self.casual.pk)

        response = self.update(status='present', old_leave_id=self.casual.pk)

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(self.record().status, 'present')
        self.assertIsNone(self.leave_on())
        self.assertEqual(self.balance().total_used_days, 0)

    def test_moving_onto_leave_charges_the_day(self):
        self.create()

        response = self.update(status='on_leave', new_leave_id=self.casual.pk)

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(self.record().status, 'on_leave')
        self.assertEqual(self.leave_on().status, 'Approved')
        self.assertEqual(self.balance().total_used_days, 1)

    def test_switching_leave_type_moves_the_charge(self):
        sick = CompanyLeavePolicy.objects.create(company=self.alpha, leave_type='Sick Leave', leave_days_per_year=14)
        self.create(status='on_leave', leave_id=self.casual.pk)

        response = self.update(status='on_leave', old_leave_id=self.casual.pk, new_leave_id=sick.pk)

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(self.balance().total_used_days, 0)
        self.assertEqual(self.balance(sick).total_used_days, 1)
        self.assertEqual(self.leave_on().leave_policy, sick)

    def test_refused_moving_onto_leave_without_balance(self):
        self.create()
        self.seed_balance(used=10)

        response = self.update(status='on_leave', new_leave_id=self.casual.pk)

        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.record().status, 'present')
        self.assertEqual(self.balance().total_used_days, 10)

    def test_check_times_recompute_worked_hours(self):
        self.create(check_in_time='09:00:00', check_out_time='18:00:00')

        response = self.update(check_out_time='20:00:00')

        self.assertEqual(response.status_code, 200, response.data)
        record = self.record()
        self.assertEqual(float(record.workhours), 10.0)
        self.assertEqual(float(record.overtime_hours), 2.0)

    def test_locked_record_cannot_be_edited(self):
        self.create()
        AttendanceRecord.objects.filter(employee=self.subject, date=MONDAY).update(is_locked=True)

        response = self.update(status='absent')

        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.record().status, 'present')

    def test_invalid_status_is_refused(self):
        self.create()

        self.assertEqual(self.update(status='sleeping').status_code, 400)

    def test_notes_are_appended_not_replaced(self):
        self.create()
        self.update(notes='first')
        self.update(notes='second')

        notes = self.record().notes
        self.assertIn('Manual edit: first', notes)
        self.assertIn('Manual edit: second', notes)


class BulkUpdateManualAttendanceTest(ManualAttendanceTestBase):

    def test_creates_every_day_and_holidays_win_over_the_requested_status(self):
        response = self.bulk_update(MONDAY, MONDAY + dt.timedelta(days=6), status='present')

        self.assertEqual(response.status_code, 200, response.data)
        summary = response.data['summary']
        self.assertEqual((summary['total_created'], summary['errors_count']), (7, 0))
        self.assertEqual(summary['holiday_overrides_count'], 2)
        self.assertEqual(self.record(FRIDAY).status, 'holiday')
        self.assertEqual(self.record(FRIDAY + dt.timedelta(days=1)).status, 'holiday')
        self.assertEqual(self.record(MONDAY).status, 'present')
        self.assertTrue(all(r.is_regularized for r in AttendanceRecord.objects.filter(employee=self.subject)))

    def test_end_date_in_the_future_is_refused(self):
        tomorrow = dt.date.today() + dt.timedelta(days=1)

        self.assertEqual(self.bulk_update(MONDAY, tomorrow, status='present').status_code, 400)

    def test_start_after_end_is_refused(self):
        self.assertEqual(self.bulk_update(FRIDAY, MONDAY, status='present').status_code, 400)

    def test_leave_charges_working_days_only(self):
        response = self.bulk_update(MONDAY, MONDAY + dt.timedelta(days=6), status='on_leave', leave_id=self.casual.pk)

        self.assertEqual(response.status_code, 200, response.data)
        # Mon-Thu and Sun are working days; Fri/Sat are written as holidays and cost nothing.
        self.assertEqual(self.balance().total_used_days, 5)
        self.assertEqual(LeaveRequest.objects.filter(employee=self.subject, status='Approved').count(), 5)

    def test_a_day_without_balance_is_reported_and_the_rest_are_kept(self):
        self.seed_balance(used=9)

        response = self.bulk_update(MONDAY, MONDAY + dt.timedelta(days=1), status='on_leave', leave_id=self.casual.pk)

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['summary']['errors_count'], 1)
        self.assertEqual(response.data['errors'][0]['date'], str(MONDAY + dt.timedelta(days=1)))
        self.assertEqual(self.record(MONDAY).status, 'on_leave')
        self.assertIsNone(self.record(MONDAY + dt.timedelta(days=1)))
        self.assertEqual(self.balance().total_used_days, 10)

    def test_moving_days_off_leave_releases_them(self):
        self.bulk_update(MONDAY, MONDAY + dt.timedelta(days=1), status='on_leave', leave_id=self.casual.pk)

        response = self.bulk_update(MONDAY, MONDAY + dt.timedelta(days=1), status='present')

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(self.balance().total_used_days, 0)
        self.assertFalse(LeaveRequest.objects.filter(employee=self.subject).exists())

    def test_locked_days_are_reported_and_left_alone(self):
        self.create(status='absent')
        AttendanceRecord.objects.filter(employee=self.subject, date=MONDAY).update(is_locked=True)

        response = self.bulk_update(MONDAY, MONDAY + dt.timedelta(days=1), status='present')

        self.assertEqual(response.data['summary']['errors_count'], 1)
        self.assertEqual(self.record(MONDAY).status, 'absent')
        self.assertEqual(self.record(MONDAY + dt.timedelta(days=1)).status, 'present')

    def test_no_new_record_on_a_day_locked_for_the_company(self):
        colleague = self.employee(self.alpha, self.alpha_hq)
        AttendanceRecord.objects.create(employee=colleague, date=MONDAY, status='present', is_locked=True)

        response = self.bulk_update(MONDAY, MONDAY + dt.timedelta(days=1), status='present')

        self.assertEqual(response.data['summary']['errors_count'], 1)
        self.assertEqual(response.data['errors'][0]['date'], str(MONDAY))
        self.assertIsNone(self.record(MONDAY))
        self.assertEqual(self.record(MONDAY + dt.timedelta(days=1)).status, 'present')

    def test_leave_type_from_another_company_is_refused_per_employee(self):
        foreign = CompanyLeavePolicy.objects.create(company=self.beta, leave_type='Casual Leave', leave_days_per_year=10)

        response = self.bulk_update(MONDAY, MONDAY, status='on_leave', leave_id=foreign.pk)

        self.assertEqual(response.data['summary']['errors_count'], 1)
        self.assertIsNone(self.record())

    def test_unknown_employee_is_reported(self):
        response = self.client.patch(f'{BASE}bulk-update/', {
            'employee_ids': ['NOPE'], 'start_date': MONDAY.isoformat(),
            'end_date': MONDAY.isoformat(), 'status': 'present',
        }, format='json')

        self.assertEqual(response.data['errors'], [{'employee_id': 'NOPE', 'error': 'Employee not found'}])


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class BulkUploadManualAttendanceTest(ManualAttendanceTestBase):
    """The Excel upload, driven through the bulk_operations engine: validate, then commit."""

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(MEDIA_ROOT, ignore_errors=True)

    def upload(self, *rows):
        """Fill the engine's own template with `rows` and run the validate phase."""
        workbook = load_workbook(io.BytesIO(
            build_template(attendance_bulk_spec, SpecContext(company=self.alpha), 'xlsx')[0]
        ))
        sheet = workbook.worksheets[0]
        headers = {
            str(sheet.cell(row=HEADER_ROW, column=col).value or '').removesuffix(' *'): col
            for col in range(1, sheet.max_column + 1)
        }
        columns = {column.key: headers[column.template_header] for column in attendance_bulk_spec.input_columns}
        for offset, row in enumerate(rows):
            for key, value in row.items():
                sheet.cell(row=DATA_START_ROW + offset, column=columns[key]).value = value
        buffer = io.BytesIO()
        workbook.save(buffer)

        job = BulkUploadJob.objects.create(
            feature=attendance_bulk_spec.feature, spec_key=attendance_bulk_spec.key,
            kind=BulkJobKind.UPLOAD, upload_format='xlsx', company=self.alpha,
            original_filename='attendance.xlsx', status=BulkJobStatus.QUEUED,
            requested_by_username=self.hr.username,
        )
        job.source_file.save('attendance.xlsx', ContentFile(buffer.getvalue()), save=True)
        jobs.validate_job(job.pk)
        job.refresh_from_db()
        return job

    def commit(self, job):
        jobs.commit_job(job.pk)
        job.refresh_from_db()
        return job

    def errors(self, job):
        return [
            error['message']
            for row in BulkUploadJobRow.objects.filter(job=job, is_valid=False)
            for error in row.errors
        ]

    def commit_errors(self, job):
        return list(
            BulkUploadJobRow.objects.filter(job=job, commit_state=RowCommitState.FAILED)
            .values_list('commit_error', flat=True)
        )

    def row(self, day=MONDAY, status='Present', leave=None, check_in='09:00:00', check_out='18:00:00', employee=None):
        return {
            'employee_id': (employee or self.subject).employee_id,
            'date': day,
            'check_in': check_in,
            'check_out': check_out,
            'status': status,
            'leave_type': leave,
        }

    def test_template_downloads_through_the_api(self):
        response = self.client.get(f'{BASE}bulk/template/excel/', {'company_id': self.alpha.pk})

        self.assertEqual(response.status_code, 200)
        self.assertIn('spreadsheetml', response['Content-Type'])

    def test_valid_rows_are_created_and_existing_ones_updated(self):
        AttendanceRecord.objects.create(employee=self.subject, date=MONDAY, status='absent')

        job = self.upload(self.row(), self.row(MONDAY + dt.timedelta(days=1), status='Absent', check_in=None, check_out=None))
        self.assertEqual(job.status, BulkJobStatus.VALIDATED, job.status_message)
        self.assertEqual(job.valid_rows, 2, self.errors(job))
        job = self.commit(job)

        self.assertEqual(job.status, BulkJobStatus.COMPLETED, job.status_message)
        self.assertEqual(self.record().status, 'present')
        self.assertTrue(self.record().is_regularized)
        self.assertEqual(self.record().updated_by, self.hr)
        self.assertEqual(self.record(MONDAY + dt.timedelta(days=1)).status, 'absent')
        self.assertEqual(self.record(MONDAY + dt.timedelta(days=1)).created_by, self.hr)

    def test_an_invalid_status_is_a_row_error(self):
        job = self.upload(self.row(), self.row(MONDAY + dt.timedelta(days=1), status='Sleeping'))

        self.assertEqual(job.invalid_rows, 1)
        self.assertTrue(any('Sleeping' in message for message in self.errors(job)))

    def test_no_new_record_on_a_day_locked_for_the_company(self):
        colleague = self.employee(self.alpha, self.alpha_hq)
        AttendanceRecord.objects.create(employee=colleague, date=MONDAY, status='present', is_locked=True)

        job = self.upload(self.row())

        self.assertEqual(job.valid_rows, 0)
        self.assertIn('Attendance is Locked.', self.errors(job))
        self.assertIsNone(self.record())

    def test_a_locked_record_cannot_be_overwritten(self):
        AttendanceRecord.objects.create(employee=self.subject, date=MONDAY, status='absent', is_locked=True)

        job = self.upload(self.row())

        self.assertIn('Attendance is Locked.', self.errors(job))
        self.assertEqual(self.record().status, 'absent')

    def test_a_day_locked_after_validation_is_refused_at_commit(self):
        job = self.upload(self.row())
        self.assertEqual(job.valid_rows, 1, self.errors(job))

        colleague = self.employee(self.alpha, self.alpha_hq)
        AttendanceRecord.objects.create(employee=colleague, date=MONDAY, status='present', is_locked=True)
        job = self.commit(job)

        self.assertEqual(job.status, BulkJobStatus.FAILED)
        self.assertTrue(any('Attendance is Locked' in message for message in self.commit_errors(job)))
        self.assertIsNone(self.record())

    def test_on_leave_row_needs_a_leave_type(self):
        job = self.upload(self.row(status='On Leave'))

        self.assertIn('Leave Type is required when Status is On Leave.', self.errors(job))

    def test_on_leave_row_is_charged_to_the_named_leave_type(self):
        job = self.commit(self.upload(self.row(status='On Leave', leave='casual leave', check_in=None, check_out=None)))

        self.assertEqual(job.status, BulkJobStatus.COMPLETED, self.commit_errors(job))
        self.assertEqual(self.leave_on().status, 'Approved')
        self.assertEqual(self.balance().total_used_days, 1)

    def test_a_holiday_row_is_saved_as_holiday_without_charging_leave(self):
        job = self.commit(self.upload(self.row(day=FRIDAY, status='On Leave', leave='Casual Leave')))

        self.assertEqual(job.status, BulkJobStatus.COMPLETED, self.commit_errors(job))
        self.assertIn('(saved as Holiday)', job.result_summary['created'][0]['label'])
        self.assertEqual(self.record(FRIDAY).status, 'holiday')
        self.assertIsNone(self.leave_on(FRIDAY))

    def test_employee_from_another_company_is_a_row_error(self):
        outsider = self.employee(self.beta, self.beta_hq)

        job = self.upload(self.row(employee=outsider))

        self.assertTrue(any('not found in this company' in message for message in self.errors(job)))

    def test_the_same_employee_and_day_twice_in_one_file_is_refused(self):
        job = self.upload(self.row(), self.row(status='Absent'))

        self.assertEqual(job.invalid_rows, 1)
        self.assertTrue(any('Duplicate' in message for message in self.errors(job)))


class EmployeeBulkSaveTest(ManualAttendanceTestBase):
    """Per-day bulk save used by the Weekly/Monthly report editor: several days of
    one employee, each with its own values, saved all-or-nothing."""

    TUESDAY = MONDAY + dt.timedelta(days=1)
    WEDNESDAY = MONDAY + dt.timedelta(days=2)

    def bulk_save(self, rows, remarks='Fixed from report', client=None):
        payload = {
            'employee_id': self.subject.employee_id,
            'company_id': self.alpha.pk,
            'remarks': remarks,
            'rows': rows,
        }
        return (client or self.client).patch(f'{BASE}employee-bulk-save/', payload, format='json')

    def test_creates_and_updates_in_one_call_each_with_its_own_values(self):
        self.create(check_in_time='09:00:00', check_out_time='18:00:00')

        response = self.bulk_save([
            {'date': MONDAY.isoformat(), 'status': 'present', 'check_in_time': '09:00:00', 'check_out_time': '20:00:00'},
            {'date': self.TUESDAY.isoformat(), 'status': 'absent', 'remarks': 'Own remark'},
        ])

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['summary'], {'created': 1, 'updated': 1})
        monday = self.record()
        self.assertEqual(float(monday.workhours), 10.0)
        self.assertEqual(monday.manually_attendance_notes, 'Fixed from report')
        tuesday = self.record(self.TUESDAY)
        self.assertEqual(tuesday.status, 'absent')
        self.assertEqual(tuesday.manually_attendance_notes, 'Own remark')

    def test_remarks_are_required_for_every_row(self):
        response = self.bulk_save([{'date': MONDAY.isoformat(), 'status': 'absent'}], remarks='')

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['errors'][0]['date'], MONDAY.isoformat())
        self.assertIsNone(self.record())

    def test_one_bad_row_rolls_back_the_whole_save(self):
        self.create(day=self.TUESDAY)
        AttendanceRecord.objects.filter(employee=self.subject, date=self.TUESDAY).update(is_locked=True)

        response = self.bulk_save([
            {'date': MONDAY.isoformat(), 'status': 'absent'},
            {'date': self.TUESDAY.isoformat(), 'status': 'absent'},
        ])

        self.assertEqual(response.status_code, 400)
        self.assertEqual([e['date'] for e in response.data['errors']], [self.TUESDAY.isoformat()])
        self.assertIsNone(self.record())
        self.assertEqual(self.record(self.TUESDAY).status, 'present')

    def test_moving_off_leave_finds_the_leave_by_itself_and_releases_it(self):
        self.create(status='on_leave', leave_id=self.casual.pk)

        response = self.bulk_save([
            {'date': MONDAY.isoformat(), 'status': 'present', 'check_in_time': '09:00:00', 'check_out_time': '18:00:00'},
        ])

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(self.record().status, 'present')
        self.assertIsNone(self.leave_on())
        self.assertEqual(self.balance().total_used_days, 0)

    def test_moving_onto_leave_and_creating_leave_charge_the_balance(self):
        self.create()

        response = self.bulk_save([
            {'date': MONDAY.isoformat(), 'status': 'on_leave', 'leave_id': self.casual.pk},
            {'date': self.TUESDAY.isoformat(), 'status': 'on_leave', 'leave_id': self.casual.pk},
        ])

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(self.record().status, 'on_leave')
        self.assertEqual(self.record(self.TUESDAY).status, 'on_leave')
        self.assertEqual(self.balance().total_used_days, 2)

    def test_unchanged_leave_day_is_not_split_or_recharged(self):
        self.create(status='on_leave', leave_id=self.casual.pk)
        leave_id = self.leave_on().pk

        response = self.bulk_save([
            {'date': MONDAY.isoformat(), 'status': 'on_leave', 'leave_id': self.casual.pk, 'remarks': 'note only'},
        ])

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(self.leave_on().pk, leave_id)
        self.assertEqual(self.balance().total_used_days, 1)
        self.assertEqual(self.record().manually_attendance_notes, 'note only')

    def test_on_leave_without_a_leave_type_is_refused(self):
        response = self.bulk_save([{'date': MONDAY.isoformat(), 'status': 'on_leave'}])

        self.assertEqual(response.status_code, 400)
        self.assertIsNone(self.record())

    def test_update_only_user_cannot_create_missing_days(self):
        self.create()
        clerk = self.user('clerk', self.employee(self.alpha, self.alpha_hq))
        self.grant(clerk, ('manual-attendance', 'update'))

        response = self.bulk_save([
            {'date': MONDAY.isoformat(), 'status': 'absent'},
            {'date': self.TUESDAY.isoformat(), 'status': 'absent'},
        ], client=self.api(clerk))

        self.assertEqual(response.status_code, 400)
        self.assertEqual([e['date'] for e in response.data['errors']], [self.TUESDAY.isoformat()])
        self.assertEqual(self.record().status, 'present')
        self.assertIsNone(self.record(self.TUESDAY))

    def test_without_update_or_create_the_request_is_forbidden(self):
        clerk = self.user('clerk', self.employee(self.alpha, self.alpha_hq))
        self.grant(clerk, ('manual-attendance', 'view'))

        response = self.bulk_save([{'date': MONDAY.isoformat(), 'status': 'absent'}], client=self.api(clerk))

        self.assertEqual(response.status_code, 403)
