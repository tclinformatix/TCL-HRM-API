from django.test import TestCase
from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase
from rest_framework import status
from decimal import Decimal
from audit.models import CRUDLog
from business_company.models import Company
from service_payroll.models import SalaryGrade

User = get_user_model()

class BaseSalaryGradeTestCase(APITestCase):
    """Base test case with common setup for salary grade tests"""
    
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
        
        # Create test companies
        self.company1 = Company.objects.create(
            name='Test Company 1',
            short_name='TC1',
            company_type='LLC',
            email='test1@company.com',
            status='ACTIVE'
        )
        
        self.company2 = Company.objects.create(
            name='Test Company 2',
            short_name='TC2',
            company_type='INC',
            email='test2@company.com',
            status='ACTIVE'
        )
        
        # Create test salary grades
        self.grade1 = SalaryGrade.objects.create(
            company=self.company1,
            grade_name='Senior Level',
            grade_code='SR',
            min_salary=Decimal('50000.00'),
            max_salary=Decimal('80000.00'),
            description='Senior level positions',
            is_active=True
        )
        
        self.grade2 = SalaryGrade.objects.create(
            company=self.company1,
            grade_name='Junior Level',
            grade_code='JR',
            min_salary=Decimal('30000.00'),
            max_salary=Decimal('45000.00'),
            description='Junior level positions',
            is_active=True
        )
        
        self.grade3 = SalaryGrade.objects.create(
            company=self.company2,
            grade_name='Executive Level',
            grade_code='EX',
            min_salary=Decimal('80000.00'),
            max_salary=Decimal('120000.00'),
            description='Executive positions',
            is_active=False
        )
        
        # Clear any existing audit logs from setup
        CRUDLog.objects.all().delete()

