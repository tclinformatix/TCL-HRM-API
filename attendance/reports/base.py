"""
The attendance report base: one feature name, one ViewSet, one report class.

``@require_permission([feature], [action])`` binds its feature at class-body
evaluation time, so the ViewSet cannot be inherited generically across modules --
each module declares its own, exactly as ``service_payroll.reports.base.views``
does. A concrete report then needs nothing but::

    class AttendanceSummaryReportViewSet(AttendanceReportViewSet):
        report_class = AttendanceSummaryReport
"""

from rest_framework import viewsets

from hr_reports import BaseWorkforceReport, WorkforceReportViewSetMixin
from manage_permissions.manage_permission_decorators import require_permission

ATTENDANCE_REPORT_FEATURE = 'attendance-reports'


class BaseAttendanceReport(BaseWorkforceReport):
    """Attendance reports are employee-per-row and wide."""

    IS_LANDSCAPE = True


class AttendanceReportViewSet(WorkforceReportViewSetMixin, viewsets.ViewSet):
    """``preview`` / ``export_pdf`` / ``export_excel`` for one attendance report."""

    @require_permission([ATTENDANCE_REPORT_FEATURE], ['view'])
    def preview(self, request):
        return self.do_preview(request)

    @require_permission([ATTENDANCE_REPORT_FEATURE], ['export'])
    def export_pdf(self, request):
        return self.do_export_pdf(request)

    @require_permission([ATTENDANCE_REPORT_FEATURE], ['export'])
    def export_excel(self, request):
        return self.do_export_excel(request)
