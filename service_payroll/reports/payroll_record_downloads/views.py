"""
The Payroll Records menu's downloads.

The same report classes the Payroll Reports hub serves, so a figure cannot differ between
the two - only who may ask, and which records they get, differ.
"""

from rest_framework import viewsets

from manage_permissions.manage_permission_decorators import require_permission
from report_engine.views import SectionReportViewSetMixin

from ..payroll_comparison.utils import PayrollComparisonReport
from ..payroll_employee_history.utils import PayrollEmployeeHistoryReport
from ..payroll_pay_period.utils import PayrollPayPeriodReport
from ..payroll_register.utils import PayrollRegisterReport

RECORD_FEATURE = 'payroll-record-management'


class PayrollRecordReportViewSet(SectionReportViewSetMixin, viewsets.ViewSet):

    @property
    def report(self):
        report = self.report_class(self.request)
        report.ctx.restrict_records = True
        return report

    @require_permission([RECORD_FEATURE], ['view'])
    def preview(self, request):
        return self.do_preview(request)

    @require_permission([RECORD_FEATURE], ['export'])
    def export_pdf(self, request):
        return self.do_export_pdf(request)

    @require_permission([RECORD_FEATURE], ['export'])
    def export_excel(self, request):
        return self.do_export_excel(request)


class RecordPayPeriodReportViewSet(PayrollRecordReportViewSet):
    report_class = PayrollPayPeriodReport


class RecordRegisterReportViewSet(PayrollRecordReportViewSet):
    report_class = PayrollRegisterReport


class RecordEmployeeHistoryReportViewSet(PayrollRecordReportViewSet):
    report_class = PayrollEmployeeHistoryReport


class RecordComparisonReportViewSet(PayrollRecordReportViewSet):
    report_class = PayrollComparisonReport


RECORD_REPORT_VIEWSETS = {
    'payroll-comparison': RecordComparisonReportViewSet,
    'payroll-pay-period': RecordPayPeriodReportViewSet,
    'payroll-register': RecordRegisterReportViewSet,
    'payroll-employee-history': RecordEmployeeHistoryReportViewSet,
}
