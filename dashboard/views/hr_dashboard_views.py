"""
The legacy HR dashboard endpoints, retired.

All four now answer 410 with a ``Link`` to their successor. The page that called
them -- 4,519 lines of inline fetch and inline Chart.js -- is gone;
``/dashboards/hr-dashboard`` redirects into the analytics workspace's HR tab,
and every panel it drew is a widget served by a provider that scopes its own
queryset.

The route is kept rather than deleted so a stale client learns where things
moved instead of collecting a 404 among all the other 404s. The bodies are gone
because two of them were not merely superseded: ``attendace-analytics`` returned
attendance for every company when its optional ``company_id`` was omitted, and
``pending-requests`` applied no company or location scoping at all. A retired
page does not close an endpoint -- this does.

The removed implementations are kept at ``dashboard/legacy/`` as ``.py.bak``
files, outside the import path, until the workspace has run for a release.
"""
from business_company.utils_audit import AuditLogMixin
from rest_framework.decorators import action
from rest_framework import viewsets, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from manage_permissions.manage_permission_decorators import require_permission


def gone(successor, detail):
    """
    A 410 naming what replaced this endpoint.

    410 rather than 404: a caller that still asks is told the resource is
    deliberately gone rather than left to wonder whether the server is broken,
    and the ``Link`` header carries the successor so a machine consumer can
    follow it. Rather than silence, too -- deleting the route outright turns a
    stale client into a mystery 404 among all the other 404s.
    """
    response = Response(
        {
            'error': 'This endpoint has been removed.',
            'code': 'endpoint_gone',
            'successor': successor,
            'detail': detail,
        },
        status=status.HTTP_410_GONE,
    )
    response['Link'] = f'<{successor}>; rel="successor-version"'
    response['Deprecation'] = 'true'
    return response


class HRDashboardViewSet(AuditLogMixin, viewsets.ViewSet):

    permission_classes = [IsAuthenticated]

    @require_permission(['hr-dashboard'],['view'])
    @action(detail=False, methods=['GET'], url_name='employees-on-leave', url_path='employees-on-leave')
    def employees_on_leave(self, request):
        return gone(
            '/api/dashboard/hr/leave/summary/',
            'Use /api/dashboard/hr/leave/summary/, which scopes to your own companies and locations and tests leave dates by overlap rather than containment.',
        )

    @require_permission(['hr-dashboard'],['view'])
    @action(detail=False, methods=['GET'], url_name='holidays-list', url_path='holidays-list')
    def holidays_list(self, request):
        return gone(
            '/api/dashboard/me/calendar/',
            'Holidays appear on /api/dashboard/me/calendar/ for an individual and are managed at /api/service_attendance/company-holiday/. Company-wide holidays are resolved through HolidayCalendar, which does not lose them when a location is supplied.',
        )

    # RETIRED -- and this one was a live cross-company read, not merely stale.
    #
    # `attendance_queryset` began as `AttendanceRecord.objects.filter(date__gte=,
    # date__lte=)` -- the whole table -- and was narrowed only when the CALLER
    # supplied `company_id` or `location_id`, which were never checked against
    # the caller's grant. Omitting them returned every company's attendance;
    # supplying somebody else's returned theirs. The employee queryset sitting
    # beside it was scoped correctly, so every percentage divided one population
    # by another.
    #
    # Retiring the route is what closes that. The page that called it is gone,
    # but a gone page does not close an endpoint.
    @require_permission(['hr-dashboard'],['view'])
    @action(detail=False, methods=['GET'], url_name='attendance-analytics', url_path='attendace-analytics')
    def attendance_analytics(self, request):
        return gone(
            '/api/dashboard/hr/attendance/summary/',
            'Use /api/dashboard/hr/attendance/summary/, /series/ and /breakdown/. They scope every queryset to your grant and compute the rate over days actually owed.',
        )

    # RETIRED. Superseded by the Approval Center. Its own docstring listed the
    # defects: no company or location scoping at all, four blocks building
    # `detailed_url` from a leaked loop variable, two blocks querying tables
    # nothing writes any more, and absolute links baked in from the environment.
    @require_permission(['hr-dashboard'],['view'])
    @action(detail=False, methods=['GET'], url_name='pending-requests', url_path='pending-requests')
    def pending_requests(self, request):
        return gone(
            '/api/dashboard/approvals/summary/',
            'Use /api/dashboard/approvals/summary/ and /queue/ for HRM approvals, and /api/analytics/approvals/* on ERP for the rest.',
        )
