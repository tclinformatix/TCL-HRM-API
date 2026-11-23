"""
The analytics workspace foundation: scope, context, catalogue, manifest.

What this pins, in the order the bugs mattered:

1. **The attendance leak.** `dashboard/views/hr_dashboard_views.py` scoped its
   employee queryset to the caller's companies and locations, and filtered the
   attendance queryset next to it by date alone -- so every count, percentage,
   ranking and trend on a permission-gated endpoint was computed over the whole
   database. `ScopeFilter.by_employee` is the fix, and these tests are the
   reason it has no argument that turns the location half off.

2. **The vanishing rows.** `location__in=[...]` never matches NULL, so
   company-wide holidays were invisible on the HR dashboard and employees with
   no working location silently dropped out of headcount. The distinction that
   fixes it without over-sharing: a NULL location is included when the caller is
   browsing their whole grant, and excluded when they have explicitly selected
   one location.

3. **404 as an oracle.** Asking for a company outside your grant used to return
   404, which distinguishes "does not exist" from "exists but is not yours" --
   and so enumerates the company table across a range of ids. It is 403 now.

4. **Manifest/provider drift.** A widget whose `requires` disagrees with its
   provider's either offers a tile the endpoint refuses or hides one it would
   have served. `catalog.validate()` makes that a startup failure.
"""

import datetime as dt

from django.contrib.auth import get_user_model
from django.test import RequestFactory, TestCase
from rest_framework.test import APIClient

from attendance.models import AttendanceRecord, AttendanceStatus
from business_company.models import Company, CompanyDepartment, CompanyLocation, Holiday
from dashboard.core import cache as analytics_cache
from dashboard.core import features as F
from dashboard.core.context import AnalyticsContext
from dashboard.core.errors import ScopeDenied
from dashboard.core.scope import ScopeFilter
from dashboard.manifest import catalog
from dashboard.models import UserDashboardPreference
from employee.models import EmployeeBasicInformation
from manage_permissions.models import (
    Action,
    Permission,
    Role,
    RolePermission,
    UserExtentededPermission,
    UserRole,
)

MANIFEST = '/api/dashboard/manifest/'
PREFERENCES = '/api/dashboard/preferences/'


class WorkspaceTestBase(TestCase):
    """Two companies, so that anything that crosses the boundary is visible."""

    DAY = dt.date(2026, 7, 6)  # a Monday

    def setUp(self):
        self.alpha = Company.objects.create(name='Alpha Ltd', employee_id_prefix='AL')
        self.beta = Company.objects.create(name='Beta Ltd', employee_id_prefix='BE')

        self.alpha_hq = CompanyLocation.objects.create(company=self.alpha, name='Alpha HQ')
        self.alpha_annex = CompanyLocation.objects.create(company=self.alpha, name='Alpha Annex')
        self.beta_hq = CompanyLocation.objects.create(company=self.beta, name='Beta HQ')

        self.alpha_dept = CompanyDepartment.objects.create(
            company=self.alpha, location=self.alpha_hq,
            name='Engineering', department_id_prefix='EN',
        )

        self._seq = 0
        self._role_seq = 0

        # Alice belongs to Alpha/HQ, and her grant follows from that.
        self.alice_employee = self.employee(self.alpha, self.alpha_hq)
        self.alice = self.user('alice', self.alice_employee)

        self.factory = RequestFactory()

    # ------------------------------------------------------------------
    # fixtures

    def employee(self, company, location, status='Active', department=None):
        self._seq += 1
        return EmployeeBasicInformation.objects.create(
            employee_id=f'{company.employee_id_prefix}{self._seq:03d}',
            employee_first_name='Emp', employee_last_name=str(self._seq),
            employee_company=company,
            employee_working_location=location,
            employee_department=department,
            employee_status=status,
            employee_joining_date=self.DAY - dt.timedelta(days=365),
        )

    def user(self, username, employee=None, superuser=False):
        model = get_user_model()
        if superuser:
            return model.objects.create_superuser(username, f'{username}@x.com', 'pw')
        return model.objects.create_user(
            username=username, email=f'{username}@x.com', password='pw',
            employee_profile=employee,
        )

    def grant(self, user, *pairs, companies=None):
        """Give `user` the (feature, action) pairs through a role."""
        self._role_seq += 1
        role = Role.objects.create(name=f'role-{user.username}-{self._role_seq}')
        role_permission = RolePermission.objects.create(role=role)
        for feature_name, action_name in pairs:
            feature = self._feature(feature_name)
            action, _ = Action.objects.get_or_create(name=action_name)
            permission, _ = Permission.objects.get_or_create(feature=feature, action=action)
            role_permission.permission.add(permission)
        if companies:
            role_permission.companies.set(companies)

        user_role, _ = UserRole.objects.get_or_create(user=user)
        user_role.role.add(role)
        self._retire_permission_cache()
        return role

    @staticmethod
    def _retire_permission_cache():
        """
        Do by hand what `manage_permissions/signals.py` does on commit.

        Those handlers are wrapped in `transaction.on_commit`, and a `TestCase`
        runs inside a transaction that is rolled back rather than committed, so
        they never fire here. Without this, a grant made mid-test is invisible
        to `get_effective_set` because the previous request already cached the
        old answer. Bumping the version is exactly what production does -- it
        retires every entry without touching anyone's data.
        """
        from manage_permissions.cache import bump_version

        bump_version()

    @staticmethod
    def _feature(name):
        from manage_permissions.models import Feature
        feature, _ = Feature.objects.get_or_create(name=name)
        return feature

    def extend_scope(self, user, companies=(), locations=()):
        extended, _ = UserExtentededPermission.objects.get_or_create(user=user)
        if companies:
            extended.companies.add(*companies)
        if locations:
            extended.locations.add(*locations)
        self._retire_permission_cache()
        return extended

    def context_for(self, user, **params):
        request = self.factory.get('/api/dashboard/x/', params)
        request.user = user
        return AnalyticsContext.build(request, today=self.DAY)

    def api(self, user):
        client = APIClient()
        client.force_authenticate(user=user)
        return client


