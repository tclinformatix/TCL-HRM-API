"""
Leave report routes.

A slug here must match the registry's, or the hub renders a card whose buttons
404 -- which is why a test asserts the two lists agree.

Named ``leave_section_report_routes`` because ``service_leave_management/urls.py``
already binds ``leave_report_routes`` to a handful of older summary and PDF-download
endpoints under the same ``reports/`` prefix. Those keep working: the two lists are
concatenated at the mount point and no path collides.
"""

from hr_reports.routes import module_routes

from .catalogue.views import LeaveReportCatalogueViewSet
from .leave_balance.views import LeaveBalanceReportViewSet
from .leave_liability.views import LeaveLiabilityReportViewSet
from .leave_register.views import LeaveRegisterReportViewSet

REPORT_VIEWSETS = {
    'leave-register': LeaveRegisterReportViewSet,
    'leave-balance': LeaveBalanceReportViewSet,
    'leave-liability': LeaveLiabilityReportViewSet,
}

leave_section_report_routes = module_routes(
    LeaveReportCatalogueViewSet, 'leave-reports', REPORT_VIEWSETS,
)
