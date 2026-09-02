"""
The prefetched report context, and the report endpoints that now depend on it.

Reports had no test coverage at all, which is how ``company_custom_range_report``
managed to reference an undefined ``employee`` and return 400 for its entire life
without anyone noticing. These tests exercise the context directly and assert the
query cost is bounded.
"""

import datetime as dt

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from attendance.models import (
    AttendanceRecord,
    AttendanceRegularizationRequest,
    AttendanceSettings,
    AttendanceStatus,
    BiotimePunch,
    PunchState,
    WorkShift,
)
from attendance.report_context import ReportContext
from business_company.models import Company, CompanyLocation, Holiday
from employee.models import EmployeeBasicInformation, EmployeeWorkSchedule
from service_leave_management.models import CompanyLeavePolicy, LeaveRequest


class ReportContextTestBase(TestCase):

    def setUp(self):
        self.company = Company.objects.create(name='Report Co', employee_id_prefix='RC')
        self.location = CompanyLocation.objects.create(company=self.company, name='HQ')
        AttendanceSettings.objects.create(
            company=self.company,
            tracking_methods=['biometric'],
            working_days=['sunday', 'monday', 'tuesday', 'wednesday', 'thursday'],
            standard_work_hours=8,
            time_zone='Asia/Dhaka',
        )
        self.start = dt.date(2026, 7, 1)
        self.end = dt.date(2026, 7, 7)
        self.tz = timezone.get_current_timezone()

        self.shift = WorkShift.objects.create(
            name='Day', start_time=dt.time(9, 0), end_time=dt.time(17, 0),
            grace_period_minutes=15, break_duration_minutes=60,
        )
        self.shift.company.add(self.company)

        self.employees = []
        for index in range(5):
            employee = EmployeeBasicInformation.objects.create(
                employee_id=f'RC{index:03d}',
                employee_first_name='Report',
                employee_last_name=str(index),
                employee_company=self.company,
                employee_working_location=self.location,
                employee_joining_date=self.start - dt.timedelta(days=365),
            )
            EmployeeWorkSchedule.objects.create(
                employee=employee, workshift=self.shift,
                effective_from=self.start - dt.timedelta(days=30),
                effective_to=None, is_current=True,
            )
            self.employees.append(employee)

        self.employee = self.employees[0]

    def _record(self, employee, date, status=AttendanceStatus.PRESENT, **extra):
        defaults = dict(
            employee=employee, date=date, status=status,
            check_in_method='biometric', check_out_method='biometric',
            check_in_location='HO', check_out_location='HO',
            workhours=8, overtime_hours=0, late_minutes=0,
        )
        defaults.update(extra)
        return AttendanceRecord.objects.create(**defaults)


class HolidayScopeTest(ReportContextTestBase):
    """
    ``Holiday.location`` is nullable, and null means "not scoped to a location" - i.e.
    the whole company. ``Holiday.is_date_off`` read it as mutually exclusive with a
    location-specific holiday: given a location it matched only that location's rows.
    Since the sync and every report always pass a location, a company-wide holiday
    applied to nobody at all.
    """

    def test_a_company_wide_holiday_applies_to_an_employee_with_a_location(self):
        Holiday.objects.create(company=self.company, name='Eid', date=self.start)

        ctx = ReportContext(self.company, self.employees, self.start, self.end)

        self.assertTrue(
            ctx.is_holiday(self.employee, self.start),
            'a company-wide holiday did not apply to an employee who has a location',
        )
        self.assertEqual(ctx.holiday_info(self.employee, self.start)['name'], 'Eid')

    def test_a_location_specific_holiday_applies_only_there(self):
        other = CompanyLocation.objects.create(company=self.company, name='Branch')
        Holiday.objects.create(
            company=self.company, name='Branch Day', date=self.start, location=other,
        )

        ctx = ReportContext(self.company, self.employees, self.start, self.end)

        self.assertFalse(ctx.is_holiday(self.employee, self.start))

    def test_a_weekly_holiday_is_recognised(self):
        Holiday.objects.create(
            company=self.company, name='Weekly Holidays',
            is_recurring_weekly=True, non_working_days='friday,saturday',
        )

        ctx = ReportContext(self.company, self.employees, self.start, self.end)

        friday = dt.date(2026, 7, 3)
        self.assertEqual(friday.strftime('%A'), 'Friday')
        self.assertTrue(ctx.is_holiday(self.employee, friday))
        self.assertTrue(ctx.is_weekend(friday))


