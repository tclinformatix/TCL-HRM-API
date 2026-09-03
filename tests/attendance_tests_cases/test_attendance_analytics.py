"""
The Attendance Records page's analytics.

What this pins, in the order the bugs mattered:

1. **The KPI cards double as the status filter.** The summary used to be computed from
   the same post-filter queryset as the list, so clicking "Late" zeroed every other
   card and rewrote "Total" to the late count.
2. **The counts were 1.** ``queryset.order_by('employee__employee_id')`` followed by
   ``.values_list('status').annotate(Count('status'))`` folds the ordering field into
   the GROUP BY, so the aggregate grouped by (status, employee) and every card
   displayed a per-employee count rather than the company's.
3. **The department chart was fiction.** There was no backend breakdown at all; the
   browser built one from the twenty rows on the current page and labelled it
   company-wide.
4. **The rate fell on holidays.** "Present rate" divided by every row including
   holiday and leave, so a public holiday lowered the company's attendance.
"""

import datetime as dt
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from attendance.ingest_coverage import record_fetch
from attendance.models import (
    AttendanceRecord,
    AttendanceSettings,
    AttendanceStatus,
    WorkShift,
)
from business_company.models import (
    Company,
    CompanyDepartment,
    CompanyLocation,
    Holiday,
)
from employee.models import EmployeeBasicInformation, EmployeeWorkSchedule

ANALYTICS = '/api/service_attendance/attendance-records/analytics/'
LIST = '/api/service_attendance/attendance-records/list-attendance-records/'


class AnalyticsTestBase(TestCase):

    DAY = dt.date(2026, 7, 6)  # a Monday

    def setUp(self):
        self.company = Company.objects.create(name='Analytics Co', employee_id_prefix='AC')
        self.location = CompanyLocation.objects.create(company=self.company, name='HQ')
        self.other_location = CompanyLocation.objects.create(company=self.company, name='Annex')
        self.engineering = CompanyDepartment.objects.create(
            company=self.company, location=self.location,
            name='Engineering', department_id_prefix='EN',
        )
        self.support = CompanyDepartment.objects.create(
            company=self.company, location=self.location,
            name='Support', department_id_prefix='SU',
        )
        AttendanceSettings.objects.create(
            company=self.company, standard_work_hours=8, time_zone='Asia/Dhaka',
        )
        self.shift = WorkShift.objects.create(
            name='Day', start_time=dt.time(9, 0), end_time=dt.time(17, 0),
            grace_period_minutes=15, break_duration_minutes=60,
        )
        self.shift.company.add(self.company)
        self.shift.location.add(self.location)

        user = get_user_model().objects.create_superuser('analyst', 'a@example.com', 'pw')
        self.client = APIClient()
        self.client.force_authenticate(user=user)
        self._seq = 0

    def employee(self, department=None, location=None, status='Active'):
        self._seq += 1
        employee = EmployeeBasicInformation.objects.create(
            employee_id=f'AC{self._seq:03d}',
            employee_first_name='Emp', employee_last_name=str(self._seq),
            employee_company=self.company,
            employee_working_location=location or self.location,
            employee_department=department or self.engineering,
            employee_status=status,
            employee_joining_date=self.DAY - dt.timedelta(days=365),
        )
        EmployeeWorkSchedule.objects.create(
            employee=employee, workshift=self.shift,
            effective_from=self.DAY - dt.timedelta(days=30), is_current=True,
        )
        return employee

    def record(self, employee, status, day=None, **kwargs):
        return AttendanceRecord.objects.create(
            employee=employee, date=day or self.DAY, status=status,
            check_in_method=kwargs.pop('check_in_method', 'biometric'),
            check_out_method='biometric',
            check_in_location='HQ', check_out_location='HQ',
            **kwargs,
        )

    def at(self, hour, minute=0, day=None):
        return timezone.make_aware(
            dt.datetime.combine(day or self.DAY, dt.time(hour, minute)),
            timezone.get_current_timezone(),
        )

    def get(self, **params):
        params.setdefault('company_id', self.company.id)
        params.setdefault('date', self.DAY.strftime('%Y-%m-%d'))
        response = self.client.get(ANALYTICS, params)
        self.assertEqual(response.status_code, 200, getattr(response, 'data', response))
        return response.data


