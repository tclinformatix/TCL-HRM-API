from django.test import TestCase
from django.urls import reverse
from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase
from rest_framework import status
from audit.models import CRUDLog
from business_company.models import (
    Company, CompanyLocation, CompanyDepartment, Designation
)
from employee.models import (
    EmployeeBasicInformation,
    EmployeePersonalInformation,
    EmployeeEducationalInformation,
    EmployeeWorkExperience,
    EmployeeNationalityInformation,
    EmployeeContactInformation,
    EmployeeMedicalHistory,
    EmployeePoliceCaseInformation,
    EmployeeBankInformation
)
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
        self.verify_audit_log('READ', 'EmployeeBasicInformation', 'all')
    
    def test_fetch_single_employee(self):
        """Test fetching a single employee"""
        url = f'/api/employee/employees/{self.employee.employee_id}/fetch-employee/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['employee_id'], 'EMP001')
        self.assertEqual(response.data['employee_first_name'], 'John')
        
        # Verify audit log
        self.verify_audit_log('READ', 'EmployeeBasicInformation', self.employee.employee_id)
    
    def test_fetch_employee_detail(self):
        """Test fetching detailed employee information"""
        url = f'/api/employee/employees/{self.employee.employee_id}/fetch-employee-detail/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['employee_id'], 'EMP001')
        
        # Verify audit log
        self.verify_audit_log('READ', 'EmployeeDetailView', self.employee.employee_id)
    
    def test_create_employee(self):
        """Test creating a new employee"""
        url = '/api/employee/employees/create/'
        data = {
            'employee_id': 'EMP002',
            'employee_first_name': 'Jane',
            'employee_last_name': 'Smith',
            'employee_company': self.company.id,
            'employee_working_location': self.location.id,
            'employee_department': self.department.id,
            'employee_designation': self.designation.id,
            'employee_status': 'Active',
            'employee_joining_date': '2022-02-15'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['employee_id'], 'EMP002')
        self.assertEqual(response.data['employee_first_name'], 'Jane')
        
        # Verify in database
        self.assertTrue(EmployeeBasicInformation.objects.filter(employee_id='EMP002').exists())
        
        # Verify audit log
        log = self.verify_audit_log('CREATE', 'EmployeeBasicInformation', 'EMP002')
        self.assertIn('employee_first_name', log.changes)
    
    def test_update_employee(self):
        """Test updating an employee"""
        url = f'/api/employee/employees/{self.employee.employee_id}/update/'
        data = {
            'employee_id': self.employee.employee_id,
            'employee_first_name': 'Johnny',
            'employee_last_name': 'Doe',
            'employee_company': self.company.id,
            'employee_working_location': self.location.id,
            'employee_department': self.department.id,
            'employee_designation': self.designation.id,
            'employee_status': 'Active',
            'employee_joining_date': '2022-01-15'
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['employee_first_name'], 'Johnny')
        
        # Verify in database
        self.employee.refresh_from_db()
        self.assertEqual(self.employee.employee_first_name, 'Johnny')
        
        # Verify audit log
        log = self.verify_audit_log('UPDATE', 'EmployeeBasicInformation', self.employee.employee_id)
        self.assertIn('employee_first_name', log.changes)
        self.assertEqual(log.changes['employee_first_name']['old'], 'John')
        self.assertEqual(log.changes['employee_first_name']['new'], 'Johnny')
    
    def test_delete_employee(self):
        """Test deleting an employee"""
        employee_id = self.employee.employee_id
        url = f'/api/employee/employees/{employee_id}/delete/'
        
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        
        # Verify deletion
        self.assertFalse(EmployeeBasicInformation.objects.filter(employee_id=employee_id).exists())
        
        # Verify audit log
        log = self.verify_audit_log('DELETE', 'EmployeeBasicInformation', employee_id)
        self.assertIn('employee_first_name', log.changes)
    
    def test_unauthenticated_access(self):
        """Test unauthenticated access is denied"""
        self.client.force_authenticate(user=None)
        url = '/api/employee/employees/fetch-all/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

