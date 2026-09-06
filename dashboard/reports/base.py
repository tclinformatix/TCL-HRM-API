"""
The approval report base: one feature name, one ViewSet, one report class.

``approval-reports`` is its own feature rather than an action on
``hr-dashboard``: a workload report names every approver in the company and how
long each of them has been sitting on things, which is a management document,
not the personal queue the Approval Center shows.
"""

from rest_framework import viewsets

from hr_reports import BaseWorkforceReport, WorkforceReportViewSetMixin
from manage_permissions.manage_permission_decorators import require_permission

APPROVAL_REPORT_FEATURE = 'approval-reports'


class BaseApprovalReport(BaseWorkforceReport):
    IS_LANDSCAPE = True


class ApprovalReportViewSet(WorkforceReportViewSetMixin, viewsets.ViewSet):
    """``preview`` / ``export_pdf`` / ``export_excel`` for one approval report."""

    @require_permission([APPROVAL_REPORT_FEATURE], ['view'])
    def preview(self, request):
        return self.do_preview(request)

    @require_permission([APPROVAL_REPORT_FEATURE], ['export'])
    def export_pdf(self, request):
        return self.do_export_pdf(request)

    @require_permission([APPROVAL_REPORT_FEATURE], ['export'])
    def export_excel(self, request):
        return self.do_export_excel(request)
