"""
Approval report routes.

A slug here must match the registry's, or the hub renders a card whose buttons
404 -- which is why a test asserts the two lists agree.
"""

from hr_reports.routes import module_routes

from .approval_workload.views import ApprovalWorkloadReportViewSet
from .catalogue.views import ApprovalReportCatalogueViewSet

REPORT_VIEWSETS = {
    'approval-workload': ApprovalWorkloadReportViewSet,
}

approval_report_routes = module_routes(
    ApprovalReportCatalogueViewSet, 'approval-reports', REPORT_VIEWSETS,
)