class ScopeResolutionTest(WorkspaceTestBase):

    def test_grant_comes_from_the_employee_profile(self):
        context = self.context_for(self.alice)

        self.assertEqual(set(context.company_ids), {self.alpha.id})
        self.assertEqual(set(context.location_ids), {self.alpha_hq.id})

    def test_extended_permissions_widen_the_grant(self):
        self.extend_scope(self.alice, companies=[self.beta], locations=[self.beta_hq])

        context = self.context_for(self.alice)

        self.assertEqual(set(context.company_ids), {self.alpha.id, self.beta.id})

    def test_superuser_sees_every_company(self):
        """
        Every company in the database, not just the ones this test made.

        Asserted as a superset of `Company.objects.all()` rather than equality
        with the two fixtures: the suite runs against a reused database
        (`--keepdb`), so other modules leave companies behind and an equality
        assertion here fails depending on which tests ran first.
        """
        root = self.user('root', superuser=True)

        context = self.context_for(root)

        self.assertEqual(
            set(context.company_ids),
            set(Company.objects.values_list('id', flat=True)),
        )
        self.assertLess(
            set(self.context_for(self.alice).company_ids),
            set(context.company_ids),
        )

    def test_selecting_an_ungranted_company_is_forbidden_not_empty(self):
        """
        403, never 404 and never a silent empty result.

        A 404 tells the caller the id does not exist, so the 200/404 difference
        across a range of ids enumerates the company table. An empty result is
        indistinguishable from "that company has no data", which is itself a
        disclosure.
        """
        with self.assertRaises(ScopeDenied):
            self.context_for(self.alice, company=self.beta.id)

    def test_selecting_an_ungranted_location_is_forbidden(self):
        with self.assertRaises(ScopeDenied):
            self.context_for(self.alice, company_location=self.beta_hq.id)

    def test_selecting_a_granted_company_narrows_the_scope(self):
        self.extend_scope(self.alice, companies=[self.beta])

        context = self.context_for(self.alice, company=self.beta.id)

        self.assertEqual(context.scoped_company_ids, (self.beta.id,))
        # The grant itself is unchanged -- only the selection narrowed.
        self.assertEqual(set(context.company_ids), {self.alpha.id, self.beta.id})


class EmployeeScopeTest(WorkspaceTestBase):

    def test_only_employees_of_granted_companies_are_visible(self):
        self.employee(self.alpha, self.alpha_hq)
        self.employee(self.beta, self.beta_hq)

        visible = ScopeFilter(self.context_for(self.alice)).employees()

        self.assertEqual(
            {e.employee_company_id for e in visible}, {self.alpha.id},
        )

    def test_employees_with_no_working_location_are_still_counted(self):
        """
        Bug 6: `employee_working_location__in=[...]` never matches NULL, so
        anyone without a location silently dropped out of headcount. They belong
        to a company the caller can see and carry no location to leak, so they
        are included -- and flagged as a data-quality defect elsewhere, which is
        the honest place to raise it.
        """
        unassigned = self.employee(self.alpha, None)

        visible = ScopeFilter(self.context_for(self.alice)).employees()

        self.assertIn(unassigned.pk, {e.pk for e in visible})

    def test_explicitly_selecting_a_location_excludes_the_unassigned(self):
        """Asking for one place should not return rows attributed to nowhere."""
        unassigned = self.employee(self.alpha, None)
        at_hq = self.employee(self.alpha, self.alpha_hq)

        context = self.context_for(self.alice, company_location=self.alpha_hq.id)
        visible = {e.pk for e in ScopeFilter(context).employees()}

        self.assertIn(at_hq.pk, visible)
        self.assertNotIn(unassigned.pk, visible)

    def test_separated_employees_are_excluded_by_default(self):
        resigned = self.employee(self.alpha, self.alpha_hq, status='Resigned')
        on_leave = self.employee(self.alpha, self.alpha_hq, status='On Leave')

        visible = {e.pk for e in ScopeFilter(self.context_for(self.alice)).employees()}

        self.assertNotIn(resigned.pk, visible)
        # 'On Leave' is still employed -- same rule the org chart already uses.
        self.assertIn(on_leave.pk, visible)

    def test_no_company_grant_yields_nothing_not_everything(self):
        """Fail closed. A user with no grant must not fall through to an unfiltered read."""
        stranger = self.user('stranger')

        visible = ScopeFilter(self.context_for(stranger)).employees()

        self.assertEqual(visible.count(), 0)
        self.assertGreater(EmployeeBasicInformation.objects.count(), 0)


