from ..base import LeaveReportViewSet
from .utils import LeaveRegisterReport


class LeaveRegisterReportViewSet(LeaveReportViewSet):
    report_class = LeaveRegisterReport
