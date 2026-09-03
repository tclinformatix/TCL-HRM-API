from django.test import TestCase
from django.urls import reverse
from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase
from rest_framework import status
from unittest.mock import patch
from employee.models import EmployeeReportingHierarchy, EmployeeBasicInformation
from business_company.models import Company
from audit.models import CRUDLog
from employee.utils.employee_hierarchy_utils import HierarchyValidator, HierarchyAnalyzer


User = get_user_model()


class EmployeeReportingHierarchyModelTest(TestCase):
    """Test cases for EmployeeReportingHierarchy model"""
    
    def setUp(self):
        
        # Create test company and related objects
        self.company = Company.objects.create(
            name='Test Company',
            short_name='TC',
            company_type='LLC',
            email='test@company.com',
            status='ACTIVE'
        )
        
        # Create test employees
        self.ceo = EmployeeBasicInformation.objects.create(
            employee_id='EMP001',
            employee_first_name='John',
            employee_last_name='CEO',
            employee_status='ACTIVE',
        )
        self.manager = EmployeeBasicInformation.objects.create(
            employee_id='EMP002',
            employee_first_name='Jane',
            employee_last_name='Manager',
            employee_status='ACTIVE',
        )
        self.employee = EmployeeBasicInformation.objects.create(
            employee_id='EMP003',
            employee_first_name='Jane',
            employee_last_name='Employee',
            employee_status='ACTIVE',
        )
    
    def test_hierarchy_creation(self):
        """Test creating a reporting hierarchy"""
        hierarchy = EmployeeReportingHierarchy.objects.create(
            employee=self.employee,
            manager=self.manager,
            hierarchy_level=1
        )
        
        self.assertEqual(hierarchy.employee, self.employee)
        self.assertEqual(hierarchy.manager, self.manager)
        self.assertEqual(hierarchy.hierarchy_level, 1)
        self.assertTrue(hierarchy.is_active)
    
    def test_hierarchy_str_method(self):
        """Test string representation of hierarchy"""
        hierarchy = EmployeeReportingHierarchy.objects.create(
            employee=self.employee,
            manager=self.manager,
            hierarchy_level=1
        )
        
        expected_str = f"{self.employee.employee_id} reports to {self.manager.employee_id} - Hierarchy Level {hierarchy.hierarchy_level}"
        self.assertEqual(str(hierarchy), expected_str)
    
    def test_hierarchy_without_manager(self):
        """Test creating hierarchy without manager (top-level employee)"""
        hierarchy = EmployeeReportingHierarchy.objects.create(
            employee=self.ceo,
            manager=None,
            hierarchy_level=3
        )
        
        expected_str = f"{self.ceo.employee_id} reports to No Manager - Hierarchy Level {hierarchy.hierarchy_level}"
        self.assertEqual(str(hierarchy), expected_str)