class RelatedQuerysetScopeTest(WorkspaceTestBase):
    """The regression that motivated the whole layer."""

    def attendance(self, employee, status=AttendanceStatus.PRESENT, day=None):
        return AttendanceRecord.objects.create(
            employee=employee, date=day or self.DAY, status=status,
        )

    def test_attendance_is_scoped_through_the_employee(self):
        mine = self.attendance(self.employee(self.alpha, self.alpha_hq))
        theirs = self.attendance(self.employee(self.beta, self.beta_hq))

        scope = ScopeFilter(self.context_for(self.alice))
        rows = scope.by_employee(AttendanceRecord.objects.all())

        self.assertIn(mine.pk, {r.pk for r in rows})
        self.assertNotIn(theirs.pk, {r.pk for r in rows})

    def test_aggregates_cannot_be_computed_over_the_whole_database(self):
        """
        The specific shape of the original leak: counts taken from a queryset
        that was never scoped, sitting beside an employee queryset that was.
        """
        for _ in range(3):
            self.attendance(self.employee(self.alpha, self.alpha_hq))
        for _ in range(7):
            self.attendance(self.employee(self.beta, self.beta_hq))

        scope = ScopeFilter(self.context_for(self.alice))

        self.assertEqual(AttendanceRecord.objects.count(), 10)
        self.assertEqual(scope.by_employee(AttendanceRecord.objects.all()).count(), 3)

    def test_no_grant_scopes_related_querysets_to_nothing(self):
        self.attendance(self.employee(self.alpha, self.alpha_hq))
        stranger = self.user('stranger')

        scope = ScopeFilter(self.context_for(stranger))

        self.assertEqual(scope.by_employee(AttendanceRecord.objects.all()).count(), 0)


class CompanyWideRowsTest(WorkspaceTestBase):
    """Bug 3: the rows with a NULL location."""

    def holiday(self, company, location, name):
        return Holiday.objects.create(
            company=company, location=location, name=name, date=self.DAY,
        )

    def test_company_wide_holidays_are_visible(self):
        """
        A holiday with no location applies to the whole company. Filtering with
        `location__in=[...]` hid every one of them, and the `isnull=True` clause
        added afterwards was a no-op because the base filter had already
        excluded them.
        """
        company_wide = self.holiday(self.alpha, None, 'Independence Day')
        at_hq = self.holiday(self.alpha, self.alpha_hq, 'HQ maintenance')

        scope = ScopeFilter(self.context_for(self.alice))
        rows = scope.by_company_location(Holiday.objects.all())

        self.assertEqual({r.pk for r in rows}, {company_wide.pk, at_hq.pk})

    def test_other_companies_holidays_stay_hidden(self):
        self.holiday(self.beta, None, 'Beta company day')
        mine = self.holiday(self.alpha, None, 'Alpha company day')

        scope = ScopeFilter(self.context_for(self.alice))
        rows = scope.by_company_location(Holiday.objects.all())

        self.assertEqual({r.pk for r in rows}, {mine.pk})


class CatalogueTest(WorkspaceTestBase):

    def test_catalogue_is_internally_consistent(self):
        """
        The startup check. A widget whose `requires` disagrees with its
        provider's shows up as a tile that 403s for some users and not others,
        which is nearly invisible in a browser.
        """
        self.assertTrue(catalog.validate())

    def test_every_widget_is_gated(self):
        for tab in catalog.TABS:
            for widget in tab.widgets:
                self.assertTrue(
                    widget.requires,
                    f'{widget.key} has no `requires`, so it would be visible to everyone.',
                )

    def test_tabs_with_no_permitted_widget_are_omitted(self):
        context = self.context_for(self.alice)

        self.assertEqual(catalog.visible_tabs(context), [])

    def test_a_granted_module_reveals_its_tab(self):
        self.grant(self.alice, (F.REQUISITION, F.VIEW))

        keys = {tab.key for tab, _ in catalog.visible_tabs(self.context_for(self.alice))}

        self.assertIn('requisition', keys)
        self.assertNotIn('inventory', keys)

    def _inventory_widget_keys(self, user):
        for tab, widgets in catalog.visible_tabs(self.context_for(user)):
            if tab.key == 'inventory':
                return {widget.key for widget in widgets}
        return set()

    def test_stock_analytics_reveals_the_inventory_tab_without_inbound_or_work(self):
        """
        Pending order values are procurement data and the work queue is for
        people who can act, so neither rides along on `stock-analytics:view`.
        """
        self.grant(self.alice, (F.STOCK_ANALYTICS, F.VIEW))

        keys = self._inventory_widget_keys(self.alice)

        self.assertIn('inventory.summary', keys)
        self.assertIn('inventory.flow', keys)
        self.assertNotIn('inventory.inbound', keys)
        self.assertNotIn('inventory.work', keys)

    def test_a_purchasing_grant_adds_the_inbound_band(self):
        self.grant(self.alice, (F.STOCK_ANALYTICS, F.VIEW), (F.PURCHASE_ORDER, F.VIEW))

        self.assertIn('inventory.inbound', self._inventory_widget_keys(self.alice))

    def test_the_work_queue_is_offered_only_to_somebody_who_can_act(self):
        self.grant(self.alice, (F.STOCK_ANALYTICS, F.VIEW), (F.MATERIAL_ISSUE, F.CREATE))

        self.assertIn('inventory.work', self._inventory_widget_keys(self.alice))

    def test_the_retired_inventory_widgets_are_gone(self):
        """
        Pins the keys the frontend reads. The old company-summary, warehouse
        and valuation tiles were replaced by `inventory.summary`, and a key left
        behind would mount a band nobody maintains.
        """
        keys = {widget.key for widget in catalog.INVENTORY.widgets}

        self.assertEqual(keys, {
            'inventory.summary', 'inventory.flow', 'inventory.series',
            'inventory.inbound', 'inventory.work', 'inventory.attention',
            'inventory.aging', 'inventory.abc',
        })