class EmployeePersonalInformationViewSetTests(BaseEmployeeAPITestCase):
    """Test cases for EmployeePersonalInformationViewSet"""
    
    def setUp(self):
        super().setUp()
        
        # Create test personal information
        self.personal_info = EmployeePersonalInformation.objects.create(
            employee_id=self.employee,
            employee_gender='male',
            employee_fathers_name='John Doe Sr.',
            employee_mothers_name='Jane Doe',
            employee_marital_status='Single',
            employee_blood_group='B+',
            employee_date_of_birth=date(1990, 5, 15)
        )
    
    def test_fetch_all_personal_info(self):
        """Test fetching all personal information"""
        url = '/api/employee/employee-personal-info/fetch-all/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['employee_id'], self.employee.employee_id)
        
        # Verify audit log
        self.verify_audit_log('READ', 'EmployeePersonalInformation', 'all')
    
    def test_fetch_single_personal_info(self):
        """Test fetching personal information for a single employee"""
        url = f'/api/employee/employee-personal-info/{self.employee.employee_id}/fetch-personal-info/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['employee_id'], self.employee.employee_id)
        self.assertEqual(response.data['employee_blood_group'], 'B+')
        
        # Verify audit log
        self.verify_audit_log('READ', 'EmployeePersonalInformation', self.employee.employee_id)
    
    def test_create_personal_info(self):
        """Test creating personal information for a new employee"""
        # Create a new employee for this test
        new_employee = EmployeeBasicInformation.objects.create(
            employee_id='EMP003',
            employee_first_name='Alice',
            employee_last_name='Johnson',
            employee_company=self.company,
            employee_status='Active',
            employee_joining_date=date(2022, 3, 15)
        )
        
        url = '/api/employee/employee-personal-info/create/'
        data = {
            'employee_id': new_employee.employee_id,
            'employee_gender': 'female',
            'employee_fathers_name': 'Robert Johnson',
            'employee_mothers_name': 'Sarah Johnson',
            'employee_marital_status': 'Married',
            'employee_spouse_name': 'Mike Johnson',
            'employee_blood_group': 'O+',
            'employee_date_of_birth': '1985-07-22'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['employee_gender'], 'female')
        
        # Verify in database
        self.assertTrue(EmployeePersonalInformation.objects.filter(employee_id=new_employee).exists())
        
        # Verify audit log
        log = self.verify_audit_log('CREATE', 'EmployeePersonalInformation', new_employee.employee_id)
        self.assertIn('employee_gender', log.changes)
    
    def test_update_personal_info(self):
        """Test updating personal information"""
        url = f'/api/employee/employee-personal-info/{self.employee.employee_id}/update/'
        data = {
            'employee_id': self.employee.employee_id,
            'employee_gender': 'male',
            'employee_fathers_name': 'John Doe Sr.',
            'employee_mothers_name': 'Jane Doe',
            'employee_marital_status': 'Married',  # Changed from Single to Married
            'employee_spouse_name': 'Mary Doe',
            'employee_blood_group': 'B+',
            'employee_date_of_birth': '1990-05-15'
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['employee_marital_status'], 'Married')
        self.assertEqual(response.data['employee_spouse_name'], 'Mary Doe')
        
        # Verify in database
        self.personal_info.refresh_from_db()
        self.assertEqual(self.personal_info.employee_marital_status, 'Married')
        
        # Verify audit log
        log = self.verify_audit_log('UPDATE', 'EmployeePersonalInformation', self.employee.employee_id)
        self.assertIn('employee_marital_status', log.changes)
        self.assertEqual(log.changes['employee_marital_status']['old'], 'Single')
        self.assertEqual(log.changes['employee_marital_status']['new'], 'Married')
    
    def test_delete_personal_info(self):
        """Test deleting personal information"""
        url = f'/api/employee/employee-personal-info/{self.employee.employee_id}/delete/'
        
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        
        # Verify deletion
        self.assertFalse(EmployeePersonalInformation.objects.filter(employee_id=self.employee).exists())
        
        # Verify audit log
        log = self.verify_audit_log('DELETE', 'EmployeePersonalInformation', self.employee.employee_id)
        self.assertIn('employee_gender', log.changes)

