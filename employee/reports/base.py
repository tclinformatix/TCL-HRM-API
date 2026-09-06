"""
The employee report base: one feature name, one ViewSet, one report class.

``@require_permission([feature], [action])`` binds its feature at class-body
evaluation time, so the ViewSet cannot be inherited generically across modules --
each module declares its own, exactly as ``service_payroll.reports.base.views``
does.
"""

from rest_framework import viewsets

from hr_reports import BaseWorkforceReport, WorkforceReportViewSetMixin
from manage_permissions.manage_permission_decorators import require_permission

EMPLOYEE_REPORT_FEATURE = 'employee-reports'


class BaseEmployeeReport(BaseWorkforceReport):
    IS_LANDSCAPE = True


class EmployeeReportViewSet(WorkforceReportViewSetMixin, viewsets.ViewSet):
    """``preview`` / ``export_pdf`` / ``export_excel`` for one employee report."""

    @require_permission([EMPLOYEE_REPORT_FEATURE], ['view'])
    def preview(self, request):
        return self.do_preview(request)

    @require_permission([EMPLOYEE_REPORT_FEATURE], ['export'])
    def export_pdf(self, request):
        return self.do_export_pdf(request)

    @require_permission([EMPLOYEE_REPORT_FEATURE], ['export'])
    def export_excel(self, request):
        return self.do_export_excel(request)