class CrossServiceParameterTest(WorkspaceTestBase):
    """
    ERP widgets must declare how the dashboard's filters reach their endpoint.

    HRM providers speak the dashboard's own vocabulary, so they need no map. ERP
    endpoints do not: the P&F cockpit wants `scope_level`/`scope_ref`, not
    `project`, and `company_id`, not `company`. A widget that names a filter it
    cannot pass on renders a company-wide answer under a filtered heading, which
    is the failure the whole scoping design exists to prevent -- and unlike a
    403 it is completely silent.
    """

    def erp_widgets(self):
        return [
            (tab, widget)
            for tab in catalog.TABS
            for widget in tab.widgets
            if widget.service != catalog.HRM
        ]

    #: Tabs catalogued in the foundation phase whose ERP endpoints have not been
    #: audited yet, so nobody knows what their parameters are called. They are
    #: listed rather than mapped because guessing the names would produce a map
    #: that looks authoritative and silently filters nothing -- the exact failure
    #: this test exists to catch.
    #:
    #: **Removing a tab from here is part of building it.** The test then demands
    #: a real map, which is the point at which somebody has to go and read the
    #: endpoint. Neither tab is reachable in the UI until then: `renderTab` has no
    #: component for either, so both render "not built yet".
    PARAM_AUDIT_PENDING = set()

    def test_every_built_erp_widget_declares_a_parameter_map(self):
        """
        An ERP widget with filters and no map silently drops them, and renders a
        company-wide answer under a filtered heading. Unlike a 403 that is
        completely invisible, which is why this is asserted rather than reviewed.
        """
        for tab, widget in self.erp_widgets():
            if tab.key in self.PARAM_AUDIT_PENDING:
                continue
            if not (widget.filters or tab.filters):
                continue
            with self.subTest(widget=widget.key):
                self.assertTrue(
                    widget.param_map,
                    f'{widget.key} is served by {widget.service} and names filters, '
                    f'but declares no `param_map`, so they cannot reach the endpoint.',
                )

    def test_the_pending_list_names_only_tabs_that_still_exist(self):
        """
        Keeps the exemption honest. A tab that has been built and mapped, or
        renamed, must not go on sitting in the list quietly exempting nothing --
        or worse, exempting a tab that later reuses the same key.
        """
        keys = {tab.key for tab in catalog.TABS}
        unmapped = {
            tab.key for tab in catalog.TABS
            for widget in tab.widgets
            if widget.service != catalog.HRM and not widget.param_map
            and (widget.filters or tab.filters)
        }

        self.assertTrue(self.PARAM_AUDIT_PENDING <= keys)
        self.assertEqual(
            self.PARAM_AUDIT_PENDING - unmapped, set(),
            'A tab on the pending list now maps all its parameters. Remove it '
            'from PARAM_AUDIT_PENDING so the strict check covers it.',
        )

    #: Reports that genuinely read `ctx.date_range(params, ...)`, by export
    #: label. Read off each report's `build()`, not guessed -- and the point of
    #: keeping the list here is that adding an export forces somebody to go and
    #: look, rather than copying whichever `param_map` was nearest.
    PERIODIC_REPORTS = {
        'Purchase commitment', 'PO status & fulfilment', 'Vendor performance',
        'Spend analysis', 'Price variance',
        # The accounting hub. Each of these was checked against its own
        # `build()` for a `ctx.date_range(params, company)` call rather than
        # inferred from its name -- which is the whole point of this set.
        # Absent deliberately: 'Payables ageing' (takes `as_of` only), 'GR-IR
        # reconciliation' (takes no date at all) and 'P&L comparative' (columns
        # a fiscal year it resolves itself).
        'Trial balance', 'Balance sheet', 'Income statement', 'Voucher pipeline',
        'Statement of changes in equity', 'Financial ratios',
        'Cash flow statement', 'Voucher reversals', 'Voucher sequence audit',
        'General ledger', 'Voucher register', 'Journal line register',
        # The workforce hubs. The ones absent from this list -- employee master,
        # leave balance, leave liability, profile completeness, org structure,
        # approval workload -- read no period at all: a roster and a reporting
        # line are as-at facts, a leave balance is a year snapshot, and a
        # pending approval is a right-now question.
        'Headcount movement', 'Attendance summary', 'Attendance register',
        'Attendance exceptions', 'Leave register',
        # The inventory hub's movement reports, each read off its `build()`.
        # Absent deliberately: stock on hand, valuation, warehouse distribution,
        # dead stock, reorder, batch expiry and ageing are as-at positions.
        'Turnover & days on hand', 'Material consumption', 'Stock movement summary',
        'Goods receipt register', 'QC register', 'ABC analysis',
        # The sales hub. Absent deliberately: open orders, delivered-not-invoiced
        # and AR ageing are as-at positions.
        'Sales register', 'Sales analysis', 'Customer statement', 'Days sales outstanding',
        'Collection effectiveness',
        # The production hub. Absent deliberately: WIP balance is an as-at position.
        'Production output', 'Yield', 'Production order register', 'Cost per unit',
        'Material consumption vs BOM', 'Work-center utilisation', 'Absorption vs actual', 'Plant notional P&L',
    }

    def test_every_export_either_takes_the_period_or_declares_it_dropped(self):
        """
        The bug this locks down was found by clicking Export, not by reading
        code: a tab whose period control said "last 6 months" downloaded a
        report covering the last 90 days, because `date_range` had no entry in
        the export's `param_map` and was dropped on the way out. Neither the
        chart nor the PDF said they disagreed.

        There is no third state. Either the report reads the period -- and the
        map spells it `date_from`/`date_to`, which is how both report engines
        name it -- or it does not, and `dropped_filters` says so and the menu
        warns before the click.
        """
        for tab in catalog.TABS:
            if catalog.DATE_RANGE not in tab.filters:
                continue
            # Same exemption as the parameter map itself: these tabs' endpoints
            # have not been read yet, so a date parameter here would be a guess.
            if tab.key in self.PARAM_AUDIT_PENDING:
                continue
            for widget in tab.widgets:
                for export in widget.exports:
                    with self.subTest(widget=widget.key, export=export.label):
                        target = export.param_map.get(catalog.DATE_RANGE)
                        if target is None:
                            dropped = set(tab.filters) - set(export.param_map)
                            self.assertIn(catalog.DATE_RANGE, dropped)
                        else:
                            self.assertEqual(tuple(target), ('date_from', 'date_to'))

    def test_the_reports_that_read_a_period_are_given_one(self):
        """
        The other half. The invariant above is satisfied by mapping nothing at
        all and declaring everything dropped, which would be honest and useless.
        These are the reports whose `build()` reads a date range, so for them a
        dropped period is a real defect rather than a property of the report.
        """
        seen = set()
        for tab in catalog.TABS:
            for widget in tab.widgets:
                for export in widget.exports:
                    if export.label not in self.PERIODIC_REPORTS:
                        continue
                    seen.add(export.label)
                    with self.subTest(export=export.label):
                        self.assertEqual(
                            tuple(export.param_map.get(catalog.DATE_RANGE) or ()),
                            ('date_from', 'date_to'),
                            f'{export.label} reads a date range but is not given '
                            f'one, so it answers for its own default window.',
                        )
        self.assertEqual(seen, self.PERIODIC_REPORTS,
                         'The list names an export that no longer exists.')

    def test_a_mapped_range_is_not_also_reported_as_dropped(self):
        """
        `dropped_filters` drives a warning on the menu item. Naming a filter the
        export does honour would train the reader to ignore the warning that
        matters.
        """
        self.grant(self.alice, (F.ANALYTICS, F.VIEW),
                   (F.PROCUREMENT_REPORTS, F.VIEW), (F.PROCUREMENT_REPORTS, F.EXPORT))
        context = self.context_for(self.alice)

        tab = next(tab for tab in catalog.TABS if tab.key == 'procurement')
        widget = tab.widgets[0].serialize(context, tab.filters)

        exports = widget['actions']['exports']
        self.assertTrue(exports)
        mapped = 0
        for export in exports:
            with self.subTest(export=export['label']):
                if catalog.DATE_RANGE in export['param_map']:
                    mapped += 1
                    self.assertEqual(
                        export['param_map'][catalog.DATE_RANGE], ['date_from', 'date_to'])
                    self.assertNotIn(catalog.DATE_RANGE, export['dropped_filters'])
                else:
                    # The other direction, which is what makes the warning honest:
                    # a report that ignores the period must SAY it ignores it.
                    self.assertIn(catalog.DATE_RANGE, export['dropped_filters'])
        self.assertTrue(mapped, 'No export on this widget takes the period at all.')

    def test_hrm_widgets_need_no_map(self):
        """
        The map is an ERP concern. Requiring one everywhere would be ceremony,
        and an empty map must keep meaning "already speaks our vocabulary"
        rather than "drops everything".
        """
        for tab in catalog.TABS:
            for widget in tab.widgets:
                if widget.service != catalog.HRM:
                    continue
                with self.subTest(widget=widget.key):
                    self.assertFalse(widget.param_map)

    def test_the_cockpits_ask_for_a_scope(self):
        """
        Five of the six project widgets raise `scope (scope_ref) is required.`
        without one. They are per-project drill-downs, not portfolio tiles, and
        the catalogue has to say so or the tab renders six broken cards.
        """
        projects = next(tab for tab in catalog.TABS if tab.key == 'projects')
        scoped = [w for w in projects.widgets if w.key != 'projects.portfolio_health']

        for widget in scoped:
            with self.subTest(widget=widget.key):
                self.assertEqual(widget.param_map.get(catalog.PROJECT), 'scope_ref')
                self.assertEqual(widget.extra_params.get('scope_level'), 'project')

    def test_portfolio_health_asks_for_a_company(self):
        """It raises `company_id is required.` without one."""
        projects = next(tab for tab in catalog.TABS if tab.key == 'projects')
        widget = next(w for w in projects.widgets if w.key == 'projects.portfolio_health')

        self.assertEqual(widget.param_map.get(catalog.COMPANY), 'company_id')

    def test_a_dropped_filter_is_named_in_the_manifest(self):
        """
        Serialised, not merely known. The client uses it to tell the reader that
        a download or a chart covers a wider population than their filter.
        """
        self.grant(self.alice, (F.ANALYTICS, F.VIEW), (F.PF_DASHBOARD, F.VIEW))
        context = self.context_for(self.alice)

        projects = next(tab for tab in catalog.TABS if tab.key == 'projects')
        widget = next(w for w in projects.widgets if w.key == 'projects.kpis')
        payload = widget.serialize(context, projects.filters)

        self.assertIn('param_map', payload)
        self.assertIn('dropped_filters', payload)
        self.assertEqual(payload['param_map'], {catalog.PROJECT: 'scope_ref'})


