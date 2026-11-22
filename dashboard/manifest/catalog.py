"""
The dashboard catalogue: which tabs exist, which widgets they hold, and what
each one needs to be visible.

This is plain data. Adding a widget is one `Widget(...)`; adding a tab is one
`Tab(...)`. Nothing here queries anything -- `serialize()` filters the structure
against a caller's permissions and returns what they may see.

Two properties matter more than the contents:

  * A widget names EITHER a local `provider` (served by this app) or a bare
    `endpoint` on another service. ERP already has good, permission-gated
    dashboard endpoints; the catalogue points at them rather than proxying or
    reimplementing them, so there is no second copy of the inventory valuation
    rule to drift.

  * `requires` on a widget is the same tuple the provider declares, and
    `validate()` asserts it. If they could differ, the manifest would either
    offer a widget the endpoint refuses (a broken tile) or hide one it would
    have served (an invisible feature). Both have happened in this codebase.

Tabs and widgets the caller cannot see are omitted entirely -- not returned with
a `permitted: false` flag. A flag would tell them the feature exists and what it
is called, which is exactly the inference the location rules are meant to
prevent.
"""
from dataclasses import dataclass, field

from dashboard.core import features as F

# Bumped whenever this file changes shape. Combined with the permission version
# into the manifest ETag, so a catalogue edit invalidates every client's copy
# without touching the permission counter.
CATALOG_VERSION = 20

HRM = 'hrm'
ERP = 'erp'


@dataclass(frozen=True)
class Export:
    """
    A download offered by a widget.

    Always points at an existing `report_engine` report. The dashboard generates
    no files of its own: the report already enforces its own `<domain>-reports`
    x `export` permission and re-resolves company/location scope from the same
    helpers the dashboard uses, so an export cannot return a wider population
    than the chart above it.

    `feature`/`action` are the REPORT's, not the tab's -- export permission is
    separate from view permission, and a user may hold one without the other.
    """

    label: str
    service: str
    path: str
    feature: str
    action: str = F.EXPORT
    formats: tuple = ('pdf', 'excel')
    # Dashboard filter name -> report filter name. Anything the report cannot
    # accept is dropped, and `dropped_filters` says so in the manifest, so the
    # user is never handed a report covering a different population silently.
    #
    # A value may be a TUPLE of names, for a control that expands into several
    # report parameters. `date_range` is the case and the reason this exists:
    # it is one control on screen and two parameters on the wire, and while it
    # had no entry here the tab's chosen period was dropped on the way to the
    # report, which quietly answered for its own default window instead --
    # a 90-day commitment report downloaded from under a 6-month chart, with
    # nothing on either saying they disagreed. The client reads the filter's
    # value as `{from, to}` and pairs it up positionally.
    param_map: dict = field(default_factory=dict)

    def serialize(self, dropped):
        return {
            'label': self.label,
            'service': self.service,
            'path': self.path,
            'formats': list(self.formats),
            'param_map': {
                name: list(target) if isinstance(target, tuple) else target
                for name, target in self.param_map.items()
            },
            'dropped_filters': sorted(dropped),
        }


@dataclass(frozen=True)
class Widget:
    """One data-backed tile, chart, table or panel."""

    key: str
    label: str
    # 'cards' | 'chart' | 'table' | 'attention' | 'approvals' | 'graph' | 'calendar'
    kind: str
    requires: tuple
    service: str = HRM
    # Set for widgets this app serves. `None` for a reused endpoint on ERP.
    provider: str = None
    endpoint: str = None
    description: str = ''
    refresh_seconds: int = 300
    # Filters this widget actually honours, a subset of its tab's.
    filters: tuple = ()
    exports: tuple = ()
    # Relative frontend path this widget's numbers drill into.
    drilldown: str = None
    order: int = 100

    # Dashboard filter name -> the parameter name the widget's OWN endpoint
    # wants. Empty means "the endpoint speaks the dashboard's vocabulary", which
    # is true of every provider in this app and of almost nothing on ERP.
    #
    # This exists because the two services do not agree on either the names or
    # the values. The P&F cockpit takes `scope_level`/`scope_ref`, not
    # `project`; it takes `company_id`, not `company`. And the VALUE differs
    # too: HRM's `Company` has an integer primary key while ERP's
    # `CompanyModelSnapShot` has a UUID one, so HRM's `company=1` is not a
    # narrower filter on ERP, it is a 400. Any widget whose `service` is not
    # HRM must have its company and location VALUES translated through ERP's
    # `/api/analytics/scope/` before the call; the client does that once and
    # reuses it. A filter named here but absent from the map is dropped, and
    # `dropped_filters` says so, so a widget never renders a company-wide
    # answer under a filtered heading.
    param_map: dict = field(default_factory=dict)

    # Fixed query parameters this widget always sends, independent of any
    # filter. `scope_level=project` is the case: it is not something the user
    # chooses, it is what the chosen identifier means.
    extra_params: dict = field(default_factory=dict)

    # Set on a widget that points at an endpoint THIS app already serves through
    # its own viewset rather than through an analytics provider. The value is a
    # short note naming what gates it, and it is required rather than optional:
    # without it, `provider=None` on a local widget is indistinguishable from
    # somebody forgetting to write the provider, which is exactly the omission
    # `validate()` exists to catch.
    reuses: str = ''

    def serialize(self, context, tab_filters):
        exports = []
        for export in self.exports:
            # Export permission is the REPORT's, not the tab's. Someone may hold
            # `hr-dashboard:view` and not `payroll-reports:export`, and the
            # download button must disappear for them rather than 403 on click.
            if not context.has(export.feature, export.action):
                continue
            exports.append(
                export.serialize(dropped=set(tab_filters) - set(export.param_map))
            )
        own_filters = list(self.filters or tab_filters)
        # Only meaningful when a map exists: an empty map means the endpoint
        # already speaks the dashboard's vocabulary, not that every filter is
        # dropped.
        dropped_params = (
            sorted(set(own_filters) - set(self.param_map)) if self.param_map else []
        )
        return {
            'key': self.key,
            'label': self.label,
            'kind': self.kind,
            'service': self.service,
            'provider': self.provider,
            'endpoint': self.endpoint,
            'description': self.description,
            'refresh_seconds': self.refresh_seconds,
            'filters': own_filters,
            'param_map': dict(self.param_map),
            'extra_params': dict(self.extra_params),
            'dropped_filters': dropped_params,
            'drilldown': self.drilldown,
            'order': self.order,
            'reuses': self.reuses,
            'actions': {'exports': exports},
        }


@dataclass(frozen=True)
class Tab:
    key: str
    label: str
    icon: str
    service: str
    widgets: tuple
    filters: tuple = ()
    description: str = ''
    order: int = 100
    default: bool = False

    def visible_widgets(self, context):
        return tuple(w for w in self.widgets if context.has_any(w.requires))


# ---------------------------------------------------------------------------
# Filter vocabulary. The frontend renders a control per name; the backend parses
# the same names in `core/params.py`.

COMPANY = 'company'
LOCATION = 'location'
DEPARTMENT = 'department'
DATE_RANGE = 'date_range'
GRANULARITY = 'granularity'
PROJECT = 'project'
WAREHOUSE = 'warehouse'
CATEGORY = 'category'
STATUS = 'status'
PAY_PERIOD = 'pay_period'


# ---------------------------------------------------------------------------
# Tabs.
#
# Widgets are added to a tab as its phase lands. A tab whose widget list is
# empty, or all of whose widgets the caller lacks, is simply not emitted -- so a
# half-built tab is invisible rather than broken.

WORKSPACE = Tab(
    key='workspace',
    label='Employee Workspace',
    icon='solar:user-id-broken',
    service=HRM,
    order=10,
    default=True,
    description='Your attendance, leave, pay and the things waiting on you.',
    # No TAB-level filters, deliberately, and this is the only tab with none.
    #
    # A tab's `filters` are what the SHELL draws above the page as a scope bar.
    # This page needs no scope bar: its population is one person, so company,
    # location and department have nothing to narrow, and the period is already
    # owned by the section that uses it -- `AttendanceSection` renders its own
    # `RangeControl` in its header, beside the charts the range changes. Naming
    # `date_range` here put a second, identical control at the top of the page,
    # detached from anything it visibly affected, and imported the HR dashboard's
    # chrome onto an employee's personal workspace.
    #
    # The widgets below still declare `date_range` individually: that is what
    # tells the client which query parameters they honour and which filters an
    # export carries, and it is unrelated to what the shell draws.
    filters=(),
    widgets=(
        Widget(
            key='me.summary',
            label='My month',
            kind='cards',
            provider='me.summary',
            endpoint='/api/dashboard/me/summary/',
            requires=((F.ANALYTICS, F.VIEW),),
            description='Attendance, leave balance, last pay and what you still owe.',
            # Never cached server-side, so a short client refresh is cheap and a
            # long one only means the tiles lag a punch-in.
            refresh_seconds=120,
            filters=(DATE_RANGE,),
            order=10,
        ),
        Widget(
            key='me.requests',
            label='My requests',
            kind='table',
            provider='me.requests',
            endpoint='/api/dashboard/me/requests/',
            requires=((F.ANALYTICS, F.VIEW),),
            description='What you have submitted that somebody else still has to act on.',
            refresh_seconds=120,
            filters=(),
            order=20,
        ),
        Widget(
            key='me.attendance',
            label='My attendance',
            kind='chart',
            provider='me.attendance',
            endpoint='/api/dashboard/me/attendance/',
            requires=((F.ANALYTICS, F.VIEW),),
            description='Your attendance day by day, with punctuality and hours, '
                        'over any range you choose.',
            # Uncached server-side like every self-service provider, so a short
            # client poll is cheap and keeps the day's punches current.
            refresh_seconds=120,
            filters=(DATE_RANGE,),
            drilldown='/attendance/record-attendance',
            order=15,
        ),
        Widget(
            key='me.leave',
            label='My leave',
            kind='chart',
            provider='me.leave',
            endpoint='/api/dashboard/me/leave/',
            requires=((F.ANALYTICS, F.VIEW),),
            description='Your balance per policy, how you have used it, and what '
                        'is booked next.',
            refresh_seconds=300,
            filters=(),
            drilldown='/leave-management/my-leave-requests',
            order=25,
        ),
        Widget(
            key='me.pay_forecast',
            label='My pay estimate',
            kind='cards',
            provider='me.pay_forecast',
            endpoint='/api/dashboard/me/pay-forecast/',
            requires=((F.ANALYTICS, F.VIEW),),
            description='What this period is on course to pay, from your '
                        'attendance rules, and what will be recovered from it.',
            refresh_seconds=300,
            filters=(),
            order=28,
        ),
        Widget(
            key='me.payroll_export',
            label='My payroll statement',
            kind='table',
            # Not a `report_engine` report, so it cannot go through `Export`:
            # this is a direct file endpoint that resolves the employee from
            # `request.user` and is already gated `analytics:view`, which is why
            # an employee can download their own statement and nobody else's.
            reuses='payroll-runs/export-my-payroll-doc/, gated analytics:view '
                   'and self-scoped from request.user',
            endpoint='/api/service_payroll/payroll-runs/export-my-payroll-doc/',
            requires=((F.ANALYTICS, F.VIEW),),
            description='Download your own payroll statement as a PDF, for any '
                        'pay period you have one for.',
            refresh_seconds=0,
            filters=(),
            order=29,
        ),
        Widget(
            key='me.payslips',
            label='My pay periods',
            kind='table',
            provider='me.payslips',
            endpoint='/api/dashboard/me/payslips/',
            requires=((F.ANALYTICS, F.VIEW),),
            description='The pay periods you have a statement for, so the '
                        'download beside them can offer a choice instead of '
                        'assuming the period being worked right now.',
            refresh_seconds=0,
            filters=(),
            order=29,
        ),
        Widget(
            key='me.calendar',
            label='My calendar',
            kind='calendar',
            provider='me.calendar',
            endpoint='/api/dashboard/me/calendar/',
            requires=((F.ANALYTICS, F.VIEW),),
            description='Attendance, leave, holidays, pay and recoveries, by date.',
            refresh_seconds=300,
            filters=(DATE_RANGE,),
            order=30,
        ),
        # `me.attendance_report` was here, pointing at
        # `attendance-records/my-monthly-report/`. It is gone rather than kept
        # beside `me.attendance`, because that endpoint answers only for a whole
        # `YYYY-MM` and the section that replaced it answers for any range --
        # so offering both would put two tables on the tab that disagree
        # whenever the reader picks a window that is not exactly one month.
        # The day-by-day detail it provided is now inside `me.attendance`.
        Widget(
            key='me.org_graph',
            label='My reporting line',
            kind='graph',
            provider='me.org_graph',
            endpoint='/api/dashboard/me/org-graph/',
            requires=((F.ANALYTICS, F.VIEW),),
            description='Who you report to and who reports to you.',
            refresh_seconds=900,
            filters=(),
            order=40,
        ),
    ),
)

