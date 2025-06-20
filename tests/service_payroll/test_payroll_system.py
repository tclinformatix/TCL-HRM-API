from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.test import APITestCase

from audit.models import CRUDLog
from business_company.models import Company, CompanyDepartment
from employee.models import EmployeeBasicInformation
from service_payroll.models import (
    PayrollRun, PayrollRecord, PaymentMethod,
    PayPeriod, SalaryStructure, SalaryStructureAllowance, SalaryStructureDeduction,
    AllowanceType, DeductionType, EmployeeLoan, SalaryAdvance, OvertimeRecord, BonusRecord, BonusType, LoanType,
    TaxBracket, PayrollSettings, EmployeeSalaryStructure
)
from service_payroll.manager_classes.payroll_operations_manager import PayrollOperationsManager
from service_payroll.manager_classes.payroll_reporting_analytics import PayrollReportingManager, PayrollAnalyticsManager
from service_payroll.manager_classes.payroll_workflow_manager import PayrollWorkflowManager, PayrollValidationManager
from service_payroll.utils.utils_payroll import AdvancedPayrollCalculationUtils

User = get_user_model()


class BasePayrollTestCase(APITestCase):
    """Base test case with common setup for payroll tests"""

    def setUp(self):
        # Create test user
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

        # Create test department
        self.department = CompanyDepartment.objects.create(
            company=self.company,
            name='Engineering'
        )

        # Create test employees
        self.employee1 = EmployeeBasicInformation.objects.create(
            employee_id='EMP001',
            employee_first_name='John',
            employee_last_name='Doe',
            employee_company=self.company,
            employee_department=self.department,
            employee_status='ACTIVE',
            employee_joining_date=date(2024, 1, 1)
        )

        self.employee2 = EmployeeBasicInformation.objects.create(
            employee_id='EMP002',
            employee_first_name='Jane',
            employee_last_name='Smith',
            employee_company=self.company,
            employee_department=self.department,
            employee_status='ACTIVE',
            employee_joining_date=date(2024, 1, 15)
        )

        # Create payroll settings
        self.payroll_settings = PayrollSettings.objects.create(
            company=self.company,
            payroll_frequency='MONTHLY',
            currency='USD',
            pay_period_start_day=1,
            pay_period_end_day=31,
            default_payment_date=5,
            overtime_calculation_enabled=True,
            standard_working_hours_per_day=8,
            overtime_multiplier=Decimal('1.5'),
            tax_calculation_enabled=True
        )

        # Create pay period
        self.pay_period = PayPeriod.objects.create(
            company=self.company,
            period_name='January 2025',
            start_date=date(2025, 1, 1),
            end_date=date(2025, 1, 31),
            payment_date=date(2025, 2, 5),
            status='OPEN'
        )

        # Create allowance and deduction types
        self.allowance_type = AllowanceType.objects.create(
            company=self.company,
            allowance_name='Transportation',
            allowance_code='TRANS',
            calculation_type='FIXED',
            default_amount=Decimal('500.00'),
            is_taxable=True,
            is_active=True
        )

        self.deduction_type = DeductionType.objects.create(
            company=self.company,
            deduction_name='Health Insurance',
            deduction_code='HEALTH',
            category='INSURANCE',
            calculation_type='FIXED',
            default_amount=Decimal('200.00'),
            is_active=True
        )

        # Create salary structure
        self.salary_structure = SalaryStructure.objects.create(
            company=self.company,
            structure_name='Standard Structure',
            base_salary=Decimal('5000.00'),
            is_active=True
        )

        # Create salary structure components
        SalaryStructureAllowance.objects.create(
            salary_structure=self.salary_structure,
            allowance_type=self.allowance_type,
            amount=Decimal('500.00'),
            is_percentage=False
        )

        SalaryStructureDeduction.objects.create(
            salary_structure=self.salary_structure,
            deduction_type=self.deduction_type,
            amount=Decimal('200.00'),
            is_percentage=False
        )

        self.employee1_salary_structure=EmployeeSalaryStructure.objects.create(
            employee=self.employee1,
            salary_structure=self.salary_structure,
            effective_from=date(2025, 1, 1),
        )

        self.employee2_salary_structure=EmployeeSalaryStructure.objects.create(
            employee=self.employee2,
            salary_structure=self.salary_structure,
            effective_from=date(2025, 1, 1),
        )


        # Create tax bracket
        self.tax_bracket = TaxBracket.objects.create(
            company=self.company,
            bracket_name='Standard Tax',
            min_amount=Decimal('0.00'),
            max_amount=Decimal('50000.00'),
            tax_rate=Decimal('15.00'),
            effective_from=date(2025, 1, 1),
            is_active=True
        )

        # Clear audit logs from setup
        CRUDLog.objects.all().delete()


