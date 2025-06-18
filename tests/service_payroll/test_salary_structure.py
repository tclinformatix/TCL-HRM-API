from django.test import TestCase
from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase
from rest_framework import status
from decimal import Decimal
from audit.models import CRUDLog
from business_company.models import Company
from service_payroll.models import (
    SalaryStructure, SalaryStructureAllowance, SalaryStructureDeduction,
    SalaryGrade, AllowanceType, DeductionType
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
        
        # Create test company
        self.company = Company.objects.create(
            name='Test Company',
            short_name='TC',
            company_type='LLC',
            email='test@company.com',
            status='ACTIVE'
        )
        
        # Create salary grade
        self.salary_grade = SalaryGrade.objects.create(
            company=self.company,
            grade_name='Grade A',
            grade_code='GA',
            min_salary=Decimal('40000.00'),
            max_salary=Decimal('80000.00'),
            description='Test grade',
            is_active=True
        )
        
        # Create allowance types
        self.allowance_type1 = AllowanceType.objects.create(
            company=self.company,
            allowance_name='Housing Allowance',
            allowance_code='HSG',
            calculation_type='FIXED',
            default_amount=Decimal('5000.00'),
            is_taxable=True,
            is_mandatory=False,
            is_active=True
        )
        
        self.allowance_type2 = AllowanceType.objects.create(
            company=self.company,
            allowance_name='Transport Allowance',
            allowance_code='TRA',
            calculation_type='PERCENTAGE',
            default_amount=Decimal('10.00'),
            is_taxable=True,
            is_mandatory=True,
            is_active=True
        )
        
        # Create deduction types
        self.deduction_type1 = DeductionType.objects.create(
            company=self.company,
            deduction_name='Income Tax',
            deduction_code='ITAX',
            category='TAX',
            calculation_type='PERCENTAGE',
            default_amount=Decimal('15.00'),
            is_mandatory=True,
            is_active=True
        )
        
        self.deduction_type2 = DeductionType.objects.create(
            company=self.company,
            deduction_name='Provident Fund',
            deduction_code='PF',
            category='STATUTORY',
            calculation_type='PERCENTAGE',
            default_amount=Decimal('10.00'),
            is_mandatory=False,
            is_active=True
        )
        
        # Create test salary structure
        self.salary_structure = SalaryStructure.objects.create(
            company=self.company,
            structure_name='Test Structure',
            salary_grade=self.salary_grade,
            base_salary=Decimal('50000.00'),
            is_active=True,
            description='Test salary structure'
        )
        
        # Create allowance and deduction for the structure
        self.structure_allowance = SalaryStructureAllowance.objects.create(
            salary_structure=self.salary_structure,
            allowance_type=self.allowance_type1,
            amount=Decimal('5000.00'),
            is_percentage=False
        )
        
        self.structure_deduction = SalaryStructureDeduction.objects.create(
            salary_structure=self.salary_structure,
            deduction_type=self.deduction_type1,
            amount=Decimal('15.00'),
            is_percentage=True
        )
        
        # Clear any existing audit logs from setup
        CRUDLog.objects.all().delete()


class SalaryStructureViewSetTestCase(BasePayrollTestCase):
    """Test cases for SalaryStructureViewSet"""
    
    def test_fetch_all_salary_structures(self):
        """Test fetching all salary structures"""
        url = '/api/service_payroll/salary-structures/fetch-all/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['structure_name'], 'Test Structure')
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'READ')
        self.assertEqual(log.model_name, 'SalaryStructure')
        self.assertEqual(log.user, self.user)
    
    def test_fetch_single_salary_structure(self):
        """Test fetching a single salary structure"""
        url = f'/api/service_payroll/salary-structures/{self.salary_structure.id}/fetch-salary-structure/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['structure_name'], 'Test Structure')
        self.assertIn('allowances', response.data)
        self.assertIn('deductions', response.data)
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'READ')
        self.assertEqual(log.record_id, str(self.salary_structure.id))
    
    def test_fetch_non_existent_salary_structure(self):
        """Test fetching non-existent salary structure"""
        url = '/api/service_payroll/salary-structures/999/fetch-salary-structure/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertIn('error', response.data)
    
    def test_create_salary_structure(self):
        """Test creating a new salary structure"""
        url = '/api/service_payroll/salary-structures/create/'
        data = {
            'company': self.company.id,
            'structure_name': 'New Structure',
            'salary_grade': self.salary_grade.id,
            'base_salary': '60000.00',
            'is_active': True,
            'description': 'New test structure'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['structure_name'], 'New Structure')
        
        # Verify in database
        self.assertTrue(SalaryStructure.objects.filter(structure_name='New Structure').exists())
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'CREATE')
        self.assertEqual(log.model_name, 'SalaryStructure')
    
    def test_create_salary_structure_invalid_data(self):
        """Test creating salary structure with invalid data"""
        url = '/api/service_payroll/salary-structures/create/'
        data = {
            'company': self.company.id,
            'base_salary': '-1000.00',  # Invalid negative salary
            'is_active': True
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_update_salary_structure(self):
        """Test updating a salary structure"""
        url = f'/api/service_payroll/salary-structures/{self.salary_structure.id}/update/'
        data = {
            'company': self.company.id,
            'structure_name': 'Updated Structure',
            'salary_grade': self.salary_grade.id,
            'base_salary': '55000.00',
            'is_active': True,
            'description': 'Updated description'
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['structure_name'], 'Updated Structure')
        
        # Verify in database
        self.salary_structure.refresh_from_db()
        self.assertEqual(self.salary_structure.structure_name, 'Updated Structure')
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'UPDATE')
        self.assertIn('structure_name', log.changes)
    
    def test_update_non_existent_salary_structure(self):
        """Test updating non-existent salary structure"""
        url = '/api/service_payroll/salary-structures/999/update/'
        data = {
            'company': self.company.id,
            'structure_name': 'Updated',
            'base_salary': '55000.00'
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
    
    def test_delete_salary_structure(self):
        """Test deleting a salary structure"""
        structure_id = self.salary_structure.id
        url = f'/api/service_payroll/salary-structures/{structure_id}/delete/'
        
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        
        # Verify deletion
        self.assertFalse(SalaryStructure.objects.filter(id=structure_id).exists())
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'DELETE')
        self.assertEqual(log.record_id, str(structure_id))
    
    def test_delete_non_existent_salary_structure(self):
        """Test deleting non-existent salary structure"""
        url = '/api/service_payroll/salary-structures/999/delete/'
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
    
    def test_get_related_data(self):
        """Test getting related data for salary structure creation"""
        url = '/api/service_payroll/salary-structures/get-related-data/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('companies', response.data)
        self.assertIn('salary_grades', response.data)
        self.assertEqual(len(response.data['companies']), 1)
        self.assertEqual(len(response.data['salary_grades']), 1)
    
    def test_unauthenticated_access(self):
        """Test unauthenticated access to endpoints"""
        self.client.logout()
        
        url = '/api/service_payroll/salary-structures/fetch-all/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)


