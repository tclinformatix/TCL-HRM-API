from django.test import TestCase
from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase
from rest_framework import status
from decimal import Decimal
from audit.models import CRUDLog
from business_company.models import Company
from service_payroll.models import AllowanceType

User = get_user_model()

class BasePayrollAPITestCase(APITestCase):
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
        
        # Create test company
        self.company = Company.objects.create(
            name='Test Company',
            short_name='TC',
            company_type='LLC',
            email='test@company.com',
            status='ACTIVE'
        )
        
        # Create test allowance type
        self.allowance_type = AllowanceType.objects.create(
            company=self.company,
            allowance_name='Housing Allowance',
            allowance_code='HOU',
            calculation_type='FIXED',
            default_amount=Decimal('5000.00'),
            is_taxable=True,
            is_mandatory=False,
            is_active=True,
            description='Monthly housing allowance'
        )
        
        # Clear any existing audit logs from setup
        CRUDLog.objects.all().delete()

class AllowanceTypeViewSetTestCase(BasePayrollAPITestCase):
    """Test cases for AllowanceTypeViewSet"""
    
    def test_fetch_all_allowance_types(self):
        """Test fetching all allowance types"""
        url = '/api/service_payroll/allowance-types/fetch-all/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['allowance_name'], 'Housing Allowance')
        self.assertEqual(response.data[0]['allowance_code'], 'HOU')
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'READ')
        self.assertEqual(log.model_name, 'AllowanceType')
        self.assertEqual(log.record_id, 'all')
        self.assertEqual(log.user, self.user)
    
    def test_fetch_single_allowance_type(self):
        """Test fetching a single allowance type"""
        url = f'/api/service_payroll/allowance-types/{self.allowance_type.id}/fetch-allowance-type/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['allowance_name'], 'Housing Allowance')
        self.assertEqual(response.data['company'], self.company.id)
        self.assertEqual(response.data['calculation_type_display'], 'Fixed Amount')
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'READ')
        self.assertEqual(log.record_id, str(self.allowance_type.id))
    
    def test_fetch_non_existent_allowance_type(self):
        """Test fetching non-existent allowance type"""
        url = '/api/service_payroll/allowance-types/999/fetch-allowance-type/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertIn('error', response.data)
    
    def test_fetch_allowance_types_by_company(self):
        """Test fetching allowance types by company"""
        # Create another company with allowance type
        company2 = Company.objects.create(
            name='Company 2',
            short_name='C2',
            company_type='LLC',
            email='company2@test.com',
            status='ACTIVE'
        )
        AllowanceType.objects.create(
            company=company2,
            allowance_name='Transport Allowance',
            allowance_code='TRA',
            calculation_type='FIXED',
            default_amount=Decimal('2000.00')
        )
        
        url = f'/api/service_payroll/allowance-types/fetch-by-company/?company_id={self.company.id}'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['company'], self.company.id)
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.record_id, f'company_{self.company.id}')
    
    def test_fetch_by_company_missing_param(self):
        """Test fetching by company without company_id parameter"""
        url = '/api/service_payroll/allowance-types/fetch-by-company/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'company_id parameter is required')
    
    def test_fetch_active_allowance_types(self):
        """Test fetching only active allowance types"""
        # Create inactive allowance type
        AllowanceType.objects.create(
            company=self.company,
            allowance_name='Inactive Allowance',
            allowance_code='INA',
            calculation_type='FIXED',
            default_amount=Decimal('1000.00'),
            is_active=False
        )
        
        url = '/api/service_payroll/allowance-types/fetch-active/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertTrue(response.data[0]['is_active'])
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.record_id, 'active_only')
    
    def test_create_allowance_type(self):
        """Test creating a new allowance type"""
        url = '/api/service_payroll/allowance-types/create/'
        data = {
            'company': self.company.id,
            'allowance_name': 'Transport Allowance',
            'allowance_code': 'TRA',
            'calculation_type': 'FIXED',
            'default_amount': '2000.00',
            'is_taxable': True,
            'is_mandatory': False,
            'is_active': True,
            'description': 'Monthly transport allowance'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['allowance_name'], 'Transport Allowance')
        self.assertEqual(response.data['allowance_code'], 'TRA')
        
        # Verify in database
        self.assertTrue(AllowanceType.objects.filter(allowance_code='TRA').exists())
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'CREATE')
        self.assertEqual(log.model_name, 'AllowanceType')
        self.assertIsNotNone(log.changes)
    
    def test_create_allowance_type_duplicate_code(self):
        """Test creating allowance type with duplicate code"""
        url = '/api/service_payroll/allowance-types/create/'
        data = {
            'company': self.company.id,
            'allowance_name': 'Another Housing Allowance',
            'allowance_code': 'HOU',  # Same as existing
            'calculation_type': 'FIXED',
            'default_amount': '3000.00'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('allowance_code', response.data)
    
    def test_create_allowance_type_invalid_percentage(self):
        """Test creating allowance type with invalid percentage"""
        url = '/api/service_payroll/allowance-types/create/'
        data = {
            'company': self.company.id,
            'allowance_name': 'Invalid Percentage',
            'allowance_code': 'INV',
            'calculation_type': 'PERCENTAGE',
            'default_amount': '150.00'  # > 100%
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('default_amount', response.data)
    
    def test_create_allowance_type_negative_amount(self):
        """Test creating allowance type with negative amount"""
        url = '/api/service_payroll/allowance-types/create/'
        data = {
            'company': self.company.id,
            'allowance_name': 'Negative Allowance',
            'allowance_code': 'NEG',
            'calculation_type': 'FIXED',
            'default_amount': '-100.00'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('default_amount', response.data)
    
    def test_create_allowance_type_missing_required_fields(self):
        """Test creating allowance type with missing required fields"""
        url = '/api/service_payroll/allowance-types/create/'
        data = {
            'company': self.company.id,
            # Missing allowance_name and allowance_code
            'calculation_type': 'FIXED',
            'default_amount': '1000.00'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('allowance_name', response.data)
        self.assertIn('allowance_code', response.data)
    
    def test_update_allowance_type(self):
        """Test updating an allowance type"""
        url = f'/api/service_payroll/allowance-types/{self.allowance_type.id}/update/'
        data = {
            'company': self.company.id,
            'allowance_name': 'Updated Housing Allowance',
            'allowance_code': 'HOU',
            'calculation_type': 'PERCENTAGE',
            'default_amount': '10.00',
            'is_taxable': False,
            'is_mandatory': True,
            'is_active': True,
            'description': 'Updated housing allowance description'
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['allowance_name'], 'Updated Housing Allowance')
        self.assertEqual(response.data['calculation_type'], 'PERCENTAGE')
        self.assertFalse(response.data['is_taxable'])
        
        # Verify in database
        self.allowance_type.refresh_from_db()
        self.assertEqual(self.allowance_type.allowance_name, 'Updated Housing Allowance')
        self.assertEqual(self.allowance_type.calculation_type, 'PERCENTAGE')
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'UPDATE')
        self.assertIn('allowance_name', log.changes)
        self.assertEqual(log.changes['allowance_name']['old'], 'Housing Allowance')
        self.assertEqual(log.changes['allowance_name']['new'], 'Updated Housing Allowance')
    
    def test_update_non_existent_allowance_type(self):
        """Test updating non-existent allowance type"""
        url = '/api/service_payroll/allowance-types/999/update/'
        data = {
            'company': self.company.id,
            'allowance_name': 'Updated',
            'allowance_code': 'UPD'
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
    
    def test_partial_update_allowance_type(self):
        """Test partially updating an allowance type"""
        url = f'/api/service_payroll/allowance-types/{self.allowance_type.id}/partial-update/'
        data = {
            'allowance_name': 'Partially Updated Housing Allowance',
            'default_amount': '6000.00'
        }
        
        response = self.client.patch(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['allowance_name'], 'Partially Updated Housing Allowance')
        self.assertEqual(response.data['default_amount'], '6000.00')
        self.assertEqual(response.data['allowance_code'], 'HOU')  # Should remain unchanged
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'UPDATE')
        self.assertIn('allowance_name', log.changes)
        self.assertIn('default_amount', log.changes)
    
    def test_delete_allowance_type(self):
        """Test deleting an allowance type"""
        allowance_type_id = self.allowance_type.id
        url = f'/api/service_payroll/allowance-types/{allowance_type_id}/delete/'
        
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        
        # Verify deletion
        self.assertFalse(AllowanceType.objects.filter(id=allowance_type_id).exists())
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'DELETE')
        self.assertEqual(log.record_id, str(allowance_type_id))
        self.assertEqual(log.changes['allowance_name'], 'Housing Allowance')
    
    def test_delete_non_existent_allowance_type(self):
        """Test deleting non-existent allowance type"""
        url = '/api/service_payroll/allowance-types/999/delete/'
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
    
    def test_toggle_active_status(self):
        """Test toggling active status of allowance type"""
        url = f'/api/service_payroll/allowance-types/{self.allowance_type.id}/toggle-status/'
        
        # Toggle to inactive
        response = self.client.patch(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(response.data['is_active'])
        self.assertIn('deactivated', response.data['message'])
        
        # Verify in database
        self.allowance_type.refresh_from_db()
        self.assertFalse(self.allowance_type.is_active)
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'UPDATE')
        self.assertIn('is_active', log.changes)
        
        # Toggle back to active
        response = self.client.patch(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['is_active'])
        self.assertIn('activated', response.data['message'])
    
    def test_bulk_create_allowance_types(self):
        """Test bulk creating allowance types"""
        url = '/api/service_payroll/allowance-types/bulk-create/'
        data = [
            {
                'company': self.company.id,
                'allowance_name': 'Transport Allowance',
                'allowance_code': 'TRA',
                'calculation_type': 'FIXED',
                'default_amount': '2000.00'
            },
            {
                'company': self.company.id,
                'allowance_name': 'Medical Allowance',
                'allowance_code': 'MED',
                'calculation_type': 'PERCENTAGE',
                'default_amount': '5.00'
            }
        ]
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(len(response.data['created']), 2)
        self.assertIn('Successfully created 2 allowance types', response.data['message'])
        
        # Verify in database
        self.assertTrue(AllowanceType.objects.filter(allowance_code='TRA').exists())
        self.assertTrue(AllowanceType.objects.filter(allowance_code='MED').exists())
        
        # Check audit logs (should be 2 from bulk create since we clear logs after setup)
        logs = CRUDLog.objects.filter(action='CREATE').order_by('timestamp')
        self.assertEqual(logs.count(), 2)  # 2 from bulk create
    
    def test_bulk_create_with_errors(self):
        """Test bulk create with some invalid data"""
        url = '/api/service_payroll/allowance-types/bulk-create/'
        data = [
            {
                'company': self.company.id,
                'allowance_name': 'Valid Allowance',
                'allowance_code': 'VAL',
                'calculation_type': 'FIXED',
                'default_amount': '1000.00'
            },
            {
                'company': self.company.id,
                'allowance_name': 'Invalid Allowance',
                'allowance_code': 'HOU',  # Duplicate code
                'calculation_type': 'FIXED',
                'default_amount': '2000.00'
            }
        ]
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Some allowance types could not be created', response.data['error'])
        self.assertEqual(len(response.data['created']), 1)
        self.assertEqual(len(response.data['errors']), 1)
    
    def test_bulk_create_invalid_format(self):
        """Test bulk create with invalid data format"""
        url = '/api/service_payroll/allowance-types/bulk-create/'
        data = {'not': 'a list'}
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'Expected a list of allowance type data')
    
    def test_bulk_update_status(self):
        """Test bulk updating status of allowance types"""
        # Create additional allowance types
        allowance2 = AllowanceType.objects.create(
            company=self.company,
            allowance_name='Transport Allowance',
            allowance_code='TRA',
            calculation_type='FIXED',
            default_amount=Decimal('2000.00'),
            is_active=True
        )
        
        url = '/api/service_payroll/allowance-types/bulk-update-status/'
        data = {
            'allowance_type_ids': [self.allowance_type.id, allowance2.id],
            'is_active': False
        }
        
        response = self.client.patch(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['updated_count'], 2)
        self.assertFalse(response.data['is_active'])
        
        # Verify in database
        self.allowance_type.refresh_from_db()
        allowance2.refresh_from_db()
        self.assertFalse(self.allowance_type.is_active)
        self.assertFalse(allowance2.is_active)
        
        # Check audit logs
        update_logs = CRUDLog.objects.filter(action='UPDATE')
        self.assertEqual(update_logs.count(), 2)
    
    def test_bulk_update_status_missing_ids(self):
        """Test bulk update status with missing allowance_type_ids"""
        url = '/api/service_payroll/allowance-types/bulk-update-status/'
        data = {'is_active': False}
        
        response = self.client.patch(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'allowance_type_ids is required')
    
    def test_bulk_update_status_nonexistent_ids(self):
        """Test bulk update status with non-existent IDs"""
        url = '/api/service_payroll/allowance-types/bulk-update-status/'
        data = {
            'allowance_type_ids': [999, 1000],
            'is_active': False
        }
        
        response = self.client.patch(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['updated_count'], 0)
    
    def test_unauthenticated_access(self):
        """Test unauthenticated access to endpoints"""
        self.client.logout()
        
        # Test various endpoints
        endpoints = [
            '/api/service_payroll/allowance-types/fetch-all/',
            f'/api/service_payroll/allowance-types/{self.allowance_type.id}/fetch-allowance-type/',
            '/api/service_payroll/allowance-types/create/',
        ]
        
        for endpoint in endpoints:
            response = self.client.get(endpoint)
            self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

class AllowanceTypeAuditLogTestCase(BasePayrollAPITestCase):
    """Test cases for audit logging functionality"""
    
    def test_audit_log_creation_on_create(self):
        """Test that audit logs are created for create operations"""
        url = '/api/service_payroll/allowance-types/create/'
        data = {
            'company': self.company.id,
            'allowance_name': 'Test Allowance',
            'allowance_code': 'TEST',
            'calculation_type': 'FIXED',
            'default_amount': '1000.00'
        }
        
        self.client.post(url, data, format='json')
        
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'CREATE')
        self.assertEqual(log.model_name, 'AllowanceType')
        self.assertEqual(log.user, self.user)
        self.assertIsNotNone(log.changes)
        self.assertIsNotNone(log.ip_address)
    
    def test_audit_log_ip_address_capture(self):
        """Test that IP address is captured in audit logs"""
        url = '/api/service_payroll/allowance-types/fetch-all/'
        self.client.get(url, HTTP_X_FORWARDED_FOR='192.168.1.1')
        
        log = CRUDLog.objects.last()
        self.assertEqual(log.ip_address, '192.168.1.1')
    
    def test_audit_log_user_agent_capture(self):
        """Test that user agent is captured in audit logs"""
        url = '/api/service_payroll/allowance-types/fetch-all/'
        self.client.get(url, HTTP_USER_AGENT='TestBrowser/1.0')
        
        log = CRUDLog.objects.last()
        self.assertEqual(log.user_agent, 'TestBrowser/1.0')
    
    def test_audit_log_change_tracking(self):
        """Test detailed change tracking in audit logs"""
        url = f'/api/service_payroll/allowance-types/{self.allowance_type.id}/update/'
        data = {
            'company': self.company.id,
            'allowance_name': 'Updated Name',
            'allowance_code': 'HOU',
            'calculation_type': 'PERCENTAGE',
            'default_amount': '15.00',
            'is_taxable': False,
            'is_mandatory': True,
            'is_active': True
        }
        
        self.client.put(url, data, format='json')
        
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'UPDATE')
        
        # Check specific field changes
        changes = log.changes
        self.assertEqual(changes['allowance_name']['old'], 'Housing Allowance')
        self.assertEqual(changes['allowance_name']['new'], 'Updated Name')
        self.assertEqual(changes['calculation_type']['old'], 'FIXED')
        self.assertEqual(changes['calculation_type']['new'], 'PERCENTAGE')
        self.assertEqual(changes['is_taxable']['old'], True)
        self.assertEqual(changes['is_taxable']['new'], False)