class EmployeeNationalityInformationViewSetTests(BaseEmployeeAPITestCase):
    """Test cases for EmployeeNationalityInformationViewSet"""
    
    def setUp(self):
        super().setUp()
        
        # Create test nationality information
        self.nationality_info = EmployeeNationalityInformation.objects.create(
            employee_id=self.employee,
            employee_nationality='Bangladeshi',
            employee_national_id='123456789'
        )
    
    def test_fetch_all_nationality_info(self):
        """Test fetching all nationality information"""
        url = '/api/employee/employee-nationality-info/fetch-all/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['employee_nationality'], 'Bangladeshi')
        
        # Verify audit log
        self.verify_audit_log('READ', 'EmployeeNationalityInformation', 'all')
    
    def test_fetch_single_nationality_info(self):
        """Test fetching nationality information for a single employee"""
        url = f'/api/employee/employee-nationality-info/{self.employee.employee_id}/fetch-nationality-info/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['employee_nationality'], 'Bangladeshi')
        self.assertEqual(response.data['employee_national_id'], '123456789')
        
        # Verify audit log
        self.verify_audit_log('READ', 'EmployeeNationalityInformation', self.employee.employee_id)
    
    def test_create_nationality_info(self):
        """Test creating nationality information for a new employee"""
        # Create a new employee for this test
        new_employee = EmployeeBasicInformation.objects.create(
            employee_id='EMP006',
            employee_first_name='Michael',
            employee_last_name='Green',
            employee_company=self.company,
            employee_status='Active',
            employee_joining_date=date(2022, 6, 15)
        )
        
        url = '/api/employee/employee-nationality-info/create/'
        data = {
            'employee_id': new_employee.employee_id,
            'employee_nationality': 'Indian',
            'employee_national_id': '987654321',
            'employee_passport_number': 'P123456'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['employee_nationality'], 'Indian')
        
        # Verify in database
        self.assertTrue(EmployeeNationalityInformation.objects.filter(employee_id=new_employee).exists())
        
        # Verify audit log
        log = self.verify_audit_log('CREATE', 'EmployeeNationalityInformation', new_employee.employee_id)
        self.assertIn('employee_nationality', log.changes)
    
    def test_update_nationality_info(self):
        """Test updating nationality information"""
        url = f'/api/employee/employee-nationality-info/{self.employee.employee_id}/update/'
        data = {
            'employee_id': self.employee.employee_id,
            'employee_nationality': 'Bangladeshi',
            'employee_national_id': '987654321',  # Changed national ID
            'employee_passport_number': 'P654321'  # Added passport number
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['employee_national_id'], '987654321')
        self.assertEqual(response.data['employee_passport_number'], 'P654321')
        
        # Verify in database
        self.nationality_info.refresh_from_db()
        self.assertEqual(self.nationality_info.employee_national_id, '987654321')
        
        # Verify audit log
        log = self.verify_audit_log('UPDATE', 'EmployeeNationalityInformation', self.employee.employee_id)
        self.assertIn('employee_national_id', log.changes)
        self.assertEqual(log.changes['employee_national_id']['old'], '123456789')
        self.assertEqual(log.changes['employee_national_id']['new'], '987654321')
    
    def test_delete_nationality_info(self):
        """Test deleting nationality information"""
        url = f'/api/employee/employee-nationality-info/{self.employee.employee_id}/delete/'
        
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        
        # Verify deletion
        self.assertFalse(EmployeeNationalityInformation.objects.filter(employee_id=self.employee).exists())
        
        # Verify audit log
        log = self.verify_audit_log('DELETE', 'EmployeeNationalityInformation', self.employee.employee_id)
        self.assertIn('employee_nationality', log.changes)


