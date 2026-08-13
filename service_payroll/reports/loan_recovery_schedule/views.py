from ..base.views import LoanReportViewSet
from .utils import LoanRecoveryScheduleReport


class LoanRecoveryScheduleReportViewSet(LoanReportViewSet):
    report_class = LoanRecoveryScheduleReport
