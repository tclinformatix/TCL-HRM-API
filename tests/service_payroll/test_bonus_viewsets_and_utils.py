from django.db import connection
from django.test import TransactionTestCase
from django.test.utils import CaptureQueriesContext
from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase, APIClient
from rest_framework import status
from decimal import Decimal
from datetime import date, timedelta
from unittest.mock import patch
from audit.models import CRUDLog
from business_company.models import Company, CompanyLocation, CompanyDepartment, Designation
from employee.models import EmployeeBasicInformation
from service_payroll.models import BonusType, BonusRecord, PayPeriod
from service_payroll.utils.utils_bonus import BonusTypeFilter, BonusRecordFilter
from service_payroll.utils.utils_bonus import BonusReportGenerator, BonusBulkOperations, BonusValidationUtils

User = get_user_model()

class BaseAPITestCase(APITestCase):
    """Base test case with common setup"""
    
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
        
        # Create second company for cross-company tests
        self.company2 = Company.objects.create(
            name='Other Company',
            short_name='OC',
            company_type='LLC',
            email='other@company.com',
            status='ACTIVE'
        )
        
        # Create test location
        self.location = CompanyLocation.objects.create(
            company=self.company,
            name='Main Office',
            location_type='HQ',
            location_id_prefix=100,
            address_line1='123 Test St',
            city='Test City',
            country='US'
        )
        
        # Create test department
        self.department = CompanyDepartment.objects.create(
            company=self.company,
            location=self.location,
            name='Engineering'
        )
        
        # Create test designation
        self.designation = Designation.objects.create(
            company=self.company,
            title='Software Engineer',
            designation_weight=100
        )
        
        # Create test employee
        self.employee = EmployeeBasicInformation.objects.create(
            employee_id='TC-100-001',
            employee_first_name='John',
            employee_last_name='Doe',
            employee_company=self.company,
            employee_working_location=self.location,
            employee_department=self.department,
            employee_designation=self.designation,
            employee_joining_date=date.today() - timedelta(days=365)
        )
        
        # Create approver employee
        self.approver = EmployeeBasicInformation.objects.create(
            employee_id='TC-100-002',
            employee_first_name='Jane',
            employee_last_name='Manager',
            employee_company=self.company,
            employee_working_location=self.location,
            employee_department=self.department,
            employee_designation=self.designation,
            employee_joining_date=date.today() - timedelta(days=730)
        )
        
        # Link user to employee for approval operations
        self.user.employee_profile = self.approver
        self.user.save()
        
        # Create test pay period
        self.pay_period = PayPeriod.objects.create(
            company=self.company,
            period_name='January 2025',
            start_date=date(2025, 1, 1),
            end_date=date(2025, 1, 31),
            payment_date=date(2025, 2, 5),
            status='OPEN'
        )
        
        # Create test bonus type
        self.bonus_type = BonusType.objects.create(
            company=self.company,
            bonus_name='Annual Bonus',
            bonus_code='ANNUAL',
            calculation_type='FIXED',
            default_amount=Decimal('5000.00'),
            is_taxable=True,
            is_active=True,
            description='Annual performance bonus'
        )
        
        # Clear any existing audit logs from setup
        CRUDLog.objects.all().delete()