class PayrollRunViewSetTestCase(BasePayrollTestCase):
    """Test cases for PayrollRunViewSet"""

    def setUp(self):
        super().setUp()
        self.base_url = '/api/service_payroll/payroll-runs/'

    def test_fetch_all_payroll_runs(self):
        """Test fetching all payroll runs"""
        # Create test payroll runs
        PayrollRun.objects.create(
            company=self.company,
            pay_period=self.pay_period,
            run_name='Test Payroll 1',
            status='DRAFT'
        )

        url = f'{self.base_url}fetch-all/'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['run_name'], 'Test Payroll 1')

        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'READ')
        self.assertEqual(log.model_name, 'PayrollRun')
        self.assertEqual(log.user, self.user)

    def test_fetch_single_payroll_run(self):
        """Test fetching a single payroll run"""
        payroll_run = PayrollRun.objects.create(
            company=self.company,
            pay_period=self.pay_period,
            run_name='Test Payroll',
            status='DRAFT'
        )

        url = f'{self.base_url}{payroll_run.id}/fetch-payroll-run/'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['run_name'], 'Test Payroll')
        self.assertEqual(response.data['status'], 'DRAFT')

    def test_create_payroll_run(self):
        """Test creating a new payroll run"""
        url = f'{self.base_url}create/'
        data = {
            'company': self.company.id,
            'pay_period': self.pay_period.id,
            'run_name': 'New Payroll Run'
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['run_name'], 'New Payroll Run')
        self.assertEqual(response.data['status'], 'DRAFT')

        # Verify database
        payroll_run = PayrollRun.objects.get(id=response.data['id'])
        self.assertEqual(payroll_run.run_name, 'New Payroll Run')

        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'CREATE')
        self.assertEqual(log.model_name, 'PayrollRun')

    def test_create_duplicate_payroll_run(self):
        """Test creating duplicate payroll run should fail"""
        PayrollRun.objects.create(
            company=self.company,
            pay_period=self.pay_period,
            run_name='Existing Payroll',
            status='DRAFT'
        )

        url = f'{self.base_url}create/'
        data = {
            'company': self.company.id,
            'pay_period': self.pay_period.id,
            'run_name': 'Duplicate Payroll'
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('already exists', str(response.data))

    def test_update_payroll_run(self):
        """Test updating a payroll run"""
        payroll_run = PayrollRun.objects.create(
            company=self.company,
            pay_period=self.pay_period,
            run_name='Original Name',
            status='DRAFT'
        )

        url = f'{self.base_url}{payroll_run.id}/update/'
        data = {
            'run_name': 'Updated Name',
            'notes': 'Updated notes'
        }

        response = self.client.put(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['run_name'], 'Updated Name')

        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'UPDATE')
        self.assertIn('run_name', log.changes)

    def test_update_finalized_payroll_run_should_fail(self):
        """Test updating finalized payroll run should fail"""
        payroll_run = PayrollRun.objects.create(
            company=self.company,
            pay_period=self.pay_period,
            run_name='Finalized Payroll',
            status='FINALIZED'
        )

        url = f'{self.base_url}{payroll_run.id}/update/'
        data = {'run_name': 'Should Not Update'}

        response = self.client.put(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Cannot update finalized', str(response.data))

    def test_delete_payroll_run(self):
        """Test deleting a payroll run"""
        payroll_run = PayrollRun.objects.create(
            company=self.company,
            pay_period=self.pay_period,
            run_name='To Delete',
            status='DRAFT'
        )
        payroll_run_id = payroll_run.id

        url = f'{self.base_url}{payroll_run_id}/delete/'
        response = self.client.delete(url)

        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(PayrollRun.objects.filter(id=payroll_run_id).exists())

        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'DELETE')
        self.assertEqual(log.record_id, str(payroll_run_id))

    def test_calculate_payroll(self):
        """Test calculating payroll"""
        payroll_run = PayrollRun.objects.create(
            company=self.company,
            pay_period=self.pay_period,
            run_name='Calculate Test',
            status='DRAFT'
        )

        url = f'{self.base_url}{payroll_run.id}/calculate/'
        data = {
            'include_overtime': True,
            'include_bonuses': True,
            'include_loans': True,
            'include_advances': True
        }

        response = self.client.post(url, data, format='json')
        print(f"Response: {response.data}")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('total_employees', response.data)
        self.assertIn('total_gross_pay', response.data)

        # Verify payroll run status changed
        payroll_run.refresh_from_db()
        self.assertEqual(payroll_run.status, 'CALCULATED')
        self.assertIsNotNone(payroll_run.calculation_completed_at)

        # Verify payroll records were created
        self.assertEqual(payroll_run.payroll_records.count(), 2)  # 2 employees

    def test_approve_payroll(self):
        """Test approving payroll"""
        payroll_run = PayrollRun.objects.create(
            company=self.company,
            pay_period=self.pay_period,
            run_name='Approve Test',
            status='CALCULATED'
        )

        url = f'{self.base_url}{payroll_run.id}/approve/'
        data = {
            'approved_by': self.employee1.employee_id,
            'approval_notes': 'Approved after review'
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'APPROVED')

        # Verify database
        payroll_run.refresh_from_db()
        self.assertEqual(payroll_run.status, 'APPROVED')
        self.assertEqual(payroll_run.approved_by, self.employee1)
        self.assertIsNotNone(payroll_run.approved_at)

    def test_approve_draft_payroll_should_fail(self):
        """Test approving draft payroll should fail"""
        payroll_run = PayrollRun.objects.create(
            company=self.company,
            pay_period=self.pay_period,
            run_name='Draft Payroll',
            status='DRAFT'
        )

        url = f'{self.base_url}{payroll_run.id}/approve/'
        data = {'approved_by': self.employee1.employee_id}

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('must be calculated', str(response.data))

    def test_finalize_payroll(self):
        """Test finalizing payroll"""
        payroll_run = PayrollRun.objects.create(
            company=self.company,
            pay_period=self.pay_period,
            run_name='Finalize Test',
            status='APPROVED'
        )

        url = f'{self.base_url}{payroll_run.id}/finalize/'
        response = self.client.post(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'FINALIZED')

        # Verify database
        payroll_run.refresh_from_db()
        self.assertEqual(payroll_run.status, 'FINALIZED')
        self.assertIsNotNone(payroll_run.finalized_at)

    def test_mark_as_paid(self):
        """Test marking payroll as paid"""
        payroll_run = PayrollRun.objects.create(
            company=self.company,
            pay_period=self.pay_period,
            run_name='Mark Paid Test',
            status='FINALIZED'
        )

        url = f'{self.base_url}{payroll_run.id}/mark-paid/'
        data = {'payment_date': '2025-02-05'}

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['status'], 'PAID')

        # Verify database
        payroll_run.refresh_from_db()
        self.assertEqual(payroll_run.status, 'PAID')

    def test_get_payroll_summary(self):
        """Test getting payroll summary"""
        payroll_run = PayrollRun.objects.create(
            company=self.company,
            pay_period=self.pay_period,
            run_name='Summary Test',
            status='CALCULATED',
            total_employees=2,
            total_gross_pay=Decimal('10000.00'),
            total_net_pay=Decimal('8500.00')
        )

        url = f'{self.base_url}{payroll_run.id}/summary/'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('total_employees', response.data)
        self.assertIn('total_gross_pay', response.data)

    def test_bulk_action_approve(self):
        """Test bulk approve action"""
        payroll_run1 = PayrollRun.objects.create(
            company=self.company,
            pay_period=self.pay_period,
            run_name='Bulk Test 1',
            status='CALCULATED'
        )

        # Create second pay period for second payroll run
        pay_period2 = PayPeriod.objects.create(
            company=self.company,
            period_name='February 2025',
            start_date=date(2025, 2, 1),
            end_date=date(2025, 2, 28),
            payment_date=date(2025, 3, 5),
            status='OPEN'
        )

        payroll_run2 = PayrollRun.objects.create(
            company=self.company,
            pay_period=pay_period2,
            run_name='Bulk Test 2',
            status='CALCULATED'
        )

        url = f'{self.base_url}bulk-action/'
        data = {
            'payroll_run_ids': [payroll_run1.id, payroll_run2.id],
            'action': 'APPROVE',
            'approved_by': self.employee1.employee_id,
            'notes': 'Bulk approval'
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['updated_count'], 2)

        # Verify both payroll runs are approved
        payroll_run1.refresh_from_db()
        payroll_run2.refresh_from_db()
        self.assertEqual(payroll_run1.status, 'APPROVED')
        self.assertEqual(payroll_run2.status, 'APPROVED')


