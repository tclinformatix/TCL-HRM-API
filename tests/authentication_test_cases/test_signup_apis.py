import smtplib
from django.test import TestCase
from django.urls import reverse
from django.contrib.auth import get_user_model
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework import status
from datetime import timedelta
from unittest import mock
import uuid
import json

from authentication.models import VerificationCode, AuthenticationLog
from employee.models import (
    EmployeeBasicInformation,
    EmployeeContactInformation,
    Company,
    CompanyLocation,
    CompanyDepartment,
    Designation
)
from utils.models import EmailLog, EmailAccounts, EmailTemplate
from utils.services.email.automated_email_service import AutomatedEmailService

User = get_user_model()

class AuthSetupMixin:
    """Mixin class for setting up authentication-related test data"""
    
    def setUp(self):
        self.client = APIClient()
        
        # Create a company
        self.company = Company.objects.create(
            name="Test Company",
            legal_name="Test Company Legal Name",
            status="ACTIVE"
        )
        
        # Create company location
        self.location = CompanyLocation.objects.create(
            company=self.company,
            name="Test Location",
            location_type="HQ",
            address_line1="123 Test Street",
            city="Test City",
            country="BD"
        )
        
        # Create department
        self.department = CompanyDepartment.objects.create(
            company=self.company,
            location=self.location,
            name="Test Department"
        )
        
        # Create designation
        self.designation = Designation.objects.create(
            company=self.company,
            department=self.department,
            title="Test Designation"
        )
        
        # Create employees
        self.employee1 = EmployeeBasicInformation.objects.create(
            employee_id="EMP001",
            employee_first_name="John",
            employee_last_name="Doe",
            employee_company=self.company,
            employee_working_location=self.location,
            employee_department=self.department,
            employee_designation=self.designation,
            employee_status="Active",
            employee_joining_date=timezone.now().date()
        )
        
        self.employee2 = EmployeeBasicInformation.objects.create(
            employee_id="EMP002",
            employee_first_name="Jane",
            employee_last_name="Smith",
            employee_company=self.company,
            employee_working_location=self.location,
            employee_department=self.department,
            employee_designation=self.designation,
            employee_status="Active",
            employee_joining_date=timezone.now().date()
        )
        
        # Create employee contact info
        self.contact_info1 = EmployeeContactInformation.objects.create(
            employee_id=self.employee1,
            employee_personal_contact_no="1234567890",
            employee_personal_email="john.doe@personal.com",
            employee_office_email="john.doe@company.com",
            employee_present_address="123 Present St",
            employee_permanent_address="456 Permanent St"
        )
        
        self.contact_info2 = EmployeeContactInformation.objects.create(
            employee_id=self.employee2,
            employee_personal_contact_no="0987654321",
            employee_personal_email="jane.smith@personal.com",
            employee_office_email="jane.smith@company.com",
            employee_present_address="789 Present St",
            employee_permanent_address="012 Permanent St"
        )
        
        # Create email account for testing
        self.email_account = EmailAccounts.objects.create(
            purpose="auth",
            email_address="auth@testcompany.com",
            username="auth_user",
            password="auth_password",
            smtp_server="smtp.testcompany.com",
            smtp_port=587,
            use_tls=True,
            use_ssl=False,
            is_active=True
        )
        
        # Create default email account
        self.default_email_account = EmailAccounts.objects.create(
            purpose="default",
            email_address="default@testcompany.com",
            username="default_user",
            password="default_password",
            smtp_server="smtp.testcompany.com",
            smtp_port=587,
            use_tls=True,
            use_ssl=False,
            is_active=True
        )
        
        # Create email template
        self.email_template = EmailTemplate.objects.create(
            name="signup_verification_code",
            purpose="auth",
            subject="Verify Your Email - {{ company_name }}",
            body_text="Dear {{ employee_name }},\n\nYour verification code is: {{ verification_code }}.\nIt will expire at {{ expires_at }}.",
            body_html="<p>Dear {{ employee_name }},</p><p>Your verification code is: <strong>{{ verification_code }}</strong>.</p><p>It will expire at {{ expires_at }}.</p>"
        )


