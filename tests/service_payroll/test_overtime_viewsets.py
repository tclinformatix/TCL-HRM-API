from django.test import TestCase
from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase
from rest_framework import status
from django.utils import timezone
from decimal import Decimal
from datetime import date, timedelta
from audit.models import CRUDLog
from service_payroll.models import OvertimeType, OvertimeRecord, PayPeriod
from business_company.models import Company, CompanyLocation, CompanyDepartment
from employee.models import EmployeeBasicInformation

User = get_user_model()


class BaseOvertimeTestCase(APITestCase):
    """Base test case with common setup for overtime tests"""
    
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
        
        # Create test employee
        self.employee = EmployeeBasicInformation.objects.create(
            employee_id='TC001',
            employee_first_name='John',
            employee_last_name='Doe',
            employee_company=self.company,
            employee_working_location=self.location,
            employee_department=self.department,
            employee_joining_date=date.today() - timedelta(days=30)
        )
        
        # Create test pay period
        self.pay_period = PayPeriod.objects.create(
            company=self.company,
            period_name='January 2025',
            start_date=date(2025, 1, 1),
            end_date=date(2025, 1, 31),
            payment_date=date(2025, 2, 5)
        )
        
        # Create test overtime type
        self.overtime_type = OvertimeType.objects.create(
            company=self.company,
            overtime_name='Regular Overtime',
            overtime_code='REG_OT',
            calculation_type='HOURLY',
            rate_multiplier=Decimal('1.50'),
            is_active=True,
            description='Regular overtime work'
        )
        
        # Clear any existing audit logs from setup
        CRUDLog.objects.all().delete()


