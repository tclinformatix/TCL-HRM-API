
from django.test import TestCase
from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase
from rest_framework import status
from audit.models import CRUDLog
from business_company.models import (
    Industry, Company, CompanyLocation,
    CompanyDepartment, Designation
)

User = get_user_model()

class BaseAPITestCase(APITestCase):
    """Base test case with common setup"""
    
    def setUp(self):
        # Create test user and authenticate
        self.user = User.objects.create_user(
            username='testuser',
            password='testpass123',
            email='test@example.com'
        )
        self.client.force_authenticate(user=self.user)
        
        # Create base test data
        self.industry = Industry.objects.create(
            name='Technology',
            industry_type='IT',
            description='Tech industry'
        )
        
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
        
        # Clear any existing audit logs from setup
        CRUDLog.objects.all().delete()

class IndustryViewSetTestCase(BaseAPITestCase):
    """Test cases for IndustryViewSet"""
    
    def test_fetch_all_industries(self):
        """Test fetching all industries"""
        url = '/api/business_company/industry/fetch-all/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['name'], 'Technology')
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'READ')
        self.assertEqual(log.model_name, 'Industry')
        self.assertEqual(log.user, self.user)
    
    def test_fetch_single_industry(self):
        """Test fetching a single industry"""
        url = f'/api/business_company/industry/{self.industry.id}/fetch-industry/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['name'], 'Technology')
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'READ')
        self.assertEqual(log.record_id, str(self.industry.id))
    
    def test_fetch_non_existent_industry(self):
        """Test fetching non-existent industry"""
        url = '/api/business_company/industry/999/fetch-industry/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(response.data['error'], 'Industry not found')
    
    def test_create_industry(self):
        """Test creating a new industry"""
        url = '/api/business_company/industry/create/'
        data = {
            'name': 'Finance',
            'industry_type': 'Finance',
            'description': 'Financial services'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['name'], 'Finance')
        
        # Verify in database
        self.assertTrue(Industry.objects.filter(name='Finance').exists())
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'CREATE')
        self.assertEqual(log.model_name, 'Industry')
        self.assertEqual(log.changes['name'], 'Finance')
    
    def test_create_duplicate_industry(self):
        """Test creating duplicate industry"""
        url = '/api/business_company/industry/create/'
        data = {
            'name': 'Technology',  # Already exists
            'industry_type': 'IT',
            'description': 'Duplicate test'
        }
        
        response = self.client.post(url, data, format='json')
        print(response.data)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_create_industry_invalid_data(self):
        """Test creating industry with invalid data"""
        url = '/api/business_company/industry/create/'
        data = {
            'industry_type': 'IT',  # Missing required 'name' field
            'description': 'Invalid test'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('name', response.data)
    
    def test_update_industry(self):
        """Test updating an industry"""
        url = f'/api/business_company/industry/{self.industry.id}/update/'
        data = {
            'name': 'Information Technology',
            'industry_type': 'IT',
            'description': 'Updated description'
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['name'], 'Information Technology')
        
        # Verify in database
        self.industry.refresh_from_db()
        self.assertEqual(self.industry.name, 'Information Technology')
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'UPDATE')
        self.assertEqual(log.changes['name']['old'], 'Technology')
        self.assertEqual(log.changes['name']['new'], 'Information Technology')
    
    def test_update_non_existent_industry(self):
        """Test updating non-existent industry"""
        url = '/api/business_company/industry/999/update/'
        data = {
            'name': 'Updated',
            'industry_type': 'IT'
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
    
    def test_delete_industry(self):
        """Test deleting an industry"""
        industry_id = self.industry.id
        url = f'/api/business_company/industry/{industry_id}/delete/'
        
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        
        # Verify deletion
        self.assertFalse(Industry.objects.filter(id=industry_id).exists())
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'DELETE')
        self.assertEqual(log.record_id, str(industry_id))
        self.assertEqual(log.changes['name'], 'Technology')
    
    def test_delete_non_existent_industry(self):
        """Test deleting non-existent industry"""
        url = '/api/business_company/industry/999/delete/'
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
    
    def test_unauthenticated_access(self):
        """Test unauthenticated access to endpoints"""
        self.client.logout()
        
        url = '/api/business_company/industry/fetch-all/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

