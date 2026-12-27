"""
Attendance and unpaid leave changed after a payroll run was calculated.

Payroll prices attendance day by day and counts approved unpaid leave on its own, so either
changing once a run is CALCULATED or FINALIZED leaves that employee's record stale. These
pin that the change raises a ``PayrollSyncIssue``, through single saves and through the
bulk writers (the sync engine, the late and absent sweeps), and that a recalculation clears
it.
"""

import datetime as dt
from decimal import Decimal

from django.db import connection
from django.test.utils import CaptureQueriesContext

from attendance.attendance_engine import recompute_days
from attendance.models import AttendanceRecord, AttendanceStatus
from service_leave_management.models import CompanyLeavePolicy, LeaveRequest
from service_leave_management.utils.utils_service_leavel_management import (
    ServiceLeaveManagementUtils,
)
from service_payroll import payroll_sync
from service_payroll.models import PayPeriod, PayrollRecord, PayrollRun, PayrollSyncIssue
from service_payroll.payroll_sync.tracking import flag_attendance

from ..attendance_tests_cases.test_recompute_engine import EngineTestBase


class _Fixture(EngineTestBase):
    """Company, one employee on a 9-5 shift, and a July 2026 pay period."""

    def setUp(self):
        super().setUp()
        self.employee = self._employee()
        self._assign(self.employee, self._shift(dt.time(9, 0), dt.time(17, 0)))
        self.july = PayPeriod.objects.create(
            company=self.company, period_name='July 2026',
            start_date=dt.date(2026, 7, 1), end_date=dt.date(2026, 7, 31),
            payment_date=dt.date(2026, 8, 5))

    def _run(self, run_status='CALCULATED', employee=None):
        run = PayrollRun.objects.create(
            company=self.company, pay_period=self.july, status=run_status,
            run_name='Regular Payroll - July 2026',
            fiscal_start_year=dt.date(2026, 7, 1), fiscal_end_year=dt.date(2027, 6, 30))
        employee = employee or self.employee
        run.employees.add(employee)
        PayrollRecord.objects.create(payroll_run=run, employee=employee, base_salary=Decimal('50000'))
        return run

    def _record(self, day=None, status=AttendanceStatus.PRESENT, **extra):
        with payroll_sync.suppressed():  # the starting state, before the run is "stale"
            return AttendanceRecord.objects.create(
                employee=self.employee, date=day or self.date, status=status,
                check_in_method='manual', check_out_method='manual',
                check_in_location='HQ', check_out_location='HQ',
                workhours=Decimal('8.00'), **extra)

    def _issues(self, run, source=None):
        queryset = PayrollSyncIssue.objects.filter(payroll_run=run, resolved_at__isnull=True)
        if source:
            queryset = queryset.filter(source=source)
        return queryset


class AttendanceSaveTests(_Fixture):

    def test_a_status_change_in_the_period_flags_the_run(self):
        run = self._run()
        record = self._record()
        record.status = AttendanceStatus.ABSENT
        record.save()

        issue = self._issues(run, 'attendance_record').get()
        self.assertEqual(issue.object_id, str(record.pk))
        self.assertEqual(issue.employee_id, self.employee.pk)
        self.assertEqual(issue.source_label, 'Attendance')
        self.assertIn('Absent', issue.summary)

    def test_a_new_day_flags_the_run(self):
        run = self._run()
        AttendanceRecord.objects.create(
            employee=self.employee, date=self.date, status=AttendanceStatus.ABSENT,
            check_in_method='manual', check_out_method='manual',
            check_in_location='HQ', check_out_location='HQ')
        self.assertEqual(self._issues(run, 'attendance_record').get().change_type, 'CREATED')

    def test_deleting_a_day_flags_the_run(self):
        run = self._run()
        self._record().delete()
        self.assertEqual(self._issues(run, 'attendance_record').get().change_type, 'DELETED')

    def test_work_hours_count(self):
        run = self._run()
        record = self._record()
        record.workhours = Decimal('4.00')
        record.save()
        self.assertTrue(self._issues(run, 'attendance_record').exists())

    def test_fields_payroll_does_not_read_are_ignored(self):
        run = self._run()
        record = self._record()
        record.notes = 'checked by HR'
        record.is_locked = True
        record.data_confidence = AttendanceRecord.CONFIDENCE_PROVISIONAL
        record.save()
        self.assertFalse(self._issues(run).exists())

    def test_a_day_outside_the_period_is_ignored(self):
        run = self._run()
        record = self._record(day=dt.date(2026, 8, 3))
        record.status = AttendanceStatus.ABSENT
        record.save()
        self.assertFalse(self._issues(run).exists())

    def test_an_approved_run_is_not_tracked(self):
        run = self._run('APPROVED')
        record = self._record()
        record.status = AttendanceStatus.ABSENT
        record.save()
        self.assertFalse(PayrollSyncIssue.objects.filter(payroll_run=run).exists())

    def test_a_finalized_run_is_tracked(self):
        run = self._run('FINALIZED')
        record = self._record()
        record.status = AttendanceStatus.ABSENT
        record.save()
        self.assertTrue(self._issues(run, 'attendance_record').exists())

    def test_recalculating_resolves_it(self):
        run = self._run()
        record = self._record()
        record.status = AttendanceStatus.ABSENT
        record.save()
        payroll_sync.resolve_issues(run, [self.employee])
        self.assertFalse(self._issues(run).exists())


