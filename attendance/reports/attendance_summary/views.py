from ..base import AttendanceReportViewSet
from .utils import AttendanceSummaryReport


class AttendanceSummaryReportViewSet(AttendanceReportViewSet):
    report_class = AttendanceSummaryReport
