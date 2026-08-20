from ..base.views import PayrollReportViewSet
from .utils import PayrollDisbursementReport


class PayrollDisbursementReportViewSet(PayrollReportViewSet):
    report_class = PayrollDisbursementReport
