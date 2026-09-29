"""
`ai_access`: the AI assistant's door into `dashboard.core`'s providers.

Three things worth being paranoid about, in the order they matter:

1. **Only declared datasets are reachable.** A provider with `ai_summary`
   unset (every provider except `AttendanceSummaryProvider`, for now) must be
   refused by name, never merely "not returned" -- returning 400 for an
   internal provider key is what stops someone from finding out one exists by
   trying names.
2. **The scope is the caller's, not the assistant's.** Same test shape as
   `AttendanceLeakTest` in `test_hr_analytics.py`, reused here rather than
   re-derived, because this endpoint calls the exact same provider and would
   share the exact same bug if it existed.
3. **A caller without the provider's permission gets nothing, not a 403 that
   confirms the dataset exists.**
"""
import datetime as dt
from decimal import Decimal
from urllib.parse import urlencode

from ..dashboard_test_cases.test_hr_analytics import LEAVE, HRBase, LeaveOverlapTest
from ..dashboard_test_cases.test_my_workspace import WEEK_END, WEEK_START
from ..dashboard_test_cases.test_payroll import ERPVoucherReference, PayrollTestBase
from ..dashboard_test_cases.test_payroll_comparison import MAY

DATASETS = '/api/ai-access/datasets/'
QUERY = '/api/ai-access/query/'


class AIAccessBase(HRBase):
    def ai_query(self, **params):
        params.setdefault('date_from', WEEK_START.isoformat())
        params.setdefault('date_to', WEEK_END.isoformat())
        return self.api(self.hr).get(f'{QUERY}?{urlencode(params)}')


class DatasetListingTests(AIAccessBase):
    def test_the_declared_dataset_is_listed_with_its_metrics(self):
        response = self.api(self.hr).get(DATASETS)

        keys = [row['dataset'] for row in response.data['datasets']]
        self.assertIn('hr.attendance_summary', keys)

        entry = next(r for r in response.data['datasets'] if r['dataset'] == 'hr.attendance_summary')
        metric_names = {m['name'] for m in entry['metrics']}
        self.assertIn('rate', metric_names)
        self.assertIn('coverage', metric_names)

    def test_a_provider_that_never_opted_in_is_not_listed(self):
        """Every other registered provider, unless one of them opts in later."""
        from dashboard.core.provider import PROVIDERS

        response = self.api(self.hr).get(DATASETS)
        listed = {row['dataset'] for row in response.data['datasets']}

        undeclared = {key for key, cls in PROVIDERS.items() if cls.ai_summary is None}
        self.assertTrue(undeclared, 'test fixture assumption: some provider must not opt in')
        self.assertFalse(listed & undeclared)

    def test_someone_without_the_permission_sees_no_datasets(self):
        stranger = self.user('stranger', self.employee(self.alpha, self.alpha_hq))
        response = self.api(stranger).get(DATASETS)
        self.assertEqual(response.data['datasets'], [])


class QueryScopeTests(AIAccessBase):
    """The leak this endpoint must not reintroduce -- same shape as
    `AttendanceLeakTest`, run through `ai_access` instead of `dashboard`."""

    def test_another_companys_attendance_is_not_counted(self):
        mine = self.worker(self.alpha, self.alpha_hq)
        self.week_of(mine, 'present')
        for _ in range(4):
            theirs = self.worker(self.beta, self.beta_hq)
            self.week_of(theirs, 'absent')

        totals = self.ai_query(dataset='hr.attendance_summary').data['data']['totals']

        self.assertEqual(totals['employees'], self.baseline_headcount + 1)
        self.assertEqual(totals['present'], 5)
        self.assertEqual(totals['absent'], 0)

    def test_a_dataset_key_that_is_not_declared_is_refused_not_ignored(self):
        # Derived from the registry rather than a hardcoded key, so this stays
        # correct as more providers opt in -- it was `hr.workforce_summary`
        # until that one did.
        from dashboard.core.provider import PROVIDERS

        undeclared = next(
            key for key, cls in PROVIDERS.items() if cls.ai_summary is None
        )
        response = self.ai_query(dataset=undeclared)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.data['code'], 'BadParameter')

    def test_an_unknown_dataset_name_is_the_same_400_not_a_500(self):
        response = self.ai_query(dataset='not-a-real-dataset')
        self.assertEqual(response.status_code, 400)

    def test_a_missing_dataset_is_400(self):
        response = self.api(self.hr).get(
            f'{QUERY}?{urlencode({"date_from": WEEK_START.isoformat(), "date_to": WEEK_END.isoformat()})}'
        )
        self.assertEqual(response.status_code, 400)

    def test_someone_without_the_permission_is_refused(self):
        stranger_employee = self.employee(self.alpha, self.alpha_hq)
        stranger = self.user('stranger', stranger_employee)
        response = self.api(stranger).get(
            f'{QUERY}?{urlencode({"dataset": "hr.attendance_summary", "date_from": WEEK_START.isoformat(), "date_to": WEEK_END.isoformat()})}'
        )
        self.assertEqual(response.status_code, 403)