class OvertimeTypeViewSetTestCase(BaseOvertimeTestCase):
    """Test cases for OvertimeTypeViewSet"""
    
    def test_fetch_all_overtime_types(self):
        """Test fetching all overtime types"""
        url = '/api/service_payroll/overtime-types/fetch-all/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['overtime_name'], 'Regular Overtime')
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'READ')
        self.assertEqual(log.model_name, 'OvertimeType')
        self.assertEqual(log.user, self.user)
    
    def test_fetch_overtime_types_with_filters(self):
        """Test fetching overtime types with filters"""
        # Create another overtime type for different company
        other_company = Company.objects.create(
            name='Other Company',
            short_name='OC',
            company_type='LLC'
        )
        OvertimeType.objects.create(
            company=other_company,
            overtime_name='Other Overtime',
            overtime_code='OTHER_OT',
            calculation_type='DAILY',
            rate_multiplier=Decimal('2.00')
        )
        
        # Test company filter
        url = f'/api/service_payroll/overtime-types/fetch-all/?company_id={self.company.id}'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['company'], self.company.id)
        
        # Test search filter
        url = '/api/service_payroll/overtime-types/fetch-all/?search=Regular'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['overtime_name'], 'Regular Overtime')
    
    def test_fetch_single_overtime_type(self):
        """Test fetching a single overtime type"""
        url = f'/api/service_payroll/overtime-types/{self.overtime_type.id}/fetch-overtime-type/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['overtime_name'], 'Regular Overtime')
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'READ')
        self.assertEqual(log.record_id, str(self.overtime_type.id))
    
    def test_fetch_non_existent_overtime_type(self):
        """Test fetching non-existent overtime type"""
        url = '/api/service_payroll/overtime-types/999/fetch-overtime-type/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
    
    def test_create_overtime_type(self):
        """Test creating a new overtime type"""
        url = '/api/service_payroll/overtime-types/create/'
        data = {
            'company': self.company.id,
            'overtime_name': 'Holiday Overtime',
            'overtime_code': 'HOL_OT',
            'calculation_type': 'HOURLY',
            'rate_multiplier': '2.00',
            'is_active': True,
            'description': 'Holiday overtime work'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['overtime_name'], 'Holiday Overtime')
        
        # Verify in database
        self.assertTrue(OvertimeType.objects.filter(overtime_name='Holiday Overtime').exists())
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'CREATE')
        self.assertEqual(log.model_name, 'OvertimeType')
        self.assertEqual(log.changes['overtime_name'], 'Holiday Overtime')
    
    def test_create_duplicate_overtime_name(self):
        """A duplicate name in the same company is refused, and named as the name."""
        # `overtime_code` is read-only and derived from the name by
        # OvertimeType._generate_unique_overtime_code, so a duplicate *code* is not
        # something a caller can send — a duplicate name is. This case used to post a
        # duplicate code, which the serializer discarded, and then assert on the 400 that
        # never came.
        url = '/api/service_payroll/overtime-types/create/'
        data = {
            'company': self.company.id,
            'overtime_name': self.overtime_type.overtime_name,
            'calculation_type': 'HOURLY',
            'rate_multiplier': '1.75'
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('already exists for this company', str(response.data))

    def test_same_overtime_name_is_allowed_in_another_company(self):
        """Two companies may both run a 'Regular Overtime' type."""
        # The code generator only checks for collisions within a company, but the column
        # also carried a global `unique=True` — so the second company to use a name the
        # first had already used died on an unhandled IntegrityError.
        other_company = Company.objects.create(
            name='Second Company', short_name='SC', company_type='LLC',
            email='second@company.com', status='ACTIVE'
        )

        url = '/api/service_payroll/overtime-types/create/'
        payload = {
            'overtime_name': 'Night Shift Overtime',
            'calculation_type': 'HOURLY',
            'rate_multiplier': '1.50',
        }

        first = self.client.post(url, {**payload, 'company': self.company.id},
                                 format='json')
        second = self.client.post(url, {**payload, 'company': other_company.id},
                                  format='json')

        self.assertEqual(first.status_code, status.HTTP_201_CREATED)
        self.assertEqual(second.status_code, status.HTTP_201_CREATED)
        # Both companies get the same generated code — which is exactly what the stray
        # global unique constraint made impossible.
        self.assertEqual(first.data['overtime_code'], second.data['overtime_code'])


    def test_create_overtime_type_invalid_rate(self):
        """Test creating overtime type with invalid rate multiplier"""
        url = '/api/service_payroll/overtime-types/create/'
        data = {
            'company': self.company.id,
            'overtime_name': 'Invalid Overtime',
            'overtime_code': 'INV_OT',
            'calculation_type': 'HOURLY',
            'rate_multiplier': '0'  # Invalid rate
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('rate_multiplier', response.data)
    
    def test_update_overtime_type(self):
        """Test updating an overtime type"""
        url = f'/api/service_payroll/overtime-types/{self.overtime_type.id}/update/'
        data = {
            'company': self.company.id,
            'overtime_name': 'Updated Regular Overtime',
            'overtime_code': 'REG_OT',
            'calculation_type': 'HOURLY',
            'rate_multiplier': '1.75',
            'is_active': True,
            'description': 'Updated description'
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['overtime_name'], 'Updated Regular Overtime')
        self.assertEqual(response.data['rate_multiplier'], '1.75')
        
        # Verify in database
        self.overtime_type.refresh_from_db()
        self.assertEqual(self.overtime_type.overtime_name, 'Updated Regular Overtime')
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'UPDATE')
        self.assertEqual(log.changes['overtime_name']['old'], 'Regular Overtime')
        self.assertEqual(log.changes['overtime_name']['new'], 'Updated Regular Overtime')
    
    def test_delete_overtime_type(self):
        """Test deleting an overtime type"""
        overtime_type_id = self.overtime_type.id
        url = f'/api/service_payroll/overtime-types/{overtime_type_id}/delete/'
        
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        
        # Verify deletion
        self.assertFalse(OvertimeType.objects.filter(id=overtime_type_id).exists())
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'DELETE')
        self.assertEqual(log.record_id, str(overtime_type_id))
    
    def test_delete_overtime_type_with_records(self):
        """Test deleting overtime type that has associated records"""
        # Create an overtime record
        OvertimeRecord.objects.create(
            employee=self.employee,
            overtime_type=self.overtime_type,
            pay_period=self.pay_period,
            overtime_date=date.today(),
            hours_worked=Decimal('2.0'),
            hourly_rate=Decimal('25.00')
        )
        
        url = f'/api/service_payroll/overtime-types/{self.overtime_type.id}/delete/'
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Cannot delete overtime type', response.data['error'])
    
    def test_toggle_active_status(self):
        """Test toggling active status of overtime type"""
        url = f'/api/service_payroll/overtime-types/{self.overtime_type.id}/toggle-active/'
        
        response = self.client.patch(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(response.data['is_active'])
        
        # Verify in database
        self.overtime_type.refresh_from_db()
        self.assertFalse(self.overtime_type.is_active)
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'UPDATE')
        self.assertEqual(log.changes['is_active']['old'], True)
        self.assertEqual(log.changes['is_active']['new'], False)


