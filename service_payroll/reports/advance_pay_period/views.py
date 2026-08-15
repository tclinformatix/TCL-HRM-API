from ..base.views import AdvanceReportViewSet
from .utils import AdvancePayPeriodReport


class AdvancePayPeriodReportViewSet(AdvanceReportViewSet):
    report_class = AdvancePayPeriodReport