class EmployeeContactInformationViewSetTests(BaseEmployeeAPITestCase):
    """Test cases for EmployeeContactInformationViewSet"""
    
    def setUp(self):
        super().setUp()
        
        # Create test contact information
        self.contact_info = EmployeeContactInformation.objects.create(
            employee_id=self.employee,
            employee_personal_contact_no='+8801712345678',
            employee_personal_email='john.doe@example.com',
            employee_present_address='123 Present St, City',
            employee_permanent_address='456 Permanent St, City'
        )
    
    def test_fetch_all_contact_info(self):
        """Test fetching all contact information"""
        url = '/api/employee/employee-contact-info/fetch-all/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['employee_personal_email'], 'john.doe@example.com')
        
        # Verify audit log
        self.verify_audit_log('READ', 'EmployeeContactInformation', 'all')
    
    def test_fetch_single_contact_info(self):
        """Test fetching contact information for a single employee"""
        url = f'/api/employee/employee-contact-info/{self.employee.employee_id}/fetch-contact-info/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['employee_personal_contact_no'], '+8801712345678')
        self.assertEqual(response.data['employee_personal_email'], 'john.doe@example.com')
        
        # Verify audit log
        self.verify_audit_log('READ', 'EmployeeContactInformation', self.employee.employee_id)
    
    def test_create_contact_info(self):
        """Test creating contact information for a new employee"""
        # Create a new employee for this test
        new_employee = EmployeeBasicInformation.objects.create(
            employee_id='EMP007',
            employee_first_name='David',
            employee_last_name='Wilson',
            employee_company=self.company,
            employee_status='Active',
            employee_joining_date=date(2022, 7, 15)
        )
        
        url = '/api/employee/employee-contact-info/create/'
        data = {
            'employee_id': new_employee.employee_id,
            'employee_personal_contact_no': '+8801798765432',
            'employee_personal_email': 'david.wilson@example.com',
            'employee_office_email': 'david.wilson@testcompany.com',
            'employee_present_address': '789 Present St, City',
            'employee_permanent_address': '101 Permanent St, City'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['employee_personal_email'], 'david.wilson@example.com')
        
        # Verify in database
        self.assertTrue(EmployeeContactInformation.objects.filter(employee_id=new_employee).exists())
        
        # Verify audit log
        log = self.verify_audit_log('CREATE', 'EmployeeContactInformation', new_employee.employee_id)
        self.assertIn('employee_personal_email', log.changes)
    
    def test_update_contact_info(self):
        """Test updating contact information"""
        url = f'/api/employee/employee-contact-info/{self.employee.employee_id}/update/'
        data = {
            'employee_id': self.employee.employee_id,
            'employee_personal_contact_no': '+8801712345678',
            'employee_alternative_contact_no': '+8801798765432',  # Added alternative contact
            'employee_personal_email': 'john.doe.updated@example.com',  # Updated email
            'employee_office_email': 'john.doe@testcompany.com',  # Added office email
            'employee_present_address': '123 Present St, City',
            'employee_permanent_address': '456 Permanent St, City'
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['employee_personal_email'], 'john.doe.updated@example.com')
        self.assertEqual(response.data['employee_office_email'], 'john.doe@testcompany.com')
        
        # Verify in database
        self.contact_info.refresh_from_db()
        self.assertEqual(self.contact_info.employee_personal_email, 'john.doe.updated@example.com')
        
        # Verify audit log
        log = self.verify_audit_log('UPDATE', 'EmployeeContactInformation', self.employee.employee_id)
        self.assertIn('employee_personal_email', log.changes)
        self.assertEqual(log.changes['employee_personal_email']['old'], 'john.doe@example.com')
        self.assertEqual(log.changes['employee_personal_email']['new'], 'john.doe.updated@example.com')
    
    def test_delete_contact_info(self):
        """Test deleting contact information"""
        url = f'/api/employee/employee-contact-info/{self.employee.employee_id}/delete/'
        
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        
        # Verify deletion
        self.assertFalse(EmployeeContactInformation.objects.filter(employee_id=self.employee).exists())
        
        # Verify audit log
        log = self.verify_audit_log('DELETE', 'EmployeeContactInformation', self.employee.employee_id)
        self.assertIn('employee_personal_email', log.changes)

