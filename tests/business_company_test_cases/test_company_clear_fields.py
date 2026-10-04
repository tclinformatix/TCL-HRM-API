"""
The company edit form sends empty strings so a user can clear an optional
field; the update serializer must accept them (multipart PATCH).
"""
from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.test import APITestCase

from business_company.models import Company, CompanyGroup

User = get_user_model()


class CompanyClearFieldsTest(APITestCase):
    def test_empty_values_clear_optional_fields(self):
        self.client.force_authenticate(
            user=User.objects.create_superuser(username='clear_admin', password='x12345678', email='c@test.com')
        )
        group = CompanyGroup.objects.create(name='G')
        company = Company.objects.create(
            name='Clear Co', short_name='CC', phone='123', website='https://a.example', company_group=group,
        )
        response = self.client.patch(
            f'/api/business_company/company/{company.pk}/update/',
            {'phone': '', 'website': '', 'company_group': ''},
            format='multipart',
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        company.refresh_from_db()
        self.assertEqual(company.phone, '')
        self.assertEqual(company.website, '')
        self.assertIsNone(company.company_group)
