"""
HR Analytics: the tab that leaked.

The endpoint this replaces scoped its employee queryset and then built the
attendance queryset beside it filtered by date alone:

    employee_queryset = EmployeeBasicInformation.objects.filter(
        employee_status='Active',
        employee_company__in=companies,
        employee_working_location__in=locations,
    )
    attendance_queryset = AttendanceRecord.objects.filter(
        date__gte=start_date, date__lte=end_date,
    )

Every count, percentage, ranking, trend and employee-detail row on that
permission-gated endpoint was therefore computed over the whole database, and
the percentages divided one population by another. `AttendanceLeakTest` is the
regression for it, and it is the most important test in this suite.

Also pinned here, in the order they were found:

- **A day with no attendance rows reported zero absences.** The absent count was
  only corrected `if total_records > 0`.
- **Employees with no working location vanished.** `location__in=[...]` never
  matches NULL, so they dropped out of every ranking with no total to notice.
- **"On leave" used containment, not overlap**, so anybody already away when the
  window opened was reported as being at work.
- **The rate was record-count over headcount**, which is not a rate of anything
  and routinely exceeded 100%.
"""
import datetime as dt

from attendance.models import AttendanceStatus
from dashboard.core.attendance_math import aggregate, build_windows
from dashboard.core.provider import PROVIDERS
from service_leave_management.models import (
    CompanyLeavePolicy,
    CompanyLeaveSignatoryLayer,
    LeaveRequest,
)

from .test_my_workspace import WEEK_END, WEEK_START, WorkspaceBase

WORKFORCE = '/api/dashboard/hr/workforce/summary/'
WORKFORCE_BREAKDOWN = '/api/dashboard/hr/workforce/breakdown/'
ATTENDANCE = '/api/dashboard/hr/attendance/summary/'
ATTENDANCE_SERIES = '/api/dashboard/hr/attendance/series/'
ATTENDANCE_BREAKDOWN = '/api/dashboard/hr/attendance/breakdown/'
LEAVE = '/api/dashboard/hr/leave/summary/'
DATA_QUALITY = '/api/dashboard/hr/data-quality/'
HIERARCHY = '/api/dashboard/hr/hierarchy/'

HR_VIEW = ('hr-dashboard', 'view')


class HRBase(WorkspaceBase):
    """
    Alice is HR at Alpha HQ. Beta, and Alpha's annex, are the places she must
    not be able to see through any aggregate on this tab.
    """

    def setUp(self):
        super().setUp()
        self.hr = self.alice
        self.grant(self.hr, HR_VIEW, ('analytics', 'view'))
        # Alice is an Alpha/HQ employee with a work schedule, so she is inside
        # her own scope and counts in every population below. Stated here rather
        # than silently absorbed into each expected number.
        self.baseline_headcount = 1

    def hr_api(self, url, **params):
        params.setdefault('date_from', WEEK_START.isoformat())
        params.setdefault('date_to', WEEK_END.isoformat())
        return self.api(self.hr).get(url, params)

    def worker(self, company, location, department=None, scheduled=True):
        employee = self.employee(company, location, department=department)
        if scheduled:
            self.schedule(employee)
        return employee

    def week_of(self, employee, status):
        for offset in range(5):
            self.attendance(employee, WEEK_START + dt.timedelta(days=offset), status)


