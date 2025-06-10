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
from service_payroll.models import (
    PayrollSettings, SalaryGrade, AllowanceType, DeductionType, SalaryStructure,
    SalaryStructureAllowance, SalaryStructureDeduction, EmployeeSalaryStructure,
    EmployeeAllowance, EmployeeDeduction
)

User = get_user_model()

class BasePayrollTestCase(APITestCase):
    """Base test case with common setup for payroll tests"""
    
    def setUp(self):
        # Create test user and authenticate
        self.user = User.objects.create_user(
            username='testuser',
            password='testpass123',
            email='test@example.com'
        )
        self.client.force_authenticate(user=self.user)
        
        # Create base test data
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
        
        # Create employees
        self.employee1 = EmployeeBasicInformation.objects.create(
            employee_id='EMP001',
            employee_first_name='John',
            employee_last_name='Doe',
            employee_company=self.company,
            employee_working_location=self.location,
            employee_department=self.department,
            employee_designation=self.designation,
            employee_joining_date=date.today() - timedelta(days=30)
        )
        
        self.employee2 = EmployeeBasicInformation.objects.create(
            employee_id='EMP002',
            employee_first_name='Jane',
            employee_last_name='Smith',
            employee_company=self.company,
            employee_working_location=self.location,
            employee_department=self.department,
            employee_designation=self.designation,
            employee_joining_date=date.today() - timedelta(days=60)
        )
        
        # Create payroll settings
        self.payroll_settings = PayrollSettings.objects.create(
            company=self.company,
            payroll_frequency='MONTHLY',
            currency='USD'
        )
        
        # Create salary grade
        self.salary_grade = SalaryGrade.objects.create(
            company=self.company,
            grade_name='Grade A',
            grade_code='GA',
            min_salary=30000,
            max_salary=60000
        )
        
        # Create allowance types
        self.allowance_type1 = AllowanceType.objects.create(
            company=self.company,
            allowance_name='Housing Allowance',
            allowance_code='HRA',
            calculation_type='FIXED',
            default_amount=5000,
            is_taxable=True
        )
        
        self.allowance_type2 = AllowanceType.objects.create(
            company=self.company,
            allowance_name='Transport Allowance',
            allowance_code='TA',
            calculation_type='FIXED',
            default_amount=2000,
            is_taxable=False
        )
        
        # Create deduction types
        self.deduction_type1 = DeductionType.objects.create(
            company=self.company,
            deduction_name='Income Tax',
            deduction_code='IT',
            category='TAX',
            calculation_type='PERCENTAGE',
            default_amount=10
        )
        
        self.deduction_type2 = DeductionType.objects.create(
            company=self.company,
            deduction_name='Provident Fund',
            deduction_code='PF',
            category='STATUTORY',
            calculation_type='PERCENTAGE',
            default_amount=12
        )
        
        # Create salary structure
        self.salary_structure = SalaryStructure.objects.create(
            company=self.company,
            structure_name='Standard Structure',
            salary_grade=self.salary_grade,
            base_salary=40000
        )
        
        # Create salary structure allowances
        self.structure_allowance1 = SalaryStructureAllowance.objects.create(
            salary_structure=self.salary_structure,
            allowance_type=self.allowance_type1,
            amount=5000,
            is_percentage=False
        )
        
        self.structure_allowance2 = SalaryStructureAllowance.objects.create(
            salary_structure=self.salary_structure,
            allowance_type=self.allowance_type2,
            amount=2000,
            is_percentage=False
        )
        
        # Create salary structure deductions
        self.structure_deduction1 = SalaryStructureDeduction.objects.create(
            salary_structure=self.salary_structure,
            deduction_type=self.deduction_type1,
            amount=10,
            is_percentage=True
        )
        
        self.structure_deduction2=SalaryStructureDeduction.objects.create(
            salary_structure=self.salary_structure,
            deduction_type=self.deduction_type2,
            amount=5,
            is_percentage=False
        )
        
        # Clear any existing audit logs from setup
        CRUDLog.objects.all().delete()

