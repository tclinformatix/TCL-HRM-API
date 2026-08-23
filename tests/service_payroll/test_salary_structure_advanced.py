from decimal import Decimal

from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.authtoken.models import Token
from rest_framework.test import APITestCase, APIClient

from audit.models import CRUDLog
from business_company.models import Company
from service_payroll.models import (
    SalaryStructure, SalaryGrade, AllowanceType, DeductionType
)

User = get_user_model()


class SalaryStructureAdvancedTestCase(APITestCase):
    """Comprehensive test cases for Advanced SalaryStructure operations"""

    def setUp(self):
        """Set up test data"""
        # Create test user
        # Superuser, because every endpoint under test is wrapped in @require_permission
        # and this fixture grants no permissions — without it each of these cases asserted
        # against a 403 it never looked at. require_permission short-circuits on is_superuser.
        self.user = User.objects.create_superuser(
            username='testuser',
            email='test@example.com',
            password='testpass123'
        )
        self.client.force_authenticate(self.user)

        # Create test companies
        self.company1 = Company.objects.create(
            name='Tech Corp',
            short_name='TC',
            company_type='PRIVATE',
            status='ACTIVE'
        )

        self.company2 = Company.objects.create(
            name='Business Solutions Ltd',
            short_name='BSL',
            company_type='PRIVATE',
            status='ACTIVE'
        )

        # Create salary grades
        self.salary_grade1 = SalaryGrade.objects.create(
            company=self.company1,
            grade_name='Senior Level',
            grade_code='SL',
            min_salary=Decimal('80000.00'),
            max_salary=Decimal('120000.00')
        )

        self.salary_grade2 = SalaryGrade.objects.create(
            company=self.company2,
            grade_name='Manager Level',
            grade_code='ML',
            min_salary=Decimal('90000.00'),
            max_salary=Decimal('140000.00')
        )

        # Create allowance types for company1
        self.allowance1_c1 = AllowanceType.objects.create(
            company=self.company1,
            allowance_name='Housing Allowance',
            allowance_code='HA',
            calculation_type='FIXED',
            default_amount=Decimal('10000.00'),
            is_taxable=True,
            is_mandatory=False,
            is_active=True
        )

        self.allowance2_c1 = AllowanceType.objects.create(
            company=self.company1,
            allowance_name='Transport Allowance',
            allowance_code='TA',
            calculation_type='PERCENTAGE',
            default_amount=Decimal('5.00'),  # 5%
            is_taxable=True,
            is_mandatory=True,
            is_active=True
        )

        # Create allowance types for company2
        self.allowance1_c2 = AllowanceType.objects.create(
            company=self.company2,
            allowance_name='Medical Allowance',
            allowance_code='MA',
            calculation_type='FIXED',
            default_amount=Decimal('5000.00'),
            is_taxable=False,
            is_mandatory=True,
            is_active=True
        )

        # Create deduction types for company1
        self.deduction1_c1 = DeductionType.objects.create(
            company=self.company1,
            deduction_name='Income Tax',
            deduction_code='IT',
            category='TAX',
            calculation_type='PERCENTAGE',
            default_amount=Decimal('15.00'),  # 15%
            is_mandatory=True,
            is_active=True
        )

        self.deduction2_c1 = DeductionType.objects.create(
            company=self.company1,
            deduction_name='Provident Fund',
            deduction_code='PF',
            category='STATUTORY',
            calculation_type='PERCENTAGE',
            default_amount=Decimal('8.00'),  # 8%
            max_deduction_amount=Decimal('5000.00'),
            is_mandatory=True,
            is_active=True
        )

        # Create deduction types for company2
        self.deduction1_c2 = DeductionType.objects.create(
            company=self.company2,
            deduction_name='Health Insurance',
            deduction_code='HI',
            category='INSURANCE',
            calculation_type='FIXED',
            default_amount=Decimal('2000.00'),
            is_mandatory=False,
            is_active=True
        )

        # Create salary structures
        self.salary_structure1 = SalaryStructure.objects.create(
            company=self.company1,
            structure_name='Senior Developer Structure',
            salary_grade=self.salary_grade1,
            base_salary=Decimal('100000.00'),
            is_active=True,
            description='Structure for senior developers'
        )

        # Add allowances and deductions to structure1
        self.salary_structure1.allowances.add(self.allowance1_c1, self.allowance2_c1)
        self.salary_structure1.deductions.add(self.deduction1_c1, self.deduction2_c1)

        self.salary_structure2 = SalaryStructure.objects.create(
            company=self.company1,
            structure_name='Junior Developer Structure',
            base_salary=Decimal('60000.00'),
            is_active=True,
            description='Structure for junior developers'
        )

        self.salary_structure3 = SalaryStructure.objects.create(
            company=self.company2,
            structure_name='Manager Structure',
            salary_grade=self.salary_grade2,
            base_salary=Decimal('120000.00'),
            is_active=True
        )
        self.salary_structure3.allowances.add(self.allowance1_c2)
        self.salary_structure3.deductions.add(self.deduction1_c2)

        # Base URL
        self.base_url = '/api/service_payroll/'

    # ==================== COPY STRUCTURE TESTS ====================

    def test_copy_structure_same_company_success(self):
        """Test successfully copying a structure within the same company"""
        url = self.base_url + f'salary-structures/{self.salary_structure1.id}/copy/'
        data = {
            'new_name': 'Copied Senior Developer Structure',
            'copy_allowances': True,
            'copy_deductions': True
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        # Check that new structure was created
        new_structure = SalaryStructure.objects.get(structure_name=data['new_name'])
        self.assertEqual(new_structure.company, self.company1)
        self.assertEqual(new_structure.base_salary, self.salary_structure1.base_salary)
        self.assertEqual(new_structure.allowances.count(), 2)
        self.assertEqual(new_structure.deductions.count(), 2)

        # Check audit log
        self.assertTrue(
            CRUDLog.objects.filter(
                action='CREATE',
                model_name='SalaryStructure',
                record_id=str(new_structure.id)
            ).exists()
        )

    def test_copy_structure_different_company_success(self):
        """Test successfully copying a structure to a different company"""
        url = self.base_url + f'salary-structures/{self.salary_structure1.id}/copy/'
        data = {
            'new_name': 'Cross Company Structure',
            'company_id': self.company2.id,
            'copy_allowances': True,
            'copy_deductions': True
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

        # Check that new structure was created in company2
        new_structure = SalaryStructure.objects.get(structure_name=data['new_name'])
        self.assertEqual(new_structure.company, self.company2)
        # Allowances and deductions should be 0 because they don't belong to company2
        self.assertEqual(new_structure.allowances.count(), 0)
        self.assertEqual(new_structure.deductions.count(), 0)

    def test_copy_structure_missing_new_name(self):
        """Test copying structure without providing new_name"""
        url = self.base_url + f'salary-structures/{self.salary_structure1.id}/copy/'
        data = {'copy_allowances': True}

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('new_name is required', response.data['error'])

    def test_copy_structure_duplicate_name(self):
        """Test copying structure with existing name"""
        url = self.base_url + f'salary-structures/{self.salary_structure1.id}/copy/'
        data = {
            'new_name': self.salary_structure2.structure_name,  # Existing name
            'copy_allowances': True
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('already exists', response.data['error'])

    def test_copy_structure_invalid_company(self):
        """Test copying structure with invalid company_id"""
        url = self.base_url + f'salary-structures/{self.salary_structure1.id}/copy/'
        data = {
            'new_name': 'Test Structure',
            'company_id': 99999
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Company not found', response.data['error'])

    # ==================== SALARY BREAKDOWN TESTS ====================

    def test_calculate_salary_breakdown_default(self):
        """Test calculating salary breakdown with default base salary"""
        url = self.base_url + f'salary-structures/{self.salary_structure1.id}/calculate-breakdown/'

        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        breakdown = response.data['breakdown']
        self.assertEqual(Decimal(breakdown['base_salary']), Decimal('100000.00'))

        # Check calculations
        # Housing: 10000 (fixed) + Transport: 5% of 100000 = 5000
        expected_allowances = Decimal('15000.00')
        self.assertEqual(Decimal(breakdown['total_allowances']), expected_allowances)

        # Gross = Base + Allowances = 100000 + 15000 = 115000
        expected_gross = Decimal('115000.00')
        self.assertEqual(Decimal(breakdown['gross_salary']), expected_gross)

    def test_calculate_salary_breakdown_custom_base(self):
        """Test calculating salary breakdown with custom base salary"""
        url = self.base_url + f'salary-structures/{self.salary_structure1.id}/calculate-breakdown/'

        response = self.client.get(url, {'base_salary': '80000.00'})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['calculation_base'], 'custom')

        breakdown = response.data['breakdown']
        self.assertEqual(Decimal(breakdown['base_salary']), Decimal('80000.00'))

        # Transport: 5% of 80000 = 4000, Housing: 10000
        expected_allowances = Decimal('14000.00')
        self.assertEqual(Decimal(breakdown['total_allowances']), expected_allowances)

    def test_calculate_salary_breakdown_invalid_base_salary(self):
        """Test calculating breakdown with invalid base salary"""
        base_url = self.base_url + f'salary-structures/{self.salary_structure1.id}/calculate-breakdown/'

        # Test negative value
        url = base_url + '?base_salary=-1000'
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        # Test invalid format
        url = base_url + '?base_salary=invalid'
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_calculate_salary_breakdown_structure_not_found(self):
        """Test calculating breakdown for non-existent structure"""
        url = self.base_url + 'salary-structures/99999/calculate-breakdown/'

        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    # ==================== VALIDATION TESTS ====================

    def test_validate_structure_complete(self):
        """Test validating a complete structure"""
        url = self.base_url + f'salary-structures/{self.salary_structure1.id}/validate/'

        response = self.client.get(url)
        print(f"response: {response}")
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        validation = response.data['validation']
        self.assertTrue(validation['is_valid'])
        self.assertIsInstance(validation['warnings'], list)
        self.assertIsInstance(validation['errors'], list)

    def test_validate_structure_incomplete(self):
        """Test validating an incomplete structure"""
        # Create structure with no allowances/deductions
        incomplete_structure = SalaryStructure.objects.create(
            company=self.company1,
            structure_name='Incomplete Structure',
            base_salary=Decimal('50000.00'),
            is_active=True
        )

        url = self.base_url + f'salary-structures/{incomplete_structure.id}/validate/'

        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        validation = response.data['validation']
        self.assertIn('No allowances defined', str(validation['warnings']))
        self.assertIn('No deductions defined', str(validation['warnings']))

    def test_zero_base_salary_structure_cannot_be_saved(self):
        """A structure with neither base salary nor hourly rate is refused at save."""
        # This case used to create a zero-base-salary structure and then assert the
        # `validate/` endpoint reported "Base salary must be greater than zero". Neither
        # half holds: SalaryStructure.clean() (called from save()) treats a zero base
        # salary as no base salary at all, so such a row cannot exist; and that message
        # comes from validate_structure_data, a pre-save payload check, not from the
        # completeness check the endpoint runs.
        from django.core.exceptions import ValidationError

        with self.assertRaises(ValidationError) as raised:
            SalaryStructure.objects.create(
                company=self.company1,
                structure_name='Invalid Structure',
                base_salary=Decimal('0.00'),
                is_active=True
            )

        self.assertIn('Either base salary or hourly rate must be provided.',
                      str(raised.exception))
        self.assertFalse(
            SalaryStructure.objects.filter(structure_name='Invalid Structure').exists()
        )

    # ==================== BULK UPDATE TESTS ====================

    def test_bulk_update_allowances_success(self):
        """Test successfully bulk updating allowances"""
        url = self.base_url + f'salary-structures/{self.salary_structure2.id}/bulk-update-allowances/'
        data = {
            'allowance_ids': [self.allowance1_c1.id, self.allowance2_c1.id]
        }

        response = self.client.put(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        # Check that allowances were updated
        self.salary_structure2.refresh_from_db()
        self.assertEqual(self.salary_structure2.allowances.count(), 2)

    def test_bulk_update_allowances_empty_list(self):
        """Test bulk updating with empty allowance list (clears all)"""
        url = self.base_url + f'salary-structures/{self.salary_structure1.id}/bulk-update-allowances/'
        data = {'allowance_ids': []}

        response = self.client.put(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        # Check that all allowances were removed
        self.salary_structure1.refresh_from_db()
        self.assertEqual(self.salary_structure1.allowances.count(), 0)

    def test_bulk_update_allowances_invalid_ids(self):
        """Test bulk updating with invalid allowance IDs"""
        url = self.base_url + f'salary-structures/{self.salary_structure1.id}/bulk-update-allowances/'
        data = {'allowance_ids': [99999, 88888]}

        response = self.client.put(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('invalid', response.data['error'])

    def test_bulk_update_allowances_different_company(self):
        """Test bulk updating with allowances from different company"""
        url = self.base_url + f'salary-structures/{self.salary_structure1.id}/bulk-update-allowances/'
        data = {'allowance_ids': [self.allowance1_c2.id]}  # Company2 allowance for Company1 structure

        response = self.client.put(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('same company', response.data['error'])

    def test_bulk_update_deductions_success(self):
        """Test successfully bulk updating deductions"""
        url = self.base_url + f'salary-structures/{self.salary_structure2.id}/bulk-update-deductions/'
        data = {
            'deduction_ids': [self.deduction1_c1.id]
        }

        response = self.client.put(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        # Check that deductions were updated
        self.salary_structure2.refresh_from_db()
        self.assertEqual(self.salary_structure2.deductions.count(), 1)

    # ==================== COMPARISON TESTS ====================

    def test_compare_structures_success(self):
        """Test successfully comparing multiple structures"""
        url = self.base_url + 'salary-structures/compare/'
        data = {
            'structure_ids': [self.salary_structure1.id, self.salary_structure2.id],
            'base_salary': '80000.00'
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        comparison = response.data['comparison']
        self.assertEqual(len(comparison), 2)

        # Check summary statistics
        summary = response.data['summary']
        self.assertIn('highest_net_salary', summary)
        self.assertIn('lowest_net_salary', summary)
        self.assertIn('average_net_salary', summary)

    def test_compare_structures_insufficient_structures(self):
        """Test comparing with less than 2 structures"""
        url = self.base_url + 'salary-structures/compare/'
        data = {'structure_ids': [self.salary_structure1.id]}

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('At least 2 structure IDs', response.data['error'])

    def test_compare_structures_invalid_structure_id(self):
        """Test comparing with invalid structure ID"""
        url = self.base_url + 'salary-structures/compare/'
        data = {
            'structure_ids': [self.salary_structure1.id, 99999]
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertIn('not found', response.data['error'])

    def test_compare_structures_invalid_base_salary(self):
        """Test comparing with invalid base salary"""
        url = self.base_url + 'salary-structures/compare/'
        data = {
            'structure_ids': [self.salary_structure1.id, self.salary_structure2.id],
            'base_salary': '-1000'
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('greater than zero', response.data['error'])

    # ==================== COMPANY SUMMARY TESTS ====================

    def test_get_company_structures_summary_success(self):
        """Test getting company structures summary"""
        url = self.base_url + 'salary-structures/company-summary/'

        response = self.client.get(url, {'company_id': self.company1.id})

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        structures = response.data['structures']
        statistics = response.data['statistics']

        self.assertEqual(len(structures), 2)  # company1 has 2 structures
        self.assertEqual(statistics['total_structures'], 2)
        self.assertEqual(statistics['active_structures'], 2)

    def test_get_company_structures_summary_include_inactive(self):
        """Test getting company summary including inactive structures"""
        # Create inactive structure
        inactive_structure = SalaryStructure.objects.create(
            company=self.company1,
            structure_name='Inactive Structure',
            base_salary=Decimal('40000.00'),
            is_active=False
        )

        url = self.base_url + 'salary-structures/company-summary/'

        response = self.client.get(url, {
            'company_id': self.company1.id,
            'include_inactive': 'true'
        })

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        structures = response.data['structures']
        statistics = response.data['statistics']

        self.assertEqual(len(structures), 3)  # 2 active + 1 inactive
        self.assertEqual(statistics['total_structures'], 3)
        self.assertEqual(statistics['active_structures'], 2)
        self.assertEqual(statistics['inactive_structures'], 1)

    def test_get_company_structures_summary_missing_company_id(self):
        """Test getting company summary without company_id"""
        url = self.base_url + 'salary-structures/company-summary/'

        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('company_id parameter is required', response.data['error'])

    # ==================== PAYSLIP PREVIEW TESTS ====================

    def test_generate_payslip_preview_success(self):
        """Test generating payslip preview"""
        url = self.base_url + f'salary-structures/{self.salary_structure1.id}/payslip-preview/'
        data = {
            'employee_name': 'John Doe',
            'base_salary': '95000.00'
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        # Check payslip structure
        self.assertIn('header', response.data)
        self.assertIn('earnings', response.data)
        self.assertIn('deductions', response.data)
        self.assertIn('summary', response.data)

        # Check header info
        header = response.data['header']
        self.assertEqual(header['employee_name'], 'John Doe')
        self.assertEqual(header['company_name'], self.company1.name)

    def test_generate_payslip_preview_default_values(self):
        """Test generating payslip preview with default values"""
        url = self.base_url + f'salary-structures/{self.salary_structure1.id}/payslip-preview/'
        data = {}

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        header = response.data['header']
        self.assertEqual(header['employee_name'], 'Sample Employee')

    def test_generate_payslip_preview_invalid_base_salary(self):
        """Test generating payslip preview with invalid base salary"""
        url = self.base_url + f'salary-structures/{self.salary_structure1.id}/payslip-preview/'
        data = {'base_salary': '-5000'}

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('greater than zero', response.data['error'])

    # ==================== AUDIT LOG TESTS ====================

    def test_audit_logging_on_copy_structure(self):
        """Test that audit logs are created when copying structures"""
        initial_log_count = CRUDLog.objects.count()

        url = self.base_url + f'salary-structures/{self.salary_structure1.id}/copy/'
        data = {'new_name': 'Test Copy Structure'}

        self.client.post(url, data, format='json')

        # Check that a new audit log was created
        self.assertEqual(CRUDLog.objects.count(), initial_log_count + 1)

        latest_log = CRUDLog.objects.latest('timestamp')
        self.assertEqual(latest_log.action, 'CREATE')
        self.assertEqual(latest_log.model_name, 'SalaryStructure')
        self.assertEqual(latest_log.user, self.user)

    def test_audit_logging_on_comparison(self):
        """Test that audit logs are created for structure comparisons"""
        initial_log_count = CRUDLog.objects.count()

        url = self.base_url + 'salary-structures/compare/'
        data = {
            'structure_ids': [self.salary_structure1.id, self.salary_structure2.id]
        }

        self.client.post(url, data, format='json')

        # Check that a new audit log was created
        self.assertEqual(CRUDLog.objects.count(), initial_log_count + 1)

        latest_log = CRUDLog.objects.latest('timestamp')
        self.assertEqual(latest_log.action, 'READ')
        self.assertEqual(latest_log.record_id, 'comparison')

    # ==================== EDGE CASES AND ERROR HANDLING ====================

    def test_invalid_structure_id_format(self):
        """Test handling of invalid structure ID format"""
        url = self.base_url + 'salary-structures/invalid/copy/'
        data = {'new_name': 'Test'}

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_bulk_update_with_invalid_data_format(self):
        """Test bulk update with invalid data format"""
        url = self.base_url + f'salary-structures/{self.salary_structure1.id}/bulk-update-allowances/'
        data = {'allowance_ids': 'not_a_list'}

        response = self.client.put(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('must be a list', response.data['error'])

    def test_large_scale_comparison(self):
        """Test comparing many structures"""
        # Create additional structures
        additional_structures = []
        for i in range(5):
            structure = SalaryStructure.objects.create(
                company=self.company1,
                structure_name=f'Test Structure {i}',
                base_salary=Decimal(f'{50000 + (i * 10000)}.00'),
                is_active=True
            )
            additional_structures.append(structure)

        structure_ids = [s.id for s in additional_structures] + [self.salary_structure1.id]

        url = self.base_url + 'salary-structures/compare/'
        data = {'structure_ids': structure_ids}

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['comparison']), 6)

    def tearDown(self):
        """Clean up after tests"""
        # Clear any remaining data
        CRUDLog.objects.all().delete()
        SalaryStructure.objects.all().delete()
        AllowanceType.objects.all().delete()
        DeductionType.objects.all().delete()
        SalaryGrade.objects.all().delete()
        Company.objects.all().delete()
        User.objects.all().delete()