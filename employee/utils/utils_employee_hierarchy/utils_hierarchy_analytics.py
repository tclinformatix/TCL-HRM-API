"""
Reporting-hierarchy analytics and integrity reporting.

Both are company-scoped. The endpoints these replace aggregated across every
company in the database and presented the result as though it described the
caller's own organisation.
"""

import math

from django.db.models import Avg, Count, F, Max, Min, Q

from employee.models import EmployeeBasicInformation, EmployeeReportingHierarchy
from employee.utils.utils_employee_hierarchy.utils_hierarchy_graph import HierarchyGraphBuilder
from system_manager.utils.audit_log import AuditLogMixin
from system_manager.utils.private_user_data import PrivateUserData
from rest_framework.exceptions import ValidationError

MODEL_NAME = 'EmployeeReportingHierarchy'

# Integrity sections are paged because they scale with headcount, not with the
# size of the problem: a company with 350 staff and no reporting lines set up
# produces a 350-row section, which is not something to send or render whole.
DEFAULT_ISSUE_PAGE_SIZE = 10
MAX_ISSUE_PAGE_SIZE = 100


class HierarchyAnalyticsUtils(AuditLogMixin):

    def __init__(self, request):
        self.request = request

    def _require_company(self):
        company_id = self.request.query_params.get('company_id')
        if not company_id:
            raise ValidationError("Company ID is required")
        PrivateUserData.can_action(self.request, company_id)
        return company_id

    def _scoped(self, company_id):
        return EmployeeReportingHierarchy.objects.filter(
            Q(company_id=company_id) |
            Q(company__isnull=True, employee__employee_company_id=company_id)
        )

    def _page(self, key, queryset, serialise):
        """
        One page of an integrity section.

        Each section pages independently on `<key>_page`, because the UI is an
        accordion -- the reader opens one section and pages through it while the
        others stay collapsed. A single shared page number would reset the section
        they are reading every time they touched another.

        `count` is the FULL size of the section, not the size of the page: it
        drives both the accordion badge and the issue total, and those have to
        describe the problem rather than the slice.
        """
        params = self.request.query_params

        try:
            page = max(int(params.get(f'{key}_page', 1)), 1)
        except (TypeError, ValueError):
            page = 1

        try:
            page_size = int(params.get('issue_page_size', DEFAULT_ISSUE_PAGE_SIZE))
        except (TypeError, ValueError):
            page_size = DEFAULT_ISSUE_PAGE_SIZE
        page_size = min(max(page_size, 1), MAX_ISSUE_PAGE_SIZE)

        count = queryset.count()
        total_pages = math.ceil(count / page_size) if count else 0

        # A page number past the end returns the last page rather than nothing --
        # otherwise shrinking a section (by fixing rows) strands the reader on an
        # empty page with no way back.
        if total_pages and page > total_pages:
            page = total_pages

        offset = (page - 1) * page_size
        return {
            'count': count,
            'page': page,
            'page_size': page_size,
            'total_pages': total_pages,
            'results': [serialise(row) for row in queryset[offset:offset + page_size]],
        }

    # ------------------------------------------------------------------

    def analytics(self):
        company_id = self._require_company()
        active = self._scoped(company_id).filter(is_active=True)

        managed = active.filter(manager__isnull=False)

        spans = managed.values('manager_id').annotate(subordinate_count=Count('id'))
        span_summary = spans.aggregate(
            avg_subordinates=Avg('subordinate_count'),
            max_subordinates=Max('subordinate_count'),
            min_subordinates=Min('subordinate_count'),
        )

        levels = {
            row['hierarchy_level']: row['count']
            for row in active.values('hierarchy_level').annotate(count=Count('id')).order_by('hierarchy_level')
        }

        top_managers = list(
            managed.values('manager__employee_id', 'manager__employee_first_name',
                           'manager__employee_last_name')
            .annotate(subordinate_count=Count('id'))
            .order_by('-subordinate_count')[:5]
        )

        depth = active.aggregate(max_level=Max('hierarchy_level'), min_level=Min('hierarchy_level'))

        # Employees on the payroll with no reporting line at all -- the number the
        # old analytics endpoint could not produce, and the one HR actually chases.
        employees_in_company = EmployeeBasicInformation.objects.filter(
            employee_company_id=company_id, employee_status='Active',
        )
        employees_with_lines = set(active.values_list('employee__employee_id', flat=True))
        unmanaged_count = employees_in_company.exclude(
            employee_id__in=employees_with_lines,
        ).count()

        data = {
            'total_reporting_lines': active.count(),
            'total_employees': len(employees_with_lines),
            'total_managers': managed.values('manager_id').distinct().count(),
            'hierarchy_levels': levels,
            'employees_without_manager': active.filter(manager__isnull=True).count(),
            'employees_without_any_reporting_line': unmanaged_count,
            'managers_with_most_subordinates': top_managers,
            'average_span_of_control': round(span_summary['avg_subordinates'] or 0, 2),
            'max_span_of_control': span_summary['max_subordinates'] or 0,
            'min_span_of_control': span_summary['min_subordinates'] or 0,
            'max_hierarchy_level': depth['max_level'] or 0,
            'min_hierarchy_level': depth['min_level'] or 0,
            'primary_lines': active.filter(is_primary=True).count(),
            'secondary_lines': active.filter(is_primary=False, manager__isnull=False).count(),
        }

        self.log_action(
            request=self.request, action='READ', model_name=MODEL_NAME,
            record_id=f'analytics_company_{company_id}',
        )
        return data

    # ------------------------------------------------------------------

    def integrity(self):
        """
        Problems a person has to resolve, as opposed to problems the constraints
        already prevent.

        Duplicates and self-reports cannot be written any more, but they are still
        reported: a database migrated from before 0038, or one repaired with the
        management command, should be able to show that it is clean.
        """
        company_id = self._require_company()
        active = self._scoped(company_id).filter(is_active=True)

        duplicates_qs = active.values('employee__employee_id', 'hierarchy_level').annotate(
            count=Count('id'),
        ).filter(count__gt=1).order_by('employee__employee_id', 'hierarchy_level')

        self_reporting_qs = active.filter(employee=F('manager')).order_by(
            'employee__employee_id',
        ).values_list('employee__employee_id', flat=True)

        employees_with_lines = set(active.values_list('employee__employee_id', flat=True))

        # An employee whose manager holds no reporting line of their own: the chain
        # stops there, so approvals above that point silently have nobody in them.
        #
        # `employees_with_lines` is already in memory, so this is an `exclude` on
        # the database rather than the per-row Python loop it replaced -- which
        # matters because the page is now sliced, and slicing a Python list still
        # costs a full scan.
        managers_without_lines_qs = active.filter(manager__isnull=False).exclude(
            manager__employee_id__in=employees_with_lines,
        ).select_related('employee', 'manager').order_by('employee__employee_id')

        unmanaged_qs = EmployeeBasicInformation.objects.filter(
            employee_company_id=company_id, employee_status='Active',
        ).exclude(employee_id__in=employees_with_lines).select_related(
            'employee_department', 'employee_designation',
        ).order_by('employee_id')

        inactive_managers_qs = active.filter(manager__isnull=False).exclude(
            manager__employee_status='Active',
        ).select_related('employee', 'manager').order_by('employee__employee_id')

        cycles = HierarchyGraphBuilder.find_cycles()

        data = {
            'duplicate_active_levels': self._page('duplicate_active_levels', duplicates_qs, lambda row: {
                'employee_id': row['employee__employee_id'],
                'hierarchy_level': row['hierarchy_level'],
                'count': row['count'],
            }),
            'self_reporting': self._page('self_reporting', self_reporting_qs, lambda v: v),
            'managers_without_reporting_lines': self._page(
                'managers_without_reporting_lines', managers_without_lines_qs, lambda row: {
                    'employee_id': row.employee.employee_id,
                    'employee_name': row.employee.employee_full_name(),
                    'manager_id': row.manager.employee_id,
                    'manager_name': row.manager.employee_full_name(),
                    'issue': 'Manager has no reporting line of their own',
                }),
            'employees_without_reporting_line': self._page(
                'employees_without_reporting_line', unmanaged_qs, lambda employee: {
                    'employee_id': employee.employee_id,
                    'employee_name': employee.employee_full_name(),
                    'department': (
                        employee.employee_department.name if employee.employee_department else None
                    ),
                    'designation': (
                        employee.employee_designation.title if employee.employee_designation else None
                    ),
                }),
            'lines_managed_by_inactive_employees': self._page(
                'lines_managed_by_inactive_employees', inactive_managers_qs, lambda row: {
                    'employee_id': row.employee.employee_id,
                    'employee_name': row.employee.employee_full_name(),
                    'manager_id': row.manager.employee_id,
                    'manager_name': row.manager.employee_full_name(),
                    'manager_status': row.manager.employee_status,
                    'issue': 'Manager is no longer an active employee',
                }),
            'cycles': cycles,
        }

        # The headline count is the total across every section, NOT the number of
        # rows returned -- with paging those differ by an order of magnitude, and a
        # badge reading "10 issues" when 334 employees are unassigned would be
        # worse than no badge at all.
        data['issue_count'] = sum(
            section['count'] for section in data.values() if isinstance(section, dict)
        ) + len(cycles)

        self.log_action(
            request=self.request, action='READ', model_name=MODEL_NAME,
            record_id=f'integrity_company_{company_id}',
        )
        return data
