from ..base import EmployeeReportViewSet
from .utils import OrgStructureReport


class OrgStructureReportViewSet(EmployeeReportViewSet):
    report_class = OrgStructureReport