class EmployeeReportingHierarchyAPITest(APITestCase):
    """Test cases for EmployeeReportingHierarchy API endpoints"""
    
    def setUp(self):
        # Create test user
        # Superuser: the hierarchy endpoints are wrapped in @require_permission and
        # this fixture grants no permissions, so every request came back 403 against
        # an assertion that never looked at it. require_permission short-circuits on
        # is_superuser — same treatment as the payroll and employee-CRUD suites.
        self.user = User.objects.create_superuser(
            username='testuser',
            email='test@example.com',
            password='testpass123'
        )
        self.client.force_authenticate(user=self.user)
        
        # Create test employees
        self.ceo = EmployeeBasicInformation.objects.create(
            employee_id='EMP001',
            employee_first_name='John',
            employee_last_name='CEO',
            employee_status='ACTIVE',
        )
        self.manager = EmployeeBasicInformation.objects.create(
            employee_id='EMP002',
            employee_first_name='Jane',
            employee_last_name='Manager',
            employee_status='ACTIVE',
        )
        self.employee = EmployeeBasicInformation.objects.create(
            employee_id='EMP003',
            employee_first_name='Jane',
            employee_last_name='Employee',
            employee_status='ACTIVE',
        )
        
        # Create test hierarchies
        self.ceo_hierarchy = EmployeeReportingHierarchy.objects.create(
            employee=self.ceo,
            manager=None,
            hierarchy_level=3
        )
        self.manager_hierarchy = EmployeeReportingHierarchy.objects.create(
            employee=self.manager,
            manager=self.ceo,
            hierarchy_level=2
        )
    
    def test_fetch_all_hierarchies(self):
        """Test fetching all employee hierarchies"""
        url = '/api/employee/employee-hierarchy/fetch-all/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 2)
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'READ')
        self.assertEqual(log.model_name, 'EmployeeReportingHierarchy')
        self.assertEqual(log.record_id, 'all')
    
    def test_create_hierarchy(self):
        """Test creating a new hierarchy"""
        url = '/api/employee/employee-hierarchy/create/'
        data = {
            'employee': self.employee.employee_id,
            'manager': self.manager.employee_id,
            'hierarchy_level': 1
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['employee'], self.employee.employee_id)
        self.assertEqual(response.data['manager'], self.manager.employee_id)
        
        # Verify hierarchy was created
        hierarchy = EmployeeReportingHierarchy.objects.get(employee=self.employee)
        self.assertEqual(hierarchy.manager, self.manager)
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'CREATE')
        self.assertEqual(log.model_name, 'EmployeeReportingHierarchy')
    
    def test_create_hierarchy_duplicate_employee(self):
        """Test creating hierarchy for employee that already has one"""
        url = '/api/employee/employee-hierarchy/create/'
        data = {
            'employee': self.ceo.employee_id,  # CEO already has a hierarchy
            'manager': self.manager.employee_id,
            'hierarchy_level': 1
        }
        
        response = self.client.post(url, data, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_create_hierarchy_self_reporting(self):
        """Test creating hierarchy where employee reports to themselves"""
        url = '/api/employee/employee-hierarchy/create/'
        data = {
            'employee': self.ceo.employee_id,
            'manager': self.ceo.employee_id,  # Employee reports to themselves
            'hierarchy_level': 1
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('cannot report to themselves', str(response.data))
    
    def test_update_hierarchy(self):
        """Test updating an existing hierarchy"""
        url = f'/api/employee/employee-hierarchy/{self.manager_hierarchy.id}/update/'
        data = {
            'employee': self.manager.employee_id,
            'manager': self.ceo.employee_id,
            'hierarchy_level': 1  # Change level from 2 to 1
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['hierarchy_level'], 1)
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'UPDATE')
        self.assertEqual(log.model_name, 'EmployeeReportingHierarchy')
        self.assertIn('hierarchy_level', log.changes)
    
    def test_delete_hierarchy(self):
        """Test deleting a hierarchy"""
        hierarchy_id = self.manager_hierarchy.id
        url = f'/api/employee/employee-hierarchy/{hierarchy_id}/delete/'
        
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        
        # Verify deletion
        self.assertFalse(
            EmployeeReportingHierarchy.objects.filter(id=hierarchy_id).exists()
        )
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'DELETE')
        self.assertEqual(log.model_name, 'EmployeeReportingHierarchy')
    
    def test_fetch_subordinates(self):
        """Test fetching subordinates for a manager"""
        url = f'/api/employee/employee-hierarchy/fetch-subordinates/?manager_id={self.ceo.employee_id}'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)  # CEO has 1 subordinate (manager)
        self.assertEqual(response.data[0]['employee'], self.manager.employee_id)
    
    def test_hierarchy_tree(self):
        """Test getting hierarchy tree structure"""
        url = '/api/employee/employee-hierarchy/hierarchy-tree/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        # Should return tree structure starting from top-level employees
        self.assertGreater(len(response.data), 0)
    
    def test_bulk_update_hierarchy(self):
        """Test bulk updating hierarchies"""
        url = '/api/employee/employee-hierarchy/bulk-update/'
        data = {
            'hierarchy_updates': [
                {
                    'employee_id': self.employee.employee_id,
                    'manager_id': self.manager.employee_id,
                    'hierarchy_level': 1
                }
            ]
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['updated_hierarchies']), 1)
        
        # Verify hierarchy was created
        hierarchy = EmployeeReportingHierarchy.objects.get(employee=self.employee)
        self.assertEqual(hierarchy.manager, self.manager)
    
    def test_deactivate_hierarchy(self):
        """Test deactivating a hierarchy"""
        url = '/api/employee/employee-hierarchy/deactivate/'
        # The endpoint identifies the row by its own primary key, not by employee.
        # Posting `employee_id` got "pk is required" and a 400.
        data = {'pk': self.manager_hierarchy.pk}

        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Verify hierarchy was deactivated
        hierarchy = EmployeeReportingHierarchy.objects.get(employee=self.manager)
        self.assertFalse(hierarchy.is_active)
    
    def test_hierarchy_analytics(self):
        """Test getting hierarchy analytics"""
        url = '/api/employee/employee-hierarchy/analytics/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Check expected analytics fields
        expected_fields = [
            'total_employees', 'total_managers', 'hierarchy_levels',
            'employees_without_manager', 'managers_with_most_subordinates',
            'average_span_of_control'
        ]
        
        for field in expected_fields:
            self.assertIn(field, response.data)
    
    def test_employees_by_level(self):
        """Test getting employees grouped by hierarchy level"""
        url = '/api/employee/employee-hierarchy/employees-by-level/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Should return employees grouped by level
        self.assertIn(2, response.data)  # Manager at level 2
        self.assertIn(3, response.data)  # CEO at level 3


