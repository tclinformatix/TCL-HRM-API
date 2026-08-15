from ..base.views import AdvanceReportViewSet
from .utils import AdvanceArrearsReport


class AdvanceArrearsReportViewSet(AdvanceReportViewSet):
    report_class = AdvanceArrearsReport
