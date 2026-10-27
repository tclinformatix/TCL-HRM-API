"""
Tests for the deduction type endpoints (`DeductionTypeViewSet` / `DeductionTypeUtils`).

These replace `test_deduction_type_viewsets.py`, which tested the pre-refactor routes
(`fetch-deduction-type/`, `fetch-by-category/`, `toggle-mandatory-status/`, ...) that
no longer exist.

Every error the viewset raises - an unknown id included, since `get_object_or_404`
is caught by the same `except Exception` - comes back as a 400 with `{"error": ...}`.
"""

import re
from decimal import Decimal

from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.test import APITestCase

from business_company.models import Company
from service_payroll.models import DeductionType

BASE = '/api/service_payroll/deduction-types/'
GENERATED_CODE = re.compile(r'^[A-Z0-9-]{1,11}-[0-9A-F]{8}$')


class DeductionTypeAPITestCase(APITestCase):

    def setUp(self):
        # Superuser because every endpoint is wrapped in @require_permission and this
        # fixture grants none; require_permission short-circuits on is_superuser.
        self.user = get_user_model().objects.create_superuser(
            username='deduction-api', password='pass12345', email='deduction-api@test.com')
        self.client.force_authenticate(user=self.user)

        self.company = Company.objects.create(
            name='Deduction Co', short_name='DC', company_type='PRIVATE', status='ACTIVE')
        self.other_company = Company.objects.create(
            name='Other Co', short_name='OC', company_type='PRIVATE', status='ACTIVE')

        self.tax = DeductionType.objects.create(
            company=self.company, deduction_name='Income Tax', deduction_code='TAX',
            category='TAX', calculation_type='PERCENTAGE', default_amount=Decimal('10.00'),
            is_mandatory=True)
        self.insurance = DeductionType.objects.create(
            company=self.company, deduction_name='Health Insurance', deduction_code='INS',
            category='INSURANCE', calculation_type='FIXED', default_amount=Decimal('300.00'),
            max_deduction_amount=Decimal('500.00'))
        self.old_loan = DeductionType.objects.create(
            company=self.company, deduction_name='Old Loan', deduction_code='OLD',
            category='LOAN', default_amount=Decimal('100.00'), is_active=False)
        DeductionType.objects.create(
            company=self.other_company, deduction_name='Elsewhere', deduction_code='EW',
            category='TAX', default_amount=Decimal('1.00'))

    def _fetch(self, **params):
        return self.client.get(f'{BASE}fetch-all/', {'company_id': self.company.pk, **params})

    def _codes(self, response):
        return {row['deduction_code'] for row in response.data['results']}