class BonusTypeViewSetTestCase(BaseAPITestCase):
    """Comprehensive test cases for BonusTypeViewSet"""
    
    def test_fetch_all_bonus_types(self):
        """Test fetching all bonus types"""
        url = '/api/service_payroll/bonus-types/fetch-all/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['bonus_name'], 'Annual Bonus')
        self.assertEqual(response.data[0]['company_name'], 'Test Company')
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'READ')
        self.assertEqual(log.model_name, 'BonusType')
        self.assertEqual(log.user, self.user)
        self.assertEqual(log.record_id, 'all')
    
    def test_fetch_single_bonus_type(self):
        """Test fetching a single bonus type"""
        url = f'/api/service_payroll/bonus-types/{self.bonus_type.id}/fetch-bonus-type/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['bonus_name'], 'Annual Bonus')
        self.assertEqual(response.data['bonus_code'], 'ANNUAL')
        self.assertEqual(response.data['calculation_type'], 'FIXED')
        self.assertEqual(response.data['default_amount'], '5000.00')
        self.assertTrue(response.data['is_taxable'])
        self.assertTrue(response.data['is_active'])
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'READ')
        self.assertEqual(log.record_id, str(self.bonus_type.id))
    
    def test_fetch_bonus_types_by_company(self):
        """Test fetching bonus types by company"""
        # Create bonus type for second company
        BonusType.objects.create(
            company=self.company2,
            bonus_name='Other Bonus',
            bonus_code='OTHER',
            calculation_type='FIXED',
            default_amount=Decimal('3000.00')
        )
        
        url = f'/api/service_payroll/bonus-types/fetch-by-company/?company_id={self.company.id}'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['bonus_name'], 'Annual Bonus')
        
        # Test with second company
        url = f'/api/service_payroll/bonus-types/fetch-by-company/?company_id={self.company2.id}'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['bonus_name'], 'Other Bonus')
    
    def test_fetch_bonus_types_by_company_missing_param(self):
        """Test fetching bonus types by company without company_id"""
        url = '/api/service_payroll/bonus-types/fetch-by-company/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'company_id parameter is required')
    
    def test_fetch_non_existent_bonus_type(self):
        """Test fetching non-existent bonus type"""
        url = '/api/service_payroll/bonus-types/999/fetch-bonus-type/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(response.data['error'], 'Bonus type not found')
    
    def test_create_bonus_type_success(self):
        """Test creating a new bonus type successfully"""
        url = '/api/service_payroll/bonus-types/create/'
        data = {
            'company': self.company.id,
            'bonus_name': 'Performance Bonus',
            'bonus_code': 'PERF',
            'calculation_type': 'PERCENTAGE',
            'percentage': '10.00',
            'is_taxable': True,
            'is_active': True,
            'description': 'Performance-based bonus'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['bonus_name'], 'Performance Bonus')
        self.assertEqual(response.data['bonus_code'], 'PERF')
        self.assertEqual(response.data['calculation_type'], 'PERCENTAGE')
        
        # Verify in database
        self.assertTrue(BonusType.objects.filter(bonus_name='Performance Bonus').exists())
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'CREATE')
        self.assertEqual(log.model_name, 'BonusType')
        self.assertEqual(log.changes['bonus_name'], 'Performance Bonus')
    
    def test_create_bonus_type_duplicate_code(self):
        """Test creating bonus type with duplicate code"""
        url = '/api/service_payroll/bonus-types/create/'
        data = {
            'company': self.company.id,
            'bonus_name': 'Another Bonus',
            'bonus_code': 'ANNUAL',  # Already exists
            'calculation_type': 'FIXED',
            'default_amount': '3000.00',
            'is_taxable': True,
            'is_active': True
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('bonus_code', response.data)
        self.assertIn('already exists for this company', str(response.data['bonus_code']))
    
    def test_create_bonus_type_missing_required_fields(self):
        """Test creating bonus type with missing required fields"""
        url = '/api/service_payroll/bonus-types/create/'
        data = {
            'company': self.company.id,
            'bonus_code': 'INVALID',  # Missing required 'bonus_name' field
            'calculation_type': 'FIXED',
            'default_amount': '100.00'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('bonus_name', response.data)
    
    def test_create_bonus_type_negative_amount(self):
        """Test creating bonus type with negative default amount"""
        url = '/api/service_payroll/bonus-types/create/'
        data = {
            'company': self.company.id,
            'bonus_name': 'Negative Bonus',
            'bonus_code': 'NEG',
            'calculation_type': 'FIXED',
            'default_amount': '-100.00',  # Negative amount
            'is_taxable': True,
            'is_active': True
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_update_bonus_type_success(self):
        """Test updating a bonus type successfully"""
        url = f'/api/service_payroll/bonus-types/{self.bonus_type.id}/update/'
        data = {
            'company': self.company.id,
            'bonus_name': 'Updated Annual Bonus',
            'bonus_code': 'ANNUAL',
            'calculation_type': 'PERCENTAGE',
            'percentage': '15.00',
            'default_amount': '',
            'is_taxable': False,
            'is_active': True,
            'description': 'Updated annual bonus'
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['bonus_name'], 'Updated Annual Bonus')
        self.assertEqual(response.data['calculation_type'], 'PERCENTAGE')
        self.assertFalse(response.data['is_taxable'])
        
        # Verify in database
        self.bonus_type.refresh_from_db()
        self.assertEqual(self.bonus_type.bonus_name, 'Updated Annual Bonus')
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'UPDATE')
        self.assertEqual(log.changes['bonus_name']['old'], 'Annual Bonus')
        self.assertEqual(log.changes['bonus_name']['new'], 'Updated Annual Bonus')
    
    def test_update_bonus_type_duplicate_code(self):
        """Test updating bonus type with duplicate code"""
        # Create another bonus type
        other_bonus = BonusType.objects.create(
            company=self.company,
            bonus_name='Other Bonus',
            bonus_code='OTHER',
            calculation_type='FIXED',
            default_amount=Decimal('2000.00')
        )
        
        url = f'/api/service_payroll/bonus-types/{other_bonus.id}/update/'
        data = {
            'company': self.company.id,
            'bonus_name': 'Other Bonus',
            'bonus_code': 'ANNUAL',  # Trying to use existing code
            'calculation_type': 'FIXED',
            'default_amount': '2000.00'
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('bonus_code', response.data)
        self.assertIn('already exists for this company', str(response.data['bonus_code']))
    
    def test_update_non_existent_bonus_type(self):
        """Test updating non-existent bonus type"""
        url = '/api/service_payroll/bonus-types/999/update/'
        data = {
            'company': self.company.id,
            'bonus_name': 'Updated',
            'bonus_code': 'UPD'
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
    
    def test_toggle_active_status(self):
        """Test toggling active status of bonus type"""
        # Test deactivation
        url = f'/api/service_payroll/bonus-types/{self.bonus_type.id}/toggle-active/'
        response = self.client.patch(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(response.data['is_active'])
        self.assertIn('deactivated', response.data['message'])
        
        # Verify in database
        self.bonus_type.refresh_from_db()
        self.assertFalse(self.bonus_type.is_active)
        
        # Test activation
        response = self.client.patch(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['is_active'])
        self.assertIn('activated', response.data['message'])
        
        # Check audit log for the activation (second toggle)
        logs = CRUDLog.objects.filter(
            model_name='BonusType',
            record_id=str(self.bonus_type.id),
            action='UPDATE'
        ).order_by('-timestamp')
        self.assertEqual(logs.count(), 2)

        activation_log = logs[0]  # Most recent (activation)
        self.assertEqual(activation_log.changes['is_active']['old'], False)
        self.assertEqual(activation_log.changes['is_active']['new'], True)

        # Also verify the first toggle log exists
        logs = CRUDLog.objects.filter(
            model_name='BonusType',
            record_id=str(self.bonus_type.pk),
            action='UPDATE'
        ).order_by('timestamp')
        self.assertEqual(logs.count(), 2)
        first_log = logs.first()
        self.assertEqual(first_log.changes['is_active']['old'], True)
        self.assertEqual(first_log.changes['is_active']['new'], False)
    
    def test_delete_bonus_type_success(self):
        """Test deleting a bonus type successfully"""
        bonus_type_id = self.bonus_type.id
        url = f'/api/service_payroll/bonus-types/{bonus_type_id}/delete/'
        
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        
        # Verify deletion
        self.assertFalse(BonusType.objects.filter(id=bonus_type_id).exists())
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'DELETE')
        self.assertEqual(log.record_id, str(bonus_type_id))
        self.assertEqual(log.changes['bonus_name'], 'Annual Bonus')
    
    def test_delete_bonus_type_with_records(self):
        """Test deleting bonus type that has bonus records"""
        # Create a bonus record
        BonusRecord.objects.create(
            employee=self.employee,
            bonus_type=self.bonus_type,
            bonus_amount=Decimal('1000.00'),
            bonus_date=date.today(),
            status='PENDING'
        )
        
        url = f'/api/service_payroll/bonus-types/{self.bonus_type.id}/delete/'
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'Cannot delete bonus type that is being used in bonus records')
    
    def test_delete_non_existent_bonus_type(self):
        """Test deleting non-existent bonus type"""
        url = '/api/service_payroll/bonus-types/999/delete/'
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)


class BonusRecordViewSetTestCase(BaseAPITestCase):
    """Comprehensive test cases for BonusRecordViewSet"""
    
    def setUp(self):
        super().setUp()
        self.bonus_record = BonusRecord.objects.create(
            employee=self.employee,
            bonus_type=self.bonus_type,
            pay_period=self.pay_period,
            bonus_amount=Decimal('2500.00'),
            bonus_date=date.today(),
            status='PENDING',
            remarks='Test bonus record'
        )
        # Clear audit logs after setup
        CRUDLog.objects.all().delete()
    
    def test_fetch_all_bonus_records(self):
        """Test fetching all bonus records"""
        url = '/api/service_payroll/bonus-records/fetch-all/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['bonus_amount'], '2500.00')
        self.assertEqual(response.data[0]['employee_id'], 'TC-100-001')
        self.assertEqual(response.data[0]['employee_name'], 'John Doe')
        self.assertEqual(response.data[0]['bonus_type_name'], 'Annual Bonus')
        self.assertEqual(response.data[0]['company_name'], 'Test Company')
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'READ')
        self.assertEqual(log.model_name, 'BonusRecord')
        self.assertEqual(log.record_id, 'all')
    
    def test_fetch_single_bonus_record(self):
        """Test fetching a single bonus record"""
        url = f'/api/service_payroll/bonus-records/{self.bonus_record.id}/fetch-bonus-record/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['bonus_amount'], '2500.00')
        self.assertEqual(response.data['employee_id'], 'TC-100-001')
        self.assertEqual(response.data['employee_name'], 'John Doe')
        self.assertEqual(response.data['status'], 'PENDING')
        self.assertEqual(response.data['remarks'], 'Test bonus record')
    
    def test_fetch_bonus_records_by_employee(self):
        """Test fetching bonus records by employee"""
        # Create additional bonus record for same employee
        BonusRecord.objects.create(
            employee=self.employee,
            bonus_type=self.bonus_type,
            bonus_amount=Decimal('1500.00'),
            bonus_date=date.today() - timedelta(days=30),
            status='APPROVED'
        )
        
        url = f'/api/service_payroll/bonus-records/fetch-by-employee/?employee_id={self.employee.employee_id}'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 2)
        # Check both records belong to same employee
        for record in response.data:
            self.assertEqual(record['employee_id'], 'TC-100-001')
    
    def test_fetch_bonus_records_by_employee_missing_param(self):
        """Test fetching bonus records by employee without employee_id"""
        url = '/api/service_payroll/bonus-records/fetch-by-employee/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'employee_id parameter is required')
    
    def test_fetch_bonus_records_by_status(self):
        """Test fetching bonus records by status"""
        # Create records with different statuses
        BonusRecord.objects.create(
            employee=self.employee,
            bonus_type=self.bonus_type,
            bonus_amount=Decimal('1000.00'),
            bonus_date=date.today(),
            status='APPROVED'
        )
        BonusRecord.objects.create(
            employee=self.employee,
            bonus_type=self.bonus_type,
            bonus_amount=Decimal('800.00'),
            bonus_date=date.today(),
            status='PAID'
        )
        
        # Test filtering by PENDING status
        url = '/api/service_payroll/bonus-records/fetch-by-status/?status=PENDING'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['status'], 'PENDING')
        
        # Test filtering by APPROVED status
        url = '/api/service_payroll/bonus-records/fetch-by-status/?status=APPROVED'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['status'], 'APPROVED')
    
    def test_fetch_bonus_records_by_status_missing_param(self):
        """Test fetching bonus records by status without status param"""
        url = '/api/service_payroll/bonus-records/fetch-by-status/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'status parameter is required')
    
    def test_fetch_pending_approvals(self):
        """Test fetching pending approval records"""
        # Create records with different statuses
        BonusRecord.objects.create(
            employee=self.employee,
            bonus_type=self.bonus_type,
            bonus_amount=Decimal('1000.00'),
            bonus_date=date.today(),
            status='APPROVED'
        )
        BonusRecord.objects.create(
            employee=self.employee,
            bonus_type=self.bonus_type,
            bonus_amount=Decimal('1200.00'),
            bonus_date=date.today(),
            status='PENDING'
        )
        
        url = '/api/service_payroll/bonus-records/fetch-pending-approvals/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 2)  # Two pending records
        for record in response.data:
            self.assertEqual(record['status'], 'PENDING')
    
    def test_create_bonus_record_success(self):
        """Test creating a new bonus record successfully"""
        url = '/api/service_payroll/bonus-records/create/'
        data = {
            'employee': self.employee.employee_id,
            'bonus_type': self.bonus_type.id,
            'pay_period': self.pay_period.id,
            'bonus_amount': '3000.00',
            'bonus_date': date.today().isoformat(),
            'status': 'PENDING',
            'remarks': 'New test bonus'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['bonus_amount'], '3000.00')
        self.assertEqual(response.data['status'], 'PENDING')
        self.assertEqual(response.data['remarks'], 'New test bonus')
        
        # Verify in database
        self.assertTrue(BonusRecord.objects.filter(bonus_amount=Decimal('3000.00')).exists())
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'CREATE')
        self.assertEqual(log.model_name, 'BonusRecord')
    
    def test_create_bonus_record_invalid_amount(self):
        """Test creating bonus record with invalid amount"""
        url = '/api/service_payroll/bonus-records/create/'
        data = {
            'employee': self.employee.employee_id,
            'bonus_type': self.bonus_type.id,
            'bonus_amount': '0.00',  # Invalid amount
            'bonus_date': date.today().isoformat(),
            'status': 'PENDING'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('bonus_amount', str(response.data))
    
    def test_create_bonus_record_different_companies(self):
        """Test creating bonus record with employee and bonus type from different companies"""
        # Create employee in different company
        other_employee = EmployeeBasicInformation.objects.create(
            employee_id='OC-100-001',
            employee_first_name='Jane',
            employee_last_name='Smith',
            employee_company=self.company2,
            employee_joining_date=date.today()
        )
        
        url = '/api/service_payroll/bonus-records/create/'
        data = {
            'employee': other_employee.employee_id,
            'bonus_type': self.bonus_type.id,  # Belongs to different company
            'bonus_amount': '1000.00',
            'bonus_date': date.today().isoformat(),
            'status': 'PENDING'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Employee and bonus type must belong to the same company', str(response.data))
    
    def test_update_bonus_record_success(self):
        """Test updating a bonus record successfully"""
        url = f'/api/service_payroll/bonus-records/{self.bonus_record.id}/update/'
        data = {
            'employee': self.employee.employee_id,
            'bonus_type': self.bonus_type.id,
            'pay_period': self.pay_period.id,
            'bonus_amount': '3500.00',
            'bonus_date': date.today().isoformat(),
            'status': 'PENDING',
            'remarks': 'Updated bonus record'
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['bonus_amount'], '3500.00')
        self.assertEqual(response.data['remarks'], 'Updated bonus record')
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'UPDATE')
        self.assertEqual(log.changes['bonus_amount']['old'], '2500.00')
        self.assertEqual(log.changes['bonus_amount']['new'], '3500.00')
    
    def test_update_paid_bonus_record(self):
        """Test updating a paid bonus record (should fail)"""
        self.bonus_record.status = 'PAID'
        self.bonus_record.save()
        
        url = f'/api/service_payroll/bonus-records/{self.bonus_record.id}/update/'
        data = {
            'employee': self.employee.employee_id,
            'bonus_type': self.bonus_type.id,
            'bonus_amount': '3500.00',
            'bonus_date': date.today().isoformat(),
            'status': 'PAID'
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'],
                         'Cannot update bonus record that has been paid, approved, or rejected')
    
    def test_approve_bonus_record_success(self):
        """Test approving a bonus record successfully"""
        url = f'/api/service_payroll/bonus-records/{self.bonus_record.id}/approve/'
        data = {'remarks': 'Approved for good performance'}
        
        response = self.client.patch(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'APPROVED')
        self.assertEqual(response.data['approved_by'], self.approver.employee_id)
        self.assertIn('message', response.data)
        
        # Verify in database
        self.bonus_record.refresh_from_db()
        self.assertEqual(self.bonus_record.status, 'APPROVED')
        self.assertEqual(self.bonus_record.approved_by, self.approver)
        self.assertIsNotNone(self.bonus_record.approved_at)
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'UPDATE')
        self.assertEqual(log.changes['action'], 'APPROVED')
    
    def test_approve_non_pending_bonus(self):
        """Test approving non-pending bonus record"""
        self.bonus_record.status = 'APPROVED'
        self.bonus_record.save()
        
        url = f'/api/service_payroll/bonus-records/{self.bonus_record.id}/approve/'
        response = self.client.patch(url)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], "Cannot approve bonus record with status 'APPROVED'")
    
    def test_reject_bonus_record_success(self):
        """Test rejecting a bonus record successfully"""
        url = f'/api/service_payroll/bonus-records/{self.bonus_record.id}/reject/'
        data = {'remarks': 'Rejected due to performance issues'}
        
        response = self.client.patch(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'REJECTED')
        self.assertEqual(response.data['approved_by'], self.approver.employee_id)
        
        # Verify in database
        self.bonus_record.refresh_from_db()
        self.assertEqual(self.bonus_record.status, 'REJECTED')
        self.assertEqual(self.bonus_record.approved_by, self.approver)
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'UPDATE')
        self.assertEqual(log.changes['action'], 'REJECTED')
    
    def test_mark_as_paid_success(self):
        """Test marking bonus record as paid successfully"""
        # First approve the bonus
        self.bonus_record.status = 'APPROVED'
        self.bonus_record.save()
        
        url = f'/api/service_payroll/bonus-records/{self.bonus_record.id}/mark-as-paid/'
        response = self.client.patch(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'PAID')
        self.assertIn('message', response.data)
        
        # Verify in database
        self.bonus_record.refresh_from_db()
        self.assertEqual(self.bonus_record.status, 'PAID')
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'UPDATE')
        self.assertEqual(log.changes['action'], 'MARKED_AS_PAID')
    
    def test_mark_pending_as_paid(self):
        """Test marking pending bonus as paid (should fail)"""
        url = f'/api/service_payroll/bonus-records/{self.bonus_record.id}/mark-as-paid/'
        response = self.client.patch(url)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], "Cannot mark bonus record as paid with status 'PENDING'. Must be approved first.")
    
    def test_delete_bonus_record_success(self):
        """Test deleting a bonus record successfully"""
        bonus_record_id = self.bonus_record.id
        url = f'/api/service_payroll/bonus-records/{bonus_record_id}/delete/'
        
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        
        # Verify deletion
        self.assertFalse(BonusRecord.objects.filter(id=bonus_record_id).exists())
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'DELETE')
        self.assertEqual(log.record_id, str(bonus_record_id))
    
    def test_delete_approved_bonus_record(self):
        """Test deleting approved bonus record (should fail)"""
        self.bonus_record.status = 'APPROVED'
        self.bonus_record.save()
        
        url = f'/api/service_payroll/bonus-records/{self.bonus_record.id}/delete/'
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'Cannot delete bonus record that has been approved or paid')
    
    def test_delete_paid_bonus_record(self):
        """Test deleting paid bonus record (should fail)"""
        self.bonus_record.status = 'PAID'
        self.bonus_record.save()
        
        url = f'/api/service_payroll/bonus-records/{self.bonus_record.id}/delete/'
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'Cannot delete bonus record that has been approved or paid')