class AllowanceTypeValidationTestCase(BasePayrollAPITestCase):
    """Test cases for validation logic"""
    
    def test_unique_allowance_code_per_company(self):
        """Test that allowance codes are unique per company"""
        # Create another company
        company2 = Company.objects.create(
            name='Company 2',
            short_name='C2',
            company_type='LLC',
            email='company2@test.com',
            status='ACTIVE'
        )
        
        # Should be able to create same code in different company
        url = '/api/service_payroll/allowance-types/create/'
        data = {
            'company': company2.id,
            'allowance_name': 'Housing Allowance',
            'allowance_code': 'HOU',  # Same code as existing
            'calculation_type': 'FIXED',
            'default_amount': '3000.00'
        }
        
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        
        # But should fail for same company
        data['company'] = self.company.id
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_percentage_validation(self):
        """Test validation for percentage calculation types"""
        url = '/api/service_payroll/allowance-types/create/'
        
        # Valid percentage
        data = {
            'company': self.company.id,
            'allowance_name': 'Valid Percentage',
            'allowance_code': 'VP',
            'calculation_type': 'PERCENTAGE',
            'default_amount': '50.00'
        }
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        
        # Invalid percentage (over 100)
        data.update({
            'allowance_name': 'Invalid Percentage',
            'allowance_code': 'IP',
            'default_amount': '150.00'
        })
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_negative_amount_validation(self):
        """Test validation prevents negative amounts"""
        url = '/api/service_payroll/allowance-types/create/'
        data = {
            'company': self.company.id,
            'allowance_name': 'Negative Test',
            'allowance_code': 'NEG',
            'calculation_type': 'FIXED',
            'default_amount': '-500.00'
        }
        
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('default_amount', response.data)

