"""
Attendance report routes.

A slug here must match the registry's, or the hub renders a card whose buttons
404 -- which is why both lists live one file apart and a test asserts they agree.
"""

from hr_reports.routes import module_routes

from .attendance_exception.views import AttendanceExceptionReportViewSet
from .attendance_register.views import AttendanceRegisterReportViewSet
from .attendance_summary.views import AttendanceSummaryReportViewSet
from .catalogue.views import AttendanceReportCatalogueViewSet

REPORT_VIEWSETS = {
    'attendance-register': AttendanceRegisterReportViewSet,
    'attendance-summary': AttendanceSummaryReportViewSet,
    'attendance-exception': AttendanceExceptionReportViewSet,
}

attendance_report_routes = module_routes(
    AttendanceReportCatalogueViewSet, 'attendance-reports', REPORT_VIEWSETS,
)