class BonusAuthenticationTestCase(APITestCase):
    """Test cases for authentication and authorization"""
    
    def test_unauthenticated_access(self):
        """Test unauthenticated access to endpoints"""
        # Test various endpoints without authentication
        endpoints = [
            '/api/service_payroll/bonus-types/fetch-all/',
            '/api/service_payroll/bonus-records/fetch-all/',
            '/api/service_payroll/bonus-types/create/',
            '/api/service_payroll/bonus-records/create/',
        ]
        
        for endpoint in endpoints:
            response = self.client.get(endpoint)
            self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
    
    def test_approval_without_employee_profile(self):
        """Test approval operations without employee profile"""
        # Create test data
        user = User.objects.create_superuser(
            username='testuser2',
            password='testpass123',
            email='test2@example.com'
        )
        self.client.force_authenticate(user=user)
        
        company = Company.objects.create(
            name='Test Company',
            short_name='TC',
            company_type='LLC',
            email='test@company.com',
            status='ACTIVE'
        )
        
        employee = EmployeeBasicInformation.objects.create(
            employee_id='TC-100-001',
            employee_first_name='John',
            employee_last_name='Doe',
            employee_company=company,
            employee_joining_date=date.today()
        )
        
        bonus_type = BonusType.objects.create(
            company=company,
            bonus_name='Test Bonus',
            bonus_code='TEST',
            calculation_type='FIXED',
            default_amount=Decimal('1000.00')
        )
        
        bonus_record = BonusRecord.objects.create(
            employee=employee,
            bonus_type=bonus_type,
            bonus_amount=Decimal('1000.00'),
            bonus_date=date.today(),
            status='PENDING'
        )
        
        # Try to approve without employee profile
        url = f'/api/service_payroll/bonus-records/{bonus_record.id}/approve/'
        response = self.client.patch(url)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'User must have an employee profile to approve bonuses')


