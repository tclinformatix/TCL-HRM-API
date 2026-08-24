from django.test import TestCase
from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase
from rest_framework import status
from decimal import Decimal
from audit.models import CRUDLog
from business_company.models import Company
from service_payroll.models import DeductionType

User = get_user_model()

class BaseDeductionTypeAPITestCase(APITestCase):
    """Base test case with common setup for deduction type tests"""
    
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
        
        # Create test deduction type
        self.deduction_type = DeductionType.objects.create(
            company=self.company,
            deduction_name='Income Tax',
            deduction_code='IT',
            category='TAX',
            calculation_type='PERCENTAGE',
            default_amount=Decimal('10.00'),
            max_deduction_amount=Decimal('50000.00'),
            is_mandatory=True,
            is_active=True,
            description='Monthly income tax deduction'
        )
        
        # Clear any existing audit logs from setup
        CRUDLog.objects.all().delete()

class DeductionTypeViewSetTestCase(BaseDeductionTypeAPITestCase):
    """Test cases for DeductionTypeViewSet"""
    
    def test_fetch_all_deduction_types(self):
        """Test fetching all deduction types"""
        url = '/api/service_payroll/deduction-types/fetch-all/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['deduction_name'], 'Income Tax')
        self.assertEqual(response.data[0]['deduction_code'], 'IT')
        self.assertEqual(response.data[0]['category'], 'TAX')
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'READ')
        self.assertEqual(log.model_name, 'DeductionType')
        self.assertEqual(log.record_id, 'all')
        self.assertEqual(log.user, self.user)
    
    def test_fetch_single_deduction_type(self):
        """Test fetching a single deduction type"""
        url = f'/api/service_payroll/deduction-types/{self.deduction_type.id}/fetch-deduction-type/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['deduction_name'], 'Income Tax')
        self.assertEqual(response.data['company'], self.company.id)
        self.assertEqual(response.data['calculation_type_display'], 'Percentage of Gross Salary')
        self.assertEqual(response.data['category_display'], 'Tax')
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'READ')
        self.assertEqual(log.record_id, str(self.deduction_type.id))
    
    def test_fetch_non_existent_deduction_type(self):
        """Test fetching non-existent deduction type"""
        url = '/api/service_payroll/deduction-types/999/fetch-deduction-type/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertIn('error', response.data)
    
    def test_fetch_deduction_types_by_company(self):
        """Test fetching deduction types by company"""
        # Create another company with deduction type
        company2 = Company.objects.create(
            name='Company 2',
            short_name='C2',
            company_type='LLC',
            email='company2@test.com',
            status='ACTIVE'
        )
        DeductionType.objects.create(
            company=company2,
            deduction_name='Provident Fund',
            deduction_code='PF',
            category='STATUTORY',
            calculation_type='PERCENTAGE',
            default_amount=Decimal('12.00')
        )
        
        url = f'/api/service_payroll/deduction-types/fetch-by-company/?company_id={self.company.id}'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['company'], self.company.id)
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.record_id, f'company_{self.company.id}')
    
    def test_fetch_by_company_missing_param(self):
        """Test fetching by company without company_id parameter"""
        url = '/api/service_payroll/deduction-types/fetch-by-company/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'company_id parameter is required')
    
    def test_fetch_active_deduction_types(self):
        """Test fetching only active deduction types"""
        # Create inactive deduction type
        DeductionType.objects.create(
            company=self.company,
            deduction_name='Inactive Deduction',
            deduction_code='IND',
            category='OTHER',
            calculation_type='FIXED',
            default_amount=Decimal('1000.00'),
            is_active=False
        )
        
        url = '/api/service_payroll/deduction-types/fetch-active/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertTrue(response.data[0]['is_active'])
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.record_id, 'active_only')
    
    def test_fetch_by_category(self):
        """Test fetching deduction types by category"""
        # Create another deduction type with different category
        DeductionType.objects.create(
            company=self.company,
            deduction_name='Health Insurance',
            deduction_code='HI',
            category='INSURANCE',
            calculation_type='FIXED',
            default_amount=Decimal('500.00')
        )
        
        url = '/api/service_payroll/deduction-types/fetch-by-category/?category=TAX'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['category'], 'TAX')
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.record_id, 'category_TAX')
    
    def test_fetch_mandatory_deduction_types(self):
        """Test fetching only mandatory deduction types"""
        # Create non-mandatory deduction type
        DeductionType.objects.create(
            company=self.company,
            deduction_name='Voluntary Pension',
            deduction_code='VP',
            category='VOLUNTARY',
            calculation_type='FIXED',
            default_amount=Decimal('1000.00'),
            is_mandatory=False
        )
        
        url = '/api/service_payroll/deduction-types/fetch-mandatory/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertTrue(response.data[0]['is_mandatory'])
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.record_id, 'mandatory_only')
    
    def test_create_deduction_type(self):
        """Test creating a new deduction type"""
        url = '/api/service_payroll/deduction-types/create/'
        data = {
            'company': self.company.id,
            'deduction_name': 'Provident Fund',
            'deduction_code': 'PF',
            'category': 'STATUTORY',
            'calculation_type': 'PERCENTAGE',
            'default_amount': '12.00',
            'max_deduction_amount': '25000.00',
            'is_mandatory': True,
            'is_active': True,
            'description': 'Employee provident fund deduction'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['deduction_name'], 'Provident Fund')
        self.assertEqual(response.data['deduction_code'], 'PF')
        self.assertEqual(response.data['category'], 'STATUTORY')
        
        # Verify in database
        self.assertTrue(DeductionType.objects.filter(deduction_code='PF').exists())
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'CREATE')
        self.assertEqual(log.model_name, 'DeductionType')
        self.assertIsNotNone(log.changes)
    
    def test_create_deduction_type_duplicate_code(self):
        """Test creating deduction type with duplicate code"""
        url = '/api/service_payroll/deduction-types/create/'
        data = {
            'company': self.company.id,
            'deduction_name': 'Another Income Tax',
            'deduction_code': 'IT',  # Same as existing
            'category': 'TAX',
            'calculation_type': 'FIXED',
            'default_amount': '3000.00'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('deduction_code', response.data)
    
    def test_create_deduction_type_invalid_percentage(self):
        """Test creating deduction type with invalid percentage"""
        url = '/api/service_payroll/deduction-types/create/'
        data = {
            'company': self.company.id,
            'deduction_name': 'Invalid Percentage',
            'deduction_code': 'INV',
            'category': 'TAX',
            'calculation_type': 'PERCENTAGE',
            'default_amount': '150.00'  # > 100%
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('default_amount', response.data)
    
    def test_create_deduction_type_negative_amount(self):
        """Test creating deduction type with negative amount"""
        url = '/api/service_payroll/deduction-types/create/'
        data = {
            'company': self.company.id,
            'deduction_name': 'Negative Deduction',
            'deduction_code': 'NEG',
            'category': 'OTHER',
            'calculation_type': 'FIXED',
            'default_amount': '-100.00'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('default_amount', response.data)
    
    def test_create_deduction_type_invalid_max_amount(self):
        """Test creating deduction type with max amount less than default"""
        url = '/api/service_payroll/deduction-types/create/'
        data = {
            'company': self.company.id,
            'deduction_name': 'Invalid Max Amount',
            'deduction_code': 'IMA',
            'category': 'OTHER',
            'calculation_type': 'FIXED',
            'default_amount': '5000.00',
            'max_deduction_amount': '3000.00'  # Less than default
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('max_deduction_amount', response.data)
    
    def test_create_deduction_type_missing_required_fields(self):
        """Test creating deduction type with missing required fields"""
        url = '/api/service_payroll/deduction-types/create/'
        data = {
            'company': self.company.id,
            # Missing deduction_name and deduction_code
            'category': 'TAX',
            'calculation_type': 'FIXED',
            'default_amount': '1000.00'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('deduction_name', response.data)
        self.assertIn('deduction_code', response.data)
    
    def test_update_deduction_type(self):
        """Test updating a deduction type"""
        url = f'/api/service_payroll/deduction-types/{self.deduction_type.id}/update/'
        data = {
            'company': self.company.id,
            'deduction_name': 'Updated Income Tax',
            'deduction_code': 'IT',
            'category': 'TAX',
            'calculation_type': 'FIXED',
            'default_amount': '15000.00',
            'max_deduction_amount': '75000.00',
            'is_mandatory': False,
            'is_active': True,
            'description': 'Updated income tax deduction'
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['deduction_name'], 'Updated Income Tax')
        self.assertEqual(response.data['calculation_type'], 'FIXED')
        self.assertFalse(response.data['is_mandatory'])
        
        # Verify in database
        self.deduction_type.refresh_from_db()
        self.assertEqual(self.deduction_type.deduction_name, 'Updated Income Tax')
        self.assertEqual(self.deduction_type.calculation_type, 'FIXED')
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'UPDATE')
        self.assertIn('deduction_name', log.changes)
        self.assertEqual(log.changes['deduction_name']['old'], 'Income Tax')
        self.assertEqual(log.changes['deduction_name']['new'], 'Updated Income Tax')
    
    def test_update_non_existent_deduction_type(self):
        """Test updating non-existent deduction type"""
        url = '/api/service_payroll/deduction-types/999/update/'
        data = {
            'company': self.company.id,
            'deduction_name': 'Updated',
            'deduction_code': 'UPD',
            'category': 'OTHER'
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
    
    def test_partial_update_deduction_type(self):
        """Test partially updating a deduction type"""
        url = f'/api/service_payroll/deduction-types/{self.deduction_type.id}/partial-update/'
        data = {
            'deduction_name': 'Partially Updated Income Tax',
            'default_amount': '12.00',
            'is_mandatory': False
        }
        
        response = self.client.patch(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['deduction_name'], 'Partially Updated Income Tax')
        self.assertEqual(response.data['default_amount'], '12.00')
        self.assertFalse(response.data['is_mandatory'])
        self.assertEqual(response.data['deduction_code'], 'IT')  # Should remain unchanged
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'UPDATE')
        self.assertIn('deduction_name', log.changes)
        self.assertIn('default_amount', log.changes)
        self.assertIn('is_mandatory', log.changes)
    
    def test_delete_deduction_type(self):
        """Test deleting a deduction type"""
        deduction_type_id = self.deduction_type.id
        url = f'/api/service_payroll/deduction-types/{deduction_type_id}/delete/'
        
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        
        # Verify deletion
        self.assertFalse(DeductionType.objects.filter(id=deduction_type_id).exists())
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'DELETE')
        self.assertEqual(log.record_id, str(deduction_type_id))
        self.assertEqual(log.changes['deduction_name'], 'Income Tax')
    
    def test_delete_non_existent_deduction_type(self):
        """Test deleting non-existent deduction type"""
        url = '/api/service_payroll/deduction-types/999/delete/'
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
    
    def test_toggle_active_status(self):
        """Test toggling active status of deduction type"""
        url = f'/api/service_payroll/deduction-types/{self.deduction_type.id}/toggle-status/'
        
        # Toggle to inactive
        response = self.client.patch(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(response.data['is_active'])
        self.assertIn('deactivated', response.data['message'])
        
        # Verify in database
        self.deduction_type.refresh_from_db()
        self.assertFalse(self.deduction_type.is_active)
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'UPDATE')
        self.assertIn('is_active', log.changes)
        
        # Toggle back to active
        response = self.client.patch(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['is_active'])
        self.assertIn('activated', response.data['message'])
    
    def test_toggle_mandatory_status(self):
        """Test toggling mandatory status of deduction type"""
        url = f'/api/service_payroll/deduction-types/{self.deduction_type.id}/toggle-mandatory-status/'
        
        # Toggle to non-mandatory
        response = self.client.patch(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(response.data['is_mandatory'])
        self.assertIn('non-mandatory', response.data['message'])
        
        # Verify in database
        self.deduction_type.refresh_from_db()
        self.assertFalse(self.deduction_type.is_mandatory)
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'UPDATE')
        self.assertIn('is_mandatory', log.changes)
        
        # Toggle back to mandatory
        response = self.client.patch(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['is_mandatory'])
        self.assertIn('mandatory', response.data['message'])
    
    def test_bulk_create_deduction_types(self):
        """Test bulk creating deduction types"""
        url = '/api/service_payroll/deduction-types/bulk-create/'
        data = [
            {
                'company': self.company.id,
                'deduction_name': 'Provident Fund',
                'deduction_code': 'PF',
                'category': 'STATUTORY',
                'calculation_type': 'PERCENTAGE',
                'default_amount': '12.00'
            },
            {
                'company': self.company.id,
                'deduction_name': 'Health Insurance',
                'deduction_code': 'HI',
                'category': 'INSURANCE',
                'calculation_type': 'FIXED',
                'default_amount': '500.00'
            }
        ]
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(len(response.data['created']), 2)
        self.assertIn('Successfully created 2 deduction types', response.data['message'])
        
        # Verify in database
        self.assertTrue(DeductionType.objects.filter(deduction_code='PF').exists())
        self.assertTrue(DeductionType.objects.filter(deduction_code='HI').exists())
        
        # Check audit logs (should be 2 from bulk create since we clear logs after setup)
        logs = CRUDLog.objects.filter(action='CREATE').order_by('timestamp')
        self.assertEqual(logs.count(), 2)  # 2 from bulk create
    
    def test_bulk_create_with_errors(self):
        """Test bulk create with some invalid data"""
        url = '/api/service_payroll/deduction-types/bulk-create/'
        data = [
            {
                'company': self.company.id,
                'deduction_name': 'Valid Deduction',
                'deduction_code': 'VAL',
                'category': 'OTHER',
                'calculation_type': 'FIXED',
                'default_amount': '1000.00'
            },
            {
                'company': self.company.id,
                'deduction_name': 'Invalid Deduction',
                'deduction_code': 'IT',  # Duplicate code
                'category': 'TAX',
                'calculation_type': 'FIXED',
                'default_amount': '2000.00'
            }
        ]
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Some deduction types could not be created', response.data['error'])
        self.assertEqual(len(response.data['created']), 1)
        self.assertEqual(len(response.data['errors']), 1)
    
    def test_bulk_create_invalid_format(self):
        """Test bulk create with invalid data format"""
        url = '/api/service_payroll/deduction-types/bulk-create/'
        data = {'not': 'a list'}
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'Expected a list of deduction type data')
    
    def test_bulk_update_status(self):
        """Test bulk updating status of deduction types"""
        # Create additional deduction type
        deduction2 = DeductionType.objects.create(
            company=self.company,
            deduction_name='Provident Fund',
            deduction_code='PF',
            category='STATUTORY',
            calculation_type='PERCENTAGE',
            default_amount=Decimal('12.00'),
            is_active=True
        )
        
        url = '/api/service_payroll/deduction-types/bulk-update-status/'
        data = {
            'deduction_type_ids': [self.deduction_type.id, deduction2.id],
            'is_active': False
        }
        
        response = self.client.patch(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['updated_count'], 2)
        self.assertFalse(response.data['is_active'])
        
        # Verify in database
        self.deduction_type.refresh_from_db()
        deduction2.refresh_from_db()
        self.assertFalse(self.deduction_type.is_active)
        self.assertFalse(deduction2.is_active)
        
        # Check audit logs
        update_logs = CRUDLog.objects.filter(action='UPDATE')
        self.assertEqual(update_logs.count(), 2)
    
    def test_bulk_update_mandatory_status(self):
        """Test bulk updating mandatory status of deduction types"""
        # Create additional deduction type
        deduction2 = DeductionType.objects.create(
            company=self.company,
            deduction_name='Health Insurance',
            deduction_code='HI',
            category='INSURANCE',
            calculation_type='FIXED',
            default_amount=Decimal('500.00'),
            is_mandatory=False
        )
        
        url = '/api/service_payroll/deduction-types/bulk-update-mandatory-status/'
        data = {
            'deduction_type_ids': [self.deduction_type.id, deduction2.id],
            'is_mandatory': False
        }
        
        response = self.client.patch(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['updated_count'], 2)
        self.assertFalse(response.data['is_mandatory'])
        
        # Verify in database
        self.deduction_type.refresh_from_db()
        deduction2.refresh_from_db()
        self.assertFalse(self.deduction_type.is_mandatory)
        self.assertFalse(deduction2.is_mandatory)
        
        # Check audit logs
        update_logs = CRUDLog.objects.filter(action='UPDATE')
        self.assertEqual(update_logs.count(), 2)
    
    def test_bulk_update_status_missing_ids(self):
        """Test bulk update status with missing deduction_type_ids"""
        url = '/api/service_payroll/deduction-types/bulk-update-status/'
        data = {'is_active': False}
        
        response = self.client.patch(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'deduction_type_ids is required')
    
    def test_bulk_update_status_nonexistent_ids(self):
        """Test bulk update status with non-existent IDs"""
        url = '/api/service_payroll/deduction-types/bulk-update-status/'
        data = {
            'deduction_type_ids': [999, 1000],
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
            '/api/service_payroll/deduction-types/fetch-all/',
            f'/api/service_payroll/deduction-types/{self.deduction_type.id}/fetch-deduction-type/',
            '/api/service_payroll/deduction-types/create/',
        ]
        
        for endpoint in endpoints:
            response = self.client.get(endpoint)
            self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

class DeductionTypeAuditLogTestCase(BaseDeductionTypeAPITestCase):
    """Test cases for audit logging functionality"""
    
    def test_audit_log_creation_on_create(self):
        """Test that audit logs are created for create operations"""
        url = '/api/service_payroll/deduction-types/create/'
        data = {
            'company': self.company.id,
            'deduction_name': 'Test Deduction',
            'deduction_code': 'TEST',
            'category': 'OTHER',
            'calculation_type': 'FIXED',
            'default_amount': '1000.00'
        }
        
        self.client.post(url, data, format='json')
        
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'CREATE')
        self.assertEqual(log.model_name, 'DeductionType')
        self.assertEqual(log.user, self.user)
        self.assertIsNotNone(log.changes)
        self.assertIsNotNone(log.ip_address)
    
    def test_audit_log_ip_address_capture(self):
        """Test that IP address is captured in audit logs"""
        url = '/api/service_payroll/deduction-types/fetch-all/'
        self.client.get(url, HTTP_X_FORWARDED_FOR='192.168.1.1')
        
        log = CRUDLog.objects.last()
        self.assertEqual(log.ip_address, '192.168.1.1')
    
    def test_audit_log_user_agent_capture(self):
        """Test that user agent is captured in audit logs"""
        url = '/api/service_payroll/deduction-types/fetch-all/'
        self.client.get(url, HTTP_USER_AGENT='TestBrowser/1.0')
        
        log = CRUDLog.objects.last()
        self.assertEqual(log.user_agent, 'TestBrowser/1.0')
    
    def test_audit_log_change_tracking(self):
        """Test detailed change tracking in audit logs"""
        url = f'/api/service_payroll/deduction-types/{self.deduction_type.id}/update/'
        data = {
            'company': self.company.id,
            'deduction_name': 'Updated Name',
            'deduction_code': 'IT',
            'category': 'STATUTORY',
            'calculation_type': 'FIXED',
            'default_amount': '15000.00',
            'max_deduction_amount': '75000.00',
            'is_mandatory': False,
            'is_active': True
        }
        
        self.client.put(url, data, format='json')
        
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'UPDATE')
        
        # Check specific field changes
        changes = log.changes
        self.assertEqual(changes['deduction_name']['old'], 'Income Tax')
        self.assertEqual(changes['deduction_name']['new'], 'Updated Name')
        self.assertEqual(changes['category']['old'], 'TAX')
        self.assertEqual(changes['category']['new'], 'STATUTORY')
        self.assertEqual(changes['calculation_type']['old'], 'PERCENTAGE')
        self.assertEqual(changes['calculation_type']['new'], 'FIXED')
        self.assertEqual(changes['is_mandatory']['old'], True)
        self.assertEqual(changes['is_mandatory']['new'], False)