class SalaryStructureAllowanceViewSetTestCase(BasePayrollTestCase):
    """Test cases for SalaryStructureAllowanceViewSet"""
    
    def test_fetch_all_allowances(self):
        """Test fetching all salary structure allowances"""
        url = '/api/service_payroll/salary-structure-allowances/fetch-all/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['allowance_type_name'], 'Housing Allowance')
    
    def test_fetch_allowances_by_structure(self):
        """Test fetching allowances for a specific structure"""
        url = f'/api/service_payroll/salary-structure-allowances/fetch-by-structure/?structure_id={self.salary_structure.id}'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['salary_structure'], self.salary_structure.id)
    
    def test_fetch_allowances_by_structure_missing_param(self):
        """Test fetching allowances without structure_id parameter"""
        url = '/api/service_payroll/salary-structure-allowances/fetch-by-structure/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('structure_id parameter is required', response.data['error'])
    
    def test_fetch_single_allowance(self):
        """Test fetching a single allowance"""
        url = f'/api/service_payroll/salary-structure-allowances/{self.structure_allowance.id}/fetch-allowance/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['allowance_type'], self.allowance_type1.id)
    
    def test_create_allowance(self):
        """Test creating a new allowance"""
        url = '/api/service_payroll/salary-structure-allowances/create/'
        data = {
            'salary_structure': self.salary_structure.id,
            'allowance_type': self.allowance_type2.id,
            'amount': '10.00',
            'is_percentage': True
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['allowance_type'], self.allowance_type2.id)
        
        # Verify in database
        self.assertTrue(SalaryStructureAllowance.objects.filter(
            salary_structure=self.salary_structure,
            allowance_type=self.allowance_type2
        ).exists())
    
    def test_create_duplicate_allowance(self):
        """Test creating duplicate allowance"""
        url = '/api/service_payroll/salary-structure-allowances/create/'
        data = {
            'salary_structure': self.salary_structure.id,
            'allowance_type': self.allowance_type1.id,  # Already exists
            'amount': '6000.00',
            'is_percentage': False
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        # Check for Django's unique constraint error message
        self.assertIn('unique', str(response.data).lower())
    
    def test_update_allowance(self):
        """Test updating an allowance"""
        url = f'/api/service_payroll/salary-structure-allowances/{self.structure_allowance.id}/update/'
        data = {
            'salary_structure': self.salary_structure.id,
            'allowance_type': self.allowance_type1.id,
            'amount': '7000.00',
            'is_percentage': False
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['amount'], '7000.00')
        
        # Verify in database
        self.structure_allowance.refresh_from_db()
        self.assertEqual(self.structure_allowance.amount, Decimal('7000.00'))
    
    def test_delete_allowance(self):
        """Test deleting an allowance"""
        allowance_id = self.structure_allowance.id
        url = f'/api/service_payroll/salary-structure-allowances/{allowance_id}/delete/'
        
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        
        # Verify deletion
        self.assertFalse(SalaryStructureAllowance.objects.filter(id=allowance_id).exists())
    
    def test_get_allowance_types(self):
        """Test getting allowance types for a company"""
        url = f'/api/service_payroll/salary-structure-allowances/get-allowance-types/?company_id={self.company.id}'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 2)  # Two allowance types created
    
    def test_get_allowance_types_missing_param(self):
        """Test getting allowance types without company_id"""
        url = '/api/service_payroll/salary-structure-allowances/get-allowance-types/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('company_id parameter is required', response.data['error'])