class BonusFilterTestCase(BaseAPITestCase):
    """Test cases for bonus filters"""
    
    def setUp(self):
        super().setUp()
        # Create additional test data for filtering
        self.bonus_type2 = BonusType.objects.create(
            company=self.company,
            bonus_name='Performance Bonus',
            bonus_code='PERF',
            calculation_type='PERCENTAGE',
            percentage=Decimal('15.00'),
            is_taxable=False,
            is_active=True
        )
        
        self.employee2 = EmployeeBasicInformation.objects.create(
            employee_id='TC-100-003',
            employee_first_name='Alice',
            employee_last_name='Johnson',
            employee_company=self.company,
            employee_working_location=self.location,
            employee_department=self.department,
            employee_designation=self.designation,
            employee_joining_date=date.today() - timedelta(days=200)
        )
    
    def test_bonus_type_filter(self):
        """Test BonusTypeFilter functionality"""
        # Create queryset
        queryset = BonusType.objects.all()
        
        # Test company filter
        f = BonusTypeFilter({'company': self.company.id}, queryset=queryset)
        self.assertEqual(f.qs.count(), 2)
        
        # Test calculation_type filter
        f = BonusTypeFilter({'calculation_type': 'FIXED'}, queryset=queryset)
        self.assertEqual(f.qs.count(), 1)
        self.assertEqual(f.qs.first().bonus_name, 'Annual Bonus')
        
        # Test is_taxable filter
        f = BonusTypeFilter({'is_taxable': False}, queryset=queryset)
        self.assertEqual(f.qs.count(), 1)
        self.assertEqual(f.qs.first().bonus_name, 'Performance Bonus')
        
        # Test search filter
        f = BonusTypeFilter({'search': 'Annual'}, queryset=queryset)
        self.assertEqual(f.qs.count(), 1)
        self.assertEqual(f.qs.first().bonus_name, 'Annual Bonus')
    
    def test_bonus_record_filter(self):
        """Test BonusRecordFilter functionality"""
        # Create test bonus records
        BonusRecord.objects.create(
            employee=self.employee,
            bonus_type=self.bonus_type,
            bonus_amount=Decimal('2000.00'),
            bonus_date=date.today(),
            status='PENDING'
        )
        
        BonusRecord.objects.create(
            employee=self.employee2,
            bonus_type=self.bonus_type2,
            bonus_amount=Decimal('1500.00'),
            bonus_date=date.today() - timedelta(days=10),
            status='APPROVED'
        )
        
        queryset = BonusRecord.objects.all()
        
        # Test employee filter
        f = BonusRecordFilter({'employee_id': self.employee.employee_id}, queryset=queryset)
        self.assertEqual(f.qs.count(), 1)
        
        # Test status filter
        f = BonusRecordFilter({'status': 'PENDING'}, queryset=queryset)
        self.assertEqual(f.qs.count(), 1)
        
        # Test bonus_amount range filter
        f = BonusRecordFilter({'bonus_amount_min': 1600}, queryset=queryset)
        self.assertEqual(f.qs.count(), 1)
        
        # Test multiple status filter
        f = BonusRecordFilter({'status_in': 'PENDING,APPROVED'}, queryset=queryset)
        self.assertEqual(f.qs.count(), 2)