class HeadcountAndRatesTest(AnalyticsTestBase):

    def seed_a_normal_day(self):
        for _ in range(10):
            self.record(self.employee(), AttendanceStatus.PRESENT)
        for _ in range(4):
            self.record(self.employee(), AttendanceStatus.LATE, late_minutes=25)
        for _ in range(2):
            self.record(self.employee(), AttendanceStatus.HALF_DAY)
        for _ in range(3):
            self.record(self.employee(), AttendanceStatus.ABSENT)
        for _ in range(2):
            self.record(self.employee(), AttendanceStatus.ON_LEAVE)
        self.record(self.employee(), AttendanceStatus.EXCHANGED_LEAVE)

    def test_status_counts_are_company_totals_not_one_per_employee(self):
        """The GROUP BY leak: every one of these used to come back as 1."""
        self.seed_a_normal_day()

        headcount = self.get()['headcount']

        self.assertEqual(headcount[AttendanceStatus.PRESENT], 10)
        self.assertEqual(headcount[AttendanceStatus.LATE], 4)
        self.assertEqual(headcount[AttendanceStatus.HALF_DAY], 2)
        self.assertEqual(headcount[AttendanceStatus.ABSENT], 3)
        self.assertEqual(headcount[AttendanceStatus.ON_LEAVE], 2)
        self.assertEqual(headcount[AttendanceStatus.EXCHANGED_LEAVE], 1)
        self.assertEqual(headcount['total'], 22)

    def test_scheduled_excludes_people_who_owed_no_day(self):
        self.seed_a_normal_day()

        headcount = self.get()['headcount']

        # 22 rows, less 2 on leave and 1 exchanged leave.
        self.assertEqual(headcount['scheduled'], 19)
        self.assertEqual(headcount['attended'], 16)  # 10 present + 4 late + 2 half

    def test_attendance_rate_is_measured_against_the_scheduled(self):
        self.seed_a_normal_day()

        rates = self.get()['rates']

        self.assertAlmostEqual(rates['attendance_rate'], round(16 / 19 * 100, 1))
        self.assertAlmostEqual(rates['absence_rate'], round(3 / 19 * 100, 1))
        # Of the 16 who turned up, 4 were late.
        self.assertAlmostEqual(rates['punctuality_rate'], round(12 / 16 * 100, 1))

    def test_a_holiday_does_not_depress_the_attendance_rate(self):
        """
        The old rate divided by every row, so a company-wide holiday - where nobody
        owed a day - reported near-zero attendance.
        """
        for _ in range(5):
            self.record(self.employee(), AttendanceStatus.PRESENT)
        for _ in range(15):
            self.record(self.employee(), AttendanceStatus.HOLIDAY)

        data = self.get()

        self.assertEqual(data['headcount']['scheduled'], 5)
        self.assertEqual(data['rates']['attendance_rate'], 100.0)

    def test_a_day_with_nobody_scheduled_has_no_rate_rather_than_zero(self):
        for _ in range(3):
            self.record(self.employee(), AttendanceStatus.HOLIDAY)

        rates = self.get()['rates']

        self.assertIsNone(rates['attendance_rate'])
        self.assertIsNone(rates['absence_rate'])

    def test_an_empty_day_returns_zeroes_not_an_error(self):
        data = self.get()

        self.assertEqual(data['headcount']['total'], 0)
        self.assertIsNone(data['rates']['attendance_rate'])
        self.assertEqual(data['status_breakdown'], [])
        self.assertEqual(data['trend'], [])


class FilterIndependenceTest(AnalyticsTestBase):
    """
    The headline regression. The KPI cards *are* the status filter, so they have to
    keep describing the whole day when one of them is active.
    """

    def setUp(self):
        super().setUp()
        for _ in range(6):
            self.record(self.employee(), AttendanceStatus.PRESENT)
        for _ in range(2):
            self.record(self.employee(), AttendanceStatus.LATE, late_minutes=30)
        self.record(self.employee(), AttendanceStatus.ABSENT)

    def test_the_status_filter_does_not_change_the_analytics(self):
        unfiltered = self.get()
        filtered = self.get(status='late')

        self.assertEqual(unfiltered['headcount'], filtered['headcount'])
        self.assertEqual(unfiltered['rates'], filtered['rates'])
        self.assertEqual(unfiltered['status_breakdown'], filtered['status_breakdown'])

    def test_the_list_summary_also_survives_its_own_status_filter(self):
        """
        The list endpoint keeps a `summary` block, and it had the same defect: the
        counts were taken after the status filter narrowed the queryset.
        """
        base = self.client.get(LIST, {
            'company_id': self.company.id, 'date': self.DAY.strftime('%Y-%m-%d'),
        }).data['summary']
        narrowed = self.client.get(LIST, {
            'company_id': self.company.id, 'date': self.DAY.strftime('%Y-%m-%d'),
            'status': 'late',
        }).data

        self.assertEqual(base['total_records'], 9)
        self.assertEqual(base['present_count'], 6)
        self.assertEqual(narrowed['summary'], base)
        # ...while the rows themselves are filtered.
        self.assertEqual(narrowed['paginated_data']['count'], 2)

    def test_department_and_location_filters_do_narrow_the_analytics(self):
        """The status filter is the only one that is ignored."""
        elsewhere = self.employee(department=self.support)
        self.record(elsewhere, AttendanceStatus.ABSENT)

        everyone = self.get()
        support_only = self.get(department_id=self.support.id)

        self.assertEqual(everyone['headcount']['total'], 10)
        self.assertEqual(support_only['headcount']['total'], 1)


