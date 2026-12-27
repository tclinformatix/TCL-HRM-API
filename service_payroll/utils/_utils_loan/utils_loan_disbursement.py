"""
Disbursing an approved employee loan.

The flow itself — create the row, post the voucher, flip the loan, all in one transaction —
lives in ``_utils_erp_accounting/utils_disbursement.py``, because it is identical for
advances. This module is where loan code expects to find it.
"""

from rest_framework.exceptions import ValidationError

from service_payroll.models import (EmployeeLoan, LoanDisbursement, LoanSettlement,
                                    LoanSettlementReceipt)
from service_payroll.utils._utils_erp_accounting.utils_disbursement import (
    LoanDisbursementUtilsBase,
)
from service_payroll.utils._utils_loan.utils_loan_schedule import create_schedule_for_loan


class LoanDisbursementUtils(LoanDisbursementUtilsBase):
    model = LoanDisbursement
    parent_model = EmployeeLoan

    def disburse(self, pk, data):
        """
        Disburse, then price the loan.

        The amortization schedule is generated here because this is the first moment the
        loan's real start date is known — interest runs from when the money was handed over,
        not from when the application was approved. A no-op unless the company has interest
        enabled.
        """
        disbursement, response = super().disburse(pk, data)
        loan = getattr(disbursement, self.parent_field)
        create_schedule_for_loan(loan, start_date=loan.repayment_start_date)
        return disbursement, response

    def _refuse_if_recovered(self, parent):
        """Say which page undoes it: money paid in directly is voided on its settlement,
        not by reversing payroll."""
        if LoanSettlementReceipt.objects.filter(
                settlement__loan=parent, status=LoanSettlementReceipt.STATUS_RECEIVED).exists():
            raise ValidationError(
                "The employee has already paid money in against this loan, so its "
                "disbursement cannot be voided. Void those payments in Loan Repayments first.")
        super()._refuse_if_recovered(parent)
        if parent.settlements.filter(status__in=LoanSettlement.OPEN_STATUSES).exists():
            raise ValidationError(
                "A settlement request is open on this loan. Cancel it in Loan Repayments "
                "before voiding the disbursement.")