# The workforce report hubs all read their filters through `AnalyticsContext`,
# the same value object the dashboard providers are built from -- so they take
# the dashboard's own parameter names and the map is nearly an identity. The one
# translation is `company`, which the hub's own filter panel spells `company_id`;
# the context accepts either, and `company_id` is used here so a manifest URL and
# a hub URL are the same URL.
#
# A report that reads no period is given no period and declares `date_range`
# dropped, rather than being handed one it would silently ignore. Which reports
# those are was read off each `build()`, not guessed.
WORKFORCE_SCOPE = {COMPANY: 'company_id', LOCATION: 'location', DEPARTMENT: 'department'}
WORKFORCE_PERIOD_PARAMS = {**WORKFORCE_SCOPE, DATE_RANGE: ('date_from', 'date_to')}

ATTENDANCE_REPORT_BASE = '/api/service_attendance/reports/'
LEAVE_REPORT_BASE = '/api/service_leave_management/reports/'
EMPLOYEE_REPORT_BASE = '/api/employee/reports/'
APPROVAL_REPORT_BASE = '/api/dashboard/reports/'


HR = Tab(
    key='hr',
    label='HR Analytics',
    icon='solar:users-group-two-rounded-broken',
    service=HRM,
    order=20,
    description='Workforce health, attendance, leave and data quality.',
    filters=(COMPANY, LOCATION, DEPARTMENT, DATE_RANGE, GRANULARITY),
    widgets=(
        Widget(
            key='hr.workforce_summary',
            label='Workforce',
            kind='cards',
            provider='hr.workforce_summary',
            endpoint='/api/dashboard/hr/workforce/summary/',
            requires=((F.HR_DASHBOARD, F.VIEW),),
            description='Headcount, joiners and leavers for the period.',
            refresh_seconds=900,
            filters=(COMPANY, LOCATION, DEPARTMENT, DATE_RANGE),
            drilldown='/employees',
            order=10,
            exports=(
                Export(
                    label='Employee master',
                    service=HRM,
                    path=EMPLOYEE_REPORT_BASE + 'employee-master/',
                    feature=F.EMPLOYEE_REPORTS,
                    # A roster is an as-at document, not a period one.
                    param_map=WORKFORCE_SCOPE,
                ),
                Export(
                    label='Headcount movement',
                    service=HRM,
                    path=EMPLOYEE_REPORT_BASE + 'headcount-movement/',
                    feature=F.EMPLOYEE_REPORTS,
                    param_map=WORKFORCE_PERIOD_PARAMS,
                ),
            ),
        ),
        Widget(
            key='hr.headcount_series',
            label='Headcount over time',
            kind='chart',
            provider='hr.headcount_series',
            endpoint='/api/dashboard/hr/workforce/series/',
            requires=((F.HR_DASHBOARD, F.VIEW),),
            description='Headcount at each point in the period, with the joiners '
                        'and leavers that moved it. Rebuilt from dates, because '
                        'nothing in this schema records a headcount history.',
            refresh_seconds=900,
            filters=(COMPANY, LOCATION, DEPARTMENT, DATE_RANGE, GRANULARITY),
            drilldown='/employees',
            order=15,
            exports=(
                Export(
                    label='Headcount movement',
                    service=HRM,
                    path=EMPLOYEE_REPORT_BASE + 'headcount-movement/',
                    feature=F.EMPLOYEE_REPORTS,
                    param_map=WORKFORCE_PERIOD_PARAMS,
                ),
            ),
        ),
        Widget(
            key='hr.attendance_summary',
            label='Attendance health',
            kind='cards',
            provider='hr.attendance_summary',
            endpoint='/api/dashboard/hr/attendance/summary/',
            requires=((F.HR_DASHBOARD, F.VIEW),),
            description='Rate over days actually owed, with the gaps named.',
            refresh_seconds=300,
            filters=(COMPANY, LOCATION, DEPARTMENT, DATE_RANGE),
            drilldown='/attendance/attendance-records',
            order=20,
            exports=(
                Export(
                    label='Attendance summary',
                    service=HRM,
                    path=ATTENDANCE_REPORT_BASE + 'attendance-summary/',
                    feature=F.ATTENDANCE_REPORTS,
                    param_map=WORKFORCE_PERIOD_PARAMS,
                ),
                Export(
                    label='Attendance register',
                    service=HRM,
                    path=ATTENDANCE_REPORT_BASE + 'attendance-register/',
                    feature=F.ATTENDANCE_REPORTS,
                    param_map=WORKFORCE_PERIOD_PARAMS,
                ),
            ),
        ),
        Widget(
            key='hr.attendance_series',
            label='Attendance trend',
            kind='chart',
            provider='hr.attendance_series',
            endpoint='/api/dashboard/hr/attendance/series/',
            requires=((F.HR_DASHBOARD, F.VIEW),),
            refresh_seconds=600,
            filters=(COMPANY, LOCATION, DEPARTMENT, DATE_RANGE, GRANULARITY),
            order=30,
        ),
        Widget(
            key='hr.attendance_breakdown',
            label='Attendance by group',
            kind='chart',
            provider='hr.attendance_breakdown',
            endpoint='/api/dashboard/hr/attendance/breakdown/',
            requires=((F.HR_DASHBOARD, F.VIEW),),
            description='Worst-performing departments or locations first.',
            refresh_seconds=600,
            filters=(COMPANY, LOCATION, DEPARTMENT, DATE_RANGE),
            order=40,
            exports=(
                Export(
                    label='Attendance exceptions',
                    service=HRM,
                    path=ATTENDANCE_REPORT_BASE + 'attendance-exception/',
                    feature=F.ATTENDANCE_REPORTS,
                    param_map=WORKFORCE_PERIOD_PARAMS,
                ),
            ),
        ),
        Widget(
            key='hr.leave_summary',
            label='Who is off',
            kind='attention',
            provider='hr.leave_summary',
            endpoint='/api/dashboard/hr/leave/summary/',
            requires=((F.HR_DASHBOARD, F.VIEW),),
            description='On leave now, returning soon, and awaiting a decision.',
            refresh_seconds=300,
            filters=(COMPANY, LOCATION, DEPARTMENT),
            drilldown='/leave-management/leave-request',
            order=50,
            exports=(
                Export(
                    label='Leave register',
                    service=HRM,
                    path=LEAVE_REPORT_BASE + 'leave-register/',
                    feature=F.LEAVE_REPORTS,
                    param_map=WORKFORCE_PERIOD_PARAMS,
                ),
                Export(
                    label='Leave balance',
                    service=HRM,
                    path=LEAVE_REPORT_BASE + 'leave-balance/',
                    feature=F.LEAVE_REPORTS,
                    # A balance is a year snapshot; the tab's period does not
                    # narrow it and is declared dropped rather than sent.
                    param_map=WORKFORCE_SCOPE,
                ),
                Export(
                    label='Leave liability',
                    service=HRM,
                    path=LEAVE_REPORT_BASE + 'leave-liability/',
                    feature=F.LEAVE_REPORTS,
                    param_map=WORKFORCE_SCOPE,
                ),
            ),
        ),
        Widget(
            key='hr.workforce_breakdown',
            label='Workforce composition',
            kind='chart',
            provider='hr.workforce_breakdown',
            endpoint='/api/dashboard/hr/workforce/breakdown/',
            requires=((F.HR_DASHBOARD, F.VIEW),),
            refresh_seconds=900,
            filters=(COMPANY, LOCATION, DEPARTMENT),
            order=60,
            exports=(
                Export(
                    label='Employee roster',
                    service=HRM,
                    path=EMPLOYEE_REPORT_BASE + 'employee-master/',
                    feature=F.EMPLOYEE_REPORTS,
                    param_map=WORKFORCE_SCOPE,
                ),
            ),
        ),
        Widget(
            key='hr.data_quality',
            label='Records needing attention',
            kind='attention',
            provider='hr.data_quality',
            endpoint='/api/dashboard/hr/data-quality/',
            requires=((F.HR_DASHBOARD, F.VIEW),),
            description='Gaps that will break payroll, attendance or reporting later.',
            refresh_seconds=900,
            filters=(COMPANY, LOCATION, DEPARTMENT),
            drilldown='/employees',
            order=70,
            exports=(
                Export(
                    label='Profile completeness',
                    service=HRM,
                    path=EMPLOYEE_REPORT_BASE + 'profile-completeness/',
                    feature=F.EMPLOYEE_REPORTS,
                    param_map=WORKFORCE_SCOPE,
                ),
                Export(
                    label='Approval workload',
                    service=HRM,
                    path=APPROVAL_REPORT_BASE + 'approval-workload/',
                    feature=F.APPROVAL_REPORTS,
                    # Pending approvals are a right-now question; a period would
                    # narrow nothing.
                    param_map=WORKFORCE_SCOPE,
                ),
            ),
        ),
        Widget(
            key='hr.hierarchy',
            label='Reporting structure',
            kind='graph',
            provider='hr.hierarchy',
            endpoint='/api/dashboard/hr/hierarchy/',
            requires=((F.HR_DASHBOARD, F.VIEW),),
            description='Company-wide and department-wise reporting lines.',
            refresh_seconds=900,
            filters=(COMPANY, LOCATION, DEPARTMENT),
            drilldown='/employees/employee-hierarchy',
            order=80,
            exports=(
                Export(
                    label='Org structure',
                    service=HRM,
                    path=EMPLOYEE_REPORT_BASE + 'org-structure/',
                    feature=F.EMPLOYEE_REPORTS,
                    param_map=WORKFORCE_SCOPE,
                ),
            ),
        ),
    ),
)

# Every payroll widget accepts either feature, and the reason is in
# `PayrollProvider`: `payroll-reports` is the analyst who reads payroll and
# `payroll-run-management` is the operator who produces it, and gating on the
# report feature alone would blank the tab for the person who runs it.
PAYROLL_VIEWERS = ((F.PAYROLL_REPORTS, F.VIEW), (F.PAYROLL_RUN_MANAGEMENT, F.VIEW))

# The payroll reports resolve their population from a pay period or a payroll
# run and accept no location or department parameter, so those two dashboard
# filters are dropped from every export here. That is not a gap to paper over --
# `dropped_filters` carries it to the client so a location-filtered reader is
# told the download covers the whole company rather than discovering it in the
# PDF.
PAYROLL_EXPORT_PARAMS = {COMPANY: 'company_id', PAY_PERIOD: 'pay_period_id'}

# The two RUN-level payroll reports take a `payroll_run_id` (and, for the
# comparison, a second one) instead of a pay period, so no dashboard filter maps
# to their required parameter and this map carries only the company. Every other
# filter lands in `dropped_filters`, which is exactly right and is why they were
# previously left out of the catalogue altogether: a period-level widget has no
# single run to name, so offering them there produced a guaranteed 400.
#
# They are offered now because two widgets DO name a run. The disbursement panel
# lists runs one per row, and the comparison band resolves each side to a single
# run when the period holds only one -- so in both cases the id is supplied by the
# band from data the user is looking at, not guessed from a filter. The permission
# is unchanged and still the report's own: `Export.serialize` drops these before
# the manifest is sent for anybody without `payroll-reports:export`.
PAYROLL_RUN_EXPORT_PARAMS = {COMPANY: 'company_id'}

