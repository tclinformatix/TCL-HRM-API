"""
Tests for the salary grade endpoints (`SalaryGradeViewset_` / `SalaryGradeUtils`).

These replace `test_pay_grade_viewsets.py`, which tested the pre-refactor routes
(`fetch-salary-grade/`, `toggle-status/`, `search-grades/`, ...) that no longer exist.

Every error the viewset raises - an unknown id included, since `get_object_or_404`
is caught by the same `except Exception` - comes back as a 400 with `{"error": ...}`.
"""

import re
from decimal import Decimal

from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.test import APITestCase

from business_company.models import Company
from service_payroll.models import SalaryGrade

BASE = '/api/service_payroll/salary-grades/'
GENERATED_CODE = re.compile(r'^[A-Z0-9-]{1,11}-[0-9A-F]{8}$')


class SalaryGradeAPITestCase(APITestCase):

    def setUp(self):
        # Superuser because every endpoint is wrapped in @require_permission and this
        # fixture grants none; require_permission short-circuits on is_superuser.
        self.user = get_user_model().objects.create_superuser(
            username='grade-api', password='pass12345', email='grade-api@test.com')
        self.client.force_authenticate(user=self.user)

        self.company = Company.objects.create(
            name='Grade Co', short_name='GC', company_type='PRIVATE', status='ACTIVE')
        self.other_company = Company.objects.create(
            name='Other Co', short_name='OC', company_type='PRIVATE', status='ACTIVE')

        self.junior = SalaryGrade.objects.create(
            company=self.company, grade_name='Junior Level', grade_code='JR',
            min_salary=Decimal('20000.00'), max_salary=Decimal('40000.00'))
        self.senior = SalaryGrade.objects.create(
            company=self.company, grade_name='Senior Level', grade_code='SR',
            min_salary=Decimal('60000.00'), max_salary=Decimal('100000.00'))
        self.retired = SalaryGrade.objects.create(
            company=self.company, grade_name='Retired Band', grade_code='RB',
            min_salary=Decimal('10000.00'), max_salary=Decimal('15000.00'), is_active=False)
        SalaryGrade.objects.create(
            company=self.other_company, grade_name='Elsewhere', grade_code='EW',
            min_salary=Decimal('1.00'), max_salary=Decimal('2.00'))

    def _fetch(self, **params):
        return self.client.get(f'{BASE}fetch-all/', {'company_id': self.company.pk, **params})

    def _codes(self, response):
        return {row['grade_code'] for row in response.data['results']}


class UtilsTests(SalaryGradeAPITestCase):

    def test_static_lists_the_companies(self):
        response = self.client.get(f'{BASE}utils/', {'static': 'true'})
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual({c['id'] for c in response.data['companies']},
                         {self.company.pk, self.other_company.pk})

    def test_without_static_returns_nothing(self):
        response = self.client.get(f'{BASE}utils/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertNotIn('companies', response.data)


class FetchAllTests(SalaryGradeAPITestCase):

    def test_company_id_is_required(self):
        response = self.client.get(f'{BASE}fetch-all/')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Company ID is required', str(response.data['error']))

    def test_returns_only_the_requested_company_paginated(self):
        response = self._fetch()
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 3)
        for key in ('total_pages', 'current_page', 'page_size', 'next', 'previous'):
            self.assertIn(key, response.data)
        self.assertEqual(self._codes(response), {'JR', 'SR', 'RB'})

    def test_is_active_filter(self):
        self.assertEqual(self._codes(self._fetch(is_active='true')), {'JR', 'SR'})
        self.assertEqual(self._codes(self._fetch(is_active='false')), {'RB'})

    def test_salary_range_filters(self):
        self.assertEqual(self._codes(self._fetch(min_salary='20000')), {'JR', 'SR'})
        self.assertEqual(self._codes(self._fetch(max_salary='40000')), {'JR', 'RB'})
        self.assertEqual(self._codes(self._fetch(min_salary='20000', max_salary='40000')), {'JR'})

    def test_search_matches_name_and_code(self):
        self.assertEqual(self._codes(self._fetch(search='senior')), {'SR'})
        self.assertEqual(self._codes(self._fetch(search='jr')), {'JR'})