class QueryLimitTests(AIAccessBase):
    def test_limit_truncates_the_declared_list_field(self):
        for _ in range(3):
            worker = self.worker(self.alpha, self.alpha_hq)
            self.week_of(worker, 'absent')

        full = self.ai_query(dataset='hr.attendance_summary').data['data']['watchlist']
        self.assertGreaterEqual(len(full), 2)

        limited = self.ai_query(dataset='hr.attendance_summary', limit=1)
        self.assertEqual(len(limited.data['data']['watchlist']), 1)
        self.assertTrue(limited.data['meta']['truncated'])

    def test_no_limit_leaves_the_list_untouched(self):
        response = self.ai_query(dataset='hr.attendance_summary')
        self.assertNotIn('truncated', response.data.get('meta', {}))


class MyAttendanceDatasetTests(AIAccessBase):
    """`me.attendance` -- the caller's own attendance, self-scoped.

    Added after a real conversation asked the assistant "tell me about my
    attendance" and got `hr.attendance_summary`'s whole-population figure
    back instead: there was no self-scoped attendance dataset for it to
    reach for. This is that dataset. The one thing worth being paranoid
    about here is the mirror image of `QueryScopeTests`' leak: not "does a
    caller see another company's data" but "does the caller's OWN query ever
    pick up anyone else's attendance, even someone at the same location".
    """

    def test_the_dataset_is_listed_with_its_metrics(self):
        response = self.api(self.hr).get(DATASETS)

        keys = [row['dataset'] for row in response.data['datasets']]
        self.assertIn('me.attendance', keys)

        entry = next(r for r in response.data['datasets'] if r['dataset'] == 'me.attendance')
        metric_names = {m['name'] for m in entry['metrics']}
        self.assertIn('rate', metric_names)
        self.assertIn('present', metric_names)

    def test_the_caller_gets_their_own_totals_not_the_populations(self):
        self.week_of(self.alice_employee, 'present')
        # A colleague at Alice's own location, absent all week -- if this
        # dataset ever aggregated the way `hr.attendance_summary` does, these
        # absences would leak into Alice's own "my attendance" answer.
        colleague = self.worker(self.alpha, self.alpha_hq)
        self.week_of(colleague, 'absent')

        totals = self.ai_query(dataset='me.attendance').data['data']['totals']

        self.assertEqual(totals['present'], 5)
        self.assertEqual(totals['absent'], 0)

    def test_someone_without_the_permission_is_refused(self):
        stranger_employee = self.employee(self.alpha, self.alpha_hq)
        stranger = self.user('stranger', stranger_employee)
        response = self.api(stranger).get(
            f'{QUERY}?{urlencode({"dataset": "me.attendance", "date_from": WEEK_START.isoformat(), "date_to": WEEK_END.isoformat()})}'
        )
        self.assertEqual(response.status_code, 403)


class SeriesAndBreakdownTests(AIAccessBase):
    """The two providers that opted in alongside the summary.

    Not a repeat of `AttendanceLeakTest` -- that scope check is one code path
    (`ScopeFilter.employees()`) shared by all three providers and already
    pinned against `hr.attendance_summary`. What is specific to these two:
    the series is listed and queryable, and the breakdown's `?by=` dimension
    -- read by the provider directly off `context.request`, never touched by
    `ai_access` -- actually reaches it through this endpoint.
    """

    def test_the_series_is_listed_and_queryable(self):
        listing = self.api(self.hr).get(DATASETS)
        keys = [row['dataset'] for row in listing.data['datasets']]
        self.assertIn('hr.attendance_series', keys)

        self.worker(self.alpha, self.alpha_hq)
        response = self.ai_query(dataset='hr.attendance_series')
        self.assertEqual(response.status_code, 200)
        self.assertIn('points', response.data['data'])

    def test_the_breakdown_is_listed_with_its_by_param(self):
        listing = self.api(self.hr).get(DATASETS)
        entry = next(
            r for r in listing.data['datasets'] if r['dataset'] == 'hr.attendance_breakdown'
        )
        param_names = {p['name'] for p in entry['params']}
        self.assertIn('by', param_names)

    def test_by_location_reaches_the_provider_through_ai_access(self):
        # Alice's own grant is Alpha HQ only (`WorkspaceTestBase.setUp`) --
        # widened here the same way `AttendanceLeakTest.
        # test_widening_the_grant_widens_the_numbers` does, so this is a test
        # of `by=location` reaching the provider, not of the scoping rule
        # that other suite already owns.
        self.extend_scope(self.hr, locations=[self.alpha_annex])
        self.worker(self.alpha, self.alpha_hq)
        self.worker(self.alpha, self.alpha_annex)

        response = self.ai_query(dataset='hr.attendance_breakdown', by='location')
        self.assertEqual(response.data['data']['by'], 'location')
        keys = {row['key'] for row in response.data['data']['rows']}
        self.assertIn('Alpha HQ', keys)
        self.assertIn('Alpha Annex', keys)

    def test_by_still_defaults_to_department_when_not_given(self):
        response = self.ai_query(dataset='hr.attendance_breakdown')
        self.assertEqual(response.data['data']['by'], 'department')

    def test_breakdown_limit_truncates_rows(self):
        self.extend_scope(self.hr, locations=[self.alpha_annex])
        self.worker(self.alpha, self.alpha_hq)
        self.worker(self.alpha, self.alpha_annex)

        limited = self.ai_query(dataset='hr.attendance_breakdown', by='location', limit=1)
        self.assertEqual(len(limited.data['data']['rows']), 1)
        self.assertTrue(limited.data['meta']['truncated'])