class BonusUtilitiesTestCase(BaseAPITestCase):
    """Test cases for bonus utilities"""
    
    def setUp(self):
        super().setUp()
        # Create test data for utilities
        self.bonus_records = []
        for i in range(5):
            record = BonusRecord.objects.create(
                employee=self.employee,
                bonus_type=self.bonus_type,
                bonus_amount=Decimal(str(1000 + i * 500)),
                bonus_date=date.today() - timedelta(days=i * 30),
                status=['PENDING', 'APPROVED', 'PAID', 'REJECTED', 'PENDING'][i]
            )
            self.bonus_records.append(record)
    
    def test_bonus_report_generator_company_summary(self):
        """Test BonusReportGenerator.get_bonus_summary_by_company"""
        summary = BonusReportGenerator.get_bonus_summary_by_company(
            company_id=self.company.id
        )
        
        self.assertEqual(summary['total_bonuses'], 5)
        self.assertEqual(summary['pending_count'], 2)
        self.assertEqual(summary['approved_count'], 1)
        self.assertEqual(summary['paid_count'], 1)
        self.assertEqual(summary['rejected_count'], 1)
        self.assertIsNotNone(summary['total_amount'])
        self.assertIsNotNone(summary['average_bonus'])
    
    def test_bonus_report_generator_with_date_range(self):
        """Test BonusReportGenerator with date range filters"""
        start_date = date.today() - timedelta(days=60)
        end_date = date.today() - timedelta(days=30)
        
        summary = BonusReportGenerator.get_bonus_summary_by_company(
            company_id=self.company.id,
            start_date=start_date,
            end_date=end_date
        )
        
        # Should only include records within date range
        self.assertLessEqual(summary['total_bonuses'], 5)
    
    def test_bonus_bulk_operations_approve(self):
        """Test BonusBulkOperations.bulk_approve"""
        pending_ids = [r.id for r in self.bonus_records if r.status == 'PENDING']
        
        updated_count = BonusBulkOperations.bulk_approve(
            bonus_record_ids=pending_ids,
            approved_by=self.approver,
            remarks='Bulk approved'
        )
        
        self.assertEqual(updated_count, 2)  # Two pending records
        
        # Verify records are updated
        approved_records = BonusRecord.objects.filter(
            id__in=pending_ids,
            status='APPROVED'
        )
        self.assertEqual(approved_records.count(), 2)
    
    def test_bonus_bulk_operations_reject(self):
        """Test BonusBulkOperations.bulk_reject"""
        pending_ids = [r.id for r in self.bonus_records if r.status == 'PENDING']
        
        updated_count = BonusBulkOperations.bulk_reject(
            bonus_record_ids=pending_ids,
            approved_by=self.approver,
            remarks='Bulk rejected'
        )
        
        self.assertEqual(updated_count, 2)
        
        # Verify records are updated
        rejected_records = BonusRecord.objects.filter(
            id__in=pending_ids,
            status='REJECTED'
        )
        self.assertEqual(rejected_records.count(), 2)
    
    def test_bonus_bulk_operations_mark_as_paid(self):
        """Test BonusBulkOperations.bulk_mark_as_paid"""
        approved_ids = [r.id for r in self.bonus_records if r.status == 'APPROVED']
        
        updated_count = BonusBulkOperations.bulk_mark_as_paid(
            bonus_record_ids=approved_ids
        )
        
        self.assertEqual(updated_count, 1)  # One approved record
        
        # Verify record is updated
        paid_records = BonusRecord.objects.filter(
            id__in=approved_ids,
            status='PAID'
        )
        self.assertEqual(paid_records.count(), 1)
    
    def test_bonus_validation_utils_eligibility(self):
        """Test BonusValidationUtils.validate_bonus_eligibility"""
        # Test valid eligibility
        errors = BonusValidationUtils.validate_bonus_eligibility(
            employee=self.employee,
            bonus_type=self.bonus_type,
            bonus_date=date.today()
        )
        self.assertEqual(len(errors), 0)
        
        # Test with inactive bonus type
        self.bonus_type.is_active = False
        self.bonus_type.save()
        
        errors = BonusValidationUtils.validate_bonus_eligibility(
            employee=self.employee,
            bonus_type=self.bonus_type,
            bonus_date=date.today()
        )
        self.assertIn('Bonus type is not active', errors)
        
        # Test with inactive employee
        self.employee.employee_status = 'Inactive'
        self.employee.save()
        
        errors = BonusValidationUtils.validate_bonus_eligibility(
            employee=self.employee,
            bonus_type=self.bonus_type,
            bonus_date=date.today()
        )
        self.assertIn('Employee is not active', errors)
        
        # Test with future date
        future_date = date.today() + timedelta(days=30)
        errors = BonusValidationUtils.validate_bonus_eligibility(
            employee=self.employee,
            bonus_type=self.bonus_type,
            bonus_date=future_date
        )
        self.assertIn('Bonus date cannot be in the future', errors)
    
    def test_bonus_validation_utils_calculate_amount(self):
        """Test BonusValidationUtils.calculate_bonus_amount"""
        # Test FIXED calculation
        amount = BonusValidationUtils.calculate_bonus_amount(
            employee=self.employee,
            bonus_type=self.bonus_type,
            base_amount=Decimal('2000.00')
        )
        self.assertEqual(amount, Decimal('2000.00'))
        
        # Test with default amount
        amount = BonusValidationUtils.calculate_bonus_amount(
            employee=self.employee,
            bonus_type=self.bonus_type
        )
        self.assertEqual(amount, self.bonus_type.default_amount)
        
        # Test PERCENTAGE calculation (would need salary information in real implementation)
        percentage_bonus = BonusType.objects.create(
            company=self.company,
            bonus_name='Percentage Bonus',
            bonus_code='PCT',
            calculation_type='PERCENTAGE',
            percentage=Decimal('10.00')
        )
        
        amount = BonusValidationUtils.calculate_bonus_amount(
            employee=self.employee,
            bonus_type=percentage_bonus,
            base_amount=Decimal('15.00')
        )
        # This would be 15% of salary, but since we don't have salary model,
        # it returns the default logic result
        self.assertIsInstance(amount, Decimal)