class BreakdownTest(AnalyticsTestBase):
    """
    The department and location charts had no backend source: the page built them in
    the browser from the current page of results and presented that as company-wide.
    """

    def test_department_breakdown_covers_every_row_not_one_page(self):
        # More rows than any page size the UI offers.
        for _ in range(30):
            self.record(self.employee(department=self.engineering), AttendanceStatus.PRESENT)
        for _ in range(10):
            self.record(self.employee(department=self.support), AttendanceStatus.ABSENT)

        breakdown = {row['name']: row for row in self.get()['department_breakdown']}

        self.assertEqual(breakdown['Engineering']['total'], 30)
        self.assertEqual(breakdown['Support']['absent'], 10)
        self.assertEqual(breakdown['Engineering']['attendance_rate'], 100.0)
        self.assertEqual(breakdown['Support']['attendance_rate'], 0.0)

    def test_worst_department_is_listed_first(self):
        for _ in range(10):
            self.record(self.employee(department=self.engineering), AttendanceStatus.PRESENT)
        for _ in range(5):
            self.record(self.employee(department=self.support), AttendanceStatus.ABSENT)

        breakdown = self.get()['department_breakdown']

        self.assertEqual(breakdown[0]['name'], 'Support')

    def test_ranking_is_by_absence_count_not_rate_alone(self):
        """
        Sorting on rate alone put a one-person department with a single absence
        (100%) above a large one missing twenty people, so the "worst departments"
        chart listed the least significant ones.
        """
        for _ in range(20):
            self.record(self.employee(department=self.engineering), AttendanceStatus.ABSENT)
        for _ in range(30):
            self.record(self.employee(department=self.engineering), AttendanceStatus.PRESENT)
        self.record(self.employee(department=self.support), AttendanceStatus.ABSENT)

        breakdown = self.get()['department_breakdown']

        self.assertEqual(breakdown[0]['name'], 'Engineering')
        self.assertEqual(breakdown[0]['absent'], 20)
        # ...even though Support is at 100% and Engineering at 40%.
        self.assertEqual(breakdown[1]['absence_rate'], 100.0)

    def test_location_breakdown_splits_by_working_location(self):
        for _ in range(4):
            self.record(self.employee(location=self.location), AttendanceStatus.PRESENT)
        for _ in range(2):
            self.record(self.employee(location=self.other_location), AttendanceStatus.ABSENT)

        breakdown = {row['name']: row for row in self.get()['location_breakdown']}

        self.assertEqual(breakdown['HQ']['attended'], 4)
        self.assertEqual(breakdown['Annex']['absent'], 2)

    def test_employees_without_a_department_are_named_not_dropped(self):
        employee = self.employee()
        employee.employee_department = None
        employee.save()
        self.record(employee, AttendanceStatus.ABSENT)

        names = [row['name'] for row in self.get()['department_breakdown']]

        self.assertIn('Not Assigned', names)


