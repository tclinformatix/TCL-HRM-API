from ..base import AttendanceReportViewSet
from .utils import AttendanceRegisterReport


class AttendanceRegisterReportViewSet(AttendanceReportViewSet):
    report_class = AttendanceRegisterReport
