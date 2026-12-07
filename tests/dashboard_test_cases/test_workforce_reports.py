"""
The four workforce report hubs: attendance, leave, employee and approvals.

Eleven new reports, and what is pinned here is the three ways a report can be
wrong that reading it would not reveal.

**It can show you somebody else's data.** A report is a bulk export, so a scoping
rule one clause looser than the dashboard's hands over a whole company's roster.
These reports do not carry their own rule: they build the same
``AnalyticsContext`` the dashboard providers are built from and wrap the same
``ScopeFilter``, so ``ScopeLeakTest`` is checking that the wiring is in place
rather than that a second implementation happens to agree.

**It can disagree with the screen that links to it.** The old employee monthly
screen divided ``present`` alone by working days while the PDF export of the
same employee and month divided ``present + late + half_day + leave``, and
printed its own formula in the column label -- so somebody who arrived late
every day read 0% on screen and ~100% in the file HR sent them.
``ReconciliationTest`` runs the dashboard endpoint and the report over identical
filters and compares every figure.

**It can report a zero it cannot possibly know.** An employee with no shift owes
no attendance and has no rate; a leave balance row that was never opened is not
a zero balance; an employee with no joining date cannot be placed on a headcount
timeline at all. ``UndecidableTest`` pins each of those as blank-or-counted
rather than zero.
"""
import datetime as dt
from decimal import Decimal

from attendance.models import AttendanceRecord, AttendanceStatus
from dashboard.approvals import descriptors  # noqa: F401 - registers the workflows
from dashboard.core import features as F
from employee.models import (
    EmployeeBankInformation, EmployeeContactInformation, EmployeeReportingHierarchy,
)
from service_leave_management.models import (
    CompanyLeavePolicy, EmployeeLeaveBalance, LeaveRequest,
)

from .test_hr_analytics import ATTENDANCE, HRBase
from .test_my_workspace import WEEK_END, WEEK_START

ATT = '/api/service_attendance/reports/'
LEAVE = '/api/service_leave_management/reports/'
EMP = '/api/employee/reports/'
APPR = '/api/dashboard/reports/'

ATT_VIEW = (F.ATTENDANCE_REPORTS, F.VIEW)
ATT_EXPORT = (F.ATTENDANCE_REPORTS, F.EXPORT)
LEAVE_VIEW = (F.LEAVE_REPORTS, F.VIEW)
EMP_VIEW = (F.EMPLOYEE_REPORTS, F.VIEW)
APPR_VIEW = (F.APPROVAL_REPORTS, F.VIEW)


class ReportBase(HRBase):
    """Alice, plus a grant on whichever hub the test is about."""

    def preview(self, base, slug, user=None, **params):
        params.setdefault('date_from', WEEK_START.isoformat())
        params.setdefault('date_to', WEEK_END.isoformat())
        return self.api(user or self.hr).get(f'{base}{slug}/preview/', params)

    @staticmethod
    def section(payload, header):
        for section in payload['sections']:
            if section.get('header') == header:
                return section
        raise AssertionError(f'no section headed {header!r}')

    @staticmethod
    def cards(payload):
        for section in payload['sections']:
            if section.get('kind') == 'cards':
                return {item['label']: item['value'] for item in section['items']}
        raise AssertionError('no cards section')

    @staticmethod
    def detail(payload):
        for section in payload['sections']:
            if section.get('kind') == 'table':
                return section['rows']
        raise AssertionError('no detail table')


# ---------------------------------------------------------------------------
# wiring


