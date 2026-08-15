from ..base.views import LoanReportViewSet
from .utils import LoanApprovalPipelineReport


class LoanApprovalPipelineReportViewSet(LoanReportViewSet):
    report_class = LoanApprovalPipelineReport
