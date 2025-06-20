from django.test import TestCase
from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase
from rest_framework import status
from decimal import Decimal
from datetime import date, timedelta
from audit.models import CRUDLog
from business_company.models import Company
from employee.models import EmployeeBasicInformation
from service_payroll.models import LoanType, EmployeeLoan, LoanRepayment, PayPeriod

User = get_user_model()


class BaseLoanAPITestCase(APITestCase):
    """Base test case with common setup for loan tests"""

    def setUp(self):
        # Create test user and authenticate
        self.user = User.objects.create_user(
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

        # Create test employee
        self.employee = EmployeeBasicInformation.objects.create(
            employee_id='TC001',
            employee_first_name='Test',
            employee_last_name='Employee',
            employee_company=self.company,
            employee_status='Active',
            employee_joining_date=date.today() - timedelta(days=365)
        )

        # Create test loan type
        self.loan_type = LoanType.objects.create(
            company=self.company,
            loan_name='Personal Loan',
            loan_code='PL001',
            max_loan_amount=Decimal('50000.00'),
            interest_rate=Decimal('10.00'),
            max_repayment_period_months=24,
            repayment_type='MONTHLY',
            is_active=True,
            description='Personal loan for employees'
        )

        # Create test pay period
        self.pay_period = PayPeriod.objects.create(
            company=self.company,
            period_name='January 2025',
            start_date=date(2025, 1, 1),
            end_date=date(2025, 1, 31),
            payment_date=date(2025, 2, 1),
            status='OPEN'
        )

        # Clear any existing audit logs from setup
        CRUDLog.objects.all().delete()


class LoanTypeViewSetTestCase(BaseLoanAPITestCase):
    """Test cases for LoanTypeViewSet"""

    def test_fetch_all_loan_types(self):
        """Test fetching all loan types"""
        url = '/api/service_payroll/loan-types/fetch-all/'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['loan_name'], 'Personal Loan')

        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'READ')
        self.assertEqual(log.model_name, 'LoanType')
        self.assertEqual(log.user, self.user)

    def test_fetch_single_loan_type(self):
        """Test fetching a single loan type"""
        url = f'/api/service_payroll/loan-types/{self.loan_type.id}/fetch-loan-type/'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['loan_name'], 'Personal Loan')

        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'READ')
        self.assertEqual(log.record_id, str(self.loan_type.id))

    def test_fetch_loan_types_by_company(self):
        """Test fetching loan types by company"""
        url = f'/api/service_payroll/loan-types/fetch-by-company/?company_id={self.company.id}'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['loan_name'], 'Personal Loan')

    def test_fetch_loan_types_by_company_missing_param(self):
        """Test fetching loan types by company without company_id"""
        url = '/api/service_payroll/loan-types/fetch-by-company/'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'company_id parameter is required')

    def test_create_loan_type(self):
        """Test creating a new loan type"""
        url = '/api/service_payroll/loan-types/create/'
        data = {
            'company': self.company.id,
            'loan_name': 'Emergency Loan',
            'loan_code': 'EL001',
            'max_loan_amount': '25000.00',
            'interest_rate': '5.00',
            'max_repayment_period_months': 12,
            'repayment_type': 'MONTHLY',
            'is_active': True,
            'description': 'Emergency loan for urgent needs'
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['loan_name'], 'Emergency Loan')

        # Verify in database
        self.assertTrue(LoanType.objects.filter(loan_name='Emergency Loan').exists())

        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'CREATE')
        self.assertEqual(log.model_name, 'LoanType')

    def test_create_duplicate_loan_code(self):
        """Test creating loan type with duplicate loan code"""
        url = '/api/service_payroll/loan-types/create/'
        data = {
            'company': self.company.id,
            'loan_name': 'Another Loan',
            'loan_code': 'PL001',  # Already exists
            'max_loan_amount': '30000.00',
            'interest_rate': '8.00',
            'max_repayment_period_months': 18,
            'repayment_type': 'MONTHLY'
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('loan_code', response.data)

    def test_create_loan_type_invalid_data(self):
        """Test creating loan type with invalid data"""
        url = '/api/service_payroll/loan-types/create/'
        data = {
            'company': self.company.id,
            'loan_name': 'Invalid Loan',
            'loan_code': 'IL001',
            'max_loan_amount': '-1000.00',  # Invalid negative amount
            'interest_rate': '150.00',  # Invalid rate > 100
            'max_repayment_period_months': 0,  # Invalid period
            'repayment_type': 'MONTHLY'
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('max_loan_amount', response.data)
        self.assertIn('interest_rate', response.data)
        self.assertIn('max_repayment_period_months', response.data)

    def test_update_loan_type(self):
        """Test updating a loan type"""
        url = f'/api/service_payroll/loan-types/{self.loan_type.id}/update/'
        data = {
            'company': self.company.id,
            'loan_name': 'Updated Personal Loan',
            'loan_code': 'PL001',
            'max_loan_amount': '60000.00',
            'interest_rate': '12.00',
            'max_repayment_period_months': 36,
            'repayment_type': 'MONTHLY',
            'is_active': True,
            'description': 'Updated description'
        }

        response = self.client.put(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['loan_name'], 'Updated Personal Loan')

        # Verify in database
        self.loan_type.refresh_from_db()
        self.assertEqual(self.loan_type.loan_name, 'Updated Personal Loan')

        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'UPDATE')

    def test_delete_loan_type(self):
        """Test deleting a loan type"""
        loan_type_id = self.loan_type.id
        url = f'/api/service_payroll/loan-types/{loan_type_id}/delete/'

        response = self.client.delete(url)

        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)

        # Verify deletion
        self.assertFalse(LoanType.objects.filter(id=loan_type_id).exists())

        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'DELETE')
        self.assertEqual(log.record_id, str(loan_type_id))

    def test_delete_loan_type_with_active_loans(self):
        """Test deleting loan type with active loans"""
        # Create an active loan
        EmployeeLoan.objects.create(
            employee=self.employee,
            loan_type=self.loan_type,
            loan_amount=Decimal('10000.00'),
            interest_rate=Decimal('10.00'),
            loan_date=date.today(),
            repayment_start_date=date.today() + timedelta(days=30),
            total_installments=12,
            installment_amount=Decimal('916.67'),
            remaining_balance=Decimal('10000.00'),
            status='ACTIVE'
        )

        url = f'/api/service_payroll/loan-types/{self.loan_type.id}/delete/'
        response = self.client.delete(url)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'Cannot delete loan type that has active loans')