class PayrollRecordViewSetTestCase(BasePayrollTestCase):
    """Test cases for PayrollRecordViewSet"""

    def setUp(self):
        super().setUp()
        self.base_url = '/api/service_payroll/payroll-records/'

        # Create payroll run and records
        self.payroll_run = PayrollRun.objects.create(
            company=self.company,
            pay_period=self.pay_period,
            run_name='Test Payroll',
            status='CALCULATED'
        )

        self.payroll_record = PayrollRecord.objects.create(
            payroll_run=self.payroll_run,
            employee=self.employee1,
            base_salary=Decimal('5000.00'),
            total_allowances=Decimal('500.00'),
            gross_salary=Decimal('5500.00'),
            total_deductions=Decimal('700.00'),
            net_salary=Decimal('4800.00'),
            total_working_days=22,
            days_worked=22
        )

    def test_fetch_all_payroll_records(self):
        """Test fetching all payroll records"""
        url = f'{self.base_url}fetch-all/'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['employee_id_display'], 'EMP001')

    def test_fetch_payroll_records_by_run(self):
        """Test fetching payroll records by payroll run"""
        url = f'{self.base_url}fetch-all/?payroll_run_id={self.payroll_run.id}'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)

    def test_fetch_payroll_records_by_employee(self):
        """Test fetching payroll records by employee"""
        url = f'{self.base_url}fetch-all/?employee_id={self.employee1.employee_id}'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)

    def test_fetch_single_payroll_record(self):
        """Test fetching single payroll record with details"""
        url = f'{self.base_url}{self.payroll_record.id}/fetch-payroll-record/'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['base_salary'], '5000.00')
        self.assertEqual(response.data['net_salary'], '4800.00')
        self.assertIn('employee_details', response.data)
        self.assertIn('payroll_run_details', response.data)

    def test_update_payroll_record(self):
        """Test updating payroll record"""
        url = f'{self.base_url}{self.payroll_record.id}/update/'
        data = {
            'base_salary': '5500.00',
            'remarks': 'Salary adjustment'
        }

        response = self.client.put(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['base_salary'], '5500.00')

        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'UPDATE')
        self.assertEqual(log.model_name, 'PayrollRecord')

    def test_update_finalized_payroll_record_should_fail(self):
        """Test updating record in finalized payroll should fail"""
        self.payroll_run.status = 'FINALIZED'
        self.payroll_run.save()

        url = f'{self.base_url}{self.payroll_record.id}/update/'
        data = {'base_salary': '6000.00'}

        response = self.client.put(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Cannot update payroll record', str(response.data))


class PaymentMethodViewSetTestCase(BasePayrollTestCase):
    """Test cases for PaymentMethodViewSet"""

    def setUp(self):
        super().setUp()
        self.base_url = '/api/service_payroll/payment-methods/'

    def test_create_payment_method(self):
        """Test creating payment method"""
        url = f'{self.base_url}create/'
        data = {
            'employee': self.employee1.employee_id,
            'method_type': 'BANK',
            'credentials': {
                'bank_name': 'Test Bank',
                'branch_name': 'Main Branch',
                'account_number': '1234567890',
                'routing_number': '021000021',
                'swift_code': 'TESTBANK'
            },
            'is_primary': True,
            'is_active': True
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['method_type'], 'BANK')
        self.assertTrue(response.data['is_primary'])

        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'CREATE')
        self.assertEqual(log.model_name, 'PaymentMethod')

    def test_create_payment_method_missing_credentials(self):
        """Test creating payment method with missing credentials should fail"""
        url = f'{self.base_url}create/'
        data = {
            'employee': self.employee1.employee_id,
            'method_type': 'BANK',
            'credentials': {
                'bank_name': 'Test Bank'
                # Missing required fields
            },
            'is_primary': True
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('required', str(response.data))

    def test_fetch_all_payment_methods(self):
        """Test fetching all payment methods"""
        PaymentMethod.objects.create(
            employee=self.employee1,
            method_type='BANK',
            credentials={
                'bank_name': 'Test Bank',
                'branch_name': 'Main',
                'account_number': '123456',
                'routing_number': '021000021',
                'swift_code': 'TEST'
            },
            is_primary=True
        )

        url = f'{self.base_url}fetch-all/'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)

    def test_fetch_payment_methods_by_employee(self):
        """Test fetching payment methods by employee"""
        PaymentMethod.objects.create(
            employee=self.employee1,
            method_type='BANK',
            credentials={'bank_name': 'Test Bank', 'account_number': '123', 'routing_number': '021',
                         'swift_code': 'TEST', 'branch_name': 'Main'},
            is_primary=True
        )

        url = f'{self.base_url}fetch-all/?employee_id={self.employee1.employee_id}'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)

    def test_update_payment_method(self):
        """Test updating payment method"""
        payment_method = PaymentMethod.objects.create(
            employee=self.employee1,
            method_type='BANK',
            credentials={'bank_name': 'Old Bank', 'account_number': '123', 'routing_number': '021',
                         'swift_code': 'TEST', 'branch_name': 'Main'},
            is_primary=True
        )

        url = f'{self.base_url}{payment_method.id}/update/'
        data = {
            'employee': self.employee1.employee_id,
            'method_type': 'BANK',
            'credentials': {
                'bank_name': 'New Bank',
                'branch_name': 'Main',
                'account_number': '123456',
                'routing_number': '021000021',
                'swift_code': 'NEWBANK'
            },
            'is_primary': True
        }

        response = self.client.put(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['credentials']['bank_name'], 'New Bank')

    def test_delete_payment_method(self):
        """Test deleting payment method"""
        payment_method = PaymentMethod.objects.create(
            employee=self.employee1,
            method_type='BANK',
            credentials={'bank_name': 'Test Bank', 'account_number': '123', 'routing_number': '021',
                         'swift_code': 'TEST', 'branch_name': 'Main'},
            is_primary=True
        )
        payment_method_id = payment_method.id

        url = f'{self.base_url}{payment_method_id}/delete/'
        response = self.client.delete(url)

        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(PaymentMethod.objects.filter(id=payment_method_id).exists())

    def test_set_as_primary(self):
        """Test setting payment method as primary"""
        # Create two payment methods
        payment_method1 = PaymentMethod.objects.create(
            employee=self.employee1,
            method_type='BANK',
            credentials={'bank_name': 'Bank 1', 'account_number': '123', 'routing_number': '021', 'swift_code': 'TEST1',
                         'branch_name': 'Main'},
            is_primary=True
        )

        payment_method2 = PaymentMethod.objects.create(
            employee=self.employee1,
            method_type='BANK',
            credentials={'bank_name': 'Bank 2', 'account_number': '456', 'routing_number': '021', 'swift_code': 'TEST2',
                         'branch_name': 'Main'},
            is_primary=False
        )

        url = f'{self.base_url}{payment_method2.id}/set-primary/'
        response = self.client.post(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['is_primary'])

        # Verify primary status changed
        payment_method1.refresh_from_db()
        payment_method2.refresh_from_db()
        self.assertFalse(payment_method1.is_primary)
        self.assertTrue(payment_method2.is_primary)


