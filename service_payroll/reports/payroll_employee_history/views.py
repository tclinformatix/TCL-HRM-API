from ..base.views import PayrollReportViewSet
from .utils import PayrollEmployeeHistoryReport


class PayrollEmployeeHistoryReportViewSet(PayrollReportViewSet):
    report_class = PayrollEmployeeHistoryReport
