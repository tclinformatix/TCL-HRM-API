from ..base.views import AdvanceReportViewSet
from .utils import AdvanceRecoveryScheduleReport


class AdvanceRecoveryScheduleReportViewSet(AdvanceReportViewSet):
    report_class = AdvanceRecoveryScheduleReport