class AllowanceTypeErrorHandlingTestCase(BasePayrollAPITestCase):
    """Test cases for error handling"""
    
    def test_invalid_data_format(self):
        """Test handling of invalid data format in request"""
        url = '/api/service_payroll/allowance-types/create/'
        
        # Test with None data
        response = self.client.post(url, data=None, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        
        # Test with empty data
        response = self.client.post(url, data={}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_missing_required_fields(self):
        """Test handling of missing required fields"""
        url = '/api/service_payroll/allowance-types/create/'
        data = {
            'company': self.company.id,
            'calculation_type': 'FIXED'
            # Missing allowance_name and allowance_code
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('allowance_name', response.data)
        self.assertIn('allowance_code', response.data)
    
    def test_invalid_foreign_key(self):
        """Test handling of invalid foreign key references"""
        url = '/api/service_payroll/allowance-types/create/'
        data = {
            'company': 999,  # Non-existent company
            'allowance_name': 'Test Allowance',
            'allowance_code': 'TEST',
            'calculation_type': 'FIXED',
            'default_amount': '1000.00'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_method_not_allowed(self):
        """Test handling of unsupported HTTP methods"""
        url = '/api/service_payroll/allowance-types/fetch-all/'
        response = self.client.post(url)  # POST not allowed on this endpoint
        
        self.assertEqual(response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)