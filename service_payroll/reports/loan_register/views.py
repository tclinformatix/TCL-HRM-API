from ..base.views import LoanReportViewSet
from .utils import LoanRegisterReport


class LoanRegisterReportViewSet(LoanReportViewSet):
    report_class = LoanRegisterReport