class CatalogueRoutingTest(ReportBase):
    """
    A slug in a registry and a slug in a URL module are two lists that must
    agree. When they do not, the hub renders a card whose Preview button 404s --
    and nothing else notices, because the catalogue endpoint is happy either way.
    """

    MODULES = (
        ('attendance', ATT, 'attendance.reports'),
        ('leave', LEAVE, 'service_leave_management.reports'),
        ('employee', EMP, 'employee.reports'),
        ('approvals', APPR, 'dashboard.reports'),
    )

    def _module(self, package):
        from importlib import import_module
        return (import_module(f'{package}.catalogue.registry'),
                import_module(f'{package}.urls'))

    def test_every_registered_slug_has_a_route(self):
        for name, _, package in self.MODULES:
            registry, urls = self._module(package)
            with self.subTest(module=name):
                self.assertEqual(set(registry.report_slugs()),
                                 set(urls.REPORT_VIEWSETS))

    def test_every_route_is_reachable(self):
        self.grant(self.hr, ATT_VIEW, LEAVE_VIEW, EMP_VIEW, APPR_VIEW)
        for name, base, package in self.MODULES:
            registry, _ = self._module(package)
            for slug in registry.report_slugs():
                with self.subTest(module=name, slug=slug):
                    response = self.preview(base, slug)
                    self.assertEqual(response.status_code, 200, response.data)

    def test_every_catalogue_filter_is_defined(self):
        """
        A filter named in a report but absent from ``FILTER_DEFINITIONS`` is
        silently dropped by ``build_catalogue`` -- the card renders with one
        control fewer and no error anywhere.
        """
        for name, _, package in self.MODULES:
            registry, _ = self._module(package)
            for report in registry.REPORTS:
                for filter_name in report['filters']:
                    with self.subTest(module=name, report=report['slug'],
                                      filter=filter_name):
                        self.assertIn(filter_name, registry.FILTER_DEFINITIONS)


class PermissionTest(ReportBase):

    def test_preview_needs_the_hubs_own_feature(self):
        self.assertEqual(self.preview(ATT, 'attendance-summary').status_code, 403)

    def test_view_alone_does_not_download(self):
        """
        Export is a separate action, and deliberately: a manager who may read
        attendance on screen is not automatically allowed to walk out with the
        register. The button disappears rather than 403ing on click, because the
        manifest computes it from the report's own (feature, action).
        """
        self.grant(self.hr, ATT_VIEW)
        params = {'date_from': WEEK_START.isoformat(), 'date_to': WEEK_END.isoformat()}

        self.assertEqual(self.preview(ATT, 'attendance-summary').status_code, 200)
        self.assertEqual(
            self.api(self.hr).get(f'{ATT}attendance-summary/pdf/', params).status_code,
            403)
        self.assertEqual(
            self.api(self.hr).get(f'{ATT}attendance-summary/excel/', params).status_code,
            403)

    def test_export_action_downloads(self):
        self.grant(self.hr, ATT_VIEW, ATT_EXPORT)
        response = self.api(self.hr).get(
            f'{ATT}attendance-summary/excel/',
            {'date_from': WEEK_START.isoformat(), 'date_to': WEEK_END.isoformat()})

        self.assertEqual(response.status_code, 200)

    def test_the_catalogue_is_gated_too(self):
        """
        The option lists alone enumerate a company's departments, designations
        and entire staff list, so the metadata endpoints carry the same gate as
        the reports.
        """
        self.assertEqual(
            self.api(self.hr).get(f'{EMP}catalogue/utils/').status_code, 403)
        self.grant(self.hr, EMP_VIEW)
        self.assertEqual(
            self.api(self.hr).get(f'{EMP}catalogue/utils/').status_code, 200)