class BonusAuditLogTestCase(BaseAPITestCase):
    """Comprehensive test cases for bonus audit logging"""
    
    def test_bonus_type_complete_audit_trail(self):
        """Test complete audit trail for bonus type lifecycle"""
        # Create
        url = '/api/service_payroll/bonus-types/create/'
        create_data = {
            'company': self.company.id,
            'bonus_name': 'Test Audit Bonus',
            'bonus_code': 'AUDIT',
            'calculation_type': 'FIXED',
            'default_amount': '1000.00'
        }
        response = self.client.post(url, create_data)
        bonus_type_id = response.data['id']
        
        create_log = CRUDLog.objects.filter(action='CREATE').last()
        self.assertIsNotNone(create_log)
        self.assertEqual(create_log.model_name, 'BonusType')
        self.assertEqual(create_log.user, self.user)
        self.assertEqual(create_log.changes['bonus_name'], 'Test Audit Bonus')
        
        # Read
        url = f'/api/service_payroll/bonus-types/{bonus_type_id}/fetch-bonus-type/'
        self.client.get(url)
        
        read_log = CRUDLog.objects.filter(action='READ').last()
        self.assertIsNotNone(read_log)
        self.assertEqual(read_log.record_id, str(bonus_type_id))
        
        # Update
        url = f'/api/service_payroll/bonus-types/{bonus_type_id}/update/'
        update_data = {
            'company': self.company.id,
            'bonus_name': 'Updated Audit Bonus',
            'bonus_code': 'AUDIT',
            'calculation_type': 'PERCENTAGE',
            'percentage': '15.00',
            'default_amount': ''
        }
        self.client.put(url, update_data, format='json')
        
        update_log = CRUDLog.objects.filter(action='UPDATE').last()
        self.assertIsNotNone(update_log)
        self.assertIn('bonus_name', update_log.changes)
        self.assertIn('calculation_type', update_log.changes)
        self.assertEqual(update_log.changes['bonus_name']['old'], 'Test Audit Bonus')
        self.assertEqual(update_log.changes['bonus_name']['new'], 'Updated Audit Bonus')
        
        # Toggle status
        url = f'/api/service_payroll/bonus-types/{bonus_type_id}/toggle-active/'
        self.client.patch(url)

        toggle_log = CRUDLog.objects.filter(
            action='UPDATE',
            changes__has_key='is_active'
        ).last()
        self.assertIsNotNone(toggle_log)
        self.assertIn('is_active', toggle_log.changes)
        
        # Delete
        url = f'/api/service_payroll/bonus-types/{bonus_type_id}/delete/'
        self.client.delete(url)
        
        delete_log = CRUDLog.objects.filter(action='DELETE').last()
        self.assertIsNotNone(delete_log)
        self.assertEqual(delete_log.changes['bonus_name'], 'Updated Audit Bonus')
    
    def test_bonus_record_approval_audit_trail(self):
        """Test audit trail for bonus record approval workflow"""
        # Create bonus record
        bonus_record = BonusRecord.objects.create(
            employee=self.employee,
            bonus_type=self.bonus_type,
            bonus_amount=Decimal('2000.00'),
            bonus_date=date.today(),
            status='PENDING'
        )
        CRUDLog.objects.all().delete()  # Clear setup logs
        
        # Approve
        url = f'/api/service_payroll/bonus-records/{bonus_record.id}/approve/'
        self.client.patch(url, {'remarks': 'Test approval'})
        
        approve_log = CRUDLog.objects.filter(action='UPDATE').last()
        self.assertIsNotNone(approve_log)
        self.assertEqual(approve_log.changes['action'], 'APPROVED')
        self.assertEqual(approve_log.changes['status']['old'], 'PENDING')
        self.assertEqual(approve_log.changes['status']['new'], 'APPROVED')
        
        # Mark as paid
        url = f'/api/service_payroll/bonus-records/{bonus_record.id}/mark-as-paid/'
        self.client.patch(url)

        paid_log = CRUDLog.objects.filter(
            action='UPDATE',
            changes__action='MARKED_AS_PAID'
        ).last()
        self.assertIsNotNone(paid_log)
        self.assertEqual(paid_log.changes['action'], 'MARKED_AS_PAID')
        self.assertEqual(paid_log.changes['status']['old'], 'APPROVED')
        self.assertEqual(paid_log.changes['status']['new'], 'PAID')
    
    def test_audit_log_metadata(self):
        """Test that audit logs capture metadata correctly"""
        url = '/api/service_payroll/bonus-types/fetch-all/'
        self.client.get(url, HTTP_USER_AGENT='TestUserAgent/1.0')
        
        log = CRUDLog.objects.last()
        self.assertIsNotNone(log.ip_address)
        self.assertEqual(log.user_agent, 'TestUserAgent/1.0')
        self.assertIsNotNone(log.timestamp)
        self.assertEqual(log.user, self.user)