PAYROLL = Tab(
    key='payroll',
    label='Payroll',
    icon='solar:wallet-money-broken',
    service=HRM,
    order=30,
    description='Pay periods, deductions, exceptions and forecast.',
    filters=(COMPANY, LOCATION, DEPARTMENT, PAY_PERIOD),
    widgets=(
        Widget(
            key='payroll.summary',
            label='This pay period',
            kind='cards',
            provider='payroll.summary',
            endpoint='/api/dashboard/payroll/summary/',
            requires=PAYROLL_VIEWERS,
            description='Cost, disbursement and who is missing from the run.',
            refresh_seconds=120,
            filters=(COMPANY, LOCATION, DEPARTMENT, PAY_PERIOD),
            drilldown='/payroll/payroll-runs',
            order=10,
            exports=(
                Export(
                    label='Pay period report',
                    service=HRM,
                    path='/api/service_payroll/payroll/reports/payroll-pay-period/',
                    feature=F.PAYROLL_REPORTS,
                    param_map=PAYROLL_EXPORT_PARAMS,
                ),
                Export(
                    label='Location summary',
                    service=HRM,
                    path='/api/service_payroll/payroll/reports/payroll-location-summary/',
                    feature=F.PAYROLL_REPORTS,
                    param_map=PAYROLL_EXPORT_PARAMS,
                ),
            ),
        ),
        Widget(
            key='payroll.exceptions',
            label='Payroll exceptions',
            kind='attention',
            provider='payroll.exceptions',
            endpoint='/api/dashboard/payroll/exceptions/',
            requires=PAYROLL_VIEWERS,
            description=(
                'Postings ERP rejected, runs that have stopped moving, salaries '
                'past their payment date and employees with no record.'
            ),
            refresh_seconds=120,
            filters=(COMPANY, LOCATION, DEPARTMENT, PAY_PERIOD),
            drilldown='/payroll/payroll-runs',
            order=20,
            exports=(
                Export(
                    label='Disbursement report',
                    service=HRM,
                    path='/api/service_payroll/payroll/reports/payroll-disbursement/',
                    feature=F.PAYROLL_REPORTS,
                    param_map=PAYROLL_EXPORT_PARAMS,
                ),
            ),
        ),
        Widget(
            key='payroll.periods',
            label='Cost over time',
            kind='chart',
            provider='payroll.periods',
            endpoint='/api/dashboard/payroll/periods/',
            requires=PAYROLL_VIEWERS,
            description='The last twelve periods, and how much of each was paid.',
            refresh_seconds=600,
            filters=(COMPANY, LOCATION, DEPARTMENT),
            order=30,
        ),
        Widget(
            key='payroll.deductions',
            label='Where the money went',
            kind='chart',
            provider='payroll.deductions',
            endpoint='/api/dashboard/payroll/deductions/',
            requires=PAYROLL_VIEWERS,
            description=(
                'Deduction families in the order payroll applies them -- the '
                'last one is what goes short when a salary cannot cover it all.'
            ),
            refresh_seconds=900,
            filters=(COMPANY, LOCATION, DEPARTMENT, PAY_PERIOD),
            order=40,
            exports=(
                Export(
                    label='Deduction summary',
                    service=HRM,
                    path='/api/service_payroll/payroll/reports/payroll-deduction-summary/',
                    feature=F.PAYROLL_REPORTS,
                    param_map=PAYROLL_EXPORT_PARAMS,
                ),
                Export(
                    label='Tax summary',
                    service=HRM,
                    path='/api/service_payroll/payroll/reports/payroll-tax-summary/',
                    feature=F.PAYROLL_REPORTS,
                    param_map=PAYROLL_EXPORT_PARAMS,
                ),
            ),
        ),
        Widget(
            key='payroll.forecast',
            label='Next period',
            kind='cards',
            provider='payroll.forecast',
            endpoint='/api/dashboard/payroll/forecast/',
            requires=PAYROLL_VIEWERS,
            description=(
                'An estimate from the last settled period, with everything it '
                'does not model named on the response.'
            ),
            refresh_seconds=900,
            filters=(COMPANY, LOCATION, DEPARTMENT),
            order=50,
        ),
        Widget(
            key='payroll.comparison',
            label='Period comparison',
            kind='chart',
            provider='payroll.comparison',
            endpoint='/api/dashboard/payroll/comparison/',
            requires=PAYROLL_VIEWERS,
            description=(
                'Two pay periods side by side: what moved, which deduction family '
                'moved it, and the joiners, leavers and pay changes that account '
                'for the difference.'
            ),
            # A closed period against another closed period cannot change, so this
            # is the least volatile widget on the tab.
            refresh_seconds=900,
            filters=(COMPANY, LOCATION, DEPARTMENT, PAY_PERIOD),
            order=60,
            exports=(
                Export(
                    label='Payroll comparison',
                    service=HRM,
                    path='/api/service_payroll/payroll/reports/payroll-comparison/',
                    feature=F.PAYROLL_REPORTS,
                    # The band supplies `payroll_run_id` and `compare_run_id`, and
                    # only offers this when both sides resolved to a single run --
                    # the report compares runs, and a period holding two of them has
                    # no single id to send.
                    param_map=PAYROLL_RUN_EXPORT_PARAMS,
                ),
            ),
        ),
        # Gated on `mark-as-pay`, not on either viewing feature. This is the one
        # payroll widget whose audience is narrower than the tab's: it is a work
        # queue for the people who move the money, and the manifest omits it
        # entirely for everybody else rather than rendering it read-only.
        Widget(
            key='payroll.disbursement',
            label='Disbursement',
            kind='table',
            provider='payroll.disbursement',
            endpoint='/api/dashboard/payroll/disbursement/',
            requires=((F.PAYROLL_RUN_MANAGEMENT, F.MARK_AS_PAY),),
            description=(
                'Run by run: who has been paid, what is still outstanding, and '
                'whether the posting reached the ledger.'
            ),
            refresh_seconds=120,
            filters=(COMPANY, LOCATION, DEPARTMENT, PAY_PERIOD),
            drilldown='/payroll/payroll-run-management',
            order=15,
            exports=(
                Export(
                    label='Disbursement report',
                    service=HRM,
                    path='/api/service_payroll/payroll/reports/payroll-disbursement/',
                    feature=F.PAYROLL_REPORTS,
                    param_map=PAYROLL_EXPORT_PARAMS,
                ),
                Export(
                    label='Bank advice register',
                    service=HRM,
                    path='/api/service_payroll/payroll/reports/bank-advice-register/',
                    feature=F.PAYROLL_REPORTS,
                    param_map=PAYROLL_EXPORT_PARAMS,
                ),
                Export(
                    label='Payroll register (one run)',
                    service=HRM,
                    path='/api/service_payroll/payroll/reports/payroll-register/',
                    feature=F.PAYROLL_REPORTS,
                    # Downloaded from a run's own row, which is where the
                    # `payroll_run_id` it requires comes from.
                    param_map=PAYROLL_RUN_EXPORT_PARAMS,
                ),
            ),
        ),
    ),
)

# The five per-scope cockpits below all resolve ONE project, program or
# portfolio; they are drill-downs, not portfolio-wide tiles. `_scope_params`
# raises "scope (scope_ref) is required." when none is given, so every one of
# them 400s unless the tab supplies a project. That is why `PROJECT` is in each
# widget's filters and mapped to `scope_ref`, and why `scope_level` is a fixed
# parameter rather than a filter: the user picks a project, and `project` is
# what that identifier means.
COCKPIT_SCOPE = {PROJECT: 'scope_ref'}
COCKPIT_LEVEL = {'scope_level': 'project'}

PROJECTS = Tab(
    key='projects',
    label='Project Management',
    icon='solar:diagram-up-broken',
    service=ERP,
    order=40,
    description='Portfolio health, schedule and cost performance, forecast.',
    filters=(COMPANY, PROJECT),
    widgets=(
        Widget(
            key='projects.portfolio_health',
            label='Portfolio health',
            kind='cards',
            service=ERP,
            endpoint='/api/project-management/dashboard/cockpit/portfolio-health/',
            requires=((F.PF_DASHBOARD, F.VIEW),),
            description='Composite RAG across every portfolio in this company.',
            refresh_seconds=300,
            filters=(COMPANY,),
            # `company_id` is required here -- the endpoint raises without it --
            # and the value must be ERP's UUID, not HRM's integer.
            param_map={COMPANY: 'company_id'},
            drilldown='/planning-forecasting/analytics',
            order=10,
        ),
        Widget(
            key='projects.kpis',
            label='Schedule & cost KPIs',
            kind='cards',
            service=ERP,
            endpoint='/api/project-management/dashboard/cockpit/kpis/',
            requires=((F.PF_DASHBOARD, F.VIEW),),
            description='SPI, CPI, EAC and variance from the planning engine.',
            refresh_seconds=300,
            filters=(PROJECT,),
            param_map=COCKPIT_SCOPE,
            extra_params=COCKPIT_LEVEL,
            drilldown='/planning-forecasting/analytics',
            order=20,
        ),
        Widget(
            key='projects.financial',
            label='Budget vs actual',
            kind='chart',
            service=ERP,
            endpoint='/api/project-management/dashboard/cockpit/financial/',
            requires=((F.PF_DASHBOARD, F.VIEW),),
            refresh_seconds=600,
            filters=(PROJECT,),
            param_map=COCKPIT_SCOPE,
            extra_params=COCKPIT_LEVEL,
            drilldown='/planning-forecasting/analytics',
            order=30,
        ),
        Widget(
            key='projects.risk_quality',
            label='Risk & quality',
            kind='attention',
            service=ERP,
            endpoint='/api/project-management/dashboard/cockpit/risk-quality/',
            requires=((F.PF_DASHBOARD, F.VIEW),),
            refresh_seconds=300,
            filters=(PROJECT,),
            param_map=COCKPIT_SCOPE,
            extra_params=COCKPIT_LEVEL,
            order=40,
        ),
        Widget(
            key='projects.forecast',
            label='Forecast',
            kind='chart',
            service=ERP,
            endpoint='/api/project-management/dashboard/cockpit/forecast/',
            requires=((F.PF_DASHBOARD, F.VIEW),),
            description='Estimated completion and cost. Forecast, not actual.',
            refresh_seconds=600,
            filters=(PROJECT,),
            param_map=COCKPIT_SCOPE,
            extra_params=COCKPIT_LEVEL,
            order=50,
        ),
        Widget(
            key='projects.resource_load',
            label='Resource load',
            kind='chart',
            service=ERP,
            endpoint='/api/project-management/dashboard/cockpit/resource-load/',
            requires=((F.PF_DASHBOARD, F.VIEW),),
            refresh_seconds=600,
            filters=(PROJECT,),
            param_map=COCKPIT_SCOPE,
            extra_params=COCKPIT_LEVEL,
            order=60,
        ),
    ),
)

# Audited against the endpoints rather than guessed, which is what taking this
# tab off `PARAM_AUDIT_PENDING` required.
#
#   analytics/inventory/summary/            company_id, warehouse
#   analytics/inventory/flow/               company_id, warehouse, date_from, date_to
#   analytics/inventory/series/             company_id, warehouse, date_from, date_to
#                                           (the page sends its own trend window)
#   analytics/inventory/inbound/            company_id, date_from, date_to
#   analytics/inventory/work/               company_id, warehouse
#   analytics/inventory/attention/          company_id, warehouse
#   stock/analytics/aging/                  company_id, warehouse
#   stock/analytics/abc/                    company_id, warehouse, date_from, date_to
#
# Every one of them narrows to the warehouses the caller's LOCATIONS allow
# (ERP `warehouse_scope`), not just to the company. The old company-summary,
# warehouse-summary and valuation widgets were replaced by `summary`; their ERP
# endpoints remain for the warehouse-management page.
#
# Note what is NOT there: none of them takes a category. The tab declares
# `category` because its EXPORTS accept one, and the widgets report it dropped --
# which is the honest reading, and the one that stops a category filter looking
# like it narrowed a chart it never touched.
INVENTORY_PARAMS = {COMPANY: 'company_id', WAREHOUSE: 'warehouse'}
INVENTORY_PANEL_PARAMS = {COMPANY: 'company_id', WAREHOUSE: 'warehouse_id'}
INVENTORY_ABC_PARAMS = {
    COMPANY: 'company_id',
    WAREHOUSE: 'warehouse',
    DATE_RANGE: ('date_from', 'date_to'),
}

