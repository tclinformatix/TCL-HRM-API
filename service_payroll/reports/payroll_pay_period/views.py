from ..base.views import PayrollReportViewSet
from .utils import PayrollPayPeriodReport


class PayrollPayPeriodReportViewSet(PayrollReportViewSet):
    report_class = PayrollPayPeriodReport