class ScopeLeakTest(ReportBase):
    """A caller must never receive a row from outside their own grant."""

    def setUp(self):
        super().setUp()
        self.grant(self.hr, ATT_VIEW, EMP_VIEW)

    def test_another_companys_employees_are_not_in_the_roster(self):
        mine = self.worker(self.alpha, self.alpha_hq)
        for _ in range(4):
            self.worker(self.beta, self.beta_hq)

        rows = self.detail(self.preview(EMP, 'employee-master').data)
        codes = {row['employee_code'] for row in rows}

        self.assertIn(mine.employee_id, codes)
        self.assertEqual(len(codes), self.baseline_headcount + 1)

    def test_another_companys_attendance_is_not_counted(self):
        mine = self.worker(self.alpha, self.alpha_hq)
        self.week_of(mine, AttendanceStatus.PRESENT)
        for _ in range(3):
            theirs = self.worker(self.beta, self.beta_hq)
            self.week_of(theirs, AttendanceStatus.ABSENT)

        cards = self.cards(self.preview(ATT, 'attendance-summary').data)

        self.assertEqual(cards['Absent Days'], 0)

    def test_naming_a_company_outside_the_grant_is_refused(self):
        """
        403, and deliberately not 404: a 200/404 difference across a range of
        ids enumerates the company table. Deliberately not an empty report
        either, which is indistinguishable from "that company has no data".
        """
        response = self.preview(EMP, 'employee-master', company_id=self.beta.id)

        self.assertEqual(response.status_code, 403)

    def test_the_callers_own_company_is_accepted(self):
        response = self.preview(EMP, 'employee-master', company_id=self.alpha.id)

        self.assertEqual(response.status_code, 200)


# ---------------------------------------------------------------------------
# agreement with the dashboard


class ReconciliationTest(ReportBase):
    """
    The report and the widget that links to it must be the same numbers.

    They are not compared for luck: the report calls
    ``dashboard.core.attendance_math.build_windows`` and the widget calls the
    same function, so a difference here means the population or the filters
    diverged, which is the only way the two can still drift.
    """

    def setUp(self):
        super().setUp()
        self.grant(self.hr, ATT_VIEW)

    def test_the_summary_matches_the_attendance_widget(self):
        present = self.worker(self.alpha, self.alpha_hq)
        self.week_of(present, AttendanceStatus.PRESENT)
        late = self.worker(self.alpha, self.alpha_hq)
        self.week_of(late, AttendanceStatus.LATE)
        absent = self.worker(self.alpha, self.alpha_hq)
        self.week_of(absent, AttendanceStatus.ABSENT)

        widget = self.hr_api(ATTENDANCE).data['data']['totals']
        cards = self.cards(self.preview(ATT, 'attendance-summary').data)

        self.assertEqual(cards['Employees'], widget['employees'])
        self.assertEqual(cards['Working Days Owed'], widget['working_days'])
        self.assertEqual(cards['Days Credited'], widget['credited_days'])
        self.assertEqual(cards['Absent Days'], widget['absent'])
        self.assertEqual(cards['Attendance Rate'], widget['rate_display'])

    def test_the_rate_is_the_population_rate_not_the_mean_of_rates(self):
        """
        Total credited over total owed. The mean of per-employee rates differs
        whenever people have different numbers of working days -- a part-timer
        with four owed days and a perfect record would pull the company average
        as hard as somebody with twenty-two.
        """
        full = self.worker(self.alpha, self.alpha_hq)
        self.week_of(full, AttendanceStatus.PRESENT)
        partial = self.worker(self.alpha, self.alpha_hq)
        self.attendance(partial, WEEK_START, AttendanceStatus.ABSENT)

        rows = self.detail(self.preview(ATT, 'attendance-summary').data)
        by_code = {row['employee_code']: row for row in rows}
        totals = self.cards(self.preview(ATT, 'attendance-summary').data)

        credited = sum(row['credited_days'] for row in rows)
        owed = sum(row['working_days'] for row in rows)
        self.assertEqual(totals['Attendance Rate'], f'{credited / owed * 100:.1f}%')
        # And it is not the mean of the two employees' own rates.
        self.assertNotEqual(by_code[full.employee_id]['rate'],
                            by_code[partial.employee_id]['rate'])


# ---------------------------------------------------------------------------
# zeros that are not zeros


