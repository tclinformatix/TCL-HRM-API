from ..base import LeaveReportViewSet
from .utils import LeaveBalanceReport


class LeaveBalanceReportViewSet(LeaveReportViewSet):
    report_class = LeaveBalanceReport
