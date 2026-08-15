from ..base.views import AdvanceReportViewSet
from .utils import AdvanceRegisterReport


class AdvanceRegisterReportViewSet(AdvanceReportViewSet):
    report_class = AdvanceRegisterReport
