from ..base.views import PayrollReportViewSet
from .utils import BankAdviceRegisterReport


class BankAdviceRegisterReportViewSet(PayrollReportViewSet):
    report_class = BankAdviceRegisterReport
