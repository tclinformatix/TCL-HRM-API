"""
Disbursing an approved employee loan.

The flow itself — create the row, post the voucher, flip the loan, all in one transaction —
lives in ``_utils_erp_accounting/utils_disbursement.py``, because it is identical for
advances. This module is where loan code expects to find it.
"""

from service_payroll.models import EmployeeLoan, LoanDisbursement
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
