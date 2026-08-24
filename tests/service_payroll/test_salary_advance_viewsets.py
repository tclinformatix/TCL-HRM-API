from django.test import TestCase
from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase
from rest_framework import status
from django.utils import timezone
from decimal import Decimal
from datetime import date, timedelta
from audit.models import CRUDLog
from business_company.models import Company, CompanyLocation, CompanyDepartment, Designation
from employee.models import EmployeeBasicInformation
from service_payroll.models import SalaryAdvance, PayPeriod

User = get_user_model()


class BaseSalaryAdvanceTestCase(APITestCase):
    """Base test case with common setup for salary advance tests"""

    def setUp(self):
        # Create test user and authenticate
        # Superuser, because every endpoint under test is wrapped in @require_permission
        # and this fixture grants no permissions — without it each of these cases asserted
        # against a 403 it never looked at. require_permission short-circuits on is_superuser.
        # The username has to be an employee_id: created_by/updated_by are written straight
        # from request.user.username into an FK keyed by employee_id.
        self.user = User.objects.create_superuser(
            username='EMP001',
            password='testpass123',
            email='test@example.com'
        )
        self.client.force_authenticate(user=self.user)

        # Create company and related objects
        self.company = Company.objects.create(
            name='Test Company',
            short_name='TC',
            company_type='LLC',
            email='test@company.com',
            status='ACTIVE'
        )

        self.location = CompanyLocation.objects.create(
            company=self.company,
            name='Main Office',
            location_type='HQ',
            location_id_prefix=100,
            address_line1='123 Test St',
            city='Test City',
            country='US'
        )

        self.department = CompanyDepartment.objects.create(
            company=self.company,
            location=self.location,
            name='Engineering'
        )

        self.designation = Designation.objects.create(
            company=self.company,
            title='Software Engineer',
            designation_weight=100
        )

        # Create test employees
        self.employee = EmployeeBasicInformation.objects.create(
            employee_id='EMP001',
            employee_first_name='John',
            employee_last_name='Doe',
            employee_company=self.company,
            employee_working_location=self.location,
            employee_department=self.department,
            employee_designation=self.designation,
            employee_joining_date=date.today() - timedelta(days=365)
        )

        self.approver = EmployeeBasicInformation.objects.create(
            employee_id='MGR001',
            employee_first_name='Jane',
            employee_last_name='Manager',
            employee_company=self.company,
            employee_working_location=self.location,
            employee_department=self.department,
            employee_designation=self.designation,
            employee_joining_date=date.today() - timedelta(days=730)
        )

        # Create pay periods
        self.current_period = PayPeriod.objects.create(
            company=self.company,
            period_name='January 2025',
            start_date=date(2025, 1, 1),
            end_date=date(2025, 1, 31),
            payment_date=date(2025, 2, 5),
            status='OPEN'
        )

        self.next_period = PayPeriod.objects.create(
            company=self.company,
            period_name='February 2025',
            start_date=date(2025, 2, 1),
            end_date=date(2025, 2, 28),
            payment_date=date(2025, 3, 5),
            status='OPEN'
        )

        # Clear any existing audit logs from setup
        CRUDLog.objects.all().delete()


