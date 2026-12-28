"""Submitting a draft loan or advance asks ERP to archive a chain left under the same id."""
from datetime import date
from decimal import Decimal
from unittest import mock

from service_payroll.models import EmployeeLoan, SalaryAdvance
from service_payroll.utils._utils_loan import utils_loan_creation_workflow as loan_workflow
from service_payroll.utils.utils_salary_advance import utils_salary_advance_creation_workflow as advance_workflow

from .test_loan_viewsets import BaseLoanAPITestCase
from .test_salary_advance_viewsets import BaseSalaryAdvanceTestCase


class LoanSubmitTest(BaseLoanAPITestCase):

    def test_a_draft_is_submitted_with_the_flag(self):
        loan = EmployeeLoan.objects.create(
            employee=self.employee, loan_type=self.loan_type, loan_amount=Decimal('10000.00'),
            interest_rate=Decimal('10.00'), loan_date=date.today(), repayment_start_date=date.today(),
            total_installments=10, installment_amount=Decimal('1000.00'),
            remaining_balance=Decimal('10000.00'), status='DRAFT',
        )
        with mock.patch.object(loan_workflow, 'ERPSignatoryClient') as erp:
            response = self.client.post(f'/api/service_payroll/loan/employee/{loan.pk}/submit/')

        self.assertEqual(response.status_code, 201, response.data)
        self.assertIs(erp.return_value.create_approvals.call_args.kwargs['replace_stale'], True)


class AdvanceSubmitTest(BaseSalaryAdvanceTestCase):

    def test_a_draft_is_submitted_with_the_flag(self):
        advance = SalaryAdvance.objects.create(
            employee=self.employee, advance_amount=Decimal('5000.00'), advance_date=date.today(),
            recovery_start_period=self.next_period, recovery_installments=1,
        )
        with mock.patch.object(advance_workflow, 'ERPSignatoryClient') as erp:
            response = self.client.post(f'/api/service_payroll/salary-advances/employee/{advance.pk}/submit/')

        self.assertEqual(response.status_code, 201, response.data)
        self.assertIs(erp.return_value.create_approvals.call_args.kwargs['replace_stale'], True)