class WorkforceDatasetsTests(AIAccessBase):
    """The three workforce providers, opted in alongside attendance.

    Scope correctness (company/location leaks) is `ScopeFilter.employees()`'s
    own contract, already exhaustively pinned in `test_hr_analytics.py`
    against these exact providers -- what is specific to `ai_access` is that
    each is listed, queryable, and its extra `by=` choices (seven for
    workforce, not two) actually reach the provider.
    """

    def test_all_three_are_listed(self):
        listing = self.api(self.hr).get(DATASETS)
        keys = {row['dataset'] for row in listing.data['datasets']}
        self.assertIn('hr.workforce_summary', keys)
        self.assertIn('hr.workforce_breakdown', keys)
        self.assertIn('hr.headcount_series', keys)

    def test_workforce_breakdown_lists_all_seven_by_choices(self):
        listing = self.api(self.hr).get(DATASETS)
        entry = next(
            r for r in listing.data['datasets'] if r['dataset'] == 'hr.workforce_breakdown'
        )
        by_param = next(p for p in entry['params'] if p['name'] == 'by')
        self.assertEqual(
            set(by_param['choices']),
            {'department', 'location', 'designation', 'status',
             'gender', 'age_band', 'tenure_band'},
        )

    def test_workforce_summary_is_queryable(self):
        self.worker(self.alpha, self.alpha_hq)
        response = self.ai_query(dataset='hr.workforce_summary')
        self.assertEqual(response.status_code, 200)
        self.assertIn('headcount', response.data['data'])
        self.assertIn('movement', response.data['data'])
        self.assertGreaterEqual(
            response.data['data']['headcount']['employed'], self.baseline_headcount,
        )

    def test_workforce_breakdown_by_a_derived_dimension_reaches_the_provider(self):
        """`gender` is computed in Python from a second table
        (`WorkforceBreakdownProvider._derived_counts`), not a database
        column like `department` -- the harder of the two code paths that
        dimension takes, so it is the one worth proving reaches the provider
        through this endpoint rather than the column path alone."""
        response = self.ai_query(dataset='hr.workforce_breakdown', by='gender')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['data']['by'], 'gender')

    def test_headcount_series_is_queryable(self):
        self.worker(self.alpha, self.alpha_hq)
        response = self.ai_query(dataset='hr.headcount_series')
        self.assertEqual(response.status_code, 200)
        self.assertIn('points', response.data['data'])

    def test_someone_without_the_permission_sees_none_of_the_three(self):
        stranger = self.user('stranger', self.employee(self.alpha, self.alpha_hq))
        response = self.api(stranger).get(DATASETS)
        keys = {row['dataset'] for row in response.data['datasets']}
        self.assertFalse(keys & {
            'hr.workforce_summary', 'hr.workforce_breakdown', 'hr.headcount_series',
        })


class LeaveDatasetTests(AIAccessBase):
    """`hr.leave_summary` is the first dataset whose payload needs redacting,
    not just scoping -- `pending_people` carries `can_act`/`approval_id`/
    `actions` for the Approval Center's own write flow, and a read-only AI
    tool must never see them. `LeaveSummaryProvider.ai_strip` is the fix;
    these tests prove it actually runs through this endpoint, and that the
    dashboard's own endpoint -- which never calls `ai_strip` -- is untouched.
    """

    # Reproduces `LeaveOverlapTest.leave()` rather than inheriting it: that
    # class already owns a full suite of `test_*` methods, and subclassing it
    # here would rerun every one of them under this class too.
    def leave(self, employee, start, end, status='Approved', company=None, location=None):
        return LeaveOverlapTest.leave(
            self, employee, start, end, status=status, company=company, location=location,
        )

    def test_the_dataset_is_listed(self):
        listing = self.api(self.hr).get(DATASETS)
        keys = [row['dataset'] for row in listing.data['datasets']]
        self.assertIn('hr.leave_summary', keys)

        entry = next(r for r in listing.data['datasets'] if r['dataset'] == 'hr.leave_summary')
        metric_names = {m['name'] for m in entry['metrics']}
        self.assertIn('on_leave_today', metric_names)
        self.assertIn('pending_requests', metric_names)
        self.assertIn('absent_today_count', metric_names)

    def test_ai_strip_removes_write_affordances_from_pending_people(self):
        applicant = self.worker(self.alpha, self.alpha_hq)
        self.leave(
            applicant, WEEK_START + dt.timedelta(days=1), WEEK_START + dt.timedelta(days=3),
            status='Pending',
        )

        response = self.ai_query(dataset='hr.leave_summary', as_of=WEEK_START.isoformat())
        self.assertEqual(response.status_code, 200)

        pending = response.data['data']['pending_people']
        self.assertEqual(len(pending), 1)
        row = pending[0]
        self.assertNotIn('can_act', row)
        self.assertNotIn('approval_id', row)
        self.assertNotIn('actions', row)
        # The rest of the row -- the actual staffing fact -- must survive.
        self.assertEqual(row['employee_id'], applicant.employee_id)

    def test_the_ordinary_dashboard_endpoint_still_returns_the_stripped_fields(self):
        """`ai_strip` is called only from `ai_access`'s `query()` -- the
        dashboard's own `/api/dashboard/hr/leave/summary/` must keep serving
        `can_act`/`actions` to the Approval Center's own client unaffected."""
        applicant = self.worker(self.alpha, self.alpha_hq)
        self.leave(
            applicant, WEEK_START + dt.timedelta(days=1), WEEK_START + dt.timedelta(days=3),
            status='Pending',
        )

        body = self.hr_api(LEAVE, as_of=WEEK_START.isoformat()).data['data']

        pending = body['pending_people']
        self.assertEqual(len(pending), 1)
        self.assertIn('can_act', pending[0])
        self.assertIn('actions', pending[0])


