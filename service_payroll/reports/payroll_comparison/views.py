from ..base.views import PayrollReportViewSet
from .utils import PayrollComparisonReport


class PayrollComparisonReportViewSet(PayrollReportViewSet):
    report_class = PayrollComparisonReport
