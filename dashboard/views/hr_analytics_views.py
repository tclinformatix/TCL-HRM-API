"""
HR Analytics endpoints.

Nine actions, nine providers, no logic — the scoping, the arithmetic and the
error shaping all live behind `AnalyticsViewSetMixin.serve`.

Gated on `hr-dashboard:view`, the same feature the endpoints these replace used,
so no role needs re-granting. What changed is not who may call them but what
they get back: every queryset behind these is built through `ScopeFilter`, which
applies company AND location and cannot be asked not to.
"""
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated

from manage_permissions.manage_permission_decorators import require_permission

from dashboard.core import features as F
from dashboard.views.analytics_views import AnalyticsViewSetMixin


class HRAnalyticsViewSet(AnalyticsViewSetMixin, viewsets.ViewSet):
    """`/api/dashboard/hr/*`"""

    permission_classes = [IsAuthenticated]

    @require_permission([F.HR_DASHBOARD], [F.VIEW])
    @action(detail=False, methods=['GET'], url_path='workforce/summary')
    def workforce_summary(self, request):
        return self.serve('hr.workforce_summary')

    @require_permission([F.HR_DASHBOARD], [F.VIEW])
    @action(detail=False, methods=['GET'], url_path='workforce/breakdown')
    def workforce_breakdown(self, request):
        return self.serve('hr.workforce_breakdown')

    @require_permission([F.HR_DASHBOARD], [F.VIEW])
    @action(detail=False, methods=['GET'], url_path='workforce/series')
    def headcount_series(self, request):
        """
        Headcount, joiners and leavers per bucket.

        Under `workforce/` rather than beside `workforce/summary` as a parameter,
        because it answers a different question over a different shape: the
        summary is one window, this is a curve across it.
        """
        return self.serve('hr.headcount_series')

    @require_permission([F.HR_DASHBOARD], [F.VIEW])
    @action(detail=False, methods=['GET'], url_path='attendance/summary')
    def attendance_summary(self, request):
        return self.serve('hr.attendance_summary')

    @require_permission([F.HR_DASHBOARD], [F.VIEW])
    @action(detail=False, methods=['GET'], url_path='attendance/series')
    def attendance_series(self, request):
        return self.serve('hr.attendance_series')

    @require_permission([F.HR_DASHBOARD], [F.VIEW])
    @action(detail=False, methods=['GET'], url_path='attendance/breakdown')
    def attendance_breakdown(self, request):
        return self.serve('hr.attendance_breakdown')

    @require_permission([F.HR_DASHBOARD], [F.VIEW])
    @action(detail=False, methods=['GET'], url_path='leave/summary')
    def leave_summary(self, request):
        return self.serve('hr.leave_summary')

    @require_permission([F.HR_DASHBOARD], [F.VIEW])
    @action(detail=False, methods=['GET'], url_path='data-quality')
    def data_quality(self, request):
        return self.serve('hr.data_quality')

    @require_permission([F.HR_DASHBOARD], [F.VIEW])
    @action(detail=False, methods=['GET'], url_path='hierarchy')
    def hierarchy(self, request):
        """
        Company-wide and department-wise boards.

        Distinct from the workspace's `me/org-graph/`: that one forces the
        subject to the caller and is open to any employee, this one draws whole
        branches of the organisation and is gated behind HR's own feature.
        """
        return self.serve('hr.hierarchy')
