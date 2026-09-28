"""
Shared fixtures for the security tests.

Each test gets a private in-memory cache (rate-limit counters, revoked
sessions, nonces) so they neither depend on nor disturb the shared Redis test
database, and rate limiting is switched on (it is off for the rest of the suite).
"""
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from authentication.models import HRMUser
from business_company.models import Company, CompanyDepartment, CompanyLocation, Designation
from employee.models import EmployeeBasicInformation, EmployeeContactInformation

LOCMEM = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'security-tests'}}

SERVICE = 'erp_service'
SECRET = 'security-test-secret'


@override_settings(
    CACHES=LOCMEM,
    AUTH_RATE_LIMITS_ENABLED=True,
    AUTH_REFRESH_COOKIE_SECURE=False,
    ALLOWED_SERVICES=[SERVICE],
    SERVICE_AUTH_SECRET=SECRET,
    PERMISSION_CACHE_ENABLED=True,
)
class SecurityTestCase(TestCase):
    password = 'Str0ng!Passw0rd'

    def setUp(self):
        from django.core.cache import cache
        cache.clear()
        self.client = APIClient()
        self.company = Company.objects.create(name='Sec Co', short_name='SEC', employee_id_prefix='SEC')
        self.location = CompanyLocation.objects.create(
            company=self.company, name='HQ', location_type='HQ', location_id_prefix=1,
            address_line1='1 St', city='Dhaka', country='BD',
        )
        self.department = CompanyDepartment.objects.create(company=self.company, name='IT', location=self.location)
        self.designation = Designation.objects.create(company=self.company, title='Engineer')
        self.employee, self.user = self.make_employee_user('SEC001', 'sec001@example.com')

    def make_employee_user(self, employee_id, email, status='Active', **user_fields):
        employee = EmployeeBasicInformation.objects.create(
            employee_id=employee_id,
            employee_first_name='Test',
            employee_last_name=employee_id,
            employee_company=self.company,
            employee_working_location=self.location,
            employee_department=self.department,
            employee_designation=self.designation,
            employee_joining_date=timezone.now().date(),
            employee_status=status,
        )
        EmployeeContactInformation.objects.create(
            employee_id=employee,
            employee_personal_contact_no='01700000000',
            employee_personal_email=email,
            employee_office_email='',
            employee_present_address='x',
            employee_permanent_address='x',
        )
        user_fields.setdefault('is_verified', True)
        user = HRMUser.objects.create_user(
            username=employee_id, email=email, password=self.password,
            employee_profile=employee, **user_fields,
        )
        return employee, user

    def login(self, identifier=None, password=None, ip='10.0.0.1'):
        return self.client.post(
            '/api/auth/login/',
            {'identifier': identifier or self.user.username, 'password': password or self.password},
            format='json', REMOTE_ADDR=ip,
        )

    def bearer(self, access):
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {access}')
