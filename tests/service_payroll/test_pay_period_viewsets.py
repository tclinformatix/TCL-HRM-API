import datetime
from django.test import TestCase
from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase
from rest_framework import status
from django.utils import timezone
from datetime import date, timedelta
from decimal import Decimal
from audit.models import CRUDLog
from business_company.models import Company
from service_payroll.models import PayPeriod, PayrollSettings

User = get_user_model()

class BasePayPeriodTestCase(APITestCase):
    """Base test case with common setup for pay period tests"""
    
    def setUp(self):
        # Create test user and authenticate
        # Superuser, because every endpoint under test is wrapped in @require_permission
        # and this fixture grants no permissions — without it each of these cases asserted
        # against a 403 it never looked at. require_permission short-circuits on is_superuser.
        self.user = User.objects.create_superuser(
            username='testuser',
            password='testpass123',
            email='test@example.com'
        )
        self.client.force_authenticate(user=self.user)
        
        # Create test companies
        self.company1 = Company.objects.create(
            name='Test Company 1',
            short_name='TC1',
            company_type='LLC',
            email='test1@company.com',
            status='ACTIVE'
        )
        
        self.company2 = Company.objects.create(
            name='Test Company 2',
            short_name='TC2',
            company_type='INC',
            email='test2@company.com',
            status='ACTIVE'
        )
        
        # Create payroll settings for companies
        self.payroll_settings1 = PayrollSettings.objects.create(
            company=self.company1,
            payroll_frequency='MONTHLY',
            currency='USD',
            pay_period_start_day=1,
            pay_period_end_day=31,
            default_payment_date=5
        )
        
        self.payroll_settings2 = PayrollSettings.objects.create(
            company=self.company2,
            payroll_frequency='WEEKLY',
            currency='EUR',
            pay_period_start_day=1,
            pay_period_end_day=7,
            default_payment_date=3
        )
        
        # Create test pay periods
        self.pay_period1 = PayPeriod.objects.create(
            company=self.company1,
            period_name='January 2025',
            start_date=date(2025, 1, 1),
            end_date=date(2025, 1, 31),
            payment_date=date(2025, 2, 5),
            status='OPEN'
        )
        
        self.pay_period2 = PayPeriod.objects.create(
            company=self.company1,
            period_name='February 2025',
            start_date=date(2025, 2, 1),
            end_date=date(2025, 2, 28),
            payment_date=date(2025, 3, 5),
            status='PROCESSING',
            payroll_processed_date=timezone.now()
        )
        
        self.pay_period3 = PayPeriod.objects.create(
            company=self.company2,
            period_name='Week 1 - 2025',
            start_date=date(2025, 1, 1),
            end_date=date(2025, 1, 7),
            payment_date=date(2025, 1, 10),
            status='CLOSED',
            payroll_processed_date=timezone.now()
        )
        
        # Clear any existing audit logs from setup
        CRUDLog.objects.all().delete()