class PayrollWorkflowManagerTestCase(BasePayrollTestCase):
    """Test cases for PayrollWorkflowManager"""

    def setUp(self):
        super().setUp()
        self.workflow_manager = PayrollWorkflowManager(self.company.id, self.pay_period.id)

    def test_initiate_payroll_run(self):
        """Test initiating payroll run"""
        payroll_run = self.workflow_manager.initiate_payroll_run('Test Payroll')

        self.assertIsNotNone(payroll_run)
        self.assertEqual(payroll_run.run_name, 'Test Payroll')
        self.assertEqual(payroll_run.status, 'DRAFT')
        self.assertEqual(payroll_run.company, self.company)
        self.assertEqual(payroll_run.pay_period, self.pay_period)

    def test_initiate_duplicate_payroll_run(self):
        """Test initiating duplicate payroll run should fail"""
        # Create existing payroll run
        PayrollRun.objects.create(
            company=self.company,
            pay_period=self.pay_period,
            run_name='Existing',
            status='DRAFT'
        )

        payroll_run = self.workflow_manager.initiate_payroll_run('New Payroll')

        self.assertIsNone(payroll_run)
        self.assertIn('already exists', ' '.join(self.workflow_manager.get_errors()))

    def test_validate_payroll_prerequisites(self):
        """Test validating payroll prerequisites"""
        payroll_run = PayrollRun.objects.create(
            company=self.company,
            pay_period=self.pay_period,
            run_name='Test',
            status='DRAFT'
        )

        is_valid = self.workflow_manager.validate_payroll_prerequisites(payroll_run)

        self.assertTrue(is_valid)  # Should pass with our test setup

    def test_calculate_employee_payroll(self):
        """Test calculating payroll for single employee"""
        payroll_run = PayrollRun.objects.create(
            company=self.company,
            pay_period=self.pay_period,
            run_name='Test',
            status='PROCESSING'
        )

        payroll_record = self.workflow_manager.calculate_payroll_for_employee(
            payroll_run, self.employee1
        )

        self.assertIsNotNone(payroll_record)
        self.assertEqual(payroll_record.employee, self.employee1)
        self.assertEqual(payroll_record.base_salary, Decimal('5000.00'))
        self.assertEqual(payroll_record.total_allowances, Decimal('500.00'))
        self.assertEqual(payroll_record.gross_salary, Decimal('5500.00'))

    def test_process_complete_payroll(self):
        """Test processing complete payroll"""
        payroll_run = PayrollRun.objects.create(
            company=self.company,
            pay_period=self.pay_period,
            run_name='Test',
            status='DRAFT'
        )

        result = self.workflow_manager.process_complete_payroll(payroll_run)

        self.assertTrue(result['success'])
        self.assertEqual(result['processed_employees'], 2)
        self.assertGreater(result['total_gross_pay'], 0)

        # Verify payroll run status
        payroll_run.refresh_from_db()
        self.assertEqual(payroll_run.status, 'CALCULATED')
        self.assertIsNotNone(payroll_run.calculation_completed_at)

    def test_approve_payroll_run(self):
        """Test approving payroll run"""
        payroll_run = PayrollRun.objects.create(
            company=self.company,
            pay_period=self.pay_period,
            run_name='Test',
            status='CALCULATED'
        )

        result = self.workflow_manager.approve_payroll_run(
            payroll_run, self.employee1.employee_id, 'Approved'
        )

        self.assertTrue(result['success'])
        self.assertEqual(result['approved_by'], self.employee1.employee_id)

        # Verify database
        payroll_run.refresh_from_db()
        self.assertEqual(payroll_run.status, 'APPROVED')
        self.assertEqual(payroll_run.approved_by, self.employee1)

    def test_approve_draft_payroll_should_fail(self):
        """Test approving draft payroll should fail"""
        payroll_run = PayrollRun.objects.create(
            company=self.company,
            pay_period=self.pay_period,
            run_name='Test',
            status='DRAFT'
        )

        result = self.workflow_manager.approve_payroll_run(
            payroll_run, self.employee1.employee_id
        )

        self.assertFalse(result['success'])
        self.assertIn('must be calculated', result['error'])

    def test_finalize_payroll_run(self):
        """Test finalizing payroll run"""
        payroll_run = PayrollRun.objects.create(
            company=self.company,
            pay_period=self.pay_period,
            run_name='Test',
            status='APPROVED'
        )

        result = self.workflow_manager.finalize_payroll_run(payroll_run)

        self.assertTrue(result['success'])

        # Verify database
        payroll_run.refresh_from_db()
        self.assertEqual(payroll_run.status, 'FINALIZED')
        self.assertIsNotNone(payroll_run.finalized_at)


