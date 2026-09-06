"""
Company/location filtering for every analytics queryset.

This exists because the failure it prevents already happened. In
`dashboard/views/hr_dashboard_views.py` the employee queryset was scoped to the
caller's companies and locations, and the attendance queryset sitting next to it
was filtered by date alone -- so every count, percentage, ranking and trend on a
permission-gated endpoint was computed over the whole database. The fix is not
to remember harder; it is to make an unscoped queryset unable to reach a
provider.

Three rules, and they are the whole design:

  1. `by_employee` applies company AND location, always. There is no argument
     that turns either off.
  2. An empty company grant yields `none()`. Fail closed, never open.
  3. A NULL location means company-wide, and is included when the caller is
     browsing their whole grant. `location__in=[...]` never matches NULL, which
     is why company-wide holidays were invisible and why employees with no
     working location silently vanished from headcount.

Rule 3 has one exception, and it is the important one: when the caller has
*explicitly selected* a location, NULL is excluded. Asking for "Dhaka" should
not return rows that are not attributed to anywhere. The difference is between
"show me everything I may see" (grant) and "show me this one place" (filter).
"""
from django.db.models import Q

from employee.models import EmployeeBasicInformation
# Reused rather than redeclared: the org chart already decided which statuses
# mean "still employed here", with the reasoning written down next to it. Two
# copies of that list would drift the first time someone adds a status.
from employee.utils.utils_employee_hierarchy.utils_hierarchy_graph import EMPLOYED_STATUSES


class ScopeFilter:
    """Applies a caller's company/location grant to any queryset."""

    def __init__(self, context):
        self.context = context

    # ------------------------------------------------------------------
    # the grant

    @property
    def company_ids(self):
        return self.context.scoped_company_ids

    @property
    def location_ids(self):
        return self.context.scoped_location_ids

    @property
    def location_is_explicit(self):
        """True when the caller named one location rather than browsing the grant."""
        return self.context.location_id is not None

    def _location_predicate(self, path, include_null):
        """
        The location half of a scope filter, or `None` when there is nothing to apply.

        Returns `None` -- meaning "do not filter by location" -- when the caller
        holds no location grant at all. That is a real configuration: an employee
        with no working location and no extended location grants holds companies
        only. Filtering on an empty list would hand them an empty dashboard for
        a company they can legitimately see.
        """
        if not self.location_ids:
            return None
        predicate = Q(**{f'{path}__in': self.location_ids})
        if include_null and not self.location_is_explicit:
            predicate |= Q(**{f'{path}__isnull': True})
        return predicate

    # ------------------------------------------------------------------
    # employee-rooted querysets

    def employees(self, queryset=None, active_only=True):
        """
        The canonical "employees this caller may see" queryset.

        Every workforce, attendance, leave and payroll provider starts here, so
        that headcount on one card and the denominator of a rate on another are
        the same population by construction.
        """
        queryset = EmployeeBasicInformation.objects.all() if queryset is None else queryset
        if not self.company_ids:
            return queryset.none()

        queryset = queryset.filter(employee_company__in=self.company_ids)
        location = self._location_predicate('employee_working_location', include_null=True)
        if location is not None:
            queryset = queryset.filter(location)
        if active_only:
            queryset = queryset.filter(employee_status__in=EMPLOYED_STATUSES)
        if self.context.department_id is not None:
            queryset = queryset.filter(employee_department_id=self.context.department_id)
        return queryset

    def by_employee(self, queryset, path='employee'):
        """
        Scope any queryset that hangs off an employee -- attendance, leave,
        payroll records, approvals.

        Applies company and location together. This is the method that makes the
        original data leak impossible to reintroduce: an `AttendanceRecord`
        queryset cannot reach a provider without passing through here.
        """
        if not self.company_ids:
            return queryset.none()

        prefix = f'{path}__' if path else ''
        queryset = queryset.filter(**{f'{prefix}employee_company__in': self.company_ids})

        location = self._location_predicate(
            f'{prefix}employee_working_location', include_null=True,
        )
        if location is not None:
            queryset = queryset.filter(location)
        if self.context.department_id is not None:
            queryset = queryset.filter(**{f'{prefix}employee_department_id': self.context.department_id})
        return queryset

    # ------------------------------------------------------------------
    # company-rooted querysets

    def by_company(self, queryset, path='company'):
        """Scope a queryset that carries a company FK directly."""
        if not self.company_ids:
            return queryset.none()
        return queryset.filter(**{f'{path}__in': self.company_ids})

    def by_company_location(self, queryset, company_path='company', location_path='location',
                            include_null_location=True):
        """
        Scope a queryset carrying both a company and a nullable location.

        `include_null_location=True` is the default because in this schema a NULL
        location means "applies to the whole company" -- a company-wide holiday,
        a shift with no location restriction. `Holiday` is the concrete case:
        filtering it with `location__in=[...]` hid every company-wide holiday
        from the HR dashboard, and the `Q(location__isnull=True)` added later to
        fix it ran after the base filter had already excluded them.
        """
        if not self.company_ids:
            return queryset.none()

        queryset = queryset.filter(**{f'{company_path}__in': self.company_ids})
        location = self._location_predicate(location_path, include_null=include_null_location)
        if location is not None:
            queryset = queryset.filter(location)
        return queryset

    # ------------------------------------------------------------------
    # helpers for providers that need the ids rather than a queryset

    def visible_employee_ids(self, active_only=True):
        return list(self.employees(active_only=active_only).values_list('employee_id', flat=True))

    def assert_can_see(self, company_id=None, location_id=None):
        """
        Guard for a drill-down that names an entity directly.

        Delegates to `PrivateUserData.can_action`, so the message and the
        exception type match the rest of the codebase rather than inventing a
        second convention.
        """
        from system_manager.utils.private_user_data import PrivateUserData

        if company_id is not None:
            PrivateUserData.can_action(self.context.request, company_id, location_id)
