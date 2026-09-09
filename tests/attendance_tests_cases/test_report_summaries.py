"""
The numbers attendance reports put in front of a human.

Three things were wrong, and all three were invisible because the reports still
rendered:

1. The on-screen monthly/weekly report divided ``present_days`` alone by working days,
   while the PDF and Excel export of *the same employee and month* divided
   ``present + late + half + leave`` — and printed that formula in its own column
   header. An employee who arrived late every day read 0% on screen and 100% in the
   file HR emailed them. Neither counted ``exchanged_leave`` at all.
2. ``no_record_days`` was ``working_days - attendance_records.count()``, but that
   queryset also spans weekends and holidays, so it went negative and got clamped to
   0 — hiding exactly the missing days it exists to surface.
3. The daily report read ``attendace_settings`` (no 'n'), a name never assigned, so
   every strict-attendance company's punch details raised NameError into a blanket
   ``except`` and silently vanished from the report.
"""

import datetime as dt
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from attendance.metrics import attendance_rate, average_work_hours, format_rate
from attendance.models import (
    AttendanceRecord,
    AttendanceSettings,
    AttendanceStatus,
    BioTime,
    BiotimePunch,
    PunchState,
    WorkShift,
)
from business_company.models import Company, CompanyLocation, Holiday
from employee.models import EmployeeBasicInformation, EmployeeWorkSchedule

BASE = '/api/service_attendance/attendance-records'


class AttendanceRateTest(TestCase):
    """The one definition every report now shares."""

    def test_late_and_half_days_count_toward_attendance(self):
        # The old on-screen formula returned 0% for this employee.
        rate = attendance_rate(present=0, late=18, half_day=2, working_days=20)
        self.assertEqual(rate, 100.0)

    def test_approved_leave_is_not_absence(self):
        rate = attendance_rate(present=15, on_leave=5, working_days=20)
        self.assertEqual(rate, 100.0)

    def test_exchanged_leave_counts(self):
        """Dropped by every caller before this, so a swapped day looked like absence."""
        self.assertEqual(
            attendance_rate(present=19, exchanged_leave=1, working_days=20), 100.0
        )

    def test_absence_lowers_the_rate(self):
        self.assertEqual(attendance_rate(present=15, working_days=20), 75.0)

    def test_a_period_with_no_working_days_has_no_rate(self):
        """
        A month of nothing but holidays has an undefined rate. Reporting 0% there
        reads as "never showed up" and is how a compliant employee gets flagged.
        """
        self.assertIsNone(attendance_rate(present=0, working_days=0))
        self.assertEqual(format_rate(None), 'N/A')


class AverageWorkHoursTest(TestCase):
    """
    The denominator was every row in the range, not every day worked.

    A holiday, an approved leave and an absence all arrive from the sync as an
    attendance row carrying 0 hours. Dividing by all of them made a full-time
    employee's "average work hours" read as five, on both the dashboard and the
    PDF, for a month in which every day they actually worked was a full eight.
    """

    def test_a_holiday_does_not_drag_the_average_down(self):
        rows = [(AttendanceStatus.PRESENT, 8)] * 20 + [(AttendanceStatus.HOLIDAY, 0)] * 10
        self.assertEqual(average_work_hours(rows), 8.0)

    def test_approved_leave_does_not_drag_the_average_down(self):
        rows = [(AttendanceStatus.PRESENT, 8)] * 15 + [(AttendanceStatus.ON_LEAVE, 0)] * 5
        self.assertEqual(average_work_hours(rows), 8.0)

    def test_an_absence_does_not_drag_the_average_down(self):
        """An absent day has no working day to be short of; it is not a 0-hour one."""
        rows = [(AttendanceStatus.PRESENT, 8)] * 18 + [(AttendanceStatus.ABSENT, 0)] * 2
        self.assertEqual(average_work_hours(rows), 8.0)

    def test_late_and_half_days_are_worked_days(self):
        """Half a day is worked, and its hours are real hours."""
        rows = [
            (AttendanceStatus.PRESENT, 8),
            (AttendanceStatus.LATE, 7),
            (AttendanceStatus.HALF_DAY, 4),
        ]
        self.assertAlmostEqual(average_work_hours(rows), 19 / 3)

    def test_a_holiday_that_was_actually_worked_counts(self):
        """
        Judged on the status, not the calendar. Somebody who came in on a public
        holiday has a PRESENT row with real hours on it, and those hours are as
        real as any other -- what must not count is a holiday nobody worked.
        """
        rows = [(AttendanceStatus.PRESENT, 8)] * 4 + [(AttendanceStatus.PRESENT, 6)]
        self.assertAlmostEqual(average_work_hours(rows), 7.6)

    def test_a_range_with_no_worked_day_has_no_average(self):
        """
        `None`, never 0.0. A fortnight of approved leave has no average working
        day, and 0.0h reads as "turned up and did nothing".
        """
        self.assertIsNone(average_work_hours([(AttendanceStatus.ON_LEAVE, 0)] * 10))
        self.assertIsNone(average_work_hours([]))

    def test_a_worked_day_with_no_hours_recorded_is_not_a_zero(self):
        """A missing punch-out is a gap, not a zero-hour day."""
        rows = [(AttendanceStatus.PRESENT, 8), (AttendanceStatus.PRESENT, None)]
        self.assertEqual(average_work_hours(rows), 8.0)


