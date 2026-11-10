from datetime import date, timedelta

from django.core.cache import cache
from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase, TestCase
from django.utils import timezone
from rest_framework_simplejwt.tokens import RefreshToken

from authentication.employee_access import has_access_q, status_grants_access
from authentication.middleware import ActiveEmployeeMiddleware
from authentication.models import HRMUser
from business_company.models import Company, CompanyDepartment, CompanyLocation
from employee.models import EmployeeBasicInformation


class StatusGrantsAccessTest(SimpleTestCase):
    today = date(2026, 9, 27)

    def test_active_is_let_in(self):
        self.assertTrue(status_grants_access('Active', None, self.today))

    def test_exit_date_ahead_is_let_in(self):
        for status in ('Resigned', 'Terminated', 'Retired'):
            for exit_date in (self.today + timedelta(days=1), self.today + timedelta(days=5)):
                with self.subTest(status=status, exit_date=exit_date):
                    self.assertTrue(status_grants_access(status, exit_date, self.today))

    def test_exit_date_today_passed_or_missing_is_refused(self):
        # The exit date is the first day gone, so it is refused on the day itself.
        for status in ('Resigned', 'Terminated', 'Retired'):
            for exit_date in (self.today, self.today - timedelta(days=1), None):
                with self.subTest(status=status, exit_date=exit_date):
                    self.assertFalse(status_grants_access(status, exit_date, self.today))

    def test_other_statuses_are_refused(self):
        for status in ('Inactive', 'On Leave', ''):
            with self.subTest(status=status):
                self.assertFalse(status_grants_access(status, self.today + timedelta(days=30), self.today))


class EmployeeExitDateAccessTest(TestCase):
    def setUp(self):
        cache.clear()
        company = Company.objects.create(name="Test Company", short_name="TSTCO")
        location = CompanyLocation.objects.create(
            company=company, name="Main Office", location_type="HQ", location_id_prefix=1,
            address_line1="123 Test Street", city="Test City", country="BD",
        )
        department = CompanyDepartment.objects.create(company=company, name="IT", location=location)
        self.employee = EmployeeBasicInformation.objects.create(
            employee_id="TSTCO001", employee_first_name="John", employee_last_name="Doe",
            employee_company=company, employee_working_location=location,
            employee_department=department,
            employee_joining_date=timezone.localdate(),
        )
        self.user = HRMUser.objects.create_user(
            username="TSTCO001", email="john@example.com", password="password123",
            employee_profile=self.employee,
        )
        self.middleware = ActiveEmployeeMiddleware(lambda request: HttpResponse('ok'))
        self.factory = RequestFactory()
        self.today = timezone.localdate()

    def _set(self, **fields):
        for name, value in fields.items():
            setattr(self.employee, name, value)
        self.employee.save()  # the post_save signal drops the cached status

    def _middleware_status(self):
        token = str(RefreshToken.for_user(self.user).access_token)
        request = self.factory.get('/', HTTP_AUTHORIZATION=f'Bearer {token}')
        return self.middleware(request).status_code

    def _query_lets_in(self):
        return EmployeeBasicInformation.objects.filter(
            has_access_q(), employee_id=self.employee.employee_id,
        ).exists()

    def test_resigned_with_future_date_keeps_access(self):
        self._set(employee_status='Resigned', employee_resigned_date=self.today + timedelta(days=5))
        self.assertEqual(self._middleware_status(), 200)
        self.assertTrue(self._query_lets_in())

    def test_terminated_keeps_access_on_last_working_day(self):
        # Tomorrow is the exit date, so today is the last working day.
        self._set(employee_status='Terminated', employee_termination_date=self.today + timedelta(days=1))
        self.assertEqual(self._middleware_status(), 200)
        self.assertTrue(self._query_lets_in())

    def test_terminated_is_locked_out_on_the_exit_date(self):
        self._set(employee_status='Terminated', employee_termination_date=self.today)
        self.assertEqual(self._middleware_status(), 401)
        self.assertFalse(self._query_lets_in())

    def test_retired_in_the_past_is_locked_out(self):
        self._set(employee_status='Retired', employee_retired_date=self.today - timedelta(days=1))
        self.assertEqual(self._middleware_status(), 401)
        self.assertFalse(self._query_lets_in())

    def test_date_of_another_exit_does_not_count(self):
        self._set(employee_status='Resigned', employee_termination_date=self.today + timedelta(days=5))
        self.assertEqual(self._middleware_status(), 401)
        self.assertFalse(self._query_lets_in())
