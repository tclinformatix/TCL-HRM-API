from django.test import TestCase
from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase
from rest_framework import status

from business_company.models import (
    Company,
    CompanyLocation,
    CompanyDepartment,
    EmployeeIDCreationSettings,
)
from employee.models import EmployeeBasicInformation

User = get_user_model()


class CompanyEmployeeIdSettingsViewsetTestCase(APITestCase):
    """Test suite for CompanyEmployeeIdSettingsViewset_ endpoints."""

    def setUp(self):
        self.user = User.objects.create_superuser(
            username='admin_test',
            password='testpassword123',
            email='admin@test.com'
        )
        self.client.force_authenticate(user=self.user)

        self.company = Company.objects.create(
            name='Acme Corporation',
            short_name='ACME',
            employee_id_prefix='ACM',
            status='ACTIVE'
        )

        self.location = CompanyLocation.objects.create(
            company=self.company,
            name='Dhaka HQ',
            location_type='HQ',
            location_id_prefix='01',
            address_line1='Gulshan 2',
            city='Dhaka',
            country='BD'
        )

        self.department = CompanyDepartment.objects.create(
            company=self.company,
            location=self.location,
            name='Software Engineering',
            department_id_prefix='SE'
        )

        self.settings = EmployeeIDCreationSettings.objects.create(
            company=self.company,
            use_company_prefix=True,
            use_location_prefix=True,
            use_department_prefix=False,
            id_format='{company_prefix}{location_prefix}{id_number}',
            id_length=4,
            padding_type='0',
            starting_number=1,
            separator='',
            case_format='upper',
            analyze_existing_ids=True,
            allow_duplicates=False,
            is_active=True
        )

    def test_utils_endpoint(self):
        """Test GET /api/business_company/company-employee-id-settings/utils/"""
        # Static only
        url = '/api/business_company/company-employee-id-settings/utils/?static=true'
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('companies', response.data)
        self.assertIn('id_format', response.data)
        self.assertIn('padding_type', response.data)
        self.assertIn('case_format', response.data)

        # Dynamic with company_id
        dyn_url = f'/api/business_company/company-employee-id-settings/utils/?static=true&location=true&department=true&company_id={self.company.id}'
        dyn_response = self.client.get(dyn_url)
        self.assertEqual(dyn_response.status_code, status.HTTP_200_OK)
        self.assertIn('locations', dyn_response.data)
        self.assertIn('departments', dyn_response.data)

    def test_fetch_all_settings(self):
        """Test GET /api/business_company/company-employee-id-settings/fetch-all/"""
        url = f'/api/business_company/company-employee-id-settings/fetch-all/?company_id={self.company.id}'
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        results = response.data.get('results', response.data)
        self.assertTrue(len(results) >= 1)
        self.assertEqual(results[0]['company'], self.company.id)

    def test_details_endpoint(self):
        """Test GET /api/business_company/company-employee-id-settings/{id}/details/"""
        url = f'/api/business_company/company-employee-id-settings/{self.settings.id}/details/'
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['id'], self.settings.id)
        self.assertEqual(response.data['company_name'], 'Acme Corporation')
        self.assertIn('sample_preview', response.data)

    def test_create_settings(self):
        """Test POST /api/business_company/company-employee-id-settings/create/"""
        new_company = Company.objects.create(
            name='Beta Industries',
            short_name='BETA',
            employee_id_prefix='BET'
        )
        url = '/api/business_company/company-employee-id-settings/create/'
        payload = {
            'company': new_company.id,
            'use_company_prefix': True,
            'use_location_prefix': False,
            'use_department_prefix': False,
            'id_format': '{company_prefix}{id_number}',
            'id_length': 5,
            'padding_type': '0',
            'starting_number': 100,
            'case_format': 'upper',
            'is_active': True,
        }
        response = self.client.post(url, payload, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['company_name'], 'Beta Industries')
        self.assertTrue(EmployeeIDCreationSettings.objects.filter(company=new_company).exists())

    def test_update_settings(self):
        """Test PATCH /api/business_company/company-employee-id-settings/{id}/update/"""
        url = f'/api/business_company/company-employee-id-settings/{self.settings.id}/update/'
        payload = {
            'id_length': 6,
            'separator': '-',
        }
        response = self.client.patch(url, payload, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.settings.refresh_from_db()
        self.assertEqual(self.settings.id_length, 6)
        self.assertEqual(self.settings.separator, '-')

    def test_preview_endpoint(self):
        """Test POST /api/business_company/company-employee-id-settings/preview/"""
        url = '/api/business_company/company-employee-id-settings/preview/'
        payload = {
            'location_id': self.location.id,
            'department_id': self.department.id,
        }
        response = self.client.post(url, payload, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('preview_id', response.data)
        self.assertIn('next_number', response.data)

    def test_generate_employee_id(self):
        """Test POST /api/business_company/company-employee-id-settings/generate-employee-id/"""
        url = '/api/business_company/company-employee-id-settings/generate-employee-id/'
        payload = {
            'location_id': self.location.id,
        }
        response = self.client.post(url, payload, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertIn('employee_id', response.data)
        self.assertEqual(response.data['company'], 'Acme Corporation')

    def test_analyze_existing_ids(self):
        """Test GET /api/business_company/company-employee-id-settings/{id}/analyze-existing-ids/"""
        url = f'/api/business_company/company-employee-id-settings/{self.settings.id}/analyze-existing-ids/'
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('analysis_results', response.data)

    def test_validate_settings(self):
        """Test POST /api/business_company/company-employee-id-settings/{id}/validate-settings/"""
        url = f'/api/business_company/company-employee-id-settings/{self.settings.id}/validate-settings/'
        response = self.client.post(url, {}, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data.get('settings_valid'))

    def test_usage_statistics(self):
        """Test GET /api/business_company/company-employee-id-settings/usage-statistics/"""
        url = '/api/business_company/company-employee-id-settings/usage-statistics/'
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('overall_stats', response.data)
        self.assertIn('company_breakdown', response.data)

    def test_delete_settings(self):
        """Test DELETE /api/business_company/company-employee-id-settings/{id}/delete/"""
        url = f'/api/business_company/company-employee-id-settings/{self.settings.id}/delete/'
        response = self.client.delete(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(EmployeeIDCreationSettings.objects.filter(id=self.settings.id).exists())