class HierarchyValidatorTest(TestCase):
    """Test cases for HierarchyValidator utility class"""
    
    def setUp(self):
        # Create test employees
        self.emp1 = EmployeeBasicInformation.objects.create(
            employee_id='EMP001', employee_first_name='Employee 1', employee_status='ACTIVE',

        )
        self.emp2 = EmployeeBasicInformation.objects.create(
            employee_id='EMP002', employee_first_name='Employee 2',employee_status='ACTIVE',

        )
        self.emp3 = EmployeeBasicInformation.objects.create(
            employee_id='EMP003', employee_first_name='Employee 3', employee_status='ACTIVE',

        )
        
        # Create hierarchies: emp1 -> emp2 -> emp3
        EmployeeReportingHierarchy.objects.create(
            employee=self.emp2, manager=self.emp1, hierarchy_level=2
        )
        EmployeeReportingHierarchy.objects.create(
            employee=self.emp3, manager=self.emp2, hierarchy_level=1
        )
    
    def test_validate_circular_reporting_direct(self):
        """Test detecting direct circular reporting"""
        # Employee reporting to themselves
        result = HierarchyValidator.validate_circular_reporting(self.emp1.employee_id, self.emp1.employee_id)
        self.assertTrue(result)
    
    def test_validate_circular_reporting_indirect(self):
        """Test detecting indirect circular reporting"""
        # emp1 -> emp2 -> emp3, so emp3 -> emp1 would be circular
        result = HierarchyValidator.validate_circular_reporting(self.emp1.employee_id, self.emp3.employee_id)
        self.assertTrue(result)
    
    def test_validate_circular_reporting_valid(self):
        """Test valid reporting relationship"""
        # emp4 -> emp1 would be valid (no circular dependency)
        emp4 = EmployeeBasicInformation.objects.create(
            employee_id='EMP004', employee_first_name='Employee 4', employee_status='ACTIVE',
        )
        result = HierarchyValidator.validate_circular_reporting(emp4.employee_id, self.emp1.employee_id)
        self.assertFalse(result)
    
    def test_validate_hierarchy_level_basic(self):
        """Test basic hierarchy level validation"""
        # Valid levels
        result = HierarchyValidator.validate_hierarchy_level_basic(1)
        self.assertTrue(result)
        
        result = HierarchyValidator.validate_hierarchy_level_basic(5)
        self.assertTrue(result)
        
        # Invalid levels
        result = HierarchyValidator.validate_hierarchy_level_basic(0)
        self.assertFalse(result)
        
        result = HierarchyValidator.validate_hierarchy_level_basic(-1)
        self.assertFalse(result)