# Every inventory report offered here is an as-at position: stock on hand, its
# value, how it is spread, how long it has sat. None reads a date range, so none
# claims one. (`turnover` and `abc-analysis` do, and are not offered here.)
INVENTORY_POSITION_PARAMS = {
    COMPANY: 'company_id', WAREHOUSE: 'warehouse', CATEGORY: 'category',
}

STOCK_VIEWERS = ((F.STOCK_ANALYTICS, F.VIEW),)

# Pending purchase-order values are procurement data. ERP's inbound endpoint
# requires `stock-analytics` AND one of these (its decorators stack); a
# `requires` here is any-of, so the frontend mounts the inbound band only beside
# `inventory.summary`, and the endpoint enforces both regardless.
INBOUND_VIEWERS = ((F.PURCHASE_ORDER, F.VIEW), (F.PROCUREMENT_REPORTS, F.VIEW))

# Anyone who can move a stock document forward. ERP's `@require_any_permission`
# on `analytics/inventory/work/` reads the same pairs (`analytics.inventory.work
# .GRANTS`), and each group is computed only for the grant that acts on it.
INVENTORY_ACTORS = (
    (F.GOODS_RECEIPT, F.CREATE),
    (F.GOODS_RECEIPT, F.SUBMIT),
    (F.MATERIAL_ISSUE, F.CREATE),
    (F.MATERIAL_ISSUE, F.SUBMIT),
    (F.STOCK_TRANSFER, F.CREATE),
    (F.STOCK_TRANSFER, F.SUBMIT),
    (F.STOCK_ADJUSTMENT, F.SUBMIT),
    (F.PHYSICAL_COUNT, F.CREATE),
    (F.QC_INSPECTION, F.SUBMIT),
    (F.OPENING_STOCK, F.SUBMIT),
)

# The period widgets. `analytics/inventory/flow/` reads the tab's period and a
# warehouse; `inbound/` reads the period but no warehouse -- a purchase order
# names no receiving store, so the filter is declared dropped there.
INVENTORY_FLOW_PARAMS = {
    COMPANY: 'company_id', WAREHOUSE: 'warehouse', DATE_RANGE: ('date_from', 'date_to'),
}
INVENTORY_INBOUND_PARAMS = {COMPANY: 'company_id', DATE_RANGE: ('date_from', 'date_to')}

# Movement reports that read `ctx.date_range(params, ...)` -- each checked
# against its `build()` -- and resolve a warehouse and category.
INVENTORY_PERIOD_EXPORT_PARAMS = {
    COMPANY: 'company_id', WAREHOUSE: 'warehouse', CATEGORY: 'category',
    DATE_RANGE: ('date_from', 'date_to'),
}
INVENTORY_REGISTER_EXPORT_PARAMS = {COMPANY: 'company_id', DATE_RANGE: ('date_from', 'date_to')}

INVENTORY = Tab(
    key='inventory',
    label='Inventory',
    icon='solar:box-broken',
    service=ERP,
    order=70,
    description='Stock position, valuation, inbound goods, consumption and restocking.',
    filters=(COMPANY, WAREHOUSE, CATEGORY, DATE_RANGE),
    widgets=(
        Widget(
            key='inventory.summary',
            label='Stock position',
            kind='cards',
            service=ERP,
            endpoint='/api/analytics/inventory/summary/',
            requires=STOCK_VIEWERS,
            description=(
                'Value, items and held stock as at now, by status, category and '
                'warehouse, with items short of their minimum -- within the '
                'warehouses your locations allow.'
            ),
            refresh_seconds=300,
            filters=(COMPANY, WAREHOUSE),
            param_map=INVENTORY_PARAMS,
            drilldown='/inventory-management/stock-management',
            order=10,
            exports=(
                Export(
                    label='Stock on hand',
                    service=ERP,
                    path='/api/inventory-management/reports/stock-on-hand/',
                    feature=F.INVENTORY_REPORTS,
                    param_map=INVENTORY_POSITION_PARAMS,
                ),
                Export(
                    label='Inventory valuation',
                    service=ERP,
                    path='/api/inventory-management/reports/valuation/',
                    feature=F.INVENTORY_REPORTS,
                    param_map=INVENTORY_POSITION_PARAMS,
                ),
                Export(
                    label='Warehouse distribution',
                    service=ERP,
                    path='/api/inventory-management/reports/warehouse-distribution/',
                    feature=F.INVENTORY_REPORTS,
                    param_map=INVENTORY_POSITION_PARAMS,
                ),
            ),
        ),
        Widget(
            key='inventory.flow',
            label='Movement & turnover',
            kind='chart',
            service=ERP,
            endpoint='/api/analytics/inventory/flow/',
            requires=STOCK_VIEWERS,
            description=(
                'Received and consumed over the period, turnover and days on hand '
                '(the Turnover report\'s arithmetic), most-issued items, days of '
                'cover and where consumption went.'
            ),
            refresh_seconds=600,
            filters=(COMPANY, WAREHOUSE, DATE_RANGE),
            param_map=INVENTORY_FLOW_PARAMS,
            drilldown='/inventory-management/material-issue',
            order=20,
            exports=(
                Export(
                    label='Turnover & days on hand',
                    service=ERP,
                    path='/api/inventory-management/reports/turnover/',
                    feature=F.INVENTORY_REPORTS,
                    param_map=INVENTORY_PERIOD_EXPORT_PARAMS,
                ),
                Export(
                    label='Material consumption',
                    service=ERP,
                    path='/api/inventory-management/reports/consumption/',
                    feature=F.INVENTORY_REPORTS,
                    param_map=INVENTORY_PERIOD_EXPORT_PARAMS,
                ),
                Export(
                    label='Stock movement summary',
                    service=ERP,
                    path='/api/inventory-management/reports/stock-summary/',
                    feature=F.INVENTORY_REPORTS,
                    param_map=INVENTORY_PERIOD_EXPORT_PARAMS,
                ),
            ),
        ),
        Widget(
            key='inventory.series',
            label='Received and consumed',
            kind='chart',
            service=ERP,
            endpoint='/api/analytics/inventory/series/',
            requires=STOCK_VIEWERS,
            description=(
                'Month by month over the trend window the page chooses, which is '
                'why the tab\'s own period is not mapped here.'
            ),
            refresh_seconds=600,
            filters=(COMPANY, WAREHOUSE),
            param_map=INVENTORY_PARAMS,
            order=30,
            exports=(),
        ),
        Widget(
            key='inventory.inbound',
            label='Inbound goods',
            kind='cards',
            service=ERP,
            endpoint='/api/analytics/inventory/inbound/',
            requires=INBOUND_VIEWERS,
            description=(
                'Committed purchase-order lines not yet received -- overdue and due '
                'this week -- with receipts and inspections still in progress.'
            ),
            refresh_seconds=300,
            filters=(COMPANY, DATE_RANGE),
            param_map=INVENTORY_INBOUND_PARAMS,
            drilldown='/inventory-management/manage-meterials-received',
            order=40,
            exports=(
                Export(
                    label='Goods receipt register',
                    service=ERP,
                    path='/api/inventory-management/reports/grn-register/',
                    feature=F.INVENTORY_REPORTS,
                    param_map=INVENTORY_REGISTER_EXPORT_PARAMS,
                ),
                Export(
                    label='QC register',
                    service=ERP,
                    path='/api/inventory-management/reports/qc-register/',
                    feature=F.INVENTORY_REPORTS,
                    param_map=INVENTORY_REGISTER_EXPORT_PARAMS,
                ),
            ),
        ),
        Widget(
            key='inventory.work',
            label='Your inventory work',
            kind='attention',
            service=ERP,
            endpoint='/api/analytics/inventory/work/',
            requires=INVENTORY_ACTORS,
            description=(
                'Orders to receive, requisitions to issue or transfer, drafts to '
                'submit and counts to adjust -- counted only for the steps you can '
                'perform.'
            ),
            refresh_seconds=300,
            filters=(COMPANY, WAREHOUSE),
            param_map=INVENTORY_PARAMS,
            order=80,
            exports=(),
        ),
        Widget(
            key='inventory.attention',
            label='What needs doing',
            kind='attention',
            service=ERP,
            endpoint='/api/analytics/inventory/attention/',
            requires=STOCK_VIEWERS,
            description=(
                'Idle stock, shortfalls, expiry and held stock -- and, where a '
                'check cannot run at all, which input it is missing.'
            ),
            refresh_seconds=300,
            filters=(COMPANY, WAREHOUSE),
            param_map=INVENTORY_PARAMS,
            drilldown='/inventory-management/inventory-reports',
            order=50,
            exports=(
                Export(
                    label='Slow-moving and dead stock',
                    service=ERP,
                    path='/api/inventory-management/reports/dead-stock/',
                    feature=F.INVENTORY_REPORTS,
                    param_map=INVENTORY_POSITION_PARAMS,
                ),
                Export(
                    label='Reorder / below minimum',
                    service=ERP,
                    path='/api/inventory-management/reports/reorder/',
                    feature=F.INVENTORY_REPORTS,
                    param_map=INVENTORY_POSITION_PARAMS,
                ),
                Export(
                    label='Batch expiry',
                    service=ERP,
                    path='/api/inventory-management/reports/batch-expiry/',
                    feature=F.INVENTORY_REPORTS,
                    param_map=INVENTORY_POSITION_PARAMS,
                ),
            ),
        ),
        Widget(
            key='inventory.aging',
            label='Stock ageing',
            kind='chart',
            service=ERP,
            endpoint='/api/inventory-management/stock/analytics/aging/',
            requires=STOCK_VIEWERS,
            description='Days on hand for available stock.',
            refresh_seconds=600,
            filters=(COMPANY, WAREHOUSE),
            param_map=INVENTORY_PARAMS,
            order=60,
            exports=(
                Export(
                    label='Ageing',
                    service=ERP,
                    path='/api/inventory-management/reports/ageing/',
                    feature=F.INVENTORY_REPORTS,
                    param_map=INVENTORY_POSITION_PARAMS,
                ),
            ),
        ),
        Widget(
            key='inventory.abc',
            label='ABC analysis',
            kind='chart',
            service=ERP,
            endpoint='/api/inventory-management/stock/analytics/abc/',
            requires=STOCK_VIEWERS,
            description=(
                'By consumption value over the period. The only widget on this '
                'tab that reads a date range -- the rest are as-at positions.'
            ),
            refresh_seconds=900,
            filters=(COMPANY, WAREHOUSE, DATE_RANGE),
            param_map=INVENTORY_ABC_PARAMS,
            order=70,
            exports=(
                Export(
                    label='ABC analysis',
                    service=ERP,
                    path='/api/inventory-management/reports/abc-analysis/',
                    feature=F.INVENTORY_REPORTS,
                    param_map=INVENTORY_PERIOD_EXPORT_PARAMS,
                ),
            ),
        ),
    ),
)

# Audited against the endpoints, which is what taking this tab off
# `PARAM_AUDIT_PENDING` required. Every one of the twelve takes the same five:
#
#   date_from, date_to, project, projects, group_by
#
# and there is NO company parameter anywhere in the module. These endpoints
# answer for the company the CALLER belongs to, resolved from their own access
# record, and cannot be pointed at another one. That is safe -- it is the one
# scoping that cannot be got wrong -- but it means the dashboard's company
# selector does not reach them, so `company` is declared dropped on every widget
# and the response carries a `scope` block naming the company it did cover.
#
# The reports are the other way round: they DO take `company_id`, because a
# report has a letterhead. So the export maps carry it and the widgets do not,
# which looks inconsistent and is exactly right.
REQUISITION_PARAMS = {
    PROJECT: 'project',
    DATE_RANGE: ('date_from', 'date_to'),
}