class DeductionTypeValidationTestCase(BaseDeductionTypeAPITestCase):
    """Test cases for validation logic"""
    
    def test_unique_deduction_code_per_company(self):
        """Test that deduction codes are unique per company"""
        # Create another company
        company2 = Company.objects.create(
            name='Company 2',
            short_name='C2',
            company_type='LLC',
            email='company2@test.com',
            status='ACTIVE'
        )
        
        # Should be able to create same code in different company
        url = '/api/service_payroll/deduction-types/create/'
        data = {
            'company': company2.id,
            'deduction_name': 'Income Tax',
            'deduction_code': 'IT',  # Same code as existing
            'category': 'TAX',
            'calculation_type': 'PERCENTAGE',
            'default_amount': '15.00'
        }
        
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        
        # But should fail for same company
        data['company'] = self.company.id
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_percentage_validation(self):
        """Test validation for percentage calculation types"""
        url = '/api/service_payroll/deduction-types/create/'
        
        # Valid percentage
        data = {
            'company': self.company.id,
            'deduction_name': 'Valid Percentage',
            'deduction_code': 'VP',
            'category': 'TAX',
            'calculation_type': 'PERCENTAGE',
            'default_amount': '25.00'
        }
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        
        # Invalid percentage (over 100)
        data.update({
            'deduction_name': 'Invalid Percentage',
            'deduction_code': 'IP',
            'default_amount': '150.00'
        })
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_negative_amount_validation(self):
        """Test validation prevents negative amounts"""
        url = '/api/service_payroll/deduction-types/create/'
        data = {
            'company': self.company.id,
            'deduction_name': 'Negative Test',
            'deduction_code': 'NEG',
            'category': 'OTHER',
            'calculation_type': 'FIXED',
            'default_amount': '-500.00'
        }
        
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('default_amount', response.data)
    
    def test_max_deduction_amount_validation(self):
        """Test validation for max_deduction_amount"""
        url = '/api/service_payroll/deduction-types/create/'
        
        # Valid max amount
        data = {
            'company': self.company.id,
            'deduction_name': 'Valid Max Amount',
            'deduction_code': 'VMA',
            'category': 'OTHER',
            'calculation_type': 'FIXED',
            'default_amount': '1000.00',
            'max_deduction_amount': '5000.00'
        }
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        
        # Invalid max amount (less than default)
        data.update({
            'deduction_name': 'Invalid Max Amount',
            'deduction_code': 'IMA',
            'max_deduction_amount': '500.00'  # Less than default 1000
        })
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