class ManifestEndpointTest(WorkspaceTestBase):

    def test_manifest_requires_the_workspace_permission(self):
        response = self.api(self.alice).get(MANIFEST)

        self.assertEqual(response.status_code, 403)

    def test_manifest_lists_only_permitted_tabs(self):
        self.grant(self.alice, (F.ANALYTICS, F.VIEW), (F.REQUISITION, F.VIEW))

        response = self.api(self.alice).get(MANIFEST)

        self.assertEqual(response.status_code, 200, response.data)
        # `analytics:view` carries My Workspace, whose widgets are all
        # self-service; `requisition:view` carries its own tab. Nothing else.
        self.assertEqual(
            {tab['key'] for tab in response.data['tabs']},
            {'workspace', 'requisition'},
        )

    def test_manifest_never_names_a_denied_tab(self):
        """
        Denied tabs are omitted, not returned with a false flag. A flag would
        tell the caller the feature exists and what it is called.
        """
        self.grant(self.alice, (F.ANALYTICS, F.VIEW))

        body = str(self.api(self.alice).get(MANIFEST).data)

        self.assertNotIn(F.STOCK_ANALYTICS, body)
        self.assertNotIn(F.PF_DASHBOARD, body)

    def test_explain_is_gated_on_the_analysis_action(self):
        self.grant(self.alice, (F.ANALYTICS, F.VIEW))

        without = self.api(self.alice).get(MANIFEST, {'explain': '1'})
        self.assertNotIn('denied_tabs', without.data)

        self.grant(self.alice, (F.ANALYTICS, F.ANALYSIS))
        with_analysis = self.api(self.alice).get(MANIFEST, {'explain': '1'})
        self.assertIn('denied_tabs', with_analysis.data)

    def test_scope_block_lists_only_granted_companies(self):
        self.grant(self.alice, (F.ANALYTICS, F.VIEW))

        scope = self.api(self.alice).get(MANIFEST).data['scope']

        self.assertEqual([c['id'] for c in scope['companies']], [self.alpha.id])
        self.assertNotIn('Beta Ltd', str(scope))

    def test_etag_allows_a_conditional_request(self):
        self.grant(self.alice, (F.ANALYTICS, F.VIEW), (F.REQUISITION, F.VIEW))
        client = self.api(self.alice)

        first = client.get(MANIFEST)
        etag = first['ETag']

        again = client.get(MANIFEST, HTTP_IF_NONE_MATCH=etag)

        self.assertEqual(again.status_code, 304)

    def test_two_callers_never_share_an_etag(self):
        """
        The manifest carries WHO YOU ARE, so its ETag must carry it too.

        Every dashboard but the Employee Workspace greets the reader from
        `manifest.user.employee` -- the Workspace reads `me.summary`, which is
        uncached and resolved from `request.user`, which is exactly why it was
        the only page showing the right person.

        The ETag was built from the global permission version, the catalogue
        version, the selected company and the caller's preference timestamp.
        Not one of those varies by user: two colleagues in one company with no
        saved preference produced BYTE-IDENTICAL ETags. The manifest URL is the
        same for everyone, so a browser holding the first user's copy
        revalidated with `If-None-Match`, was told 304 Not Modified, and served
        the first user's name, photo, designation and employee id to the second.
        """
        bob_employee = self.employee(self.alpha, self.alpha_hq)
        bob = self.user('bob', bob_employee)
        for user in (self.alice, bob):
            self.grant(user, (F.ANALYTICS, F.VIEW))

        alice_response = self.api(self.alice).get(MANIFEST)
        bob_response = self.api(bob).get(MANIFEST)

        self.assertNotEqual(
            alice_response['ETag'], bob_response['ETag'],
            'two callers share a cache entry that carries their identity',
        )

    def test_one_callers_etag_does_not_validate_anothers_request(self):
        """The consequence, exercised the way a browser would reach it."""
        bob_employee = self.employee(self.alpha, self.alpha_hq)
        bob = self.user('bob', bob_employee)
        for user in (self.alice, bob):
            self.grant(user, (F.ANALYTICS, F.VIEW))

        alice_etag = self.api(self.alice).get(MANIFEST)['ETag']
        bob_response = self.api(bob).get(MANIFEST, HTTP_IF_NONE_MATCH=alice_etag)

        self.assertEqual(
            bob_response.status_code, 200,
            'the server revalidated one user against another user\'s cached copy',
        )
        self.assertEqual(
            bob_response.data['user']['employee_id'], bob_employee.employee_id,
        )

    def test_the_manifest_is_not_a_shareable_cache_entry(self):
        """
        Belt and braces for anything between the server and the reader.

        A 200 with an `ETag` and no `Cache-Control` is heuristically cacheable,
        and a browser keys its cache by URL -- not by the `Authorization` header
        that is the only thing distinguishing these two requests. The response
        says so explicitly rather than relying on the ETag alone.
        """
        self.grant(self.alice, (F.ANALYTICS, F.VIEW))

        response = self.api(self.alice).get(MANIFEST)

        self.assertIn('private', response['Cache-Control'])
        self.assertIn('Authorization', response.get('Vary', ''))

    def test_ungranted_company_selection_is_forbidden(self):
        self.grant(self.alice, (F.ANALYTICS, F.VIEW))

        response = self.api(self.alice).get(MANIFEST, {'company': self.beta.id})

        self.assertEqual(response.status_code, 403)