class SalaryStructureDeductionViewSetTestCase(BasePayrollTestCase):
    """Test cases for SalaryStructureDeductionViewSet"""
    
    def test_fetch_all_deductions(self):
        """Test fetching all salary structure deductions"""
        url = '/api/service_payroll/salary-structure-deductions/fetch-all/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['deduction_type_name'], 'Income Tax')
    
    def test_fetch_deductions_by_structure(self):
        """Test fetching deductions for a specific structure"""
        url = f'/api/service_payroll/salary-structure-deductions/fetch-by-structure/?structure_id={self.salary_structure.id}'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['salary_structure'], self.salary_structure.id)
    
    def test_fetch_single_deduction(self):
        """Test fetching a single deduction"""
        url = f'/api/service_payroll/salary-structure-deductions/{self.structure_deduction.id}/fetch-deduction/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['deduction_type'], self.deduction_type1.id)
    
    def test_create_deduction(self):
        """Test creating a new deduction"""
        url = '/api/service_payroll/salary-structure-deductions/create/'
        data = {
            'salary_structure': self.salary_structure.id,
            'deduction_type': self.deduction_type2.id,
            'amount': '10.00',
            'is_percentage': True
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['deduction_type'], self.deduction_type2.id)
        
        # Verify in database
        self.assertTrue(SalaryStructureDeduction.objects.filter(
            salary_structure=self.salary_structure,
            deduction_type=self.deduction_type2
        ).exists())
    
    def test_create_duplicate_deduction(self):
        """Test creating duplicate deduction"""
        url = '/api/service_payroll/salary-structure-deductions/create/'
        data = {
            'salary_structure': self.salary_structure.id,
            'deduction_type': self.deduction_type1.id,  # Already exists
            'amount': '20.00',
            'is_percentage': True
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        # Check for Django's unique constraint error message
        self.assertIn('unique', str(response.data).lower())
    
    def test_update_deduction(self):
        """Test updating a deduction"""
        url = f'/api/service_payroll/salary-structure-deductions/{self.structure_deduction.id}/update/'
        data = {
            'salary_structure': self.salary_structure.id,
            'deduction_type': self.deduction_type1.id,
            'amount': '20.00',
            'is_percentage': True
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['amount'], '20.00')
        
        # Verify in database
        self.structure_deduction.refresh_from_db()
        self.assertEqual(self.structure_deduction.amount, Decimal('20.00'))
    
    def test_delete_deduction(self):
        """Test deleting a deduction"""
        deduction_id = self.structure_deduction.id
        url = f'/api/service_payroll/salary-structure-deductions/{deduction_id}/delete/'
        
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        
        # Verify deletion
        self.assertFalse(SalaryStructureDeduction.objects.filter(id=deduction_id).exists())
    
    def test_get_deduction_types(self):
        """Test getting deduction types for a company"""
        url = f'/api/service_payroll/salary-structure-deductions/get-deduction-types/?company_id={self.company.id}'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 2)  # Two deduction types created


