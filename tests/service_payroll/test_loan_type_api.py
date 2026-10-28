"""
Tests for the loan type endpoints (`LoanTypeViewSet` / `LoanTypeUtils`).

These replace `LoanTypeViewSetTestCase` in `test_loan_viewsets.py`, which tested the
pre-refactor routes (`fetch-loan-type/`, `fetch-by-company/`, PUT update) that no longer exist.

Every error the viewset raises - an unknown id included, since `get_object_or_404`
is caught by the same `except Exception` - comes back as a 400 with `{"error": ...}`.
"""

import re
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.test import APITestCase

from audit.models import CRUDLog
from business_company.models import Company
from employee.models import EmployeeBasicInformation
from service_payroll.models import EmployeeLoan, LoanType

BASE = '/api/service_payroll/loan-types/'
GENERATED_CODE = re.compile(r'^[A-Z0-9-]{1,11}-[0-9A-F]{8}$')


class LoanTypeAPITestCase(APITestCase):

    def setUp(self):
        # Superuser because every endpoint is wrapped in @require_permission and this
        # fixture grants none; require_permission short-circuits on is_superuser.
        self.user = get_user_model().objects.create_superuser(
            username='loan-type-api', password='pass12345', email='loan-type-api@test.com')
        self.client.force_authenticate(user=self.user)

        self.company = Company.objects.create(
            name='Loan Co', short_name='LC', company_type='PRIVATE', status='ACTIVE')
        self.other_company = Company.objects.create(
            name='Other Co', short_name='OC', company_type='PRIVATE', status='ACTIVE')

        self.personal = LoanType.objects.create(
            company=self.company, loan_name='Personal Loan', loan_code='PERS',
            max_loan_calculation_type='FIXED', max_loan_amount=Decimal('50000.00'),
            interest_rate=Decimal('10.00'), interest_method='FLAT',
            max_repayment_period_months=24, repayment_type='MONTHLY')
        self.salary_linked = LoanType.objects.create(
            company=self.company, loan_name='Salary Linked Loan', loan_code='SAL',
            max_loan_calculation_type='PERCENTAGE', max_loan_percentage=Decimal('200.00'),
            interest_rate=Decimal('5.00'), interest_method='REDUCING_BALANCE',
            max_repayment_period_months=12, repayment_type='DEDUCTION', allow_multiple=True)
        self.legacy = LoanType.objects.create(
            company=self.company, loan_name='Legacy Loan', loan_code='LEG',
            max_loan_amount=Decimal('1000.00'), repayment_type='QUARTERLY', is_active=False)
        LoanType.objects.create(
            company=self.other_company, loan_name='Elsewhere', loan_code='EW',
            max_loan_amount=Decimal('1.00'))

    def _fetch(self, **params):
        return self.client.get(f'{BASE}fetch-all/', {'company_id': self.company.pk, **params})

    def _codes(self, response):
        return {row['loan_code'] for row in response.data['results']}


