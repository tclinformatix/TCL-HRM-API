"""A loan or advance request cannot approve itself: only the workflow sets these fields."""
from datetime import date, timedelta
from decimal import Decimal

from service_payroll.models import EmployeeLoan, SalaryAdvance

from .test_loan_viewsets import BaseLoanAPITestCase
from .test_salary_advance_viewsets import BaseSalaryAdvanceTestCase

ROOT = '/api/service_payroll/'


class LoanProtectedFieldsTest(BaseLoanAPITestCase):
    PROTECTED = {'status': 'ACTIVE', 'approved_by': 'TC001', 'total_paid': '9000.00'}
    ENDPOINTS = (f'{ROOT}loan/employee/', f'{ROOT}loan/')  # self-service, then HR

    def assert_untouched(self, loan):
        self.assertEqual((loan.status, loan.approved_by, loan.total_paid), ('DRAFT', None, 0))

    def test_an_edit_ignores_them_and_saves_the_rest(self):
        for base in self.ENDPOINTS:
            with self.subTest(base):
                loan = EmployeeLoan.objects.create(
                    employee=self.employee, loan_type=self.loan_type, loan_amount=Decimal('10000.00'),
                    interest_rate=Decimal('10.00'), loan_date=date.today(),
                    repayment_start_date=date.today(), total_installments=10,
                    installment_amount=Decimal('1000.00'), remaining_balance=Decimal('10000.00'),
                )
                response = self.client.patch(
                    f'{base}{loan.pk}/update/', {**self.PROTECTED, 'remarks': 'Edited'}, format='json')

                self.assertEqual(response.status_code, 200, response.data)
                loan.refresh_from_db()
                self.assert_untouched(loan)
                self.assertEqual(loan.remarks, 'Edited')

    def test_a_new_request_is_always_a_draft(self):
        for base in self.ENDPOINTS:
            with self.subTest(base):
                response = self.client.post(f'{base}create/', {
                    'employee': self.employee.employee_id, 'loan_type': self.loan_type.pk,
                    'loan_amount': '10000.00', 'interest_rate': '10.00',
                    'loan_date': date.today().isoformat(),
                    'repayment_start_date': (date.today() + timedelta(days=30)).isoformat(),
                    'total_installments': 10, 'reason': 'Medical', **self.PROTECTED,
                }, format='json')

                self.assertEqual(response.status_code, 201, response.data)
                self.assert_untouched(EmployeeLoan.objects.latest('pk'))


class AdvanceProtectedFieldsTest(BaseSalaryAdvanceTestCase):
    PROTECTED = {
        'status': 'APPROVED', 'approved_by': 'MGR001', 'total_recovered': '4000.00',
        'converted_amount': '4000.00', 'converted_at': '2026-01-01T00:00:00Z',
    }
    ENDPOINTS = (f'{ROOT}salary-advances/employee/', f'{ROOT}salary-advances/')

    def assert_untouched(self, advance):
        self.assertEqual(
            (advance.status, advance.approved_by, advance.total_recovered,
             advance.converted_amount, advance.converted_at),
            ('DRAFT', None, 0, 0, None),
        )

    def test_an_edit_ignores_them_and_saves_the_rest(self):
        for base in self.ENDPOINTS:
            with self.subTest(base):
                advance = SalaryAdvance.objects.create(
                    employee=self.employee, advance_amount=Decimal('5000.00'), advance_date=date.today(),
                    recovery_start_period=self.next_period, recovery_installments=1,
                )
                response = self.client.put(
                    f'{base}{advance.pk}/update/', {**self.PROTECTED, 'remarks': 'Edited'}, format='json')

                self.assertEqual(response.status_code, 200, response.data)
                advance.refresh_from_db()
                self.assert_untouched(advance)
                self.assertEqual(advance.remarks, 'Edited')
                advance.delete()

    def test_a_new_request_is_always_a_draft(self):
        for base in self.ENDPOINTS:
            with self.subTest(base):
                response = self.client.post(f'{base}create/', {
                    'employee': self.employee.employee_id, 'advance_amount': '5000.00',
                    'advance_date': date.today().isoformat(), 'recovery_start_period': self.next_period.pk,
                    'recovery_installments': 1, 'reason': 'Medical', **self.PROTECTED,
                }, format='json')

                self.assertEqual(response.status_code, 201, response.data)
                advance = SalaryAdvance.objects.latest('pk')
                self.assert_untouched(advance)
                advance.delete()
