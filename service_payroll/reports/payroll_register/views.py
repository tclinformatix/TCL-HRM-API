from ..base.views import PayrollReportViewSet
from .utils import PayrollRegisterReport


class PayrollRegisterReportViewSet(PayrollReportViewSet):
    report_class = PayrollRegisterReport