class PayrollOperationsManagerTestCase(BasePayrollTestCase):
    """Test cases for PayrollOperationsManager"""

    def setUp(self):
        super().setUp()
        self.ops_manager = PayrollOperationsManager(self.company.id)

    def test_initiate_payroll_cycle(self):
        """Test complete payroll cycle initiation"""
        result = self.ops_manager.initiate_payroll_cycle(
            pay_period_id=self.pay_period.id,
            run_name='Complete Cycle Test',
            user_id='testuser',
            calculation_options={
                'include_overtime': True,
                'include_bonuses': True
            }
        )

        self.assertTrue(result['success'])
        self.assertIn('payroll_run_id', result)
        self.assertEqual(result['total_employees'], 2)
        self.assertGreater(result['total_gross_pay'], 0)

    def test_approve_and_finalize_payroll(self):
        """Test approving and finalizing payroll"""
        # Create calculated payroll run
        payroll_run = PayrollRun.objects.create(
            company=self.company,
            pay_period=self.pay_period,
            run_name='Test',
            status='CALCULATED'
        )

        result = self.ops_manager.approve_and_finalize_payroll(
            payroll_run_id=payroll_run.id,
            approved_by_id=self.employee1.employee_id,
            approval_notes='Test approval',
            auto_finalize=True
        )

        self.assertTrue(result['success'])
        self.assertTrue(result['approved'])
        self.assertTrue(result['finalized'])

        # Verify database
        payroll_run.refresh_from_db()
        self.assertEqual(payroll_run.status, 'FINALIZED')

    def test_generate_payment_files(self):
        """Test generating payment files"""
        # Create finalized payroll run with payment methods
        payroll_run = PayrollRun.objects.create(
            company=self.company,
            pay_period=self.pay_period,
            run_name='Test',
            status='FINALIZED'
        )

        # Create payroll record
        PayrollRecord.objects.create(
            payroll_run=payroll_run,
            employee=self.employee1,
            net_salary=Decimal('5000.00')
        )

        # Create payment method
        PaymentMethod.objects.create(
            employee=self.employee1,
            method_type='BANK',
            credentials={
                'bank_name': 'Test Bank',
                'branch_name': 'Main',
                'account_number': '123456',
                'routing_number': '021000021',
                'swift_code': 'TEST'
            },
            is_primary=True
        )

        result = self.ops_manager.generate_payment_files(
            payroll_run_id=payroll_run.id,
            file_formats=['csv']
        )

        self.assertTrue(result['success'])
        self.assertIn('generated_files', result)
        self.assertIn('csv', result['generated_files'])

    def test_process_payroll_adjustments(self):
        """Test processing payroll adjustments"""
        # Create calculated payroll run with records
        payroll_run = PayrollRun.objects.create(
            company=self.company,
            pay_period=self.pay_period,
            run_name='Test',
            status='CALCULATED'
        )

        payroll_record = PayrollRecord.objects.create(
            payroll_run=payroll_run,
            employee=self.employee1,
            base_salary=Decimal('5000.00'),
            gross_salary=Decimal('5500.00'),
            total_deductions=Decimal('500.00'),
            net_salary=Decimal('5000.00')
        )

        adjustments = [
            {
                'employee_id': self.employee1.employee_id,
                'type': 'allowance',
                'amount': 200.00,
                'description': 'Special allowance'
            }
        ]

        result = self.ops_manager.process_payroll_adjustments(
            payroll_run_id=payroll_run.id,
            adjustments=adjustments
        )

        self.assertTrue(result['success'])
        self.assertEqual(result['processed_adjustments'], 1)

        # Verify adjustment was applied
        payroll_record.refresh_from_db()
        self.assertEqual(payroll_record.gross_salary, Decimal('5700.00'))

    def test_get_payroll_dashboard_data(self):
        """Test getting payroll dashboard data"""
        result = self.ops_manager.get_payroll_dashboard_data()

        self.assertIn('key_metrics', result)
        self.assertIn('total_active_employees', result['key_metrics'])
        self.assertIn('pending_payroll_runs', result['key_metrics'])

    def test_predict_future_payroll_costs(self):
        """Test predicting future payroll costs"""
        # Create some historical payroll runs
        for i in range(6):
            historical_period = PayPeriod.objects.create(
                company=self.company,
                period_name=f'Historical {i}',
                start_date=date(2024, i + 1, 1),
                end_date=date(2024, i + 1, 28),
                payment_date=date(2024, i + 1, 5),
                status='CLOSED'
            )

            PayrollRun.objects.create(
                company=self.company,
                pay_period=historical_period,
                run_name=f'Historical Run {i}',
                status='FINALIZED',
                total_gross_pay=Decimal(str(10000 + i * 500)),
                total_net_pay=Decimal(str(8000 + i * 400))
            )

        result = self.ops_manager.predict_future_payroll_costs(months_ahead=3)

        self.assertIn('predictions', result)
        self.assertEqual(len(result['predictions']), 3)
        self.assertIn('historical_average', result)


class AdvancedPayrollCalculationUtilsTestCase(BasePayrollTestCase):
    """Test cases for AdvancedPayrollCalculationUtils"""

    def test_calculate_tax_deduction(self):
        """Test tax deduction calculation"""
        gross_salary = Decimal('6000.00')

        tax_amount, breakdown = AdvancedPayrollCalculationUtils.calculate_tax_deduction(
            gross_salary, self.employee1, self.company.id
        )

        self.assertGreater(tax_amount, 0)
        self.assertIsInstance(breakdown, list)
        if breakdown:
            self.assertIn('bracket_name', breakdown[0])

    def test_calculate_prorated_salary(self):
        """Test prorated salary calculation"""
        base_salary = Decimal('5000.00')
        start_date = date(2025, 1, 1)
        end_date = date(2025, 1, 31)
        joining_date = date(2025, 1, 15)

        prorated = AdvancedPayrollCalculationUtils.calculate_prorated_salary(
            base_salary, start_date, end_date, joining_date
        )

        # Should be roughly half salary since joined mid-month
        expected = base_salary * Decimal('17') / Decimal('31')  # 17 working days out of 31
        self.assertAlmostEqual(prorated, expected, places=2)

    def test_calculate_overtime_amount(self):
        """Test overtime amount calculation"""
        overtime_hours = Decimal('10.0')
        base_salary = Decimal('5000.00')
        overtime_rate = Decimal('1.5')

        overtime_amount = AdvancedPayrollCalculationUtils.calculate_overtime_amount(
            self.employee1, overtime_hours, base_salary, overtime_rate
        )

        self.assertGreater(overtime_amount, 0)

        # Calculate expected amount
        hourly_rate = base_salary / Decimal('176')  # Standard monthly hours
        expected = overtime_hours * hourly_rate * overtime_rate
        self.assertAlmostEqual(overtime_amount, expected, places=2)

    def test_calculate_loan_installment_deduction(self):
        """Test loan installment deduction calculation"""
        # Create loan type and loan
        loan_type = LoanType.objects.create(
            company=self.company,
            loan_name='Personal Loan',
            loan_code='PERSONAL',
            max_loan_amount=Decimal('50000.00'),
            max_repayment_period_months=12,
            interest_rate=Decimal('10.00'),
            is_active=True
        )

        loan = EmployeeLoan.objects.create(
            employee=self.employee1,
            loan_type=loan_type,
            loan_amount=Decimal('10000.00'),
            interest_rate=Decimal('10.00'),
            total_installments=12,
            installment_amount=Decimal('879.16'),
            remaining_balance=Decimal('8000.00'),
            repayment_start_date=date(2025, 1, 1),
            status='ACTIVE'
        )

        total_deductions, details = AdvancedPayrollCalculationUtils.calculate_loan_installment_deduction(
            self.employee1, self.pay_period
        )

        self.assertEqual(total_deductions, Decimal('879.16'))
        self.assertEqual(len(details), 1)
        self.assertEqual(details[0]['loan_id'], loan.id)

    def test_validate_payroll_calculation(self):
        """Test payroll calculation validation"""
        payroll_run = PayrollRun.objects.create(
            company=self.company,
            pay_period=self.pay_period,
            run_name='Test',
            status='CALCULATED'
        )

        payroll_record = PayrollRecord.objects.create(
            payroll_run=payroll_run,
            employee=self.employee1,
            base_salary=Decimal('5000.00'),
            total_allowances=Decimal('500.00'),
            gross_salary=Decimal('5500.00'),
            total_deductions=Decimal('700.00'),
            net_salary=Decimal('4800.00'),
            total_working_days=22,
            days_worked=22
        )

        validation = AdvancedPayrollCalculationUtils.validate_payroll_calculation(payroll_record)

        self.assertTrue(validation['is_valid'])
        self.assertEqual(len(validation['errors']), 0)

    def test_validate_payroll_calculation_with_errors(self):
        """Test payroll calculation validation with errors"""
        payroll_run = PayrollRun.objects.create(
            company=self.company,
            pay_period=self.pay_period,
            run_name='Test',
            status='CALCULATED'
        )

        # Create record with incorrect calculations
        payroll_record = PayrollRecord.objects.create(
            payroll_run=payroll_run,
            employee=self.employee1,
            base_salary=Decimal('5000.00'),
            total_allowances=Decimal('500.00'),
            gross_salary=Decimal('6000.00'),  # Incorrect - should be 5500
            total_deductions=Decimal('700.00'),
            net_salary=Decimal('4800.00'),
            total_working_days=22,
            days_worked=25  # Impossible - more than total days
        )

        validation = AdvancedPayrollCalculationUtils.validate_payroll_calculation(payroll_record)

        self.assertFalse(validation['is_valid'])
        self.assertGreater(len(validation['errors']), 0)


