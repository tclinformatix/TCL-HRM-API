from ..base.views import AdvanceReportViewSet
from .utils import AdvanceExposureReport


class AdvanceExposureReportViewSet(AdvanceReportViewSet):
    report_class = AdvanceExposureReport