class CompanyViewSetTestCase(BaseAPITestCase):
    """Test cases for CompanyViewSet"""
    
    def test_fetch_all_companies(self):
        """Test fetching all companies"""
        url = '/api/business_company/company/fetch-all/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['name'], 'Test Company')
    
    def test_fetch_single_company(self):
        """Test fetching a single company"""
        url = f'/api/business_company/company/{self.company.id}/fetch-company/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['name'], 'Test Company')
    
    def test_create_company(self):
        """Test creating a new company"""
        url = '/api/business_company/company/create/'
        data = {
            'name': 'New Company',
            'short_name': 'NC',
            'company_type': 'INC',
            'email': 'new@company.com',
            'status': 'ACTIVE'
        }
        
        # Print debug information
        print(f"Sending POST request to: {url}")
        print(f"Request data: {data}")
        
        response = self.client.post(url, data, format='json')
        
        # Print response for debugging
        print(f"Response status: {response.status_code}")
        print(f"Response content: {response.content.decode() if response.content else 'No content'}")
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED, 
                         f"Expected 201 Created but got {response.status_code}: {response.content.decode()}")
        
        # Check response data - handle different response formats
        if isinstance(response.data, dict):
            if 'data' in response.data:
                self.assertEqual(response.data['data']['name'], 'New Company')
            else:
                self.assertEqual(response.data['name'], 'New Company')
        
        # Verify in database
        self.assertTrue(Company.objects.filter(name='New Company').exists(),
                       "Company was not created in the database")
        
        # Check audit log with retry for potential async operations
        from time import sleep
        for _ in range(3):  # Try up to 3 times with a small delay
            log = CRUDLog.objects.filter(action='CREATE', model_name='Company').last()
            if log:
                break
            sleep(0.1)  # Short delay
            
        self.assertIsNotNone(log, "No CREATE audit log was created")
        self.assertEqual(log.action, 'CREATE')
        self.assertEqual(log.model_name, 'Company')
        
        # Get the created company for verification
        company = Company.objects.get(name='New Company')
        self.assertEqual(company.short_name, 'NC')
        self.assertEqual(company.company_type, 'INC')
        self.assertEqual(company.email, 'new@company.com')
    
    def test_update_company(self):
        """Test updating a company"""
        url = f'/api/business_company/company/{self.company.id}/update/'
        data = {
            'name': 'Updated Company',
            'short_name': 'UC',
            'company_type': 'LLC',
            'email': 'updated@company.com',
            'status': 'ACTIVE'
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['name'], 'Updated Company')
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'UPDATE')
        self.assertEqual(log.changes['name']['old'], 'Test Company')
        self.assertEqual(log.changes['name']['new'], 'Updated Company')
    
    def test_delete_company(self):
        """Test deleting a company"""
        company_id = self.company.id
        url = f'/api/business_company/company/{company_id}/delete/'
        
        print(f"Deleting company ID: {company_id} at URL: {url}")
    
        # Check that the company exists before deletion
        self.assertTrue(Company.objects.filter(id=company_id).exists(), 
                    "Test company should exist before deletion")
        
        # Perform deletion
        try:
            response = self.client.delete(url)
            
            # Print detailed response info
            print(f"Response status: {response.status_code}")
            print(f"Response content: {response.content.decode() if response.content else 'No content'}")
            
            # Check response status
            self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
            
            # Verify deletion
            self.assertFalse(Company.objects.filter(id=company_id).exists(),
                            "Company should be deleted after successful deletion request")
            
            # Check audit log - allow for slight delay in log creation
            from time import sleep
            sleep(0.1)  # Wait a bit for the log to be created
            
            logs = CRUDLog.objects.filter(action='DELETE', model_name='Company')
            print(f"Found {logs.count()} DELETE logs")
            
            for log in logs:
                print(f"Log record_id: {log.record_id}, expected: {str(company_id)}")
                print(f"Log changes: {log.changes}")
            
            log = logs.filter(record_id=str(company_id)).first()
            self.assertIsNotNone(log, f"No DELETE audit log entry was created for company {company_id}")
            
            # Verify log has expected data
            self.assertEqual(log.model_name, 'Company')
            self.assertEqual(log.user, self.user)
            self.assertIsNotNone(log.changes)
            
        except Exception as e:
            # Print detailed error info
            print(f"Error in test_delete_company: {str(e)}")
            # Print all CRUDLog entries to debug
            for log in CRUDLog.objects.all():
                print(f"Log: {log.action} {log.model_name} {log.record_id}")
            raise