class PayrollReportingManagerTestCase(BasePayrollTestCase):
    """Test cases for PayrollReportingManager"""

    def setUp(self):
        super().setUp()
        self.reporting_manager = PayrollReportingManager(self.company.id)

        # Create test payroll run with records
        self.payroll_run = PayrollRun.objects.create(
            company=self.company,
            pay_period=self.pay_period,
            run_name='Test Report',
            status='FINALIZED',
            total_employees=2,
            total_gross_pay=Decimal('11000.00'),
            total_deductions=Decimal('1400.00'),
            total_net_pay=Decimal('9600.00')
        )

        PayrollRecord.objects.create(
            payroll_run=self.payroll_run,
            employee=self.employee1,
            base_salary=Decimal('5000.00'),
            total_allowances=Decimal('500.00'),
            gross_salary=Decimal('5500.00'),
            total_deductions=Decimal('700.00'),
            net_salary=Decimal('4800.00')
        )

        PayrollRecord.objects.create(
            payroll_run=self.payroll_run,
            employee=self.employee2,
            base_salary=Decimal('5000.00'),
            total_allowances=Decimal('500.00'),
            gross_salary=Decimal('5500.00'),
            total_deductions=Decimal('700.00'),
            net_salary=Decimal('4800.00')
        )

    def test_generate_payroll_summary_report(self):
        """Test generating payroll summary report"""
        report = self.reporting_manager.generate_payroll_summary_report(self.payroll_run.id)

        self.assertIn('basic_summary', report)
        self.assertIn('department_breakdown', report)
        self.assertIn('statistical_analysis', report)

        basic_summary = report['basic_summary']
        self.assertEqual(basic_summary['financial_summary']['total_employees'], 2)
        self.assertEqual(Decimal(basic_summary['financial_summary']['total_gross_pay']), Decimal('11000.00'))

    def test_generate_comparative_payroll_report(self):
        """Test generating comparative payroll report"""
        # Create second payroll run
        pay_period2 = PayPeriod.objects.create(
            company=self.company,
            period_name='February 2025',
            start_date=date(2025, 2, 1),
            end_date=date(2025, 2, 28),
            payment_date=date(2025, 3, 5),
            status='CLOSED'
        )

        payroll_run2 = PayrollRun.objects.create(
            company=self.company,
            pay_period=pay_period2,
            run_name='Test Report 2',
            status='FINALIZED',
            total_employees=2,
            total_gross_pay=Decimal('12000.00'),
            total_net_pay=Decimal('10000.00')
        )

        report = self.reporting_manager.generate_comparative_payroll_report(
            [self.payroll_run.id, payroll_run2.id]
        )

        self.assertIn('comparison_data', report)
        self.assertIn('trends', report)
        self.assertEqual(len(report['comparison_data']), 2)

    def test_generate_employee_payroll_history(self):
        """Test generating employee payroll history"""
        report = self.reporting_manager.generate_employee_payroll_history(
            self.employee1.employee_id
        )

        self.assertIn('employee_info', report)
        self.assertIn('payroll_history', report)
        self.assertIn('summary_stats', report)

        self.assertEqual(report['employee_info']['employee_id'], 'EMP001')
        self.assertEqual(len(report['payroll_history']), 1)

    def test_generate_payroll_cost_analysis(self):
        """Test generating payroll cost analysis"""
        report = self.reporting_manager.generate_payroll_cost_analysis(
            start_date=date(2025, 1, 1),
            end_date=date(2025, 1, 31)
        )

        self.assertIn('summary', report)
        self.assertIn('monthly_trend', report)
        self.assertIn('department_costs', report)

        self.assertGreater(report['summary']['total_payroll_cost'], 0)


class PayrollAnalyticsManagerTestCase(BasePayrollTestCase):
    """Test cases for PayrollAnalyticsManager"""

    def setUp(self):
        super().setUp()
        self.analytics_manager = PayrollAnalyticsManager(self.company.id)

    def test_generate_payroll_dashboard_data(self):
        """Test generating payroll dashboard data"""
        dashboard = self.analytics_manager.generate_payroll_dashboard_data()

        self.assertIn('key_metrics', dashboard)
        self.assertIn('monthly_trends', dashboard)
        self.assertIn('department_distribution', dashboard)

        self.assertEqual(dashboard['key_metrics']['total_active_employees'], 2)

    def test_predict_payroll_costs_insufficient_data(self):
        """Test predicting payroll costs with insufficient data"""
        result = self.analytics_manager.predict_payroll_costs(months_ahead=3)

        self.assertIn('error', result)
        self.assertIn('Insufficient historical data', result['error'])

    def test_predict_payroll_costs_with_data(self):
        """Test predicting payroll costs with sufficient data"""
        # Create historical payroll runs
        for i in range(6):
            historical_period = PayPeriod.objects.create(
                company=self.company,
                period_name=f'Historical {i}',
                start_date=date(2024, i + 1, 1),
                end_date=date(2024, i + 1, 28),
                payment_date=date(2024, i + 1, 5),
                status='CLOSED'
            )

            PayrollRun.objects.create(
                company=self.company,
                pay_period=historical_period,
                run_name=f'Historical {i}',
                status='FINALIZED',
                total_gross_pay=Decimal(str(10000 + i * 500)),
                total_net_pay=Decimal(str(8000 + i * 400)),
                total_employees=2
            )

        result = self.analytics_manager.predict_payroll_costs(months_ahead=3)

        self.assertIn('predictions', result)
        self.assertIn('historical_average', result)
        self.assertEqual(len(result['predictions']), 3)