class PunctualityAndHoursTest(AnalyticsTestBase):

    def test_late_minutes_are_summarised_and_the_worst_are_named(self):
        for minutes in (10, 45, 90):
            self.record(self.employee(), AttendanceStatus.LATE, late_minutes=minutes)
        self.record(self.employee(), AttendanceStatus.PRESENT, late_minutes=0)

        punctuality = self.get()['punctuality']

        self.assertEqual(punctuality['late_count'], 3)
        self.assertEqual(punctuality['total_late_minutes'], 145)
        self.assertAlmostEqual(punctuality['avg_late_minutes'], 48.33, places=2)
        self.assertEqual(punctuality['worst_late'][0]['late_minutes'], 90)
        # Named and addressable, so the row can deep-link to the person's page.
        self.assertTrue(punctuality['worst_late'][0]['employee_id'])
        self.assertTrue(punctuality['worst_late'][0]['pk'])
        self.assertTrue(punctuality['worst_late'][0]['name'])

    def test_hours_are_totalled_over_the_people_who_actually_worked(self):
        self.record(self.employee(), AttendanceStatus.PRESENT,
                    workhours=Decimal('8.00'), overtime_hours=Decimal('0.00'))
        self.record(self.employee(), AttendanceStatus.PRESENT,
                    workhours=Decimal('10.00'), overtime_hours=Decimal('2.00'))
        # An absent day carries no hours and must not drag the average down.
        self.record(self.employee(), AttendanceStatus.ABSENT)

        hours = self.get()['hours']

        self.assertEqual(hours['total_workhours'], 18.0)
        self.assertEqual(hours['avg_workhours'], 9.0)
        self.assertEqual(hours['total_overtime_hours'], 2.0)
        self.assertEqual(hours['overtime_employee_count'], 1)
        self.assertEqual(hours['standard_work_hours'], 8.0)

    def test_short_days_are_flagged_against_the_company_standard(self):
        self.record(self.employee(), AttendanceStatus.PRESENT, workhours=Decimal('8.00'))
        self.record(self.employee(), AttendanceStatus.PRESENT, workhours=Decimal('2.00'))

        hours = self.get()['hours']

        self.assertEqual(hours['short_day_count'], 1)
        # The threshold is published so the UI can name it instead of saying
        # "short days" and leaving the reader to guess what counts as short.
        self.assertEqual(hours['short_day_threshold'], 6.0)

    def test_short_days_name_the_people_not_just_a_count(self):
        """A bare "184 short days" is not actionable: it names nobody."""
        for hrs in ('1.00', '3.00', '8.00'):
            self.record(self.employee(), AttendanceStatus.PRESENT, workhours=Decimal(hrs))

        shortest = self.get()['hours']['shortest_days']

        self.assertEqual(len(shortest), 2)
        self.assertEqual(shortest[0]['workhours'], 1.0)  # worst first
        self.assertEqual(shortest[1]['workhours'], 3.0)
        self.assertTrue(shortest[0]['pk'])
        self.assertTrue(shortest[0]['name'])


class CoverageTest(AnalyticsTestBase):
    """What on this day should a human look at before trusting it."""

    def test_missing_checkouts_and_provisional_records_are_counted(self):
        self.record(
            self.employee(), AttendanceStatus.PRESENT,
            check_in_time=self.at(9), check_out_time=None,
        )
        self.record(
            self.employee(), AttendanceStatus.PRESENT,
            check_in_time=self.at(9), check_out_time=self.at(17),
            data_confidence=AttendanceRecord.CONFIDENCE_PROVISIONAL,
            provisional_reason='ingest gap',
        )
        self.record(self.employee(), AttendanceStatus.PRESENT, check_in_method='manual')
        self.record(self.employee(), AttendanceStatus.PRESENT, is_regularized=True)

        coverage = self.get()['coverage']

        self.assertEqual(coverage['missing_checkout'], 1)
        self.assertEqual(coverage['provisional'], 1)
        self.assertEqual(coverage['manual_entries'], 1)
        self.assertEqual(coverage['regularized'], 1)

    def test_an_unverified_day_says_whether_a_re_sync_would_settle_it(self):
        """
        "Unverified 344" on its own is not an answer to anything.

        Migration 0059 stamped every pre-existing record ``unverified``, so the flag
        arrives on whole historical days at once and names no defect anyone can go and
        fix. What the user actually needs to know is whether re-running the sync would
        clear it — and that turns entirely on whether the punches behind the day have
        since been fetched.
        """
        record_fetch(
            self.company,
            self.at(0) - dt.timedelta(days=1),
            self.at(0) + dt.timedelta(days=2),
        )
        self.record(
            self.employee(), AttendanceStatus.PRESENT,
            data_confidence=AttendanceRecord.CONFIDENCE_UNVERIFIED,
        )

        coverage = self.get()['coverage']

        self.assertEqual(coverage['unverified'], 1)
        self.assertTrue(coverage['day_covered'])
        self.assertEqual(
            coverage['coverage_tracked_from'],
            (self.DAY - dt.timedelta(days=1)).strftime('%Y-%m-%d'),
        )

    def test_a_day_older_than_coverage_tracking_is_not_claimed_as_re_syncable(self):
        """The opposite instruction: this one can never be confirmed, so don't imply it can."""
        record_fetch(
            self.company,
            self.at(0) + dt.timedelta(days=10),
            self.at(0) + dt.timedelta(days=11),
        )
        self.record(
            self.employee(), AttendanceStatus.PRESENT,
            data_confidence=AttendanceRecord.CONFIDENCE_UNVERIFIED,
        )

        coverage = self.get()['coverage']

        self.assertFalse(coverage['day_covered'])
        self.assertEqual(
            coverage['coverage_tracked_from'],
            (self.DAY + dt.timedelta(days=10)).strftime('%Y-%m-%d'),
        )

    def test_a_company_that_has_never_been_fetched_reports_no_tracking_start(self):
        self.record(self.employee(), AttendanceStatus.PRESENT)

        coverage = self.get()['coverage']

        self.assertIsNone(coverage['coverage_tracked_from'])
        self.assertFalse(coverage['day_covered'])

    def test_a_day_still_in_progress_is_not_reported_as_a_coverage_gap(self):
        """
        Coverage of the future cannot exist, and demanding it would mark today —
        the screen people actually look at — as incomplete every time.
        """
        today = timezone.localdate()
        record_fetch(
            self.company,
            timezone.now() - dt.timedelta(days=2),
            timezone.now(),
        )
        self.record(self.employee(), AttendanceStatus.PRESENT, day=today)

        coverage = self.get(date=today.strftime('%Y-%m-%d'))['coverage']

        self.assertTrue(coverage['day_covered'])

    def test_a_locked_day_says_so(self):
        self.record(self.employee(), AttendanceStatus.PRESENT, is_locked=True)

        self.assertTrue(self.get()['day']['is_locked'])

    def test_a_holiday_is_named(self):
        Holiday.objects.create(
            company=self.company, name='Independence Day', date=self.DAY,
        )
        self.record(self.employee(), AttendanceStatus.HOLIDAY)

        day = self.get()['day']

        self.assertTrue(day['is_holiday'])
        self.assertEqual(day['holiday_name'], 'Independence Day')