class CompanyLocationViewSetTestCase(BaseAPITestCase):
    """Test cases for CompanyLocationViewSet"""
    
    def test_fetch_all_locations(self):
        """Test fetching all locations"""
        url = '/api/business_company/company-location/fetch-all/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['name'], 'Main Office')
    
    def test_create_location(self):
        """Test creating a new location"""
        url = '/api/business_company/company-location/create/'
        data = {
            'company': self.company.id,
            'name': 'Branch Office',
            'location_type': 'BRANCH',
            'location_id_prefix': 200,
            'address_line1': '456 Branch St',
            'city': 'Branch City',
            'country': 'US',
            'is_active': True
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['name'], 'Branch Office')
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'CREATE')
        self.assertEqual(log.model_name, 'CompanyLocation')
    
    def test_update_location(self):
        """Test updating a location"""
        url = f'/api/business_company/company-location/{self.location.id}/update/'
        data = {
            'company': self.company.id,
            'name': 'Updated Office',
            'location_type': 'HQ',
            'location_id_prefix': 100,
            'address_line1': '789 Updated St',
            'city': 'Updated City',
            'country': 'US',
            'is_active': True
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['name'], 'Updated Office')
    
    def test_location_with_invalid_company(self):
        """Test creating location with invalid company"""
        url = '/api/business_company/company-location/create/'
        data = {
            'company': 999,  # Non-existent company
            'name': 'Invalid Office',
            'location_type': 'BRANCH',
            'location_id_prefix': 300,
            'address_line1': '123 Invalid St',
            'city': 'Invalid City',
            'country': 'US'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

class CompanyDepartmentViewSetTestCase(BaseAPITestCase):
    """Test cases for CompanyDepartmentViewSet"""
    
    def test_fetch_all_departments(self):
        """Test fetching all departments"""
        url = '/api/business_company/company-department/fetch-all/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['name'], 'Engineering')
    
    def test_create_department(self):
        """Test creating a new department"""
        url = '/api/business_company/company-department/create/'
        data = {
            'company': self.company.id,
            'location': self.location.id,
            'name': 'Marketing',
            'description': 'Marketing department'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['name'], 'Marketing')
    
    def test_create_sub_department(self):
        """Test creating a sub-department"""
        url = '/api/business_company/company-department/create/'
        data = {
            'company': self.company.id,
            'location': self.location.id,
            'name': 'Frontend Team',
            'parent_department': self.department.id,
            'description': 'Frontend development team'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['parent_department'], self.department.id)
    
    def test_update_department(self):
        """Test updating a department"""
        url = f'/api/business_company/company-department/{self.department.id}/update/'
        data = {
            'company': self.company.id,
            'location': self.location.id,
            'name': 'Updated Engineering',
            'description': 'Updated description'
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['name'], 'Updated Engineering')

class DesignationViewSetTestCase(BaseAPITestCase):
    """Test cases for DesignationViewSet"""
    
    def setUp(self):
        super().setUp()
        self.designation = Designation.objects.create(
            company=self.company,
            department=self.department,
            title='Software Engineer',
            designation_weight=100,
            is_management=False,
            is_executive=False
        )
    
    def test_fetch_all_designations(self):
        """Test fetching all designations"""
        url = '/api/business_company/company-designation/fetch-all/'
        response = self.client.get(url)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['title'], 'Software Engineer')
    
    def test_create_designation(self):
        """Test creating a new designation"""
        url = '/api/business_company/company-designation/create/'
        data = {
            'company': self.company.id,
            'department': self.department.id,
            'title': 'Senior Engineer',
            'designation_weight': 150,
            'is_management': False,
            'is_executive': False
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['title'], 'Senior Engineer')
    
    def test_create_management_designation(self):
        """Test creating a management designation"""
        url = '/api/business_company/company-designation/create/'
        data = {
            'company': self.company.id,
            'department': self.department.id,
            'title': 'Engineering Manager',
            'designation_weight': 200,
            'is_management': True,
            'is_executive': False
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(response.data['is_management'])
    
    def test_update_designation(self):
        """Test updating a designation"""
        url = f'/api/business_company/company-designation/{self.designation.id}/update/'
        data = {
            'company': self.company.id,
            'department': self.department.id,
            'title': 'Senior Software Engineer',
            'designation_weight': 150,
            'is_management': False,
            'is_executive': False
        }
        
        response = self.client.put(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['title'], 'Senior Software Engineer')
        self.assertEqual(response.data['designation_weight'], 150)
    
    def test_delete_designation(self):
        """Test deleting a designation"""
        designation_id = self.designation.id
        url = f'/api/business_company/company-designation/{designation_id}/delete/'
        
        response = self.client.delete(url)
        
        self.assertEqual(response.status_code, status.HTTP_204_NO_CONTENT)
        
        # Verify deletion
        self.assertFalse(Designation.objects.filter(id=designation_id).exists())
        
        # Check audit log
        log = CRUDLog.objects.last()
        self.assertEqual(log.action, 'DELETE')
        self.assertEqual(log.record_id, str(designation_id))

class AuditLogTestCase(BaseAPITestCase):
    """Test cases for audit logging functionality"""
    
    def test_audit_log_creation(self):
        """Test that audit logs are created for all actions"""
        # Create
        url = '/api/business_company/industry/create/'
        self.client.post(url, {'name': 'Healthcare', 'industry_type': 'Healthcare'})
        
        create_log = CRUDLog.objects.filter(action='CREATE').last()
        self.assertIsNotNone(create_log)
        self.assertEqual(create_log.model_name, 'Industry')
        self.assertEqual(create_log.user, self.user)
        
        # Read
        industry = Industry.objects.get(name='Healthcare')
        url = f'/api/business_company/industry/{industry.id}/fetch-industry/'
        self.client.get(url)
        
        read_log = CRUDLog.objects.filter(action='READ').last()
        self.assertIsNotNone(read_log)
        self.assertEqual(read_log.record_id, str(industry.id))
        
        # Update
        url = f'/api/business_company/industry/{industry.id}/update/'
        self.client.put(url, {'name': 'Medical', 'industry_type': 'Healthcare'})
        
        update_log = CRUDLog.objects.filter(action='UPDATE').last()
        self.assertIsNotNone(update_log)
        self.assertIn('name', update_log.changes)
        
        # Delete
        url = f'/api/business_company/industry/{industry.id}/delete/'
        self.client.delete(url)
        
        delete_log = CRUDLog.objects.filter(action='DELETE').last()
        self.assertIsNotNone(delete_log)
        self.assertEqual(delete_log.changes['name'], 'Medical')
    
    def test_audit_log_ip_address(self):
        """Test that IP address is captured in audit logs"""
        url = '/api/business_company/industry/fetch-all/'
        self.client.get(url)
        
        log = CRUDLog.objects.last()
        self.assertIsNotNone(log.ip_address)
    
    def test_audit_log_user_agent(self):
        """Test that user agent is captured in audit logs"""
        url = '/api/business_company/industry/fetch-all/'
        self.client.get(url, HTTP_USER_AGENT='TestUserAgent/1.0')
        
        log = CRUDLog.objects.last()
        self.assertEqual(log.user_agent, 'TestUserAgent/1.0')

class ErrorHandlingTestCase(BaseAPITestCase):
    """Test cases for error handling"""
    
    def test_invalid_json_format(self):
        """Test handling of invalid JSON in request"""
        url = '/api/business_company/industry/create/'
        response = self.client.post(
            url,
            'invalid json',
            content_type='application/json'
        )
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_missing_required_fields(self):
        """Test handling of missing required fields"""
        url = '/api/business_company/company/create/'
        data = {
            'email': 'test@example.com'  # Missing required 'name' field
        }
        
        response = self.client.post(url, data, format='json')
        print(response.data)
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('error', response.data)
    
    def test_invalid_foreign_key(self):
        """Test handling of invalid foreign key references"""
        url = '/api/business_company/company-department/create/'
        data = {
            'company': 999,  # Non-existent company
            'name': 'Test Department'
        }
        
        response = self.client.post(url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_method_not_allowed(self):
        """Test handling of unsupported HTTP methods"""
        url = '/api/business_company/industry/fetch-all/'
        response = self.client.post(url)  # POST not allowed on this endpoint
        
        self.assertEqual(response.status_code, status.HTTP_405_METHOD_NOT_ALLOWED)