class PayrollValidationManagerTestCase(BasePayrollTestCase):
    """Test cases for PayrollValidationManager"""

    def setUp(self):
        super().setUp()

        # Create payroll run with records
        self.payroll_run = PayrollRun.objects.create(
            company=self.company,
            pay_period=self.pay_period,
            run_name='Validation Test',
            status='CALCULATED',
            total_employees=2,
            total_gross_pay=Decimal('11000.00'),
            total_deductions=Decimal('1400.00'),
            total_net_pay=Decimal('9600.00')
        )

        PayrollRecord.objects.create(
            payroll_run=self.payroll_run,
            employee=self.employee1,
            gross_salary=Decimal('5500.00'),
            total_deductions=Decimal('700.00'),
            net_salary=Decimal('4800.00')
        )

        PayrollRecord.objects.create(
            payroll_run=self.payroll_run,
            employee=self.employee2,
            gross_salary=Decimal('5500.00'),
            total_deductions=Decimal('700.00'),
            net_salary=Decimal('4800.00')
        )

    def test_validate_payroll_run_consistency(self):
        """Test validating payroll run consistency"""
        validation = PayrollValidationManager.validate_payroll_run_consistency(self.payroll_run)

        self.assertTrue(validation['is_valid'])
        self.assertEqual(len(validation['errors']), 0)
        self.assertEqual(validation['summary']['employees'], 2)

    def test_validate_payroll_run_inconsistency(self):
        """Test validating payroll run with inconsistencies"""
        # Create inconsistent totals
        self.payroll_run.total_gross_pay = Decimal('15000.00')  # Wrong total
        self.payroll_run.save()

        validation = PayrollValidationManager.validate_payroll_run_consistency(self.payroll_run)

        self.assertFalse(validation['is_valid'])
        self.assertGreater(len(validation['errors']), 0)

    def test_validate_employee_payment_methods(self):
        """Test validating employee payment methods"""
        # Create payment methods for employees
        PaymentMethod.objects.create(
            employee=self.employee1,
            method_type='BANK',
            credentials={
                'bank_name': 'Test Bank',
                'branch_name': 'Main',
                'account_number': '123456',
                'routing_number': '021000021',
                'swift_code': 'TEST'
            },
            is_primary=True,
            is_active=True
        )

        PaymentMethod.objects.create(
            employee=self.employee2,
            method_type='BANK',
            credentials={
                'bank_name': 'Test Bank',
                'branch_name': 'Main',
                'account_number': '654321',
                'routing_number': '021000021',
                'swift_code': 'TEST'
            },
            is_primary=True,
            is_active=True
        )

        validation = PayrollValidationManager.validate_employee_payment_methods(self.payroll_run)

        self.assertTrue(validation['is_valid'])
        self.assertEqual(len(validation['employees_without_payment_method']), 0)

    def test_validate_employee_payment_methods_missing(self):
        """Test validating with missing payment methods"""
        validation = PayrollValidationManager.validate_employee_payment_methods(self.payroll_run)

        self.assertFalse(validation['is_valid'])
        self.assertEqual(len(validation['employees_without_payment_method']), 2)