class PayrollDatasetTests(AIAccessBase):
    """`payroll.summary` -- the first payroll provider to opt in, and the
    first AI dataset that resolves a single company itself
    (`PayrollProvider.resolve_company`) rather than always summing the
    caller's whole grant. A caller holding more than one company gets a
    `needs_company` notice instead of a cross-company total, the same as
    the dashboard tab does -- proven here through `ai_access`, not just
    guarded against.

    Fixture helpers delegate to `PayrollTestBase` (`test_payroll.py`) rather
    than duplicating them, for the same reason `LeaveDatasetTests.leave`
    delegates to `LeaveOverlapTest`: `PayrollTestBase` already owns its own
    `test_*` methods and subclassing it directly would rerun them here too.
    """

    def setUp(self):
        super().setUp()
        self.grant(self.hr, ('payroll-reports', 'view'))

    def period(self, company, start, end, payment, name=None, status='OPEN'):
        return PayrollTestBase.period(self, company, start, end, payment, name=name, status=status)

    def payroll_run(self, period, status='PAID', locations=()):
        return PayrollTestBase.payroll_run(self, period, status=status, locations=locations)

    def record(self, run, employee, base=50000, deductions=None, is_paid=True):
        return PayrollTestBase.record(
            self, run, employee, base=base, deductions=deductions, is_paid=is_paid,
        )

    def test_the_dataset_is_listed(self):
        listing = self.api(self.hr).get(DATASETS)
        keys = [row['dataset'] for row in listing.data['datasets']]
        self.assertIn('payroll.summary', keys)

        entry = next(r for r in listing.data['datasets'] if r['dataset'] == 'payroll.summary')
        metric_names = {m['name'] for m in entry['metrics']}
        self.assertIn('net', metric_names)
        self.assertIn('employees', metric_names)

    def test_payroll_summary_is_queryable(self):
        june = self.period(
            self.alpha, dt.date(2026, 6, 1), dt.date(2026, 6, 30), dt.date(2026, 7, 3),
            name='June 2026',
        )
        run = self.payroll_run(june)
        worker = self.worker(self.alpha, self.alpha_hq)
        self.record(run, worker, base=50000)

        response = self.ai_query(dataset='payroll.summary')
        self.assertEqual(response.status_code, 200)

        data = response.data['data']
        self.assertTrue(data['periods_exist'])
        self.assertEqual(data['totals']['employees'], 1)
        self.assertNotIn('needs_company', data)

    def test_a_caller_with_more_than_one_company_gets_needs_company_not_a_total(self):
        self.extend_scope(self.hr, companies=[self.beta])

        response = self.ai_query(dataset='payroll.summary')
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['data']['needs_company'])
        self.assertEqual(response.data['data']['company_count'], 2)

    def test_someone_without_the_payroll_grant_does_not_see_it(self):
        stranger = self.user('stranger', self.employee(self.alpha, self.alpha_hq))
        response = self.api(stranger).get(DATASETS)
        keys = {row['dataset'] for row in response.data['datasets']}
        self.assertNotIn('payroll.summary', keys)


