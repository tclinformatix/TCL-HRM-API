"""
The legacy employee dashboard endpoints, retired.

All three now answer 410 with a ``Link`` to their successor. The page that
called them is gone; ``/dashboards/analytics`` is the analytics workspace and
its My Workspace tab covers what this served.

``employee-calendar`` is the reason the bodies are gone rather than merely
deprecated. When it could not resolve the caller it fell through to an arbitrary
active employee and returned that person's leave, salary payments and loan
repayments -- reachable by any authenticated user without an employee profile,
because ``analytics`` is a public feature. ``me/calendar/`` cannot do this: the
subject is ``request.user``, with no fallback and no subject parameter.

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


class EmployeeDashboardViewSet(AuditLogMixin, viewsets.ViewSet):
    permission_classes = [IsAuthenticated]

    # ``employee-hierarchy-tree/`` is gone.
    #
    # It walked the reporting graph with an unbounded, cycle-unsafe recursion --
    # one query per node, per level, with no depth cap and no visited set, so a
    # 500-person org issued thousands of queries and a stored reporting loop hung
    # the request. `HierarchyGraphBuilder` replaces it: one edge query, an
    # in-memory walk, a traversal cap and explicit cycle detection.
    #
    # 410 rather than 404, and rather than silence. A caller that still asks is
    # told the resource is deliberately gone and where the replacement lives,
    # which is the difference between "you have a stale client" and "the server
    # is broken". The `Link` header carries the successor so a machine consumer
    # can follow it. The route is kept for one release and then removed with the
    # rest of this ViewSet.
    @require_permission(['analytics'], ['view'])
    @action(detail=False, methods=['GET'], url_name='employee-hierarchy-tree',
            url_path='employee-hierarchy-tree')
    def employee_hierarchy_tree(self, request):
        response = Response(
            {
                'error': 'This endpoint has been removed.',
                'code': 'endpoint_gone',
                'successor': '/api/dashboard/me/org-graph/',
                'detail': (
                    'Use /api/dashboard/me/org-graph/ for your own reporting line, '
                    'or /api/employee/employee-hierarchy/graph/ for a company or '
                    'department graph.'
                ),
            },
            status=status.HTTP_410_GONE,
        )
        response['Link'] = '</api/dashboard/me/org-graph/>; rel="successor-version"'
        response['Deprecation'] = 'true'
        return response

    # RETIRED -- and this one disclosed another person's data.
    #
    # When it could not resolve the caller it fell through to
    # `EmployeeBasicInformation.objects.filter(employee_status='Active').first()`
    # and returned THAT employee's calendar: their leave, their salary payments,
    # their loan repayments. Reachable by any authenticated user without an
    # employee profile, because `analytics` is a public feature.
    #
    # `me/calendar/` cannot do this: the subject is `request.user`, there is no
    # fallback and no subject parameter.
    @require_permission(['analytics'],['view'])
    @action(detail=False, methods=['GET'], url_name='employee-calendar', url_path='employee-calendar')
    def employee_calendar(self, request):
        return gone(
            '/api/dashboard/me/calendar/',
            'Use /api/dashboard/me/calendar/. It resolves the subject from request.user and takes no employee parameter.',
        )

    @require_permission(['analytics'],['view'])
    @action(detail=False, methods=['GET'], url_name='employee-summary-stats', url_path='employee-summary-stats')
    def employee_summary_stats(self, request):
        return gone(
            '/api/dashboard/me/summary/',
            'Use /api/dashboard/me/summary/.',
        )