class HierarchyAnalyzerTest(TestCase):
    """Test cases for HierarchyAnalyzer utility class"""
    
    def setUp(self):
        # Create test employees and hierarchies
        self.ceo = EmployeeBasicInformation.objects.create(
            employee_id='CEO001', employee_first_name='CEO', employee_status='Active',
        )
        self.manager1 = EmployeeBasicInformation.objects.create(
            employee_id='MGR001', employee_first_name='Manager 1', employee_status='Active'
        )
        self.manager2 = EmployeeBasicInformation.objects.create(
            employee_id='MGR002', employee_first_name='Manager 2', employee_status='Active'
        )
        self.emp1 = EmployeeBasicInformation.objects.create(
            employee_id='EMP001', employee_first_name='Employee 1', employee_status='Active'
        )
        self.emp2 = EmployeeBasicInformation.objects.create(
            employee_id='EMP002', employee_first_name='Employee 2', employee_status='Active'
        )
        
        # Create hierarchy: CEO -> Manager1 -> Employee1
        #                       -> Manager2 -> Employee2
        EmployeeReportingHierarchy.objects.create(
            employee=self.ceo, manager=None, hierarchy_level=3
        )
        EmployeeReportingHierarchy.objects.create(
            employee=self.manager1, manager=self.ceo, hierarchy_level=2
        )
        EmployeeReportingHierarchy.objects.create(
            employee=self.manager2, manager=self.ceo, hierarchy_level=2
        )
        EmployeeReportingHierarchy.objects.create(
            employee=self.emp1, manager=self.manager1, hierarchy_level=1
        )
        EmployeeReportingHierarchy.objects.create(
            employee=self.emp2, manager=self.manager2, hierarchy_level=1
        )
    
    def test_get_employee_reporting_chain(self):
        """Test getting complete reporting chain for employee"""
        chain = HierarchyAnalyzer.get_employee_reporting_chain(self.emp1.employee_id)
        
        self.assertEqual(len(chain), 3)  # emp1 -> manager1 -> ceo
        self.assertEqual(chain[0]['employee_id'], 'EMP001')
        self.assertEqual(chain[1]['employee_id'], 'MGR001')
        self.assertEqual(chain[2]['employee_id'], 'CEO001')
    
    def test_get_all_subordinates_direct(self):
        """Test getting direct subordinates only"""
        subordinates = HierarchyAnalyzer.get_all_subordinates(
            self.ceo.employee_id, include_indirect=False
        )
        
        self.assertEqual(len(subordinates), 2)  # 2 direct subordinates
        employee_ids = [sub['employee_id'] for sub in subordinates]
        self.assertIn('MGR001', employee_ids)
        self.assertIn('MGR002', employee_ids)
    
    def test_get_all_subordinates_indirect(self):
        """Test getting all subordinates including indirect"""
        subordinates = HierarchyAnalyzer.get_all_subordinates(
            self.ceo.employee_id, include_indirect=True
        )
        
        self.assertEqual(len(subordinates), 4)  # 2 direct + 2 indirect
        employee_ids = [sub['employee_id'] for sub in subordinates]
        self.assertIn('MGR001', employee_ids)
        self.assertIn('MGR002', employee_ids)
        self.assertIn('EMP001', employee_ids)
        self.assertIn('EMP002', employee_ids)
    
    def test_get_hierarchy_metrics(self):
        """Test getting hierarchy metrics"""
        metrics = HierarchyAnalyzer.get_hierarchy_metrics()
        
        self.assertEqual(metrics['total_employees'], 5)
        self.assertEqual(metrics['total_managers'], 3)  # CEO, Manager1, Manager2
        self.assertEqual(metrics['top_level_employees'], 1)  # CEO
        self.assertEqual(metrics['leaf_employees'], 2)  # EMP001, EMP002
        self.assertEqual(metrics['max_hierarchy_level'], 3)
        self.assertEqual(metrics['min_hierarchy_level'], 1)
    
    def test_find_potential_hierarchy_issues(self):
        """Test identifying potential hierarchy issues"""
        issues = HierarchyAnalyzer.find_potential_hierarchy_issues()
        
        # With proper test data, there should be no issues
        self.assertEqual(len(issues['circular_dependencies']), 0)
        self.assertEqual(len(issues['orphaned_employees']), 0)
        self.assertEqual(len(issues['multiple_active_hierarchies']), 0)