class UtilsTests(LoanTypeAPITestCase):

    def test_static_lists_companies_and_choices(self):
        response = self.client.get(f'{BASE}utils/', {'static': 'true'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('companies', response.data)
        self.assertEqual(set(response.data['repayment_types']), {'MONTHLY', 'QUARTERLY', 'LUMP_SUM', 'DEDUCTION'})
        self.assertEqual(set(response.data['max_loan_calculation_types']), {'FIXED', 'PERCENTAGE'})
        self.assertEqual(set(response.data['interest_methods']), {'FLAT', 'REDUCING_BALANCE'})


class FetchAllTests(LoanTypeAPITestCase):

    def test_company_id_is_required(self):
        response = self.client.get(f'{BASE}fetch-all/')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_returns_only_the_requested_company_paginated(self):
        response = self._fetch()
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 3)
        self.assertEqual(self._codes(response), {'PERS', 'SAL', 'LEG'})
        for key in ('total_pages', 'current_page', 'page_size', 'next', 'previous'):
            self.assertIn(key, response.data)

    def test_page_size(self):
        response = self._fetch(page_size=2)
        self.assertEqual(len(response.data['results']), 2)
        self.assertEqual(response.data['total_pages'], 2)

    def test_boolean_filters(self):
        self.assertEqual(self._codes(self._fetch(is_active='false')), {'LEG'})
        self.assertEqual(self._codes(self._fetch(allow_multiple='true')), {'SAL'})

    def test_choice_filters_accept_csv(self):
        self.assertEqual(self._codes(self._fetch(repayment_type='MONTHLY,QUARTERLY')), {'PERS', 'LEG'})
        self.assertEqual(self._codes(self._fetch(max_loan_calculation_type='PERCENTAGE')), {'SAL'})
        self.assertEqual(self._codes(self._fetch(interest_method='REDUCING_BALANCE')), {'SAL'})

    def test_search_matches_name_and_code(self):
        self.assertEqual(self._codes(self._fetch(search='salary')), {'SAL'})
        self.assertEqual(self._codes(self._fetch(search='leg')), {'LEG'})


class DetailsTests(LoanTypeAPITestCase):

    def test_returns_the_full_record(self):
        response = self.client.get(f'{BASE}{self.salary_linked.pk}/details/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['company_details']['id'], self.company.pk)
        self.assertEqual(response.data['interest_method_display'], 'Reducing Balance')
        self.assertEqual(response.data['repayment_type_display'], 'Salary Deduction')
        self.assertEqual(Decimal(response.data['max_loan_percentage']), Decimal('200.00'))

    def test_an_unknown_type_is_a_400(self):
        response = self.client.get(f'{BASE}999999/details/')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class CreateTests(LoanTypeAPITestCase):

    def _payload(self, **overrides):
        payload = {
            'company': self.company.pk, 'loan_name': 'Emergency Loan',
            'max_loan_calculation_type': 'FIXED', 'max_loan_amount': '20000.00',
            'interest_rate': '0.00', 'interest_method': 'FLAT',
            'max_repayment_period_months': 6, 'repayment_type': 'MONTHLY',
        }
        payload.update(overrides)
        return payload

    def test_creates_a_type_with_a_generated_code(self):
        response = self.client.post(f'{BASE}create/', self._payload(), format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertRegex(response.data['loan_code'], GENERATED_CODE)
        self.assertTrue(response.data['loan_code'].startswith('EMERGENCY-L-'))
        self.assertTrue(CRUDLog.objects.filter(action='CREATE', model_name='LoanType').exists())

    def test_a_supplied_code_is_rejected(self):
        response = self.client.post(f'{BASE}create/', self._payload(loan_code='MINE'), format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('loan_code', response.data['error'])

    def test_company_is_required(self):
        payload = self._payload()
        del payload['company']
        response = self.client.post(f'{BASE}create/', payload, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_blank_name_is_rejected(self):
        response = self.client.post(f'{BASE}create/', self._payload(loan_name='   '), format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_fixed_requires_an_amount(self):
        payload = self._payload()
        del payload['max_loan_amount']
        response = self.client.post(f'{BASE}create/', payload, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('max_loan_amount', response.data['error'])

    def test_percentage_requires_a_percentage(self):
        response = self.client.post(
            f'{BASE}create/', self._payload(max_loan_calculation_type='PERCENTAGE'), format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('max_loan_percentage', response.data['error'])

    def test_interest_rate_out_of_range_is_rejected(self):
        response = self.client.post(f'{BASE}create/', self._payload(interest_rate='101'), format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class UpdateTests(LoanTypeAPITestCase):

    def test_partial_update_logs_the_changes(self):
        response = self.client.patch(
            f'{BASE}{self.personal.pk}/update/', {'loan_name': 'Staff Loan'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['loan_name'], 'Staff Loan')
        log = CRUDLog.objects.filter(action='UPDATE', model_name='LoanType').last()
        self.assertIn('loan_name', log.changes)

    def test_company_and_code_are_read_only(self):
        response = self.client.patch(
            f'{BASE}{self.personal.pk}/update/',
            {'company': self.other_company.pk, 'loan_name': 'Moved'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.personal.refresh_from_db()
        self.assertEqual(self.personal.company_id, self.company.pk)

        response = self.client.patch(
            f'{BASE}{self.personal.pk}/update/', {'loan_code': 'NEW'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_switching_to_percentage_needs_a_percentage(self):
        response = self.client.patch(
            f'{BASE}{self.personal.pk}/update/', {'max_loan_calculation_type': 'PERCENTAGE'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_an_empty_update_is_rejected(self):
        response = self.client.patch(f'{BASE}{self.personal.pk}/update/', {}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class DeleteTests(LoanTypeAPITestCase):

    def test_deletes_an_unused_type(self):
        response = self.client.delete(f'{BASE}{self.legacy.pk}/delete/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(LoanType.objects.filter(pk=self.legacy.pk).exists())
        self.assertTrue(CRUDLog.objects.filter(action='DELETE', model_name='LoanType').exists())

    def test_a_type_with_any_loan_cannot_be_deleted(self):
        # Even a completed loan blocks it: the FK cascades and would erase the loan.
        employee = EmployeeBasicInformation.objects.create(
            employee_id='LC001', employee_first_name='Loan', employee_last_name='Holder',
            employee_company=self.company, employee_status='Active',
            employee_joining_date=date.today() - timedelta(days=365))
        EmployeeLoan.objects.create(
            employee=employee, loan_type=self.personal, loan_amount=Decimal('1000.00'), interest_rate=Decimal('0.00'),
            loan_date=date.today(), repayment_start_date=date.today() + timedelta(days=30),
            total_installments=2, installment_amount=Decimal('500.00'), status='COMPLETED')
        response = self.client.delete(f'{BASE}{self.personal.pk}/delete/')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertTrue(LoanType.objects.filter(pk=self.personal.pk).exists())


class HistoryTests(LoanTypeAPITestCase):

    def test_record_history(self):
        self.client.patch(f'{BASE}{self.personal.pk}/update/', {'loan_name': 'Renamed'}, format='json')
        response = self.client.get(f'{BASE}{self.personal.pk}/history/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_model_history(self):
        response = self.client.get(f'{BASE}model-history/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
