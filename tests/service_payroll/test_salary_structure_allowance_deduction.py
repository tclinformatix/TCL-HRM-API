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


class SalaryStructureAllowanceDeductionTestCase(APITestCase):
    """Comprehensive test cases for SalaryStructure allowance and deduction management"""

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
        self.client.force_authenticate(user=self.user)

        # Create test companies
        self.company1 = Company.objects.create(
            name='Test Company 1',
            short_name='TC1',
            company_type='PRIVATE',
            status='ACTIVE'
        )

        self.company2 = Company.objects.create(
            name='Test Company 2',
            short_name='TC2',
            company_type='PRIVATE',
            status='ACTIVE'
        )

        # Create salary grade
        self.salary_grade = SalaryGrade.objects.create(
            company=self.company1,
            grade_name='Grade A',
            grade_code='GA',
            min_salary=Decimal('50000.00'),
            max_salary=Decimal('100000.00')
        )

        # Create salary structure
        self.salary_structure = SalaryStructure.objects.create(
            company=self.company1,
            structure_name='Test Structure',
            salary_grade=self.salary_grade,
            base_salary=Decimal('75000.00'),
            is_active=True
        )

        # Create another salary structure for company2
        self.salary_structure2 = SalaryStructure.objects.create(
            company=self.company2,
            structure_name='Test Structure 2',
            base_salary=Decimal('60000.00'),
            is_active=True
        )

        # Create allowance types
        self.allowance1 = AllowanceType.objects.create(
            company=self.company1,
            allowance_name='Housing Allowance',
            allowance_code='HA',
            calculation_type='FIXED',
            default_amount=Decimal('5000.00'),
            is_active=True
        )

        self.allowance2 = AllowanceType.objects.create(
            company=self.company1,
            allowance_name='Transport Allowance',
            allowance_code='TA',
            calculation_type='FIXED',
            default_amount=Decimal('3000.00'),
            is_active=True
        )

        self.allowance3_company2 = AllowanceType.objects.create(
            company=self.company2,
            allowance_name='Medical Allowance',
            allowance_code='MA',
            calculation_type='FIXED',
            default_amount=Decimal('2000.00'),
            is_active=True
        )

        # Create deduction types
        self.deduction1 = DeductionType.objects.create(
            company=self.company1,
            deduction_name='Income Tax',
            deduction_code='IT',
            category='TAX',
            calculation_type='PERCENTAGE',
            default_amount=Decimal('10.00'),
            is_active=True
        )

        self.deduction2 = DeductionType.objects.create(
            company=self.company1,
            deduction_name='Provident Fund',
            deduction_code='PF',
            category='STATUTORY',
            calculation_type='PERCENTAGE',
            default_amount=Decimal('8.00'),
            is_active=True
        )

        self.deduction3_company2 = DeductionType.objects.create(
            company=self.company2,
            deduction_name='Health Insurance',
            deduction_code='HI',
            category='INSURANCE',
            calculation_type='FIXED',
            default_amount=Decimal('500.00'),
            is_active=True
        )

        # Base URL
        self.base_url = '/api/service_payroll/'

    # ==================== ALLOWANCE TESTS ====================

    def test_fetch_structure_allowances_success(self):
        """Test successfully fetching allowances for a structure"""
        # Add some allowances to the structure
        self.salary_structure.allowances.add(self.allowance1, self.allowance2)

        url = self.base_url + 'structure-allowances/fetch/'
        response = self.client.get(url, {'structure_id': self.salary_structure.id})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['structure_id'], str(self.salary_structure.id))
        self.assertEqual(response.data['allowances_count'], 2)
        self.assertEqual(len(response.data['allowances']), 2)

    def test_fetch_structure_allowances_missing_structure_id(self):
        """Test fetch allowances without structure_id parameter"""
        url = self.base_url + 'structure-allowances/fetch/'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('structure_id parameter is required', response.data['error'])

    def test_fetch_structure_allowances_invalid_structure_id(self):
        """Test fetch allowances with invalid structure_id"""
        url = self.base_url + 'structure-allowances/fetch/'
        response = self.client.get(url, {'structure_id': 99999})

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_add_allowance_to_structure_success(self):
        """Test successfully adding an allowance to a structure"""
        url = self.base_url + 'structure-allowances/add/'
        data = {
            'structure_id': self.salary_structure.id,
            'allowance_id': self.allowance1.id
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(
            self.salary_structure.allowances.filter(id=self.allowance1.id).exists()
        )

        # Check audit log
        self.assertTrue(
            CRUDLog.objects.filter(
                action='CREATE',
                model_name='SalaryStructure'
            ).exists()
        )

    def test_add_allowance_missing_parameters(self):
        """Test adding allowance with missing parameters"""
        url = self.base_url + 'structure-allowances/add/'

        # Missing allowance_id
        data = {'structure_id': self.salary_structure.id}
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        # Missing structure_id
        data = {'allowance_id': self.allowance1.id}
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_add_allowance_different_company(self):
        """Test adding allowance from different company"""
        url = self.base_url + 'structure-allowances/add/'
        data = {
            'structure_id': self.salary_structure.id,  # Company 1
            'allowance_id': self.allowance3_company2.id  # Company 2
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('same company', response.data['error'])

    def test_add_duplicate_allowance(self):
        """Test adding the same allowance twice"""
        # Add allowance first time
        self.salary_structure.allowances.add(self.allowance1)

        url = self.base_url + 'structure-allowances/add/'
        data = {
            'structure_id': self.salary_structure.id,
            'allowance_id': self.allowance1.id
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('already added', response.data['error'])

    def test_remove_allowance_from_structure_success(self):
        """Test successfully removing an allowance from a structure"""
        # Add allowance first
        self.salary_structure.allowances.add(self.allowance1)

        url = self.base_url + 'structure-allowances/remove/'
        response = self.client.delete(
            url,
            {'structure_id': self.salary_structure.id, 'allowance_id': self.allowance1.id}
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(
            self.salary_structure.allowances.filter(id=self.allowance1.id).exists()
        )

    def test_remove_allowance_not_in_structure(self):
        """Test removing an allowance that's not in the structure"""
        url = self.base_url + 'structure-allowances/remove/'
        response = self.client.delete(
            url,
            {'structure_id': self.salary_structure.id, 'allowance_id': self.allowance1.id}
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('not in this salary structure', response.data['error'])

    def test_bulk_update_allowances_success(self):
        """Test bulk updating allowances for a structure"""
        url = self.base_url + 'structure-allowances/bulk-update/'
        data = {
            'structure_id': self.salary_structure.id,
            'allowance_ids': [self.allowance1.id, self.allowance2.id]
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(self.salary_structure.allowances.count(), 2)
        self.assertTrue(
            self.salary_structure.allowances.filter(id=self.allowance1.id).exists()
        )
        self.assertTrue(
            self.salary_structure.allowances.filter(id=self.allowance2.id).exists()
        )

    def test_bulk_update_allowances_empty_list(self):
        """Test bulk updating with empty allowance list (should clear all)"""
        # Add some allowances first
        self.salary_structure.allowances.add(self.allowance1, self.allowance2)

        url = self.base_url + 'structure-allowances/bulk-update/'
        data = {
            'structure_id': self.salary_structure.id,
            'allowance_ids': []
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(self.salary_structure.allowances.count(), 0)

    def test_bulk_update_allowances_invalid_ids(self):
        """Test bulk updating with invalid allowance IDs"""
        url = self.base_url + 'structure-allowances/bulk-update/'
        data = {
            'structure_id': self.salary_structure.id,
            'allowance_ids': [99999, 88888]
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('invalid', response.data['error'])

    # ==================== DEDUCTION TESTS ====================

    def test_fetch_structure_deductions_success(self):
        """Test successfully fetching deductions for a structure"""
        # Add some deductions to the structure
        self.salary_structure.deductions.add(self.deduction1, self.deduction2)

        url = self.base_url + 'structure-deductions/fetch/'
        response = self.client.get(url, {'structure_id': self.salary_structure.id})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['structure_id'], str(self.salary_structure.id))
        self.assertEqual(response.data['deductions_count'], 2)
        self.assertEqual(len(response.data['deductions']), 2)

    def test_add_deduction_to_structure_success(self):
        """Test successfully adding a deduction to a structure"""
        url = self.base_url + 'structure-deductions/add/'
        data = {
            'structure_id': self.salary_structure.id,
            'deduction_id': self.deduction1.id
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(
            self.salary_structure.deductions.filter(id=self.deduction1.id).exists()
        )

    def test_add_deduction_different_company(self):
        """Test adding deduction from different company"""
        url = self.base_url + 'structure-deductions/add/'
        data = {
            'structure_id': self.salary_structure.id,  # Company 1
            'deduction_id': self.deduction3_company2.id  # Company 2
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('same company', response.data['error'])

    def test_remove_deduction_from_structure_success(self):
        """Test successfully removing a deduction from a structure"""
        # Add deduction first
        self.salary_structure.deductions.add(self.deduction1)
        data={
            'structure_id': self.salary_structure.id,
            'deduction_id': self.deduction1.id
        }
        url = self.base_url + 'structure-deductions/remove/'
        response = self.client.delete(url,data,format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(
            self.salary_structure.deductions.filter(id=self.deduction1.id).exists()
        )

    def test_bulk_update_deductions_success(self):
        """Test bulk updating deductions for a structure"""
        url = self.base_url + 'structure-deductions/bulk-update/'
        data = {
            'structure_id': self.salary_structure.id,
            'deduction_ids': [self.deduction1.id, self.deduction2.id]
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(self.salary_structure.deductions.count(), 2)

    # ==================== UTILITY ENDPOINTS TESTS ====================

    def test_get_available_allowances_success(self):
        """Test getting available allowances for a company"""
        url = self.base_url + 'structure-allowances/available/'
        response = self.client.get(url, {'company_id': self.company1.id})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 2)  # allowance1 and allowance2

    def test_get_available_allowances_with_structure_exclusion(self):
        """Test getting available allowances excluding those already in structure"""
        # Add one allowance to the structure
        self.salary_structure.allowances.add(self.allowance1)

        url = self.base_url + 'structure-allowances/available/'
        response = self.client.get(url, {
            'company_id': self.company1.id,
            'structure_id': self.salary_structure.id
        })

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)  # Only allowance2 should be available

    def test_get_available_allowances_missing_company_id(self):
        """Test getting available allowances without company_id"""
        url = self.base_url + 'structure-allowances/available/'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('company_id parameter is required', response.data['error'])

    def test_get_available_deductions_success(self):
        """Test getting available deductions for a company"""
        url = self.base_url + 'structure-deductions/available/'
        response = self.client.get(url, {'company_id': self.company1.id})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 2)  # deduction1 and deduction2

    def test_get_structure_summary_success(self):
        """Test getting complete structure summary"""
        # Add some allowances and deductions
        self.salary_structure.allowances.add(self.allowance1)
        self.salary_structure.deductions.add(self.deduction1)

        url = self.base_url + 'structure-summary/'
        response = self.client.get(url, {'structure_id': self.salary_structure.id})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['id'], self.salary_structure.id)
        self.assertIn('allowances', response.data)
        self.assertIn('deductions', response.data)
        self.assertEqual(len(response.data['allowances']), 1)
        self.assertEqual(len(response.data['deductions']), 1)

    def test_get_structure_summary_missing_structure_id(self):
        """Test getting structure summary without structure_id"""
        url = self.base_url + 'structure-summary/'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('structure_id parameter is required', response.data['error'])

    def test_get_structure_summary_invalid_structure_id(self):
        """Test getting structure summary with invalid structure_id"""
        url = self.base_url + 'structure-summary/'
        response = self.client.get(url, {'structure_id': 99999})

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    # ==================== AUDIT LOG TESTS ====================

    def test_audit_logging_on_add_allowance(self):
        """Test that audit logs are created when adding allowances"""
        initial_log_count = CRUDLog.objects.count()

        url = self.base_url + 'structure-allowances/add/'
        data = {
            'structure_id': self.salary_structure.id,
            'allowance_id': self.allowance1.id
        }

        self.client.post(url, data, format='json')

        # Check that a new audit log was created
        self.assertEqual(CRUDLog.objects.count(), initial_log_count + 1)

        latest_log = CRUDLog.objects.latest('timestamp')
        self.assertEqual(latest_log.action, 'CREATE')
        self.assertEqual(latest_log.model_name, 'SalaryStructure')
        self.assertEqual(latest_log.user, self.user)

    def test_audit_logging_on_bulk_update(self):
        """Test that audit logs are created for bulk updates"""
        initial_log_count = CRUDLog.objects.count()

        url = self.base_url + 'structure-allowances/bulk-update/'
        data = {
            'structure_id': self.salary_structure.id,
            'allowance_ids': [self.allowance1.id, self.allowance2.id]
        }

        self.client.post(url, data, format='json')

        # Check that a new audit log was created
        self.assertEqual(CRUDLog.objects.count(), initial_log_count + 1)

        latest_log = CRUDLog.objects.latest('timestamp')
        self.assertEqual(latest_log.action, 'UPDATE')
        self.assertIn('bulk_allowances_update', latest_log.record_id)

    # ==================== EDGE CASES AND ERROR HANDLING ====================

    def test_invalid_structure_id_format(self):
        """Test handling of invalid structure_id format"""
        url = self.base_url + 'structure-allowances/fetch/'
        response = self.client.get(url, {'structure_id': 'invalid'})

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_inactive_allowance_handling(self):
        """Test that inactive allowances are handled properly"""
        # Create inactive allowance
        inactive_allowance = AllowanceType.objects.create(
            company=self.company1,
            allowance_name='Inactive Allowance',
            allowance_code='IA',
            calculation_type='FIXED',
            default_amount=Decimal('1000.00'),
            is_active=False
        )

        # Try to add inactive allowance
        url = self.base_url + 'structure-allowances/add/'
        data = {
            'structure_id': self.salary_structure.id,
            'allowance_id': inactive_allowance.id
        }

        response = self.client.post(url, data, format='json')

        # Should still work - the business logic for active/inactive is in the available endpoints
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_concurrent_bulk_updates(self):
        """Test handling of concurrent bulk updates"""
        # First bulk update
        url = self.base_url + 'structure-allowances/bulk-update/'
        data1 = {
            'structure_id': self.salary_structure.id,
            'allowance_ids': [self.allowance1.id]
        }

        response1 = self.client.post(url, data1, format='json')
        self.assertEqual(response1.status_code, status.HTTP_200_OK)

        # Second bulk update (should override first)
        data2 = {
            'structure_id': self.salary_structure.id,
            'allowance_ids': [self.allowance2.id]
        }

        response2 = self.client.post(url, data2, format='json')
        self.assertEqual(response2.status_code, status.HTTP_200_OK)

        # Verify final state
        self.assertEqual(self.salary_structure.allowances.count(), 1)
        self.assertTrue(
            self.salary_structure.allowances.filter(id=self.allowance2.id).exists()
        )
        self.assertFalse(
            self.salary_structure.allowances.filter(id=self.allowance1.id).exists()
        )

    def test_large_bulk_update(self):
        """Test bulk update with many items"""
        # Create multiple allowances
        allowances = []
        for i in range(10):
            allowance = AllowanceType.objects.create(
                company=self.company1,
                allowance_name=f'Bulk Allowance {i}',
                allowance_code=f'BA{i}',
                calculation_type='FIXED',
                default_amount=Decimal('1000.00'),
                is_active=True
            )
            allowances.append(allowance)

        url = self.base_url + 'structure-allowances/bulk-update/'
        data = {
            'structure_id': self.salary_structure.id,
            'allowance_ids': [a.id for a in allowances]
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(self.salary_structure.allowances.count(), 10)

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