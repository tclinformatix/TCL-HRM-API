from ..base.views import LoanReportViewSet
from .utils import LoanPayPeriodReport


class LoanPayPeriodReportViewSet(LoanReportViewSet):
    report_class = LoanPayPeriodReport
