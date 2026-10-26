"""
Tests for the allowance type endpoints (`AllowanceTypeViewSet` / `AllowanceTypeUtils`).

These replace `test_allowance_type_viewsets.py`, which tested the pre-refactor routes
(`fetch-allowance-type/`, `bulk-create/`, `toggle-status/`, ...) that no longer exist.

Every error the viewset raises - an unknown id included, since `get_object_or_404`
is caught by the same `except Exception` - comes back as a 400 with `{"error": ...}`.
"""

import re
from decimal import Decimal

from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.test import APITestCase

from business_company.models import Company
from service_payroll.models import AllowanceType

BASE = '/api/service_payroll/allowance-types/'
GENERATED_CODE = re.compile(r'^[A-Z0-9-]{1,11}-[0-9A-F]{8}$')


class AllowanceTypeAPITestCase(APITestCase):

    def setUp(self):
        # Superuser because every endpoint is wrapped in @require_permission and this
        # fixture grants none; require_permission short-circuits on is_superuser.
        self.user = get_user_model().objects.create_superuser(
            username='allowance-api', password='pass12345', email='allowance-api@test.com')
        self.client.force_authenticate(user=self.user)

        self.company = Company.objects.create(
            name='Allowance Co', short_name='AC', company_type='PRIVATE', status='ACTIVE')
        self.other_company = Company.objects.create(
            name='Other Co', short_name='OC', company_type='PRIVATE', status='ACTIVE')

        self.housing = AllowanceType.objects.create(
            company=self.company, allowance_name='Housing Allowance', allowance_code='HOUSE',
            calculation_type='PERCENTAGE', default_amount=Decimal('40.00'),
            is_taxable=True, is_mandatory=True)
        self.transport = AllowanceType.objects.create(
            company=self.company, allowance_name='Transport Allowance', allowance_code='TRANS',
            calculation_type='FIXED', default_amount=Decimal('500.00'),
            is_taxable=False, is_mandatory=False)
        self.legacy = AllowanceType.objects.create(
            company=self.company, allowance_name='Legacy Bonus', allowance_code='LEG',
            calculation_type='FIXED', default_amount=Decimal('100.00'), is_active=False)
        AllowanceType.objects.create(
            company=self.other_company, allowance_name='Elsewhere', allowance_code='EW',
            default_amount=Decimal('1.00'))

    def _fetch(self, **params):
        return self.client.get(f'{BASE}fetch-all/', {'company_id': self.company.pk, **params})

    def _codes(self, response):
        return {row['allowance_code'] for row in response.data['results']}