class BonusBusinessLogicTestCase(BaseAPITestCase):
    """Test cases for business logic validation"""
    
    def test_bonus_record_status_transitions(self):
        """Test valid and invalid bonus record status transitions"""
        bonus_record = BonusRecord.objects.create(
            employee=self.employee,
            bonus_type=self.bonus_type,
            bonus_amount=Decimal('1000.00'),
            bonus_date=date.today(),
            status='PENDING'
        )
        
        # Valid transition: PENDING -> APPROVED
        url = f'/api/service_payroll/bonus-records/{bonus_record.id}/update/'
        response = self.client.put(url, {
            'employee': self.employee.employee_id,
            'bonus_type': self.bonus_type.id,
            'bonus_amount': '1000.00',
            'bonus_date': date.today().isoformat(),
            'status': 'APPROVED'
        })
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Invalid transition: APPROVED -> PENDING
        response = self.client.put(url, {
            'employee': self.employee.employee_id,
            'bonus_type': self.bonus_type.id,
            'bonus_amount': '1000.00',
            'bonus_date': date.today().isoformat(),
            'status': 'PENDING'
        })
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        # The rule is broader than a status-transition table: once a record is APPROVED,
        # PAID or REJECTED it is closed to edits of any kind, status included.
        self.assertIn('Cannot update bonus record that has been paid, approved, or rejected',
                      str(response.data))
    
    def test_company_consistency_validation(self):
        """Test that all related entities belong to the same company"""
        # Create pay period for different company
        other_pay_period = PayPeriod.objects.create(
            company=self.company2,
            period_name='Other Period',
            start_date=date(2025, 1, 1),
            end_date=date(2025, 1, 31),
            payment_date=date(2025, 2, 5),
            status='OPEN'
        )
        
        url = '/api/service_payroll/bonus-records/create/'
        response = self.client.post(url, {
            'employee': self.employee.employee_id,  # Belongs to self.company
            'bonus_type': self.bonus_type.id,  # Belongs to self.company
            'pay_period': other_pay_period.id,  # Belongs to self.company2
            'bonus_amount': '1000.00',
            'bonus_date': date.today().isoformat(),
            'status': 'PENDING'
        })
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Pay period must belong to the same company', str(response.data))
    
    def test_amount_validation(self):
        """Test bonus amount validation rules"""
        test_cases = [
            ('-100.00', 'negative amount'),
            ('0.00', 'zero amount'),
            ('0', 'zero amount integer'),
        ]
        
        url = '/api/service_payroll/bonus-records/create/'
        
        for amount, description in test_cases:
            with self.subTest(amount=amount, description=description):
                response = self.client.post(url, {
                    'employee': self.employee.employee_id,
                    'bonus_type': self.bonus_type.id,
                    'bonus_amount': amount,
                    'bonus_date': date.today().isoformat(),
                    'status': 'PENDING'
                })
                self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_bonus_type_code_uniqueness(self):
        """Test bonus type code uniqueness within company"""
        # Same code in same company should fail
        url = '/api/service_payroll/bonus-types/create/'
        response = self.client.post(url, {
            'company': self.company.id,
            'bonus_name': 'Another Annual Bonus',
            'bonus_code': 'ANNUAL',  # Already exists
            'calculation_type': 'FIXED',
            'default_amount': '3000.00'
        })
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        
        # Same code in different company should succeed
        response = self.client.post(url, {
            'company': self.company2.id,
            'bonus_name': 'Annual Bonus for Company 2',
            'bonus_code': 'ANNUAL',  # Same code but different company
            'calculation_type': 'FIXED',
            'default_amount': '3000.00'
        })
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)


class BonusErrorHandlingTestCase(BaseAPITestCase):
    """Test cases for error handling scenarios"""
    
    def test_malformed_json_request(self):
        """Test handling of malformed JSON requests"""
        url = '/api/service_payroll/bonus-types/create/'
        
        # Send malformed JSON
        response = self.client.post(
            url,
            'invalid json data',
            content_type='application/json'
        )
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_missing_required_fields(self):
        """Test handling of missing required fields"""
        url = '/api/service_payroll/bonus-types/create/'
        
        # Missing bonus_name
        response = self.client.post(url, {
            'company': self.company.id,
            'bonus_code': 'MISSING',
            'calculation_type': 'FIXED',
            'default_amount': '1000.00'
        })
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('bonus_name', response.data)
    
    def test_invalid_foreign_key_references(self):
        """Test handling of invalid foreign key references"""
        url = '/api/service_payroll/bonus-records/create/'
        
        # Invalid employee ID
        response = self.client.post(url, {
            'employee': 99999,  # Non-existent
            'bonus_type': self.bonus_type.id,
            'bonus_amount': '1000.00',
            'bonus_date': date.today().isoformat(),
            'status': 'PENDING'
        })
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_method_not_allowed(self):
        """Test handling of unsupported HTTP methods"""
        url = '/api/service_payroll/bonus-types/fetch-all/'
        
        # POST not allowed on fetch-all endpoint
        response = self.client.post(url, {})
        
        self.assertEqual(response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)
    
    def test_server_error_handling(self):
        """Test handling of server errors"""
        # Mock a database error during bonus creation
        with patch('service_payroll.models.BonusRecord.save') as mock_save:
            mock_save.side_effect = Exception('Database connection error')
            
            url = '/api/service_payroll/bonus-records/create/'
            response = self.client.post(url, {
                'employee': self.employee.employee_id,
                'bonus_type': self.bonus_type.id,
                'bonus_amount': '1000.00',
                'bonus_date': date.today().isoformat(),
                'status': 'PENDING'
            })
            
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
            self.assertIn('error', response.data)


