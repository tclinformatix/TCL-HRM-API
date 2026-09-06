from ..base import EmployeeReportViewSet
from .utils import ProfileCompletenessReport


class ProfileCompletenessReportViewSet(EmployeeReportViewSet):
    report_class = ProfileCompletenessReport
