from ..base.views import PayrollReportViewSet
from .utils import PayrollDeductionSummaryReport


class PayrollDeductionSummaryReportViewSet(PayrollReportViewSet):
    report_class = PayrollDeductionSummaryReport