class SalaryStructureAdvancedViewSetTestCase(BasePayrollTestCase):
    """Test cases for SalaryStructureAdvancedViewSet"""
    
    def test_copy_structure_utils_directly(self):
        """Test the utils copy function directly"""
        from service_payroll.utils_salary_structure import SalaryStructureUtils
        
        # Test the utility function directly
        try:
            new_structure = SalaryStructureUtils.copy_salary_structure(
                source_structure=self.salary_structure,
                new_name='Direct Utils Test',
                copy_allowances=True,
                copy_deductions=True
            )
            
            self.assertEqual(new_structure.structure_name, 'Direct Utils Test')
            self.assertEqual(new_structure.base_salary, self.salary_structure.base_salary)
            self.assertEqual(new_structure.salarystructureallowance_set.count(), 1)
            self.assertEqual(new_structure.salarystructurededuction_set.count(), 1)
            
        except Exception as e:
            import traceback
            print(f"Utils function error: {str(e)}")
            print(f"Traceback: {traceback.format_exc()}")
            self.fail(f"Utils function failed: {str(e)}")
    
    def test_copy_structure(self):
        """Test copying a salary structure"""
        url = f'/api/service_payroll/salary-structures-advanced/{self.salary_structure.id}/copy-structure/'
        data = {
            'new_name': 'Copied Structure',
            'copy_allowances': True,
            'copy_deductions': True
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['structure_name'], 'Copied Structure')
        
        # Verify copied structure exists
        copied_structure = SalaryStructure.objects.get(structure_name='Copied Structure')
        self.assertEqual(copied_structure.base_salary, self.salary_structure.base_salary)
        
        # Verify allowances and deductions were copied
        self.assertEqual(copied_structure.salarystructureallowance_set.count(), 1)
        self.assertEqual(copied_structure.salarystructurededuction_set.count(), 1)
    
    def test_copy_structure_missing_name(self):
        """Test copying structure without new name"""
        url = f'/api/service_payroll/salary-structures-advanced/{self.salary_structure.id}/copy-structure/'
        data = {
            'copy_allowances': True,
            'copy_deductions': True
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('new_name is required', response.data['error'])
    
    def test_copy_structure_duplicate_name_step_by_step(self):
        """Test copying structure with duplicate name step by step"""
        # Step 1: Verify setup
        self.assertTrue(SalaryStructure.objects.filter(
            company=self.company, 
            structure_name='Test Structure'
        ).exists(), "Setup should have created 'Test Structure'")
        
        # Step 2: Test the duplicate check logic directly
        duplicate_exists = SalaryStructure.objects.filter(
            company=self.company,
            structure_name='Test Structure'
        ).exists()
        self.assertTrue(duplicate_exists, "Direct duplicate check should return True")
        
        # Step 3: Test with a different name to ensure copy works
        url = f'/api/service_payroll/salary-structures-advanced/{self.salary_structure.id}/copy-structure/'
        data = {
            'new_name': 'Working Copy',  # Different name
            'copy_allowances': True,
            'copy_deductions': True
        }
        
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        
        # Step 4: Now test with duplicate name
        data['new_name'] = 'Test Structure'  # Same as existing
        response = self.client.post(url, data, format='json')
        
        if response.status_code != status.HTTP_400_BAD_REQUEST:
            print(f"Duplicate name test failed. Status: {response.status_code}")
            print(f"Response: {response.data}")
            
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('already exists', response.data['error'])
    
    def test_copy_structure_duplicate_name(self):
        """Test copying structure with duplicate name"""
        url = f'/api/service_payroll/salary-structures-advanced/{self.salary_structure.id}/copy-structure/'
        data = {
            'new_name': 'Test Structure',  # Same as existing
            'copy_allowances': True,
            'copy_deductions': True
        }
        
        # Verify the original structure exists
        existing_count = SalaryStructure.objects.filter(
            company=self.company,
            structure_name='Test Structure'
        ).count()
        self.assertEqual(existing_count, 1, "Original structure should exist")
        
        response = self.client.post(url, data, format='json')
        
        # Debug output for troubleshooting
        if response.status_code != status.HTTP_400_BAD_REQUEST:
            print(f"Expected 400 but got {response.status_code}")
            print(f"Response data: {response.data}")
            print(f"Response content: {response.content}")
            
            # Check what structures exist in the database
            structures = SalaryStructure.objects.filter(company=self.company)
            for struct in structures:
                print(f"Existing structure: {struct.structure_name} (company: {struct.company.name})")
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('already exists', response.data['error'])
    
    def test_calculate_salary_breakdown(self):
        """Test calculating salary breakdown"""
        url = f'/api/service_payroll/salary-structures-advanced/{self.salary_structure.id}/calculate-breakdown/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('base_salary', response.data)
        self.assertIn('allowances', response.data)
        self.assertIn('deductions', response.data)
        self.assertIn('net_salary', response.data)
        
        # Check calculations - convert Decimal to string for comparison
        self.assertEqual(str(response.data['base_salary']), '50000.00')
        self.assertEqual(len(response.data['allowances']), 1)
        self.assertEqual(len(response.data['deductions']), 1)
    
    def test_calculate_salary_breakdown_custom_base(self):
        """Test calculating salary breakdown with custom base salary"""
        url = f'/api/service_payroll/salary-structures-advanced/{self.salary_structure.id}/calculate-breakdown/?base_salary=60000.00'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(str(response.data['base_salary']), '60000.00')
    
    def test_calculate_salary_breakdown_invalid_base(self):
        """Test calculating salary breakdown with invalid base salary"""
        url = f'/api/service_payroll/salary-structures-advanced/{self.salary_structure.id}/calculate-breakdown/?base_salary=invalid'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Invalid base_salary value', response.data['error'])
    
    def test_validate_structure(self):
        """Test validating a salary structure"""
        url = f'/api/service_payroll/salary-structures-advanced/{self.salary_structure.id}/validate/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('is_valid', response.data)
        self.assertIn('errors', response.data)
        self.assertIn('warnings', response.data)
        self.assertIn('salary_breakdown', response.data)
    
    def test_bulk_update_allowances(self):
        """Test bulk updating allowances"""
        url = f'/api/service_payroll/salary-structures-advanced/{self.salary_structure.id}/bulk-update-allowances/'
        data = {
            'allowances': [
                {
                    'allowance_type_id': self.allowance_type1.id,
                    'amount': '6000.00',
                    'is_percentage': False
                },
                {
                    'allowance_type_id': self.allowance_type2.id,
                    'amount': '12.00',
                    'is_percentage': True
                }
            ]
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Verify allowances were updated
        self.salary_structure.refresh_from_db()
        self.assertEqual(self.salary_structure.salarystructureallowance_set.count(), 2)
    
    def test_bulk_update_allowances_invalid_data(self):
        """Test bulk updating allowances with invalid data"""
        url = f'/api/service_payroll/salary-structures-advanced/{self.salary_structure.id}/bulk-update-allowances/'
        data = {
            'allowances': 'invalid'  # Should be list
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('allowances must be a list', response.data['error'])
    
    def test_bulk_update_deductions(self):
        """Test bulk updating deductions"""
        url = f'/api/service_payroll/salary-structures-advanced/{self.salary_structure.id}/bulk-update-deductions/'
        data = {
            'deductions': [
                {
                    'deduction_type_id': self.deduction_type1.id,
                    'amount': '18.00',
                    'is_percentage': True
                },
                {
                    'deduction_type_id': self.deduction_type2.id,
                    'amount': '8.00',
                    'is_percentage': True
                }
            ]
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Verify deductions were updated
        self.salary_structure.refresh_from_db()
        self.assertEqual(self.salary_structure.salarystructurededuction_set.count(), 2)
    
    def test_compare_structures(self):
        """Test comparing multiple salary structures"""
        # Create another structure for comparison
        structure2 = SalaryStructure.objects.create(
            company=self.company,
            structure_name='Structure 2',
            salary_grade=self.salary_grade,
            base_salary=Decimal('55000.00'),
            is_active=True
        )
        
        url = '/api/service_payroll/salary-structures-advanced/compare/'
        data = {
            'structure_ids': [self.salary_structure.id, structure2.id],
            'base_salary': '60000.00'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('comparison', response.data)
        self.assertEqual(len(response.data['comparison']), 2)
        self.assertEqual(response.data['base_salary_used'], '60000.00')
    
    def test_compare_structures_insufficient_ids(self):
        """Test comparing with insufficient structure IDs"""
        url = '/api/service_payroll/salary-structures-advanced/compare/'
        data = {
            'structure_ids': [self.salary_structure.id]  # Only one ID
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('At least 2 structure IDs are required', response.data['error'])
    
    def test_compare_structures_invalid_id(self):
        """Test comparing with invalid structure ID"""
        url = '/api/service_payroll/salary-structures-advanced/compare/'
        data = {
            'structure_ids': [self.salary_structure.id, 999]  # Invalid ID
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertIn('not found', response.data['error'])
    
    def test_get_company_structures_summary(self):
        """Test getting company structures summary"""
        url = f'/api/service_payroll/salary-structures-advanced/company-summary/?company_id={self.company.id}'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('structures', response.data)
        self.assertIn('total_structures', response.data)
        self.assertEqual(response.data['company_id'], str(self.company.id))
        self.assertEqual(response.data['total_structures'], 1)
    
    def test_get_company_structures_summary_missing_param(self):
        """Test getting company structures summary without company_id"""
        url = '/api/service_payroll/salary-structures-advanced/company-summary/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('company_id parameter is required', response.data['error'])


class AuditLogTestCase(BasePayrollTestCase):
    """Test cases for audit logging functionality"""
    
    def test_audit_log_creation(self):
        """Test that audit logs are created for all actions"""
        # Create
        url = '/api/service_payroll/salary-structures/create/'
        self.client.post(url, {
            'company': self.company.id,
            'structure_name': 'Audit Test',
            'base_salary': '45000.00',
            'is_active': True
        })
        
        create_log = CRUDLog.objects.filter(action='CREATE').last()
        self.assertIsNotNone(create_log)
        self.assertEqual(create_log.model_name, 'SalaryStructure')
        self.assertEqual(create_log.user, self.user)
        
        # Read
        structure = SalaryStructure.objects.get(structure_name='Audit Test')
        url = f'/api/service_payroll/salary-structures/{structure.id}/fetch-salary-structure/'
        self.client.get(url)
        
        read_log = CRUDLog.objects.filter(action='READ').last()
        self.assertIsNotNone(read_log)
        self.assertEqual(read_log.record_id, str(structure.id))
        
        # Update
        url = f'/api/service_payroll/salary-structures/{structure.id}/update/'
        self.client.put(url, {
            'company': self.company.id,
            'structure_name': 'Audit Test Updated',
            'base_salary': '50000.00',
            'is_active': True
        })
        
        update_log = CRUDLog.objects.filter(action='UPDATE').last()
        self.assertIsNotNone(update_log)
        self.assertIn('structure_name', update_log.changes)
        
        # Delete
        url = f'/api/service_payroll/salary-structures/{structure.id}/delete/'
        self.client.delete(url)
        
        delete_log = CRUDLog.objects.filter(action='DELETE').last()
        self.assertIsNotNone(delete_log)
        self.assertEqual(delete_log.changes['structure_name'], 'Audit Test Updated')
    
    def test_audit_log_ip_address(self):
        """Test that IP address is captured in audit logs"""
        url = '/api/service_payroll/salary-structures/fetch-all/'
        self.client.get(url)
        
        log = CRUDLog.objects.last()
        self.assertIsNotNone(log.ip_address)
    
    def test_audit_log_user_agent(self):
        """Test that user agent is captured in audit logs"""
        url = '/api/service_payroll/salary-structures/fetch-all/'
        self.client.get(url, HTTP_USER_AGENT='TestUserAgent/1.0')
        
        log = CRUDLog.objects.last()
        self.assertEqual(log.user_agent, 'TestUserAgent/1.0')


class ErrorHandlingTestCase(BasePayrollTestCase):
    """Test cases for error handling"""
    
    def test_invalid_json_format(self):
        """Test handling of invalid JSON in request"""
        url = '/api/service_payroll/salary-structures/create/'
        response = self.client.post(
            url,
            'invalid json',
            content_type='application/json'
        )
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_missing_required_fields(self):
        """Test handling of missing required fields"""
        url = '/api/service_payroll/salary-structures/create/'
        data = {
            'is_active': True  # Missing required 'company' field
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('company', str(response.data))
    
    def test_invalid_foreign_key(self):
        """Test handling of invalid foreign key references"""
        url = '/api/service_payroll/salary-structures/create/'
        data = {
            'company': 999,  # Non-existent company
            'structure_name': 'Test Structure',
            'base_salary': '50000.00'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_negative_salary_validation(self):
        """Test validation of negative salary amounts"""
        url = '/api/service_payroll/salary-structures/create/'
        data = {
            'company': self.company.id,
            'structure_name': 'Invalid Structure',
            'base_salary': '-1000.00',  # Negative amount
            'is_active': True
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_percentage_validation(self):
        """Test validation of percentage amounts"""
        url = '/api/service_payroll/salary-structure-allowances/create/'
        data = {
            'salary_structure': self.salary_structure.id,
            'allowance_type': self.allowance_type1.id,
            'amount': '150.00',  # >100% if is_percentage=True
            'is_percentage': True
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)