class UtilsTests(AllowanceTypeAPITestCase):

    def test_static_lists_companies_and_calculation_types(self):
        response = self.client.get(f'{BASE}utils/', {'static': 'true'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('companies', response.data)
        self.assertEqual(set(response.data['calculation_types']), {'FIXED', 'PERCENTAGE'})


class FetchAllTests(AllowanceTypeAPITestCase):

    def test_company_id_is_required(self):
        response = self.client.get(f'{BASE}fetch-all/')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_returns_only_the_requested_company(self):
        response = self._fetch()
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 3)
        self.assertEqual(self._codes(response), {'HOUSE', 'TRANS', 'LEG'})

    def test_boolean_filters(self):
        self.assertEqual(self._codes(self._fetch(is_active='false')), {'LEG'})
        self.assertEqual(self._codes(self._fetch(is_taxable='false')), {'TRANS'})
        self.assertEqual(self._codes(self._fetch(is_mandatory='true')), {'HOUSE'})

    def test_calculation_type_filter(self):
        self.assertEqual(self._codes(self._fetch(calculation_type='PERCENTAGE')), {'HOUSE'})

    def test_search_matches_name_and_code(self):
        self.assertEqual(self._codes(self._fetch(search='transport')), {'TRANS'})
        self.assertEqual(self._codes(self._fetch(search='leg')), {'LEG'})


class DetailsTests(AllowanceTypeAPITestCase):

    def test_returns_the_full_record(self):
        response = self.client.get(f'{BASE}{self.housing.pk}/details/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['company_details']['id'], self.company.pk)
        self.assertEqual(response.data['calculation_type_display'], 'Percentage of Base Salary')
        self.assertEqual(Decimal(response.data['default_amount']), Decimal('40.00'))

    def test_an_unknown_type_is_a_400(self):
        response = self.client.get(f'{BASE}999999/details/')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class CreateTests(AllowanceTypeAPITestCase):

    def _payload(self, **overrides):
        payload = {
            'company': self.company.pk, 'allowance_name': 'Medical Allowance',
            'calculation_type': 'FIXED', 'default_amount': '1500.00',
            'is_taxable': False, 'is_mandatory': False,
        }
        payload.update(overrides)
        return payload

    def test_creates_a_type_with_a_generated_code(self):
        response = self.client.post(f'{BASE}create/', self._payload(), format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertRegex(response.data['allowance_code'], GENERATED_CODE)
        self.assertTrue(response.data['allowance_code'].startswith('MEDICAL-ALL-'))
        created = AllowanceType.objects.get(pk=response.data['id'])
        self.assertEqual(created.company, self.company)
        self.assertFalse(created.is_taxable)

    def test_a_supplied_code_is_rejected(self):
        response = self.client.post(f'{BASE}create/', self._payload(allowance_code='MED'), format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_a_percentage_inside_the_range_is_accepted(self):
        response = self.client.post(
            f'{BASE}create/', self._payload(calculation_type='PERCENTAGE', default_amount='15'),
            format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)

    def test_a_percentage_at_or_beyond_the_bounds_is_rejected(self):
        for amount in ('0', '100', '150'):
            with self.subTest(amount=amount):
                response = self.client.post(
                    f'{BASE}create/',
                    self._payload(calculation_type='PERCENTAGE', default_amount=amount), format='json')
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertIn('between 0 and 100', str(response.data['error']))

    def test_a_negative_amount_is_rejected(self):
        response = self.client.post(f'{BASE}create/', self._payload(default_amount='-5'), format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_a_blank_name_is_rejected(self):
        response = self.client.post(f'{BASE}create/', self._payload(allowance_name='  '), format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('allowance_name', str(response.data['error']))

    def test_company_is_required(self):
        payload = self._payload()
        del payload['company']
        response = self.client.post(f'{BASE}create/', payload, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class UpdateTests(AllowanceTypeAPITestCase):

    def test_partial_update(self):
        response = self.client.patch(
            f'{BASE}{self.transport.pk}/update/', {'default_amount': '750.00'}, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.transport.refresh_from_db()
        self.assertEqual(self.transport.default_amount, Decimal('750.00'))
        self.assertEqual(self.transport.allowance_name, 'Transport Allowance')

    def test_an_empty_body_is_rejected(self):
        response = self.client.patch(f'{BASE}{self.transport.pk}/update/', {}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('No valid fields provided', str(response.data['error']))

    def test_the_company_cannot_be_moved(self):
        response = self.client.patch(
            f'{BASE}{self.transport.pk}/update/',
            {'company': self.other_company.pk, 'is_taxable': True}, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.transport.refresh_from_db()
        self.assertEqual(self.transport.company, self.company)
        self.assertTrue(self.transport.is_taxable)

    def test_the_code_cannot_be_changed(self):
        response = self.client.patch(
            f'{BASE}{self.transport.pk}/update/', {'allowance_code': 'NEW'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_switching_to_percentage_checks_the_existing_amount(self):
        # 500 is a fine fixed amount but not a percentage; the check reads it off the instance.
        response = self.client.patch(
            f'{BASE}{self.transport.pk}/update/', {'calculation_type': 'PERCENTAGE'}, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.transport.refresh_from_db()
        self.assertEqual(self.transport.calculation_type, 'FIXED')

    def test_an_unknown_type_is_a_400(self):
        response = self.client.patch(f'{BASE}999999/update/', {'description': 'x'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class DeleteTests(AllowanceTypeAPITestCase):

    def test_deletes_the_type(self):
        response = self.client.delete(f'{BASE}{self.legacy.pk}/delete/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(AllowanceType.objects.filter(pk=self.legacy.pk).exists())

    def test_an_unknown_type_is_a_400(self):
        response = self.client.delete(f'{BASE}999999/delete/')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class HistoryTests(AllowanceTypeAPITestCase):

    def test_instance_history_lists_the_update(self):
        self.client.patch(f'{BASE}{self.transport.pk}/update/', {'description': 'Bus fare'}, format='json')
        response = self.client.get(f'{BASE}{self.transport.pk}/history/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertGreaterEqual(response.data['total_changes'], 1)

    def test_model_history(self):
        response = self.client.get(f'{BASE}model-history/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)


class AccessTests(AllowanceTypeAPITestCase):

    def test_unauthenticated_requests_are_refused(self):
        self.client.force_authenticate(user=None)
        response = self.client.get(f'{BASE}fetch-all/', {'company_id': self.company.pk})
        self.assertIn(response.status_code, (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN))

    def test_a_user_without_the_permission_is_forbidden(self):
        plain = get_user_model().objects.create_user(
            username='allowance-plain', password='pass12345', email='allowance-plain@test.com')
        self.client.force_authenticate(user=plain)

        response = self.client.delete(f'{BASE}{self.transport.pk}/delete/')

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertTrue(AllowanceType.objects.filter(pk=self.transport.pk).exists())