# No exports on this tab, though eleven requisition reports exist and take the
# filters it has. They are row-per-requisition registers over 15,293
# requisitions: `ApprovalStatusReport.build()` alone takes 7.5 seconds and
# returns 6,763 rows before any rendering starts, and neither its PDF nor its
# Excel finished inside ten minutes. Its date filter changes nothing, because
# an approval queue has no date window to narrow.
#
# A download button that hangs a browser tab and occupies a worker for minutes
# is worse than no button, so the tab links to the requisition report hub
# instead -- which is where a reader narrows to one project or one month first,
# and where these reports are usable. Measured, not assumed; the slowness is
# the reports' own and predates this dashboard.

REQUISITION_VIEWERS = ((F.REQUISITION, F.VIEW),)

#: Five widgets, one call. `analytics/dashboard/` already bundles status,
#: priority, pending, item type, top items, trend and order-receive -- and
#: `useDashboardQuery` shares one in-flight request per (service, endpoint,
#: params) key, so pointing five widgets at it produces one HTTP request and one
#: pass over 15,293 requisitions rather than five. Naming the real endpoint on
#: each widget keeps the manifest honest about what serves it; the client is
#: what collapses them.
REQUISITION_BUNDLE = '/api/requisition-management/analytics/dashboard/'

REQUISITION = Tab(
    key='requisition',
    label='Requisition',
    icon='solar:clipboard-list-broken',
    service=ERP,
    order=80,
    description='Requisition flow, approval workload and bottlenecks.',
    # No STATUS: not one of the twelve endpoints accepts a status parameter, and
    # the shell has no control to set one. A filter nobody can set and nothing
    # can honour is noise in the manifest.
    filters=(COMPANY, PROJECT, DATE_RANGE),
    widgets=(
        Widget(
            key='requisition.summary',
            label='Requisition overview',
            kind='cards',
            service=ERP,
            endpoint=REQUISITION_BUNDLE,
            requires=REQUISITION_VIEWERS,
            description=(
                'Raised, submitted and approved, with the value behind each and '
                'the company the figures cover.'
            ),
            refresh_seconds=180,
            filters=(COMPANY, PROJECT, DATE_RANGE),
            param_map=REQUISITION_PARAMS,
            drilldown='/requisition-management/requisition-list',
            order=10,
        ),
        Widget(
            key='requisition.pending_summary',
            label='Waiting on somebody',
            kind='attention',
            service=ERP,
            endpoint=REQUISITION_BUNDLE,
            requires=REQUISITION_VIEWERS,
            description=(
                'Drafts never submitted, submissions never approved, approvals '
                'never ordered, and anything already past its required-by date.'
            ),
            refresh_seconds=180,
            filters=(COMPANY, PROJECT, DATE_RANGE),
            param_map=REQUISITION_PARAMS,
            drilldown='/requisition-management/requisition-list',
            order=20,
        ),
        Widget(
            key='requisition.by_status',
            label='By status',
            kind='chart',
            service=ERP,
            endpoint=REQUISITION_BUNDLE,
            requires=REQUISITION_VIEWERS,
            description='Count and value in each state of the lifecycle.',
            refresh_seconds=180,
            filters=(COMPANY, PROJECT, DATE_RANGE),
            param_map=REQUISITION_PARAMS,
            drilldown='/requisition-management/requisition-list',
            order=30,
        ),
        Widget(
            key='requisition.trends',
            label='Volume trend',
            kind='chart',
            service=ERP,
            endpoint=REQUISITION_BUNDLE,
            requires=REQUISITION_VIEWERS,
            description='Requisitions raised per month across the period.',
            refresh_seconds=600,
            filters=(COMPANY, PROJECT, DATE_RANGE),
            param_map=REQUISITION_PARAMS,
            order=40,
        ),
        Widget(
            key='requisition.order_receive',
            label='Ordered and received',
            kind='table',
            service=ERP,
            endpoint=REQUISITION_BUNDLE,
            requires=REQUISITION_VIEWERS,
            description='How far each approved requisition has travelled.',
            refresh_seconds=300,
            filters=(COMPANY, PROJECT, DATE_RANGE),
            param_map=REQUISITION_PARAMS,
            order=50,
        ),
        Widget(
            key='requisition.by_project',
            label='By project',
            kind='chart',
            service=ERP,
            endpoint='/api/requisition-management/analytics/by-project/',
            requires=REQUISITION_VIEWERS,
            description='Top twenty projects by requisitioned value.',
            refresh_seconds=600,
            filters=(COMPANY, PROJECT, DATE_RANGE),
            param_map=REQUISITION_PARAMS,
            order=60,
        ),
        Widget(
            key='requisition.by_category',
            label='By category',
            kind='chart',
            service=ERP,
            endpoint='/api/requisition-management/analytics/by-category/',
            requires=REQUISITION_VIEWERS,
            description='What is being requisitioned, by item category.',
            refresh_seconds=600,
            filters=(COMPANY, PROJECT, DATE_RANGE),
            param_map=REQUISITION_PARAMS,
            order=70,
        ),
    ),
)

# Every accounting report resolves its population from `company_id` plus a date
# window, and takes no location or department. `date_from`/`date_to` are the
# tab's own controls rather than shell filters -- no other tab has a financial
# period -- so they are not listed here and nothing is dropped.
# The widgets take a company; the tab composes its own period on top.
FINANCE_PARAMS = {COMPANY: 'company_id'}

# Two maps, because the reports genuinely differ. Every statement here reads
# `ctx.date_range(params, company)`; `ap-aging` reads none -- it is an as-at
# position, not a period. Giving the range to a report that ignores it is the
# same lie as dropping it from one that wants it, just inverted: the manifest
# would stop naming it in `dropped_filters` and the menu would fall silent,
# implying a download honours a period it never sees.
FINANCE_EXPORT_PARAMS = {COMPANY: 'company_id', DATE_RANGE: ('date_from', 'date_to')}
FINANCE_POSITION_PARAMS = {COMPANY: 'company_id'}

# Who may see a ledger figure. Reusing `accounting-reports` means anyone who
# can already run a trial balance can see the tab that summarises one, and
# nobody needs a second grant to reach a page whose every number they could
# already produce as a PDF. The two treasury widgets are the exception and say
# so where they are declared.
FINANCE_VIEWERS = ((F.ACCOUNTING_REPORTS, F.VIEW),)

# The period is the SHELL's control now, not the tab's. It used to be both: the
# tab drew its own "Last 3/6/12 months" select while `DATE_RANGE` in `filters`
# made the shell draw a range picker beside it, and only the tab's affected the
# charts. Declaring the range here is what lets the tab delete its own control
# and read `queryParams` like every other tab.
FINANCE_PERIOD_PARAMS = {COMPANY: 'company_id', DATE_RANGE: ('date_from', 'date_to')}

# Only the series takes a granularity. Handing it to the position widgets would
# have them name a parameter they ignore, which is the same lie as dropping one
# they want -- `dropped_filters` would stop mentioning it and the UI would fall
# silent about a control that does nothing there.
FINANCE_SERIES_PARAMS = {
    COMPANY: 'company_id',
    DATE_RANGE: ('date_from', 'date_to'),
    GRANULARITY: 'granularity',
}