class PayrollPeriodsDatasetTests(AIAccessBase):
    """`payroll.periods` -- a trend, not a snapshot: the last 12 pay periods,
    oldest first, one row per period. Same `needs_company` behaviour as
    `payroll.summary` (`PayrollProvider.resolve_company`), reusing the same
    fixture helpers for the same reason `PayrollDatasetTests` does."""

    def setUp(self):
        super().setUp()
        self.grant(self.hr, ('payroll-reports', 'view'))

    def period(self, company, start, end, payment, name=None, status='OPEN'):
        return PayrollTestBase.period(self, company, start, end, payment, name=name, status=status)

    def payroll_run(self, period, status='PAID', locations=()):
        return PayrollTestBase.payroll_run(self, period, status=status, locations=locations)

    def record(self, run, employee, base=50000, deductions=None, is_paid=True):
        return PayrollTestBase.record(
            self, run, employee, base=base, deductions=deductions, is_paid=is_paid,
        )

    def test_the_dataset_is_listed(self):
        listing = self.api(self.hr).get(DATASETS)
        keys = [row['dataset'] for row in listing.data['datasets']]
        self.assertIn('payroll.periods', keys)

        entry = next(r for r in listing.data['datasets'] if r['dataset'] == 'payroll.periods')
        metric_names = {m['name'] for m in entry['metrics']}
        self.assertIn('net', metric_names)
        self.assertIn('disbursement_rate', metric_names)

    def test_payroll_periods_is_queryable(self):
        june = self.period(
            self.alpha, dt.date(2026, 6, 1), dt.date(2026, 6, 30), dt.date(2026, 7, 3),
            name='June 2026',
        )
        run = self.payroll_run(june)
        worker = self.worker(self.alpha, self.alpha_hq)
        self.record(run, worker, base=50000)

        response = self.ai_query(dataset='payroll.periods')
        self.assertEqual(response.status_code, 200)

        data = response.data['data']
        self.assertTrue(data['periods_exist'])
        self.assertEqual(len(data['periods']), 1)
        self.assertEqual(data['periods'][0]['employees'], 1)
        self.assertNotIn('needs_company', data)

    def test_a_caller_with_more_than_one_company_gets_needs_company_not_a_total(self):
        self.extend_scope(self.hr, companies=[self.beta])

        response = self.ai_query(dataset='payroll.periods')
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['data']['needs_company'])
        self.assertEqual(response.data['data']['company_count'], 2)

    def test_someone_without_the_payroll_grant_does_not_see_it(self):
        stranger = self.user('stranger', self.employee(self.alpha, self.alpha_hq))
        response = self.api(stranger).get(DATASETS)
        keys = {row['dataset'] for row in response.data['datasets']}
        self.assertNotIn('payroll.periods', keys)


class PayrollDeductionsDatasetTests(AIAccessBase):
    """`payroll.deductions` -- what came off pay, family by family, in the
    order payroll applies them. Same `needs_company` behaviour as
    `payroll.summary`/`payroll.periods` (`PayrollProvider.resolve_company`),
    reusing the same fixture helpers for the same reason those classes do."""

    def setUp(self):
        super().setUp()
        self.grant(self.hr, ('payroll-reports', 'view'))

    def period(self, company, start, end, payment, name=None, status='OPEN'):
        return PayrollTestBase.period(self, company, start, end, payment, name=name, status=status)

    def payroll_run(self, period, status='PAID', locations=()):
        return PayrollTestBase.payroll_run(self, period, status=status, locations=locations)

    def record(self, run, employee, base=50000, deductions=None, is_paid=True):
        return PayrollTestBase.record(
            self, run, employee, base=base, deductions=deductions, is_paid=is_paid,
        )

    def test_the_dataset_is_listed(self):
        listing = self.api(self.hr).get(DATASETS)
        keys = [row['dataset'] for row in listing.data['datasets']]
        self.assertIn('payroll.deductions', keys)

        entry = next(r for r in listing.data['datasets'] if r['dataset'] == 'payroll.deductions')
        metric_names = {m['name'] for m in entry['metrics']}
        self.assertIn('total_deductions', metric_names)
        self.assertIn('total_earnings', metric_names)

    def test_payroll_deductions_is_queryable(self):
        june = self.period(
            self.alpha, dt.date(2026, 6, 1), dt.date(2026, 6, 30), dt.date(2026, 7, 3),
            name='June 2026',
        )
        run = self.payroll_run(june)
        worker = self.worker(self.alpha, self.alpha_hq)
        self.record(run, worker, base=50000, deductions={'Provident Fund': '2000.00'})

        response = self.ai_query(dataset='payroll.deductions')
        self.assertEqual(response.status_code, 200)

        data = response.data['data']
        self.assertTrue(data['periods_exist'])
        self.assertEqual(Decimal(data['total_deductions']), Decimal('2000.00'))
        regular = next(row for row in data['families']
                       if row['family'] == 'regular_deductions')
        self.assertEqual(Decimal(regular['total']), Decimal('2000.00'))
        self.assertNotIn('needs_company', data)

    def test_a_caller_with_more_than_one_company_gets_needs_company_not_a_total(self):
        self.extend_scope(self.hr, companies=[self.beta])

        response = self.ai_query(dataset='payroll.deductions')
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['data']['needs_company'])
        self.assertEqual(response.data['data']['company_count'], 2)

    def test_someone_without_the_payroll_grant_does_not_see_it(self):
        stranger = self.user('stranger', self.employee(self.alpha, self.alpha_hq))
        response = self.api(stranger).get(DATASETS)
        keys = {row['dataset'] for row in response.data['datasets']}
        self.assertNotIn('payroll.deductions', keys)


