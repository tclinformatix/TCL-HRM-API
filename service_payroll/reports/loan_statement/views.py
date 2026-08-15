from ..base.views import LoanReportViewSet
from .utils import LoanStatementReport


class LoanStatementReportViewSet(LoanReportViewSet):
    report_class = LoanStatementReport