class AttendanceLeakTest(HRBase):
    """A caller must never receive data from outside their own scope."""

    def test_another_companys_attendance_is_not_counted(self):
        mine = self.worker(self.alpha, self.alpha_hq)
        self.week_of(mine, AttendanceStatus.PRESENT)

        # A whole company's worth of absence that Alice cannot see. Under the
        # old endpoint every one of these rows landed in her totals.
        for _ in range(4):
            theirs = self.worker(self.beta, self.beta_hq)
            self.week_of(theirs, AttendanceStatus.ABSENT)

        totals = self.hr_api(ATTENDANCE).data['data']['totals']

        self.assertEqual(totals['employees'], self.baseline_headcount + 1)
        self.assertEqual(totals['present'], 5)
        # The whole point: twenty absent days exist in the database and none of
        # them are here.
        self.assertEqual(totals['absent'], 0)

    def test_another_location_in_my_own_company_is_not_counted(self):
        """
        The subtler half. Same company, so a company-only filter would let it
        through -- which is why `by_employee` applies location as well and has
        no argument to switch that off.
        """
        mine = self.worker(self.alpha, self.alpha_hq)
        self.week_of(mine, AttendanceStatus.PRESENT)
        annex = self.worker(self.alpha, self.alpha_annex)
        self.week_of(annex, AttendanceStatus.ABSENT)

        totals = self.hr_api(ATTENDANCE).data['data']['totals']

        self.assertEqual(totals['employees'], self.baseline_headcount + 1)
        self.assertEqual(totals['absent'], 0)

    def test_the_breakdown_does_not_rank_groups_i_cannot_see(self):
        self.worker(self.alpha, self.alpha_hq)
        self.worker(self.beta, self.beta_hq)

        rows = self.hr_api(ATTENDANCE_BREAKDOWN, by='location').data['data']['rows']

        self.assertEqual({row['key'] for row in rows}, {'Alpha HQ'})

    def test_the_trend_does_not_include_other_scopes(self):
        mine = self.worker(self.alpha, self.alpha_hq)
        self.week_of(mine, AttendanceStatus.PRESENT)
        theirs = self.worker(self.beta, self.beta_hq)
        self.week_of(theirs, AttendanceStatus.ABSENT)

        body = self.hr_api(
            ATTENDANCE_SERIES, granularity='day',
            date_from=WEEK_START.isoformat(), date_to=WEEK_END.isoformat(),
        ).data['data']

        self.assertEqual(body['employees'], self.baseline_headcount + 1)
        self.assertEqual(sum(point['absent'] for point in body['points']), 0)

    def test_headcount_stops_at_the_grant(self):
        self.worker(self.alpha, self.alpha_hq)
        self.worker(self.beta, self.beta_hq)
        self.worker(self.alpha, self.alpha_annex)

        headcount = self.hr_api(WORKFORCE).data['data']['headcount']

        # Alice plus the one worker at her location. The Beta worker and the
        # Alpha-annex worker are both outside her grant.
        self.assertEqual(headcount['employed'], self.baseline_headcount + 1)

    def test_widening_the_grant_widens_the_numbers(self):
        """
        The complement, so the tests above cannot pass by returning nothing.
        """
        self.worker(self.alpha, self.alpha_hq)
        self.worker(self.beta, self.beta_hq)

        before = self.hr_api(WORKFORCE).data['data']['headcount']['employed']
        self.extend_scope(self.hr, companies=[self.beta], locations=[self.beta_hq])
        after = self.hr_api(WORKFORCE).data['data']['headcount']['employed']

        self.assertEqual(before, self.baseline_headcount + 1)
        self.assertEqual(after, self.baseline_headcount + 2)


