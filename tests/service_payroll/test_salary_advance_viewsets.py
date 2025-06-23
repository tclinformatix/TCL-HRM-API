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
        self.user = User.objects.create_user(
            username='testuser',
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
            department=self.department,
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
    """Test cases for SalaryAdvanceViewSet"""

    def test_fetch_all_advances(self):
        """Test fetching all salary advances"""
        # Create test advances
        SalaryAdvance.objects.create(
            employee=self.employee,
            advance_amount=Decimal('5000.00'),
            advance_date=date.today(),
            recovery_start_period=self.next_period,
            recovery_installments=2,
            reason='Emergency'
        )

        url = '/api/service_payroll/salary-advances/fetch-all/'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['employee_id'], 'EMP001')

        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'READ')
        self.assertEqual(log.model_name, 'SalaryAdvance')
        self.assertEqual(log.user, self.user)

    def test_fetch_all_with_filters(self):
        """Test fetching advances with filters"""
        # Create advances with different statuses
        advance1 = SalaryAdvance.objects.create(
            employee=self.employee,
            advance_amount=Decimal('3000.00'),
            advance_date=date.today(),
            recovery_start_period=self.next_period,
            recovery_installments=1,
            status='PENDING'
        )

        advance2 = SalaryAdvance.objects.create(
            employee=self.employee,
            advance_amount=Decimal('2000.00'),
            advance_date=date.today() - timedelta(days=10),
            recovery_start_period=self.next_period,
            recovery_installments=1,
            status='APPROVED'
        )

        # Test status filter
        url = '/api/service_payroll/salary-advances/fetch-all/?status=PENDING'
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['status'], 'PENDING')

        # Test employee filter
        url = f'/api/service_payroll/salary-advances/fetch-all/?employee_id={self.employee.employee_id}'
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 2)

    def test_fetch_single_advance(self):
        """Test fetching a single salary advance"""
        advance = SalaryAdvance.objects.create(
            employee=self.employee,
            advance_amount=Decimal('5000.00'),
            advance_date=date.today(),
            recovery_start_period=self.next_period,
            recovery_installments=2
        )

        url = f'/api/service_payroll/salary-advances/{advance.id}/fetch-advance/'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['advance_amount'], '5000.00')
        self.assertEqual(response.data['employee_full_name'], 'John Doe')

        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'READ')
        self.assertEqual(log.record_id, str(advance.id))

    def test_fetch_by_employee(self):
        """Test fetching advances by employee"""
        SalaryAdvance.objects.create(
            employee=self.employee,
            advance_amount=Decimal('3000.00'),
            advance_date=date.today(),
            recovery_start_period=self.next_period,
            recovery_installments=1
        )

        url = f'/api/service_payroll/salary-advances/fetch-by-employee/?employee_id={self.employee.employee_id}'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['employee_id'], self.employee.employee_id)

    def test_fetch_by_employee_missing_param(self):
        """Test fetching by employee without employee_id parameter"""
        url = '/api/service_payroll/salary-advances/fetch-by-employee/'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('employee_id parameter is required', response.data['error'])

    def test_create_advance(self):
        """Test creating a new salary advance"""
        url = '/api/service_payroll/salary-advances/create/'
        data = {
            'employee': self.employee.pk,
            'advance_amount': '5000.00',
            'advance_date': date(2025, 1, 15).isoformat(),  # Use a date before the recovery period
            'recovery_start_period': self.next_period.pk,
            'recovery_installments': 2,
            'reason': 'Medical emergency'
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['advance_amount'], '5000.00')
        self.assertEqual(response.data['installment_amount'], '2500.00')
        self.assertEqual(response.data['remaining_balance'], '5000.00')

        # Verify in database
        advance = SalaryAdvance.objects.get(employee=self.employee)
        self.assertEqual(advance.advance_amount, Decimal('5000.00'))
        self.assertEqual(advance.status, 'PENDING')

        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'CREATE')
        self.assertEqual(log.model_name, 'SalaryAdvance')

    def test_create_advance_with_pending_advance(self):
        """Test creating advance when employee has pending advance"""
        # Create existing pending advance
        SalaryAdvance.objects.create(
            employee=self.employee,
            advance_amount=Decimal('3000.00'),
            advance_date=date(2025, 1, 10),  # Use a valid date before recovery period
            recovery_start_period=self.next_period,
            recovery_installments=1,
            status='PENDING'
        )

        url = '/api/service_payroll/salary-advances/create/'
        data = {
            'employee': self.employee.pk,
            'advance_amount': '2000.00',
            'advance_date': date(2025, 1, 15).isoformat(),  # Use a valid date before recovery period
            'recovery_start_period': self.next_period.pk,
            'recovery_installments': 1
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('pending salary advances', response.data['error'])

    def test_create_advance_invalid_data(self):
        """Test creating advance with invalid data"""
        url = '/api/service_payroll/salary-advances/create/'
        data = {
            'employee': self.employee.pk,
            'advance_amount': '-1000.00',  # Negative amount
            'advance_date': (date.today() + timedelta(days=30)).isoformat(),  # Future date
            'recovery_start_period': self.next_period.pk,
            'recovery_installments': 0  # Invalid installments
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('advance_amount', response.data)
        self.assertIn('advance_date', response.data)
        self.assertIn('recovery_installments', response.data)

    def test_update_advance(self):
        """Test updating a salary advance"""
        advance = SalaryAdvance.objects.create(
            employee=self.employee,
            advance_amount=Decimal('5000.00'),
            advance_date=date.today(),
            recovery_start_period=self.next_period,
            recovery_installments=2,
            status='PENDING'
        )

        url = f'/api/service_payroll/salary-advances/{advance.id}/update/'
        data = {
            'advance_amount': '6000.00',
            'recovery_installments': 3,
            'reason': 'Updated reason'
        }

        response = self.client.put(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['advance_amount'], '6000.00')
        self.assertEqual(response.data['installment_amount'], '2000.00')

        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'UPDATE')
        self.assertIn('advance_amount', log.changes)

    def test_update_advance_invalid_status(self):
        """Test updating advance with invalid status"""
        advance = SalaryAdvance.objects.create(
            employee=self.employee,
            advance_amount=Decimal('5000.00'),
            advance_date=date.today(),
            recovery_start_period=self.next_period,
            recovery_installments=2,
            status='PAID'  # Cannot update paid advances
        )

        url = f'/api/service_payroll/salary-advances/{advance.id}/update/'
        data = {'advance_amount': '6000.00'}

        response = self.client.put(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("Cannot update advance with status 'PAID'", response.data['error'])

    def test_delete_advance(self):
        """Test deleting a salary advance"""
        advance = SalaryAdvance.objects.create(
            employee=self.employee,
            advance_amount=Decimal('5000.00'),
            advance_date=date.today(),
            recovery_start_period=self.next_period,
            recovery_installments=2,
            status='PENDING'
        )

        advance_id = advance.id
        url = f'/api/service_payroll/salary-advances/{advance_id}/delete/'

        response = self.client.delete(url)

        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)

        # Verify deletion
        self.assertFalse(SalaryAdvance.objects.filter(id=advance_id).exists())

        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'DELETE')
        self.assertEqual(log.record_id, str(advance_id))

    def test_delete_advance_invalid_status(self):
        """Test deleting advance with non-pending status"""
        advance = SalaryAdvance.objects.create(
            employee=self.employee,
            advance_amount=Decimal('5000.00'),
            advance_date=date.today(),
            recovery_start_period=self.next_period,
            recovery_installments=2,
            status='APPROVED'
        )

        url = f'/api/service_payroll/salary-advances/{advance.id}/delete/'
        response = self.client.delete(url)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Only pending advances can be deleted', response.data['error'])

    def test_approve_advance(self):
        """Test approving a salary advance"""
        advance = SalaryAdvance.objects.create(
            employee=self.employee,
            advance_amount=Decimal('5000.00'),
            advance_date=date.today(),
            recovery_start_period=self.next_period,
            recovery_installments=2,
            status='PENDING'
        )

        url = f'/api/service_payroll/salary-advances/{advance.id}/approve/'
        data = {
            'approved_by': self.approver.pk,
            'remarks': 'Approved for emergency medical expenses'
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'APPROVED')
        self.assertEqual(response.data['approved_by'], self.approver.pk)
        self.assertIsNotNone(response.data['approved_at'])

        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'UPDATE')
        self.assertIn('status', log.changes)

    def test_approve_advance_invalid_status(self):
        """Test approving advance with non-pending status"""
        advance = SalaryAdvance.objects.create(
            employee=self.employee,
            advance_amount=Decimal('5000.00'),
            advance_date=date.today(),
            recovery_start_period=self.next_period,
            recovery_installments=2,
            status='APPROVED'
        )

        url = f'/api/service_payroll/salary-advances/{advance.id}/approve/'
        data = {'approved_by': self.approver.pk}

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn("Cannot approve advance with status 'APPROVED'", response.data['error'])

    def test_reject_advance(self):
        """Test rejecting a salary advance"""
        advance = SalaryAdvance.objects.create(
            employee=self.employee,
            advance_amount=Decimal('5000.00'),
            advance_date=date.today(),
            recovery_start_period=self.next_period,
            recovery_installments=2,
            status='PENDING'
        )

        url = f'/api/service_payroll/salary-advances/{advance.id}/reject/'
        data = {
            'approved_by': self.approver.pk,
            'remarks': 'Insufficient documentation'
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'REJECTED')

        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'UPDATE')

    def test_mark_paid(self):
        """Test marking advance as paid"""
        advance = SalaryAdvance.objects.create(
            employee=self.employee,
            advance_amount=Decimal('5000.00'),
            advance_date=date.today(),
            recovery_start_period=self.next_period,
            recovery_installments=2,
            status='APPROVED'
        )

        url = f'/api/service_payroll/salary-advances/{advance.id}/mark-paid/'

        response = self.client.post(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'PAID')

        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'UPDATE')

    def test_mark_paid_invalid_status(self):
        """Test marking advance as paid with invalid status"""
        advance = SalaryAdvance.objects.create(
            employee=self.employee,
            advance_amount=Decimal('5000.00'),
            advance_date=date.today(),
            recovery_start_period=self.next_period,
            recovery_installments=2,
            status='PENDING'
        )

        url = f'/api/service_payroll/salary-advances/{advance.id}/mark-paid/'
        response = self.client.post(url)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Only approved advances can be marked as paid', response.data['error'])

    def test_record_recovery(self):
        """Test recording recovery of salary advance"""
        advance = SalaryAdvance.objects.create(
            employee=self.employee,
            advance_amount=Decimal('5000.00'),
            advance_date=date.today(),
            recovery_start_period=self.next_period,
            recovery_installments=2,
            status='PAID',
            total_recovered=Decimal('0.00'),
            remaining_balance=Decimal('5000.00')
        )

        url = f'/api/service_payroll/salary-advances/{advance.id}/record-recovery/'
        data = {
            'recovery_amount': '2500.00',
            'remarks': 'First installment recovered'
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['total_recovered'], '2500.00')
        self.assertEqual(response.data['remaining_balance'], '2500.00')
        self.assertEqual(response.data['status'], 'PAID')  # Still paid, not fully recovered

        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'UPDATE')

    def test_record_full_recovery(self):
        """Test recording full recovery of salary advance"""
        advance = SalaryAdvance.objects.create(
            employee=self.employee,
            advance_amount=Decimal('5000.00'),
            advance_date=date.today(),
            recovery_start_period=self.next_period,
            recovery_installments=1,
            status='PAID',
            total_recovered=Decimal('0.00'),
            remaining_balance=Decimal('5000.00')
        )

        url = f'/api/service_payroll/salary-advances/{advance.id}/record-recovery/'
        data = {
            'recovery_amount': '5000.00',
            'remarks': 'Full amount recovered'
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['total_recovered'], '5000.00')
        self.assertEqual(response.data['remaining_balance'], '0.00')
        self.assertEqual(response.data['status'], 'RECOVERED')  # Status changed to recovered

    def test_record_recovery_invalid_amount(self):
        """Test recording recovery with invalid amount"""
        advance = SalaryAdvance.objects.create(
            employee=self.employee,
            advance_amount=Decimal('5000.00'),
            advance_date=date.today(),
            recovery_start_period=self.next_period,
            recovery_installments=2,
            status='PAID',
            total_recovered=Decimal('2000.00'),  # This makes remaining_balance = 3000.00
            remaining_balance=Decimal('3000.00')
        )

        url = f'/api/service_payroll/salary-advances/{advance.id}/record-recovery/'
        data = {
            'recovery_amount': '4000.00'  # More than remaining balance
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('cannot exceed remaining balance', response.data['recovery_amount'][0])

    def test_get_statistics(self):
        """Test getting salary advance statistics"""
        # Create test data
        SalaryAdvance.objects.create(
            employee=self.employee,
            advance_amount=Decimal('5000.00'),
            advance_date=date.today(),
            recovery_start_period=self.next_period,
            recovery_installments=2,
            status='PENDING'
        )

        SalaryAdvance.objects.create(
            employee=self.employee,
            advance_amount=Decimal('3000.00'),
            advance_date=date.today(),
            recovery_start_period=self.next_period,
            recovery_installments=1,
            status='APPROVED'
        )

        url = '/api/service_payroll/salary-advances/statistics/'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['total_advances'], 2)
        self.assertEqual(response.data['status_breakdown']['pending'], 1)
        self.assertEqual(response.data['status_breakdown']['approved'], 1)
        self.assertEqual(response.data['financial_summary']['total_advance_amount'], 8000.00)

        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'READ')
        self.assertEqual(log.record_id, 'statistics')

    def test_pending_recoveries(self):
        """Test getting advances with pending recoveries"""
        # Create advance with pending recovery
        SalaryAdvance.objects.create(
            employee=self.employee,
            advance_amount=Decimal('5000.00'),
            advance_date=date.today(),
            recovery_start_period=self.next_period,
            recovery_installments=2,
            status='PAID',
            total_recovered=Decimal('2500.00'),
            remaining_balance=Decimal('2500.00')
        )

        # Create fully recovered advance
        SalaryAdvance.objects.create(
            employee=self.employee,
            advance_amount=Decimal('3000.00'),
            advance_date=date.today(),
            recovery_start_period=self.next_period,
            recovery_installments=1,
            status='RECOVERED',
            total_recovered=Decimal('3000.00'),
            remaining_balance=Decimal('0.00')
        )

        url = '/api/service_payroll/salary-advances/pending-recoveries/'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)  # Only one with pending recovery
        self.assertEqual(response.data[0]['status'], 'PAID')

        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'READ')
        self.assertEqual(log.record_id, 'pending_recoveries')

    def test_unauthenticated_access(self):
        """Test unauthenticated access to endpoints"""
        self.client.logout()

        url = '/api/service_payroll/salary-advances/fetch-all/'
        response = self.client.get(url)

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
        self.assertEqual(advance.status, 'PENDING')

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