class UtilsTests(DeductionTypeAPITestCase):

    def test_static_lists_companies_categories_and_calculation_types(self):
        response = self.client.get(f'{BASE}utils/', {'static': 'true'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('companies', response.data)
        self.assertEqual(set(response.data['calculation_types']), {'FIXED', 'PERCENTAGE'})
        self.assertIn('TAX', response.data['categories'])
        self.assertIn('STATUTORY', response.data['categories'])


class FetchAllTests(DeductionTypeAPITestCase):

    def test_company_id_is_required(self):
        response = self.client.get(f'{BASE}fetch-all/')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_returns_only_the_requested_company(self):
        response = self._fetch()
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 3)
        self.assertEqual(self._codes(response), {'TAX', 'INS', 'OLD'})

    def test_category_filter(self):
        self.assertEqual(self._codes(self._fetch(category='INSURANCE')), {'INS'})

    def test_boolean_and_calculation_type_filters(self):
        self.assertEqual(self._codes(self._fetch(is_active='false')), {'OLD'})
        self.assertEqual(self._codes(self._fetch(is_mandatory='true')), {'TAX'})
        self.assertEqual(self._codes(self._fetch(calculation_type='PERCENTAGE')), {'TAX'})

    def test_search_matches_name_and_code(self):
        self.assertEqual(self._codes(self._fetch(search='health')), {'INS'})
        self.assertEqual(self._codes(self._fetch(search='old')), {'OLD'})


class DetailsTests(DeductionTypeAPITestCase):

    def test_returns_the_full_record(self):
        response = self.client.get(f'{BASE}{self.insurance.pk}/details/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['company_details']['id'], self.company.pk)
        self.assertEqual(response.data['category_display'], 'Insurance')
        self.assertEqual(Decimal(response.data['max_deduction_amount']), Decimal('500.00'))

    def test_an_unknown_type_is_a_400(self):
        response = self.client.get(f'{BASE}999999/details/')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class CreateTests(DeductionTypeAPITestCase):

    def _payload(self, **overrides):
        payload = {
            'company': self.company.pk, 'deduction_name': 'Provident Fund',
            'category': 'STATUTORY', 'calculation_type': 'FIXED', 'default_amount': '1000.00',
        }
        payload.update(overrides)
        return payload

    def test_creates_a_type_with_a_generated_code(self):
        response = self.client.post(f'{BASE}create/', self._payload(), format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertRegex(response.data['deduction_code'], GENERATED_CODE)
        self.assertTrue(response.data['deduction_code'].startswith('PROVIDENT-F-'))
        self.assertEqual(response.data['category'], 'STATUTORY')

    def test_a_supplied_code_is_rejected(self):
        response = self.client.post(f'{BASE}create/', self._payload(deduction_code='PF'), format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_a_percentage_at_or_beyond_the_bounds_is_rejected(self):
        for amount in ('0', '100', '150'):
            with self.subTest(amount=amount):
                response = self.client.post(
                    f'{BASE}create/',
                    self._payload(calculation_type='PERCENTAGE', default_amount=amount), format='json')
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_a_negative_cap_is_rejected(self):
        response = self.client.post(
            f'{BASE}create/', self._payload(max_deduction_amount='-1'), format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('cannot be negative', str(response.data['error']))

    def test_a_fixed_cap_below_the_default_is_rejected(self):
        response = self.client.post(
            f'{BASE}create/', self._payload(max_deduction_amount='500.00'), format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('cannot be less than default amount', str(response.data['error']))

    def test_a_percentage_cap_is_not_compared_with_the_rate(self):
        # 10% with a cap of 5 currency units is a real configuration, not an error.
        response = self.client.post(f'{BASE}create/', self._payload(
            calculation_type='PERCENTAGE', default_amount='10', max_deduction_amount='5'),
            format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)

    def test_a_blank_cap_is_stored_as_null(self):
        response = self.client.post(
            f'{BASE}create/', self._payload(max_deduction_amount=''), format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertIsNone(DeductionType.objects.get(pk=response.data['id']).max_deduction_amount)

    def test_an_unknown_category_is_rejected(self):
        response = self.client.post(f'{BASE}create/', self._payload(category='BOGUS'), format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_a_blank_name_is_rejected(self):
        response = self.client.post(f'{BASE}create/', self._payload(deduction_name=' '), format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class UpdateTests(DeductionTypeAPITestCase):

    def test_partial_update(self):
        response = self.client.patch(
            f'{BASE}{self.insurance.pk}/update/', {'category': 'VOLUNTARY'}, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.insurance.refresh_from_db()
        self.assertEqual(self.insurance.category, 'VOLUNTARY')

    def test_raising_the_default_above_the_existing_cap_is_rejected(self):
        # The cap is not in the body; the check has to read it off the instance.
        response = self.client.patch(
            f'{BASE}{self.insurance.pk}/update/', {'default_amount': '600.00'}, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.insurance.refresh_from_db()
        self.assertEqual(self.insurance.default_amount, Decimal('300.00'))

    def test_an_empty_body_is_rejected(self):
        response = self.client.patch(f'{BASE}{self.insurance.pk}/update/', {}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_the_company_cannot_be_moved(self):
        self.client.patch(
            f'{BASE}{self.insurance.pk}/update/',
            {'company': self.other_company.pk, 'description': 'x'}, format='json')
        self.insurance.refresh_from_db()
        self.assertEqual(self.insurance.company, self.company)

    def test_the_code_cannot_be_changed(self):
        response = self.client.patch(
            f'{BASE}{self.insurance.pk}/update/', {'deduction_code': 'NEW'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class DeleteTests(DeductionTypeAPITestCase):

    def test_deletes_the_type(self):
        response = self.client.delete(f'{BASE}{self.old_loan.pk}/delete/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(DeductionType.objects.filter(pk=self.old_loan.pk).exists())

    def test_an_unknown_type_is_a_400(self):
        response = self.client.delete(f'{BASE}999999/delete/')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class HistoryTests(DeductionTypeAPITestCase):

    def test_instance_history_lists_the_update(self):
        self.client.patch(f'{BASE}{self.insurance.pk}/update/', {'description': 'Group plan'}, format='json')
        response = self.client.get(f'{BASE}{self.insurance.pk}/history/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertGreaterEqual(response.data['total_changes'], 1)

    def test_model_history(self):
        response = self.client.get(f'{BASE}model-history/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)


class AccessTests(DeductionTypeAPITestCase):

    def test_unauthenticated_requests_are_refused(self):
        self.client.force_authenticate(user=None)
        response = self.client.get(f'{BASE}fetch-all/', {'company_id': self.company.pk})
        self.assertIn(response.status_code, (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN))

    def test_a_user_without_the_permission_is_forbidden(self):
        plain = get_user_model().objects.create_user(
            username='deduction-plain', password='pass12345', email='deduction-plain@test.com')
        self.client.force_authenticate(user=plain)

        response = self.client.patch(
            f'{BASE}{self.insurance.pk}/update/', {'default_amount': '1'}, format='json')

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.insurance.refresh_from_db()
        self.assertEqual(self.insurance.default_amount, Decimal('300.00'))