class EmployeeLoanViewSetTestCase(BaseLoanAPITestCase):
    """Test cases for EmployeeLoanViewSet"""

    def setUp(self):
        super().setUp()
        self.employee_loan = EmployeeLoan.objects.create(
            employee=self.employee,
            loan_type=self.loan_type,
            loan_amount=Decimal('20000.00'),
            interest_rate=Decimal('10.00'),
            loan_date=date.today(),
            repayment_start_date=date.today() + timedelta(days=30),
            total_installments=24,
            installment_amount=Decimal('916.67'),
            remaining_balance=Decimal('20000.00'),
            status='PENDING'
        )
        # Clear audit logs again after creating loan
        CRUDLog.objects.all().delete()

    def test_fetch_all_employee_loans(self):
        """Test fetching all employee loans"""
        url = '/api/service_payroll/employee-loans/fetch-all/'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(Decimal(response.data[0]['loan_amount']), Decimal('20000.00'))

    def test_fetch_single_employee_loan(self):
        """Test fetching a single employee loan"""
        url = f'/api/service_payroll/employee-loans/{self.employee_loan.id}/fetch-loan/'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(Decimal(response.data['loan_amount']), Decimal('20000.00'))

    def test_fetch_employee_loan_detail(self):
        """Test fetching detailed employee loan with repayments"""
        url = f'/api/service_payroll/employee-loans/{self.employee_loan.id}/fetch-loan-detail/'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('repayments', response.data)
        self.assertIn('total_repayments', response.data)

    def test_fetch_loans_by_employee(self):
        """Test fetching loans by employee"""
        url = f'/api/service_payroll/employee-loans/fetch-by-employee/?employee_id={self.employee.employee_id}'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)

    def test_fetch_loans_by_status(self):
        """Test fetching loans by status"""
        url = '/api/service_payroll/employee-loans/fetch-by-status/?status=PENDING'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['status'], 'PENDING')

    def test_create_employee_loan(self):
        """Test creating a new employee loan"""
        url = '/api/service_payroll/employee-loans/create/'
        data = {
            'employee': self.employee.employee_id,
            'loan_type': self.loan_type.id,
            'loan_amount': '15000.00',
            'interest_rate': '8.00',
            'loan_date': date.today().isoformat(),
            'repayment_start_date': (date.today() + timedelta(days=30)).isoformat(),
            'total_installments': 18,
            'status': 'PENDING',
            'remarks': 'New loan application'
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(Decimal(response.data['loan_amount']), Decimal('15000.00'))

        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'CREATE')
        self.assertEqual(log.model_name, 'EmployeeLoan')

    def test_create_loan_exceeding_limit(self):
        """Test creating loan that exceeds loan type limit"""
        url = '/api/service_payroll/employee-loans/create/'
        data = {
            'employee': self.employee.employee_id,
            'loan_type': self.loan_type.id,
            'loan_amount': '75000.00',  # Exceeds max_loan_amount of 50000
            'interest_rate': '10.00',
            'loan_date': date.today().isoformat(),
            'repayment_start_date': (date.today() + timedelta(days=30)).isoformat(),
            'total_installments': 24,
            'status': 'PENDING'
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('loan_amount', response.data)

    def test_approve_loan(self):
        """Test approving a pending loan"""
        url = f'/api/service_payroll/employee-loans/{self.employee_loan.id}/approve/'
        response = self.client.post(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'APPROVED')

        # Add this line:
        self.employee_loan.refresh_from_db()

        # Verify in database
        self.employee_loan.refresh_from_db()
        self.assertEqual(self.employee_loan.status, 'APPROVED')
        self.assertIsNotNone(self.employee_loan.approved_at)

    def test_approve_non_pending_loan(self):
        """Test approving a non-pending loan"""
        self.employee_loan.status = 'APPROVED'
        self.employee_loan.save()

        url = f'/api/service_payroll/employee-loans/{self.employee_loan.id}/approve/'
        response = self.client.post(url)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'Only pending loans can be approved')

    def test_reject_loan(self):
        """Test rejecting a pending loan"""
        url = f'/api/service_payroll/employee-loans/{self.employee_loan.id}/reject/'
        data = {'remarks': 'Insufficient documentation'}
        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'REJECTED')

        # Verify in database
        self.employee_loan.refresh_from_db()
        self.assertEqual(self.employee_loan.status, 'REJECTED')

    def test_activate_loan(self):
        """Test activating an approved loan"""
        self.employee_loan.status = 'APPROVED'
        self.employee_loan.save()

        url = f'/api/service_payroll/employee-loans/{self.employee_loan.id}/activate/'
        response = self.client.post(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'ACTIVE')

    def test_delete_loan_with_repayments(self):
        """Test deleting loan with existing repayments"""
        # Create a repayment
        LoanRepayment.objects.create(
            loan=self.employee_loan,
            repayment_date=date.today(),
            amount_paid=Decimal('1000.00'),
            principal_amount=Decimal('900.00'),
            interest_amount=Decimal('100.00')
        )

        url = f'/api/service_payroll/employee-loans/{self.employee_loan.id}/delete/'
        response = self.client.delete(url)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'Cannot delete loan with existing repayments')

    def test_loan_summary(self):
        """Test getting loan summary statistics"""
        url = '/api/service_payroll/employee-loans/summary/'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('total_loans', response.data)
        self.assertIn('active_loans', response.data)
        self.assertIn('total_loan_amount', response.data)
        self.assertEqual(response.data['total_loans'], 1)


