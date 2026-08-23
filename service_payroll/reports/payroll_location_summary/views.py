from ..base.views import PayrollReportViewSet
from .utils import PayrollLocationSummaryReport


class PayrollLocationSummaryReportViewSet(PayrollReportViewSet):
    report_class = PayrollLocationSummaryReport