class AggregateRateTest(HRBase):

    def test_the_rate_is_pooled_not_averaged(self):
        """
        `sum(numerators) / sum(denominators)`, not the mean of per-employee
        rates. They differ whenever people owe different numbers of days, and
        the mean lets one person with a short week swing the company figure as
        hard as somebody with a full one.
        """
        full = self.worker(self.alpha, self.alpha_hq)
        self.week_of(full, AttendanceStatus.PRESENT)

        # Owes three days, not five: their schedule ends on the Wednesday. A
        # company holiday would not do here -- it would apply to both people and
        # leave their denominators equal, which is the thing being contrasted.
        part = self.employee(self.alpha, self.alpha_hq)
        self.schedule(part, end=dt.date(2026, 7, 8))

        windows = build_windows([full, part], WEEK_START, WEEK_END)
        totals = aggregate(windows.values())

        self.assertEqual(windows[full.pk].working_days, 5)
        self.assertEqual(windows[part.pk].working_days, 3)

        pooled = totals['credited_days'] / totals['working_days'] * 100
        self.assertAlmostEqual(totals['rate'], pooled, places=6)
        self.assertAlmostEqual(totals['rate'], 5 / 8 * 100, places=6)

        # The mean of 100% and 0% is 50%, which is not the company's attendance.
        mean_of_rates = sum(w.rate or 0 for w in windows.values()) / 2
        self.assertAlmostEqual(mean_of_rates, 50.0, places=6)
        self.assertNotAlmostEqual(totals['rate'], mean_of_rates, places=6)

    def test_a_period_owing_nothing_has_no_rate(self):
        from business_company.models import Holiday
        self.holiday('Shutdown', date=WEEK_START)
        Holiday.objects.filter(name='Shutdown').update(end_date=WEEK_END)

        totals = self.hr_api(ATTENDANCE).data['data']['totals']

        self.assertEqual(totals['working_days'], 0)
        self.assertIsNone(totals['rate'])
        self.assertEqual(totals['rate_display'], 'N/A')

    def test_a_rate_built_on_almost_no_data_is_labelled_as_such(self):
        """
        The real deployment showed 9.9% over 13% coverage, which reads as a
        catastrophic attendance problem and is actually a reporting gap. The
        rate stays correct; `coverage` is what stops it being misread.
        """
        worker = self.worker(self.alpha, self.alpha_hq)
        self.attendance(worker, WEEK_START, AttendanceStatus.PRESENT)

        body = self.hr_api(ATTENDANCE).data['data']
        quality = body['data_quality']

        self.assertIsNotNone(quality['coverage'])
        self.assertLess(quality['coverage'], 80)
        self.assertTrue(quality['coverage_is_low'])
        # The rate itself is untouched -- it is the presentation that changes.
        self.assertIsNotNone(body['totals']['rate'])

    def test_a_fully_recorded_period_is_not_flagged(self):
        worker = self.worker(self.alpha, self.alpha_hq)
        self.week_of(worker, AttendanceStatus.PRESENT)
        self.week_of(self.alice_employee, AttendanceStatus.PRESENT)

        quality = self.hr_api(ATTENDANCE).data['data']['data_quality']

        self.assertEqual(quality['coverage'], 100.0)
        self.assertFalse(quality['coverage_is_low'])

    def test_a_day_nobody_recorded_is_visible_rather_than_silently_clean(self):
        """
        The old endpoint corrected its absent count only `if total_records > 0`,
        so a day the sync never ran reported zero absences instead of everybody
        missing. This is that day, and it is reported as unrecorded -- which is
        what it is -- rather than guessed at as absence.
        """
        self.worker(self.alpha, self.alpha_hq)

        body = self.hr_api(ATTENDANCE).data['data']

        self.assertEqual(body['totals']['absent'], 0)
        self.assertGreater(body['totals']['unrecorded_days'], 0)
        self.assertEqual(
            body['data_quality']['unrecorded_days'], body['totals']['unrecorded_days'],
        )


class NullLocationTest(HRBase):

    def test_an_employee_with_no_location_is_still_counted(self):
        """
        `location__in=[...]` never matches NULL. Employees with no working
        location dropped out of every ranking on the old dashboard, and because
        the totals were computed the same way nothing looked wrong.
        """
        self.worker(self.alpha, None)

        headcount = self.hr_api(WORKFORCE).data['data']['headcount']

        self.assertEqual(headcount['employed'], self.baseline_headcount + 1)

    def test_they_are_grouped_as_unassigned_not_dropped(self):
        self.worker(self.alpha, None)

        rows = self.hr_api(WORKFORCE_BREAKDOWN, by='location').data['data']

        self.assertIn('Unassigned', {row['key'] for row in rows['rows']})
        self.assertEqual(rows['total'], self.baseline_headcount + 1)

    def test_selecting_one_location_excludes_them(self):
        """
        The other half of the rule: a NULL location means "company-wide", which
        is included while browsing the grant and excluded once the caller has
        explicitly picked a location -- otherwise selecting a location would
        still show people who are not at it.
        """
        self.worker(self.alpha, None)

        rows = self.hr_api(
            WORKFORCE_BREAKDOWN, by='location', location=self.alpha_hq.id,
        ).data['data']

        self.assertNotIn('Unassigned', {row['key'] for row in rows['rows']})


