from ..base import ApprovalReportViewSet
from .utils import ApprovalWorkloadReport


class ApprovalWorkloadReportViewSet(ApprovalReportViewSet):
    report_class = ApprovalWorkloadReport