class SalaryGradeViewSetCRUDTestCase(BaseSalaryGradeTestCase):
    """Test cases for basic CRUD operations"""
    
    def test_fetch_all_salary_grades(self):
        """Test fetching all salary grades"""
        url = '/api/service_payroll/salary-grades/fetch-all/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 3)
        # Check data structure
        for grade in response.data:
            self.assertIn('id', grade)
            self.assertIn('company_name', grade)
            self.assertIn('grade_name', grade)
            self.assertIn('salary_range', grade)
            self.assertIn('is_active', grade)
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'READ')
        self.assertEqual(log.model_name, 'SalaryGrade')
        self.assertEqual(log.record_id, 'all')
        self.assertEqual(log.user, self.user)
    
    def test_fetch_single_salary_grade(self):
        """Test fetching a single salary grade by ID"""
        url = f'/api/service_payroll/salary-grades/{self.grade1.id}/fetch-salary-grade/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['id'], self.grade1.id)
        self.assertEqual(response.data['company'], self.company1.id)
        self.assertEqual(response.data['company_name'], self.company1.name)
        self.assertEqual(response.data['grade_name'], 'Senior Level')
        self.assertEqual(response.data['grade_code'], 'SR')
        self.assertEqual(float(response.data['min_salary']), 50000.00)
        self.assertEqual(float(response.data['max_salary']), 80000.00)
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'READ')
        self.assertEqual(log.record_id, str(self.grade1.id))
    
    def test_fetch_non_existent_salary_grade(self):
        """Test fetching non-existent salary grade"""
        url = '/api/service_payroll/salary-grades/999/fetch-salary-grade/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(response.data['error'], 'Salary grade not found')
    
    def test_create_salary_grade_success(self):
        """Test creating a new salary grade"""
        url = '/api/service_payroll/salary-grades/create/'
        data = {
            'company': self.company2.id,
            'grade_name': 'Manager Level',
            'grade_code': 'MG',
            'min_salary': '60000.00',
            'max_salary': '90000.00',
            'description': 'Manager level positions',
            'is_active': True
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['company'], self.company2.id)
        self.assertEqual(response.data['grade_name'], 'Manager Level')
        self.assertEqual(response.data['grade_code'], 'MG')
        self.assertEqual(float(response.data['min_salary']), 60000.00)
        
        # Verify in database
        self.assertTrue(SalaryGrade.objects.filter(grade_code='MG', company=self.company2).exists())
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'CREATE')
        self.assertEqual(log.model_name, 'SalaryGrade')
        self.assertIsNotNone(log.changes)
    
    def test_create_salary_grade_duplicate_code(self):
        """Test creating salary grade with duplicate code in same company"""
        url = '/api/service_payroll/salary-grades/create/'
        data = {
            'company': self.company1.id,
            'grade_name': 'Another Senior',
            'grade_code': 'SR',  # Already exists for company1
            'min_salary': '55000.00',
            'max_salary': '85000.00'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('grade_code', response.data)
    
    def test_create_salary_grade_invalid_salary_range(self):
        """Test creating salary grade with invalid salary range"""
        url = '/api/service_payroll/salary-grades/create/'
        data = {
            'company': self.company2.id,
            'grade_name': 'Invalid Range',
            'grade_code': 'IR',
            'min_salary': '80000.00',
            'max_salary': '50000.00',  # Max less than min
            'is_active': True
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('max_salary', response.data)
    
    def test_create_salary_grade_negative_salary(self):
        """Test creating salary grade with negative salary"""
        url = '/api/service_payroll/salary-grades/create/'
        data = {
            'company': self.company2.id,
            'grade_name': 'Negative Salary',
            'grade_code': 'NS',
            'min_salary': '-5000.00',  # Negative salary
            'max_salary': '50000.00'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('min_salary', response.data)
    
    def test_update_salary_grade_success(self):
        """Test updating a salary grade"""
        url = f'/api/service_payroll/salary-grades/{self.grade1.id}/update/'
        data = {
            'company': self.company1.id,
            'grade_name': 'Senior Level Updated',
            'grade_code': 'SR',
            'min_salary': '55000.00',  # Updated
            'max_salary': '85000.00',  # Updated
            'description': 'Updated description',
            'is_active': True
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['grade_name'], 'Senior Level Updated')
        self.assertEqual(float(response.data['min_salary']), 55000.00)
        self.assertEqual(float(response.data['max_salary']), 85000.00)
        
        # Verify in database
        self.grade1.refresh_from_db()
        self.assertEqual(self.grade1.grade_name, 'Senior Level Updated')
        self.assertEqual(self.grade1.min_salary, Decimal('55000.00'))
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'UPDATE')
        self.assertEqual(log.record_id, str(self.grade1.id))
        self.assertIsNotNone(log.changes)
    
    def test_partial_update_salary_grade(self):
        """Test partially updating a salary grade"""
        url = f'/api/service_payroll/salary-grades/{self.grade1.id}/partial-update/'
        data = {
            'max_salary': '90000.00'  # Only update max salary
        }
        
        response = self.client.patch(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(float(response.data['max_salary']), 90000.00)
        
        # Verify other fields unchanged
        self.assertEqual(response.data['grade_name'], 'Senior Level')
        self.assertEqual(float(response.data['min_salary']), 50000.00)
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'UPDATE')
        self.assertIn('max_salary', log.changes)
    
    def test_update_with_invalid_salary_range(self):
        """Test updating with invalid salary range"""
        url = f'/api/service_payroll/salary-grades/{self.grade1.id}/update/'
        data = {
            'company': self.company1.id,
            'grade_name': 'Senior Level',
            'grade_code': 'SR',
            'min_salary': '90000.00',  # Higher than max
            'max_salary': '80000.00',
            'is_active': True
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('max_salary', response.data)
    
    def test_delete_salary_grade_success(self):
        """Test deleting a salary grade"""
        grade_id = self.grade1.id
        url = f'/api/service_payroll/salary-grades/{grade_id}/delete/'
        
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        
        # Verify deletion
        self.assertFalse(SalaryGrade.objects.filter(id=grade_id).exists())
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'DELETE')
        self.assertEqual(log.record_id, str(grade_id))
        self.assertIsNotNone(log.changes)
    
    def test_delete_non_existent_salary_grade(self):
        """Test deleting non-existent salary grade"""
        url = '/api/service_payroll/salary-grades/999/delete/'
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

class SalaryGradeAdvancedQueryTestCase(BaseSalaryGradeTestCase):
    """Test cases for advanced query operations"""
    
    def test_fetch_by_company(self):
        """Test fetching salary grades by company"""
        url = f'/api/service_payroll/salary-grades/fetch-by-company/?company_id={self.company1.id}'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 2)  # company1 has 2 grades
        
        # Check all grades belong to company1
        for grade in response.data:
            self.assertEqual(grade['company'], self.company1.id)
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'READ')
        self.assertEqual(log.record_id, f'company_{self.company1.id}')
    
    def test_fetch_by_company_missing_parameter(self):
        """Test fetching by company without company_id parameter"""
        url = '/api/service_payroll/salary-grades/fetch-by-company/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'company_id parameter is required')
    
    def test_fetch_active_grades(self):
        """Test fetching active salary grades"""
        url = '/api/service_payroll/salary-grades/fetch-active-grades/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 2)  # Only grade1 and grade2 are active
        # Check all returned grades are active
        for grade in response.data:
            self.assertTrue(grade['is_active'])
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.record_id, 'active_grades')
    
    def test_fetch_active_grades_by_company(self):
        """Test fetching active grades for specific company"""
        url = f'/api/service_payroll/salary-grades/fetch-active-grades/?company_id={self.company1.id}'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 2)  # company1 has 2 active grades
        
        for grade in response.data:
            self.assertEqual(grade['company'], self.company1.id)
            self.assertTrue(grade['is_active'])
    
    def test_fetch_by_salary_range(self):
        """Test fetching salary grades by salary range"""
        url = '/api/service_payroll/salary-grades/fetch-by-salary-range/?min_salary=40000&max_salary=100000'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        # Should return grades with min_salary >= 40000 and max_salary <= 100000
        
        for grade in response.data:
            self.assertGreaterEqual(float(grade['min_salary']), 40000)
            self.assertLessEqual(float(grade['max_salary']), 100000)
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.record_id, 'salary_range_40000_100000')
    
    def test_fetch_by_salary_range_with_company(self):
        """Test fetching by salary range with company filter"""
        url = f'/api/service_payroll/salary-grades/fetch-by-salary-range/?min_salary=30000&company_id={self.company1.id}'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        for grade in response.data:
            self.assertEqual(grade['company'], self.company1.id)
            self.assertGreaterEqual(float(grade['min_salary']), 30000)
    
    def test_fetch_by_salary_range_invalid_values(self):
        """Test fetching by salary range with invalid values"""
        url = '/api/service_payroll/salary-grades/fetch-by-salary-range/?min_salary=invalid'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'Invalid min_salary value')
    
    def test_search_grades_by_name(self):
        """Test searching salary grades by name"""
        url = '/api/service_payroll/salary-grades/search-grades/?search=Senior'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertIn('Senior', response.data[0]['grade_name'])
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.record_id, 'search_Senior')
    
    def test_search_grades_by_code(self):
        """Test searching salary grades by code"""
        url = '/api/service_payroll/salary-grades/search-grades/?search=JR'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['grade_code'], 'JR')
    
    def test_search_grades_with_company_filter(self):
        """Test searching grades with company filter"""
        url = f'/api/service_payroll/salary-grades/search-grades/?search=Level&company_id={self.company1.id}'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        for grade in response.data:
            self.assertEqual(grade['company'], self.company1.id)
            self.assertIn('Level', grade['grade_name'])
    
    def test_search_grades_missing_parameter(self):
        """Test searching without search parameter"""
        url = '/api/service_payroll/salary-grades/search-grades/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'search parameter is required')