class PendingMarkerTest(ReportContextTestBase):

    def test_pending_leave_and_regularization_produce_markers(self):
        policy = CompanyLeavePolicy.objects.create(
            company=self.company, leave_type='Casual', leave_days_per_year=10,
        )
        LeaveRequest(
            employee=self.employee, leave_policy=policy,
            leave_start_date=self.start, leave_end_date=self.start,
            leave_days=1, status='Pending',
        ).save(skip_custom_logic=True)

        record = self._record(self.employee, self.start + dt.timedelta(days=1))
        AttendanceRegularizationRequest.objects.create(
            attendance_record=record, employee=self.employee,
            date=record.date, status='pending', reason='forgot', reviewer_comments='',
        )

        ctx = ReportContext(self.company, self.employees, self.start, self.end)

        self.assertEqual(ctx.pending_markers(self.employee, self.start), '*AFL')
        self.assertEqual(ctx.pending_markers(self.employee, record.date), '*AFR')
        self.assertEqual(ctx.pending_markers(self.employee, self.end), '')

    def test_details_carry_a_link(self):
        policy = CompanyLeavePolicy.objects.create(
            company=self.company, leave_type='Casual', leave_days_per_year=10,
        )
        LeaveRequest(
            employee=self.employee, leave_policy=policy,
            leave_start_date=self.start, leave_end_date=self.start,
            leave_days=1, status='Pending',
        ).save(skip_custom_logic=True)

        ctx = ReportContext(self.company, self.employees, self.start, self.end)
        details = ctx.leave_details(self.employee, self.start)

        self.assertTrue(details['applied_for_leave'])
        self.assertTrue(details['link'])
        self.assertFalse(ctx.leave_details(self.employee, self.end)['applied_for_leave'])


class SummaryTest(ReportContextTestBase):

    def test_counts_and_totals(self):
        self._record(self.employee, self.start, AttendanceStatus.PRESENT, workhours=8, overtime_hours=1)
        self._record(self.employee, self.start + dt.timedelta(days=1), AttendanceStatus.ABSENT, workhours=0)
        self._record(self.employee, self.start + dt.timedelta(days=2), AttendanceStatus.LATE, workhours=7, late_minutes=30)
        self._record(self.employee, self.start + dt.timedelta(days=3), AttendanceStatus.HOLIDAY, workhours=0)

        ctx = ReportContext(self.company, self.employees, self.start, self.end)
        stats = ctx.summary_for(self.employee)

        self.assertEqual(stats['present'], 1)
        self.assertEqual(stats['absent'], 1)
        self.assertEqual(stats['late'], 1)
        self.assertEqual(stats['holiday'], 1)
        self.assertEqual(stats['working_days'], 3)
        self.assertEqual(stats['total_worked_hours'], 15)
        self.assertEqual(stats['total_overtime_hours'], 1)
        self.assertEqual(stats['total_regular_hours'], 14)
        self.assertEqual(stats['total_late_minutes'], 30)

    def test_records_are_isolated_per_employee(self):
        self._record(self.employees[0], self.start)
        self._record(self.employees[1], self.start)

        ctx = ReportContext(self.company, self.employees, self.start, self.end)

        self.assertEqual(len(ctx.records_for(self.employees[0])), 1)
        self.assertEqual(len(ctx.records_for(self.employees[2])), 0)


class NightShiftPunchGroupingTest(ReportContextTestBase):
    """Displayed punches follow shift ownership, not the calendar date."""

    def setUp(self):
        super().setUp()
        night = WorkShift.objects.create(
            name='Night', start_time=dt.time(22, 0), end_time=dt.time(6, 0),
            is_night_shift=True, grace_period_minutes=15, break_duration_minutes=60,
        )
        night.company.add(self.company)
        EmployeeWorkSchedule.objects.filter(employee=self.employee).update(workshift=night)

    def test_a_morning_punch_is_shown_on_the_previous_days_row(self):
        for when, state in (
            (timezone.make_aware(dt.datetime.combine(self.start, dt.time(22, 0)), self.tz), PunchState.CHECK_IN),
            (timezone.make_aware(dt.datetime.combine(self.start + dt.timedelta(days=1), dt.time(6, 0)), self.tz), PunchState.CHECK_OUT),
        ):
            BiotimePunch.objects.create(
                company=self.company, employee=self.employee,
                emp_code=self.employee.employee_id, punch_time=when,
                punch_state=int(state), area_alias='HO',
            )

        ctx = ReportContext(
            self.company, [self.employee], self.start, self.end, with_punches=True,
        )

        self.assertEqual(len(ctx.punches_for(self.employee, self.start)), 2)
        self.assertEqual(len(ctx.punches_for(self.employee, self.start + dt.timedelta(days=1))), 0)


class ReportQueryCostTest(ReportContextTestBase):
    """
    The context must cost a fixed number of queries no matter how many employees or
    days it covers - the whole point of replacing the per-employee-day lookups.
    """

    def test_building_the_context_is_a_fixed_cost(self):
        for employee in self.employees:
            for offset in range(7):
                self._record(employee, self.start + dt.timedelta(days=offset))

        with CaptureQueriesContext(connection) as ctx_queries:
            ReportContext(self.company, self.employees, self.start, self.end)

        self.assertLess(
            len(ctx_queries.captured_queries), 12,
            f"context build took {len(ctx_queries.captured_queries)} queries",
        )

    def test_answering_every_employee_day_costs_nothing_further(self):
        for employee in self.employees:
            for offset in range(7):
                self._record(employee, self.start + dt.timedelta(days=offset))

        report = ReportContext(self.company, self.employees, self.start, self.end)

        with self.assertNumQueries(0):
            for employee in self.employees:
                report.summary_for(employee)
                for offset in range(7):
                    day = self.start + dt.timedelta(days=offset)
                    report.record_for(employee, day)
                    report.is_weekend(day)
                    report.is_holiday(employee, day)
                    report.pending_markers(employee, day)
                    report.duty_duration_hours(employee, day)