class LoanRepaymentViewSetTestCase(BaseLoanAPITestCase):
    """Test cases for LoanRepaymentViewSet"""

    def setUp(self):
        super().setUp()
        self.employee_loan = EmployeeLoan.objects.create(
            employee=self.employee,
            loan_type=self.loan_type,
            loan_amount=Decimal('20000.00'),
            interest_rate=Decimal('10.00'),
            loan_date=date.today(),
            repayment_start_date=date.today() + timedelta(days=30),
            total_installments=24,
            installment_amount=Decimal('916.67'),
            remaining_balance=Decimal('20000.00'),
            status='ACTIVE'
        )

        self.repayment = LoanRepayment.objects.create(
            loan=self.employee_loan,
            pay_period=self.pay_period,
            repayment_date=date.today(),
            amount_paid=Decimal('1000.00'),
            principal_amount=Decimal('900.00'),
            interest_amount=Decimal('100.00')
        )

        # Update loan balance after repayment
        self.employee_loan.total_paid = Decimal('1000.00')
        self.employee_loan.remaining_balance = Decimal('19000.00')
        self.employee_loan.save()

        # Clear audit logs
        CRUDLog.objects.all().delete()

    def test_fetch_all_repayments(self):
        """Test fetching all loan repayments"""
        url = '/api/service_payroll/loan-repayments/fetch-all/'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(Decimal(response.data[0]['amount_paid']), Decimal('1000.00'))

    def test_fetch_single_repayment(self):
        """Test fetching a single repayment"""
        url = f'/api/service_payroll/loan-repayments/{self.repayment.id}/fetch-repayment/'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(Decimal(response.data['amount_paid']), Decimal('1000.00'))

    def test_fetch_repayments_by_loan(self):
        """Test fetching repayments by loan"""
        url = f'/api/service_payroll/loan-repayments/fetch-by-loan/?loan_id={self.employee_loan.id}'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)

    def test_create_repayment(self):
        """Test creating a new repayment"""
        url = '/api/service_payroll/loan-repayments/create/'
        data = {
            'loan': self.employee_loan.id,
            'pay_period': self.pay_period.id,
            'repayment_date': date.today().isoformat(),
            'amount_paid': '1000.00',
            'principal_amount': '900.00',
            'interest_amount': '100.00',
            'remarks': 'Monthly payment'
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(Decimal(response.data['amount_paid']), Decimal('1000.00'))

        # Verify loan balance is updated
        self.employee_loan.refresh_from_db()
        self.assertEqual(self.employee_loan.total_paid, Decimal('2000.00'))
        self.assertEqual(self.employee_loan.remaining_balance, Decimal('18000.00'))

        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'CREATE')
        self.assertEqual(log.model_name, 'LoanRepayment')

    def test_create_repayment_exceeding_balance(self):
        """Test creating repayment that exceeds remaining balance"""
        url = '/api/service_payroll/loan-repayments/create/'
        data = {
            'loan': self.employee_loan.id,
            'repayment_date': date.today().isoformat(),
            'amount_paid': '25000.00',  # Exceeds remaining balance
            'principal_amount': '25000.00',
            'interest_amount': '0.00'
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('non_field_errors', response.data)

    def test_create_repayment_invalid_amounts(self):
        """Test creating repayment with invalid amount breakdown"""
        url = '/api/service_payroll/loan-repayments/create/'
        data = {
            'loan': self.employee_loan.id,
            'repayment_date': date.today().isoformat(),
            'amount_paid': '1000.00',
            'principal_amount': '800.00',  # Total doesn't match amount_paid
            'interest_amount': '100.00'  # 800 + 100 = 900, not 1000
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('non_field_errors', response.data)

    def test_update_repayment(self):
        """Test updating a repayment"""
        url = f'/api/service_payroll/loan-repayments/{self.repayment.id}/update/'
        data = {
            'loan': self.employee_loan.id,
            'pay_period': self.pay_period.id,
            'repayment_date': date.today().isoformat(),
            'amount_paid': '1200.00',  # Increased amount
            'principal_amount': '1080.00',
            'interest_amount': '120.00',
            'remarks': 'Updated payment amount'
        }

        response = self.client.put(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(Decimal(response.data['amount_paid']), Decimal('1200.00'))

        # Verify loan balance is updated correctly
        self.employee_loan.refresh_from_db()
        self.assertEqual(self.employee_loan.total_paid, Decimal('1200.00'))  # 1000 - 1000 + 1200
        self.assertEqual(self.employee_loan.remaining_balance, Decimal('18800.00'))

    def test_delete_repayment(self):
        """Test deleting a repayment"""
        repayment_id = self.repayment.id
        url = f'/api/service_payroll/loan-repayments/{repayment_id}/delete/'

        response = self.client.delete(url)

        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)

        # Verify deletion
        self.assertFalse(LoanRepayment.objects.filter(id=repayment_id).exists())

        # Verify loan balance is updated
        self.employee_loan.refresh_from_db()
        self.assertEqual(self.employee_loan.total_paid, Decimal('0.00'))
        self.assertEqual(self.employee_loan.remaining_balance, Decimal('20000.00'))

        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'DELETE')
        self.assertEqual(log.record_id, str(repayment_id))

    def test_complete_loan_via_repayment(self):
        """Test that loan status changes to COMPLETED when fully paid"""
        # Create a repayment that pays off the remaining balance
        url = '/api/service_payroll/loan-repayments/create/'
        data = {
            'loan': self.employee_loan.id,
            'repayment_date': date.today().isoformat(),
            'amount_paid': '19000.00',  # Remaining balance
            'principal_amount': '19000.00',
            'interest_amount': '0.00'
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        # Verify loan is marked as completed
        self.employee_loan.refresh_from_db()
        self.assertEqual(self.employee_loan.status, 'COMPLETED')
        self.assertEqual(self.employee_loan.remaining_balance, Decimal('0.00'))
        self.assertEqual(self.employee_loan.total_paid, Decimal('20000.00'))


class LoanBusinessLogicTestCase(BaseLoanAPITestCase):
    """Test cases for business logic and edge cases"""

    def test_loan_installment_calculation(self):
        """Test automatic calculation of installment amount"""
        url = '/api/service_payroll/employee-loans/create/'
        data = {
            'employee': self.employee.employee_id,
            'loan_type': self.loan_type.id,
            'loan_amount': '12000.00',
            'interest_rate': '10.00',
            'loan_date': date.today().isoformat(),
            'repayment_start_date': (date.today() + timedelta(days=30)).isoformat(),
            'total_installments': 12,
            'status': 'PENDING'
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        # Calculate expected installment: (12000 * 1.1) / 12 = 1100
        expected_installment = Decimal('1100.00')
        self.assertEqual(Decimal(response.data['installment_amount']), expected_installment)

    def test_loan_repayment_date_validation(self):
        """Test validation of repayment start date"""
        url = '/api/service_payroll/employee-loans/create/'
        data = {
            'employee': self.employee.employee_id,
            'loan_type': self.loan_type.id,
            'loan_amount': '10000.00',
            'interest_rate': '10.00',
            'loan_date': date.today().isoformat(),
            'repayment_start_date': (date.today() - timedelta(days=1)).isoformat(),  # Before loan date
            'total_installments': 12,
            'status': 'PENDING'
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('non_field_errors', response.data)

    def test_unauthenticated_access(self):
        """Test unauthenticated access to endpoints"""
        self.client.logout()

        url = '/api/service_payroll/loan-types/fetch-all/'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_audit_log_creation_for_all_operations(self):
        """Test that audit logs are created for all CRUD operations"""
        # Create
        url = '/api/service_payroll/loan-types/create/'
        data = {
            'company': self.company.id,
            'loan_name': 'Test Audit Loan',
            'loan_code': 'TAL001',
            'max_loan_amount': '30000.00',
            'interest_rate': '8.00',
            'max_repayment_period_months': 24,
            'repayment_type': 'MONTHLY'
        }
        self.client.post(url, data, format='json')

        create_log = CRUDLog.objects.filter(action='CREATE').last()
        self.assertIsNotNone(create_log)
        self.assertEqual(create_log.model_name, 'LoanType')
        self.assertEqual(create_log.user, self.user)

        loan_type = LoanType.objects.get(loan_code='TAL001')

        # Read
        url = f'/api/service_payroll/loan-types/{loan_type.id}/fetch-loan-type/'
        self.client.get(url)

        read_log = CRUDLog.objects.filter(action='READ').last()
        self.assertIsNotNone(read_log)
        self.assertEqual(read_log.record_id, str(loan_type.id))

        # Update
        url = f'/api/service_payroll/loan-types/{loan_type.id}/update/'
        data['loan_name'] = 'Updated Test Audit Loan'
        self.client.put(url, data, format='json')

        update_log = CRUDLog.objects.filter(action='UPDATE').last()
        self.assertIsNotNone(update_log)
        self.assertIn('loan_name', update_log.changes)

        # Delete
        url = f'/api/service_payroll/loan-types/{loan_type.id}/delete/'
        self.client.delete(url)

        delete_log = CRUDLog.objects.filter(action='DELETE').last()
        self.assertIsNotNone(delete_log)
        self.assertEqual(delete_log.changes['loan_name'], 'Updated Test Audit Loan')


class LoanIntegrationTestCase(BaseLoanAPITestCase):
    """Integration tests for loan workflows"""

    def test_complete_loan_workflow(self):
        """Test complete loan application to completion workflow"""
        # 1. Create loan application
        url = '/api/service_payroll/employee-loans/create/'
        loan_data = {
            'employee': self.employee.pk,
            'loan_type': self.loan_type.id,
            'loan_amount': '10000.00',
            'interest_rate': '10.00',
            'loan_date': date.today().isoformat(),
            'repayment_start_date': (date.today() + timedelta(days=30)).isoformat(),
            'total_installments': 10,
            'status': 'PENDING',
            'remarks': 'Integration test loan'
        }

        response = self.client.post(url, loan_data, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        loan_id = response.data['id']

        # 2. Approve loan
        url = f'/api/service_payroll/employee-loans/{loan_id}/approve/'
        response = self.client.post(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'APPROVED')

        # 3. Activate loan
        url = f'/api/service_payroll/employee-loans/{loan_id}/activate/'
        response = self.client.post(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'ACTIVE')

        # 4. Make multiple repayments
        loan_amount = Decimal('10000.00')
        installment = loan_amount / 10  # 1000 per installment

        for i in range(5):  # Make 5 payments
            url = '/api/service_payroll/loan-repayments/create/'
            repayment_data = {
                'loan': loan_id,
                'repayment_date': (date.today() + timedelta(days=i * 30)).isoformat(),
                'amount_paid': str(installment),
                'principal_amount': str(installment),
                'interest_amount': '0.00'
            }

            response = self.client.post(url, repayment_data, format='json')
            self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        # 5. Verify loan balance
        url = f'/api/service_payroll/employee-loans/{loan_id}/fetch-loan-detail/'
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        loan_data = response.data
        self.assertEqual(Decimal(loan_data['total_paid']), Decimal('5000.00'))
        self.assertEqual(Decimal(loan_data['remaining_balance']), Decimal('5000.00'))
        self.assertEqual(loan_data['total_repayments'], 5)

        # 6. Pay off remaining balance
        url = '/api/service_payroll/loan-repayments/create/'
        final_payment_data = {
            'loan': loan_id,
            'repayment_date': date.today().isoformat(),
            'amount_paid': '5000.00',
            'principal_amount': '5000.00',
            'interest_amount': '0.00'
        }

        response = self.client.post(url, final_payment_data, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        # 7. Verify loan is completed
        url = f'/api/service_payroll/employee-loans/{loan_id}/fetch-loan/'
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        final_loan_data = response.data
        self.assertEqual(final_loan_data['status'], 'COMPLETED')
        self.assertEqual(Decimal(final_loan_data['remaining_balance']), Decimal('0.00'))
        self.assertEqual(Decimal(final_loan_data['total_paid']), Decimal('10000.00'))