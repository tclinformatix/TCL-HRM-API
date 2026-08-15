from ..base.views import AdvanceReportViewSet
from .utils import AdvanceStatementReport


class AdvanceStatementReportViewSet(AdvanceReportViewSet):
    report_class = AdvanceStatementReport
