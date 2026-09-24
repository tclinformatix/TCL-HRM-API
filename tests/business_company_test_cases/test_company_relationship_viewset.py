from django.test import TestCase
from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase
from rest_framework import status

from business_company.models import (
    Company,
    CompanyRelationship,
)

User = get_user_model()


class CompanyRelationshipViewsetTestCase(APITestCase):
    """Test suite for CompanyRelationshipViewset_ endpoints."""

    def setUp(self):
        self.user = User.objects.create_superuser(
            username='admin_rel_test',
            password='testpassword123',
            email='admin_rel@test.com'
        )
        self.client.force_authenticate(user=self.user)

        self.parent_company = Company.objects.create(
            name='Global Holdings Ltd',
            short_name='GHL',
            status='ACTIVE'
        )

        self.subsidiary_company = Company.objects.create(
            name='Tech Solutions Inc',
            short_name='TSI',
            status='ACTIVE'
        )

        self.partner_company = Company.objects.create(
            name='Logistics Express',
            short_name='LEX',
            status='ACTIVE'
        )

        self.relationship = CompanyRelationship.objects.create(
            from_company=self.parent_company,
            to_company=self.subsidiary_company,
            relationship_type='SUBSIDIARY',
            ownership_percentage=80.00,
            start_date='2024-01-01',
            description='Primary tech subsidiary'
        )

    def test_utils_endpoint(self):
        """Test GET /api/business_company/company-relationship/utils/"""
        # Static only
        url = '/api/business_company/company-relationship/utils/?static=true'
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('companies', response.data)
        self.assertIn('relationship_types', response.data)

        # Dynamic query with hierarchy, subsidiaries, sisters, partners
        dyn_url = f'/api/business_company/company-relationship/utils/?static=true&company_id={self.parent_company.id}&hierarchy=true&subsidiaries=true'
        dyn_res = self.client.get(dyn_url)
        self.assertEqual(dyn_res.status_code, status.HTTP_200_OK)
        self.assertIn('hierarchy', dyn_res.data)
        self.assertIn('subsidiaries', dyn_res.data)

    def test_fetch_all_relationships(self):
        """Test GET /api/business_company/company-relationship/fetch-all/"""
        url = f'/api/business_company/company-relationship/fetch-all/?company_id={self.parent_company.id}'
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        results = response.data.get('results', response.data)
        self.assertTrue(len(results) >= 1)
        self.assertEqual(results[0]['from_company'], self.parent_company.id)

    def test_details_endpoint(self):
        """Test GET /api/business_company/company-relationship/{id}/details/"""
        url = f'/api/business_company/company-relationship/{self.relationship.id}/details/'
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['id'], self.relationship.id)
        self.assertEqual(response.data['from_company_name'], 'Global Holdings Ltd')
        self.assertEqual(response.data['to_company_name'], 'Tech Solutions Inc')
        self.assertEqual(response.data['relationship_type'], 'SUBSIDIARY')

    def test_create_relationship(self):
        """Test POST /api/business_company/company-relationship/create/"""
        url = '/api/business_company/company-relationship/create/'
        payload = {
            'from_company': self.parent_company.id,
            'to_company': self.partner_company.id,
            'relationship_type': 'PARTNER',
            'description': 'Strategic supply chain partner',
            'start_date': '2024-06-01',
        }
        response = self.client.post(url, payload, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['relationship_type'], 'PARTNER')
        self.assertTrue(CompanyRelationship.objects.filter(
            from_company=self.parent_company,
            to_company=self.partner_company,
            relationship_type='PARTNER'
        ).exists())

    def test_create_self_relationship_validation_error(self):
        """Test validation error when from_company == to_company"""
        url = '/api/business_company/company-relationship/create/'
        payload = {
            'from_company': self.parent_company.id,
            'to_company': self.parent_company.id,
            'relationship_type': 'PARTNER',
        }
        response = self.client.post(url, payload, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_update_relationship(self):
        """Test PATCH /api/business_company/company-relationship/{id}/update/"""
        url = f'/api/business_company/company-relationship/{self.relationship.id}/update/'
        payload = {
            'ownership_percentage': 95.50,
            'description': 'Updated description',
        }
        response = self.client.patch(url, payload, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.relationship.refresh_from_db()
        self.assertEqual(float(self.relationship.ownership_percentage), 95.50)

    def test_fetch_all_filter_by_type_and_company(self):
        """Test GET /api/business_company/company-relationship/fetch-all/ with query filters"""
        # Filter subsidiaries
        url = f'/api/business_company/company-relationship/fetch-all/?company_id={self.parent_company.id}&relationship_type=SUBSIDIARY'
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        results = response.data.get('results', response.data)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]['relationship_type'], 'SUBSIDIARY')

        # Filter partner (empty initially)
        url_partner = f'/api/business_company/company-relationship/fetch-all/?company_id={self.parent_company.id}&relationship_type=PARTNER'
        res_partner = self.client.get(url_partner)
        self.assertEqual(res_partner.status_code, status.HTTP_200_OK)
        results_partner = res_partner.data.get('results', res_partner.data)
        self.assertEqual(len(results_partner), 0)

    def test_hierarchy_endpoint(self):
        """Test GET /api/business_company/company-relationship/hierarchy/{company_id}/"""
        url = f'/api/business_company/company-relationship/hierarchy/{self.parent_company.id}/'
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('subsidiaries', response.data)
        self.assertEqual(len(response.data['subsidiaries']), 1)

    def test_delete_relationship(self):
        """Test DELETE /api/business_company/company-relationship/{id}/delete/"""
        url = f'/api/business_company/company-relationship/{self.relationship.id}/delete/'
        response = self.client.delete(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(CompanyRelationship.objects.filter(id=self.relationship.id).exists())
