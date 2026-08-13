from ..base.views import LoanReportViewSet
from .utils import LoanEmployeeHistoryReport


class LoanEmployeeHistoryReportViewSet(LoanReportViewSet):
    report_class = LoanEmployeeHistoryReport