class SalaryGradeStatusManagementTestCase(BaseSalaryGradeTestCase):
    """Test cases for status management operations"""
    
    def test_toggle_status_active_to_inactive(self):
        """Test toggling status from active to inactive"""
        url = f'/api/service_payroll/salary-grades/{self.grade1.id}/toggle-status/'
        
        response = self.client.post(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(response.data['is_active'])
        
        # Verify in database
        self.grade1.refresh_from_db()
        self.assertFalse(self.grade1.is_active)
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'UPDATE')
        self.assertEqual(log.changes['action'], 'TOGGLE_STATUS')
        self.assertIn('is_active', log.changes)
    
    def test_toggle_status_inactive_to_active(self):
        """Test toggling status from inactive to active"""
        url = f'/api/service_payroll/salary-grades/{self.grade3.id}/toggle-status/'
        
        response = self.client.post(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['is_active'])
        
        # Verify in database
        self.grade3.refresh_from_db()
        self.assertTrue(self.grade3.is_active)
    
    def test_bulk_status_update_success(self):
        """Test bulk updating status of multiple grades"""
        url = '/api/service_payroll/salary-grades/bulk-status-update/'
        data = {
            'grade_ids': [self.grade1.id, self.grade2.id],
            'is_active': False
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['updated_grades']), 2)
        
        # Check all updated grades have new status
        for grade in response.data['updated_grades']:
            self.assertFalse(grade['is_active'])
        
        # Verify in database
        self.grade1.refresh_from_db()
        self.grade2.refresh_from_db()
        self.assertFalse(self.grade1.is_active)
        self.assertFalse(self.grade2.is_active)
        
        # Check individual audit logs created
        logs = CRUDLog.objects.filter(action='UPDATE').order_by('-timestamp')[:2]
        for log in logs:
            self.assertEqual(log.changes['action'], 'BULK_STATUS_UPDATE')
    
    def test_bulk_status_update_missing_grade_ids(self):
        """Test bulk status update without grade_ids"""
        url = '/api/service_payroll/salary-grades/bulk-status-update/'
        data = {
            'is_active': False
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'grade_ids list is required')
    
    def test_bulk_status_update_missing_status(self):
        """Test bulk status update without is_active status"""
        url = '/api/service_payroll/salary-grades/bulk-status-update/'
        data = {
            'grade_ids': [self.grade1.id]
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'is_active status is required')
    
    def test_bulk_status_update_non_existent_grade(self):
        """Test bulk status update with non-existent grade ID"""
        url = '/api/service_payroll/salary-grades/bulk-status-update/'
        data = {
            'grade_ids': [999],
            'is_active': False
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertIn('Salary grade 999 not found', response.data['error'])

class SalaryGradeUtilityOperationsTestCase(BaseSalaryGradeTestCase):
    """Test cases for utility operations"""
    
    def test_get_grade_statistics_success(self):
        """Test getting salary grade statistics"""
        url = f'/api/service_payroll/salary-grades/grade-statistics/?company_id={self.company1.id}'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        stats = response.data
        self.assertEqual(stats['total_grades'], 2)
        self.assertEqual(stats['active_grades'], 2)
        self.assertEqual(stats['inactive_grades'], 0)
        self.assertIn('min_salary_range', stats)
        
        # Check min/max salary range
        self.assertEqual(float(stats['min_salary_range']['min_salary']), 30000.00)
        self.assertEqual(float(stats['min_salary_range']['max_salary']), 80000.00)
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'READ')
        self.assertEqual(log.record_id, f'statistics_company_{self.company1.id}')
    
    def test_get_grade_statistics_missing_company(self):
        """Test getting statistics without company_id"""
        url = '/api/service_payroll/salary-grades/grade-statistics/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'company_id parameter is required')
    
    def test_clone_grade_success(self):
        """Test successfully cloning a salary grade"""
        url = '/api/service_payroll/salary-grades/clone-grade/'
        data = {
            'source_grade_id': self.grade1.id,
            'target_company_id': self.company2.id,
            'new_grade_code': 'SR_COPY',
            'new_grade_name': 'Senior Level Copy'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['company'], self.company2.id)
        self.assertEqual(response.data['grade_code'], 'SR_COPY')
        self.assertEqual(response.data['grade_name'], 'Senior Level Copy')
        self.assertEqual(float(response.data['min_salary']), 50000.00)
        self.assertEqual(float(response.data['max_salary']), 80000.00)
        
        # Verify in database
        cloned_grade = SalaryGrade.objects.get(company=self.company2, grade_code='SR_COPY')
        self.assertEqual(cloned_grade.min_salary, self.grade1.min_salary)
        self.assertEqual(cloned_grade.max_salary, self.grade1.max_salary)
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'CREATE')
        self.assertEqual(log.changes['action'], 'CLONE')
        self.assertEqual(log.changes['source_id'], str(self.grade1.id))
    
    def test_clone_grade_missing_parameters(self):
        """Test cloning without required parameters"""
        url = '/api/service_payroll/salary-grades/clone-grade/'
        
        # Missing source_grade_id
        response = self.client.post(url, {
            'target_company_id': self.company2.id,
            'new_grade_code': 'TEST'
        })
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'source_grade_id is required')
        
        # Missing target_company_id
        response = self.client.post(url, {
            'source_grade_id': self.grade1.id,
            'new_grade_code': 'TEST'
        })
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'target_company_id is required')
        
        # Missing new_grade_code
        response = self.client.post(url, {
            'source_grade_id': self.grade1.id,
            'target_company_id': self.company2.id
        })
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'new_grade_code is required')
    
    def test_clone_grade_duplicate_code(self):
        """Test cloning with duplicate grade code in target company"""
        url = '/api/service_payroll/salary-grades/clone-grade/'
        data = {
            'source_grade_id': self.grade1.id,
            'target_company_id': self.company2.id,
            'new_grade_code': 'EX',  # Already exists in company2
            'new_grade_name': 'Test Clone'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('already exists in target company', response.data['error'])
    
    def test_clone_grade_non_existent_source(self):
        """Test cloning from non-existent source grade"""
        url = '/api/service_payroll/salary-grades/clone-grade/'
        data = {
            'source_grade_id': 999,
            'target_company_id': self.company2.id,
            'new_grade_code': 'TEST'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

class SalaryGradeValidationTestCase(BaseSalaryGradeTestCase):
    """Test cases for validation and error handling"""
    
    def test_create_with_missing_required_fields(self):
        """Test creating salary grade with missing required fields"""
        url = '/api/service_payroll/salary-grades/create/'
        data = {
            'company': self.company1.id,
            # Missing grade_name, grade_code, salaries
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('grade_name', response.data)
        self.assertIn('grade_code', response.data)
        self.assertIn('min_salary', response.data)
        self.assertIn('max_salary', response.data)
    
    def test_create_with_invalid_foreign_key(self):
        """Test creating with invalid company reference"""
        url = '/api/service_payroll/salary-grades/create/'
        # Derive the id instead of hardcoding one. This read `999`, which is only
        # "non-existent" while the whole run has created fewer than 999 companies -
        # the sequence is not reset between test cases, so adding tests anywhere in
        # the repo eventually made company 999 real and this assertion flipped to 201.
        missing_company_id = (Company.objects.order_by('-id').values_list('id', flat=True).first() or 0) + 1000
        data = {
            'company': missing_company_id,
            'grade_name': 'Test Grade',
            'grade_code': 'TG',
            'min_salary': '40000.00',
            'max_salary': '60000.00'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_invalid_json_format(self):
        """Test handling of invalid JSON in request"""
        url = '/api/service_payroll/salary-grades/create/'
        response = self.client.post(
            url,
            'invalid json',
            content_type='application/json'
        )
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_same_grade_code_different_companies(self):
        """Test that same grade code can exist in different companies"""
        url = '/api/service_payroll/salary-grades/create/'
        data = {
            'company': self.company2.id,  # Different company
            'grade_name': 'Senior Level 2',
            'grade_code': 'SR',  # Same code as company1's grade
            'min_salary': '45000.00',
            'max_salary': '75000.00'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['grade_code'], 'SR')
        self.assertEqual(response.data['company'], self.company2.id)
    
    def test_model_clean_validation(self):
        """Test model-level validation through API"""
        url = '/api/service_payroll/salary-grades/create/'
        data = {
            'company': self.company1.id,
            'grade_name': 'Model Validation Test',
            'grade_code': 'MVT',
            'min_salary': '80000.00',
            'max_salary': '60000.00'  # Max less than min
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

class SalaryGradeAuditLogTestCase(BaseSalaryGradeTestCase):
    """Test cases for audit logging functionality"""
    
    def test_audit_log_creation_on_all_operations(self):
        """Test that audit logs are created for all operations"""
        initial_log_count = CRUDLog.objects.count()
        
        # CREATE
        url = '/api/service_payroll/salary-grades/create/'
        self.client.post(url, {
            'company': self.company2.id,
            'grade_name': 'Audit Test Grade',
            'grade_code': 'ATG',
            'min_salary': '45000.00',
            'max_salary': '70000.00'
        })
        
        create_log = CRUDLog.objects.filter(action='CREATE').last()
        self.assertIsNotNone(create_log)
        self.assertEqual(create_log.model_name, 'SalaryGrade')
        self.assertEqual(create_log.user, self.user)
        
        # READ
        url = '/api/service_payroll/salary-grades/fetch-all/'
        self.client.get(url)
        
        read_log = CRUDLog.objects.filter(action='READ').last()
        self.assertIsNotNone(read_log)
        self.assertEqual(read_log.record_id, 'all')
        
        # UPDATE
        new_grade = SalaryGrade.objects.get(grade_code='ATG')
        url = f'/api/service_payroll/salary-grades/{new_grade.id}/update/'
        self.client.put(url, {
            'company': self.company2.id,
            'grade_name': 'Updated Audit Test Grade',
            'grade_code': 'ATG',
            'min_salary': '50000.00',
            'max_salary': '75000.00',
            'is_active': True
        })
        
        update_log = CRUDLog.objects.filter(action='UPDATE').last()
        self.assertIsNotNone(update_log)
        self.assertIn('grade_name', update_log.changes)
        
        # DELETE
        url = f'/api/service_payroll/salary-grades/{new_grade.id}/delete/'
        self.client.delete(url)
        
        delete_log = CRUDLog.objects.filter(action='DELETE').last()
        self.assertIsNotNone(delete_log)
        self.assertEqual(delete_log.changes['grade_name'], 'Updated Audit Test Grade')
        
        # Verify total log count increased
        final_log_count = CRUDLog.objects.count()
        self.assertGreater(final_log_count, initial_log_count)
    
    def test_audit_log_ip_address_capture(self):
        """Test that IP address is captured in audit logs"""
        url = '/api/service_payroll/salary-grades/fetch-all/'
        self.client.get(url, REMOTE_ADDR='192.168.1.100')
        
        log = CRUDLog.objects.last()
        self.assertEqual(log.ip_address, '192.168.1.100')
    
    def test_audit_log_user_agent_capture(self):
        """Test that user agent is captured in audit logs"""
        url = '/api/service_payroll/salary-grades/fetch-all/'
        self.client.get(url, HTTP_USER_AGENT='TestUserAgent/1.0')
        
        log = CRUDLog.objects.last()
        self.assertEqual(log.user_agent, 'TestUserAgent/1.0')
    
    def test_audit_log_change_tracking_detail(self):
        """Test detailed change tracking in audit logs"""
        url = f'/api/service_payroll/salary-grades/{self.grade1.id}/update/'
        data = {
            'company': self.company1.id,
            'grade_name': 'Detailed Change Test',
            'grade_code': 'DCT',  # Changed
            'min_salary': '55000.00',  # Changed
            'max_salary': '85000.00',  # Changed
            'description': 'Updated description',
            'is_active': False  # Changed
        }
        
        self.client.put(url, data, format='json')
        
        log = CRUDLog.objects.filter(action='UPDATE').last()
        changes = log.changes
        
        # Check that all changed fields are tracked
        self.assertIn('grade_name', changes)
        self.assertEqual(changes['grade_name']['old'], 'Senior Level')
        self.assertEqual(changes['grade_name']['new'], 'Detailed Change Test')
        
        self.assertIn('grade_code', changes)
        self.assertEqual(changes['grade_code']['old'], 'SR')
        self.assertEqual(changes['grade_code']['new'], 'DCT')
        
        self.assertIn('is_active', changes)
        self.assertEqual(changes['is_active']['old'], True)
        self.assertEqual(changes['is_active']['new'], False)

class SalaryGradeSecurityTestCase(BaseSalaryGradeTestCase):
    """Test cases for security and authentication"""
    
    def test_unauthenticated_access(self):
        """Test unauthenticated access to endpoints"""
        self.client.logout()
        
        # Test various endpoints
        endpoints = [
            ('/api/service_payroll/salary-grades/fetch-all/', 'get'),
            (f'/api/service_payroll/salary-grades/{self.grade1.id}/fetch-salary-grade/', 'get'),
            ('/api/service_payroll/salary-grades/fetch-by-company/?company_id=1', 'get'),
            ('/api/service_payroll/salary-grades/create/', 'post'),
            (f'/api/service_payroll/salary-grades/{self.grade1.id}/update/', 'put'),
            (f'/api/service_payroll/salary-grades/{self.grade1.id}/delete/', 'delete'),
            ('/api/service_payroll/salary-grades/search-grades/?search=test', 'get'),
            ('/api/service_payroll/salary-grades/clone-grade/', 'post'),
        ]
        
        for endpoint, method in endpoints:
            with self.subTest(endpoint=endpoint, method=method):
                if method == 'get':
                    response = self.client.get(endpoint)
                elif method == 'post':
                    response = self.client.post(endpoint)
                elif method == 'put':
                    response = self.client.put(endpoint)
                elif method == 'delete':
                    response = self.client.delete(endpoint)
                
                self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

class SalaryGradeModelConstraintTestCase(BaseSalaryGradeTestCase):
    """Test cases for model-level constraints"""
    
    def test_unique_together_constraint(self):
        """Test unique constraint on company and grade_code"""
        url = '/api/service_payroll/salary-grades/create/'
        data = {
            'company': self.company1.id,
            'grade_name': 'Another Senior',
            'grade_code': 'SR',  # Already exists for company1
            'min_salary': '45000.00',
            'max_salary': '75000.00'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('grade_code', response.data)
    
    def test_ordering_by_min_salary(self):
        """Test that grades are ordered by min_salary"""
        url = f'/api/service_payroll/salary-grades/fetch-by-company/?company_id={self.company1.id}'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Check ordering - should be ascending by min_salary
        min_salaries = [float(grade['min_salary']) for grade in response.data]
        sorted_salaries = sorted(min_salaries)
        self.assertEqual(min_salaries, sorted_salaries)
    
    def test_decimal_field_precision(self):
        """Test decimal field precision handling"""
        grade = SalaryGrade.objects.create(
            company=self.company2,
            grade_name='Precision Test',
            grade_code='PT',
            min_salary=Decimal('45000.12'),
            max_salary=Decimal('75000.99')
        )
        
        # Check that precision is stored correctly
        self.assertEqual(grade.min_salary, Decimal('45000.12'))
        self.assertEqual(grade.max_salary, Decimal('75000.99'))
    
    def test_default_values(self):
        """Test that default values are set correctly"""
        grade = SalaryGrade.objects.create(
            company=self.company2,
            grade_name='Default Test',
            grade_code='DT',
            min_salary=Decimal('40000.00'),
            max_salary=Decimal('60000.00')
        )
        
        self.assertTrue(grade.is_active)  # Default should be True
        self.assertEqual(grade.description, '')  # Default should be empty string