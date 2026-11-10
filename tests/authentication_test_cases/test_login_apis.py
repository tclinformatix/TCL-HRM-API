import uuid
import json
from datetime import timedelta
from unittest.mock import patch, MagicMock
from django.test import TestCase, RequestFactory
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from authentication.models import HRMUser, VerificationCode, AuthenticationLog
from authentication.views import LoginView
from authentication.serializers import LoginSerializer, UserSerializer
from employee.models import EmployeeBasicInformation, EmployeeContactInformation
from business_company.models import Company, CompanyLocation, CompanyDepartment, Designation

class LoginViewTest(TestCase):
    """Test cases for the LoginView class"""
    
    def setUp(self):
        """Set up test data"""
        self.client = APIClient()
        self.factory = RequestFactory()
        self.login_url = reverse('authentication:login')
        
        # Create a test company
        self.company = Company.objects.create(
            name="Test Company",
            short_name="TSTCO",
        )
        
        # Create a company location
        self.location = CompanyLocation.objects.create(
            company=self.company,
            name="Main Office",
            location_type="HQ",
            location_id_prefix=1,
            address_line1="123 Test Street",
            city="Test City",
            country="BD"
        )
        
        # Create a department
        self.department = CompanyDepartment.objects.create(
            company=self.company,
            name="IT Department",
            location=self.location
        )
        
        # Create a designation
        self.designation = Designation.objects.create(
            company=self.company,
            title="Software Engineer"
        )
        
        # Create test employee
        self.employee = EmployeeBasicInformation.objects.create(
            employee_id="TSTCO001",
            employee_first_name="John",
            employee_last_name="Doe",
            employee_company=self.company,
            employee_working_location=self.location,
            employee_department=self.department,
            employee_designation=self.designation,
            employee_joining_date=timezone.now().date()
        )
        
        # Create employee contact information
        self.contact_info = EmployeeContactInformation.objects.create(
            employee_id=self.employee,
            employee_personal_contact_no="1234567890",
            employee_personal_email="john.doe@example.com",
            employee_office_email="john.doe@testcompany.com",
            employee_present_address="123 Present St",
            employee_permanent_address="456 Permanent St"
        )
        
        # Create test user
        self.user = HRMUser.objects.create_user(
            username="TSTCO001",
            email="john.doe@example.com",
            password="password123",
            employee_profile=self.employee
        )
        
        # Create a verified user. Sign-in also needs an employee record that still has
        # access (see employee_is_active), so it gets one.
        self.verified_employee = EmployeeBasicInformation.objects.create(
            employee_id="TSTCO002",
            employee_first_name="Jane",
            employee_last_name="Doe",
            employee_company=self.company,
            employee_working_location=self.location,
            employee_department=self.department,
            employee_designation=self.designation,
            employee_joining_date=timezone.now().date()
        )
        self.verified_user = HRMUser.objects.create_user(
            username="TSTCO002",
            email="jane.doe@example.com",
            password="password123",
            is_verified=True
        )
        
        # Create an unverified user but with superuser status
        self.unverified_superuser = HRMUser.objects.create_user(
            username="TSTCO003",
            email="abraham.lincon@gmail.com",
            password="password123",
            is_verified=False,
            is_superuser=True
        )
        
    def test_login_with_username_success(self):
        """Test successful login with username (employee_id)"""
        data = {
            'identifier': 'TSTCO002',
            'password': 'password123'
        }
        
        response = self.client.post(self.login_url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('access', response.data)
        self.assertIn('refresh', response.data)
        self.assertIn('user', response.data)
        
        # Check that authentication log was created
        self.assertTrue(AuthenticationLog.objects.filter(
            user=self.verified_user,
            action='LOGIN'
        ).exists())
        
        # Check that last_login was updated
        self.verified_user.refresh_from_db()
        self.assertIsNotNone(self.verified_user.last_login)
        
    def test_login_with_email_success(self):
        """Test successful login with email address"""
        data = {
            'identifier': 'jane.doe@example.com',
            'password': 'password123'
        }
        
        response = self.client.post(self.login_url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('access', response.data)
        self.assertIn('refresh', response.data)
        self.assertIn('user', response.data)
        
    def test_login_with_unverified_user(self):
        """Test login attempt with unverified user"""
        
        with patch.object(LoginView, '_send_verification_code', autospec=True) as mock_send:
            # This ensures the original method is called, creating the verification code
            mock_send.side_effect = lambda *args, **kwargs: (True, "Verification code sent")
            
            data = {
                'identifier': 'TSTCO001',
                'password': 'password123'
            }
            
            # Create a verification code manually before the test
            verification_code = VerificationCode.objects.create(
                user=self.user,
                code="123456",
                expires_at=timezone.now() + timedelta(hours=1)
            )
            
            response = self.client.post(self.login_url, data, format='json')
            
            self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
            self.assertEqual(response.data['error'], 'Email not verified')
            self.assertIn('user_id', response.data)
            
            self.assertTrue(VerificationCode.objects.filter(user=self.user).exists())
    
    def test_login_with_unverified_superuser(self):
        
        data = {
            'identifier': 'abraham.lincon@gmail.com',
            'password': 'password123'
        }
        
        response = self.client.post(self.login_url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('access', response.data)
        self.assertIn('refresh', response.data)
        self.assertIn('user', response.data)
    
            
    def test_login_with_invalid_credentials(self):
        """Test login attempt with invalid password"""
        data = {
            'identifier': 'TSTCO002',
            'password': 'wrongpassword'
        }
        
        response = self.client.post(self.login_url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(response.data['error'], 'Invalid credentials')
        
        # Check that failed login was logged
        self.assertTrue(AuthenticationLog.objects.filter(
            user=None,
            action='LOGIN_FAILED'
        ).exists())
        
    def test_login_with_nonexistent_email(self):
        """Test login attempt with email that doesn't exist"""
        data = {
            'identifier': 'nonexistent@example.com',
            'password': 'password123'
        }
        
        response = self.client.post(self.login_url, data, format='json')
        
        # Same answer as a wrong password, so the response does not reveal which
        # accounts exist.
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(response.data['error'], 'Invalid credentials')
        
    def test_login_with_nonexistent_username(self):
        """Test login attempt with username/employee_id that doesn't exist"""
        data = {
            'identifier': 'NONEXISTENT',
            'password': 'password123'
        }
        
        response = self.client.post(self.login_url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(response.data['error'], 'Invalid credentials')
        
    def test_login_with_invalid_data(self):
        """Test login attempt with invalid data format"""
        data = {
            'identifier': '',  # Empty identifier
            'password': 'password123'
        }
        
        response = self.client.post(self.login_url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('identifier', response.data)
        
    def test_verification_code_generation(self):
        """Test verification code generation logic"""
        # Instead of mocking timezone.now(), use a fixed time value
        # The problem was that the mocked now() method was returning a MagicMock object
        # which caused issues with Django's ORM
        fixed_time = timezone.now()
        
        with patch('authentication.session_security.secrets.randbelow', return_value=123456):
            
            # Create an instance of LoginView explicitly
            view = LoginView()
            
            # Mock the timezone.now function to return our fixed time when called inside _send_verification_code
            with patch('django.utils.timezone.now', return_value=fixed_time):
                # Mock the email service
                with patch('utils.services.email.automated_email_service.AutomatedEmailService.send_email') as mock_email:
                    mock_email.return_value = (True, "Email sent", 1)
                    
                    # Call the method we're testing
                    status, message = view._send_verification_code(self.user)
                    
            # Check verification code was created with correct values
            code = VerificationCode.objects.get(user=self.user)
            self.assertEqual(code.code, '123456')
            self.assertEqual(code.expires_at, fixed_time + timedelta(hours=1))
            self.assertFalse(code.is_used)
            
            # Check email was sent to both personal and work email
            context_data = {
                'verification_code': '123456',
                'user_id': self.user.id,
                'expires_at': (fixed_time + timedelta(hours=1)).strftime('%Y-%m-%d %H:%M:%S'),
                'employee_name': 'John Doe',
                'company_name': 'Test Company',
            }
            
            mock_email.assert_called_once_with(
                to_emails=['john.doe@example.com', 'john.doe@testcompany.com'],
                subject="Email Re-verification for your account",
                text_content="Please verify your email using the code given below:",
                purpose='auth',
                template_name="signup_verification_code",
                context_data=context_data,
                attachments=None
            )
                
    def test_authentication_logging(self):
        """Test authentication logging functionality"""
        view = LoginView()
        
        # Create a mock request with client IP and user agent
        request = self.factory.post(self.login_url)
        request.META['REMOTE_ADDR'] = '127.0.0.1'
        request.META['HTTP_USER_AGENT'] = 'Test User Agent'
        view.request = request
        
        # Mock the _get_client_ip method
        with patch('system_manager.utils.private_user_data.PrivateUserData._get_client_ip') as mock_get_ip:
            mock_get_ip.return_value = '127.0.0.1'
            
            # Test logging successful login
            view._log_authentication(self.user, 'LOGIN')
            
            log_entry = AuthenticationLog.objects.get(user=self.user, action='LOGIN')
            self.assertEqual(log_entry.ip_address, '127.0.0.1')
            self.assertEqual(log_entry.user_agent, 'Test User Agent')
            self.assertIsNone(log_entry.details)
            
            # Test logging failed login
            details = {'identifier': 'wrong_username'}
            view._log_authentication(None, 'LOGIN_FAILED', details)
            
            log_entry = AuthenticationLog.objects.get(action='LOGIN_FAILED')
            self.assertIsNone(log_entry.user)
            self.assertEqual(log_entry.ip_address, '127.0.0.1')
            self.assertEqual(log_entry.user_agent, 'Test User Agent')
            self.assertEqual(log_entry.details, details)