class PayrollIntegrationTestCase(BasePayrollTestCase):
    """Integration test cases for complete payroll scenarios"""

    def test_complete_payroll_workflow(self):
        """Test complete payroll workflow from creation to payment"""
        # Step 1: Create payroll run
        url = '/api/service_payroll/payroll-runs/create/'
        data = {
            'company': self.company.id,
            'pay_period': self.pay_period.id,
            'run_name': 'Integration Test Payroll'
        }
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        payroll_run_id = response.data['id']

        # Step 2: Calculate payroll
        url = f'/api/service_payroll/payroll-runs/{payroll_run_id}/calculate/'
        data = {
            'include_overtime': True,
            'include_bonuses': True,
            'include_loans': True,
            'include_advances': True
        }
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        # Step 3: Approve payroll
        url = f'/api/service_payroll/payroll-runs/{payroll_run_id}/approve/'
        data = {
            'approved_by': self.employee1.employee_id,
            'approval_notes': 'Integration test approval'
        }
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        # Step 4: Finalize payroll
        url = f'/api/service_payroll/payroll-runs/{payroll_run_id}/finalize/'
        response = self.client.post(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        # Step 5: Mark as paid
        url = f'/api/service_payroll/payroll-runs/{payroll_run_id}/mark-paid/'
        data = {'payment_date': '2025-02-05'}
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        # Verify final state
        payroll_run = PayrollRun.objects.get(id=payroll_run_id)
        self.assertEqual(payroll_run.status, 'PAID')
        self.assertEqual(payroll_run.payroll_records.count(), 2)

        # Verify audit logs were created for each step
        logs = CRUDLog.objects.filter(model_name='PayrollRun').order_by('timestamp')
        self.assertGreaterEqual(logs.count(), 5)  # Create, Calculate, Approve, Finalize, Mark Paid

    def test_payroll_with_overtime_and_bonuses(self):
        """Test payroll calculation with overtime and bonuses"""
        # Create bonus type and record
        bonus_type = BonusType.objects.create(
            company=self.company,
            bonus_name='Performance Bonus',
            bonus_code='PERF',
            calculation_type='FIXED',
            is_active=True
        )

        BonusRecord.objects.create(
            employee=self.employee1,
            bonus_type=bonus_type,
            bonus_amount=Decimal('1000.00'),
            bonus_date=date(2025, 1, 15),
            status='APPROVED'
        )

        # Create overtime record
        OvertimeRecord.objects.create(
            employee=self.employee1,
            overtime_date=date(2025, 1, 20),
            hours_worked=Decimal('8.0'),
            hourly_rate=Decimal('30.00'),
            total_amount=Decimal('360.00'),
            status='APPROVED'
        )

        # Create and calculate payroll
        payroll_run = PayrollRun.objects.create(
            company=self.company,
            pay_period=self.pay_period,
            run_name='Overtime Bonus Test',
            status='DRAFT'
        )

        url = f'/api/service_payroll/payroll-runs/{payroll_run.id}/calculate/'
        response = self.client.post(url, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        # Verify overtime and bonus were included
        payroll_record = PayrollRecord.objects.get(
            payroll_run=payroll_run,
            employee=self.employee1
        )

        self.assertEqual(payroll_record.total_overtime, Decimal('360.00'))
        self.assertEqual(payroll_record.total_bonuses, Decimal('1000.00'))

        # Verify line items were created
        overtime_items = payroll_record.line_items.filter(line_item_type='OVERTIME')
        bonus_items = payroll_record.line_items.filter(line_item_type='BONUS')

        self.assertEqual(overtime_items.count(), 1)
        self.assertEqual(bonus_items.count(), 1)

    def test_payroll_with_loans_and_advances(self):
        """Test payroll calculation with loan and advance deductions"""
        # Create loan type and loan
        loan_type = LoanType.objects.create(
            company=self.company,
            loan_name='Emergency Loan',
            loan_code='EMERGENCY',
            max_amount=Decimal('10000.00'),
            max_installments=12,
            interest_rate=Decimal('5.00'),
            is_active=True
        )

        EmployeeLoan.objects.create(
            employee=self.employee1,
            loan_type=loan_type,
            loan_amount=Decimal('6000.00'),
            interest_rate=Decimal('5.00'),
            total_installments=12,
            installment_amount=Decimal('500.00'),
            remaining_balance=Decimal('5000.00'),
            repayment_start_date=date(2025, 1, 1),
            status='ACTIVE'
        )

        # Create salary advance
        SalaryAdvance.objects.create(
            employee=self.employee1,
            advance_amount=Decimal('2000.00'),
            advance_date=date(2024, 12, 15),
            recovery_installments=4,
            installment_amount=Decimal('500.00'),
            remaining_balance=Decimal('1500.00'),
            status='APPROVED'
        )

        # Create and calculate payroll
        payroll_run = PayrollRun.objects.create(
            company=self.company,
            pay_period=self.pay_period,
            run_name='Loan Advance Test',
            status='DRAFT'
        )

        url = f'/api/service_payroll/payroll-runs/{payroll_run.id}/calculate/'
        response = self.client.post(url, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        # Verify deductions were applied
        payroll_record = PayrollRecord.objects.get(
            payroll_run=payroll_run,
            employee=self.employee1
        )

        self.assertEqual(payroll_record.loan_deductions, Decimal('500.00'))
        self.assertEqual(payroll_record.advance_deductions, Decimal('500.00'))

        # Verify line items
        loan_items = payroll_record.line_items.filter(line_item_type='LOAN')
        advance_items = payroll_record.line_items.filter(line_item_type='ADVANCE')

        self.assertEqual(loan_items.count(), 1)
        self.assertEqual(advance_items.count(), 1)


class AuditLogTestCase(BasePayrollTestCase):
    """Test cases for audit logging functionality"""

    def test_audit_log_creation_on_payroll_operations(self):
        """Test that audit logs are created for all payroll operations"""
        initial_log_count = CRUDLog.objects.count()

        # Create payroll run
        url = '/api/service_payroll/payroll-runs/create/'
        data = {
            'company': self.company.id,
            'pay_period': self.pay_period.id,
            'run_name': 'Audit Test'
        }
        self.client.post(url, data, format='json')

        # Check CREATE log was created
        create_log = CRUDLog.objects.filter(action='CREATE', model_name='PayrollRun').last()
        self.assertIsNotNone(create_log)
        self.assertEqual(create_log.user, self.user)
        self.assertIn('run_name', create_log.changes)

        # Read payroll run
        payroll_run = PayrollRun.objects.last()
        url = f'/api/service_payroll/payroll-runs/{payroll_run.id}/fetch-payroll-run/'
        self.client.get(url)

        # Check READ log
        read_log = CRUDLog.objects.filter(action='READ', model_name='PayrollRun').last()
        self.assertIsNotNone(read_log)
        self.assertEqual(read_log.record_id, str(payroll_run.id))

        # Update payroll run
        url = f'/api/service_payroll/payroll-runs/{payroll_run.id}/update/'
        data = {'run_name': 'Updated Audit Test'}
        self.client.put(url, data, format='json')

        # Check UPDATE log
        update_log = CRUDLog.objects.filter(action='UPDATE', model_name='PayrollRun').last()
        self.assertIsNotNone(update_log)
        self.assertIn('run_name', update_log.changes)
        self.assertEqual(update_log.changes['run_name']['old'], 'Audit Test')
        self.assertEqual(update_log.changes['run_name']['new'], 'Updated Audit Test')

        # Verify significantly more logs were created
        final_log_count = CRUDLog.objects.count()
        self.assertGreater(final_log_count - initial_log_count, 2)

    def test_audit_log_ip_address_capture(self):
        """Test that IP addresses are captured in audit logs"""
        url = '/api/service_payroll/payroll-runs/fetch-all/'
        self.client.get(url, HTTP_X_FORWARDED_FOR='192.168.1.100')

        log = CRUDLog.objects.last()
        self.assertIsNotNone(log.ip_address)

    def test_audit_log_user_agent_capture(self):
        """Test that user agents are captured in audit logs"""
        url = '/api/service_payroll/payroll-runs/fetch-all/'
        self.client.get(url, HTTP_USER_AGENT='Test User Agent')

        log = CRUDLog.objects.last()
        self.assertEqual(log.user_agent, 'Test User Agent')


class PayrollErrorHandlingTestCase(BasePayrollTestCase):
    """Test cases for error handling scenarios"""

    def test_invalid_payroll_run_id(self):
        """Test handling of invalid payroll run ID"""
        url = '/api/service_payroll/payroll-runs/999/fetch-payroll-run/'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_invalid_json_data(self):
        """Test handling of invalid JSON data"""
        url = '/api/service_payroll/payroll-runs/create/'
        response = self.client.post(
            url,
            'invalid json data',
            content_type='application/json'
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_missing_required_fields(self):
        """Test handling of missing required fields"""
        url = '/api/service_payroll/payroll-runs/create/'
        data = {'run_name': 'Test'}  # Missing company and pay_period

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('company', str(response.data) + str(response.content))

    def test_unauthorized_access(self):
        """Test handling of unauthorized access"""
        self.client.logout()

        url = '/api/service_payroll/payroll-runs/fetch-all/'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_payroll_calculation_with_missing_salary_structure(self):
        """Test payroll calculation when employee has no salary structure"""
        # Remove employee from salary structure
        self.salary_structure.employees.remove(self.employee1)

        payroll_run = PayrollRun.objects.create(
            company=self.company,
            pay_period=self.pay_period,
            run_name='Error Test',
            status='DRAFT'
        )

        url = f'/api/service_payroll/payroll-runs/{payroll_run.id}/calculate/'
        response = self.client.post(url, format='json')

        # Should still succeed but with warnings
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        # Only employee2 should have a record
        self.assertEqual(payroll_run.payroll_records.count(), 1)
        record = payroll_run.payroll_records.first()
        self.assertEqual(record.employee, self.employee2)