class LeaveOverlapTest(HRBase):

    def leave(self, employee, start, end, status='Approved', company=None, location=None):
        """
        A leave request, created the way the application creates one.

        `LeaveRequest.save()` calls `_create_approval_records()`, which looks up
        a `CompanyLeaveSignatoryLayer` for the employee's working location and
        raises when none exists -- the `signatory_location__isnull=True` fallback
        is commented out in the model. So a leave fixture must set the layer up
        first; there is no way to write one that skips it.
        """
        company = company or self.alpha
        location = location if location is not None else employee.employee_working_location
        # Generous on purpose: `LeaveRequest.clean()` refuses a request longer
        # than the available balance, and these fixtures deliberately span weeks
        # to exercise the overlap rule.
        policy = CompanyLeavePolicy.objects.create(
            company=company, leave_type=f'Annual-{employee.pk}', leave_days_per_year=365,
        )
        signatory = CompanyLeaveSignatoryLayer.objects.create(
            company_leave_policy=policy, signatory_layer=1, signatory_location=location,
        )
        signatory.signatories.set([self.alice_employee])

        request = LeaveRequest.objects.create(
            employee=employee, leave_policy=policy,
            leave_start_date=start, leave_end_date=end,
            leave_days=(end - start).days + 1, leave_reason='x', status='Pending',
        )
        if status != 'Pending':
            # Set after creation: `save()` runs the approval workflow, and an
            # already-Approved row would still trip it.
            LeaveRequest.objects.filter(pk=request.pk).update(status=status)
            request.refresh_from_db()
        return request

    def test_leave_that_started_before_today_still_counts(self):
        """
        The containment bug. Somebody two weeks into a month of leave was
        reported as being at work, because their leave did not start inside the
        window being viewed.
        """
        away = self.worker(self.alpha, self.alpha_hq)
        self.leave(away, WEEK_START - dt.timedelta(days=20), WEEK_END + dt.timedelta(days=20))

        body = self.hr_api(LEAVE, as_of=WEEK_START.isoformat()).data['data']

        self.assertEqual(body['on_leave_today'], 1)
        self.assertEqual(body['people'][0]['employee_id'], away.employee_id)

    def test_leave_entirely_in_the_past_does_not_count(self):
        away = self.worker(self.alpha, self.alpha_hq)
        self.leave(away, WEEK_START - dt.timedelta(days=30), WEEK_START - dt.timedelta(days=20))

        body = self.hr_api(LEAVE, as_of=WEEK_START.isoformat()).data['data']

        self.assertEqual(body['on_leave_today'], 0)

    def test_another_scopes_leave_is_not_listed(self):
        away = self.worker(self.beta, self.beta_hq)
        self.leave(away, WEEK_START, WEEK_END, company=self.beta)

        body = self.hr_api(LEAVE, as_of=WEEK_START.isoformat()).data['data']

        self.assertEqual(body['on_leave_today'], 0)


class DataQualityTest(HRBase):

    def test_an_employee_with_no_schedule_is_reported(self):
        self.worker(self.alpha, self.alpha_hq, scheduled=False)

        issues = {
            issue['key']: issue
            for issue in self.hr_api(DATA_QUALITY).data['data']['issues']
        }

        self.assertIn('no_work_schedule', issues)
        self.assertGreaterEqual(issues['no_work_schedule']['count'], 1)
        self.assertTrue(issues['no_work_schedule']['action'].startswith('/'))

    def test_it_only_counts_people_i_can_see(self):
        for _ in range(3):
            self.worker(self.beta, self.beta_hq, scheduled=False)

        body = self.hr_api(DATA_QUALITY).data['data']
        issues = {issue['key']: issue['count'] for issue in body['issues']}

        # Only Alice, who has a schedule from the base fixture. The three
        # schedule-less Beta employees are outside her grant.
        self.assertEqual(body['population'], self.baseline_headcount)
        self.assertEqual(issues.get('no_work_schedule', 0), 0)

    def test_integrity_is_reported_from_the_hierarchy_modules_own_detector(self):
        body = self.hr_api(DATA_QUALITY).data['data']['integrity']

        self.assertTrue(body['checked'])
        self.assertIn('cycles', body)
        # Named for what it is. Everyone in this fixture lacks a reporting line,
        # and the count says so rather than reporting a clean hierarchy.
        self.assertEqual(body['without_reporting_line'], body.get('without_reporting_line'))
        self.assertGreaterEqual(body['without_reporting_line'], 1)