class EmployeeAuditLogTests(BaseEmployeeAPITestCase):
    """Tests for audit logging functionality for all employee-related operations"""
    
    def test_audit_log_creation_for_all_operations(self):
        """Test that audit logs are created for create, read, update and delete operations"""
        # Test CREATE operation and audit log
        create_url = '/api/employee/employees/create/'
        create_data = {
            'employee_id': 'EMP011',
            'employee_first_name': 'New',
            'employee_last_name': 'Employee',
            'employee_company': self.company.id,
            'employee_status': 'Active',
            'employee_joining_date': '2022-11-15'
        }
        self.client.post(create_url, create_data, format='json')
        
        create_log = CRUDLog.objects.filter(action='CREATE', model_name='EmployeeBasicInformation', record_id='EMP011').first()
        self.assertIsNotNone(create_log)
        self.assertEqual(create_log.user, self.user)
        self.assertIn('employee_first_name', create_log.changes)
        
        # Test READ operation and audit log
        read_url = f'/api/employee/employees/{self.employee.employee_id}/fetch-employee/'
        self.client.get(read_url)
        
        read_log = CRUDLog.objects.filter(action='READ', model_name='EmployeeBasicInformation', record_id=self.employee.employee_id).first()
        self.assertIsNotNone(read_log)
        self.assertEqual(read_log.user, self.user)
        
        # Test UPDATE operation and audit log
        update_url = f'/api/employee/employees/{self.employee.employee_id}/update/'
        update_data = {
            'employee_id': self.employee.employee_id,
            'employee_first_name': 'Updated',
            'employee_last_name': 'Doe',
            'employee_company': self.company.id,
            'employee_status': 'Active',
            'employee_joining_date': '2022-01-15'
        }
        self.client.put(update_url, update_data, format='json')
        
        update_log = CRUDLog.objects.filter(action='UPDATE', model_name='EmployeeBasicInformation', record_id=self.employee.employee_id).first()
        self.assertIsNotNone(update_log)
        self.assertEqual(update_log.user, self.user)
        self.assertIn('employee_first_name', update_log.changes)
        
        # Test DELETE operation and audit log
        delete_url = f'/api/employee/employees/{self.employee.employee_id}/delete/'
        self.client.delete(delete_url)
        
        delete_log = CRUDLog.objects.filter(action='DELETE', model_name='EmployeeBasicInformation', record_id=self.employee.employee_id).first()
        self.assertIsNotNone(delete_log)
        self.assertEqual(delete_log.user, self.user)
        self.assertIn('employee_first_name', delete_log.changes)
    
    def test_audit_log_fields(self):
        """Test that audit logs contain all required fields"""
        # Create a personal info record to generate an audit log
        url = '/api/employee/employee-personal-info/create/'
        data = {
            'employee_id': self.employee.employee_id,
            'employee_gender': 'male',
            'employee_fathers_name': 'John Doe Sr.',
            'employee_mothers_name': 'Jane Doe',
            'employee_marital_status': 'Single',
            'employee_blood_group': 'B+',
            'employee_date_of_birth': '1990-05-15'
        }
        self.client.post(url, data, format='json')
        
        # Get the most recent audit log
        log = CRUDLog.objects.latest('timestamp')
        
        # Verify all fields are present
        self.assertEqual(log.user, self.user)
        self.assertEqual(log.action, 'CREATE')
        self.assertEqual(log.model_name, 'EmployeePersonalInformation')
        self.assertEqual(log.record_id, self.employee.employee_id)
        self.assertIsNotNone(log.ip_address)
        self.assertIsNotNone(log.timestamp)
        self.assertIsNotNone(log.changes)
        
        # Verify changes contains the data
        self.assertIn('employee_gender', log.changes)
        self.assertEqual(log.changes['employee_gender'], 'male')
    
    def test_audit_log_for_update_with_changes(self):
        """Test that audit logs correctly track changes during updates"""
        # Create a test record first
        personal_info = EmployeePersonalInformation.objects.create(
            employee_id=self.employee,
            employee_gender='male',
            employee_fathers_name='John Doe Sr.',
            employee_mothers_name='Jane Doe',
            employee_marital_status='Single',
            employee_blood_group='B+',
            employee_date_of_birth=date(1990, 5, 15)
        )
        
        # Clear existing logs
        CRUDLog.objects.all().delete()
        
        # Update the record
        url = f'/api/employee/employee-personal-info/{self.employee.employee_id}/update/'
        data = {
            'employee_id': self.employee.employee_id,
            'employee_gender': 'male',
            'employee_fathers_name': 'John Doe Senior',  # Changed
            'employee_mothers_name': 'Jane Doe',
            'employee_marital_status': 'Married',  # Changed
            'employee_spouse_name': 'Mary Doe',  # Added
            'employee_blood_group': 'B+',
            'employee_date_of_birth': '1990-05-15'
        }
        self.client.put(url, data, format='json')
        
        # Get the update log
        log = CRUDLog.objects.filter(action='UPDATE', model_name='EmployeePersonalInformation').first()
        
        # Verify changes are correctly tracked
        self.assertIn('employee_fathers_name', log.changes)
        self.assertEqual(log.changes['employee_fathers_name']['old'], 'John Doe Sr.')
        self.assertEqual(log.changes['employee_fathers_name']['new'], 'John Doe Senior')
        
        self.assertIn('employee_marital_status', log.changes)
        self.assertEqual(log.changes['employee_marital_status']['old'], 'Single')
        self.assertEqual(log.changes['employee_marital_status']['new'], 'Married')
        
        # Fields that didn't change should not be in the changes
        self.assertNotIn('employee_gender', log.changes)
        self.assertNotIn('employee_blood_group', log.changes)