class PreferenceTest(WorkspaceTestBase):

    def setUp(self):
        super().setUp()
        self.grant(self.alice, (F.ANALYTICS, F.VIEW), (F.REQUISITION, F.VIEW))
        self.client = self.api(self.alice)

    def test_absent_preferences_are_a_valid_state(self):
        response = self.client.get(PREFERENCES)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['default_tab'], '')
        self.assertFalse(UserDashboardPreference.objects.exists())

    def test_saving_a_default_tab_round_trips(self):
        saved = self.client.put(PREFERENCES, {'default_tab': 'requisition'}, format='json')

        self.assertEqual(saved.status_code, 200, saved.data)
        self.assertEqual(self.client.get(PREFERENCES).data['default_tab'], 'requisition')

    def test_an_unknown_tab_is_rejected(self):
        response = self.client.put(PREFERENCES, {'default_tab': 'nonsense'}, format='json')

        self.assertEqual(response.status_code, 400)

    def test_manifest_honours_the_saved_default(self):
        self.client.put(PREFERENCES, {'default_tab': 'requisition'}, format='json')

        self.assertEqual(self.client.get(MANIFEST).data['default_tab'], 'requisition')

    def test_a_default_the_user_can_no_longer_see_falls_back(self):
        """
        A remembered tab must not strand someone on an empty screen after their
        access changes.
        """
        self.client.put(PREFERENCES, {'default_tab': 'requisition'}, format='json')
        UserRole.objects.filter(user=self.alice).delete()
        self.grant(self.alice, (F.ANALYTICS, F.VIEW), (F.WAREHOUSE_MANAGEMENT, F.VIEW))

        manifest = self.client.get(MANIFEST).data

        self.assertNotEqual(manifest['default_tab'], 'requisition')
        self.assertIn(manifest['default_tab'], {tab['key'] for tab in manifest['tabs']})

    def test_filters_must_be_an_object(self):
        response = self.client.put(PREFERENCES, {'saved_filters': ['nope']}, format='json')

        self.assertEqual(response.status_code, 400)