FINANCE = Tab(
    key='finance',
    label='Finance & Accounting',
    icon='solar:calculator-minimalistic-broken',
    service=ERP,
    order=50,
    description='Financial position, performance and unposted work.',
    filters=(COMPANY, DATE_RANGE, GRANULARITY),
    widgets=(
        Widget(
            key='finance.summary',
            label='Financial position',
            kind='cards',
            service=ERP,
            endpoint='/api/analytics/finance/summary/',
            requires=((F.ACCOUNTING_REPORTS, F.VIEW),),
            description=(
                'Assets, liabilities, equity and the unclosed result, with the '
                'balance-sheet identity checked rather than assumed.'
            ),
            refresh_seconds=600,
            # The position is as-at, but the performance block beside it is a
            # period figure, so the range is not dropped here -- it is read.
            filters=(COMPANY, DATE_RANGE),
            param_map=FINANCE_PERIOD_PARAMS,
            drilldown='/accounting/reports',
            order=10,
            # The statements. Every one of these already exists in
            # `accounting/reports/` with a `preview`/`pdf`/`excel` triple; none
            # is new. They are grouped onto the position widget because that is
            # the tile a reader is looking at when they want one.
            #
            # Each is offered only to a caller holding `accounting-reports:
            # export` -- `Widget.serialize` drops the rest before the manifest
            # is sent, so the menu cannot show a download that would 403.
            #
            # `FINANCE_EXPORT_PARAMS` on all four because all four read
            # `ctx.date_range(params, company)`; verified against their
            # `build()`, not assumed.
            exports=(
                Export(
                    label='Trial balance',
                    service=ERP,
                    path='/api/accounting/reports/trial-balance/',
                    feature=F.ACCOUNTING_REPORTS,
                    param_map=FINANCE_EXPORT_PARAMS,
                ),
                Export(
                    label='Balance sheet',
                    service=ERP,
                    path='/api/accounting/reports/balance-sheet/',
                    feature=F.ACCOUNTING_REPORTS,
                    param_map=FINANCE_EXPORT_PARAMS,
                ),
                Export(
                    label='Statement of changes in equity',
                    service=ERP,
                    path='/api/accounting/reports/equity-changes/',
                    feature=F.ACCOUNTING_REPORTS,
                    param_map=FINANCE_EXPORT_PARAMS,
                ),
                Export(
                    label='Financial ratios',
                    service=ERP,
                    path='/api/accounting/reports/financial-ratios/',
                    feature=F.ACCOUNTING_REPORTS,
                    param_map=FINANCE_EXPORT_PARAMS,
                ),
            ),
        ),
        Widget(
            key='finance.series',
            label='Income and expenditure',
            kind='chart',
            service=ERP,
            endpoint='/api/analytics/finance/series/',
            requires=((F.ACCOUNTING_REPORTS, F.VIEW),),
            description=(
                'Bucket by bucket across the selected period, with the same '
                'window one period earlier for comparison.'
            ),
            refresh_seconds=600,
            filters=(COMPANY, DATE_RANGE, GRANULARITY),
            param_map=FINANCE_SERIES_PARAMS,
            order=20,
            exports=(
                Export(
                    label='Income statement',
                    service=ERP,
                    path='/api/accounting/reports/income-statement/',
                    feature=F.ACCOUNTING_REPORTS,
                    param_map=FINANCE_EXPORT_PARAMS,
                ),
                Export(
                    label='Cash flow statement',
                    service=ERP,
                    path='/api/accounting/reports/cash-flow-statement/',
                    feature=F.ACCOUNTING_REPORTS,
                    param_map=FINANCE_EXPORT_PARAMS,
                ),
                # The one performance report that is NOT period-driven: it
                # columns a whole fiscal year by month or quarter and resolves
                # the year itself, so handing it this page's range would name a
                # parameter it never reads. Declared as a position export so
                # the menu says the period is dropped rather than implying the
                # download honours it.
                Export(
                    label='P&L comparative',
                    service=ERP,
                    path='/api/accounting/reports/pl-comparative/',
                    feature=F.ACCOUNTING_REPORTS,
                    param_map=FINANCE_POSITION_PARAMS,
                ),
            ),
        ),
        # `finance.alerts` replaces `finance.attention`, which only ever
        # counted unposted vouchers. That count is now ONE of eleven derived
        # signals; the widget key changed because the shape did -- a client
        # reading `{total, groups}` off the old key would have found the same
        # keys carrying a different meaning, which is worse than a widget that
        # disappears. `/api/analytics/finance/attention/` stays mounted and
        # marked deprecated for one release for anything else that reads it.
        Widget(
            key='finance.alerts',
            label='Risk & compliance',
            kind='attention',
            service=ERP,
            endpoint='/api/analytics/finance/alerts/',
            requires=((F.ACCOUNTING_REPORTS, F.VIEW),),
            description=(
                'Eleven derived signals -- an unbalanced ledger, an unposted '
                'backlog, overdue payables, numbering gaps, unreconciled banks, '
                'periods left open and missing setup.'
            ),
            refresh_seconds=120,
            # `date_to` bounds the backlog to the window's end; `date_from`
            # deliberately does not bound it, because a draft from before the
            # window is still unposted work and hiding it is how a backlog
            # grows unseen.
            filters=(COMPANY, DATE_RANGE),
            param_map=FINANCE_PERIOD_PARAMS,
            drilldown='/accounting/journal',
            order=30,
            # The ledger detail and the voucher-process reports. These answer
            # "is the book being kept properly", which is the question the
            # unposted-work widget raises, so they hang off it.
            exports=(
                Export(
                    label='Voucher pipeline',
                    service=ERP,
                    path='/api/accounting/reports/voucher-pipeline/',
                    feature=F.ACCOUNTING_REPORTS,
                    param_map=FINANCE_EXPORT_PARAMS,
                ),
                Export(
                    label='Voucher reversals',
                    service=ERP,
                    path='/api/accounting/reports/voucher-reversal/',
                    feature=F.ACCOUNTING_REPORTS,
                    param_map=FINANCE_EXPORT_PARAMS,
                ),
                Export(
                    label='Voucher sequence audit',
                    service=ERP,
                    path='/api/accounting/reports/voucher-sequence-audit/',
                    feature=F.ACCOUNTING_REPORTS,
                    param_map=FINANCE_EXPORT_PARAMS,
                ),
                Export(
                    label='General ledger',
                    service=ERP,
                    path='/api/accounting/reports/general-ledger/',
                    feature=F.ACCOUNTING_REPORTS,
                    param_map=FINANCE_EXPORT_PARAMS,
                ),
                Export(
                    label='Voucher register',
                    service=ERP,
                    path='/api/accounting/reports/voucher-register/',
                    feature=F.ACCOUNTING_REPORTS,
                    param_map=FINANCE_EXPORT_PARAMS,
                ),
                Export(
                    label='Journal line register',
                    service=ERP,
                    path='/api/accounting/reports/journal-line-register/',
                    feature=F.ACCOUNTING_REPORTS,
                    param_map=FINANCE_EXPORT_PARAMS,
                ),
                # The two payables exports moved to `finance.ap_ageing`, which
                # is the widget that now shows the same figures on screen. An
                # export belongs on the widget whose numbers it prints.
            ),
        ),

        # ------------------------------------------------------------------
        # Liquidity and cash flow.
        #
        # The two cash widgets require `cash-management`, NOT the report
        # feature the rest of this tab uses. A bank balance is treasury
        # information: somebody who may run a trial balance is not
        # automatically somebody who may see which account holds the money.
        # A caller without it simply does not receive these widgets, so the
        # band never mounts and its query never runs.

        Widget(
            key='finance.cash_position',
            label='Cash position',
            kind='cards',
            service=ERP,
            endpoint='/api/analytics/finance/cash-position/',
            requires=((F.CASH_MANAGEMENT, F.VIEW),),
            description=(
                'GL balance, restricted cash and available funds, per bank '
                'account. Outstanding cheques are a memo, not a deduction.'
            ),
            refresh_seconds=300,
            # An as-at position: the period control does not narrow it, and
            # saying so is why it takes the position map rather than the
            # period one.
            filters=(COMPANY,),
            param_map=FINANCE_POSITION_PARAMS,
            drilldown='/accounting/cash-management',
            order=25,
            # No exports: the bank/treasury reports are plain JSON actions with
            # no PDF or Excel renderer, and `Export` assumes both.
            exports=(),
        ),
        Widget(
            key='finance.cash_forecast',
            label='Cash forecast',
            kind='chart',
            service=ERP,
            endpoint='/api/analytics/finance/cash-forecast/',
            requires=((F.CASH_MANAGEMENT, F.VIEW),),
            description=(
                'The most recent generated forecast, with the date cover runs '
                'out. Read as it was left; viewing never regenerates it.'
            ),
            refresh_seconds=600,
            # The forecast carries its own `as_of` and horizon from when it was
            # generated; this page's period cannot narrow it.
            filters=(COMPANY,),
            param_map=FINANCE_POSITION_PARAMS,
            drilldown='/accounting/cash-management',
            order=26,
            exports=(),
        ),
        Widget(
            key='finance.cashflow',
            label='Cash flow',
            kind='chart',
            service=ERP,
            endpoint='/api/analytics/finance/cashflow/',
            requires=FINANCE_VIEWERS,
            description=(
                'Operating, investing and financing over the period, '
                'reconciled to the movement in cash.'
            ),
            refresh_seconds=900,
            filters=(COMPANY, DATE_RANGE),
            param_map=FINANCE_PERIOD_PARAMS,
            drilldown='/accounting/accounting-reports',
            order=40,
            exports=(
                Export(
                    label='Cash flow statement',
                    service=ERP,
                    path='/api/accounting/reports/cash-flow-statement/',
                    feature=F.ACCOUNTING_REPORTS,
                    param_map=FINANCE_EXPORT_PARAMS,
                ),
            ),
        ),
        Widget(
            key='finance.cashflow_series',
            label='Cash flow trend',
            kind='chart',
            service=ERP,
            endpoint='/api/analytics/finance/cashflow-series/',
            requires=FINANCE_VIEWERS,
            description='The same three sections per bucket, over a running cash balance.',
            refresh_seconds=900,
            filters=(COMPANY, DATE_RANGE, GRANULARITY),
            param_map=FINANCE_SERIES_PARAMS,
            order=41,
            exports=(),
        ),

        # ------------------------------------------------------------------
        # Profitability and working capital.

        Widget(
            key='finance.margins',
            label='Margins',
            kind='chart',
            service=ERP,
            endpoint='/api/analytics/finance/margins/',
            requires=FINANCE_VIEWERS,
            description=(
                'Net margin over the period, gross margin when the chart of '
                'accounts identifies a cost-of-sales subtotal, and where the '
                'period\'s spend went.'
            ),
            refresh_seconds=600,
            filters=(COMPANY, DATE_RANGE),
            param_map=FINANCE_PERIOD_PARAMS,
            drilldown='/accounting/accounting-reports',
            order=45,
            # No exports of its own. The two reports that print these figures
            # -- the comparative P&L and the financial ratios -- are already
            # offered on `finance.series` and `finance.summary`, and the
            # reports menu is one list across the whole tab: naming them again
            # here would put the same download in it twice.
            exports=(),
        ),
        Widget(
            key='finance.ap_ageing',
            label='Payables ageing',
            kind='chart',
            service=ERP,
            endpoint='/api/analytics/finance/ap-ageing/',
            requires=FINANCE_VIEWERS,
            description=(
                'Invoiced payables and goods-received-not-invoiced, bucketed by '
                'age. Aged from the supplier invoice date, not the due date.'
            ),
            refresh_seconds=600,
            # An as-at position over the whole open book: `ap_aging` takes
            # `as_of` and nothing else, so the period is declared dropped
            # rather than named and ignored.
            filters=(COMPANY,),
            param_map=FINANCE_POSITION_PARAMS,
            drilldown='/accounting/payment-management',
            order=50,
            # Both reports read no date range for the same reason the widget
            # does not -- `ap-aging` takes `as_of` only, `gr-ir` takes no date
            # at all.
            exports=(
                Export(
                    label='Payables ageing',
                    service=ERP,
                    path='/api/accounting/reports/ap-aging/',
                    feature=F.ACCOUNTING_REPORTS,
                    param_map=FINANCE_POSITION_PARAMS,
                ),
                Export(
                    label='GR-IR reconciliation',
                    service=ERP,
                    path='/api/accounting/reports/gr-ir/',
                    feature=F.ACCOUNTING_REPORTS,
                    param_map=FINANCE_POSITION_PARAMS,
                ),
            ),
        ),
        Widget(
            key='finance.ar_by_party',
            label='Receivables by party',
            kind='chart',
            service=ERP,
            endpoint='/api/analytics/finance/ar-by-party/',
            requires=FINANCE_VIEWERS,
            description=(
                'The AR control balance split by subsidiary entity. Not an '
                'ageing -- this system records no customer invoice to age.'
            ),
            refresh_seconds=600,
            filters=(COMPANY,),
            param_map=FINANCE_POSITION_PARAMS,
            drilldown='/accounting/accounting-reports',
            order=51,
            # The subsidiary-ledger statement is the report behind this widget,
            # and it is a plain JSON viewset with no PDF or Excel renderer, so
            # it cannot be an `Export`. The general ledger on `finance.alerts`
            # is the closest downloadable equivalent.
            exports=(),
        ),
        Widget(
            key='finance.budget_variance',
            label='Budget vs actual',
            kind='chart',
            service=ERP,
            endpoint='/api/analytics/finance/budget-variance/',
            # NOT the report feature. There is no GL budget in this system:
            # every figure here comes from the project budget engine, so it is
            # project data and carries the project grant.
            requires=((F.PROJECT_REPORTS, F.VIEW),),
            description=(
                'Planned against committed and actual, per project and cost '
                'type, as at the last budget sync. Viewing never re-syncs.'
            ),
            refresh_seconds=900,
            # The variance rows are materialised at their own `as_of_date`;
            # this page's period cannot narrow them.
            filters=(COMPANY,),
            param_map=FINANCE_POSITION_PARAMS,
            drilldown='/project-management/planning-and-forecasting',
            order=60,
            exports=(),
        ),
    ),
)

# Every procurement report takes `company_id`; none of them speaks the
# dashboard's `company`. The value must be ERP's UUID, which the client resolves
# once through `/api/analytics/scope/`.
PROCUREMENT_PARAMS = {COMPANY: 'company_id'}

# Reports that read `ctx.date_range(params, ...)` get the tab's period; the four
# that do not are position reports over the whole open book -- the pipeline, the
# open deliveries, the GR-IR balance and what each vendor is owed. See the
# finance maps above for why the distinction is declared rather than smoothed.
PROCUREMENT_EXPORT_PARAMS = {COMPANY: 'company_id', DATE_RANGE: ('date_from', 'date_to')}
PROCUREMENT_POSITION_PARAMS = {COMPANY: 'company_id'}

PROCUREMENT_VIEWERS = ((F.PROCUREMENT_REPORTS, F.VIEW),)

# Anyone who can move a procurement document forward. The ERP endpoint's
# `@require_any_permission` reads the same pairs (`analytics.procurement.work
# .GRANTS`), and each group on the widget is computed only for the grant that
# acts on it -- so this decides whether the panel exists, not what is in it.
PROCUREMENT_ACTORS = (
    (F.PURCHASE_ORDER, F.SUBMIT),
    (F.PURCHASE_ORDER, F.CREATE),
    (F.COMPARATIVE_STATEMENT, F.CREATE),
    (F.COMPARATIVE_STATEMENT, F.SUBMIT),
    (F.GOODS_RECEIPT, F.CREATE),
    (F.GOODS_RECEIPT, F.SUBMIT),
    (F.VENDOR_BILL, F.CREATE),
    (F.VENDOR_BILL, F.SUBMIT),
    (F.PAYMENT_MANAGEMENT, F.CREATE),
)

