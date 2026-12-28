from django.test import TestCase
from django.urls import reverse
from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase
from rest_framework import status
from audit.models import CRUDLog
from business_company.models import (
    Company, CompanyLocation, CompanyDepartment, Designation
)
from employee.models import EmployeeBasicInformation
import json
from datetime import date

User = get_user_model()

class BaseEmployeeAPITestCase(APITestCase):
    """Base test case with common setup for employee tests"""
    
    def setUp(self):
        # Superuser, because every endpoint under test is wrapped in @require_permission
        # and this fixture grants no permissions — without it each of these cases asserted
        # against a 403 it never looked at. require_permission short-circuits on
        # is_superuser, and PrivateUserData hands a superuser every company, so these
        # tests exercise the viewsets rather than the permission matrix. Same treatment
        # the payroll suite already carries.
        self.user = User.objects.create_superuser(
            username='testuser',
            password='testpass123',
            email='test@example.com'
        )
        self.client.force_authenticate(user=self.user)
        
        # Create test company and related objects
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
        
        # `Designation.department` was dropped in business_company migration 0043
        # (2026-08-03); a designation belongs to the company, not to one department.
        # Passing it here raised TypeError in setUp, taking all 32 tests in this file
        # down before any of them reached an endpoint.
        self.designation = Designation.objects.create(
            company=self.company,
            title='Software Engineer',
            designation_weight=100,
            is_management=False,
            is_executive=False
        )
        
        # Create a test employee
        self.employee = EmployeeBasicInformation.objects.create(
            employee_id='EMP001',
            employee_first_name='John',
            employee_last_name='Doe',
            employee_company=self.company,
            employee_working_location=self.location,
            employee_department=self.department,
            employee_designation=self.designation,
            employee_status='Active',
            employee_joining_date=date(2022, 1, 15)
        )
        
        # Clear any existing audit logs from setup
        CRUDLog.objects.all().delete()
    
    def verify_audit_log(self, action, model_name, record_id=None):
        """Helper method to verify audit log entries"""
        log = CRUDLog.objects.filter(action=action, model_name=model_name).last()
        self.assertIsNotNone(log, f"No audit log found for {action} on {model_name}")
        
        if record_id:
            self.assertEqual(log.record_id, str(record_id))
        
        self.assertEqual(log.user, self.user)
        return log

class EmployeeBasicInformationViewSetTests(BaseEmployeeAPITestCase):
    """Test cases for EmployeeBasicInformationViewSet"""
    
    def test_fetch_all_employees(self):
        """Test fetching all employees"""
        url = '/api/employee/employees/fetch-all/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['employee_id'], 'EMP001')
        
        # Verify audit log
        self.assertFalse(CRUDLog.objects.filter(action='READ').exists())
    
    def test_unauthenticated_access(self):
        """Test unauthenticated access is denied"""
        self.client.force_authenticate(user=None)
        url = '/api/employee/employees/fetch-all/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
