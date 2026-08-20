from django.test import TestCase
from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase
from rest_framework import status
from decimal import Decimal
from audit.models import CRUDLog
from business_company.models import Company
from service_payroll.models import PayrollSettings

User = get_user_model()

class BasePayrollTestCase(APITestCase):
    """Base test case with common setup for payroll tests"""
    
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
        
        self.company3 = Company.objects.create(
            name='Test Company 3',
            short_name='TC3',
            company_type='CORP',
            email='test3@company.com',
            status='ACTIVE'
        )
        
        # Create test payroll settings
        self.payroll_settings1 = PayrollSettings.objects.create(
            company=self.company1,
            payroll_frequency='MONTHLY',
            currency='USD',
            pay_period_start_day=1,
            pay_period_end_day=31,
            default_payment_date=5,
            overtime_calculation_enabled=True,
            standard_working_hours_per_day=Decimal('8.00'),
            overtime_multiplier=Decimal('1.50'),
            tax_calculation_enabled=True,
            auto_calculate_statutory_deductions=True,
            allow_negative_pay=False,
            round_to_nearest_cent=True
        )
        
        # Clear any existing audit logs from setup
        CRUDLog.objects.all().delete()

class PayrollSettingsViewSetTestCase(BasePayrollTestCase):
    """Test cases for PayrollSettingsViewSet"""
    
    def test_fetch_all_payroll_settings(self):
        """Test fetching all payroll settings"""
        url = '/api/service_payroll/payroll-settings/fetch-all/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['company'], self.company1.id)
        self.assertEqual(response.data[0]['payroll_frequency'], 'MONTHLY')
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'READ')
        self.assertEqual(log.model_name, 'PayrollSettings')
        self.assertEqual(log.record_id, 'all')
        self.assertEqual(log.user, self.user)
    
    def test_fetch_single_payroll_settings(self):
        """Test fetching a single payroll settings by ID"""
        url = f'/api/service_payroll/payroll-settings/{self.payroll_settings1.id}/fetch-payroll-settings/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['id'], self.payroll_settings1.id)
        self.assertEqual(response.data['company'], self.company1.id)
        self.assertEqual(response.data['company_name'], self.company1.name)
        self.assertEqual(response.data['payroll_frequency'], 'MONTHLY')
        self.assertEqual(response.data['currency'], 'USD')
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'READ')
        self.assertEqual(log.record_id, str(self.payroll_settings1.id))
    
    def test_fetch_non_existent_payroll_settings(self):
        """Test fetching non-existent payroll settings"""
        url = '/api/service_payroll/payroll-settings/999/fetch-payroll-settings/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(response.data['error'], 'Payroll settings not found')
    
    def test_fetch_by_company(self):
        """Test fetching payroll settings by company ID"""
        url = f'/api/service_payroll/payroll-settings/fetch-by-company/?company_id={self.company1.id}'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['company'], self.company1.id)
        self.assertEqual(response.data['company_name'], self.company1.name)
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'READ')
        self.assertEqual(log.record_id, f'company_{self.company1.id}')
    
    def test_fetch_by_company_missing_parameter(self):
        """Test fetching by company without company_id parameter"""
        url = '/api/service_payroll/payroll-settings/fetch-by-company/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'company_id parameter is required')
    
    def test_fetch_by_non_existent_company(self):
        """Test fetching by non-existent company"""
        url = '/api/service_payroll/payroll-settings/fetch-by-company/?company_id=999'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(response.data['error'], 'Payroll settings not found for this company')
    
    def test_create_payroll_settings(self):
        """Test creating new payroll settings"""
        url = '/api/service_payroll/payroll-settings/create/'
        data = {
            'company': self.company2.id,
            'payroll_frequency': 'BI_WEEKLY',
            'currency': 'EUR',
            'pay_period_start_day': 1,
            'pay_period_end_day': 15,
            'default_payment_date': 20,
            'overtime_calculation_enabled': True,
            'standard_working_hours_per_day': '7.50',
            'overtime_multiplier': '2.00',
            'tax_calculation_enabled': False,
            'auto_calculate_statutory_deductions': False,
            'allow_negative_pay': True,
            'round_to_nearest_cent': False
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['company'], self.company2.id)
        self.assertEqual(response.data['payroll_frequency'], 'BI_WEEKLY')
        self.assertEqual(response.data['currency'], 'EUR')
        
        # Verify in database
        self.assertTrue(PayrollSettings.objects.filter(company=self.company2).exists())
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'CREATE')
        self.assertEqual(log.model_name, 'PayrollSettings')
        self.assertIsNotNone(log.changes)
    
    def test_create_duplicate_payroll_settings(self):
        """Test creating payroll settings for company that already has settings"""
        url = '/api/service_payroll/payroll-settings/create/'
        data = {
            'company': self.company1.id,  # Already has settings
            'payroll_frequency': 'WEEKLY',
            'currency': 'USD'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('company', response.data)
    
    def test_create_payroll_settings_invalid_data(self):
        """Test creating payroll settings with invalid data"""
        url = '/api/service_payroll/payroll-settings/create/'
        data = {
            'company': self.company2.id,
            'pay_period_start_day': 35,  # Invalid day
            'pay_period_end_day': 0,     # Invalid day
            'standard_working_hours_per_day': -5,  # Invalid hours
            'overtime_multiplier': 0     # Invalid multiplier
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('pay_period_start_day', response.data)
        self.assertIn('pay_period_end_day', response.data)
        self.assertIn('standard_working_hours_per_day', response.data)
        self.assertIn('overtime_multiplier', response.data)
    
    def test_create_payroll_settings_cross_field_validation(self):
        """Test cross-field validation during creation"""
        url = '/api/service_payroll/payroll-settings/create/'
        data = {
            'company': self.company2.id,
            'payroll_frequency': 'MONTHLY',
            'currency': 'USD',
            'pay_period_start_day': 20,
            'pay_period_end_day': 10,  # End day before start day
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('pay_period_end_day', response.data)
    
    def test_update_payroll_settings(self):
        """Test updating payroll settings"""
        url = f'/api/service_payroll/payroll-settings/{self.payroll_settings1.id}/update/'
        data = {
            'company': self.company1.id,
            'payroll_frequency': 'WEEKLY',
            'currency': 'EUR',
            'pay_period_start_day': 1,
            'pay_period_end_day': 7,
            'default_payment_date': 10,
            'overtime_calculation_enabled': False,
            'standard_working_hours_per_day': '6.00',
            'overtime_multiplier': '1.25',
            'tax_calculation_enabled': False,
            'auto_calculate_statutory_deductions': False,
            'allow_negative_pay': True,
            'round_to_nearest_cent': False
        }
        
        response = self.client.patch(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['payroll_frequency'], 'WEEKLY')
        self.assertEqual(response.data['currency'], 'EUR')
        
        # Verify in database
        self.payroll_settings1.refresh_from_db()
        self.assertEqual(self.payroll_settings1.payroll_frequency, 'WEEKLY')
        self.assertEqual(self.payroll_settings1.currency, 'EUR')
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'UPDATE')
        self.assertEqual(log.record_id, str(self.payroll_settings1.id))
        self.assertIsNotNone(log.changes)
        self.assertIn('payroll_frequency', log.changes)
        self.assertEqual(log.changes['payroll_frequency']['old'], 'MONTHLY')
        self.assertEqual(log.changes['payroll_frequency']['new'], 'WEEKLY')
    
    def test_update_non_existent_payroll_settings(self):
        """Test updating non-existent payroll settings"""
        url = '/api/service_payroll/payroll-settings/999/update/'
        data = {
            'payroll_frequency': 'WEEKLY'
        }
        
        response = self.client.patch(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(response.data['error'], 'Payroll settings not found')
    
    def test_update_payroll_settings_invalid_data(self):
        """Test updating with invalid data"""
        url = f'/api/service_payroll/payroll-settings/{self.payroll_settings1.id}/update/'
        data = {
            'company': self.company1.id,
            'payroll_frequency': 'MONTHLY',
            'currency': 'USD',
            'pay_period_start_day': 25,
            'pay_period_end_day': 15,  # End before start
            'standard_working_hours_per_day': 30,  # Too many hours
        }
        
        response = self.client.patch(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_delete_payroll_settings(self):
        """Test deleting payroll settings"""
        settings_id = self.payroll_settings1.id
        url = f'/api/service_payroll/payroll-settings/{settings_id}/delete/'
        
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        
        # Verify deletion
        self.assertFalse(PayrollSettings.objects.filter(id=settings_id).exists())
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'DELETE')
        self.assertEqual(log.record_id, str(settings_id))
        self.assertIsNotNone(log.changes)
    
    def test_delete_non_existent_payroll_settings(self):
        """Test deleting non-existent payroll settings"""
        url = '/api/service_payroll/payroll-settings/999/delete/'
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(response.data['error'], 'Payroll settings not found')
    
    def test_get_frequency_choices(self):
        """Test getting frequency choices"""
        url = '/api/service_payroll/payroll-settings/frequency-choices/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('choices', response.data)
        self.assertIsInstance(response.data['choices'], list)
        self.assertTrue(len(response.data['choices']) > 0)
        
        # Check structure
        for choice in response.data['choices']:
            self.assertIn('value', choice)
            self.assertIn('label', choice)
        
        # Check specific choices
        choice_values = [choice['value'] for choice in response.data['choices']]
        self.assertIn('WEEKLY', choice_values)
        self.assertIn('MONTHLY', choice_values)
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'READ')
        self.assertEqual(log.record_id, 'frequency_choices')
    
    def test_get_currency_choices(self):
        """Test getting currency choices"""
        url = '/api/service_payroll/payroll-settings/currency-choices/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('choices', response.data)
        self.assertIsInstance(response.data['choices'], list)
        self.assertTrue(len(response.data['choices']) > 0)
        
        # Check structure
        for choice in response.data['choices']:
            self.assertIn('value', choice)
            self.assertIn('label', choice)
        
        # Check specific choices
        choice_values = [choice['value'] for choice in response.data['choices']]
        self.assertIn('USD', choice_values)
        self.assertIn('EUR', choice_values)
        self.assertIn('BDT', choice_values)
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'READ')
        self.assertEqual(log.record_id, 'currency_choices')
    
    def test_get_companies_without_settings(self):
        """Test getting companies without payroll settings"""
        url = '/api/service_payroll/payroll-settings/companies-without-settings/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIsInstance(response.data, list)
        self.assertEqual(len(response.data), 2)  # company2 and company3
        
        # Check that company1 (which has settings) is not in the list
        company_ids = [company['id'] for company in response.data]
        self.assertNotIn(self.company1.id, company_ids)
        self.assertIn(self.company2.id, company_ids)
        self.assertIn(self.company3.id, company_ids)
        
        # Check structure
        for company in response.data:
            self.assertIn('id', company)
            self.assertIn('name', company)
            self.assertIn('short_name', company)
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'READ')
        self.assertEqual(log.record_id, 'companies_without_settings')
    
    def test_clone_settings_success(self):
        """Test successfully cloning payroll settings"""
        url = f'/api/service_payroll/payroll-settings/{self.payroll_settings1.id}/clone/'
        data = {
            'target_company_id': self.company2.id
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['company'], self.company2.id)
        self.assertEqual(response.data['payroll_frequency'], self.payroll_settings1.payroll_frequency)
        self.assertEqual(response.data['currency'], self.payroll_settings1.currency)
        
        # Verify in database
        cloned_settings = PayrollSettings.objects.get(company=self.company2)
        self.assertEqual(cloned_settings.payroll_frequency, self.payroll_settings1.payroll_frequency)
        self.assertEqual(cloned_settings.currency, self.payroll_settings1.currency)
        self.assertEqual(cloned_settings.pay_period_start_day, self.payroll_settings1.pay_period_start_day)
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'CREATE')
        self.assertEqual(log.changes['action'], 'CLONE')
        self.assertEqual(log.changes['source_id'], str(self.payroll_settings1.id))
        self.assertEqual(log.changes['source_company'], self.company1.name)
        self.assertEqual(log.changes['target_company'], self.company2.name)
    
    def test_clone_settings_missing_target_company(self):
        """Test cloning without target_company_id"""
        url = f'/api/service_payroll/payroll-settings/{self.payroll_settings1.id}/clone/'
        data = {}
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'target_company_id is required')
    
    def test_clone_settings_target_already_has_settings(self):
        """Test cloning to company that already has settings"""
        # Create settings for company2
        PayrollSettings.objects.create(
            company=self.company2,
            payroll_frequency='WEEKLY',
            currency='EUR'
        )
        
        url = f'/api/service_payroll/payroll-settings/{self.payroll_settings1.id}/clone/'
        data = {
            'target_company_id': self.company2.id
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('already has payroll settings', response.data['error'])
    
    def test_clone_settings_non_existent_source(self):
        """Test cloning from non-existent source settings"""
        url = '/api/service_payroll/payroll-settings/999/clone/'
        data = {
            'target_company_id': self.company2.id
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    def test_clone_settings_non_existent_target_company(self):
        """Test cloning to non-existent target company"""
        url = f'/api/service_payroll/payroll-settings/{self.payroll_settings1.id}/clone/'
        data = {
            'target_company_id': 999
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    def test_unauthenticated_access(self):
        """Test unauthenticated access to endpoints"""
        self.client.logout()
        
        # Test various endpoints
        endpoints = [
            '/api/service_payroll/payroll-settings/fetch-all/',
            f'/api/service_payroll/payroll-settings/{self.payroll_settings1.id}/fetch-payroll-settings/',
            '/api/service_payroll/payroll-settings/fetch-by-company/?company_id=1',
            '/api/service_payroll/payroll-settings/create/',
            f'/api/service_payroll/payroll-settings/{self.payroll_settings1.id}/update/',
            f'/api/service_payroll/payroll-settings/{self.payroll_settings1.id}/delete/',
            '/api/service_payroll/payroll-settings/frequency-choices/',
            '/api/service_payroll/payroll-settings/currency-choices/',
            '/api/service_payroll/payroll-settings/companies-without-settings/',
            f'/api/service_payroll/payroll-settings/{self.payroll_settings1.id}/clone/'
        ]
        
        for endpoint in endpoints:
            with self.subTest(endpoint=endpoint):
                if 'create' in endpoint or 'update' in endpoint or 'clone' in endpoint:
                    response = self.client.post(endpoint)
                elif 'delete' in endpoint:
                    response = self.client.delete(endpoint)
                elif 'update' in endpoint and 'create' not in endpoint:
                    response = self.client.put(endpoint)
                else:
                    response = self.client.get(endpoint)
                
                self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

class PayrollSettingsAuditLogTestCase(BasePayrollTestCase):
    """Test cases for audit logging functionality"""
    
    def test_audit_log_creation_on_all_operations(self):
        """Test that audit logs are created for all operations"""
        initial_log_count = CRUDLog.objects.count()
        
        # CREATE
        url = '/api/service_payroll/payroll-settings/create/'
        self.client.post(url, {
            'company': self.company2.id,
            'payroll_frequency': 'WEEKLY',
            'currency': 'USD'
        })
        
        create_log = CRUDLog.objects.filter(action='CREATE').last()
        self.assertIsNotNone(create_log)
        self.assertEqual(create_log.model_name, 'PayrollSettings')
        self.assertEqual(create_log.user, self.user)
        
        # READ
        url = '/api/service_payroll/payroll-settings/fetch-all/'
        self.client.get(url)
        
        read_log = CRUDLog.objects.filter(action='READ').last()
        self.assertIsNotNone(read_log)
        self.assertEqual(read_log.record_id, 'all')
        
        # UPDATE
        new_settings = PayrollSettings.objects.get(company=self.company2)
        url = f'/api/service_payroll/payroll-settings/{new_settings.id}/update/'
        self.client.patch(url, {
            'company': self.company2.id,
            'payroll_frequency': 'MONTHLY',
            'currency': 'EUR'
        })
        
        update_log = CRUDLog.objects.filter(action='UPDATE').last()
        self.assertIsNotNone(update_log)
        self.assertIn('payroll_frequency', update_log.changes)
        
        # DELETE
        url = f'/api/service_payroll/payroll-settings/{new_settings.id}/delete/'
        self.client.delete(url)
        
        delete_log = CRUDLog.objects.filter(action='DELETE').last()
        self.assertIsNotNone(delete_log)
        self.assertEqual(delete_log.changes['payroll_frequency'], 'MONTHLY')
        
        # Verify total log count increased
        final_log_count = CRUDLog.objects.count()
        self.assertGreater(final_log_count, initial_log_count)
    
    def test_audit_log_ip_address_capture(self):
        """Test that IP address is captured in audit logs"""
        url = '/api/service_payroll/payroll-settings/fetch-all/'
        self.client.get(url, REMOTE_ADDR='192.168.1.100')
        
        log = CRUDLog.objects.last()
        self.assertEqual(log.ip_address, '192.168.1.100')
    
    def test_audit_log_user_agent_capture(self):
        """Test that user agent is captured in audit logs"""
        url = '/api/service_payroll/payroll-settings/fetch-all/'
        self.client.get(url, HTTP_USER_AGENT='TestUserAgent/1.0')
        
        log = CRUDLog.objects.last()
        self.assertEqual(log.user_agent, 'TestUserAgent/1.0')
    
    def test_audit_log_change_tracking_detail(self):
        """Test detailed change tracking in audit logs"""
        url = f'/api/service_payroll/payroll-settings/{self.payroll_settings1.id}/update/'
        data = {
            'company': self.company1.id,
            'payroll_frequency': 'BI_WEEKLY',
            'currency': 'EUR',
            'pay_period_start_day': 5,
            'pay_period_end_day': 20,
            'overtime_calculation_enabled': False,
            'standard_working_hours_per_day': '7.50'
        }
        
        self.client.patch(url, data, format='json')
        
        log = CRUDLog.objects.filter(action='UPDATE').last()
        changes = log.changes
        
        # Check that all changed fields are tracked
        self.assertIn('payroll_frequency', changes)
        self.assertEqual(changes['payroll_frequency']['old'], 'MONTHLY')
        self.assertEqual(changes['payroll_frequency']['new'], 'BI_WEEKLY')
        
        self.assertIn('currency', changes)
        self.assertEqual(changes['currency']['old'], 'USD')
        self.assertEqual(changes['currency']['new'], 'EUR')
        
        self.assertIn('overtime_calculation_enabled', changes)
        self.assertEqual(changes['overtime_calculation_enabled']['old'], True)
        self.assertEqual(changes['overtime_calculation_enabled']['new'], False)

class PayrollSettingsErrorHandlingTestCase(BasePayrollTestCase):
    """Test cases for error handling"""
    
    def test_invalid_json_format(self):
        """Test handling of invalid JSON in request"""
        url = '/api/service_payroll/payroll-settings/create/'
        response = self.client.post(
            url,
            'invalid json',
            content_type='application/json'
        )
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_missing_required_fields(self):
        """Test handling of missing required fields"""
        url = '/api/service_payroll/payroll-settings/create/'
        data = {
            'currency': 'USD'  # Missing required 'company' field
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('company', response.data)
    
    def test_invalid_foreign_key(self):
        """Test handling of invalid foreign key references"""
        url = '/api/service_payroll/payroll-settings/create/'
        data = {
            'company': 999,  # Non-existent company
            'payroll_frequency': 'MONTHLY',
            'currency': 'USD'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_boundary_value_validation(self):
        """Test boundary value validation"""
        url = '/api/service_payroll/payroll-settings/create/'
        
        # Test boundary values
        test_cases = [
            {'pay_period_start_day': 0, 'expected_field': 'pay_period_start_day'},
            {'pay_period_start_day': 32, 'expected_field': 'pay_period_start_day'},
            {'pay_period_end_day': 0, 'expected_field': 'pay_period_end_day'},
            {'pay_period_end_day': 32, 'expected_field': 'pay_period_end_day'},
            {'default_payment_date': 0, 'expected_field': 'default_payment_date'},
            {'default_payment_date': 32, 'expected_field': 'default_payment_date'},
            {'standard_working_hours_per_day': 0, 'expected_field': 'standard_working_hours_per_day'},
            {'standard_working_hours_per_day': 25, 'expected_field': 'standard_working_hours_per_day'},
            {'overtime_multiplier': 0, 'expected_field': 'overtime_multiplier'},
            {'overtime_multiplier': -1, 'expected_field': 'overtime_multiplier'},
        ]
        
        for test_case in test_cases:
            with self.subTest(test_case=test_case):
                data = {
                    'company': self.company2.id,
                    'payroll_frequency': 'MONTHLY',
                    'currency': 'USD',
                    **{k: v for k, v in test_case.items() if k != 'expected_field'}
                }
                
                response = self.client.post(url, data, format='json')
                
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
                self.assertIn(test_case['expected_field'], response.data)

class PayrollSettingsModelValidationTestCase(BasePayrollTestCase):
    """Test cases for model-level validation"""
    
    def test_one_to_one_constraint(self):
        """Test that only one PayrollSettings can exist per company"""
        # Try to create another settings for company1 which already has settings
        with self.assertRaises(Exception):
            PayrollSettings.objects.create(
                company=self.company1,
                payroll_frequency='WEEKLY',
                currency='EUR'
            )
    
    def test_decimal_field_precision(self):
        """Test decimal field precision handling"""
        settings = PayrollSettings.objects.create(
            company=self.company2,
            standard_working_hours_per_day=Decimal('8.12'),  # Exact precision
            overtime_multiplier=Decimal('1.55')
        )
        
        # Check that precision is stored correctly
        self.assertEqual(settings.standard_working_hours_per_day, Decimal('8.12'))
        self.assertEqual(settings.overtime_multiplier, Decimal('1.55'))
        
        # Test with higher precision input via serializer (which should validate)
        from service_payroll.serializers import PayrollSettingsSerializer
        data = {
            'company': self.company3.id,
            'standard_working_hours_per_day': '8.999',  # Will be rounded down by validation
            'overtime_multiplier': '2.555'  # Will be rounded down by validation
        }
        
        serializer = PayrollSettingsSerializer(data=data)
        if serializer.is_valid():
            settings2 = serializer.save()
            # Django DecimalField should handle the precision
            self.assertEqual(len(str(settings2.standard_working_hours_per_day).split('.')[-1]), 2)
            self.assertEqual(len(str(settings2.overtime_multiplier).split('.')[-1]), 2)    
    
    def test_default_values(self):
        """Test that default values are set correctly"""
        settings = PayrollSettings.objects.create(
            company=self.company2
        )
        
        self.assertEqual(settings.payroll_frequency, 'MONTHLY')
        self.assertEqual(settings.currency, 'USD')
        self.assertEqual(settings.pay_period_start_day, 1)
        self.assertEqual(settings.pay_period_end_day, 31)
        self.assertEqual(settings.default_payment_date, 1)
        self.assertTrue(settings.overtime_calculation_enabled)
        self.assertEqual(settings.standard_working_hours_per_day, Decimal('8.00'))
        self.assertEqual(settings.overtime_multiplier, Decimal('1.50'))
        self.assertTrue(settings.tax_calculation_enabled)
        self.assertTrue(settings.auto_calculate_statutory_deductions)
        self.assertFalse(settings.allow_negative_pay)
        self.assertTrue(settings.round_to_nearest_cent)