"""
Tests for the loan calculator endpoints (`LoanCalculatorViewSet` / `LoanCalculatorUtils`).

The maths itself lives in `LoanCalculator` / `LoanEligibilityChecker`; these cover the
request layer - input validation, company scoping, and the utils lookups the page reads.
Every error comes back as a 400 with `{"error": ...}`.
"""

from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.test import APITestCase

from business_company.models import Company, CompanyLocation
from employee.models import EmployeeBasicInformation
from service_payroll.models import EmployeeLoan, LoanType

BASE = '/api/service_payroll/calculator/'


class LoanCalculatorAPITestCase(APITestCase):

    def setUp(self):
        # Superuser because every endpoint is wrapped in @require_permission and this
        # fixture grants none; require_permission short-circuits on is_superuser.
        self.user = get_user_model().objects.create_superuser(
            username='loan-calc-api', password='pass12345', email='loan-calc-api@test.com')
        self.client.force_authenticate(user=self.user)

        self.company = Company.objects.create(
            name='Calc Co', short_name='CC', company_type='PRIVATE', status='ACTIVE')
        self.other_company = Company.objects.create(
            name='Other Co', short_name='OC', company_type='PRIVATE', status='ACTIVE')
        self.location = CompanyLocation.objects.create(
            company=self.company, name='Head Office', short_name='HO', location_id_prefix='H',
            address_line1='1 Main Road', city='Dhaka', country='BD')

        self.employee = EmployeeBasicInformation.objects.create(
            employee_id='CC001', employee_first_name='Calc', employee_last_name='Person',
            employee_company=self.company, employee_working_location=self.location,
            employee_status='Active', employee_joining_date=date.today() - timedelta(days=720))

        self.loan_type = LoanType.objects.create(
            company=self.company, loan_name='Personal Loan', loan_code='PERS',
            max_loan_amount=Decimal('50000.00'), interest_rate=Decimal('10.00'),
            max_repayment_period_months=24)
        self.inactive_type = LoanType.objects.create(
            company=self.company, loan_name='Retired Loan', loan_code='RET',
            max_loan_amount=Decimal('1000.00'), is_active=False)
        self.foreign_type = LoanType.objects.create(
            company=self.other_company, loan_name='Elsewhere', loan_code='EW',
            max_loan_amount=Decimal('1000.00'))

        self.active_loan = self._loan('ACTIVE')
        self.disbursed_loan = self._loan('DISBURSED')
        self.completed_loan = self._loan('COMPLETED')

    def _loan(self, loan_status):
        return EmployeeLoan.objects.create(
            employee=self.employee, loan_type=self.loan_type, loan_amount=Decimal('12000.00'),
            interest_rate=Decimal('0.00'), loan_date=date.today() - timedelta(days=60),
            repayment_start_date=date.today() - timedelta(days=30), total_installments=12,
            installment_amount=Decimal('1000.00'), status=loan_status)

    def _utils(self, **params):
        return self.client.get(f'{BASE}utils/', {'company_id': self.company.pk, **params})


class UtilsTests(LoanCalculatorAPITestCase):

    def test_static_lists_companies_and_methods(self):
        response = self.client.get(f'{BASE}utils/', {'static': 'true'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('companies', response.data)
        self.assertEqual(set(response.data['calculation_methods']), {'simple', 'compound'})

    def test_loan_types_are_the_companys_active_ones(self):
        response = self._utils(loan_type='true')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        ids = {row['id'] for row in response.data['loan_types']['results']}
        self.assertEqual(ids, {self.loan_type.pk})

    def test_loans_are_only_the_settleable_ones(self):
        response = self._utils(loan='true')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        ids = {row['id'] for row in response.data['loans']['results']}
        self.assertEqual(ids, {self.active_loan.pk, self.disbursed_loan.pk})

    def test_lookups_need_a_company(self):
        response = self.client.get(f'{BASE}utils/', {'loan': 'true'})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class InstallmentTests(LoanCalculatorAPITestCase):

    def _post(self, **overrides):
        payload = {'loan_amount': '12000', 'interest_rate': '10', 'total_installments': 12}
        payload.update(overrides)
        return self.client.post(f'{BASE}calculate-installment/', payload, format='json')

    def test_flat_rate_totals(self):
        response = self._post()
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        # Flat: 12000 x 10% x 1 year = 1200 interest, 13200 over 12 installments.
        self.assertEqual(Decimal(response.data['total_interest']), Decimal('1200.00'))
        self.assertEqual(Decimal(response.data['installment_amount']), Decimal('1100.00'))
        self.assertEqual(response.data['calculation_method'], 'simple')

    def test_invalid_inputs_are_400s(self):
        for overrides in (
            {'loan_amount': '0'},
            {'loan_amount': 'abc'},
            {'total_installments': 0},
            {'total_installments': 601},
            {'interest_rate': '101'},
            {'calculation_method': 'nope'},
        ):
            with self.subTest(**overrides):
                self.assertEqual(self._post(**overrides).status_code, status.HTTP_400_BAD_REQUEST)


class ScheduleTests(LoanCalculatorAPITestCase):

    def test_generates_one_row_per_installment(self):
        response = self.client.post(f'{BASE}generate-schedule/', {
            'loan_amount': '12000', 'interest_rate': '12', 'total_installments': 6,
            'calculation_method': 'compound', 'start_date': '2026-01-01',
        }, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['schedule']), 6)
        self.assertIn('total_payable', response.data['summary'])

    def test_blank_start_date_defaults_to_today(self):
        response = self.client.post(f'{BASE}generate-schedule/', {
            'loan_amount': '1000', 'interest_rate': '0', 'total_installments': 2, 'start_date': '',
        }, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['loan_details']['start_date'], date.today())


class EligibilityTests(LoanCalculatorAPITestCase):

    def _post(self, **overrides):
        payload = {
            'employee_id': self.employee.employee_id, 'loan_type_id': self.loan_type.pk,
            'requested_amount': '10000', 'total_installments': '',
        }
        payload.update(overrides)
        return self.client.post(f'{BASE}check-eligibility/', payload, format='json')

    def test_returns_the_checker_result(self):
        response = self._post()
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('eligible', response.data)

    def test_a_loan_type_from_another_company_is_rejected(self):
        response = self._post(loan_type_id=self.foreign_type.pk)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_an_inactive_loan_type_is_rejected(self):
        response = self._post(loan_type_id=self.inactive_type.pk)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_an_unknown_employee_is_rejected(self):
        response = self._post(employee_id='NOPE')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class SettlementTests(LoanCalculatorAPITestCase):

    def _post(self, loan_id, **body):
        return self.client.post(f'{BASE}{loan_id}/early-settlement/', body, format='json')

    def test_an_active_loan_can_be_settled(self):
        response = self._post(self.active_loan.pk, settlement_date=date.today().isoformat(), penalty_rate='0')
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_a_completed_loan_is_rejected(self):
        response = self._post(self.completed_loan.pk)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_an_unknown_loan_is_rejected(self):
        response = self._post(999999)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_a_negative_penalty_is_rejected(self):
        response = self._post(self.active_loan.pk, penalty_rate='-1')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
