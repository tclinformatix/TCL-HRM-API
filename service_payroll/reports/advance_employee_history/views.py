from ..base.views import AdvanceReportViewSet
from .utils import AdvanceEmployeeHistoryReport


class AdvanceEmployeeHistoryReportViewSet(AdvanceReportViewSet):
    report_class = AdvanceEmployeeHistoryReport