class SalaryAdvanceViewSetTestCase(BaseSalaryAdvanceTestCase):
    """SalaryAdvanceViewSet, as it is actually routed.

    These cases previously targeted `fetch-by-employee/`, `approve/`, `reject/`,
    `record-recovery/`, `statistics/` and `pending-recoveries/` — none of which exist.
    The real shape is:

    * listing is one paginated `fetch-all/` that requires `company_id` and filters on
      `status`, `employee_id`, dates and a search term;
    * approval is not an endpoint — an advance is submitted into the ERP signatory chain,
      which sets the status through its callback;
    * payment is `disburse/`, which records amount, date and account and posts an ERP
      voucher (the old `mark-paid/` flipped a status and recorded nothing);
    * recovery happens in payroll, against `SalaryAdvance.RECOVERABLE_STATUSES`.
    """

    LIST_URL = '/api/service_payroll/salary-advances/fetch-all/'

    def _advance(self, **kwargs):
        kwargs.setdefault('employee', self.employee)
        kwargs.setdefault('advance_amount', Decimal('5000.00'))
        kwargs.setdefault('advance_date', date.today())
        kwargs.setdefault('recovery_start_period', self.next_period)
        kwargs.setdefault('recovery_installments', 2)
        return SalaryAdvance.objects.create(**kwargs)

    # ── listing ─────────────────────────────────────────────────────────────
    def test_fetch_all_requires_a_company(self):
        """Advances are scoped to an employing company; an unscoped list is meaningless."""
        response = self.client.get(self.LIST_URL)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Company ID is required', str(response.data))

    def test_fetch_all_advances(self):
        self._advance(reason='Emergency')

        response = self.client.get(f'{self.LIST_URL}?company_id={self.company.id}')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        results = response.data['results']
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]['employee_id'], 'EMP001')

        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'READ')
        self.assertEqual(log.model_name, 'SalaryAdvance')
        self.assertEqual(log.user, self.user)

    def test_fetch_all_filters_by_status(self):
        self._advance(advance_amount=Decimal('3000.00'), status='PENDING')
        self._advance(advance_amount=Decimal('2000.00'),
                      advance_date=date.today() - timedelta(days=10), status='APPROVED')

        response = self.client.get(
            f'{self.LIST_URL}?company_id={self.company.id}&status=PENDING')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        results = response.data['results']
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]['status'], 'PENDING')

    def test_fetch_all_filters_by_employee(self):
        """This is what `fetch-by-employee/` was reaching for; it is a filter, not a route."""
        self._advance(advance_amount=Decimal('3000.00'))
        self._advance(advance_amount=Decimal('2000.00'),
                      advance_date=date.today() - timedelta(days=10))

        response = self.client.get(
            f'{self.LIST_URL}?company_id={self.company.id}'
            f'&employee_id={self.employee.employee_id}')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['results']), 2)

    def test_fetch_all_does_not_leak_another_company(self):
        other_company = Company.objects.create(
            name='Other Co', short_name='OC', company_type='LLC',
            email='other@co.com', status='ACTIVE')
        self._advance()

        response = self.client.get(f'{self.LIST_URL}?company_id={other_company.id}')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['results'], [])

    def test_fetch_single_advance(self):
        advance = self._advance()

        url = f'/api/service_payroll/salary-advances/{advance.id}/fetch-advance/'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(Decimal(response.data['advance_amount']), Decimal('5000.00'))

        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'READ')
        self.assertEqual(log.record_id, str(advance.id))

    # ── create / update / delete ────────────────────────────────────────────
    def test_create_advance(self):
        url = '/api/service_payroll/salary-advances/create/'
        data = {
            'employee': self.employee.pk,
            'advance_amount': '5000.00',
            'advance_date': date(2025, 1, 15).isoformat(),
            'recovery_start_period': self.next_period.pk,
            'recovery_installments': 2,
            'reason': 'Medical emergency'
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED, msg=response.data)
        advance = SalaryAdvance.objects.get(employee=self.employee)
        self.assertEqual(advance.advance_amount, Decimal('5000.00'))
        self.assertEqual(advance.installment_amount, Decimal('2500.00'))
        self.assertEqual(advance.remaining_balance, Decimal('5000.00'))
        # DRAFT, not PENDING: an advance becomes PENDING when it is *submitted* into the
        # signatory chain, which is a separate deliberate step.
        self.assertEqual(advance.status, 'DRAFT')

        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'CREATE')
        self.assertEqual(log.model_name, 'SalaryAdvance')

    def test_create_advance_rejects_invalid_data(self):
        url = '/api/service_payroll/salary-advances/create/'
        data = {
            'employee': self.employee.pk,
            'advance_amount': '-100.00',
            'advance_date': (date.today() + timedelta(days=30)).isoformat(),
            'recovery_start_period': self.next_period.pk,
            'recovery_installments': 0,
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        # Field errors arrive flattened into one 'error' string.
        message = str(response.data)
        self.assertIn('advance_amount', message)
        self.assertIn('recovery_installments', message)

    def test_update_advance(self):
        advance = self._advance(status='DRAFT')

        url = f'/api/service_payroll/salary-advances/{advance.id}/update/'
        response = self.client.put(url, {
            'employee': self.employee.pk,
            'advance_amount': '4000.00',
            'advance_date': date(2025, 1, 15).isoformat(),
            'recovery_start_period': self.next_period.pk,
            'recovery_installments': 2,
            'reason': 'Revised',
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK, msg=response.data)
        advance.refresh_from_db()
        self.assertEqual(advance.advance_amount, Decimal('4000.00'))

    def test_delete_advance(self):
        advance = self._advance(status='DRAFT')

        url = f'/api/service_payroll/salary-advances/{advance.id}/delete/'
        response = self.client.delete(url)

        self.assertIn(response.status_code,
                      (status.HTTP_200_OK, status.HTTP_204_NO_CONTENT))
        self.assertFalse(SalaryAdvance.objects.filter(id=advance.id).exists())

    # ── disbursement ────────────────────────────────────────────────────────
    def test_disburse_is_routed(self):
        """`disburse/` and its two siblings were unrouted while the frontend called them,
        so the whole disbursement flow answered 404."""
        advance = self._advance(status='APPROVED')

        url = f'/api/service_payroll/salary-advances/{advance.id}/disbursements/'
        response = self.client.get(url)

        self.assertNotEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_erp_bank_accounts_requires_a_company(self):
        url = '/api/service_payroll/salary-advances/erp-bank-accounts/'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('company_id', str(response.data))

    # ── statistics ──────────────────────────────────────────────────────────
    def test_company_statistics(self):
        """`statistics/` was never a route; the endpoint is `company-statistics/`."""
        self._advance(status='DISBURSED')

        url = (f'/api/service_payroll/salary-advances/company-statistics/'
               f'?company_id={self.company.id}')
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)

    def test_unauthenticated_access(self):
        """Test unauthenticated access to endpoints"""
        self.client.logout()

        response = self.client.get(f'{self.LIST_URL}?company_id={self.company.id}')

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)