class ReportFixtureMixin:
    """
    One employee on a Sunday-Thursday week, over a fixed month, with a work shift and
    a company weekend so ``working_days`` is a real number rather than every day.
    """

    MONTH = '2026-07'
    START = dt.date(2026, 7, 1)
    END = dt.date(2026, 7, 31)

    def build_company(self, *, with_settings=True, strict=False):
        company = Company.objects.create(name='Report Co', employee_id_prefix='RC')
        location = CompanyLocation.objects.create(company=company, name='HQ')
        if with_settings:
            AttendanceSettings.objects.create(
                company=company, standard_work_hours=8, time_zone='Asia/Dhaka',
                strict_attendance=strict,
            )
        # Friday + Saturday off, so July 2026 has a stable working-day count.
        # `non_working_days` is a comma-separated CharField, not a list.
        Holiday.objects.create(
            company=company, name='Weekly Holidays', date=self.START,
            is_recurring_weekly=True, non_working_days='friday,saturday',
        )
        return company, location

    def build_employee(self, company, location, emp_id='RC001'):
        employee = EmployeeBasicInformation.objects.create(
            employee_id=emp_id, employee_first_name='Rep', employee_last_name='Ort',
            employee_company=company, employee_working_location=location,
            employee_status='Active',
            employee_joining_date=self.START - dt.timedelta(days=365),
        )
        shift = WorkShift.objects.create(
            name='Day', start_time=dt.time(9, 0), end_time=dt.time(17, 0),
            grace_period_minutes=15, break_duration_minutes=60,
        )
        shift.company.add(company)
        shift.location.add(location)
        EmployeeWorkSchedule.objects.create(
            employee=employee, workshift=shift,
            effective_from=self.START - dt.timedelta(days=30), is_current=True,
        )
        return employee

    def working_dates(self, company):
        """July 2026 dates that are neither Friday nor Saturday."""
        days = []
        day = self.START
        while day <= self.END:
            if day.weekday() not in (4, 5):  # Fri, Sat
                days.append(day)
            day += dt.timedelta(days=1)
        return days

    def record(self, employee, day, status, **kwargs):
        return AttendanceRecord.objects.create(
            employee=employee, date=day, status=status,
            check_in_method='biometric', check_out_method='biometric',
            check_in_location='HQ', check_out_location='HQ',
            **kwargs,
        )

    def superuser_client(self):
        user = get_user_model().objects.create_superuser('reporter', 'r@example.com', 'pw')
        client = APIClient()
        client.force_authenticate(user=user)
        return client


class MonthlyReportSummaryTest(ReportFixtureMixin, TestCase):

    def setUp(self):
        self.company, self.location = self.build_company()
        self.employee = self.build_employee(self.company, self.location)
        self.client = self.superuser_client()
        self.days = self.working_dates(self.company)

    def get_report(self):
        return self.client.get(f'{BASE}/employee-monthly-report/', {
            'employee_id': self.employee.employee_id,
            'month': self.MONTH,
            'company_id': self.company.id,
        })

    def test_an_employee_late_every_day_is_not_reported_as_zero_percent(self):
        """
        The headline bug. `present_days / working_days` scored a person who turned up
        for every single shift — late, but there — at 0%.
        """
        for day in self.days:
            self.record(self.employee, day, AttendanceStatus.LATE, late_minutes=20)

        response = self.get_report()

        self.assertEqual(response.status_code, 200)
        summary = response.data['summary']
        self.assertEqual(summary['late_days'], len(self.days))
        self.assertEqual(summary['attendance_percentage'], '100.0%')

    def test_leave_and_half_days_are_credited(self):
        for day in self.days[:10]:
            self.record(self.employee, day, AttendanceStatus.PRESENT)
        for day in self.days[10:14]:
            self.record(self.employee, day, AttendanceStatus.HALF_DAY)
        for day in self.days[14:16]:
            self.record(self.employee, day, AttendanceStatus.ON_LEAVE)
        for day in self.days[16:18]:
            self.record(self.employee, day, AttendanceStatus.EXCHANGED_LEAVE)
        for day in self.days[18:]:
            self.record(self.employee, day, AttendanceStatus.ABSENT)

        summary = self.get_report().data['summary']
        credited = 10 + 4 + 2 + 2
        expected = attendance_rate(
            present=10, half_day=4, on_leave=2, exchanged_leave=2,
            working_days=len(self.days),
        )

        self.assertEqual(summary['half_days'], 4)
        self.assertEqual(summary['on_leave_days'], 2)
        self.assertEqual(summary['attendance_percentage'], format_rate(expected))
        self.assertAlmostEqual(expected, credited / len(self.days) * 100, places=6)

    def test_no_record_days_counts_working_days_with_no_record(self):
        """
        Was `working_days - attendance_records.count()`. The queryset also holds the
        weekend and holiday rows, so filling those in drove the figure below zero.
        """
        for day in self.days[:5]:
            self.record(self.employee, day, AttendanceStatus.PRESENT)
        # Weekend rows, which the old subtraction counted against the working days.
        day = self.START
        while day <= self.END:
            if day.weekday() in (4, 5):
                self.record(self.employee, day, AttendanceStatus.HOLIDAY)
            day += dt.timedelta(days=1)

        summary = self.get_report().data['summary']

        self.assertGreaterEqual(summary['no_record_days'], 0)
        self.assertEqual(summary['no_record_days'], len(self.days) - 5)

    def test_a_company_without_attendance_settings_still_renders(self):
        """
        `AttendanceSettings...first().strict_attendance` on a company that has none
        raised AttributeError into the blanket except, and surfaced to the user as a
        400 reading "'NoneType' object has no attribute 'strict_attendance'".
        """
        company, location = self.build_company(with_settings=False)
        company.name = 'No Settings Co'
        company.save()
        employee = self.build_employee(company, location, emp_id='NS001')
        self.record(employee, self.days[0], AttendanceStatus.PRESENT)

        response = self.client.get(f'{BASE}/employee-monthly-report/', {
            'employee_id': employee.employee_id,
            'month': self.MONTH,
            'company_id': company.id,
        })

        self.assertEqual(response.status_code, 200, response.data)
        self.assertFalse(response.data['strict_attendance_mode'])