class EmployeeSalaryStructureViewSetTestCase(BasePayrollTestCase):
    """Test cases for EmployeeSalaryStructureViewSet"""
    
    def test_fetch_all_assignments(self):
        """Test fetching all employee salary structure assignments"""
        # Create test assignment
        assignment = EmployeeSalaryStructure.objects.create(
            employee=self.employee1,
            salary_structure=self.salary_structure,
            effective_from=date.today(),
            is_active=True
        )
        
        url = '/api/service_payroll/employee-salary-structures/fetch-all/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['employee'], 'EMP001')
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'READ')
        self.assertEqual(log.model_name, 'EmployeeSalaryStructure')
    
    def test_fetch_single_assignment(self):
        """Test fetching a single assignment"""
        assignment = EmployeeSalaryStructure.objects.create(
            employee=self.employee1,
            salary_structure=self.salary_structure,
            effective_from=date.today(),
            is_active=True
        )
        
        url = f'/api/service_payroll/employee-salary-structures/{assignment.id}/fetch-assignment/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        # Check if employee data is nested or just the ID
        if isinstance(response.data.get('employee'), dict):
            self.assertEqual(response.data['employee']['employee_id'], 'EMP001')
        else:
            self.assertEqual(response.data['employee'], 'EMP001')
    
    def test_fetch_assignment_not_found(self):
        """Test fetching non-existent assignment"""
        url = '/api/service_payroll/employee-salary-structures/999/fetch-assignment/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
    
    def test_fetch_by_employee(self):
        """Test fetching assignments by employee"""
        assignment = EmployeeSalaryStructure.objects.create(
            employee=self.employee1,
            salary_structure=self.salary_structure,
            effective_from=date.today(),
            is_active=True
        )
        
        url = '/api/service_payroll/employee-salary-structures/fetch-by-employee/'
        response = self.client.get(url, {'employee_id': 'EMP001'})
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
    
    def test_fetch_by_employee_missing_param(self):
        """Test fetching by employee without employee_id parameter"""
        url = '/api/service_payroll/employee-salary-structures/fetch-by-employee/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'employee_id parameter is required')
    
    def test_fetch_current_assignment(self):
        """Test fetching current active assignment"""
        assignment = EmployeeSalaryStructure.objects.create(
            employee=self.employee1,
            salary_structure=self.salary_structure,
            effective_from=date.today() - timedelta(days=10),
            is_active=True
        )
        
        url = '/api/service_payroll/employee-salary-structures/fetch-current-assignment/'
        response = self.client.get(url, {'employee_id': 'EMP001'})
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['employee']['employee_id'], 'EMP001')
    
    def test_fetch_current_assignment_not_found(self):
        """Test fetching current assignment when none exists"""
        url = '/api/service_payroll/employee-salary-structures/fetch-current-assignment/'
        response = self.client.get(url, {'employee_id': 'EMP001'})
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
    
    def test_create_assignment(self):
        """Test creating a new assignment"""
        url = '/api/service_payroll/employee-salary-structures/create/'
        data = {
            'employee': 'EMP001',
            'salary_structure': self.salary_structure.id,
            'effective_from': date.today().isoformat(),
            'custom_base_salary': '45000.00',
            'is_active': True
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(EmployeeSalaryStructure.objects.filter(employee_id='EMP001').exists())
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'CREATE')
        self.assertEqual(log.model_name, 'EmployeeSalaryStructure')
    
    def test_create_assignment_validation_error(self):
        """Test creating assignment with validation errors"""
        url = '/api/service_payroll/employee-salary-structures/create/'
        data = {
            'employee': 'EMP001',
            'salary_structure': self.salary_structure.id,
            'effective_from': date.today().isoformat(),
            'effective_to': (date.today() - timedelta(days=1)).isoformat(),  # Invalid: end before start
            'is_active': True
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_create_overlapping_assignment(self):
        """Test creating overlapping assignment"""
        # Create existing assignment
        EmployeeSalaryStructure.objects.create(
            employee=self.employee1,
            salary_structure=self.salary_structure,
            effective_from=date.today(),
            is_active=True
        )
        
        url = '/api/service_payroll/employee-salary-structures/create/'
        data = {
            'employee': 'EMP001',
            'salary_structure': self.salary_structure.id,
            'effective_from': date.today().isoformat(),
            'is_active': True
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Overlapping', response.data['error'])
    
    def test_update_assignment(self):
        """Test updating an assignment"""
        assignment = EmployeeSalaryStructure.objects.create(
            employee=self.employee1,
            salary_structure=self.salary_structure,
            effective_from=date.today(),
            is_active=True
        )
        
        url = f'/api/service_payroll/employee-salary-structures/{assignment.id}/update/'
        data = {
            'employee': 'EMP001',
            'salary_structure': self.salary_structure.id,
            'effective_from': date.today().isoformat(),
            'custom_base_salary': '50000.00',
            'is_active': True,
            'remarks': 'Updated salary'
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        assignment.refresh_from_db()
        self.assertEqual(assignment.custom_base_salary, Decimal('50000.00'))
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'UPDATE')
    
    def test_delete_assignment(self):
        """Test deleting an assignment"""
        assignment = EmployeeSalaryStructure.objects.create(
            employee=self.employee1,
            salary_structure=self.salary_structure,
            effective_from=date.today(),
            is_active=True
        )
        assignment_id = assignment.id
        
        url = f'/api/service_payroll/employee-salary-structures/{assignment_id}/delete/'
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(EmployeeSalaryStructure.objects.filter(id=assignment_id).exists())
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'DELETE')
    
    def test_deactivate_assignment(self):
        """Test deactivating an assignment"""
        assignment = EmployeeSalaryStructure.objects.create(
            employee=self.employee1,
            salary_structure=self.salary_structure,
            effective_from=date.today() - timedelta(days=30),
            is_active=True
        )
        
        url = f'/api/service_payroll/employee-salary-structures/{assignment.id}/deactivate/'
        data = {
            'effective_to': date.today().isoformat()
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        assignment.refresh_from_db()
        self.assertEqual(assignment.effective_to, date.today())
        self.assertFalse(assignment.is_active)
    
    def test_deactivate_assignment_invalid_date(self):
        """Test deactivating assignment with invalid date"""
        assignment = EmployeeSalaryStructure.objects.create(
            employee=self.employee1,
            salary_structure=self.salary_structure,
            effective_from=date.today(),
            is_active=True
        )
        
        url = f'/api/service_payroll/employee-salary-structures/{assignment.id}/deactivate/'
        data = {
            'effective_to': (date.today() - timedelta(days=1)).isoformat()  # Before start date
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_get_assignment_history(self):
        """Test getting assignment history for an employee"""
        # Create multiple assignments
        EmployeeSalaryStructure.objects.create(
            employee=self.employee1,
            salary_structure=self.salary_structure,
            effective_from=date.today() - timedelta(days=365),
            effective_to=date.today() - timedelta(days=180),
            is_active=False
        )
        
        EmployeeSalaryStructure.objects.create(
            employee=self.employee1,
            salary_structure=self.salary_structure,
            effective_from=date.today() - timedelta(days=180),
            is_active=True
        )
        
        url = '/api/service_payroll/employee-salary-structures/assignment-history/'
        response = self.client.get(url, {'employee_id': 'EMP001'})
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['employee_id'], 'EMP001')
        self.assertEqual(response.data['total_assignments'], 2)
    
    def test_get_related_data(self):
        """Test getting related data for dropdowns"""
        url = '/api/service_payroll/employee-salary-structures/related-data/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('employees', response.data)
        self.assertIn('salary_structures', response.data)
    
    def test_unauthenticated_access(self):
        """Test unauthenticated access"""
        self.client.logout()
        
        url = '/api/service_payroll/employee-salary-structures/fetch-all/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

class EmployeeAllowanceViewSetTestCase(BasePayrollTestCase):
    """Test cases for EmployeeAllowanceViewSet"""
    
    def test_fetch_all_allowances(self):
        """Test fetching all employee allowances"""
        allowance = EmployeeAllowance.objects.create(
            employee=self.employee1,
            allowance_type=self.structure_allowance1,
            amount=6000,
            effective_from=date.today(),
            is_active=True
        )
        
        url = '/api/service_payroll/employee-allowances/fetch-all/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['employee'], 'EMP001')
    
    def test_fetch_single_allowance(self):
        """Test fetching a single allowance"""
        allowance = EmployeeAllowance.objects.create(
            employee=self.employee1,
            allowance_type=self.structure_allowance1,
            amount=6000,
            effective_from=date.today(),
            is_active=True
        )
        
        url = f'/api/service_payroll/employee-allowances/{allowance.id}/fetch-allowance/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['employee'], 'EMP001')
    
    def test_fetch_by_employee(self):
        """Test fetching allowances by employee"""
        EmployeeAllowance.objects.create(
            employee=self.employee1,
            allowance_type=self.structure_allowance1,
            amount=6000,
            effective_from=date.today(),
            is_active=True
        )
        
        url = '/api/service_payroll/employee-allowances/fetch-by-employee/'
        response = self.client.get(url, {'employee_id': 'EMP001'})
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
    
    def test_fetch_by_employee_active_only(self):
        """Test fetching only active allowances by employee"""
        # Create active allowance
        EmployeeAllowance.objects.create(
            employee=self.employee1,
            allowance_type=self.structure_allowance1,
            amount=6000,
            effective_from=date.today(),
            is_active=True
        )
        
        # Create inactive allowance
        EmployeeAllowance.objects.create(
            employee=self.employee1,
            allowance_type=self.structure_allowance2,
            amount=3000,
            effective_from=date.today() - timedelta(days=100),
            effective_to=date.today() - timedelta(days=50),
            is_active=False
        )
        
        url = '/api/service_payroll/employee-allowances/fetch-by-employee/'
        response = self.client.get(url, {'employee_id': 'EMP001', 'active_only': 'true'})
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
    
    def test_create_allowance(self):
        """Test creating a new allowance"""
        url = '/api/service_payroll/employee-allowances/create/'
        data = {
            'employee': 'EMP001',
            'allowance_type': self.allowance_type1.id,
            'amount': '7000.00',
            'effective_from': date.today().isoformat(),
            'is_active': True
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(EmployeeAllowance.objects.filter(employee_id='EMP001').exists())
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'CREATE')
        self.assertEqual(log.model_name, 'EmployeeAllowance')
    
    def test_create_allowance_invalid_amount(self):
        """Test creating allowance with invalid amount"""
        url = '/api/service_payroll/employee-allowances/create/'
        data = {
            'employee': 'EMP001',
            'allowance_type': self.allowance_type1.id,
            'amount': '-1000.00',  # Negative amount
            'effective_from': date.today().isoformat(),
            'is_active': True
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_update_allowance(self):
        """Test updating an allowance"""
        allowance = EmployeeAllowance.objects.create(
            employee=self.employee1,
            allowance_type=self.structure_allowance1,
            amount=6000,
            effective_from=date.today(),
            is_active=True
        )
        
        url = f'/api/service_payroll/employee-allowances/{allowance.id}/update/'
        data = {
            'employee': 'EMP001',
            'allowance_type': self.structure_allowance1.pk,
            'amount': '8000.00',
            'effective_from': date.today().isoformat(),
            'is_active': True,
            'remarks': 'Updated allowance'
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        allowance.refresh_from_db()
        self.assertEqual(allowance.amount, Decimal('8000.00'))
    
    def test_delete_allowance(self):
        """Test deleting an allowance"""
        allowance = EmployeeAllowance.objects.create(
            employee=self.employee1,
            allowance_type=self.structure_allowance1,
            amount=6000,
            effective_from=date.today(),
            is_active=True
        )
        allowance_id = allowance.id
        
        url = f'/api/service_payroll/employee-allowances/{allowance_id}/delete/'
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(EmployeeAllowance.objects.filter(id=allowance_id).exists())
    
    def test_bulk_create_allowances(self):
        """Test bulk creating allowances"""
        url = '/api/service_payroll/employee-allowances/bulk-create/'
        data = {
            'allowances': [
                {
                    'employee': 'EMP001',
                    'allowance_type': self.allowance_type1.id,
                    'amount': '5000.00',
                    'effective_from': date.today().isoformat(),
                    'is_active': True
                },
                {
                    'employee': 'EMP001',
                    'allowance_type': self.allowance_type2.id,
                    'amount': '2500.00',
                    'effective_from': date.today().isoformat(),
                    'is_active': True
                }
            ]
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(EmployeeAllowance.objects.filter(employee_id='EMP001').count(), 2)
    
    def test_bulk_create_allowances_with_errors(self):
        """Test bulk creating allowances with validation errors"""
        url = '/api/service_payroll/employee-allowances/bulk-create/'
        data = {
            'allowances': [
                {
                    'employee': 'EMP001',
                    'allowance_type': self.allowance_type1.id,
                    'amount': '5000.00',
                    'effective_from': date.today().isoformat(),
                    'is_active': True
                },
                {
                    'employee': 'EMP001',
                    'allowance_type': self.allowance_type2.id,
                    'amount': '-1000.00',  # Invalid amount
                    'effective_from': date.today().isoformat(),
                    'is_active': True
                }
            ]
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(EmployeeAllowance.objects.count(), 0)  # Transaction rollback
    
    def test_get_allowance_types(self):
        """Test getting allowance types for a company"""
        url = '/api/service_payroll/employee-allowances/allowance-types/'
        response = self.client.get(url, {'company_id': self.company.id})
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 2)

class EmployeeDeductionViewSetTestCase(BasePayrollTestCase):
    """Test cases for EmployeeDeductionViewSet"""
    
    def test_fetch_all_deductions(self):
        """Test fetching all employee deductions"""
        deduction = EmployeeDeduction.objects.create(
            employee=self.employee1,
            deduction_type=self.structure_deduction1,
            amount=4000,
            effective_from=date.today(),
            is_active=True
        )
        
        url = '/api/service_payroll/employee-deductions/fetch-all/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['employee'], 'EMP001')
    
    def test_fetch_single_deduction(self):
        """Test fetching a single deduction"""
        deduction = EmployeeDeduction.objects.create(
            employee=self.employee1,
            deduction_type=self.structure_deduction1,
            amount=4000,
            effective_from=date.today(),
            is_active=True
        )
        
        url = f'/api/service_payroll/employee-deductions/{deduction.id}/fetch-deduction/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['employee'], 'EMP001')
    
    def test_fetch_by_employee(self):
        """Test fetching deductions by employee"""
        EmployeeDeduction.objects.create(
            employee=self.employee1,
            deduction_type=self.structure_deduction1,
            amount=4000,
            effective_from=date.today(),
            is_active=True
        )
        
        url = '/api/service_payroll/employee-deductions/fetch-by-employee/'
        response = self.client.get(url, {'employee_id': 'EMP001'})
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
    
    def test_create_deduction(self):
        """Test creating a new deduction"""
        url = '/api/service_payroll/employee-deductions/create/'
        data = {
            'employee': 'EMP001',
            'deduction_type': self.structure_deduction1.pk,
            'amount': '3500.00',
            'effective_from': date.today().isoformat(),
            'is_active': True
        }
        
        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(EmployeeDeduction.objects.filter(employee_id='EMP001').exists())
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'CREATE')
        self.assertEqual(log.model_name, 'EmployeeDeduction')
    
    def test_update_deduction(self):
        """Test updating a deduction"""
        deduction = EmployeeDeduction.objects.create(
            employee=self.employee1,
            deduction_type=self.structure_deduction1,
            amount=4000,
            effective_from=date.today(),
            is_active=True
        )
        
        url = f'/api/service_payroll/employee-deductions/{deduction.id}/update/'
        data = {
            'employee': 'EMP001',
            'deduction_type': self.structure_deduction1.pk,
            'amount': '4500.00',
            'effective_from': date.today().isoformat(),
            'is_active': True,
            'remarks': 'Updated deduction'
        }
        
        response = self.client.put(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        deduction.refresh_from_db()
        self.assertEqual(deduction.amount, Decimal('4500.00'))
    
    def test_delete_deduction(self):
        """Test deleting a deduction"""
        deduction = EmployeeDeduction.objects.create(
            employee=self.employee1,
            deduction_type=self.structure_deduction1,
            amount=4000,
            effective_from=date.today(),
            is_active=True
        )
        deduction_id = deduction.id
        
        url = f'/api/service_payroll/employee-deductions/{deduction_id}/delete/'
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        self.assertFalse(EmployeeDeduction.objects.filter(id=deduction_id).exists())
    
    def test_bulk_create_deductions(self):
        """Test bulk creating deductions"""
        url = '/api/service_payroll/employee-deductions/bulk-create/'
        data = {
            'deductions': [
                {
                    'employee': 'EMP001',
                    'deduction_type': self.structure_deduction1.pk,
                    'amount': '3000.00',
                    'effective_from': date.today().isoformat(),
                    'is_active': True
                },
                {
                    'employee': 'EMP001',
                    'deduction_type': self.structure_deduction2.pk,
                    'amount': '2000.00',
                    'effective_from': date.today().isoformat(),
                    'is_active': True
                }
            ]
        }
        
        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(EmployeeDeduction.objects.filter(employee_id='EMP001').count(), 2)
    
    def test_get_deduction_types(self):
        """Test getting deduction types for a company"""
        url = '/api/service_payroll/employee-deductions/deduction-types/'
        response = self.client.get(url, {'company_id': self.company.id})
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 2)

class EmployeeSalaryManagementViewSetTestCase(BasePayrollTestCase):
    """Test cases for EmployeeSalaryManagementViewSet"""
    
    def setUp(self):
        super().setUp()
        
        # Create employee salary assignment
        self.salary_assignment = EmployeeSalaryStructure.objects.create(
            employee=self.employee1,
            salary_structure=self.salary_structure,
            effective_from=date.today() - timedelta(days=30),
            custom_base_salary=45000,
            is_active=True
        )
        
        # Create employee allowances
        self.employee_allowance1 = EmployeeAllowance.objects.create(
            employee=self.employee1,
            allowance_type=self.structure_allowance1,
            amount=6000,
            effective_from=date.today() - timedelta(days=20),
            is_active=True
        )
        
        self.employee_allowance2 = EmployeeAllowance.objects.create(
            employee=self.employee1,
            allowance_type=self.structure_allowance2,
            amount=2500,
            effective_from=date.today() - timedelta(days=20),
            is_active=True
        )
        
        # Create employee deductions
        self.employee_deduction1 = EmployeeDeduction.objects.create(
            employee=self.employee1,
            deduction_type=self.structure_deduction1,
            amount=4500,
            effective_from=date.today() - timedelta(days=20),
            is_active=True
        )
    
    def test_get_employee_salary_breakdown(self):
        """Test getting complete salary breakdown for an employee"""
        url = '/api/service_payroll/employee-salary-management/salary-breakdown/'
        response = self.client.get(url, {'employee_id': 'EMP001'})
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        data = response.data
        self.assertEqual(data['employee_id'], 'EMP001')
        self.assertEqual(float(data['base_salary']), 45000.0)
        self.assertEqual(len(data['allowances']), 2)
        self.assertEqual(len(data['deductions']), 1)
        self.assertEqual(float(data['totals']['total_allowances']), 8500.0)
        self.assertEqual(float(data['totals']['total_deductions']), 4500.0)
        self.assertEqual(float(data['totals']['gross_salary']), 53500.0)
        self.assertEqual(float(data['totals']['net_salary']), 49000.0)
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'READ')
        self.assertEqual(log.model_name, 'EmployeeSalaryManagement')
    
    def test_get_employee_salary_breakdown_with_date(self):
        """Test getting salary breakdown for a specific date"""
        url = '/api/service_payroll/employee-salary-management/salary-breakdown/'
        calc_date = date.today().isoformat()
        response = self.client.get(url, {'employee_id': 'EMP001', 'date': calc_date})
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['calculation_date'], calc_date)
    
    def test_get_employee_salary_breakdown_missing_param(self):
        """Test getting salary breakdown without employee_id"""
        url = '/api/service_payroll/employee-salary-management/salary-breakdown/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'employee_id parameter is required')
    
    def test_get_employee_salary_breakdown_no_structure(self):
        """Test getting salary breakdown for employee without salary structure"""
        url = '/api/service_payroll/employee-salary-management/salary-breakdown/'
        response = self.client.get(url, {'employee_id': 'EMP002'})
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertIn('No active salary structure', response.data['error'])
    
    def test_get_employees_without_salary_structure(self):
        """Test getting employees without salary structure assignments"""
        url = '/api/service_payroll/employee-salary-management/employees-without-structure/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 1)
        self.assertEqual(response.data['employees'][0]['employee_id'], 'EMP002')
    
    def test_get_employees_without_salary_structure_by_company(self):
        """Test getting employees without salary structure for specific company"""
        url = '/api/service_payroll/employee-salary-management/employees-without-structure/'
        response = self.client.get(url, {'company_id': self.company.id})
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 1)
    
    def test_assign_salary_structure_to_employees(self):
        """Test bulk assigning salary structure to employees"""
        url = '/api/service_payroll/employee-salary-management/bulk-assign-structure/'
        data = {
            'employee_ids': ['EMP002'],
            'salary_structure_id': self.salary_structure.id,
            'effective_from': date.today().isoformat(),
            'custom_base_salary': '42000.00'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(len(response.data['assignments']), 1)
        self.assertEqual(len(response.data['errors']), 0)
        
        # Verify assignment was created
        self.assertTrue(
            EmployeeSalaryStructure.objects.filter(
                employee_id='EMP002',
                salary_structure=self.salary_structure
            ).exists()
        )
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'CREATE')
        self.assertEqual(log.model_name, 'EmployeeSalaryStructure')
    
    def test_assign_salary_structure_missing_params(self):
        """Test bulk assignment with missing parameters"""
        url = '/api/service_payroll/employee-salary-management/bulk-assign-structure/'
        data = {
            'employee_ids': ['EMP002'],
            'salary_structure_id': self.salary_structure.id
            # Missing effective_from
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_assign_salary_structure_overlapping(self):
        """Test bulk assignment with overlapping assignments"""
        url = '/api/service_payroll/employee-salary-management/bulk-assign-structure/'
        data = {
            'employee_ids': ['EMP001'],  # Already has assignment
            'salary_structure_id': self.salary_structure.id,
            'effective_from': date.today().isoformat()
        }
        
        response = self.client.post(url, data, format='json')
        
        # When no assignments can be created, it returns 400 with error details
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'No assignments could be created')
        self.assertEqual(len(response.data['details']), 1)
        self.assertIn('Overlapping', response.data['details'][0]['error'])

    
    def test_assign_salary_structure_mixed_results(self):
        """Test bulk assignment with mixed success and failure results"""
        url = '/api/service_payroll/employee-salary-management/bulk-assign-structure/'
        data = {
            'employee_ids': ['EMP001', 'EMP002'],  # EMP001 has assignment, EMP002 doesn't
            'salary_structure_id': self.salary_structure.id,
            'effective_from': date.today().isoformat()
        }
        
        response = self.client.post(url, data, format='json')
        
        # When some assignments succeed and some fail, it returns 201 with both lists
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(len(response.data['assignments']), 1)  # EMP002 succeeds
        self.assertEqual(len(response.data['errors']), 1)       # EMP001 fails
        self.assertIn('Overlapping', response.data['errors'][0]['error'])

    def test_assign_salary_structure_nonexistent_employee(self):
        """Test bulk assignment with non-existent employee"""
        url = '/api/service_payroll/employee-salary-management/bulk-assign-structure/'
        data = {
            'employee_ids': ['EMP999'],  # Non-existent employee
            'salary_structure_id': self.salary_structure.id,
            'effective_from': date.today().isoformat()
        }
        
        response = self.client.post(url, data, format='json')
        
        # When no assignments can be created, it returns 400 with error details
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'No assignments could be created')
        self.assertEqual(len(response.data['details']), 1)
        self.assertIn('Employee not found', response.data['details'][0]['error'])