class OvertimeRecordViewSetTestCase(BaseOvertimeTestCase):
    """Test cases for OvertimeRecordViewSet"""
    
    def setUp(self):
        super().setUp()
        self.overtime_record = OvertimeRecord.objects.create(
            employee=self.employee,
            overtime_type=self.overtime_type,
            pay_period=self.pay_period,
            overtime_date=date(2025, 1, 15),
            hours_worked=Decimal('3.0'),
            hourly_rate=Decimal('20.00'),
            status='PENDING',
            remarks='Test overtime work'
        )
        # Clear audit logs after setup
        CRUDLog.objects.all().delete()
    
    def test_fetch_all_overtime_records(self):
        """Test fetching all overtime records"""
        url = '/api/service_payroll/overtime-records/fetch-all/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['employee_id_display'], 'TC001')
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'READ')
        self.assertEqual(log.model_name, 'OvertimeRecord')
    
    def test_fetch_overtime_records_with_filters(self):
        """Test fetching overtime records with various filters"""
        # Test employee filter
        url = f'/api/service_payroll/overtime-records/fetch-all/?employee_id={self.employee.employee_id}'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        
        # Test status filter
        url = '/api/service_payroll/overtime-records/fetch-all/?status=PENDING'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        
        # Test date range filter
        url = '/api/service_payroll/overtime-records/fetch-all/?start_date=2025-01-01&end_date=2025-01-31'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
    
    def test_fetch_single_overtime_record(self):
        """Test fetching a single overtime record"""
        url = f'/api/service_payroll/overtime-records/{self.overtime_record.id}/fetch-overtime-record/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['hours_worked'], '3.00')
        self.assertEqual(response.data['status'], 'PENDING')
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'READ')
        self.assertEqual(log.record_id, str(self.overtime_record.id))
    
    def test_create_overtime_record(self):
        """Test creating a new overtime record"""
        url = '/api/service_payroll/overtime-records/create/'
        data = {
            'employee': self.employee.employee_id,
            'overtime_type': self.overtime_type.id,
            'pay_period': self.pay_period.id,
            'overtime_date': '2025-01-20',
            'hours_worked': '4.0',
            'hourly_rate': '25.00',
            'status': 'PENDING',
            'remarks': 'Additional overtime work'
        }
        
        response = self.client.post(url, data, format='json')
        
        # Debug: Print response if there's an error
        if response.status_code != status.HTTP_201_CREATED:
            print(f"Response status: {response.status_code}")
            print(f"Response data: {response.data}")
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['hours_worked'], '4.00')
        
        # Verify calculation
        record = OvertimeRecord.objects.get(pk=response.data['id'])
        expected_total = Decimal('4.0') * Decimal('25.00') * Decimal('1.50')
        self.assertEqual(record.total_amount, expected_total)
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'CREATE')
        self.assertEqual(log.model_name, 'OvertimeRecord')
    
    def test_create_overtime_record_validation_errors(self):
        """Test creating overtime record with validation errors"""
        url = '/api/service_payroll/overtime-records/create/'
        
        # Test date outside pay period
        data = {
            'employee': self.employee.pk,  # Changed from self.employee.employee_id
            'overtime_type': self.overtime_type.id,
            'pay_period': self.pay_period.id,
            'overtime_date': '2025-02-15',  # Outside pay period
            'hours_worked': '2.0',
            'hourly_rate': '20.00'
        }
        
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('overtime_date', response.data)
        
        # Test invalid hours
        data['overtime_date'] = '2025-01-15'
        data['hours_worked'] = '0'  # Invalid hours
        
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('hours_worked', response.data)
    
    def test_update_overtime_record(self):
        """Test updating an overtime record"""
        url = f'/api/service_payroll/overtime-records/{self.overtime_record.id}/update/'
        data = {
            'employee': self.employee.pk,  # Changed from self.employee.employee_id
            'overtime_type': self.overtime_type.id,
            'pay_period': self.pay_period.id,
            'overtime_date': '2025-01-15',
            'hours_worked': '5.0',  # Updated hours
            'hourly_rate': '22.00',  # Updated rate
            'status': 'PENDING',
            'remarks': 'Updated overtime work'
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['hours_worked'], '5.00')
        self.assertEqual(response.data['hourly_rate'], '22.00')
        
        # Verify calculation update
        self.overtime_record.refresh_from_db()
        expected_total = Decimal('5.0') * Decimal('22.00') * Decimal('1.50')
        self.assertEqual(self.overtime_record.total_amount, expected_total)
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'UPDATE')
        self.assertIn('hours_worked', log.changes)
    
    def test_update_paid_overtime_record(self):
        """Test updating a paid overtime record (should fail)"""
        self.overtime_record.status = 'PAID'
        self.overtime_record.save()
        
        url = f'/api/service_payroll/overtime-records/{self.overtime_record.id}/update/'
        data = {
            'employee': self.employee.pk,  # Changed from self.employee.employee_id
            'overtime_type': self.overtime_type.id,
            'pay_period': self.pay_period.id,
            'overtime_date': '2025-01-15',
            'hours_worked': '4.0',
            'hourly_rate': '20.00',
            'status': 'PAID'
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Cannot update paid overtime', response.data['error'])
           
    def test_delete_overtime_record(self):
        """Test deleting an overtime record"""
        overtime_record_id = self.overtime_record.id
        url = f'/api/service_payroll/overtime-records/{overtime_record_id}/delete/'
        
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        
        # Verify deletion
        self.assertFalse(OvertimeRecord.objects.filter(id=overtime_record_id).exists())
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'DELETE')
        self.assertEqual(log.record_id, str(overtime_record_id))
    
    def test_delete_approved_overtime_record(self):
        """Test deleting an approved overtime record (should fail)"""
        self.overtime_record.status = 'APPROVED'
        self.overtime_record.save()
        
        url = f'/api/service_payroll/overtime-records/{self.overtime_record.id}/delete/'
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Cannot delete approved', response.data['error'])
    
    def test_approve_overtime_record(self):
        """Test approving an overtime record"""
        # Create employee profile for user to act as approver
        approver = EmployeeBasicInformation.objects.create(
            employee_id='TC002',
            employee_first_name='Jane',
            employee_last_name='Manager',
            employee_company=self.company,
            employee_working_location=self.location,
            employee_department=self.department,
            employee_joining_date=date.today() - timedelta(days=60)
        )
        self.user.employee_profile = approver
        self.user.save()
        
        url = f'/api/service_payroll/overtime-records/{self.overtime_record.id}/approve/'
        data = {
            'status': 'APPROVED',
            'remarks': 'Approved by manager'
        }
        
        response = self.client.patch(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'APPROVED')
        self.assertIsNotNone(response.data['approved_at'])
        
        # Verify in database
        self.overtime_record.refresh_from_db()
        self.assertEqual(self.overtime_record.status, 'APPROVED')
        self.assertEqual(self.overtime_record.approved_by, approver)
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'UPDATE')
        self.assertIn('status', log.changes)
    
    def test_reject_overtime_record(self):
        """Test rejecting an overtime record"""
        url = f'/api/service_payroll/overtime-records/{self.overtime_record.id}/approve/'
        data = {
            'status': 'REJECTED',
            'remarks': 'Not authorized'
        }
        
        response = self.client.patch(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'REJECTED')
        
        # Verify in database
        self.overtime_record.refresh_from_db()
        self.assertEqual(self.overtime_record.status, 'REJECTED')
    
    def test_approve_non_pending_record(self):
        """Test approving a non-pending record (should fail)"""
        self.overtime_record.status = 'APPROVED'
        self.overtime_record.save()
        
        url = f'/api/service_payroll/overtime-records/{self.overtime_record.id}/approve/'
        data = {
            'status': 'APPROVED',
            'remarks': 'Already approved'
        }
        
        response = self.client.patch(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Only pending overtime', response.data['error'])
    
    def test_pending_approvals(self):
        """Test fetching pending approval records"""
        # Create another pending record
        OvertimeRecord.objects.create(
            employee=self.employee,
            overtime_type=self.overtime_type,
            pay_period=self.pay_period,
            overtime_date=date(2025, 1, 20),
            hours_worked=Decimal('2.0'),
            hourly_rate=Decimal('20.00'),
            status='PENDING'
        )
        
        # Create an approved record (should not appear)
        OvertimeRecord.objects.create(
            employee=self.employee,
            overtime_type=self.overtime_type,
            pay_period=self.pay_period,
            overtime_date=date(2025, 1, 25),
            hours_worked=Decimal('1.0'),
            hourly_rate=Decimal('20.00'),
            status='APPROVED'
        )
        
        url = '/api/service_payroll/overtime-records/pending-approvals/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 2)  # Only pending records
        
        for record in response.data:
            self.assertEqual(record['status'], 'PENDING')
    
    def test_employee_overtime_summary(self):
        """Test employee overtime summary"""
        # Create additional records for summary
        OvertimeRecord.objects.create(
            employee=self.employee,
            overtime_type=self.overtime_type,
            pay_period=self.pay_period,
            overtime_date=date(2025, 1, 20),
            hours_worked=Decimal('2.0'),
            hourly_rate=Decimal('20.00'),
            status='APPROVED'
        )
        
        url = f'/api/service_payroll/overtime-records/employee-summary/?employee_id={self.employee.employee_id}'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['employee_id'], self.employee.employee_id)
        self.assertEqual(response.data['total_records'], 2)
        self.assertEqual(response.data['total_hours'], 5.0)  # 3.0 + 2.0
        self.assertEqual(response.data['status_breakdown']['pending'], 1)
        self.assertEqual(response.data['status_breakdown']['approved'], 1)
    
    def test_employee_overtime_summary_missing_employee(self):
        """Test employee summary without employee_id parameter"""
        url = '/api/service_payroll/overtime-records/employee-summary/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('employee_id parameter is required', response.data['error'])
    
    def test_unauthenticated_access(self):
        """Test unauthenticated access to endpoints"""
        self.client.logout()
        
        url = '/api/service_payroll/overtime-types/fetch-all/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        
        url = '/api/service_payroll/overtime-records/fetch-all/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)