class PayrollExceptionsDatasetTests(AIAccessBase):
    """`payroll.exceptions` -- what is wrong with payroll right now, worst
    first. Same `needs_company` behaviour as the other payroll datasets
    (`PayrollProvider.resolve_company`), reusing the same fixture helpers
    for the same reason those classes do."""

    def setUp(self):
        super().setUp()
        self.grant(self.hr, ('payroll-reports', 'view'))

    def period(self, company, start, end, payment, name=None, status='OPEN'):
        return PayrollTestBase.period(self, company, start, end, payment, name=name, status=status)

    def test_the_dataset_is_listed(self):
        listing = self.api(self.hr).get(DATASETS)
        keys = [row['dataset'] for row in listing.data['datasets']]
        self.assertIn('payroll.exceptions', keys)

        entry = next(r for r in listing.data['datasets'] if r['dataset'] == 'payroll.exceptions')
        metric_names = {m['name'] for m in entry['metrics']}
        self.assertIn('total', metric_names)

    def test_payroll_exceptions_is_queryable(self):
        ERPVoucherReference.objects.create(
            source_type=ERPVoucherReference.SOURCE_PAYROLL_ACCRUAL,
            source_id='99', company=self.alpha, amount=1000,
            status=ERPVoucherReference.STATUS_FAILED,
            last_error='Salary payable account is not set.',
        )

        response = self.ai_query(dataset='payroll.exceptions')
        self.assertEqual(response.status_code, 200)

        data = response.data['data']
        self.assertEqual(data['total'], 1)
        group = next(g for g in data['groups'] if g['key'] == 'failed_vouchers')
        self.assertEqual(group['rows'][0]['note'], 'Salary payable account is not set.')
        self.assertNotIn('needs_company', data)

    def test_a_caller_with_more_than_one_company_gets_needs_company_not_a_total(self):
        self.extend_scope(self.hr, companies=[self.beta])

        response = self.ai_query(dataset='payroll.exceptions')
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['data']['needs_company'])
        self.assertEqual(response.data['data']['company_count'], 2)

    def test_someone_without_the_payroll_grant_does_not_see_it(self):
        stranger = self.user('stranger', self.employee(self.alpha, self.alpha_hq))
        response = self.api(stranger).get(DATASETS)
        keys = {row['dataset'] for row in response.data['datasets']}
        self.assertNotIn('payroll.exceptions', keys)


class PayrollForecastDatasetTests(AIAccessBase):
    """`payroll.forecast` -- an estimate of the next period's cost, always
    accompanied by what it does not model. Same `needs_company` behaviour as
    the other payroll datasets, reusing the same fixture helpers."""

    def setUp(self):
        super().setUp()
        self.grant(self.hr, ('payroll-reports', 'view'))

    def period(self, company, start, end, payment, name=None, status='OPEN'):
        return PayrollTestBase.period(self, company, start, end, payment, name=name, status=status)

    def payroll_run(self, period, status='PAID', locations=()):
        return PayrollTestBase.payroll_run(self, period, status=status, locations=locations)

    def record(self, run, employee, base=50000, deductions=None, is_paid=True):
        return PayrollTestBase.record(
            self, run, employee, base=base, deductions=deductions, is_paid=is_paid,
        )

    def test_the_dataset_is_listed(self):
        listing = self.api(self.hr).get(DATASETS)
        keys = [row['dataset'] for row in listing.data['datasets']]
        self.assertIn('payroll.forecast', keys)

        entry = next(r for r in listing.data['datasets'] if r['dataset'] == 'payroll.forecast')
        metric_names = {m['name'] for m in entry['metrics']}
        self.assertIn('estimated_gross', metric_names)
        self.assertIn('change', metric_names)

    def test_payroll_forecast_is_queryable(self):
        june = self.period(
            self.alpha, dt.date(2026, 6, 1), dt.date(2026, 6, 30), dt.date(2026, 7, 3),
            name='June 2026',
        )
        run = self.payroll_run(june)
        worker = self.worker(self.alpha, self.alpha_hq)
        self.record(run, worker, base=50000)

        response = self.ai_query(dataset='payroll.forecast')
        self.assertEqual(response.status_code, 200)

        data = response.data['data']
        self.assertIsNotNone(data['base_period'])
        self.assertIsNotNone(data['estimate'])
        self.assertTrue(data['not_modelled'])
        self.assertNotIn('needs_company', data)

    def test_a_caller_with_more_than_one_company_gets_needs_company_not_an_estimate(self):
        self.extend_scope(self.hr, companies=[self.beta])

        response = self.ai_query(dataset='payroll.forecast')
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['data']['needs_company'])
        self.assertEqual(response.data['data']['company_count'], 2)

    def test_someone_without_the_payroll_grant_does_not_see_it(self):
        stranger = self.user('stranger', self.employee(self.alpha, self.alpha_hq))
        response = self.api(stranger).get(DATASETS)
        keys = {row['dataset'] for row in response.data['datasets']}
        self.assertNotIn('payroll.forecast', keys)