class UndecidableTest(ReportBase):

    def test_an_employee_with_no_shift_has_no_rate_rather_than_zero(self):
        """
        Blank, not 0.0. An employee with no work schedule owes no attendance,
        and 0% reads as "never showed up" -- which is how the dashboard this
        replaces put fully-compliant people on an exception list.
        """
        self.grant(self.hr, ATT_VIEW)
        unscheduled = self.worker(self.alpha, self.alpha_hq, scheduled=False)

        rows = self.detail(self.preview(ATT, 'attendance-summary').data)
        row = next(r for r in rows if r['employee_code'] == unscheduled.employee_id)

        self.assertIsNone(row['rate'])
        self.assertEqual(row['working_days'], 0)
        self.assertEqual(row['unscheduled_days'], 5)

    def test_days_never_recorded_are_reported_apart_from_absence(self):
        """
        A day nobody synced is a gap, not a judgement. The HR dashboard this
        replaces added the absent count only ``if total_records > 0``, so a day
        with no rows at all reported zero absences instead of everybody missing.
        """
        self.grant(self.hr, ATT_VIEW)
        worker = self.worker(self.alpha, self.alpha_hq)
        self.attendance(worker, WEEK_START, AttendanceStatus.PRESENT)

        rows = self.detail(self.preview(ATT, 'attendance-summary').data)
        row = next(r for r in rows if r['employee_code'] == worker.employee_id)

        self.assertEqual(row['absent'], 0)
        self.assertEqual(row['unrecorded_days'], 4)

    def test_an_employee_with_no_joining_date_is_counted_not_guessed(self):
        """
        A headcount timeline needs a start date. Filling it from the hiring date
        -- when the offer was made, not when they started -- would move real
        people between months.
        """
        self.grant(self.hr, EMP_VIEW)
        undated = self.worker(self.alpha, self.alpha_hq)
        undated.employee_joining_date = None
        undated.save(update_fields=['employee_joining_date'])

        cards = self.cards(self.preview(EMP, 'headcount-movement').data)

        self.assertEqual(cards['Not on the Timeline'], 1)

    def test_a_leave_balance_that_was_never_opened_is_not_a_zero(self):
        """
        ``EmployeeLeaveBalance`` rows are created on demand, so an absent row
        means the employee has never touched that leave type. What it is worth
        depends on the policy family, so the report counts and names those
        rather than valuing them.
        """
        self.grant(self.hr, LEAVE_VIEW)
        CompanyLeavePolicy.objects.create(
            company=self.alpha, leave_type='Casual', leave_days_per_year=10)
        self.worker(self.alpha, self.alpha_hq)

        payload = self.preview(LEAVE, 'leave-balance', year=WEEK_START.year).data
        cards = self.cards(payload)
        unopened = self.section(payload, 'Balances Not Yet Opened')['rows']

        self.assertEqual(cards['Balance Records'], 0)
        self.assertEqual(unopened[0]['leave_type'], 'Casual')
        self.assertIn('Never used', unopened[0]['meaning'])


# ---------------------------------------------------------------------------
# definitions taken from the models rather than restated


