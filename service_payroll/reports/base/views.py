"""
The two domain report ViewSets.

``@require_permission([feature], [action])`` binds its feature name at
class-body evaluation time, so it cannot be inherited generically from one
shared base across two features. Each module therefore declares its own thin
ViewSet whose three actions carry its own feature name and call straight through
to the ``do_*`` helpers in :mod:`report_engine.views`.

A concrete report then needs nothing but::

    class LoanRegisterReportViewSet(LoanReportViewSet):
        report_class = LoanRegisterReport
"""

from rest_framework import viewsets

from manage_permissions.manage_permission_decorators import require_permission
from report_engine.views import SectionReportViewSetMixin

LOAN_REPORT_FEATURE = 'loan-reports'
ADVANCE_REPORT_FEATURE = 'salary-advance-reports'
PAYROLL_REPORT_FEATURE = 'payroll-reports'


class LoanReportViewSet(SectionReportViewSetMixin, viewsets.ViewSet):
    """``preview`` / ``export_pdf`` / ``export_excel`` for one loan report."""

    @require_permission([LOAN_REPORT_FEATURE], ['view'])
    def preview(self, request):
        return self.do_preview(request)

    @require_permission([LOAN_REPORT_FEATURE], ['export'])
    def export_pdf(self, request):
        return self.do_export_pdf(request)

    @require_permission([LOAN_REPORT_FEATURE], ['export'])
    def export_excel(self, request):
        return self.do_export_excel(request)


class AdvanceReportViewSet(SectionReportViewSetMixin, viewsets.ViewSet):
    """``preview`` / ``export_pdf`` / ``export_excel`` for one advance report."""

    @require_permission([ADVANCE_REPORT_FEATURE], ['view'])
    def preview(self, request):
        return self.do_preview(request)

    @require_permission([ADVANCE_REPORT_FEATURE], ['export'])
    def export_pdf(self, request):
        return self.do_export_pdf(request)

    @require_permission([ADVANCE_REPORT_FEATURE], ['export'])
    def export_excel(self, request):
        return self.do_export_excel(request)


class PayrollReportViewSet(SectionReportViewSetMixin, viewsets.ViewSet):
    """``preview`` / ``export_pdf`` / ``export_excel`` for one payroll report.

    The PDF is served **inline** by ``report_engine``, unlike the hand-rolled payroll
    exports these replace, which sent every document as an attachment — so a payroll report
    is now previewed before it is downloaded rather than downloaded blind.
    """

    @require_permission([PAYROLL_REPORT_FEATURE], ['view'])
    def preview(self, request):
        return self.do_preview(request)

    @require_permission([PAYROLL_REPORT_FEATURE], ['export'])
    def export_pdf(self, request):
        return self.do_export_pdf(request)

    @require_permission([PAYROLL_REPORT_FEATURE], ['export'])
    def export_excel(self, request):
        return self.do_export_excel(request)