class TrendTest(AnalyticsTestBase):

    def test_the_trend_ends_on_the_selected_date_and_runs_forward(self):
        for offset in range(5):
            day = self.DAY - dt.timedelta(days=offset)
            self.record(self.employee(), AttendanceStatus.PRESENT, day=day)

        trend = self.get(trend_days=5)['trend']

        self.assertEqual(len(trend), 5)
        self.assertEqual(trend[0]['date'], (self.DAY - dt.timedelta(days=4)).strftime('%Y-%m-%d'))
        self.assertEqual(trend[-1]['date'], self.DAY.strftime('%Y-%m-%d'))

    def test_days_beyond_the_window_are_excluded(self):
        self.record(self.employee(), AttendanceStatus.PRESENT, day=self.DAY)
        self.record(self.employee(), AttendanceStatus.PRESENT,
                    day=self.DAY - dt.timedelta(days=40))

        trend = self.get(trend_days=7)['trend']

        self.assertEqual(len(trend), 1)

    def test_a_day_with_no_records_is_absent_from_the_trend_not_reported_as_zero(self):
        """
        A date that was never synced has no attendance rate. Emitting 0% there draws
        a cliff on the chart that reads as everybody failing to show up.
        """
        self.record(self.employee(), AttendanceStatus.PRESENT, day=self.DAY)
        self.record(self.employee(), AttendanceStatus.PRESENT,
                    day=self.DAY - dt.timedelta(days=2))

        dates = [row['date'] for row in self.get(trend_days=5)['trend']]

        self.assertNotIn((self.DAY - dt.timedelta(days=1)).strftime('%Y-%m-%d'), dates)
        self.assertEqual(len(dates), 2)

    def test_trend_days_is_capped(self):
        """An uncapped URL parameter would aggregate the whole table."""
        self.record(self.employee(), AttendanceStatus.PRESENT, day=self.DAY)
        self.record(self.employee(), AttendanceStatus.PRESENT,
                    day=self.DAY - dt.timedelta(days=200))

        trend = self.get(trend_days=9999)['trend']

        self.assertEqual(len(trend), 1)


class ValidationTest(AnalyticsTestBase):

    def test_company_id_is_required(self):
        response = self.client.get(ANALYTICS, {'date': self.DAY.strftime('%Y-%m-%d')})
        self.assertEqual(response.status_code, 400)

    def test_date_is_required(self):
        response = self.client.get(ANALYTICS, {'company_id': self.company.id})
        self.assertEqual(response.status_code, 400)

    def test_a_malformed_date_is_rejected(self):
        response = self.client.get(ANALYTICS, {
            'company_id': self.company.id, 'date': '06-07-2026',
        })
        self.assertEqual(response.status_code, 400)

    def test_analytics_requires_permission(self):
        user = get_user_model().objects.create_user('nobody', 'n@example.com', 'pw')
        client = APIClient()
        client.force_authenticate(user=user)

        response = client.get(ANALYTICS, {
            'company_id': self.company.id, 'date': self.DAY.strftime('%Y-%m-%d'),
        })

        self.assertEqual(response.status_code, 403)