class LeaveDefinitionTest(ReportBase):

    def setUp(self):
        super().setUp()
        self.grant(self.hr, LEAVE_VIEW)
        self.worker_a = self.worker(self.alpha, self.alpha_hq)

    def _balance(self, policy, used=0, carried=0, balance=0):
        row = EmployeeLeaveBalance.objects.create(
            employee=self.worker_a, leave_policy=policy, year=WEEK_START.year,
            total_used_days=used, carry_forward_balance=carried,
            leave_balance=balance,
        )
        row.refresh_from_db()
        return row

    def test_a_standard_balance_is_entitlement_plus_carry_forward_less_used(self):
        policy = CompanyLeavePolicy.objects.create(
            company=self.alpha, leave_type='Annual', leave_days_per_year=20,
            max_carry_forward_percentage=50)
        row = self._balance(policy, used=3, carried=5)

        rows = self.detail(self.preview(LEAVE, 'leave-balance',
                                        year=WEEK_START.year).data)
        entry = next(r for r in rows if r['leave_type'] == 'Annual')

        self.assertEqual(entry['available'], row.get_available_balance())
        self.assertEqual(entry['available'], 20 + 5 - 3)
        self.assertEqual(entry['family'], 'Standard')

    def test_an_earned_balance_is_the_accrued_figure_not_the_entitlement(self):
        """
        The mistake this pins: applying the standard rule to every family would
        add a full year's entitlement to every earned-leave balance. Earned
        leave accrues -- the stored balance is the whole answer.
        """
        policy = CompanyLeavePolicy.objects.create(
            company=self.alpha, leave_type='Earned', leave_days_per_year=30,
            include_earned_leave=True)
        self._balance(policy, balance=7)

        rows = self.detail(self.preview(LEAVE, 'leave-balance',
                                        year=WEEK_START.year).data)
        entry = next(r for r in rows if r['leave_type'] == 'Earned')

        self.assertEqual(entry['family'], 'Earned')
        self.assertEqual(entry['available'], 7)

    def test_only_earned_leave_carries_a_liability(self):
        """
        Earned leave is the only type this system can encash, so a standard
        balance is not an unmeasured liability -- it is not a liability.
        """
        CompanyLeavePolicy.objects.create(
            company=self.alpha, leave_type='Annual', leave_days_per_year=20)
        payload = self.preview(LEAVE, 'leave-liability', year=WEEK_START.year).data

        headers = [section.get('header') for section in payload['sections']]
        self.assertIn('Nothing to value', headers)

    def test_an_employee_with_no_salary_structure_is_unvalued_not_zero(self):
        policy = CompanyLeavePolicy.objects.create(
            company=self.alpha, leave_type='Earned', leave_days_per_year=30,
            include_earned_leave=True)
        self._balance(policy, balance=5)

        payload = self.preview(LEAVE, 'leave-liability', year=WEEK_START.year).data
        row = next(r for r in self.detail(payload)
                   if r['employee_code'] == self.worker_a.employee_id)

        self.assertEqual(row['days'], 5)
        self.assertIsNone(row['value'])
        self.assertIn('cannot be valued', row['note'])
        self.assertEqual(self.cards(payload)['Employees Without a Rate'], 1)

    def test_a_register_lists_leave_that_overlaps_the_period(self):
        """
        Overlap, not containment. Containment drops the leave somebody is on
        right now -- it started before the window and ends after it -- which is
        exactly the request an HR manager opens the register to find.
        """
        policy = CompanyLeavePolicy.objects.create(
            company=self.alpha, leave_type='Annual', leave_days_per_year=20)
        spanning = LeaveRequest(
            employee=self.worker_a, leave_policy=policy,
            leave_start_date=WEEK_START - dt.timedelta(days=10),
            leave_end_date=WEEK_END + dt.timedelta(days=10),
            leave_days=5, status='Pending',
        )
        spanning.save(skip_custom_logic=True)

        rows = self.detail(self.preview(LEAVE, 'leave-register').data)

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['employee_code'], self.worker_a.employee_id)


