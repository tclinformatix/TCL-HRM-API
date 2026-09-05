from ..base import EmployeeReportViewSet
from .utils import EmployeeMasterReport


class EmployeeMasterReportViewSet(EmployeeReportViewSet):
    report_class = EmployeeMasterReport