class BonusPerformanceTestCase(BaseAPITestCase):
    """Test cases for performance and optimization"""
    
    def test_bulk_data_handling(self):
        """Test handling of bulk data operations"""
        # Create multiple bonus records
        bonus_records = []
        for i in range(50):
            record = BonusRecord.objects.create(
                employee=self.employee,
                bonus_type=self.bonus_type,
                bonus_amount=Decimal(str(1000 + i)),
                bonus_date=date.today() - timedelta(days=i),
                status='PENDING'
            )
            bonus_records.append(record)
        
        # Test fetching all records
        url = '/api/service_payroll/bonus-records/fetch-all/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 50)
    
    def test_query_optimization(self):
        """The record count must not drive the query count."""
        # A fixed budget (this asserted 2) can never hold: authentication, the superuser
        # company and location lookups, the record query and the audit-log insert already
        # cost more than that before a single row is serialized. What select_related is
        # actually there to guarantee is that the count does not *grow* with the rows —
        # so that is what this measures, by reading the same endpoint at two sizes.
        url = '/api/service_payroll/bonus-records/fetch-all/'

        def read_and_count(expected_rows):
            with CaptureQueriesContext(connection) as captured:
                response = self.client.get(url)
                for record in response.data:
                    _ = record['employee_name']
                    _ = record['bonus_type_name']
                    _ = record['company_name']
                    _ = record['pay_period_name']
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertEqual(len(response.data), expected_rows)
            return len(captured)

        def add_record(amount):
            BonusRecord.objects.create(
                employee=self.employee,
                bonus_type=self.bonus_type,
                pay_period=self.pay_period,
                bonus_amount=Decimal(amount),
                bonus_date=date.today(),
                status='PENDING'
            )

        add_record('1000.00')
        one_record = read_and_count(expected_rows=1)

        for amount in ('1100.00', '1200.00', '1300.00', '1400.00'):
            add_record(amount)
        five_records = read_and_count(expected_rows=5)

        self.assertEqual(one_record, five_records,
                         'query count grew with the number of records — an N+1 crept back in')


class BonusIntegrationTestCase(TransactionTestCase):
    """Integration test cases for bonus management system"""
    
    def setUp(self):
        self.client = APIClient()
        self.user = User.objects.create_superuser(
            username='integration_user',
            password='testpass123',
            email='integration@example.com'
        )
        self.client.force_authenticate(user=self.user)
        
        # Set up complete company structure
        self.company = Company.objects.create(
            name='Integration Test Company',
            short_name='ITC',
            company_type='LLC',
            email='integration@company.com',
            status='ACTIVE'
        )
        
        self.location = CompanyLocation.objects.create(
            company=self.company,
            name='Main Office',
            location_type='HQ',
            location_id_prefix=100,
            address_line1='123 Integration St',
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
        
        self.employee = EmployeeBasicInformation.objects.create(
            employee_id='ITC-100-001',
            employee_first_name='Integration',
            employee_last_name='User',
            employee_company=self.company,
            employee_working_location=self.location,
            employee_department=self.department,
            employee_designation=self.designation,
            employee_joining_date=date.today() - timedelta(days=365)
        )
        
        self.approver = EmployeeBasicInformation.objects.create(
            employee_id='ITC-100-002',
            employee_first_name='Manager',
            employee_last_name='User',
            employee_company=self.company,
            employee_working_location=self.location,
            employee_department=self.department,
            employee_designation=self.designation,
            employee_joining_date=date.today() - timedelta(days=730)
        )
        
        self.user.employee_profile = self.approver
        self.user.save()
    
    def test_complete_bonus_workflow(self):
        """Test complete bonus workflow from creation to payment"""
        # Step 1: Create bonus type
        bonus_type_data = {
            'company': self.company.id,
            'bonus_name': 'Integration Test Bonus',
            'bonus_code': 'INTEGRATION',
            'calculation_type': 'FIXED',
            'default_amount': '5000.00',
            'is_taxable': True,
            'is_active': True,
            'description': 'Integration test bonus'
        }
        
        response = self.client.post(
            '/api/service_payroll/bonus-types/create/',
            bonus_type_data,
            format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        bonus_type_id = response.data['id']
        
        # Step 2: Create bonus record
        bonus_record_data = {
            'employee': self.employee.employee_id,
            'bonus_type': bonus_type_id,
            'bonus_amount': '3000.00',
            'bonus_date': date.today().isoformat(),
            'status': 'PENDING',
            'remarks': 'Integration test bonus record'
        }
        
        response = self.client.post(
            '/api/service_payroll/bonus-records/create/',
            bonus_record_data,
            format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        bonus_record_id = response.data['id']
        
        # Step 3: Approve bonus record
        response = self.client.patch(
            f'/api/service_payroll/bonus-records/{bonus_record_id}/approve/',
            {'remarks': 'Approved in integration test'},
            format='json'
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'APPROVED')
        
        # Step 4: Mark as paid
        response = self.client.patch(
            f'/api/service_payroll/bonus-records/{bonus_record_id}/mark-as-paid/'
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'PAID')
        
        # Step 5: Verify final state
        response = self.client.get(
            f'/api/service_payroll/bonus-records/{bonus_record_id}/fetch-bonus-record/'
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'PAID')
        self.assertEqual(response.data['approved_by_name'], 'Manager User')
        
        # Step 6: Verify audit trail
        logs = CRUDLog.objects.filter(
            model_name__in=['BonusType', 'BonusRecord']
        ).order_by('timestamp')
        
        # Should have logs for: create bonus type, create bonus record, approve, mark as paid
        self.assertGreaterEqual(logs.count(), 4)
        
        # Verify log sequence
        log_actions = [log.action for log in logs]
        self.assertIn('CREATE', log_actions)  # Bonus type creation
        self.assertIn('CREATE', log_actions)  # Bonus record creation
        
        update_logs = logs.filter(action='UPDATE')
        self.assertGreaterEqual(update_logs.count(), 2)  # Approve and mark as paid
    
    def test_error_rollback_behavior(self):
        """Test that errors properly rollback transactions"""
        # Create bonus type
        bonus_type = BonusType.objects.create(
            company=self.company,
            bonus_name='Rollback Test Bonus',
            bonus_code='ROLLBACK',
            calculation_type='FIXED',
            default_amount=Decimal('1000.00')
        )
        
        initial_record_count = BonusRecord.objects.count()
        
        # Try to create bonus record with invalid data that should fail
        # This simulates a scenario where some validation fails after partial processing
        invalid_data = {
            'employee': self.employee.employee_id,
            'bonus_type': bonus_type.id,
            'bonus_amount': '-1000.00',  # Invalid negative amount
            'bonus_date': date.today().isoformat(),
            'status': 'PENDING'
        }
        
        response = self.client.post(
            '/api/service_payroll/bonus-records/create/',
            invalid_data,
            format='json'
        )
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        
        # Verify no partial data was saved
        final_record_count = BonusRecord.objects.count()
        self.assertEqual(initial_record_count, final_record_count)