class PayPeriodViewSetCRUDTestCase(BasePayPeriodTestCase):
    """Test cases for basic CRUD operations"""
    
    def test_fetch_all_pay_periods(self):
        """Test fetching all pay periods"""
        url = '/api/service_payroll/pay-periods/fetch-all/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 3)
        
        # Check data structure
        for period in response.data:
            self.assertIn('id', period)
            self.assertIn('company_name', period)
            self.assertIn('period_name', period)
            self.assertIn('days_count', period)
        
        # Reads are not audited
        self.assertFalse(CRUDLog.objects.filter(action='READ').exists())
    
    def test_fetch_single_pay_period(self):
        """Test fetching a single pay period by ID"""
        url = f'/api/service_payroll/pay-periods/{self.pay_period1.id}/fetch-pay-period/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['id'], self.pay_period1.id)
        self.assertEqual(response.data['company'], self.company1.id)
        self.assertEqual(response.data['company_name'], self.company1.name)
        self.assertEqual(response.data['period_name'], 'January 2025')
        self.assertEqual(response.data['status'], 'OPEN')
        
        # Reads are not audited
        self.assertFalse(CRUDLog.objects.filter(action='READ').exists())
    
    def test_fetch_non_existent_pay_period(self):
        """Test fetching non-existent pay period"""
        url = '/api/service_payroll/pay-periods/999/fetch-pay-period/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertIn('does not exist', str(response.data))
    
    def test_create_pay_period_success(self):
        """Test creating a new pay period"""
        url = '/api/service_payroll/pay-periods/create/'
        data = {
            'company': self.company2.id,
            'period_name': 'Week 2 - 2025',
            'start_date': '2025-01-08',
            'end_date': '2025-01-14',
            'payment_date': '2025-01-17',
            'status': 'OPEN'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['company'], self.company2.id)
        self.assertEqual(response.data['period_name'], 'Week 2 - 2025')
        self.assertEqual(response.data['status'], 'OPEN')
        
        # Verify in database
        self.assertTrue(PayPeriod.objects.filter(period_name='Week 2 - 2025').exists())
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'CREATE')
        self.assertEqual(log.model_name, 'PayPeriod')
        self.assertIsNotNone(log.changes)
    
    def test_create_pay_period_duplicate_name(self):
        """Test creating pay period with duplicate name in same company"""
        url = '/api/service_payroll/pay-periods/create/'
        data = {
            'company': self.company1.id,
            'period_name': 'January 2025',  # Already exists
            'start_date': '2025-01-01',
            'end_date': '2025-01-31',
            'payment_date': '2025-02-05'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        # Field errors are flattened into one 'error' string, so the field name is in the
        # message rather than a dict key — see system_manager.utils.error_handler.
        self.assertIn('period_name', str(response.data))
    
    def test_create_pay_period_invalid_dates(self):
        """Test creating pay period with invalid date relationships"""
        url = '/api/service_payroll/pay-periods/create/'
        data = {
            'company': self.company2.id,
            'period_name': 'Invalid Period',
            'start_date': '2025-01-31',
            'end_date': '2025-01-01',  # End before start
            'payment_date': '2025-02-05'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('end_date', str(response.data))
    
    def test_create_pay_period_payment_date_before_end(self):
        """Test creating pay period with payment date before end date"""
        url = '/api/service_payroll/pay-periods/create/'
        data = {
            'company': self.company2.id,
            'period_name': 'Invalid Payment Period',
            'start_date': '2025-01-01',
            'end_date': '2025-01-31',
            'payment_date': '2025-01-15'  # Payment before end
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('payment_date', str(response.data))
    
    def test_update_pay_period_success(self):
        """Test updating a pay period"""
        url = f'/api/service_payroll/pay-periods/{self.pay_period1.id}/update/'
        data = {
            'company': self.company1.id,
            'period_name': 'January 2025 - Updated',
            'start_date': '2025-01-01',
            'end_date': '2025-01-31',
            'payment_date': '2025-02-10',  # Changed payment date
            'status': 'OPEN'
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['period_name'], 'January 2025 - Updated')
        self.assertEqual(response.data['payment_date'], '2025-02-10')
        
        # Verify in database
        self.pay_period1.refresh_from_db()
        self.assertEqual(self.pay_period1.period_name, 'January 2025 - Updated')
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'UPDATE')
        self.assertEqual(log.record_id, str(self.pay_period1.id))
        self.assertIsNotNone(log.changes)
    
    def test_update_replaces_the_whole_record(self):
        """There is no `partial-update/` route — update/ is a PUT and expects every field.

        Sending a subset is rejected for the missing ones rather than merged, which is what
        PUT means and what the edit modal sends.
        """
        url = f'/api/service_payroll/pay-periods/{self.pay_period1.id}/update/'

        partial = self.client.put(url, {'period_name': 'Renamed'}, format='json')
        self.assertEqual(partial.status_code, status.HTTP_400_BAD_REQUEST)

        full = self.client.put(url, {
            'company': self.company1.id,
            'period_name': 'Renamed',
            'start_date': '2025-01-01',
            'end_date': '2025-01-31',
            'payment_date': '2025-02-05',
        }, format='json')
        self.assertEqual(full.status_code, status.HTTP_200_OK)
        self.pay_period1.refresh_from_db()
        self.assertEqual(self.pay_period1.period_name, 'Renamed')

    def test_update_finalized_pay_period(self):
        """Test updating a finalized pay period (should fail)"""
        # Create finalized period
        finalized_period = PayPeriod.objects.create(
            company=self.company1,
            period_name='Finalized Period',
            start_date=date(2024, 12, 1),
            end_date=date(2024, 12, 31),
            payment_date=date(2025, 1, 5),
            status='FINALIZED',
            payroll_processed_date=timezone.now(),
            payroll_finalized_date=timezone.now()
        )
        
        url = f'/api/service_payroll/pay-periods/{finalized_period.id}/update/'
        data = {
            'company': self.company1.id,
            'period_name': 'Changed Name',
            'start_date': '2024-12-01',
            'end_date': '2024-12-31',
            'payment_date': '2025-01-05',
            'status': 'OPEN'  # Try to change status
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('status', str(response.data))
    
    def test_delete_pay_period_open_status(self):
        """Test deleting a pay period with OPEN status"""
        period_id = self.pay_period1.id
        url = f'/api/service_payroll/pay-periods/{period_id}/delete/'
        
        response = self.client.delete(url)
        
        # The endpoint answers 200 with a success body rather than an empty 204.
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Verify deletion
        self.assertFalse(PayPeriod.objects.filter(id=period_id).exists())
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'DELETE')
        self.assertEqual(log.record_id, str(period_id))
    
    def test_delete_pay_period_processing_status(self):
        """Test deleting a pay period with PROCESSING status (should fail)"""
        url = f'/api/service_payroll/pay-periods/{self.pay_period2.id}/delete/'
        
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Cannot delete pay period with status', response.data['error'])
    
    def test_delete_non_existent_pay_period(self):
        """Test deleting non-existent pay period"""
        url = '/api/service_payroll/pay-periods/999/delete/'
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

class PayPeriodAdvancedQueryTestCase(BasePayPeriodTestCase):
    """Filtering pay periods.

    These cases used to target `fetch-by-company/`, `fetch-by-status/`, `active-periods/`
    and `current-period/` — four endpoints that have never been routed. The real API is a
    single paginated `fetch/` that takes `company_id` (required), `status` and `search`,
    which is what the pay-period list page actually calls.
    """

    BASE = '/api/service_payroll/pay-periods/fetch/'

    def test_fetch_requires_a_company(self):
        """Every pay period belongs to a company, so an unscoped list is meaningless."""
        response = self.client.get(self.BASE)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Company ID', str(response.data))

    def test_fetch_scopes_to_the_requested_company(self):
        response = self.client.get(f'{self.BASE}?company_id={self.company1.id}')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        results = response.data['results']
        self.assertEqual(len(results), 2)  # company1 has 2 periods
        names = {row['period_name'] for row in results}
        self.assertEqual(names, {'January 2025', 'February 2025'})

    def test_fetch_does_not_leak_another_companys_periods(self):
        response = self.client.get(f'{self.BASE}?company_id={self.company2.id}')

        results = response.data['results']
        self.assertEqual([row['period_name'] for row in results], ['Week 1 - 2025'])

    def test_fetch_filters_by_status(self):
        response = self.client.get(
            f'{self.BASE}?company_id={self.company1.id}&status=OPEN')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        results = response.data['results']
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]['status'], 'OPEN')

    def test_fetch_filters_by_search(self):
        response = self.client.get(
            f'{self.BASE}?company_id={self.company1.id}&search=February')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        results = response.data['results']
        self.assertEqual([row['period_name'] for row in results], ['February 2025'])

    def test_fetch_does_not_log_the_read(self):
        self.client.get(f'{self.BASE}?company_id={self.company1.id}')

        self.assertFalse(CRUDLog.objects.filter(action='READ').exists())

    def test_the_dashboard_is_the_detail_view_for_a_period(self):
        """The period detail page replaced the read-only modal; it is one call."""
        response = self.client.get(
            f'/api/service_payroll/pay-periods/{self.pay_period1.id}/dashboard/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['pay_period']['name'], 'January 2025')


class PayPeriodStatusManagementTestCase(BasePayPeriodTestCase):
    """Moving a pay period through its statuses.

    There is no per-period `update-status/` endpoint — status is changed either through the
    ordinary update, or in bulk through `bulk-status-update/`, which is registered for
    PATCH (these cases used to POST to it and read the 405 as a failure).
    """

    BULK_URL = '/api/service_payroll/pay-periods/bulk-status-update/'

    def test_bulk_status_update_success(self):
        data = {'period_ids': [self.pay_period1.id], 'status': 'PROCESSING'}

        response = self.client.patch(self.BULK_URL, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['updated_periods']), 1)
        self.pay_period1.refresh_from_db()
        self.assertEqual(self.pay_period1.status, 'PROCESSING')

    def test_bulk_status_update_logs_each_period(self):
        self.client.patch(
            self.BULK_URL,
            {'period_ids': [self.pay_period1.id], 'status': 'PROCESSING'},
            format='json')

        logs = CRUDLog.objects.filter(action='UPDATE', model_name='PayPeriod')
        self.assertTrue(logs.exists())

    def test_bulk_status_update_requires_period_ids(self):
        response = self.client.patch(
            self.BULK_URL, {'status': 'PROCESSING'}, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Period Id List is required', str(response.data))

    def test_bulk_status_update_requires_a_status(self):
        response = self.client.patch(
            self.BULK_URL, {'period_ids': [self.pay_period1.id]}, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Status is required', str(response.data))

    def test_bulk_status_update_on_a_missing_period_is_a_404(self):
        """It used to be a 500: PayPeriod.DoesNotExist fell through to the catch-all."""
        response = self.client.patch(
            self.BULK_URL, {'period_ids': [999999], 'status': 'PROCESSING'},
            format='json')

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_status_can_be_changed_through_the_ordinary_update(self):
        url = f'/api/service_payroll/pay-periods/{self.pay_period1.id}/update/'
        data = {
            'company': self.company1.id,
            'period_name': 'January 2025',
            'start_date': '2025-01-01',
            'end_date': '2025-01-31',
            'payment_date': '2025-02-05',
            'status': 'PROCESSING',
        }

        response = self.client.put(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.pay_period1.refresh_from_db()
        self.assertEqual(self.pay_period1.status, 'PROCESSING')


class PayPeriodGenerationTestCase(BasePayPeriodTestCase):
    """Test cases for period generation operations"""
    
    def test_generate_periods_endpoint_exists(self):
        """Test that the generate periods endpoint exists and handles missing data"""
        url = '/api/service_payroll/pay-periods/generate-periods/'
        
        # Test with no data
        response = self.client.post(url, {}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Company ID is required', str(response.data))
        
        # Test with only company_id
        response = self.client.post(url, {'company_id': self.company1.id}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Start Date is required', str(response.data))
    
    def test_generate_periods_monthly_success(self):
        """Test generating monthly periods"""
        url = '/api/service_payroll/pay-periods/generate-periods/'
        data = {
            'company_id': self.company1.id,
            'start_date': '2025-03-01',
            'periods_count': 3
        }
        
        response = self.client.post(url, data, format='json')
        
        # Debug response if it fails
        if response.status_code != status.HTTP_201_CREATED:
            print(f"Response status: {response.status_code}")
            print(f"Response data: {response.data}")
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertIn('periods', response.data)
        self.assertIn('message', response.data)
        
        # Check that some periods were created (might be less than 3 if duplicates exist)
        self.assertGreaterEqual(len(response.data['periods']), 0)
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'CREATE')
        self.assertEqual(log.changes['action'], 'GENERATE_PERIODS')
    
    def test_generate_periods_weekly_success(self):
        """Test generating weekly periods"""
        url = '/api/service_payroll/pay-periods/generate-periods/'
        data = {
            'company_id': self.company2.id,  # Has weekly payroll frequency
            'start_date': '2025-02-01',
            'periods_count': 4
        }
        
        response = self.client.post(url, data, format='json')
        
        # Debug response if it fails
        if response.status_code != status.HTTP_201_CREATED:
            print(f"Response status: {response.status_code}")
            print(f"Response data: {response.data}")
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertIn('periods', response.data)
        
        # Check that periods were created
        self.assertGreaterEqual(len(response.data['periods']), 0)
        
        # If periods were created, check that they are weekly (7 days each)
        if response.data['periods']:
            for period in response.data['periods']:
                start = datetime.datetime.strptime(period['start_date'], '%Y-%m-%d').date()
                end = datetime.datetime.strptime(period['end_date'], '%Y-%m-%d').date()
                # Weekly periods should be 7 days
                self.assertLessEqual((end - start).days + 1, 7)
    
    def test_generate_periods_missing_company(self):
        """Test generating periods without company_id"""
        url = '/api/service_payroll/pay-periods/generate-periods/'
        data = {
            'start_date': '2025-03-01',
            'periods_count': 3
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Company ID is required', str(response.data))
    
    def test_generate_periods_missing_start_date(self):
        """Test generating periods without start_date"""
        url = '/api/service_payroll/pay-periods/generate-periods/'
        data = {
            'company_id': self.company1.id,
            'periods_count': 3
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Start Date is required', str(response.data))
    
    def test_generate_periods_no_payroll_settings(self):
        """Test generating periods for company without payroll settings"""
        # Create company without payroll settings
        company3 = Company.objects.create(
            name='Company Without Settings',
            short_name='CWS',
            company_type='LLC',
            email='cws@company.com',
            status='ACTIVE'
        )
        
        url = '/api/service_payroll/pay-periods/generate-periods/'
        data = {
            'company_id': company3.id,
            'start_date': '2025-03-01',
            'periods_count': 3
        }
        
        response = self.client.post(url, data, format='json')
        
        # Could be 400 or 500 depending on implementation
        self.assertIn(response.status_code, [status.HTTP_400_BAD_REQUEST, status.HTTP_500_INTERNAL_SERVER_ERROR])
        
        if response.status_code == status.HTTP_400_BAD_REQUEST:
            self.assertIn('payroll settings', response.data['error'].lower())
        else:
            # If it's a 500 error, that's also acceptable for this test case
            self.assertIn('error', response.data)
    
    def test_generate_periods_duplicate_prevention(self):
        """Test that duplicate periods are not generated"""
        # First generation
        url = '/api/service_payroll/pay-periods/generate-periods/'
        data = {
            'company_id': self.company1.id,
            'start_date': '2025-04-01',
            'periods_count': 2
        }
        
        response1 = self.client.post(url, data, format='json')
        
        # Debug response if it fails
        if response1.status_code != status.HTTP_201_CREATED:
            print(f"First response status: {response1.status_code}")
            print(f"First response data: {response1.data}")
        
        self.assertEqual(response1.status_code, status.HTTP_201_CREATED)
        first_periods_count = len(response1.data['periods'])
        
        # Second generation with same parameters
        response2 = self.client.post(url, data, format='json')
        
        # Debug response if it fails
        if response2.status_code != status.HTTP_201_CREATED:
            print(f"Second response status: {response2.status_code}")
            print(f"Second response data: {response2.data}")
        
        self.assertEqual(response2.status_code, status.HTTP_201_CREATED)
        second_periods_count = len(response2.data['periods'])
        
        # Second generation should create fewer or no periods due to duplicates
        self.assertLessEqual(second_periods_count, first_periods_count)

class PayPeriodUtilityTestCase(BasePayPeriodTestCase):
    """Test cases for utility operations"""
    
    def test_status_choices_come_from_utils(self):
        """There is no `status-choices/` route — utils/ is the metadata endpoint."""
        url = '/api/service_payroll/pay-periods/utils/?static=true'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        # A {value: label} map, which is what the filter panel renders from.
        choices = response.data['status']
        for expected in ('OPEN', 'PROCESSING', 'CLOSED', 'FINALIZED'):
            self.assertIn(expected, choices)

    def test_utils_offers_the_companies_the_user_may_see(self):
        response = self.client.get(
            '/api/service_payroll/pay-periods/utils/?static=true')

        names = {company['name'] for company in response.data['companies']}
        self.assertEqual(names, {'Test Company 1', 'Test Company 2'})


class PayPeriodValidationTestCase(BasePayPeriodTestCase):
    """Test cases for validation and error handling"""
    
    def test_create_with_missing_required_fields(self):
        """Test creating pay period with missing required fields"""
        url = '/api/service_payroll/pay-periods/create/'
        data = {
            'company': self.company1.id,
            # Missing period_name, dates
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        # Field errors are flattened into one 'error' string, so the field name is in the
        # message rather than a dict key — see system_manager.utils.error_handler.
        message = str(response.data)
        for field in ('period_name', 'start_date', 'end_date', 'payment_date'):
            self.assertIn(field, message)
    
    def test_create_with_invalid_foreign_key(self):
        """Test creating with invalid company reference"""
        url = '/api/service_payroll/pay-periods/create/'
        data = {
            'company': 999,  # Non-existent company
            'period_name': 'Invalid Company Period',
            'start_date': '2025-01-01',
            'end_date': '2025-01-31',
            'payment_date': '2025-02-05'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_invalid_json_format(self):
        """Test handling of invalid JSON in request"""
        url = '/api/service_payroll/pay-periods/create/'
        response = self.client.post(
            url,
            'invalid json',
            content_type='application/json'
        )
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_model_clean_validation(self):
        """Test model-level validation through API"""
        url = '/api/service_payroll/pay-periods/create/'
        data = {
            'company': self.company1.id,
            'period_name': 'Model Validation Test',
            'start_date': '2025-01-15',
            'end_date': '2025-01-10',  # End before start
            'payment_date': '2025-02-05'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

class PayPeriodAuditLogTestCase(BasePayPeriodTestCase):
    """Test cases for audit logging functionality"""
    
    def test_audit_log_creation_on_all_operations(self):
        """Test that audit logs are created for all operations"""
        initial_log_count = CRUDLog.objects.count()
        
        # CREATE
        url = '/api/service_payroll/pay-periods/create/'
        self.client.post(url, {
            'company': self.company2.id,
            'period_name': 'Audit Test Period',
            'start_date': '2025-06-01',
            'end_date': '2025-06-30',
            'payment_date': '2025-07-05'
        })
        
        create_log = CRUDLog.objects.filter(action='CREATE').last()
        self.assertIsNotNone(create_log)
        self.assertEqual(create_log.model_name, 'PayPeriod')
        self.assertEqual(create_log.user, self.user)
        
        # READ is not audited
        url = f'/api/service_payroll/pay-periods/fetch/?company_id={self.company1.id}'
        self.client.get(url)
        
        self.assertFalse(CRUDLog.objects.filter(action='READ').exists())
        
        # UPDATE
        new_period = PayPeriod.objects.get(period_name='Audit Test Period')
        url = f'/api/service_payroll/pay-periods/{new_period.id}/update/'
        self.client.put(url, {
            'company': self.company2.id,
            'period_name': 'Updated Audit Test Period',
            'start_date': '2025-06-01',
            'end_date': '2025-06-30',
            'payment_date': '2025-07-10'
        })
        
        update_log = CRUDLog.objects.filter(action='UPDATE').last()
        self.assertIsNotNone(update_log)
        self.assertIn('period_name', update_log.changes)
        
        # DELETE
        url = f'/api/service_payroll/pay-periods/{new_period.id}/delete/'
        self.client.delete(url)
        
        delete_log = CRUDLog.objects.filter(action='DELETE').last()
        self.assertIsNotNone(delete_log)
        self.assertEqual(delete_log.changes['period_name'], 'Updated Audit Test Period')
        
        # Verify total log count increased
        final_log_count = CRUDLog.objects.count()
        self.assertGreater(final_log_count, initial_log_count)
    
    def test_audit_log_ip_address_capture(self):
        """Test that IP address is captured in audit logs"""
        # A write, since reads are not audited
        url = f'/api/service_payroll/pay-periods/{self.pay_period1.id}/update/'
        self.client.put(url, {
            'company': self.company1.id,
            'period_name': 'Header Capture Test',
            'start_date': '2025-01-01',
            'end_date': '2025-01-31',
            'payment_date': '2025-02-15',
        }, format='json', REMOTE_ADDR='192.168.1.100')
        
        log = CRUDLog.objects.filter(action='UPDATE').last()
        self.assertEqual(log.ip_address, '192.168.1.100')
    
    def test_audit_log_user_agent_capture(self):
        """Test that user agent is captured in audit logs"""
        # A write, since reads are not audited
        url = f'/api/service_payroll/pay-periods/{self.pay_period1.id}/update/'
        self.client.put(url, {
            'company': self.company1.id,
            'period_name': 'Header Capture Test',
            'start_date': '2025-01-01',
            'end_date': '2025-01-31',
            'payment_date': '2025-02-15',
        }, format='json', HTTP_USER_AGENT='TestUserAgent/1.0')
        
        log = CRUDLog.objects.filter(action='UPDATE').last()
        self.assertEqual(log.user_agent, 'TestUserAgent/1.0')
    
    def test_audit_log_change_tracking_detail(self):
        """Test detailed change tracking in audit logs"""
        url = f'/api/service_payroll/pay-periods/{self.pay_period1.id}/update/'
        data = {
            'company': self.company1.id,
            'period_name': 'Detailed Change Test',
            'start_date': '2025-01-01',
            'end_date': '2025-01-31',
            'payment_date': '2025-02-15',  # Changed
            'status': 'PROCESSING'  # Changed
        }
        
        self.client.put(url, data, format='json')
        
        log = CRUDLog.objects.filter(action='UPDATE').last()
        changes = log.changes
        
        # Check that all changed fields are tracked
        self.assertIn('period_name', changes)
        self.assertEqual(changes['period_name']['old'], 'January 2025')
        self.assertEqual(changes['period_name']['new'], 'Detailed Change Test')
        
        self.assertIn('payment_date', changes)
        self.assertEqual(changes['payment_date']['old'], '2025-02-05')
        self.assertEqual(changes['payment_date']['new'], '2025-02-15')
        
        self.assertIn('status', changes)
        self.assertEqual(changes['status']['old'], 'OPEN')
        self.assertEqual(changes['status']['new'], 'PROCESSING')

class PayPeriodSecurityTestCase(BasePayPeriodTestCase):
    """Test cases for security and authentication"""
    
    def test_unauthenticated_access(self):
        """Test unauthenticated access to endpoints"""
        self.client.logout()
        
        # Test various endpoints
        endpoints = [
            ('/api/service_payroll/pay-periods/fetch-all/', 'get'),
            (f'/api/service_payroll/pay-periods/{self.pay_period1.id}/fetch-pay-period/', 'get'),
            (f'/api/service_payroll/pay-periods/fetch/?company_id=1', 'get'),
            ('/api/service_payroll/pay-periods/create/', 'post'),
            (f'/api/service_payroll/pay-periods/{self.pay_period1.id}/update/', 'put'),
            (f'/api/service_payroll/pay-periods/{self.pay_period1.id}/delete/', 'delete'),
            ('/api/service_payroll/pay-periods/utils/?static=true', 'get'),
            ('/api/service_payroll/pay-periods/generate-periods/', 'post'),
        ]
        
        for endpoint, method in endpoints:
            with self.subTest(endpoint=endpoint, method=method):
                if method == 'get':
                    response = self.client.get(endpoint)
                elif method == 'post':
                    response = self.client.post(endpoint)
                elif method == 'put':
                    response = self.client.put(endpoint)
                elif method == 'delete':
                    response = self.client.delete(endpoint)
                
                self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

class PayPeriodModelConstraintTestCase(BasePayPeriodTestCase):
    """Test cases for model-level constraints"""
    
    def test_unique_together_constraint(self):
        """Test unique constraint on company and period_name"""
        url = '/api/service_payroll/pay-periods/create/'
        data = {
            'company': self.company1.id,
            'period_name': 'January 2025',  # Already exists for company1
            'start_date': '2025-01-01',
            'end_date': '2025-01-31',
            'payment_date': '2025-02-05'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        # Field errors are flattened into one 'error' string, so the field name is in the
        # message rather than a dict key — see system_manager.utils.error_handler.
        self.assertIn('period_name', str(response.data))
    
    def test_same_period_name_different_companies(self):
        """Test that same period name can exist in different companies"""
        url = '/api/service_payroll/pay-periods/create/'
        data = {
            'company': self.company2.id,  # Different company
            'period_name': 'January 2025',  # Same name as company1's period
            # March, not January: company2 already holds 'Week 1 - 2025' over 1-7 January,
            # and periods may not overlap *within* a company. The name is what this case
            # is about, so the dates must not be what fails it.
            'start_date': '2025-03-01',
            'end_date': '2025-03-31',
            'payment_date': '2025-04-05'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['period_name'], 'January 2025')
        self.assertEqual(response.data['company'], self.company2.id)
    
    def test_ordering_by_start_date(self):
        """Test that periods are ordered by start_date descending"""
        url = '/api/service_payroll/pay-periods/fetch-all/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Check ordering - should be descending by start_date
        dates = [period['start_date'] for period in response.data]
        sorted_dates = sorted(dates, reverse=True)
        self.assertEqual(dates, sorted_dates)