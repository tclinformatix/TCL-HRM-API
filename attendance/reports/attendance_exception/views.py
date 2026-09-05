from ..base import AttendanceReportViewSet
from .utils import AttendanceExceptionReport


class AttendanceExceptionReportViewSet(AttendanceReportViewSet):
    report_class = AttendanceExceptionReport