class PayrollComparisonDatasetTests(AIAccessBase):
    """`payroll.comparison` -- the current period against the previous one
    payroll actually ran in, decomposed into joiners/leavers/pay-changed.
    Same `needs_company` behaviour as the other payroll datasets, reusing
    the same fixture helpers."""

    def setUp(self):
        super().setUp()
        self.grant(self.hr, ('payroll-reports', 'view'))
        self.june = self.period(
            self.alpha, dt.date(2026, 6, 1), dt.date(2026, 6, 30), dt.date(2026, 7, 3),
            name='June 2026',
        )
        self.may = self.period(self.alpha, *MAY, name='May 2026')

    def period(self, company, start, end, payment, name=None, status='OPEN'):
        return PayrollTestBase.period(self, company, start, end, payment, name=name, status=status)

    def payroll_run(self, period, status='PAID', locations=()):
        return PayrollTestBase.payroll_run(self, period, status=status, locations=locations)

    def record(self, run, employee, base=50000, deductions=None, is_paid=True):
        return PayrollTestBase.record(
            self, run, employee, base=base, deductions=deductions, is_paid=is_paid,
        )

    def test_the_dataset_is_listed(self):
        listing = self.api(self.hr).get(DATASETS)
        keys = [row['dataset'] for row in listing.data['datasets']]
        self.assertIn('payroll.comparison', keys)

        entry = next(r for r in listing.data['datasets'] if r['dataset'] == 'payroll.comparison')
        metric_names = {m['name'] for m in entry['metrics']}
        self.assertIn('net_change', metric_names)
        self.assertIn('headcount_change', metric_names)

    def test_payroll_comparison_is_queryable(self):
        june_run = self.payroll_run(self.june)
        may_run = self.payroll_run(self.may)
        worker = self.worker(self.alpha, self.alpha_hq)
        self.record(june_run, worker, base=50000)
        self.record(may_run, worker, base=40000)

        response = self.ai_query(dataset='payroll.comparison')
        self.assertEqual(response.status_code, 200)

        data = response.data['data']
        self.assertTrue(data['periods_exist'])
        self.assertEqual(data['baseline']['name'], 'June 2026')
        self.assertEqual(data['comparison']['name'], 'May 2026')
        self.assertGreater(Decimal(data['movement']['net']['change']), 0)
        self.assertNotIn('needs_company', data)

    def test_a_caller_with_more_than_one_company_gets_needs_company_not_a_comparison(self):
        self.extend_scope(self.hr, companies=[self.beta])

        response = self.ai_query(dataset='payroll.comparison')
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['data']['needs_company'])
        self.assertEqual(response.data['data']['company_count'], 2)

    def test_someone_without_the_payroll_grant_does_not_see_it(self):
        stranger = self.user('stranger', self.employee(self.alpha, self.alpha_hq))
        response = self.api(stranger).get(DATASETS)
        keys = {row['dataset'] for row in response.data['datasets']}
        self.assertNotIn('payroll.comparison', keys)


class PayrollDisbursementDatasetTests(AIAccessBase):
    """`payroll.disbursement` -- the one payroll dataset gated on the
    mark-as-pay grant, not `payroll-reports`, because the dashboard panel it
    mirrors is a work queue for the people who can act on it, not a general
    report. Same `needs_company` behaviour as the other payroll datasets."""

    def setUp(self):
        super().setUp()
        self.grant(self.hr, ('payroll-run-management', 'mark-as-pay'))

    def period(self, company, start, end, payment, name=None, status='OPEN'):
        return PayrollTestBase.period(self, company, start, end, payment, name=name, status=status)

    def payroll_run(self, period, status='APPROVED', locations=()):
        return PayrollTestBase.payroll_run(self, period, status=status, locations=locations)

    def record(self, run, employee, base=50000, deductions=None, is_paid=True):
        return PayrollTestBase.record(
            self, run, employee, base=base, deductions=deductions, is_paid=is_paid,
        )

    def test_the_dataset_is_listed(self):
        listing = self.api(self.hr).get(DATASETS)
        keys = [row['dataset'] for row in listing.data['datasets']]
        self.assertIn('payroll.disbursement', keys)

        entry = next(r for r in listing.data['datasets'] if r['dataset'] == 'payroll.disbursement')
        metric_names = {m['name'] for m in entry['metrics']}
        self.assertIn('rate', metric_names)
        self.assertIn('outstanding', metric_names)

    def test_payroll_disbursement_is_queryable(self):
        june = self.period(
            self.alpha, dt.date(2026, 6, 1), dt.date(2026, 6, 30), dt.date(2026, 7, 3),
            name='June 2026',
        )
        run = self.payroll_run(june)
        worker = self.worker(self.alpha, self.alpha_hq)
        self.record(run, worker, base=50000, is_paid=False)

        response = self.ai_query(dataset='payroll.disbursement')
        self.assertEqual(response.status_code, 200)

        data = response.data['data']
        self.assertTrue(data['periods_exist'])
        self.assertEqual(data['totals']['unpaid_count'], 1)
        self.assertEqual(len(data['runs']), 1)
        self.assertNotIn('needs_company', data)

    def test_the_payroll_reports_grant_alone_does_not_see_it(self):
        """The analyst who may read payroll.summary may not read this --
        seeing a run is not being allowed to pay it."""
        analyst = self.user('analyst', self.employee(self.alpha, self.alpha_hq))
        self.grant(analyst, ('payroll-reports', 'view'))
        response = self.api(analyst).get(DATASETS)
        keys = {row['dataset'] for row in response.data['datasets']}
        self.assertIn('payroll.summary', keys)
        self.assertNotIn('payroll.disbursement', keys)

    def test_a_caller_with_more_than_one_company_gets_needs_company_not_a_total(self):
        self.extend_scope(self.hr, companies=[self.beta])

        response = self.ai_query(dataset='payroll.disbursement')
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.data['data']['needs_company'])
        self.assertEqual(response.data['data']['company_count'], 2)

    def test_someone_without_the_mark_as_pay_grant_does_not_see_it(self):
        stranger = self.user('stranger', self.employee(self.alpha, self.alpha_hq))
        response = self.api(stranger).get(DATASETS)
        keys = {row['dataset'] for row in response.data['datasets']}
        self.assertNotIn('payroll.disbursement', keys)


