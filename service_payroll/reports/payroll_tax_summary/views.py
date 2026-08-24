from ..base.views import PayrollReportViewSet
from .utils import PayrollTaxSummaryReport


class PayrollTaxSummaryReportViewSet(PayrollReportViewSet):
    report_class = PayrollTaxSummaryReport