class CreateTests(SalaryGradeAPITestCase):

    def _payload(self, **overrides):
        payload = {
            'company': self.company.pk, 'grade_name': 'Mid Level',
            'min_salary': '40000.00', 'max_salary': '60000.00', 'description': 'Middle band',
        }
        payload.update(overrides)
        return payload

    def test_creates_a_grade_with_a_generated_code(self):
        response = self.client.post(f'{BASE}create/', self._payload(), format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(response.data['grade_name'], 'Mid Level')
        self.assertRegex(response.data['grade_code'], GENERATED_CODE)
        self.assertTrue(response.data['grade_code'].startswith('MID-LEVEL-'))
        self.assertTrue(SalaryGrade.objects.filter(pk=response.data['id']).exists())

    def test_a_supplied_code_is_rejected(self):
        response = self.client.post(f'{BASE}create/', self._payload(grade_code='MID'), format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(SalaryGrade.objects.filter(grade_name='Mid Level').exists())

    def test_max_below_min_is_rejected(self):
        response = self.client.post(
            f'{BASE}create/', self._payload(min_salary='60000', max_salary='40000'), format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Maximum salary cannot be less than minimum salary', str(response.data['error']))

    def test_a_negative_salary_is_rejected(self):
        response = self.client.post(f'{BASE}create/', self._payload(min_salary='-1'), format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_a_blank_name_is_rejected(self):
        response = self.client.post(f'{BASE}create/', self._payload(grade_name='   '), format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        # DRF trims and refuses the blank itself, before validate_grade_name sees it.
        self.assertIn('grade_name', str(response.data['error']))

    def test_company_is_required(self):
        payload = self._payload()
        del payload['company']
        response = self.client.post(f'{BASE}create/', payload, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Company ID is required', str(response.data['error']))


class UpdateTests(SalaryGradeAPITestCase):

    def test_updates_the_supplied_fields(self):
        response = self.client.patch(
            f'{BASE}{self.junior.pk}/update/',
            {'grade_name': 'Junior Band', 'max_salary': '45000.00'}, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.junior.refresh_from_db()
        self.assertEqual(self.junior.grade_name, 'Junior Band')
        self.assertEqual(self.junior.max_salary, Decimal('45000.00'))
        self.assertEqual(self.junior.min_salary, Decimal('20000.00'))
        self.assertEqual(self.junior.grade_code, 'JR')

    def test_a_range_made_invalid_by_one_side_is_rejected(self):
        # Only max is sent; the check has to read min off the instance.
        response = self.client.patch(
            f'{BASE}{self.junior.pk}/update/', {'max_salary': '10000.00'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.junior.refresh_from_db()
        self.assertEqual(self.junior.max_salary, Decimal('40000.00'))

    def test_the_code_cannot_be_changed(self):
        response = self.client.patch(
            f'{BASE}{self.junior.pk}/update/', {'grade_code': 'NEW'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.junior.refresh_from_db()
        self.assertEqual(self.junior.grade_code, 'JR')

    def test_an_unknown_grade_is_a_400(self):
        response = self.client.patch(f'{BASE}999999/update/', {'grade_name': 'X'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class CloneTests(SalaryGradeAPITestCase):

    def test_clones_with_a_new_code(self):
        response = self.client.post(f'{BASE}{self.senior.pk}/clone/', {}, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertNotEqual(response.data['id'], self.senior.pk)
        self.assertNotEqual(response.data['grade_code'], 'SR')
        self.assertRegex(response.data['grade_code'], GENERATED_CODE)
        self.assertEqual(response.data['grade_name'], 'Senior Level')
        self.assertEqual(Decimal(response.data['min_salary']), self.senior.min_salary)
        self.assertEqual(Decimal(response.data['max_salary']), self.senior.max_salary)

    def test_body_fields_override_the_source(self):
        response = self.client.post(
            f'{BASE}{self.senior.pk}/clone/',
            {'grade_name': 'Senior Level II', 'max_salary': '120000.00'}, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        self.assertEqual(response.data['grade_name'], 'Senior Level II')
        self.assertEqual(Decimal(response.data['max_salary']), Decimal('120000.00'))
        self.assertEqual(Decimal(response.data['min_salary']), self.senior.min_salary)

    def test_clones_into_another_company(self):
        response = self.client.post(
            f'{BASE}{self.senior.pk}/clone/', {'company': self.other_company.pk}, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED, response.data)
        clone = SalaryGrade.objects.get(pk=response.data['id'])
        self.assertEqual(clone.company, self.other_company)

    def test_an_invalid_override_is_rejected(self):
        response = self.client.post(
            f'{BASE}{self.senior.pk}/clone/', {'max_salary': '1.00'}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class DeleteTests(SalaryGradeAPITestCase):

    def test_deletes_the_grade(self):
        response = self.client.delete(f'{BASE}{self.junior.pk}/delete/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(SalaryGrade.objects.filter(pk=self.junior.pk).exists())

    def test_an_unknown_grade_is_a_400(self):
        response = self.client.delete(f'{BASE}999999/delete/')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class HistoryTests(SalaryGradeAPITestCase):

    def test_instance_history_lists_the_update(self):
        self.client.patch(f'{BASE}{self.junior.pk}/update/', {'grade_name': 'Renamed'}, format='json')
        response = self.client.get(f'{BASE}{self.junior.pk}/history/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertGreaterEqual(response.data['total_changes'], 1)

    def test_model_history(self):
        response = self.client.get(f'{BASE}model-history/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)


class AccessTests(SalaryGradeAPITestCase):

    def test_unauthenticated_requests_are_refused(self):
        self.client.force_authenticate(user=None)
        response = self.client.get(f'{BASE}fetch-all/', {'company_id': self.company.pk})
        self.assertIn(response.status_code, (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN))

    def test_a_user_without_the_permission_is_forbidden(self):
        plain = get_user_model().objects.create_user(
            username='grade-plain', password='pass12345', email='grade-plain@test.com')
        self.client.force_authenticate(user=plain)

        response = self.client.post(f'{BASE}create/', {
            'company': self.company.pk, 'grade_name': 'Nope',
            'min_salary': '1', 'max_salary': '2',
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertFalse(SalaryGrade.objects.filter(grade_name='Nope').exists())
