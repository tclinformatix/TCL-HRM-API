"""
The request-scoped context every workforce report shares.

Attendance, leave, employee and approval reports all ask the same four
questions before they ask their own: which company, which locations, which
department, which window. Answering them four times would be four chances to
answer them differently, and the difference that matters is not cosmetic --
a report is a bulk export, so a scoping rule that is one clause looser here
than on the dashboard hands out a whole company's roster.

So this does not re-derive scope. It builds the *same* ``AnalyticsContext``
the dashboard providers are built from and wraps the *same* ``ScopeFilter``,
which means:

  * the population behind a report is the population behind the widget that
    links to it, by construction rather than by review;
  * an out-of-scope ``company_id`` raises ``ScopeDenied`` -> 403 here exactly
    as it does on the dashboard, rather than quietly returning an empty
    report (an empty report is indistinguishable from "that company has no
    data", which is itself a disclosure);
  * the NULL-location rule -- a NULL working location means company-wide and
    is included when browsing the grant, excluded when one location is named
    -- is applied once, in ``ScopeFilter``, and cannot drift.

The report-only filters (designation, free-text search, employment status,
as-at date) are parsed here, because the dashboard has no equivalent of them.
"""

from django.core.exceptions import ValidationError
from django.db.models import Q

from business_company.models import Company, CompanyDepartment, CompanyLocation, Designation
from dashboard.core import params as param_utils
from dashboard.core.context import AnalyticsContext
from dashboard.core.scope import ScopeFilter
from employee.models import EmployeeBasicInformation
from employee.utils.utils_employee_hierarchy.utils_hierarchy_graph import EMPLOYED_STATUSES
from report_engine.formatting import fmt_date

#: Employment statuses a workforce report may be filtered to. Kept as the
#: model's own choices rather than a second list.
EMPLOYMENT_STATUSES = tuple(
    value for value, _ in EmployeeBasicInformation.EMPLOYMENT_STATUS_CHOICE_LIST
)


class WorkforceReportContext:
    """Resolves the filters for one workforce report request."""

    def __init__(self, request):
        self.request = request
        self._analytics = None

    # ── the shared analytics context ────────────────────────────────────────
    @property
    def analytics(self):
        """
        Built lazily, and that is deliberate.

        ``BaseSectionReport.__init__`` constructs the context, and the view
        mixin evaluates ``self.report`` *before* entering its ``try`` -- so a
        ``ScopeDenied`` raised during construction would escape the handler and
        surface as an unhandled 500. Deferring the build to the first read moves
        it inside ``build()``, which runs under the handler.
        """
        if self._analytics is None:
            self._analytics = AnalyticsContext.build(self.request)
        return self._analytics

    @property
    def scope(self):
        return ScopeFilter(self.analytics)

    # ── company ─────────────────────────────────────────────────────────────
    def resolve_company(self, params=None, required=False):
        """
        The company this report covers, or ``None`` for an all-companies view.

        The id has already been checked against the caller's grant by
        ``AnalyticsContext.build``; this only turns it into the instance the
        renderers need for the letterhead.
        """
        company_id = self.analytics.company_id
        if company_id is None:
            if required:
                raise ValidationError("'company_id' is required for this report.")
            return None
        company = Company.objects.filter(pk=company_id).first()
        if company is None:
            raise ValidationError(f"Company '{company_id}' does not exist.")
        return company

    # ── population ──────────────────────────────────────────────────────────
    def employees(self, params, active_only=True, queryset=None):
        """
        The employees this report covers.

        Company, location and department come from ``ScopeFilter`` -- the same
        call the dashboard makes. Designation, search and employment status are
        report-only narrowings applied on top.

        ``active_only`` follows the org chart's ``EMPLOYED_STATUSES``. A report
        that deliberately covers leavers (headcount movement, employee master
        with a status filter) passes ``False`` and says so on its parameter
        block.
        """
        queryset = self.scope.employees(queryset=queryset, active_only=active_only)

        designation_id = self._int(params, 'designation')
        if designation_id is not None:
            queryset = queryset.filter(employee_designation_id=designation_id)

        status = self._str(params, 'employee_status')
        if status:
            if status not in EMPLOYMENT_STATUSES:
                raise ValidationError(f"'{status}' is not an employment status.")
            queryset = queryset.filter(employee_status=status)

        search = self._str(params, 'search')
        if search:
            queryset = queryset.filter(
                Q(employee_id__icontains=search)
                | Q(employee_first_name__icontains=search)
                | Q(employee_middle_name__icontains=search)
                | Q(employee_last_name__icontains=search)
            )
        return queryset.select_related(
            'employee_company', 'employee_department', 'employee_designation',
            'employee_working_location',
        )

    # ── window ──────────────────────────────────────────────────────────────
    @property
    def date_from(self):
        return self.analytics.date_from

    @property
    def date_to(self):
        return self.analytics.date_to

    def as_of(self, params):
        """
        The as-at date. ``as_of_date`` is the hub's filter key; ``as_of`` is the
        dashboard's. Both are accepted so a dashboard export button and a hub
        filter panel reach the same report without either side translating.
        """
        explicit = param_utils.get_date(params, 'as_of_date')
        return explicit or self.analytics.as_of

    def year(self, params, default=None):
        value = self._int(params, 'year')
        if value is None:
            return default if default is not None else self.analytics.as_of.year
        if not 1900 <= value <= 2999:
            raise ValidationError(f"'{value}' is not a year.")
        return value

    # ── the parameter block every report prints ─────────────────────────────
    def info(self, params, extra=None, period=True, as_of=None):
        """
        The ``info`` section's data, identical across the four modules.

        Every narrowing that was applied is named here, including the ones the
        caller did not set -- "All departments" is a fact about the report in
        front of you, and leaving it out is how two documents with different
        populations end up looking alike.
        """
        analytics = self.analytics
        data = {}

        company = self.resolve_company(params)
        data['Company'] = company.name if company else 'All permitted companies'

        location_id = analytics.location_id
        if location_id is not None:
            location = CompanyLocation.objects.filter(pk=location_id).first()
            data['Location'] = location.name if location else str(location_id)
        else:
            data['Location'] = 'All permitted locations'

        department_id = analytics.department_id
        if department_id is not None:
            department = CompanyDepartment.objects.filter(pk=department_id).first()
            data['Department'] = department.name if department else str(department_id)
        else:
            data['Department'] = 'All departments'

        designation_id = self._int(params, 'designation')
        if designation_id is not None:
            designation = Designation.objects.filter(pk=designation_id).first()
            data['Designation'] = designation.title if designation else str(designation_id)

        status = self._str(params, 'employee_status')
        if status:
            data['Employment Status'] = status

        search = self._str(params, 'search')
        if search:
            data['Employee Search'] = search

        if period:
            data['Period'] = f'{fmt_date(analytics.date_from)} to {fmt_date(analytics.date_to)}'
        if as_of is not None:
            data['As At'] = fmt_date(as_of)

        data.update(extra or {})
        return data

    # ── parsing helpers ─────────────────────────────────────────────────────
    @staticmethod
    def _str(params, key):
        value = (params or {}).get(key)
        return value.strip() if isinstance(value, str) and value.strip() else None

    @staticmethod
    def _int(params, key):
        return param_utils.get_int(params or {}, key)


#: Re-exported so a report module needs one import line for its statuses.
__all__ = ['WorkforceReportContext', 'EMPLOYMENT_STATUSES', 'EMPLOYED_STATUSES']
