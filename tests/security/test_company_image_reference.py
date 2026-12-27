"""
ERP asks for a company's logo by its reference. That is normally the HRM id, but
ERP-only companies have references such as 'SL01', which must not be an error.
"""
from unittest import mock

from django.test import TestCase

from authentication.utils.service_auth import SERVICE_AUTH
from business_company.models import Company

URL = '/api/sync_provider/companies/image/'


class CompanyImageReferenceTests(TestCase):

    @classmethod
    def setUpTestData(cls):
        cls.company = Company.objects.create(name='One')
        Company.objects.create(name='Two')

    def fetch(self, **params):
        with mock.patch('sync_provider.authentication.ServiceAuthentication.authenticate',
                        return_value=(None, SERVICE_AUTH)):
            response = self.client.get(URL, params)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def test_an_hrm_id_gives_that_company(self):
        self.assertEqual(self.fetch(company_reference_id=self.company.pk)['count'], 1)

    def test_a_reference_hrm_does_not_know_gives_nothing(self):
        for reference in ('SL01', '999999999', 'None', '1.5'):
            with self.subTest(reference=reference):
                body = self.fetch(company_reference_id=reference)
                self.assertTrue(body['success'])
                self.assertEqual((body['count'], body['data']), (0, []))

    def test_no_reference_gives_every_company(self):
        self.assertEqual(self.fetch()['count'], Company.objects.count())

    def test_an_unsigned_request_is_still_refused(self):
        self.assertIn(self.client.get(URL, {'company_reference_id': 'SL01'}).status_code, (401, 403))