class AuditLogTest(APITestCase):
    """Test cases for audit logging functionality"""
    
    def setUp(self):
        # Superuser: the hierarchy endpoints are wrapped in @require_permission and
        # this fixture grants no permissions, so every request came back 403 against
        # an assertion that never looked at it. require_permission short-circuits on
        # is_superuser — same treatment as the payroll and employee-CRUD suites.
        self.user = User.objects.create_superuser(
            username='testuser',
            email='test@example.com',
            password='testpass123'
        )
        self.client.force_authenticate(user=self.user)


        self.employee = EmployeeBasicInformation.objects.create(
            employee_id='EMP003',
            employee_first_name='Jane',
            employee_last_name='Employee',
            employee_status='ACTIVE',
        )
    
    def test_audit_log_create_action(self):
        """Test that create actions are logged"""
        url = '/api/employee/employee-hierarchy/create/'
        data = {
            'employee': self.employee.employee_id,
            'manager': None,
            'hierarchy_level': 1
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        
        # Check audit log
        log = CRUDLog.objects.filter(action='CREATE').last()
        self.assertIsNotNone(log)
        self.assertEqual(log.model_name, 'EmployeeReportingHierarchy')
        self.assertEqual(log.user, self.user)
        self.assertIsNotNone(log.changes)
    
    def test_audit_log_read_action(self):
        """Test that read actions are logged"""
        url = '/api/employee/employee-hierarchy/fetch-all/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Check audit log
        log = CRUDLog.objects.filter(action='READ').last()
        self.assertIsNotNone(log)
        self.assertEqual(log.model_name, 'EmployeeReportingHierarchy')
        self.assertEqual(log.record_id, 'all')
    
    def test_audit_log_ip_capture(self):
        """Test that IP address is captured in audit logs"""
        url = '/api/employee/employee-hierarchy/fetch-all/'
        response = self.client.get(url, HTTP_X_FORWARDED_FOR='192.168.1.1')
        
        log = CRUDLog.objects.last()
        self.assertEqual(log.ip_address, '192.168.1.1')
    
    def test_complex_reporting_chain_scenario(self):

        emp_10006 = EmployeeBasicInformation.objects.create(
            employee_id='TCL 10006', employee_first_name='General Manager', employee_status='Active'
        )
        emp_10007 = EmployeeBasicInformation.objects.create(
            employee_id='TCL 10007', employee_first_name='Assistant Manager', employee_status='Active'
        )
        emp_10008 = EmployeeBasicInformation.objects.create(
            employee_id='TCL 10008', employee_first_name='Director', employee_status='Active'
        )
        emp_10009 = EmployeeBasicInformation.objects.create(
            employee_id='TCL 10009', employee_first_name='Electrical Engineer', employee_status='Active'
        )
        ceo = EmployeeBasicInformation.objects.create(
            employee_id='CEO001', employee_first_name='CEO', employee_status='Active',
        )
        
        # Create reporting chain: 10009 → 10008 → 10007 → 10006 → 10001
        hierarchy_data = [
            {'employee': ceo.employee_id, 'manager': None, 'hierarchy_level': 4},
            {'employee': emp_10006.employee_id, 'manager': ceo.employee_id, 'hierarchy_level': 3},
            {'employee': emp_10007.employee_id, 'manager': emp_10006.employee_id, 'hierarchy_level': 2},
            {'employee': emp_10008.employee_id, 'manager': emp_10007.employee_id, 'hierarchy_level': 1},
            {'employee': emp_10009.employee_id, 'manager': emp_10008.employee_id, 'hierarchy_level': 1}
        ]
        
        # All should be created successfully
        for data in hierarchy_data:
            url = '/api/employee/employee-hierarchy/create/'
            response = self.client.post(url, data, format='json')
            self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        
        # Verify the complete chain exists
        chain = HierarchyAnalyzer.get_employee_reporting_chain(emp_10009.employee_id)
        self.assertEqual(len(chain), 5)  # 10009 → 10008 → 10007 → 10006 → CEO
        
        chain_employee_ids = [link['employee_id'] for link in chain]
        expected_chain = ['TCL 10009', 'TCL 10008', 'TCL 10007', 'TCL 10006', 'CEO001']
        self.assertEqual(chain_employee_ids, expected_chain)
    
    def test_audit_log_user_agent_capture(self):
        """Test that user agent is captured in audit logs"""
        url = '/api/employee/employee-hierarchy/fetch-all/'
        response = self.client.get(url, HTTP_USER_AGENT='TestUserAgent/1.0')
        
        log = CRUDLog.objects.last()
        self.assertEqual(log.user_agent, 'TestUserAgent/1.0')