class HierarchyBoardTest(HRBase):

    def test_the_board_is_drawn_for_a_company_in_scope(self):
        body = self.hr_api(HIERARCHY).data['data']

        self.assertEqual(body['scope']['company'], self.alpha.id)
        self.assertEqual(body['scope']['kind'], 'company')
        self.assertIn('nodes', body)
        self.assertIn('edges', body)

    def test_asking_for_a_company_outside_the_grant_is_refused(self):
        response = self.hr_api(HIERARCHY, company=self.beta.id)

        # 403, not 404: a 404 distinguishes "no such company" from "not yours",
        # which enumerates the company table across a range of ids.
        self.assertEqual(response.status_code, 403)

    def test_a_department_narrows_the_board(self):
        body = self.hr_api(HIERARCHY, department=self.alpha_dept.id).data['data']

        self.assertEqual(body['scope']['kind'], 'department')
        self.assertEqual(body['scope']['department'], self.alpha_dept.id)


class EndpointGateTest(HRBase):

    URLS = (WORKFORCE, WORKFORCE_BREAKDOWN, ATTENDANCE, ATTENDANCE_SERIES,
            ATTENDANCE_BREAKDOWN, LEAVE, DATA_QUALITY, HIERARCHY)

    def test_every_endpoint_needs_the_hr_permission(self):
        outsider = self.user('outsider', self.employee(self.alpha, self.alpha_hq))
        self.grant(outsider, ('analytics', 'view'))

        for url in self.URLS:
            with self.subTest(url=url):
                self.assertEqual(self.api(outsider).get(url).status_code, 403)

    def test_an_unknown_breakdown_dimension_is_rejected(self):
        response = self.hr_api(WORKFORCE_BREAKDOWN, by='astrology')

        self.assertEqual(response.status_code, 400)

    def test_the_manifest_offers_the_hr_tab_only_with_the_permission(self):
        outsider = self.user('nohr', self.employee(self.alpha, self.alpha_hq))
        self.grant(outsider, ('analytics', 'view'))

        theirs = {tab['key'] for tab in
                  self.api(outsider).get('/api/dashboard/manifest/').data['tabs']}
        mine = {tab['key'] for tab in
                self.api(self.hr).get('/api/dashboard/manifest/').data['tabs']}

        self.assertNotIn('hr', theirs)
        self.assertIn('hr', mine)

    def test_every_hr_widget_declares_a_provider(self):
        tab = next(
            tab for tab in self.api(self.hr).get('/api/dashboard/manifest/').data['tabs']
            if tab['key'] == 'hr'
        )

        self.assertEqual(len(tab['widgets']), 8)
        for widget in tab['widgets']:
            self.assertTrue(widget['endpoint'], f"{widget['key']} has no endpoint")
            self.assertIn(widget['provider'], PROVIDERS)


class QueryBudgetTest(HRBase):

    def test_the_summary_does_not_scale_with_headcount(self):
        """
        `build_windows` is three queries plus one holiday calendar per company,
        whatever the population. The endpoint this replaces asked whether each
        date was a holiday inside a per-employee, per-day loop.
        """
        from django.db import connection
        from django.test.utils import CaptureQueriesContext

        def cost():
            with CaptureQueriesContext(connection) as captured:
                response = self.hr_api(ATTENDANCE, refresh='true')
            self.assertEqual(response.status_code, 200)
            return len(captured)

        for _ in range(3):
            self.week_of(self.worker(self.alpha, self.alpha_hq), AttendanceStatus.PRESENT)
        cost()  # warm the permission cache
        small = cost()

        for _ in range(12):
            self.week_of(self.worker(self.alpha, self.alpha_hq), AttendanceStatus.PRESENT)
        large = cost()

        self.assertEqual(
            large, small,
            f'{large} queries for 16 employees against {small} for 4: the '
            f'population is being walked one employee at a time.',
        )
