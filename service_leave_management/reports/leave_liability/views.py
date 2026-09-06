from ..base import LeaveReportViewSet
from .utils import LeaveLiabilityReport


class LeaveLiabilityReportViewSet(LeaveReportViewSet):
    report_class = LeaveLiabilityReport