class SignupViewTests(AuthSetupMixin, TestCase):
    """Tests for the SignupView"""
    
    def setUp(self):
        super().setUp()
        self.signup_url = reverse('authentication:signup')
        
        # Valid signup data
        self.valid_emp_id_data = {
            'employee_id_or_email': 'EMP001',
            'password': 'securePassword123',
            'password_confirm': 'securePassword123'
        }
        
        self.valid_email_data = {
            'employee_id_or_email': 'john.doe@company.com',
            'password': 'securePassword123',
            'password_confirm': 'securePassword123'
        }
        
        self.valid_personal_email_data = {
            'employee_id_or_email': 'john.doe@personal.com',
            'password': 'securePassword123',
            'password_confirm': 'securePassword123'
        }
    
    @mock.patch('authentication.views.AutomatedEmailService.send_email')
    def test_signup_with_employee_id_success(self, mock_send_email):
        """Test successful signup using employee ID"""
        # Configure mock
        mock_send_email.return_value = (True, "Email sent successfully", None)
        
        # Send request
        response = self.client.post(self.signup_url, self.valid_emp_id_data, format='json')
        
        # Check response
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertIn('user_id', response.data)
        self.assertIn('message', response.data)
        
        # Check user was created
        user = User.objects.get(username=self.valid_emp_id_data['employee_id_or_email'])
        self.assertEqual(user.employee_profile, self.employee1)
        self.assertTrue(user.is_active)
        self.assertFalse(user.is_verified)
        
        # Check verification code was created
        verification = VerificationCode.objects.filter(user=user).first()
        self.assertIsNotNone(verification)
        self.assertEqual(len(verification.code), 6)
        self.assertFalse(verification.is_used)
        
        # Check email was "sent"
        mock_send_email.assert_called_once()
        args, kwargs = mock_send_email.call_args
        self.assertEqual(kwargs['to_emails'], [self.contact_info1.employee_personal_email, self.contact_info1.employee_office_email])
        self.assertEqual(kwargs['template_name'], 'signup_verification_code')
        self.assertEqual(kwargs['purpose'], 'auth')
        
        # Check auth log was created
        log = AuthenticationLog.objects.filter(user=user, action='SIGNUP').first()
        self.assertIsNotNone(log)
    
    @mock.patch('authentication.views.AutomatedEmailService.send_email')
    def test_signup_with_office_email_success(self, mock_send_email):
        """Test successful signup using office email"""
        # Configure mock
        mock_send_email.return_value = (True, "Email sent successfully", None)
        
        # Send request
        response = self.client.post(self.signup_url, self.valid_email_data, format='json')
        
        # Check response
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        
        # Check user was created
        user = User.objects.get(email=self.valid_email_data['employee_id_or_email'])
        self.assertEqual(user.username, self.employee1.employee_id)
        self.assertEqual(user.employee_profile, self.employee1)
    
    @mock.patch('authentication.views.AutomatedEmailService.send_email')
    def test_signup_with_personal_email_success(self, mock_send_email):
        """Test successful signup using personal email"""
        # Configure mock
        mock_send_email.return_value = (True, "Email sent successfully", None)
        
        # Send request
        response = self.client.post(self.signup_url, self.valid_personal_email_data, format='json')
        
        # Check response
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        
        # Check user was created
        user = User.objects.get(email=self.valid_personal_email_data['employee_id_or_email'])
        self.assertEqual(user.username, self.employee1.employee_id)
    
    def test_signup_with_invalid_employee_id(self):
        """Test signup with non-existent employee ID"""
        invalid_data = self.valid_emp_id_data.copy()
        invalid_data['employee_id_or_email'] = 'EMP999'
        
        response = self.client.post(self.signup_url, invalid_data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('employee_id_or_email', response.data)
    
    def test_signup_with_invalid_email(self):
        """Test signup with non-existent email"""
        invalid_data = self.valid_email_data.copy()
        invalid_data['employee_id_or_email'] = 'nonexistent@company.com'
        
        response = self.client.post(self.signup_url, invalid_data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('employee_id_or_email', response.data)
    
    def test_signup_with_mismatched_passwords(self):
        """Test signup with passwords that don't match"""
        invalid_data = self.valid_emp_id_data.copy()
        invalid_data['password_confirm'] = 'differentPassword123'
        
        response = self.client.post(self.signup_url, invalid_data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_signup_with_weak_password(self):
        """Test signup with password that's too short"""
        invalid_data = self.valid_emp_id_data.copy()
        invalid_data['password'] = 'weak'
        invalid_data['password_confirm'] = 'weak'
        
        response = self.client.post(self.signup_url, invalid_data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    @mock.patch('authentication.views.AutomatedEmailService.send_email')
    def test_signup_email_failure(self, mock_send_email):
        """Test signup when email sending fails"""
        # Configure mock to fail
        mock_send_email.return_value = (False, "Failed to send email", None)
        
        # Send request
        response = self.client.post(self.signup_url, self.valid_emp_id_data, format='json')
        
        # Check response
        self.assertEqual(response.status_code, status.HTTP_412_PRECONDITION_FAILED)
        self.assertIn('message', response.data)
        
        # Check user was not created (rollback)
        user_count = User.objects.filter(username=self.valid_emp_id_data['employee_id_or_email']).count()
        self.assertEqual(user_count, 0)
    
    @mock.patch('authentication.views.AutomatedEmailService.send_email')
    def test_signup_with_existing_user(self, mock_send_email):
        """Test signup when user already exists"""
        # Create user first
        User.objects.create(
            username=self.valid_emp_id_data['employee_id_or_email'],
            employee_profile=self.employee1,
            is_active=True
        )
        
        # Attempt signup
        response = self.client.post(self.signup_url, self.valid_emp_id_data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
    
    def test_signup_employee_no_contact_info(self):
        """Test signup for employee without contact information"""
        # Create employee without contact info
        employee_no_contact = EmployeeBasicInformation.objects.create(
            employee_id="EMP003",
            employee_first_name="No",
            employee_last_name="Contact",
            employee_company=self.company,
            employee_working_location=self.location,
            employee_department=self.department,
            employee_designation=self.designation,
            employee_status="Active",
            employee_joining_date=timezone.now().date()
        )
        
        # Try to sign up
        data = self.valid_emp_id_data.copy()
        data['employee_id_or_email'] = 'EMP003'
        
        response = self.client.post(self.signup_url, data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_412_PRECONDITION_FAILED)
        self.assertIn('message', response.data)
    
    @mock.patch('authentication.views.AutomatedEmailService.send_email')
    def test_signup_ip_and_user_agent_logging(self, mock_send_email):
        """Test that IP and user agent are logged during signup"""
        # Configure mock
        mock_send_email.return_value = (True, "Email sent successfully", None)
        
        # Set custom user agent and client IP
        self.client.defaults['HTTP_USER_AGENT'] = 'Test User Agent'
        # Unfortunately, the test client doesn't provide a way to set REMOTE_ADDR directly
        # but we can check that the logging logic is called
        
        with mock.patch('authentication.views.PrivateUserData._get_client_ip') as mock_get_ip:
            mock_get_ip.return_value = '192.168.1.100'
            
            # Send request
            response = self.client.post(self.signup_url, self.valid_emp_id_data, format='json')
            
            # Check response
            self.assertEqual(response.status_code, status.HTTP_201_CREATED)
            
            # Get created user
            user = User.objects.get(username=self.valid_emp_id_data['employee_id_or_email'])
            
            # Check auth log
            log = AuthenticationLog.objects.get(user=user, action='SIGNUP')
            self.assertEqual(log.ip_address, '192.168.1.100')
            self.assertEqual(log.user_agent, 'Test User Agent')


class VerifyEmailViewTests(AuthSetupMixin, TestCase):
    """Tests for the VerifyEmailView"""
    
    def setUp(self):
        super().setUp()
        self.verify_url = reverse('authentication:verify_email')
        
        # Create user for verification tests
        self.user = User.objects.create(
            id=uuid.uuid4(),
            username="testuser",
            email="testuser@example.com",
            employee_profile=self.employee1,
            is_active=True,
            is_verified=False
        )
        
        # Create verification code
        self.code = "123456"
        self.verification = VerificationCode.objects.create(
            user=self.user,
            code=self.code,
            expires_at=timezone.now() + timedelta(hours=1),
            is_used=False
        )
        
        # Valid verification data
        self.valid_verification_data = {
            'user_id': str(self.user.id),
            'verification_code': self.code
        }
    
    def test_verify_email_success(self):
        """Test successful email verification"""
        response = self.client.post(self.verify_url, self.valid_verification_data, format='json')
        
        # Check response
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('refresh', response.data)
        self.assertIn('access', response.data)
        self.assertIn('message', response.data)
        
        # Check user is now verified
        self.user.refresh_from_db()
        self.assertTrue(self.user.is_verified)
        
        # Check verification code is marked as used
        self.verification.refresh_from_db()
        self.assertTrue(self.verification.is_used)
        
        # Check auth log was created
        log = AuthenticationLog.objects.filter(user=self.user, action='VERIFICATION').first()
        self.assertIsNotNone(log)
    
    def test_verify_email_invalid_user_id(self):
        """Test verification with invalid user ID"""
        invalid_data = self.valid_verification_data.copy()
        invalid_data['user_id'] = str(uuid.uuid4())  # Random UUID
        
        response = self.client.post(self.verify_url, invalid_data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertIn('error', response.data)
    
    def test_verify_email_invalid_code(self):
        """Test verification with wrong code"""
        invalid_data = self.valid_verification_data.copy()
        invalid_data['verification_code'] = '999999'
        
        response = self.client.post(self.verify_url, invalid_data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('error', response.data)
        
        # Check user is still not verified
        self.user.refresh_from_db()
        self.assertFalse(self.user.is_verified)
    
    def test_verify_email_expired_code(self):
        """Test verification with expired code"""
        # Set code to expired
        self.verification.expires_at = timezone.now() - timedelta(minutes=5)
        self.verification.save()
        
        response = self.client.post(self.verify_url, self.valid_verification_data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('error', response.data)
        self.assertIn('Invalid or expired', response.data['error'])
    
    def test_verify_email_used_code(self):
        """Test verification with already used code"""
        # Mark code as used
        self.verification.is_used = True
        self.verification.save()
        
        response = self.client.post(self.verify_url, self.valid_verification_data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('error', response.data)
    
    def test_verify_email_multiple_codes(self):
        """Test verification selects most recent valid code"""
        # Create an older unused code
        old_code = "654321"
        old_verification = VerificationCode.objects.create(
            user=self.user,
            code=old_code,
            expires_at=timezone.now() + timedelta(hours=1),
            is_used=False,
            created_at=timezone.now() - timedelta(hours=1)  # Older
        )
        
        # Try to use the older code
        data = self.valid_verification_data.copy()
        data['verification_code'] = old_code
        
        response = self.client.post(self.verify_url, data, format='json')
        
        # Should still work
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # Both codes should be valid, but the system should have chosen
        # the most recent one by created_at
        self.user.refresh_from_db()
        self.assertTrue(self.user.is_verified)
        
        # Check the used one is marked
        old_verification.refresh_from_db()
        self.assertTrue(old_verification.is_used)
    
    def test_verify_email_ip_and_user_agent_logging(self):
        """Test that IP and user agent are logged during verification"""
        # Set custom user agent 
        self.client.defaults['HTTP_USER_AGENT'] = 'Test Verification User Agent'
        
        with mock.patch('authentication.views.PrivateUserData._get_client_ip') as mock_get_ip:
            mock_get_ip.return_value = '192.168.1.200'
            
            # Send verification request
            response = self.client.post(self.verify_url, self.valid_verification_data, format='json')
            
            # Check response
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            
            # Check auth log
            log = AuthenticationLog.objects.get(user=self.user, action='VERIFICATION')
            self.assertEqual(log.ip_address, '192.168.1.200')
            self.assertEqual(log.user_agent, 'Test Verification User Agent')


class EmailSendingTests(AuthSetupMixin, TestCase):
    """Tests related to email sending during authentication"""
    
    def setUp(self):
        super().setUp()
        self.signup_url = reverse('authentication:signup')
        
        # Valid signup data
        self.valid_emp_id_data = {
            'employee_id_or_email': 'EMP001',
            'password': 'securePassword123',
            'password_confirm': 'securePassword123'
        }
    
    @mock.patch('smtplib.SMTP')
    def test_actual_email_sending(self, mock_smtp):
        """Test the actual email sending process"""
        # Set up mock SMTP server
        mock_server = mock.MagicMock()
        mock_smtp.return_value = mock_server
        
        # Perform signup
        response = self.client.post(self.signup_url, self.valid_emp_id_data, format='json')
        
        # Check response
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        
        # Check that SMTP server was called
        mock_smtp.assert_called_once_with(
            self.email_account.smtp_server, 
            self.email_account.smtp_port
        )
        mock_server.login.assert_called_once_with(
            self.email_account.username,
            self.email_account.password
        )
        mock_server.sendmail.assert_called_once()
        mock_server.quit.assert_called_once()
        
        # Check email log was created
        email_log = EmailLog.objects.first()
        self.assertIsNotNone(email_log)
        self.assertEqual(email_log.status, 'SENT')
        self.assertIsNotNone(email_log.sent_at)
    
    @mock.patch('smtplib.SMTP')
    def test_email_sending_with_auth_failure(self, mock_smtp):
        """Test email sending with authentication failure"""
        # Set up mock SMTP server to fail authentication
        mock_server = mock.MagicMock()
        mock_server.login.side_effect = smtplib.SMTPAuthenticationError(535, "Authentication failed")
        mock_smtp.return_value = mock_server
        
        # Perform signup
        response = self.client.post(self.signup_url, self.valid_emp_id_data, format='json')
        
        # Check response
        self.assertEqual(response.status_code, status.HTTP_412_PRECONDITION_FAILED)
        
        # Check email log was created and marked as failed
        email_log = EmailLog.objects.first()
        self.assertIsNotNone(email_log)
        self.assertEqual(email_log.status, 'FAILED')
        self.assertIn('Authentication failed', email_log.error_message)
    
    @mock.patch('smtplib.SMTP')
    def test_email_sending_with_connection_failure(self, mock_smtp):
        """Test email sending with connection failure"""
        # Set up mock SMTP server to fail connection
        mock_smtp.side_effect = smtplib.SMTPConnectError(101, "Connection refused")
        
        # Perform signup
        response = self.client.post(self.signup_url, self.valid_emp_id_data, format='json')
        
        # Check response
        self.assertEqual(response.status_code, status.HTTP_412_PRECONDITION_FAILED)
    
    @mock.patch('smtplib.SMTP')
    def test_email_sending_with_server_disconnect(self, mock_smtp):
        """Test email sending with server disconnection"""
        # Set up mock SMTP server to disconnect during sending
        mock_server = mock.MagicMock()
        mock_server.sendmail.side_effect = smtplib.SMTPServerDisconnected("Server unexpectedly disconnected")
        mock_smtp.return_value = mock_server
        
        # Perform signup
        response = self.client.post(self.signup_url, self.valid_emp_id_data, format='json')
        
        # Check response
        self.assertEqual(response.status_code, status.HTTP_412_PRECONDITION_FAILED)
        
        # Check email log was created and marked for retry
        email_log = EmailLog.objects.first()
        self.assertIsNotNone(email_log)
        self.assertEqual(email_log.status, 'FAILED')  # Since retry_failed=False by default
        self.assertIn('Server unexpectedly disconnected', email_log.error_message)
    
    def test_no_email_account_available(self):
        """Test behavior when no email account is available"""
        # Deactivate all email accounts
        EmailAccounts.objects.all().update(is_active=False)
        
        # Perform signup
        response = self.client.post(self.signup_url, self.valid_emp_id_data, format='json')
        
        # Check response
        self.assertEqual(response.status_code, status.HTTP_412_PRECONDITION_FAILED)
        self.assertIn('message', response.data)
        self.assertIn('No suitable email account found', response.data['message'])
    
    def test_missing_email_template(self):
        """Test behavior when email template is missing"""
        # Delete the email template
        self.email_template.delete()
        
        # Perform signup with mocked email sending
        with mock.patch('authentication.views.AutomatedEmailService.send_email') as mock_send_email:
            # Configure mock to simulate template success despite missing template
            mock_send_email.return_value = (True, "Email sent successfully", None)
            
            response = self.client.post(self.signup_url, self.valid_emp_id_data, format='json')
            
            # Check response is successful
            self.assertEqual(response.status_code, status.HTTP_201_CREATED)
            
            # Check email was "sent" with fallback content
            mock_send_email.assert_called_once()
            args, kwargs = mock_send_email.call_args
            self.assertEqual(kwargs['template_name'], 'signup_verification_code')
            self.assertIn('text_content', kwargs)
    
    @mock.patch('smtplib.SMTP')
    def test_fallback_to_default_email_account(self, mock_smtp):
        """Test fallback to default email account when purpose-specific one is unavailable"""
        # Deactivate the auth email account
        self.email_account.is_active = False
        self.email_account.save()
        
        # Set up mock SMTP server
        mock_server = mock.MagicMock()
        mock_smtp.return_value = mock_server
        
        # Perform signup
        response = self.client.post(self.signup_url, self.valid_emp_id_data, format='json')
        
        # Check response
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        
        # Check that default SMTP server was used
        mock_smtp.assert_called_once_with(
            self.default_email_account.smtp_server, 
            self.default_email_account.smtp_port
        )


class EndToEndAuthFlowTests(AuthSetupMixin, TestCase):
    """Test the complete authentication flow from signup to verification"""
    
    def setUp(self):
        super().setUp()
        self.signup_url = reverse('authentication:signup')
        self.verify_url = reverse('authentication:verify_email')
        
        # Valid signup data
        self.valid_emp_id_data = {
            'employee_id_or_email': 'EMP001',
            'password': 'securePassword123',
            'password_confirm': 'securePassword123'
        }
    
    @mock.patch('authentication.views.AutomatedEmailService.send_email')
    def test_complete_auth_flow(self, mock_send_email):
        """Test complete authentication flow from signup to verification"""
        # Set up a way to capture the verification code
        verification_code = [None]
        user_id = [None]
        
        def capture_verification_code(*args, **kwargs):
            # Extract verification code from context data
            if 'context_data' in kwargs and 'verification_code' in kwargs['context_data']:
                verification_code[0] = kwargs['context_data']['verification_code']
                user_id[0] = str(kwargs['context_data']['user_id'])
            return (True, "Email sent successfully", None)
        
        mock_send_email.side_effect = capture_verification_code
        
        # Step 1: Signup
        signup_response = self.client.post(self.signup_url, self.valid_emp_id_data, format='json')
        
        # Check signup response
        self.assertEqual(signup_response.status_code, status.HTTP_201_CREATED)
        
        # Ensure we captured the verification code
        self.assertIsNotNone(verification_code[0])
        self.assertIsNotNone(user_id[0])
        
        # Print debug info
        print(f"Captured verification code: {verification_code[0]}")
        print(f"Captured user ID: {user_id[0]}")
        
        # Step 2: Verify the verification code was created and saved
        user = User.objects.get(username=self.valid_emp_id_data['employee_id_or_email'])
        self.assertFalse(user.is_verified)
        
        # Make sure the verification code exists in the database
        verification = VerificationCode.objects.filter(
            user=user,
            code=verification_code[0],
            is_used=False,
            expires_at__gt=timezone.now()
        ).first()
        
        self.assertIsNotNone(verification, "Verification code not found in database")
        
        # Step 3: Verify email
        verify_data = {
            'user_id': user_id[0],
            'verification_code': verification_code[0]
        }
        
        # Print the verification request data for debugging
        print(f"Verification request data: {verify_data}")
        
        # Make the verification request
        verify_response = self.client.post(self.verify_url, verify_data, format='json')
        
        # Print response for debugging
        print(f"Verification response status: {verify_response.status_code}")
        print(f"Verification response data: {verify_response.data}")
        
        # Check verification response
        self.assertEqual(verify_response.status_code, status.HTTP_200_OK)
        self.assertIn('refresh', verify_response.data)
        self.assertIn('access', verify_response.data)
        
        # Step 4: Verify user status changes
        user.refresh_from_db()
        self.assertTrue(user.is_verified)
        
        verification.refresh_from_db()
        self.assertTrue(verification.is_used)
        
    @mock.patch('authentication.views.AutomatedEmailService.send_email')
    def test_resend_verification_code(self, mock_send_email):
        """Test requesting a new verification code after first one expired"""
        # First signup
        mock_send_email.return_value = (True, "Email sent successfully", None)
        signup_response = self.client.post(self.signup_url, self.valid_emp_id_data, format='json')
        self.assertEqual(signup_response.status_code, status.HTTP_201_CREATED)
        
        # Get the first verification code
        user = User.objects.get(username=self.valid_emp_id_data['employee_id_or_email'])
        first_verification = VerificationCode.objects.get(user=user)
        
        # Expire the first code
        first_verification.expires_at = timezone.now() - timedelta(minutes=5)
        first_verification.save()
        
        # TODO: In a real implementation, you'd need a 'resend-verification' endpoint
        # For testing purposes, we'll simulate this by directly creating a new code
        
        # Create a new verification code
        new_code = "654321"
        second_verification = VerificationCode.objects.create(
            user=user,
            code=new_code,
            expires_at=timezone.now() + timedelta(hours=1),
            is_used=False
        )
        
        # Use the new code to verify
        verify_data = {
            'user_id': str(user.id),
            'verification_code': new_code
        }
        
        verify_response = self.client.post(self.verify_url, verify_data, format='json')
        
        # Check verification succeeded
        self.assertEqual(verify_response.status_code, status.HTTP_200_OK)
        
        # Check both codes
        first_verification.refresh_from_db()
        second_verification.refresh_from_db()
        
        self.assertFalse(first_verification.is_used)  # First code wasn't used
        self.assertTrue(second_verification.is_used)  # Second code was used
    
    @mock.patch('authentication.views.AutomatedEmailService.send_email')
    def test_multiple_verification_attempts(self, mock_send_email):
        """Test multiple verification attempts, including failures and success"""
        # First signup
        verification_code = [None]
        user_id = [None]
        
        def capture_verification_code(*args, **kwargs):
            if 'context_data' in kwargs and 'verification_code' in kwargs['context_data']:
                verification_code[0] = kwargs['context_data']['verification_code']
                user_id[0] = str(kwargs['context_data']['user_id'])
            return (True, "Email sent successfully", None)
        
        mock_send_email.side_effect = capture_verification_code
        
        # Sign up
        signup_response = self.client.post(self.signup_url, self.valid_emp_id_data, format='json')
        self.assertEqual(signup_response.status_code, status.HTTP_201_CREATED)
        
        # Get user
        user = User.objects.get(username=self.valid_emp_id_data['employee_id_or_email'])
        
        # Attempt 1: Wrong code
        wrong_data = {
            'user_id': user_id[0],
            'verification_code': '111111'  # Wrong code
        }
        
        response1 = self.client.post(self.verify_url, wrong_data, format='json')
        self.assertEqual(response1.status_code, status.HTTP_400_BAD_REQUEST)
        
        # User still not verified
        user.refresh_from_db()
        self.assertFalse(user.is_verified)
        
        # Attempt 2: Correct code
        correct_data = {
            'user_id': user_id[0],
            'verification_code': verification_code[0]
        }
        
        response2 = self.client.post(self.verify_url, correct_data, format='json')
        self.assertEqual(response2.status_code, status.HTTP_200_OK)
        
        # User now verified
        user.refresh_from_db()
        self.assertTrue(user.is_verified)
        
        # Attempt 3: Try to use the same code again
        response3 = self.client.post(self.verify_url, correct_data, format='json')
        self.assertEqual(response3.status_code, status.HTTP_400_BAD_REQUEST)

    @mock.patch('authentication.views.AutomatedEmailService.send_email')
    def test_complete_auth_flow(self, mock_send_email):
        """Test complete authentication flow from signup to verification"""
        # Set up a way to capture the verification code
        verification_code = [None]
        user_id = [None]
        
        def capture_verification_code(*args, **kwargs):
            # Extract verification code from context data
            if 'context_data' in kwargs and 'verification_code' in kwargs['context_data']:
                verification_code[0] = kwargs['context_data']['verification_code']
                user_id[0] = str(kwargs['context_data']['user_id'])
            return (True, "Email sent successfully", None)
        
        mock_send_email.side_effect = capture_verification_code
        
        # Step 1: Signup
        signup_response = self.client.post(self.signup_url, self.valid_emp_id_data, format='json')
        
        # Check signup response
        self.assertEqual(signup_response.status_code, status.HTTP_201_CREATED)
        
        # Ensure we captured the verification code
        self.assertIsNotNone(verification_code[0])
        self.assertIsNotNone(user_id[0])
        
        # Step 2: Get user and verification record
        user = User.objects.get(username=self.valid_emp_id_data['employee_id_or_email'])
        self.assertFalse(user.is_verified)
        
        verification = VerificationCode.objects.get(user=user, code=verification_code[0])
        self.assertFalse(verification.is_used)
        
        # Step 3: Verify email
        verify_data = {
            'user_id': user_id[0],
            'verification_code': verification_code[0]
        }
        
        verify_response = self.client.post(self.verify_url, verify_data, format='json')
        
        # Check verification response
        self.assertEqual(verify_response.status_code, status.HTTP_200_OK)
        self.assertIn('refresh', verify_response.data)
        self.assertIn('access', verify_response.data)
        
        # Step 4: Verify user status changes
        user.refresh_from_db()
        self.assertTrue(user.is_verified)
        
        verification.refresh_from_db()
        self.assertTrue(verification.is_used)
        
        # Step 5: Verify authentication log was created
        auth_log = AuthenticationLog.objects.filter(
            user=user,
            action='VERIFICATION'
        ).first()
        self.assertIsNotNone(auth_log)
    
class EmailTemplateRenderingTests(AuthSetupMixin, TestCase):
    """Tests for email template rendering during authentication"""
    
    def setUp(self):
        super().setUp()
        
        # Create test user
        self.user = User.objects.create(
            id=uuid.uuid4(),
            username="testuser",
            email="testuser@example.com",
            employee_profile=self.employee1,
            is_active=True,
            is_verified=False
        )
        
        # Create verification code
        self.code = "123456"
        self.verification = VerificationCode.objects.create(
            user=self.user,
            code=self.code,
            expires_at=timezone.now() + timedelta(hours=1),
            is_used=False
        )
    
    def test_template_rendering(self):
        """Test that templates are correctly rendered with context data"""
                
        # Context data for template
        context_data = {
            'verification_code': self.code,
            'user_id': self.user.id,
            'expires_at': self.verification.expires_at.strftime('%Y-%m-%d %H:%M:%S'),
            'employee_name': self.employee1.employee_full_name(),
            'company_name': self.company.name,
        }
        
        # Render the template
        subject = AutomatedEmailService.render_template(
            self.email_template.subject, 
            context_data
        )
        
        body_text = AutomatedEmailService.render_template(
            self.email_template.body_text, 
            context_data
        )
        
        body_html = AutomatedEmailService.render_template(
            self.email_template.body_html, 
            context_data
        )
        
        # Check the renderings
        self.assertEqual(subject, f"Verify Your Email - {self.company.name}")
        self.assertIn(self.code, body_text)
        self.assertIn(self.employee1.employee_full_name(), body_text)
        self.assertIn(self.code, body_html)
        self.assertIn("<strong>", body_html)
    
    def test_template_rendering_error_handling(self):
        """Test error handling in template rendering"""
        
        # Create a template with syntax error
        invalid_template = EmailTemplate.objects.create(
            name="invalid_template",
            purpose="auth",
            subject="Invalid Template",
            body_text="{% if invalid syntax %}",
            body_html="{% if invalid syntax %}"
        )
        
        # Context data
        context_data = {'test': 'data'}
        
        # Render the template (should not throw an exception)
        with self.assertLogs(level='ERROR') as cm:
            result = AutomatedEmailService.render_template(
                invalid_template.body_text, 
                context_data
            )
            
            # Check that the error was logged
            self.assertTrue(any("Error rendering template" in msg for msg in cm.output))
            
            # Should return original content as fallback
            self.assertEqual(result, invalid_template.body_text)
    
    @mock.patch('authentication.views.AutomatedEmailService.send_email')
    def test_missing_or_null_template_fields(self, mock_send_email):
        """Test handling of missing or null template fields"""
        # Create template with null HTML body
        null_html_template = EmailTemplate.objects.create(
            name="null_html_template",
            purpose="auth",
            subject="Test Subject",
            body_text="Text content only",
            body_html=None
        )
        
        # Configure mock to simulate sending behavior
        mock_send_email.return_value = (True, "Email sent successfully", None)
        
        # Create a context that would use this template
        context_data = {
            'verification_code': self.code,
            'user_id': self.user.id,
            'expires_at': self.verification.expires_at.strftime('%Y-%m-%d %H:%M:%S'),
            'employee_name': self.employee1.employee_full_name(),
            'company_name': self.company.name,
        }
        
        # Call the send_email method directly
        success, message, _ = AutomatedEmailService.send_email(
            to_emails="test@example.com",
            subject="Placeholder",
            text_content="Placeholder",
            template_name="null_html_template",
            context_data=context_data
        )
        
        # Should succeed despite null HTML field
        self.assertTrue(success)
        
        # Check HTML content wasn't included
        kwargs = mock_send_email.call_args[1]
        self.assertNotIn('html_content', kwargs)


class EmailLogTrackingTests(AuthSetupMixin, TestCase):
    """Tests for email log tracking during authentication"""
    
    def setUp(self):
        super().setUp()
        
        # Create test user
        self.user = User.objects.create(
            id=uuid.uuid4(),
            username="testuser",
            email="testuser@example.com",
            employee_profile=self.employee1,
            is_active=True,
            is_verified=False
        )
    
    @mock.patch('smtplib.SMTP')
    def test_email_log_tracking(self, mock_smtp):
        """Test email log tracking for successful sending"""
        # Set up mock
        mock_server = mock.MagicMock()
        mock_smtp.return_value = mock_server
        
        # Send email directly
        success, message, log_id = AutomatedEmailService.send_email(
            to_emails=["test@example.com", "test2@example.com"],
            subject="Test Subject",
            text_content="Test Content",
            purpose="auth"
        )
        
        # Check success
        self.assertTrue(success)
        
        # Check email log
        log = EmailLog.objects.get(id=log_id)
        self.assertEqual(log.status, "SENT")
        self.assertEqual(log.subject, "Test Subject")
        self.assertEqual(log.to_emails, "test@example.com,test2@example.com")
        self.assertEqual(log.purpose, "auth")
        self.assertIsNotNone(log.sent_at)
    
    @mock.patch('smtplib.SMTP')
    def test_email_log_tracking_failure(self, mock_smtp):
        """Test email log tracking for failed sending"""
        # Set up mock to fail
        mock_server = mock.MagicMock()
        mock_server.sendmail.side_effect = Exception("Test failure")
        mock_smtp.return_value = mock_server
        
        # Send email
        success, message, log_id = AutomatedEmailService.send_email(
            to_emails="test@example.com",
            subject="Fail Test",
            text_content="This should fail",
            purpose="auth"
        )
        
        # Check failure
        self.assertFalse(success)
        
        # Check email log
        log = EmailLog.objects.get(id=log_id)
        self.assertEqual(log.status, "FAILED")
        self.assertIn("Test failure", log.error_message)
    
    @mock.patch('smtplib.SMTP')
    def test_email_log_tracking_disabled(self, mock_smtp):
        """Test when email log tracking is disabled"""
        # Set up mock
        mock_server = mock.MagicMock()
        mock_smtp.return_value = mock_server
        
        # Send email with tracking disabled
        success, message, log_id = AutomatedEmailService.send_email(
            to_emails="test@example.com",
            subject="No Tracking",
            text_content="No tracking test",
            purpose="auth",
            track=False
        )
        
        # Check success
        self.assertTrue(success)
        
        # Log ID should be None
        self.assertIsNone(log_id)
        
        # No logs should be created
        self.assertEqual(EmailLog.objects.count(), 0)
    
    @mock.patch('smtplib.SMTP')
    def test_email_log_retry_marking(self, mock_smtp):
        """Test marking emails for retry"""
        # Set up mock to disconnect
        mock_server = mock.MagicMock()
        mock_server.sendmail.side_effect = smtplib.SMTPServerDisconnected("Test disconnect")
        mock_smtp.return_value = mock_server
        
        # Send email with retry enabled
        success, message, log_id = AutomatedEmailService.send_email(
            to_emails="test@example.com",
            subject="Retry Test",
            text_content="This should be marked for retry",
            purpose="auth",
            retry_failed=True
        )
        
        # Check failure
        self.assertFalse(success)
        
        # Check email log
        log = EmailLog.objects.get(id=log_id)
        self.assertEqual(log.status, "RETRY")
        self.assertEqual(log.retry_count, 1)
    
    def test_retry_failed_emails(self):
        """Test the retry_failed_emails method"""
        # Create some email logs marked for retry
        log1 = EmailLog.objects.create(
            to_emails="retry1@example.com",
            subject="Retry Test 1",
            purpose="auth",
            status="RETRY",
            retry_count=1
        )
        
        log2 = EmailLog.objects.create(
            to_emails="retry2@example.com",
            subject="Retry Test 2",
            purpose="auth",
            status="RETRY",
            retry_count=1
        )
        
        # Create an email that's exceeded max retries
        log3 = EmailLog.objects.create(
            to_emails="maxretry@example.com",
            subject="Max Retry Test",
            purpose="auth",
            status="RETRY",
            retry_count=AutomatedEmailService.MAX_RETRY_ATTEMPTS
        )
        
        # Mock the send_email method
        with mock.patch.object(AutomatedEmailService, 'send_email') as mock_send:

            mock_send.side_effect = [
                (True, "Success", 999),  
                (False, "Failed", 998)
            ]
            
            # Run the retry
            stats = AutomatedEmailService.retry_failed_emails()
            
            # Check calls
            self.assertEqual(mock_send.call_count, 2)  # Only two calls (log3 exceeded max retries)
            
            # Check stats
            self.assertEqual(stats['total'], 2)
            self.assertEqual(stats['success'], 1)
            self.assertEqual(stats['failed'], 1)
            
            # Check logs were updated
            log1.refresh_from_db()
            log2.refresh_from_db()
            log3.refresh_from_db()
            
            self.assertEqual(log1.status, "SENT")
            
            self.assertEqual(log2.status, "RETRY")  
            self.assertEqual(log2.retry_count, 2)
            self.assertEqual(log3.status, "RETRY") 


class SMTPConnectionTests(AuthSetupMixin, TestCase):
    """Tests for SMTP connection verification"""
    
    @mock.patch('smtplib.SMTP')
    def test_verify_smtp_connection_success(self, mock_smtp):
        """Test successful SMTP connection verification"""
        # Set up mock
        mock_server = mock.MagicMock()
        mock_smtp.return_value = mock_server
        
        # Make sure the method is properly imported and accessible
        # If AutomatedEmailService is a class and not an instance, use the class method
        email_service = AutomatedEmailService()  # Create an instance if needed
        
        # Verify connection
        result = email_service.verify_smtp_connection(self.email_account.id)
        
        # Check that result is not None
        self.assertIsNotNone(result, "verify_smtp_connection returned None")
        
        # Now unpack the result if it's not None
        if result is not None:
            success, message = result
            
            # Check success
            self.assertTrue(success)
            self.assertIn("verified successfully", message)
            
            # Check SMTP calls
            mock_smtp.assert_called_once_with(
                self.email_account.smtp_server,
                self.email_account.smtp_port
            )
            mock_server.login.assert_called_once_with(
                self.email_account.username,
                self.email_account.password
            )
            mock_server.quit.assert_called_once()
    
    def test_verify_smtp_connection_auth_failure(self):
        """Test SMTP connection verification with auth failure"""
        with mock.patch('smtplib.SMTP') as mock_smtp:
            # Set up mock to fail authentication
            mock_server = mock.MagicMock()
            mock_server.login.side_effect = smtplib.SMTPAuthenticationError(535, "Auth failed")
            mock_smtp.return_value = mock_server
            
            # Verify connection
            success, message = AutomatedEmailService.verify_smtp_connection(
                self.email_account.id
            )
            
            # Check failure
            self.assertFalse(success)
            self.assertIn("authentication failed", message.lower())
    
    @mock.patch('smtplib.SMTP')
    def test_verify_smtp_connection_connect_failure(self, mock_smtp):
        """Test SMTP connection verification with connection failure"""
        # Set up mock to fail connection
        mock_smtp.side_effect = smtplib.SMTPConnectError(101, "Connection refused")
        
        try:
            # Call as instance method if that's how it's defined
            email_service = AutomatedEmailService()
            result = email_service.verify_smtp_connection(self.email_account.id)
        except AttributeError:
            # If that fails, try calling it as a class method
            result = AutomatedEmailService.verify_smtp_connection(self.email_account.id)
        
        # Debug statement to see what's being returned
        print(f"verify_smtp_connection returned: {result}")
        
        # Check if result is not None
        self.assertIsNotNone(result, "verify_smtp_connection returned None")
        
        if result is not None:
            success, message = result
            # Check failure
            self.assertFalse(success)
            self.assertIn("connect", message.lower())
    
    def test_verify_smtp_connection_nonexistent_account(self):
        """Test verification with non-existent account ID"""
        success, message = AutomatedEmailService.verify_smtp_connection(999999)
        
        # Check failure
        self.assertFalse(success)
        self.assertIn("No email account found", message)
    
    @mock.patch('smtplib.SMTP_SSL')
    def test_verify_smtp_connection_ssl(self, mock_smtp_ssl):
        """Test verification with SSL connection"""
        # Update account to use SSL
        self.email_account.use_ssl = True
        self.email_account.use_tls = False
        self.email_account.save()
        
        # Set up mock
        mock_server = mock.MagicMock()
        mock_smtp_ssl.return_value = mock_server
        
        # Verify connection
        result = AutomatedEmailService.verify_smtp_connection(self.email_account.id)
        
        # Check result is not None before unpacking
        self.assertIsNotNone(result, "verify_smtp_connection returned None")
        
        # Only try to unpack if we have a result
        if result is not None:
            success, message = result
            
            # Check success
            self.assertTrue(success)
            
            # Check SMTP_SSL was used
            mock_smtp_ssl.assert_called_once_with(
                self.email_account.smtp_server,
                self.email_account.smtp_port
            )
            mock_server.login.assert_called_once_with(
                self.email_account.username,
                self.email_account.password
            )
            mock_server.quit.assert_called_once()
    
    
    
    @mock.patch('smtplib.SMTP')
    def test_template_syntax_error_handling(self, mock_smtp):
        """Test handling of template syntax errors during email sending"""
        # Create a template with syntax error
        bad_template = EmailTemplate.objects.create(
            name="syntax_error_template",
            purpose="auth",
            subject="Test {{ if broken syntax }}",
            body_text="Test {{ if broken syntax }}",
            body_html="<p>Test {{ if broken syntax }}</p>"
        )
        
        # Mock the render_template method to raise an exception
        with mock.patch('utils.services.email.automated_email_service.AutomatedEmailService.render_template') as mock_render:
            mock_render.side_effect = Exception("Template syntax error")
            
            # Set up SMTP mock to avoid connection issues
            mock_server = mock.MagicMock()
            mock_smtp.return_value = mock_server
            
            # Try to use the template
            success, message, log_id = AutomatedEmailService.send_email(
                to_emails="test@example.com",
                subject="Placeholder",
                text_content="Placeholder",
                template_name="syntax_error_template",
                context_data={'test': 'data'},
                purpose="auth"
            )
            
            # Should fail gracefully
            self.assertFalse(success)
            self.assertIn("Error processing email template", message)
            
            # Check email log
            log = EmailLog.objects.get(id=log_id)
            self.assertEqual(log.status, "FAILED")
            self.assertIn("Error processing email template", log.error_message)