PROCUREMENT = Tab(
    key='procurement',
    label='Procurement',
    icon='solar:cart-large-broken',
    service=ERP,
    order=60,
    description='Requisition-to-PO pipeline, incoming goods, supplier spend.',
    filters=(COMPANY, DATE_RANGE),
    widgets=(
        Widget(
            key='procurement.summary',
            label='Purchase pipeline',
            kind='cards',
            service=ERP,
            endpoint='/api/analytics/procurement/summary/',
            requires=PROCUREMENT_VIEWERS,
            description=(
                'Requisitions awaiting an order, orders by status, and the '
                'ordered-received-billed flow in base currency.'
            ),
            refresh_seconds=600,
            filters=(COMPANY,),
            param_map=PROCUREMENT_PARAMS,
            drilldown='/procurement-management/purchase-order',
            order=10,
            exports=(
                Export(
                    label='Purchase commitment',
                    service=ERP,
                    path='/api/procurement/reports/commitment/',
                    feature=F.PROCUREMENT_REPORTS,
                    param_map=PROCUREMENT_EXPORT_PARAMS,
                ),
                Export(
                    label='PO status & fulfilment',
                    service=ERP,
                    path='/api/procurement/reports/po-status/',
                    feature=F.PROCUREMENT_REPORTS,
                    param_map=PROCUREMENT_EXPORT_PARAMS,
                ),
                Export(
                    label='Requisition to PO pipeline',
                    service=ERP,
                    path='/api/procurement/reports/requisition-pipeline/',
                    feature=F.PROCUREMENT_REPORTS,
                    param_map=PROCUREMENT_POSITION_PARAMS,
                ),
                # Approval lead time is NOT a figure on this tab, because
                # `PurchaseOrder.approved_at` is null across this deployment.
                # The report that reasons about vendor performance properly is
                # offered instead of a number the dashboard cannot stand behind.
                Export(
                    label='Vendor performance',
                    service=ERP,
                    path='/api/procurement/reports/vendor-performance/',
                    feature=F.PROCUREMENT_REPORTS,
                    param_map=PROCUREMENT_EXPORT_PARAMS,
                ),
            ),
        ),
        Widget(
            key='procurement.series',
            label='Ordered and received',
            kind='chart',
            service=ERP,
            endpoint='/api/analytics/procurement/series/',
            requires=PROCUREMENT_VIEWERS,
            description='Month by month, bucketed by when the order was raised.',
            refresh_seconds=600,
            filters=(COMPANY,),
            param_map=PROCUREMENT_PARAMS,
            order=20,
            # No price-trend export here, though the report exists and the chart
            # invites it: `price-trend` answers for ONE item and 400s with
            # `An item must be selected for this report.` without one. This tab
            # has no item filter to give it, so offering the download would hand
            # the reader a button that always fails. Found by clicking it.
            exports=(
                Export(
                    label='Spend analysis',
                    service=ERP,
                    path='/api/procurement/reports/spend-analysis/',
                    feature=F.PROCUREMENT_REPORTS,
                    param_map=PROCUREMENT_EXPORT_PARAMS,
                ),
            ),
        ),
        Widget(
            key='procurement.attention',
            label='Waiting on somebody',
            kind='attention',
            service=ERP,
            endpoint='/api/analytics/procurement/attention/',
            requires=PROCUREMENT_VIEWERS,
            description=(
                'Late deliveries, unapproved orders, and receipts that never '
                'produced an accounting record.'
            ),
            refresh_seconds=300,
            filters=(COMPANY,),
            param_map=PROCUREMENT_PARAMS,
            drilldown='/procurement-management/purchase-order',
            order=30,
            exports=(
                Export(
                    label='Open deliveries',
                    service=ERP,
                    path='/api/procurement/reports/open-deliveries/',
                    feature=F.PROCUREMENT_REPORTS,
                    param_map=PROCUREMENT_POSITION_PARAMS,
                ),
                Export(
                    label='GR-IR reconciliation',
                    service=ERP,
                    path='/api/procurement/reports/gr-ir-reconciliation/',
                    feature=F.PROCUREMENT_REPORTS,
                    param_map=PROCUREMENT_POSITION_PARAMS,
                ),
                Export(
                    label='Vendor outstanding',
                    service=ERP,
                    path='/api/procurement/reports/vendor-outstanding/',
                    feature=F.PROCUREMENT_REPORTS,
                    param_map=PROCUREMENT_POSITION_PARAMS,
                ),
            ),
        ),
        Widget(
            key='procurement.prices',
            label='Price movement',
            kind='table',
            service=ERP,
            endpoint='/api/analytics/procurement/prices/',
            requires=PROCUREMENT_VIEWERS,
            description=(
                'Items whose weighted purchase price rose or fell most against the '
                'stretch before the period, ranked by what the move costs.'
            ),
            refresh_seconds=900,
            filters=(COMPANY, DATE_RANGE),
            param_map=PROCUREMENT_EXPORT_PARAMS,
            drilldown='/procurement-management/procurement-reports',
            order=40,
            # Price-trend itself is not offered: it needs an item, and the
            # widget opens the per-item history instead (see `procurement.series`).
            exports=(
                Export(
                    label='Price variance',
                    service=ERP,
                    path='/api/procurement/reports/price-variance/',
                    feature=F.PROCUREMENT_REPORTS,
                    param_map=PROCUREMENT_EXPORT_PARAMS,
                ),
            ),
        ),
        Widget(
            key='procurement.payables',
            label='Supplier payables',
            kind='chart',
            service=ERP,
            endpoint='/api/analytics/procurement/payables/',
            # The vendor-outstanding report's own grant, not `accounting-reports`:
            # a buyer who can print what each supplier is owed can see it here.
            requires=PROCUREMENT_VIEWERS,
            description=(
                'Invoiced payables aged by invoice date and GR-IR, per supplier, '
                'with the bills still awaiting approval.'
            ),
            refresh_seconds=600,
            filters=(COMPANY,),
            param_map=PROCUREMENT_PARAMS,
            drilldown='/procurement-management/vendor-bill',
            order=50,
            exports=(
                Export(
                    label='Vendor outstanding',
                    service=ERP,
                    path='/api/procurement/reports/vendor-outstanding/',
                    feature=F.PROCUREMENT_REPORTS,
                    param_map=PROCUREMENT_POSITION_PARAMS,
                ),
                Export(
                    label='GR-IR reconciliation',
                    service=ERP,
                    path='/api/procurement/reports/gr-ir-reconciliation/',
                    feature=F.PROCUREMENT_REPORTS,
                    param_map=PROCUREMENT_POSITION_PARAMS,
                ),
            ),
        ),
        Widget(
            key='procurement.work',
            label='Your procurement work',
            kind='attention',
            service=ERP,
            endpoint='/api/analytics/procurement/work/',
            requires=PROCUREMENT_ACTORS,
            description=(
                'Drafts to submit, raises to order, receipts to bill and bills to '
                'pay -- counted only for the steps you can perform.'
            ),
            refresh_seconds=300,
            filters=(COMPANY,),
            param_map=PROCUREMENT_PARAMS,
            order=60,
            exports=(),
        ),
    ),
)

# Sales, over ERP's order-to-cash chain. Same parameter rules as procurement:
# ERP's company UUID as `company_id`; the period only to the reports whose
# `build()` reads `ctx.date_range` (register, analysis, statement, DSO,
# collection effectiveness). Backlog, delivered-not-invoiced and ageing are
# as-at positions and say so through `dropped_filters`.
SALES_PARAMS = {COMPANY: 'company_id'}
SALES_EXPORT_PARAMS = {COMPANY: 'company_id', DATE_RANGE: ('date_from', 'date_to')}
SALES_POSITION_PARAMS = {COMPANY: 'company_id'}

SALES_VIEWERS = ((F.SALES_REPORTS, F.VIEW),)

SALES = Tab(
    key='sales',
    label='Sales',
    icon='solar:hand-money-broken',
    service=ERP,
    order=65,
    description='Net sales, order backlog, what is owed and how fast it comes in.',
    filters=(COMPANY, DATE_RANGE),
    widgets=(
        Widget(
            key='sales.summary',
            label='Sales at a glance',
            kind='cards',
            service=ERP,
            endpoint='/api/analytics/sales/summary/',
            requires=SALES_VIEWERS,
            description=(
                'Net sales and credit notes for the period, the open order backlog, '
                'goods delivered but not invoiced, receivables and DSO.'
            ),
            refresh_seconds=300,
            filters=(COMPANY, DATE_RANGE),
            param_map=SALES_EXPORT_PARAMS,
            drilldown='/sales-management/sales-reports',
            order=10,
            exports=(
                Export(
                    label='Sales register',
                    service=ERP,
                    path='/api/sales/reports/sales-register/',
                    feature=F.SALES_REPORTS,
                    param_map=SALES_EXPORT_PARAMS,
                ),
                Export(
                    label='Open orders & backlog',
                    service=ERP,
                    path='/api/sales/reports/open-orders/',
                    feature=F.SALES_REPORTS,
                    param_map=SALES_POSITION_PARAMS,
                ),
                Export(
                    label='Delivered, not invoiced',
                    service=ERP,
                    path='/api/sales/reports/delivered-not-invoiced/',
                    feature=F.SALES_REPORTS,
                    param_map=SALES_POSITION_PARAMS,
                ),
                Export(
                    label='Days sales outstanding',
                    service=ERP,
                    path='/api/sales/reports/dso/',
                    feature=F.SALES_REPORTS,
                    param_map=SALES_EXPORT_PARAMS,
                ),
            ),
        ),
        Widget(
            key='sales.series',
            label='Revenue trend',
            kind='chart',
            service=ERP,
            endpoint='/api/analytics/sales/series/',
            requires=SALES_VIEWERS,
            description='Posted revenue per month off the ledger: sales documents, construction billing, other.',
            refresh_seconds=600,
            filters=(COMPANY,),
            param_map=SALES_PARAMS,
            order=20,
            exports=(
                Export(
                    label='Sales analysis',
                    service=ERP,
                    path='/api/sales/reports/sales-analysis/',
                    feature=F.SALES_REPORTS,
                    param_map=SALES_EXPORT_PARAMS,
                ),
            ),
        ),
        Widget(
            key='sales.customers',
            label='Top customers',
            kind='table',
            service=ERP,
            endpoint='/api/analytics/sales/customers/',
            requires=SALES_VIEWERS,
            description='Customers with the most net sales in the period, and what each still owes.',
            refresh_seconds=600,
            filters=(COMPANY, DATE_RANGE),
            param_map=SALES_EXPORT_PARAMS,
            drilldown='/sales-management/customers',
            order=30,
            exports=(
                Export(
                    label='Customer statement',
                    service=ERP,
                    path='/api/sales/reports/customer-statement/',
                    feature=F.SALES_REPORTS,
                    param_map=SALES_EXPORT_PARAMS,
                ),
            ),
        ),
        Widget(
            key='sales.ageing',
            label='Receivables by age',
            kind='chart',
            service=ERP,
            endpoint='/api/analytics/sales/ageing/',
            requires=SALES_VIEWERS,
            description='What customers owe today, by days past due, and the most overdue.',
            refresh_seconds=300,
            filters=(COMPANY,),
            param_map=SALES_PARAMS,
            drilldown='/sales-management/receivables',
            order=40,
            exports=(
                Export(
                    label='AR ageing',
                    service=ERP,
                    path='/api/sales/reports/ar-ageing/',
                    feature=F.SALES_REPORTS,
                    param_map=SALES_POSITION_PARAMS,
                ),
                Export(
                    label='Collection effectiveness',
                    service=ERP,
                    path='/api/sales/reports/collection-efficiency/',
                    feature=F.SALES_REPORTS,
                    param_map=SALES_EXPORT_PARAMS,
                ),
            ),
        ),
    ),
)


# Production, over ERP's plant chain: output, cost against standard, yield, WIP and
# capacity. Same parameter rules as sales: the period only to the reports whose
# `build()` reads `ctx.date_range`; WIP balance is an as-at position.
PRODUCTION_PARAMS = {COMPANY: 'company_id'}
PRODUCTION_EXPORT_PARAMS = {COMPANY: 'company_id', DATE_RANGE: ('date_from', 'date_to')}
PRODUCTION_POSITION_PARAMS = {COMPANY: 'company_id'}

PRODUCTION_VIEWERS = ((F.PRODUCTION_REPORTS, F.VIEW),)