class WeeklyReportSummaryTest(ReportFixtureMixin, TestCase):

    def setUp(self):
        self.company, self.location = self.build_company()
        self.employee = self.build_employee(self.company, self.location)
        self.client = self.superuser_client()

    def test_weekly_report_uses_the_same_rate_definition(self):
        # The endpoint resolves the week containing the given date itself, so ask for
        # the week first and fill in exactly the working days it reports.
        asked_for = dt.date(2026, 7, 5)
        response = self.client.get(f'{BASE}/employee-weekly-report/', {
            'employee_id': self.employee.employee_id,
            'date': asked_for.strftime('%Y-%m-%d'),
            'company_id': self.company.id,
        })
        self.assertEqual(response.status_code, 200, response.data)
        period = response.data['report_period']
        week_start = dt.datetime.strptime(period['week_start'], '%Y-%m-%d').date()
        working_days = period['working_days']

        day = week_start
        while day <= dt.datetime.strptime(period['week_end'], '%Y-%m-%d').date():
            if day.weekday() not in (4, 5):  # Fri, Sat are the company's weekend
                self.record(self.employee, day, AttendanceStatus.LATE, late_minutes=10)
            day += dt.timedelta(days=1)

        response = self.client.get(f'{BASE}/employee-weekly-report/', {
            'employee_id': self.employee.employee_id,
            'date': asked_for.strftime('%Y-%m-%d'),
            'company_id': self.company.id,
        })

        summary = response.data['summary']
        self.assertEqual(summary['late_days'], working_days)
        # Every owed day was worked - late, but worked. The week is 100%, not 0%.
        self.assertEqual(summary['attendance_percentage'], '100.0%')


class DailyReportPunchDetailsTest(ReportFixtureMixin, TestCase):
    """
    `attendace_settings` — a name that is never assigned — was read inside the strict
    branch. NameError, swallowed, and `punch_details` never reached the response for
    any company running strict attendance.
    """

    def setUp(self):
        self.company, self.location = self.build_company(strict=True)
        BioTime.objects.create(
            company=self.company, bio_time_base_url='http://biotime.invalid',
            bio_time_username='u', bio_time_password='p',
        )
        self.employee = self.build_employee(self.company, self.location)
        self.client = self.superuser_client()
        self.day = dt.date(2026, 7, 6)  # Monday
        tz = timezone.get_current_timezone()
        self.record(
            self.employee, self.day, AttendanceStatus.PRESENT,
            check_in_time=timezone.make_aware(dt.datetime(2026, 7, 6, 9, 0), tz),
            check_out_time=timezone.make_aware(dt.datetime(2026, 7, 6, 17, 30), tz),
            workhours=Decimal('7.50'),
        )
        for hour, state in ((9, PunchState.CHECK_IN), (17, PunchState.CHECK_OUT)):
            BiotimePunch.objects.create(
                company=self.company, employee=self.employee,
                emp_code=self.employee.employee_id,
                punch_time=timezone.make_aware(dt.datetime(2026, 7, 6, hour, 0), tz),
                punch_state=int(state), area_alias='HQ',
            )

    def test_strict_attendance_daily_report_returns_punch_details(self):
        response = self.client.get(f'{BASE}/employee-daily-report/', {
            'employee_id': self.employee.employee_id,
            'date': self.day.strftime('%Y-%m-%d'),
            'company_id': self.company.id,
        })

        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(
            response.data['strict_attendance_mode'],
            'strict mode was switched off by the swallowed NameError',
        )
        self.assertIn('punch_details', response.data)
        self.assertIsNone(response.data['punch_details']['punch_fetch_error'])