class MyPayslipsDatasetTests(AIAccessBase):
    """`me.payslips` -- the pay periods the caller has an actual statement
    for, self-scoped. Added alongside `me.pay_forecast` after a live audit
    found both refused every "what is my payslip" / "what will I be paid"
    question outright -- the same class of gap `me.attendance` had before
    its own fix (see that dataset's own docstring). `self.hr` already holds
    `analytics:view` (`HRBase.setUp`), so no extra grant is needed here.
    """

    def test_the_dataset_is_listed_with_its_metrics(self):
        response = self.api(self.hr).get(DATASETS)

        keys = [row['dataset'] for row in response.data['datasets']]
        self.assertIn('me.payslips', keys)

        entry = next(r for r in response.data['datasets'] if r['dataset'] == 'me.payslips')
        metric_names = {m['name'] for m in entry['metrics']}
        self.assertIn('count', metric_names)

    def test_the_caller_gets_their_own_periods_not_a_colleagues(self):
        self.payroll(self.alice_employee, 30000, dt.date(2026, 7, 5), period_name='June 2026')
        colleague = self.worker(self.alpha, self.alpha_hq)
        self.payroll(colleague, 90000, dt.date(2026, 7, 5), period_name='Not Alice')

        data = self.ai_query(dataset='me.payslips').data['data']

        self.assertEqual(data['count'], 1)
        self.assertEqual(data['periods'][0]['period_name'], 'June 2026')

    def test_download_path_is_stripped_from_the_ai_facing_payload(self):
        """`ai_strip` -- an internal API route, not a frontend link, and not
        something a `facts` chip should ever surface verbatim. Proven absent
        here rather than only asserted stripped in a unit test, since this is
        the shape the AI service actually receives."""
        self.payroll(self.alice_employee, 30000, dt.date(2026, 7, 5), period_name='June 2026')

        data = self.ai_query(dataset='me.payslips').data['data']

        self.assertNotIn('download_path', data)

    def test_an_employee_with_no_payroll_yet_gets_an_empty_list_not_an_error(self):
        data = self.ai_query(dataset='me.payslips').data['data']
        self.assertEqual(data['periods'], [])
        self.assertEqual(data['count'], 0)

    def test_someone_without_the_permission_is_refused(self):
        stranger_employee = self.employee(self.alpha, self.alpha_hq)
        stranger = self.user('stranger', stranger_employee)
        response = self.api(stranger).get(
            f'{QUERY}?{urlencode({"dataset": "me.payslips", "date_from": WEEK_START.isoformat(), "date_to": WEEK_END.isoformat()})}'
        )
        self.assertEqual(response.status_code, 403)


class MyPayForecastDatasetTests(AIAccessBase):
    """`me.pay_forecast` -- the caller's own attendance-priced pay estimate
    for the period covering today. No salary structure is a real, common
    state (a new joiner, or a period nothing has been configured for yet)
    and answers 200 with `has_forecast: false` plus a reason, not an error --
    `MyPayForecastTest` (dashboard test suite) already pins that shape at the
    provider level; this pins that the AI door serves the identical thing.
    """

    def test_the_dataset_is_listed_with_its_metrics(self):
        response = self.api(self.hr).get(DATASETS)

        keys = [row['dataset'] for row in response.data['datasets']]
        self.assertIn('me.pay_forecast', keys)

        entry = next(r for r in response.data['datasets'] if r['dataset'] == 'me.pay_forecast')
        metric_names = {m['name'] for m in entry['metrics']}
        self.assertIn('gross', metric_names)
        self.assertIn('projected_before_tax', metric_names)

    def test_no_salary_structure_is_a_state_not_an_error(self):
        data = self.ai_query(dataset='me.pay_forecast').data['data']

        self.assertFalse(data['has_forecast'])
        self.assertTrue(data['reason'])

    def test_someone_without_the_permission_is_refused(self):
        stranger_employee = self.employee(self.alpha, self.alpha_hq)
        stranger = self.user('stranger', stranger_employee)
        response = self.api(stranger).get(
            f'{QUERY}?{urlencode({"dataset": "me.pay_forecast", "date_from": WEEK_START.isoformat(), "date_to": WEEK_END.isoformat()})}'
        )
        self.assertEqual(response.status_code, 403)
