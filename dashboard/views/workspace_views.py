"""
My Workspace endpoints.

Four actions, four providers, no logic. `AnalyticsViewSetMixin.serve` builds the
context, re-checks the provider's own `requires`, runs it and wraps failures in
a safe envelope -- so the exception handling that the six legacy dashboard
actions each got wrong (returning `str(e)` and the model names inside it to the
client, with HTTP 500) is written once and cannot be forgotten here.

Gated on `analytics:view`, the workspace's own feature, because everything these
return is the caller's own record. There is no scope to widen and no subject to
choose: the provider forces the employee to the authenticated one.
"""
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated

from manage_permissions.manage_permission_decorators import require_permission

from dashboard.core import features as F
from dashboard.views.analytics_views import AnalyticsViewSetMixin


class WorkspaceViewSet(AnalyticsViewSetMixin, viewsets.ViewSet):
    """`/api/dashboard/me/*`"""

    permission_classes = [IsAuthenticated]

    @require_permission([F.ANALYTICS], [F.VIEW])
    @action(detail=False, methods=['GET'], url_path='summary')
    def summary(self, request):
        return self.serve('me.summary')

    @require_permission([F.ANALYTICS], [F.VIEW])
    @action(detail=False, methods=['GET'], url_path='calendar')
    def calendar(self, request):
        return self.serve('me.calendar')

    @require_permission([F.ANALYTICS], [F.VIEW])
    @action(detail=False, methods=['GET'], url_path='requests')
    def requests(self, request):
        return self.serve('me.requests')

    @require_permission([F.ANALYTICS], [F.VIEW])
    @action(detail=False, methods=['GET'], url_path='org-graph')
    def org_graph(self, request):
        """
        The caller's own reporting line.

        Deliberately not gated on `employee-hierarchy:view`: an ordinary
        employee does not hold that, and would never see their own manager. What
        makes this safe is not the permission but the provider, which forces the
        subject to `request.user`'s employee and accepts no subject parameter.
        The org-wide boards on HR Analytics use the hierarchy module's own
        endpoint and its own permission.
        """
        return self.serve('me.org_graph')