class ErrorHandlingTestCase(BasePayrollTestCase):
    """Test cases for error handling"""
    
    def test_invalid_json_format(self):
        """Test handling of invalid JSON in request"""
        url = '/api/service_payroll/employee-salary-structures/create/'
        response = self.client.post(
            url,
            'invalid json',
            content_type='application/json'
        )
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_missing_required_fields(self):
        """Test handling of missing required fields"""
        url = '/api/service_payroll/employee-allowances/create/'
        data = {
            'amount': '5000.00'  # Missing required fields
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_invalid_foreign_key(self):
        """Test handling of invalid foreign key references"""
        url = '/api/service_payroll/employee-allowances/create/'
        data = {
            'employee': 'EMP999',  # Non-existent employee
            'allowance_type': 999,  # Non-existent allowance type
            'amount': '5000.00',
            'effective_from': date.today().isoformat(),
            'is_active': True
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_method_not_allowed(self):
        """Test handling of unsupported HTTP methods"""
        url = '/api/service_payroll/employee-allowances/fetch-all/'
        response = self.client.post(url)  # POST not allowed on this endpoint
        
        self.assertEqual(response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)

class AuditLogTestCase(BasePayrollTestCase):
    """Test cases for audit logging functionality"""
    
    def test_audit_log_creation_for_all_operations(self):
        """Test that audit logs are created for all CRUD operations"""
        # Create
        url = '/api/service_payroll/employee-allowances/create/'
        data = {
            'employee': 'EMP001',
            'allowance_type': self.allowance_type1.id,
            'amount': '5000.00',
            'effective_from': date.today().isoformat(),
            'is_active': True
        }
        self.client.post(url, data, format='json')
        
        create_log = CRUDLog.objects.filter(action='CREATE').last()
        self.assertIsNotNone(create_log)
        self.assertEqual(create_log.model_name, 'EmployeeAllowance')
        self.assertEqual(create_log.user, self.user)
        
        # Read
        allowance = EmployeeAllowance.objects.last()
        url = f'/api/service_payroll/employee-allowances/{allowance.id}/fetch-allowance/'
        self.client.get(url)
        
        read_log = CRUDLog.objects.filter(action='READ').last()
        self.assertIsNotNone(read_log)
        self.assertEqual(read_log.record_id, str(allowance.id))
        
        # Update
        url = f'/api/service_payroll/employee-allowances/{allowance.id}/update/'
        data['amount'] = '6000.00'
        self.client.put(url, data, format='json')
        
        update_log = CRUDLog.objects.filter(action='UPDATE').last()
        self.assertIsNotNone(update_log)
        self.assertIn('amount', update_log.changes)
        
        # Delete
        url = f'/api/service_payroll/employee-allowances/{allowance.id}/delete/'
        self.client.delete(url)
        
        delete_log = CRUDLog.objects.filter(action='DELETE').last()
        self.assertIsNotNone(delete_log)
    
    def test_audit_log_ip_address_capture(self):
        """Test that IP address is captured in audit logs"""
        url = '/api/service_payroll/employee-salary-structures/fetch-all/'
        self.client.get(url)
        
        log = CRUDLog.objects.last()
        self.assertIsNotNone(log.ip_address)
    
    def test_audit_log_user_agent_capture(self):
        """Test that user agent is captured in audit logs"""
        url = '/api/service_payroll/employee-salary-structures/fetch-all/'
        self.client.get(url, HTTP_USER_AGENT='TestUserAgent/1.0')
        
        log = CRUDLog.objects.last()
        self.assertEqual(log.user_agent, 'TestUserAgent/1.0')