class EmployeeDefinitionTest(ReportBase):

    def setUp(self):
        super().setUp()
        self.grant(self.hr, EMP_VIEW)

    def test_bank_details_are_not_a_completeness_defect(self):
        """
        Optional at model level: an employee paid in cash is not incomplete for
        having none. Counting it would put every cash-paid employee on an
        exception list nobody can ever clear.
        """
        banked = self.worker(self.alpha, self.alpha_hq)
        EmployeeContactInformation.objects.create(employee_id=banked)
        EmployeeBankInformation.objects.create(employee_id=banked)
        unbanked = self.worker(self.alpha, self.alpha_hq)
        EmployeeContactInformation.objects.create(employee_id=unbanked)

        rows = self.detail(self.preview(EMP, 'profile-completeness').data)
        by_code = {row['employee_code']: row for row in rows}

        self.assertEqual(by_code[banked.employee_id]['completeness'],
                         by_code[unbanked.employee_id]['completeness'])
        self.assertEqual(by_code[unbanked.employee_id]['bank'], 'Not on file')
        self.assertEqual(self.cards(self.preview(EMP, 'profile-completeness').data)
                         ['No Bank Details'], self.baseline_headcount + 1)

    def test_a_present_sub_record_raises_completeness(self):
        bare = self.worker(self.alpha, self.alpha_hq)
        filled = self.worker(self.alpha, self.alpha_hq)
        EmployeeContactInformation.objects.create(employee_id=filled)

        rows = self.detail(self.preview(EMP, 'profile-completeness').data)
        by_code = {row['employee_code']: row for row in rows}

        self.assertEqual(by_code[bare.employee_id]['completeness'], 0)
        self.assertEqual(by_code[filled.employee_id]['completeness'], 20)
        self.assertEqual(by_code[filled.employee_id]['contact'], 'Yes')

    def test_org_structure_reports_how_little_it_covers(self):
        """
        A reporting line exists only where somebody recorded one. A chart drawn
        from the few who have one looks like the organisation and is nothing of
        the kind, so coverage is a card rather than a footnote.
        """
        manager = self.worker(self.alpha, self.alpha_hq)
        reportee = self.worker(self.alpha, self.alpha_hq)
        EmployeeReportingHierarchy.objects.create(
            employee=reportee, manager=manager, company=self.alpha,
            hierarchy_level=1, is_active=True, is_primary=True,
        )
        self.worker(self.alpha, self.alpha_hq)  # nobody's manager, nobody's report

        payload = self.preview(EMP, 'org-structure').data
        cards = self.cards(payload)

        self.assertEqual(cards['With a Reporting Line'], 2)
        self.assertEqual(cards['No Reporting Line'], self.baseline_headcount + 1)
        self.assertEqual(cards['Reporting Cycles'], 0)

    def test_a_vacant_manager_is_a_structural_issue_not_a_missing_row(self):
        orphan = self.worker(self.alpha, self.alpha_hq)
        EmployeeReportingHierarchy.objects.create(
            employee=orphan, manager=None, company=self.alpha,
            hierarchy_level=1, is_active=True,
        )

        payload = self.preview(EMP, 'org-structure').data
        issues = self.section(payload, 'Structural Issues')['rows']
        kinds = {row['issue'] for row in issues}

        self.assertEqual(self.cards(payload)['Vacant Manager'], 1)
        self.assertIn('Vacant manager', kinds)

    def test_tenure_stops_at_the_leaving_date(self):
        leaver = self.worker(self.alpha, self.alpha_hq)
        leaver.employee_status = 'Resigned'
        leaver.employee_joining_date = WEEK_START - dt.timedelta(days=730)
        leaver.employee_resigned_date = WEEK_START - dt.timedelta(days=365)
        leaver.save()

        rows = self.detail(self.preview(EMP, 'employee-master',
                                        employee_status='Resigned').data)
        row = next(r for r in rows if r['employee_code'] == leaver.employee_id)

        self.assertEqual(row['tenure_years'], 1.0)


class ApprovalWorkloadTest(ReportBase):
    """
    Attribution must be the union of what each approver would see personally.

    The report asks each approval model the same "can this person act now"
    question the Approval Center asks, so anybody named here is somebody whose
    own queue holds that item today -- not a signatory sitting on a later layer.
    """

    def setUp(self):
        super().setUp()
        self.grant(self.hr, APPR_VIEW)

    def test_an_empty_organisation_reports_nothing_waiting(self):
        cards = self.cards(self.preview(APPR, 'approval-workload').data)

        self.assertEqual(cards['Approvals Pending'], 0)
        self.assertEqual(cards['Approvers With Work'], 0)
        self.assertEqual(cards['Not Attributable'], 0)

    def test_every_registered_workflow_appears(self):
        """
        The by-workflow section needs no approval rule at all, only the pending
        rows, so it is complete even when the bounded attribution pass is not.
        """
        from dashboard.approvals.registry import all_workflows

        rows = self.section(self.preview(APPR, 'approval-workload').data,
                            'By Workflow')['rows']

        self.assertEqual({row['workflow'] for row in rows},
                         {workflow.label for workflow in all_workflows()})