PRODUCTION = Tab(
    key='production',
    label='Production',
    icon='solar:buildings-3-broken',
    service=ERP,
    order=67,
    description='What came off the line, what it cost against standard, yield, WIP and how busy the plants were.',
    filters=(COMPANY, DATE_RANGE),
    widgets=(
        Widget(
            key='production.summary',
            label='Production at a glance',
            kind='cards',
            service=ERP,
            endpoint='/api/analytics/production/summary/',
            requires=PRODUCTION_VIEWERS,
            description=(
                'Output at standard for the period, value yield of the orders completed, the variance on '
                'the orders closed, WIP at the period end and work-center utilisation.'
            ),
            refresh_seconds=300,
            filters=(COMPANY, DATE_RANGE),
            param_map=PRODUCTION_EXPORT_PARAMS,
            drilldown='/production-management/production-reports',
            order=10,
            exports=(
                Export(
                    label='Production output',
                    service=ERP,
                    path='/api/production/reports/production-output/',
                    feature=F.PRODUCTION_REPORTS,
                    param_map=PRODUCTION_EXPORT_PARAMS,
                ),
                Export(
                    label='Yield',
                    service=ERP,
                    path='/api/production/reports/production-yield/',
                    feature=F.PRODUCTION_REPORTS,
                    param_map=PRODUCTION_EXPORT_PARAMS,
                ),
                Export(
                    label='WIP balance',
                    service=ERP,
                    path='/api/production/reports/wip-balance/',
                    feature=F.PRODUCTION_REPORTS,
                    param_map=PRODUCTION_POSITION_PARAMS,
                ),
                Export(
                    label='Production order register',
                    service=ERP,
                    path='/api/production/reports/production-order-register/',
                    feature=F.PRODUCTION_REPORTS,
                    param_map=PRODUCTION_EXPORT_PARAMS,
                ),
            ),
        ),
        Widget(
            key='production.series',
            label='Output & variance trend',
            kind='chart',
            service=ERP,
            endpoint='/api/analytics/production/series/',
            requires=PRODUCTION_VIEWERS,
            description='Output at standard per month, and the variance on the orders closed each month.',
            refresh_seconds=600,
            filters=(COMPANY,),
            param_map=PRODUCTION_PARAMS,
            order=20,
            exports=(
                Export(
                    label='Cost per unit',
                    service=ERP,
                    path='/api/production/reports/cost-per-unit/',
                    feature=F.PRODUCTION_REPORTS,
                    param_map=PRODUCTION_EXPORT_PARAMS,
                ),
            ),
        ),
        Widget(
            key='production.items',
            label='Products',
            kind='table',
            service=ERP,
            endpoint='/api/analytics/production/items/',
            requires=PRODUCTION_VIEWERS,
            description='Products made in the period: output, standard against actual unit cost, and yield.',
            refresh_seconds=600,
            filters=(COMPANY, DATE_RANGE),
            param_map=PRODUCTION_EXPORT_PARAMS,
            drilldown='/production-management/production-orders',
            order=30,
            exports=(
                Export(
                    label='Material consumption vs BOM',
                    service=ERP,
                    path='/api/production/reports/material-consumption/',
                    feature=F.PRODUCTION_REPORTS,
                    param_map=PRODUCTION_EXPORT_PARAMS,
                ),
            ),
        ),
        Widget(
            key='production.work_centers',
            label='Work-center utilisation',
            kind='chart',
            service=ERP,
            endpoint='/api/analytics/production/work-centers/',
            requires=PRODUCTION_VIEWERS,
            description='Hours used against hours available on each work center, busiest first.',
            refresh_seconds=600,
            filters=(COMPANY, DATE_RANGE),
            param_map=PRODUCTION_EXPORT_PARAMS,
            drilldown='/production-management/work-centers',
            order=40,
            exports=(
                Export(
                    label='Work-center utilisation',
                    service=ERP,
                    path='/api/production/reports/work-center-utilisation/',
                    feature=F.PRODUCTION_REPORTS,
                    param_map=PRODUCTION_EXPORT_PARAMS,
                ),
                Export(
                    label='Absorption vs actual',
                    service=ERP,
                    path='/api/production/reports/absorption-vs-actual/',
                    feature=F.PRODUCTION_REPORTS,
                    param_map=PRODUCTION_EXPORT_PARAMS,
                ),
                Export(
                    label='Plant notional P&L',
                    service=ERP,
                    path='/api/production/reports/plant-pnl/',
                    feature=F.PRODUCTION_REPORTS,
                    param_map=PRODUCTION_EXPORT_PARAMS,
                ),
            ),
        ),
    ),
)


TABS = (WORKSPACE, HR, PAYROLL, PROJECTS, FINANCE, PROCUREMENT, SALES, PRODUCTION, INVENTORY, REQUISITION)


# ---------------------------------------------------------------------------
# Reads


def tab_keys():
    return tuple(tab.key for tab in TABS)


def get_tab(key):
    for tab in TABS:
        if tab.key == key:
            return tab
    return None


def visible_tabs(context):
    """
    Tabs with at least one widget the caller may see.

    A tab is not gated on a feature of its own: it is visible exactly when it has
    something to show. That avoids the failure where someone holds a module
    permission, sees the tab, and finds it empty.
    """
    result = []
    for tab in sorted(TABS, key=lambda t: t.order):
        widgets = tab.visible_widgets(context)
        if widgets:
            result.append((tab, widgets))
    return result


def serialize(context, base_urls, preferences=None):
    """
    The manifest payload.

    `base_urls` maps a service name to its public origin, so the frontend knows
    which host to call for an ERP widget without hardcoding a port.
    """
    preferences = preferences or {}
    tabs = []

    for tab, widgets in visible_tabs(context):
        tabs.append({
            'key': tab.key,
            'label': tab.label,
            'icon': tab.icon,
            'service': tab.service,
            'base_url': base_urls.get(tab.service),
            'order': tab.order,
            'description': tab.description,
            'filters': list(tab.filters),
            'widgets': [
                widget.serialize(context, tab.filters)
                for widget in sorted(widgets, key=lambda w: w.order)
            ],
        })

    default_tab = preferences.get('default_tab') or ''
    available = {entry['key'] for entry in tabs}
    if default_tab not in available:
        # A remembered tab the caller can no longer see must not strand them on
        # an empty screen.
        default_tab = next(
            (t.key for t in sorted(TABS, key=lambda t: t.order)
             if t.default and t.key in available),
            tabs[0]['key'] if tabs else '',
        )

    return {
        'catalog_version': CATALOG_VERSION,
        'tabs': tabs,
        'default_tab': default_tab,
        'approvals': _approvals_block(context, base_urls),
    }


def _approvals_block(context, base_urls):
    """
    The Approval Center, which is shell chrome rather than a tab.

    It spans both services and every module, so it does not belong inside any
    one tab's widget list: a user with only `analytics:view` should still see
    what is waiting on them. The frontend calls both endpoints and concatenates
    their `groups` -- both halves return the same envelope precisely so it can.

    And "a user with only `analytics:view`" is now literally true, where before
    this returned `None` for them and `ApprovalCenterPanel` rendered nothing at
    all. Work reaches this panel by SIGNATORY MEMBERSHIP -- configured in each
    module's signatory screen, granting no permission as a side effect -- so
    gating the block on `approval-center:view` hid the panel from approvers who
    had approvals waiting, with no indication anywhere that a panel existed. The
    two endpoints behind it accept the same pair of grants, and neither shows a
    caller a row they are not named on, so the widening is in the manifest and
    in both services or it is in none of them.

    `erp` is omitted when ERP's public origin is unknown, rather than emitted
    with a URL that resolves only inside the server's network and fails in every
    browser.
    """
    if not (context.has(F.APPROVAL_CENTER, F.VIEW) or context.has(F.ANALYTICS, F.VIEW)):
        return None

    sources = [{
        'service': HRM,
        'base_url': base_urls.get(HRM),
        'summary': '/api/dashboard/approvals/summary/',
        'queue': '/api/dashboard/approvals/queue/',
    }]

    erp_base = base_urls.get(ERP)
    if erp_base:
        sources.append({
            'service': ERP,
            'base_url': erp_base,
            'summary': '/api/analytics/approvals/summary/',
            'queue': '/api/analytics/approvals/queue/',
        })

    return {'refresh_seconds': 60, 'sources': sources}


def register_requirements():
    """
    Tell `manage_permissions/registry.py` about the pairs this catalogue checks.

    Necessary because the workspace checks permissions in TWO places, and only
    one of them is a decorator. `@require_permission` on an endpoint registers
    itself at import time; a widget's `requires` -- which is what actually
    decides whether a tile is offered, and expresses OR across several features
    that a decorator cannot -- is evaluated in Python and would be invisible to
    the registry.

    Invisible means ungrantable: `sync_permissions` creates `Permission` rows
    from the registry, and `reconcile_permissions --check` fails a deploy over
    anything a decorator needs but nobody can hold. A widget gated on a pair
    that no `Permission` row exists for would be permanently dark, with no error
    anywhere to say why.

    Export pairs are registered too, for the same reason: `<domain>-reports` x
    `export` decides whether a download button is drawn, separately from whether
    the chart above it is visible.
    """
    from manage_permissions.registry import register_requirement

    source = 'dashboard.manifest.catalog'
    for tab in TABS:
        for widget in tab.widgets:
            for feature, action in widget.requires:
                register_requirement(feature, action, source=f'{source}:{widget.key}')
            for export in widget.exports:
                register_requirement(
                    export.feature, export.action, source=f'{source}:{widget.key}.export',
                )

    # Checked in `manifest/views.py` rather than by any widget: the `?explain=1`
    # introspection that names denied tabs.
    register_requirement(F.ANALYTICS, F.ANALYSIS, source=f'{source}:explain')


def validate():
    """
    Assert the catalogue and the provider registry agree.

    Run from `DashboardConfig.ready()`. Failing at startup is the point: a widget
    whose `requires` disagrees with its provider is a permission bug that would
    otherwise show up as a tile that 403s for some users and not others.
    """
    from dashboard.core.provider import PROVIDERS

    problems = []
    seen = set()

    for tab in TABS:
        for widget in tab.widgets:
            if widget.key in seen:
                problems.append(f"Duplicate widget key: {widget.key}")
            seen.add(widget.key)

            # Every widget needs an endpoint: it is the only thing that tells the
            # client where to fetch. `provider` is additionally required for
            # widgets THIS service serves, because that is what lets the check
            # below compare the widget's gate against the provider's -- and it is
            # forbidden for widgets another service serves, whose providers are
            # not in this registry and would always look unregistered.
            if not widget.endpoint:
                problems.append(f"{widget.key}: has no endpoint, so nothing can fetch it.")
            if widget.service == HRM and not widget.provider and not widget.reuses:
                problems.append(
                    f"{widget.key}: is served by this app but names no provider, so its "
                    f"permissions cannot be checked against the code that enforces them. "
                    f"If it reuses an existing endpoint, say so in `reuses`."
                )
            if widget.reuses and widget.provider:
                problems.append(
                    f"{widget.key}: names a provider and also claims to reuse an "
                    f"existing endpoint; it cannot be both."
                )
            if widget.service != HRM and widget.provider:
                problems.append(
                    f"{widget.key}: is served by {widget.service} but names a local "
                    f"provider {widget.provider!r}."
                )
            if not widget.requires:
                problems.append(f"{widget.key}: has no `requires`, so it is ungated.")

            if widget.provider:
                provider = PROVIDERS.get(widget.provider)
                if provider is None:
                    problems.append(
                        f"{widget.key}: provider {widget.provider!r} is not registered."
                    )
                elif tuple(provider.requires) != tuple(widget.requires):
                    problems.append(
                        f"{widget.key}: `requires` {widget.requires} does not match "
                        f"provider {widget.provider!r} {tuple(provider.requires)}."
                    )

            for export in widget.exports:
                if not export.feature:
                    problems.append(f"{widget.key}: export {export.label!r} has no feature.")

    if problems:
        raise ValueError(
            'Dashboard catalogue is inconsistent:\n  - ' + '\n  - '.join(problems)
        )
    return True