class DeductionTypeErrorHandlingTestCase(BaseDeductionTypeAPITestCase):
    """Test cases for error handling"""
    
    def test_invalid_data_format(self):
        """Test handling of invalid data format in request"""
        url = '/api/service_payroll/deduction-types/create/'
        
        # Test with None data
        response = self.client.post(url, data=None, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        
        # Test with empty data
        response = self.client.post(url, data={}, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_missing_required_fields(self):
        """Test handling of missing required fields"""
        url = '/api/service_payroll/deduction-types/create/'
        data = {
            'company': self.company.id,
            'category': 'TAX',
            'calculation_type': 'FIXED'
            # Missing deduction_name and deduction_code
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('deduction_name', response.data)
        self.assertIn('deduction_code', response.data)
    
    def test_invalid_foreign_key(self):
        """Test handling of invalid foreign key references"""
        url = '/api/service_payroll/deduction-types/create/'
        data = {
            'company': 999,  # Non-existent company
            'deduction_name': 'Test Deduction',
            'deduction_code': 'TEST',
            'category': 'OTHER',
            'calculation_type': 'FIXED',
            'default_amount': '1000.00'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_invalid_choice_fields(self):
        """Test handling of invalid choice field values"""
        url = '/api/service_payroll/deduction-types/create/'
        data = {
            'company': self.company.id,
            'deduction_name': 'Test Deduction',
            'deduction_code': 'TEST',
            'category': 'INVALID_CATEGORY',  # Invalid choice
            'calculation_type': 'INVALID_TYPE',  # Invalid choice
            'default_amount': '1000.00'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('category', response.data)
        self.assertIn('calculation_type', response.data)
    
    def test_method_not_allowed(self):
        """Test handling of unsupported HTTP methods"""
        url = '/api/service_payroll/deduction-types/fetch-all/'
        response = self.client.post(url)  # POST not allowed on this endpoint
        
        self.assertEqual(response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)