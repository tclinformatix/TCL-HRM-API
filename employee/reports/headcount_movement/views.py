from ..base import EmployeeReportViewSet
from .utils import HeadcountMovementReport


class HeadcountMovementReportViewSet(EmployeeReportViewSet):
    report_class = HeadcountMovementReport
