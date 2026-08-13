from ..base.views import LoanReportViewSet
from .utils import LoanArrearsReport


class LoanArrearsReportViewSet(LoanReportViewSet):
    report_class = LoanArrearsReport