class BulkAttendanceTests(_Fixture):

    def test_flag_attendance_flags_bulk_updated_rows(self):
        run = self._run()
        record = self._record()
        record.status = AttendanceStatus.LATE
        AttendanceRecord.objects.bulk_update([record], ['status'])
        self.assertEqual(flag_attendance([record]), 1)
        self.assertTrue(self._issues(run, 'attendance_record').exists())

    def test_with_no_tracked_run_it_costs_one_query(self):
        records = [self._record(day=self.date + dt.timedelta(days=i)) for i in range(5)]
        with CaptureQueriesContext(connection) as queries:
            self.assertEqual(flag_attendance(records), 0)
        self.assertEqual(len(queries), 1)

    def test_rows_without_a_primary_key_are_skipped(self):
        self._run()
        unsaved = AttendanceRecord(employee=self.employee, date=self.date, status='absent')
        self.assertEqual(flag_attendance([unsaved]), 0)

    def test_nothing_is_flagged_inside_payrolls_own_writes(self):
        run = self._run()
        record = self._record()
        with payroll_sync.suppressed():
            flag_attendance([record])
        self.assertFalse(self._issues(run).exists())

    def test_the_sync_engine_flags_a_day_it_changes(self):
        run = self._run()
        self._punch(self.employee, self._at(self.date, 8, 55))
        self._punch(self.employee, self._at(self.date, 17, 30), state=2)
        recompute_days(self.company, [(self.employee.pk, self.date)])
        self.assertEqual(self._issues(run, 'attendance_record').get().change_type, 'CREATED')

    def test_the_sync_engine_rewriting_an_unchanged_day_flags_nothing(self):
        self._punch(self.employee, self._at(self.date, 8, 55))
        self._punch(self.employee, self._at(self.date, 17, 30), state=2)
        recompute_days(self.company, [(self.employee.pk, self.date)])
        run = self._run()
        recompute_days(self.company, [(self.employee.pk, self.date)])
        self.assertFalse(self._issues(run).exists())


class LeaveTests(_Fixture):

    def _policy(self, is_paid):
        return CompanyLeavePolicy.objects.create(
            company=self.company, leave_type='Unpaid' if not is_paid else 'Annual',
            leave_days_per_year=10, is_paid=is_paid)

    def _leave(self, policy, status='Approved'):
        leave = LeaveRequest(
            employee=self.employee, leave_policy=policy, status=status, leave_days=1,
            leave_start_date=self.date, leave_end_date=self.date)
        leave.save(skip_custom_logic=True)
        return leave

    def test_approving_unpaid_leave_flags_the_run(self):
        run = self._run()
        leave = self._leave(self._policy(is_paid=False), status='Pending')
        self.assertFalse(self._issues(run).exists())

        leave.status = 'Approved'
        leave.save(skip_custom_logic=True)

        issue = self._issues(run, 'leave_request').get()
        self.assertEqual(issue.object_id, str(leave.pk))
        self.assertEqual(issue.source_label, 'Unpaid Leave')

    def test_cancelling_unpaid_leave_flags_the_run(self):
        leave = self._leave(self._policy(is_paid=False))
        run = self._run()
        leave.status = 'Cancelled'
        leave.save(skip_custom_logic=True)
        self.assertTrue(self._issues(run, 'leave_request').exists())

    def test_paid_leave_is_not_a_leave_issue(self):
        run = self._run()
        self._leave(self._policy(is_paid=True))
        self.assertFalse(self._issues(run, 'leave_request').exists())

    def test_approved_leave_reaches_payroll_through_its_attendance(self):
        run = self._run()
        record = self._record()
        ServiceLeaveManagementUtils.update_attendance_record_on_approval(
            'Approved', self._policy(is_paid=True), self.employee, self.date, self.date)
        record.refresh_from_db()
        self.assertEqual(record.status, AttendanceStatus.ON_LEAVE)
        self.assertTrue(self._issues(run, 'attendance_record').exists())