class OvertimeModelTestCase(TestCase):
    """Test cases for Overtime models"""
    
    def setUp(self):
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
        
        self.department = CompanyDepartment.objects.create(
            company=self.company,
            location=self.location,
            name='Engineering'
        )
        
        self.employee = EmployeeBasicInformation.objects.create(
            employee_id='TC001',
            employee_first_name='John',
            employee_last_name='Doe',
            employee_company=self.company,
            employee_working_location=self.location,
            employee_department=self.department,
            employee_joining_date=date.today()
        )
        
        self.pay_period = PayPeriod.objects.create(
            company=self.company,
            period_name='January 2025',
            start_date=date(2025, 1, 1),
            end_date=date(2025, 1, 31),
            payment_date=date(2025, 2, 5)
        )
        
        self.overtime_type = OvertimeType.objects.create(
            company=self.company,
            overtime_name='Regular Overtime',
            overtime_code='REG_OT',
            calculation_type='HOURLY',
            rate_multiplier=Decimal('1.50')
        )
    
    def test_overtime_type_str(self):
        """Test OvertimeType string representation"""
        expected = f"{self.company.name} - {self.overtime_type.overtime_name}"
        self.assertEqual(str(self.overtime_type), expected)
    
    def test_overtime_record_str(self):
        """Test OvertimeRecord string representation"""
        record = OvertimeRecord.objects.create(
            employee=self.employee,
            overtime_type=self.overtime_type,
            pay_period=self.pay_period,
            overtime_date=date.today(),
            hours_worked=Decimal('3.0'),
            hourly_rate=Decimal('20.00')
        )
        
        expected = f"{self.employee.employee_id} - {self.overtime_type.overtime_name} - {record.overtime_date}"
        self.assertEqual(str(record), expected)
    
    def test_overtime_record_total_calculation(self):
        """Test automatic total amount calculation"""
        record = OvertimeRecord.objects.create(
            employee=self.employee,
            overtime_type=self.overtime_type,
            pay_period=self.pay_period,
            overtime_date=date.today(),
            hours_worked=Decimal('4.0'),
            hourly_rate=Decimal('25.00')
        )
        
        expected_total = Decimal('4.0') * Decimal('25.00') * Decimal('1.50')
        self.assertEqual(record.total_amount, expected_total)
    
    def test_overtime_type_unique_constraint(self):
        """Test unique constraint on company and overtime_code"""
        with self.assertRaises(Exception):
            OvertimeType.objects.create(
                company=self.company,
                overtime_name='Another Overtime',
                overtime_code='REG_OT',  # Duplicate code
                calculation_type='DAILY',
                rate_multiplier=Decimal('2.00')
            )