class EmployeeErrorHandlingTests(BaseEmployeeAPITestCase):
    """Tests for error handling in employee viewsets"""
    
    def test_invalid_employee_id(self):
        """Test handling of invalid employee ID"""
        url = '/api/employee/employees/INVALID_ID/fetch-employee/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertIn('error', response.data)
    
    def test_missing_required_fields(self):
        """Test handling of missing required fields"""
        url = '/api/employee/employees/create/'
        # Missing required employee_id and employee_joining_date
        data = {
            'employee_first_name': 'Test',
            'employee_last_name': 'User',
            'employee_company': self.company.id,
            'employee_status': 'Active'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('employee_id', response.data)
    
    def test_duplicate_employee_id(self):
        """Test handling of duplicate employee ID"""
        url = '/api/employee/employees/create/'
        # Try to create an employee with the same ID as an existing one
        data = {
            'employee_id': self.employee.employee_id,  # Already exists
            'employee_first_name': 'Duplicate',
            'employee_last_name': 'User',
            'employee_company': self.company.id,
            'employee_status': 'Active',
            'employee_joining_date': '2022-12-01'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_invalid_foreign_key(self):
        """Test handling of invalid foreign key references"""
        url = '/api/employee/employee-personal-info/create/'
        data = {
            'employee_id': 'NONEXISTENT_ID',  # Non-existent employee
            'employee_gender': 'male',
            'employee_fathers_name': 'Test Father',
            'employee_mothers_name': 'Test Mother',
            'employee_marital_status': 'Single',
            'employee_blood_group': 'A+',
            'employee_date_of_birth': '1995-01-01'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_unauthenticated_access_denied(self):
        """Test that unauthenticated access is denied for all endpoints"""
        # Log out the client
        self.client.force_authenticate(user=None)
        
        # Try to access different endpoints
        endpoints = [
            '/api/employee/employees/fetch-all/',
            f'/api/employee/employees/{self.employee.employee_id}/fetch-employee/',
            '/api/employee/employee-personal-info/fetch-all/',
            '/api/employee/employee-educational-info/fetch-all/',
            '/api/employee/employee-work-experience/fetch-all/',
            '/api/employee/employee-nationality-info/fetch-all/',
            '/api/employee/employee-contact-info/fetch-all/',
            '/api/employee/employee-medical-history/fetch-all/',
            '/api/employee/employee-police-case-info/fetch-all/',
            '/api/employee/employee-bank-info/fetch-all/'
        ]
        
        for endpoint in endpoints:
            response = self.client.get(endpoint)
            self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED,
                            f"Endpoint {endpoint} did not return 401 for unauthenticated access")


class EmployeeDetailSerializerTests(BaseEmployeeAPITestCase):
    """Tests for the EmployeeDetailSerializer"""
    
    def setUp(self):
        super().setUp()
        
        # Create test records for all related models
        self.personal_info = EmployeePersonalInformation.objects.create(
            employee_id=self.employee,
            employee_gender='male',
            employee_fathers_name='John Doe Sr.',
            employee_mothers_name='Jane Doe',
            employee_marital_status='Single',
            employee_blood_group='B+',
            employee_date_of_birth=date(1990, 5, 15)
        )
        
        self.educational_info = EmployeeEducationalInformation.objects.create(
            employee_id=self.employee,
            employee_highest_achieved_degree='Bachelor',
            employee_highest_achieving_institution_name='Test University'
        )
        
        self.nationality_info = EmployeeNationalityInformation.objects.create(
            employee_id=self.employee,
            employee_nationality='Bangladeshi',
            employee_national_id='123456789'
        )
        
        self.contact_info = EmployeeContactInformation.objects.create(
            employee_id=self.employee,
            employee_personal_contact_no='+8801712345678',
            employee_personal_email='john.doe@example.com',
            employee_present_address='123 Present St, City',
            employee_permanent_address='456 Permanent St, City'
        )
    
    def test_detail_serializer_includes_all_related_info(self):
        """Test that the detail serializer includes information from all related models"""
        url = f'/api/employee/employees/{self.employee.employee_id}/fetch-employee-detail/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Verify basic info is included
        self.assertEqual(response.data['employee_id'], self.employee.employee_id)
        self.assertEqual(response.data['employee_first_name'], self.employee.employee_first_name)
        
        # Verify all related info is included
        self.assertIsNotNone(response.data['personal_information'])
        self.assertEqual(response.data['personal_information']['employee_gender'], 'male')
        
        self.assertIsNotNone(response.data['educational_information'])
        self.assertEqual(response.data['educational_information']['employee_highest_achieved_degree'], 'Bachelor')
        
        self.assertIsNotNone(response.data['nationality_information'])
        self.assertEqual(response.data['nationality_information']['employee_nationality'], 'Bangladeshi')
        
        self.assertIsNotNone(response.data['contact_information'])
        self.assertEqual(response.data['contact_information']['employee_personal_email'], 'john.doe@example.com')
        
        # Fields that don't have data should be None
        self.assertIsNone(response.data['work_experience'])
        self.assertIsNone(response.data['medical_history'])
        self.assertIsNone(response.data['police_case_information'])
        self.assertIsNone(response.data['bank_information'])
    
    def test_detail_serializer_with_all_info(self):
        """Test the detail serializer with all possible information filled in"""
        # Create the missing related records
        work_experience = EmployeeWorkExperience.objects.create(
            employee_id=self.employee,
            # The field is `employee_previous_organization_name`; the capitalised form
            # is only its verbose_name, which is not a constructor keyword.
            employee_previous_organization_name='Previous Company',
            employee_previous_organization_designation='Junior Developer',
            employee_previous_organization_joining_date=date(2020, 1, 1),
            employee_previous_organization_leaving_date=date(2021, 12, 31)
        )
        
        medical_history = EmployeeMedicalHistory.objects.create(
            employee_id=self.employee,
            diabetes_history=True,
            blood_pressure_history=True,
            allergy_history='Peanuts, Dust'
        )
        
        police_case_info = EmployeePoliceCaseInformation.objects.create(
            employee_id=self.employee,
            police_case_history=False,
            police_case_description=''
        )
        
        bank_info = EmployeeBankInformation.objects.create(
            employee_id=self.employee,
            bank_name='Test Bank',
            branch_name='Main Branch',
            bank_address='123 Bank Street, City',
            account_holder_name='John Doe',
            account_number='1234567890',
            account_type='Salary'
        )
        
        # Now test the detail endpoint
        url = f'/api/employee/employees/{self.employee.employee_id}/fetch-employee-detail/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Verify all information is now included
        self.assertIsNotNone(response.data['work_experience'])
        self.assertEqual(response.data['work_experience']['employee_previous_organization_name'], 'Previous Company')
        
        self.assertIsNotNone(response.data['medical_history'])
        self.assertTrue(response.data['medical_history']['diabetes_history'])
        
        self.assertIsNotNone(response.data['police_case_information'])
        self.assertFalse(response.data['police_case_information']['police_case_history'])
        
        self.assertIsNotNone(response.data['bank_information'])
        self.assertEqual(response.data['bank_information']['bank_name'], 'Test Bank')
        
        # Verify audit log
        self.verify_audit_log('READ', 'EmployeeDetailView', self.employee.employee_id)