class SalaryAdvanceModelTestCase(TestCase):
    """Test cases for SalaryAdvance model"""

    def setUp(self):
        # Create minimal test data
        self.company = Company.objects.create(
            name='Test Company',
            short_name='TC',
            company_type='LLC'
        )

        self.location = CompanyLocation.objects.create(
            company=self.company,
            name='Main Office',
            location_type='HQ',
            location_id_prefix=100,
            address_line1='123 Test St',
            city='Test City',
            country='US'
        )

        self.employee = EmployeeBasicInformation.objects.create(
            employee_id='EMP001',
            employee_first_name='John',
            employee_last_name='Doe',
            employee_company=self.company,
            employee_working_location=self.location,
            employee_joining_date=date.today()
        )

        self.pay_period = PayPeriod.objects.create(
            company=self.company,
            period_name='January 2025',
            start_date=date(2025, 1, 1),
            end_date=date(2025, 1, 31),
            payment_date=date(2025, 2, 5)
        )

    def test_advance_creation(self):
        """Test salary advance creation and calculated fields"""
        advance = SalaryAdvance.objects.create(
            employee=self.employee,
            advance_amount=Decimal('6000.00'),
            advance_date=date.today(),
            recovery_start_period=self.pay_period,
            recovery_installments=3
        )

        # Check calculated fields
        self.assertEqual(advance.installment_amount, Decimal('2000.00'))
        self.assertEqual(advance.remaining_balance, Decimal('6000.00'))
        # DRAFT is the model default — PENDING is reached by submitting into the
        # signatory chain, not by creating the record.
        self.assertEqual(advance.status, 'DRAFT')

    def test_advance_str_representation(self):
        """Test string representation of salary advance"""
        advance = SalaryAdvance.objects.create(
            employee=self.employee,
            advance_amount=Decimal('5000.00'),
            advance_date=date.today(),
            recovery_start_period=self.pay_period,
            recovery_installments=2
        )

        expected_str = f"{self.employee.employee_id} - Advance - 5000.00"
        self.assertEqual(str(advance), expected_str)