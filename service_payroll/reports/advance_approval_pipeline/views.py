from ..base.views import AdvanceReportViewSet
from .utils import AdvanceApprovalPipelineReport


class AdvanceApprovalPipelineReportViewSet(AdvanceReportViewSet):
    report_class = AdvanceApprovalPipelineReport