class ProviderCacheTest(WorkspaceTestBase):
    """
    The cache is keyed by SCOPE, not by user, so two callers with the same grant
    share an entry. That is only safe because permission is checked before the
    cache is read -- these tests pin both halves of that bargain.
    """

    def make_provider(self, **attrs):
        from dashboard.core.provider import AnalyticsProvider

        calls = []

        class _Probe(AnalyticsProvider):
            key = attrs.pop('key', 'test.probe')
            requires = attrs.pop('requires', ((F.ANALYTICS, F.VIEW),))
            cache_ttl = attrs.pop('cache_ttl', 60)
            cache_domains = attrs.pop('cache_domains', (analytics_cache.DOMAIN_EMPLOYEE,))
            per_employee = attrs.pop('per_employee', False)

            def build(self):
                calls.append(1)
                return {'built': len(calls)}

        for name, value in attrs.items():
            setattr(_Probe, name, value)
        return _Probe, calls

    def test_a_second_call_is_served_from_cache(self):
        provider, calls = self.make_provider(key='test.hit')
        context = self.context_for(self.alice)

        first = provider(context).run()
        second = provider(context).run()

        self.assertEqual(first['cache'], 'miss')
        self.assertEqual(second['cache'], 'hit')
        self.assertEqual(len(calls), 1)

    def test_a_cache_hit_reports_when_the_data_was_built(self):
        """
        Not when the response was sent. Reporting `now` on a hit tells the
        client a nine-minute-old number is current, which is the one thing this
        field exists to prevent.
        """
        provider, _ = self.make_provider(key='test.computed-at')
        context = self.context_for(self.alice)

        first = provider(context).run()
        second = provider(context).run()

        self.assertEqual(first['computed_at'], second['computed_at'])

    def test_refresh_bypasses_and_repopulates(self):
        provider, calls = self.make_provider(key='test.refresh')

        provider(self.context_for(self.alice)).run()
        bypassed = provider(self.context_for(self.alice, refresh='true')).run()
        after = provider(self.context_for(self.alice)).run()

        self.assertEqual(bypassed['cache'], 'bypass')
        self.assertEqual(len(calls), 2)
        # The caller who paid for the recomputation leaves it for the next one.
        self.assertEqual(after['cache'], 'hit')
        self.assertEqual(after['data'], bypassed['data'])

    def test_a_domain_write_invalidates(self):
        provider, calls = self.make_provider(key='test.domain')
        context = self.context_for(self.alice)

        provider(context).run()
        analytics_cache.bump_domain(analytics_cache.DOMAIN_EMPLOYEE)
        again = provider(context).run()

        self.assertEqual(again['cache'], 'miss')
        self.assertEqual(len(calls), 2)

    def test_different_grants_never_share_a_cache_entry(self):
        """
        The property that makes scope-keying safe. Two users whose grants differ
        must not be able to read each other's numbers out of the cache.
        """
        self.extend_scope(self.alice, companies=[self.beta], locations=[self.beta_hq])
        bob = self.user('bob', self.employee(self.beta, self.beta_hq))

        provider, _ = self.make_provider(key='test.scope')
        alice_key = provider(self.context_for(self.alice)).cache_key()
        bob_key = provider(self.context_for(bob)).cache_key()

        self.assertNotEqual(alice_key, bob_key)

    def test_identical_grants_do_share_a_cache_entry(self):
        """The other half: the cache is O(scopes), not O(users)."""
        twin = self.user('twin', self.employee(self.alpha, self.alpha_hq))

        provider, _ = self.make_provider(key='test.share')

        self.assertEqual(
            provider(self.context_for(self.alice)).cache_key(),
            provider(self.context_for(twin)).cache_key(),
        )

    def test_a_different_window_is_a_different_entry(self):
        provider, _ = self.make_provider(key='test.window')

        march = provider(self.context_for(
            self.alice, date_from='2026-03-01', date_to='2026-03-31')).cache_key()
        april = provider(self.context_for(
            self.alice, date_from='2026-04-01', date_to='2026-04-30')).cache_key()

        self.assertNotEqual(march, april)

    def test_a_per_employee_provider_may_not_declare_a_ttl(self):
        """
        Caught at construction, not at review time. A scope-keyed cache would
        serve one employee's own payslip figures to their colleague.
        """
        from dashboard.core.provider import ImproperlyConfiguredProvider

        provider, _ = self.make_provider(key='test.mine', per_employee=True, cache_ttl=60)

        with self.assertRaises(ImproperlyConfiguredProvider):
            provider(self.context_for(self.alice))

    def test_a_per_employee_provider_with_no_ttl_is_fine(self):
        provider, calls = self.make_provider(
            key='test.mine-ok', per_employee=True, cache_ttl=None,
        )
        context = self.context_for(self.alice)

        provider(context).run()
        second = provider(context).run()

        self.assertEqual(second['cache'], 'miss')
        self.assertEqual(len(calls), 2)

    def test_an_unexpected_failure_is_not_reported_verbatim(self):
        """
        Bug 12: all six legacy actions returned `str(e)` to the client with a
        500, handing out model names and SQL fragments.
        """
        from dashboard.core.errors import ProviderError

        provider, _ = self.make_provider(key='test.boom')

        def explode(self):
            raise RuntimeError('SELECT secret_column FROM hidden_table')

        provider.build = explode

        with self.assertRaises(ProviderError) as caught:
            provider(self.context_for(self.alice)).run()

        self.assertNotIn('secret_column', str(caught.exception.detail))
