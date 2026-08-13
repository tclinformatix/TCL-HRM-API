from ..base.views import LoanReportViewSet
from .utils import LoanExposureReport


class LoanExposureReportViewSet(LoanReportViewSet):
    report_class = LoanExposureReport
