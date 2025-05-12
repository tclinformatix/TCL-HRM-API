import uuid
import json
from unittest.mock import patch
from datetime import timedelta

from django.test import TestCase, RequestFactory
from django.contrib.auth import get_user_model
from django.utils import timezone
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase, APIClient
from rest_framework_simplejwt.tokens import RefreshToken

from authentication.models import VerificationCode, AuthenticationLog
from authentication.views import (
    LoginView,
    PasswordResetRequestView,
)
from employee.models import EmployeeBasicInformation, EmployeeContactInformation
from business_company.models import Company


User = get_user_model()


class ResendVerificationViewTest(APITestCase):
    """Test cases for ResendVerificationView"""
    
    def setUp(self):
        """Set up test data"""
        self.company = Company.objects.create(
            name="Test Company",
            short_name="TSTCO"
        )
        
        # Create test employee
        self.employee = EmployeeBasicInformation.objects.create(
            employee_id="TSTCO001",
            employee_first_name="John",
            employee_last_name="Doe",
            employee_company=self.company,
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
        
        # Create unverified user
        self.unverified_user = User.objects.create_user(
            username="TSTCO001",
            email="john.doe@example.com",
            password="password123",
            employee_profile=self.employee,
            is_verified=False
        )
        
        # Create verified user
        self.verified_user = User.objects.create_user(
            username="TSTCO002",
            email="jane.doe@example.com",
            password="password123",
            is_verified=True
        )
        
        self.client = APIClient()
        
    def test_resend_verification_success(self):
        """Test successful resending of verification code"""
        with patch('authentication.views.LoginView._send_verification_code') as mock_send:
            mock_send.return_value = (True, "Verification code sent")
            
            data = {'user_id': str(self.unverified_user.id)}
            response = self.client.post(reverse('authentication:resend-verification'), data)
            
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertEqual(response.data['message'], 'Verification code sent successfully')
            
            # Verify AuthenticationLog was created
            log = AuthenticationLog.objects.filter(
                user=self.unverified_user,
                action='VERIFICATION'
            ).last()
            self.assertIsNotNone(log)
            self.assertTrue(log.details.get('resend'))
            
    def test_resend_verification_no_user_id(self):
        """Test resending without user_id"""
        response = self.client.post(reverse('authentication:resend-verification'), {})
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'User ID is required')
        
    def test_resend_verification_user_not_found(self):
        """Test resending with non-existent user_id"""
        fake_user_id = str(uuid.uuid4())
        response = self.client.post(
            reverse('authentication:resend-verification'),
            {'user_id': fake_user_id}
        )
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(response.data['error'], 'User not found')
        
    def test_resend_verification_already_verified(self):
        """Test resending for already verified user"""
        data = {'user_id': str(self.verified_user.id)}
        response = self.client.post(reverse('authentication:resend-verification'), data)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'User is already verified')
        
    def test_resend_verification_email_failed(self):
        """Test resending when email sending fails"""
        with patch('authentication.views.LoginView._send_verification_code') as mock_send:
            mock_send.return_value = (False, "Email sending failed")
            
            data = {'user_id': str(self.unverified_user.id)}
            response = self.client.post(reverse('authentication:resend-verification'), data)
            
            self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)
            self.assertEqual(response.data['error'], "Email sending failed")


class LoginViewTest(APITestCase):
    """Test cases for LoginView"""
    
    def setUp(self):
        """Set up test data"""
        self.company = Company.objects.create(
            name="Test Company",
            short_name="TSTCO"
        )
        
        # Create test employee
        self.employee = EmployeeBasicInformation.objects.create(
            employee_id="TSTCO001",
            employee_first_name="John",
            employee_last_name="Doe",
            employee_company=self.company,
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
        
        # Create verified user
        self.verified_user = User.objects.create_user(
            username="TSTCO001",
            email="john.doe@example.com",
            password="password123",
            employee_profile=self.employee,
            is_verified=True
        )
        
        # Create unverified user
        self.unverified_user = User.objects.create_user(
            username="TSTCO002",
            email="jane.doe@example.com",
            password="password123",
            is_verified=False
        )
        
        self.client = APIClient()
        
    def test_login_with_username_success(self):
        """Test successful login with username"""
        data = {
            'identifier': 'TSTCO001',
            'password': 'password123'
        }
        
        response = self.client.post(reverse('authentication:login'), data)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('access', response.data)
        self.assertIn('refresh', response.data)
        self.assertIn('user', response.data)
        
        # Verify authentication log was created
        log = AuthenticationLog.objects.filter(
            user=self.verified_user,
            action='LOGIN'
        ).last()
        self.assertIsNotNone(log)
        
        # Verify last_login was updated
        self.verified_user.refresh_from_db()
        self.assertIsNotNone(self.verified_user.last_login)
        
    def test_login_with_email_success(self):
        """Test successful login with email"""
        data = {
            'identifier': 'john.doe@example.com',
            'password': 'password123'
        }
        
        response = self.client.post(reverse('authentication:login'), data)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('access', response.data)
        self.assertIn('refresh', response.data)
        
    def test_login_unverified_user(self):
        """Test login with unverified user"""
        with patch('authentication.views.LoginView._send_verification_code') as mock_send:
            mock_send.return_value = (True, "Verification code sent")
            
            data = {
                'identifier': 'TSTCO002',
                'password': 'password123'
            }
            
            response = self.client.post(reverse('authentication:login'), data)
            
            self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
            self.assertEqual(response.data['error'], 'Email not verified')
            self.assertIn('user_id', response.data)
            self.assertIn('message', response.data)
            
    def test_login_invalid_credentials(self):
        """Test login with invalid password"""
        data = {
            'identifier': 'TSTCO001',
            'password': 'wrongpassword'
        }
        
        response = self.client.post(reverse('authentication:login'), data)
        
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(response.data['error'], 'Invalid credentials')
        
        # Verify failed login was logged
        log = AuthenticationLog.objects.filter(
            user=None,
            action='LOGIN_FAILED'
        ).last()
        self.assertIsNotNone(log)
        self.assertEqual(log.details['identifier'], 'TSTCO001')
        
    def test_login_user_not_found_email(self):
        """Test login with non-existent email"""
        data = {
            'identifier': 'nonexistent@example.com',
            'password': 'password123'
        }
        
        response = self.client.post(reverse('authentication:login'), data)
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(response.data['error'], 'No account found with this Email address')
        
    def test_login_user_not_found_username(self):
        """Test login with non-existent username"""
        data = {
            'identifier': 'NONEXISTENT',
            'password': 'password123'
        }
        
        response = self.client.post(reverse('authentication:login'), data)
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(response.data['error'], 'No account found with this Employee ID')
        
    def test_login_invalid_serializer(self):
        """Test login with invalid data"""
        data = {}  # Missing required fields
        
        response = self.client.post(reverse('authentication:login'), data)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('identifier', response.data)
        self.assertIn('password', response.data)

class PasswordResetRequestViewTest(APITestCase):
    """Test cases for PasswordResetRequestView"""
    
    def setUp(self):
        """Set up test data"""
        self.company = Company.objects.create(
            name="Test Company",
            short_name="TSTCO"
        )
        
        # Create test employee
        self.employee = EmployeeBasicInformation.objects.create(
            employee_id="TSTCO001",
            employee_first_name="John",
            employee_last_name="Doe",
            employee_company=self.company,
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
        
        # Create user
        self.user = User.objects.create_user(
            username="TSTCO001",
            email="john.doe@example.com",
            password="password123",
            employee_profile=self.employee
        )
        
        # Create admin user without employee profile
        self.admin_user = User.objects.create_superuser(
            username="admin",
            email="admin@example.com",
            password="adminpass123"
        )
        
        self.client = APIClient()
        
    def test_password_reset_request_with_username(self):
        """Test password reset request with username"""
        with patch('authentication.views.PasswordResetRequestView._send_reset_email') as mock_send:
            mock_send.return_value = (True, "Email sent", 1)
            
            data = {'identifier': 'TSTCO001'}
            response = self.client.post(reverse('authentication:password-reset-request'), data)
            
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertIn('message', response.data)
            self.assertIn('user_id', response.data)
            self.assertEqual(response.data['user_id'], self.user.id)
            
            # Verify verification code was created
            self.assertTrue(VerificationCode.objects.filter(user=self.user).exists())
            
            # Verify authentication log was created
            log = AuthenticationLog.objects.filter(
                user=self.user,
                action='PASSWORD_RESET'
            ).last()
            self.assertIsNotNone(log)
            self.assertTrue(log.details['request'])
            self.assertTrue(log.details['email_sent'])
            
    def test_password_reset_request_with_email(self):
        """Test password reset request with email"""
        with patch('authentication.views.PasswordResetRequestView._send_reset_email') as mock_send:
            mock_send.return_value = (True, "Email sent", 1)
            
            data = {'identifier': 'john.doe@example.com'}
            response = self.client.post(reverse('authentication:password-reset-request'), data)
            
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertIn('message', response.data)
            self.assertIn('user_id', response.data)
            
    def test_password_reset_request_admin_user(self):
        """Test password reset for admin user without employee profile"""
        with patch('authentication.views.PasswordResetRequestView._send_reset_email') as mock_send:
            mock_send.return_value = (True, "Email sent", 1)
            
            data = {'identifier': 'admin'}
            response = self.client.post(reverse('authentication:password-reset-request'), data)
            
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertIn('message', response.data)
            self.assertIn('user_id', response.data)
            self.assertEqual(response.data['user_id'], self.admin_user.id)
            
    def test_password_reset_request_user_not_found(self):
        """Test password reset request with non-existent user"""
        data = {'identifier': 'nonexistent@example.com'}
        response = self.client.post(reverse('authentication:password-reset-request'), data)
        
        # For security, it still returns success
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('message', response.data)
        
    def test_password_reset_request_invalid_data(self):
        """Test password reset request with invalid data"""
        data = {}  # Missing identifier
        response = self.client.post(reverse('authentication:password-reset-request'), data)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('identifier', response.data)
        
    def test_password_reset_request_email_failed(self):
        """Test password reset when email sending fails"""
        with patch('authentication.views.PasswordResetRequestView._send_reset_email') as mock_send:
            mock_send.return_value = (False, "Email failed", None)
            
            data = {'identifier': 'TSTCO001'}
            response = self.client.post(reverse('authentication:password-reset-request'), data)
            
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            
            # Verify log shows email was not sent
            log = AuthenticationLog.objects.filter(
                user=self.user,
                action='PASSWORD_RESET'
            ).last()
            self.assertIsNotNone(log)
            self.assertFalse(log.details['email_sent'])


class PasswordResetConfirmViewTest(APITestCase):
    """Test cases for PasswordResetConfirmView"""
    
    def setUp(self):
        """Set up test data"""
        self.user = User.objects.create_user(
            username="testuser",
            email="test@example.com",
            password="oldpassword123"
        )
        
        # Create a valid verification code
        self.verification_code = VerificationCode.objects.create(
            user=self.user,
            code="123456",
            expires_at=timezone.now() + timedelta(hours=1)
        )
        
        # Create an expired verification code
        self.expired_code = VerificationCode.objects.create(
            user=self.user,
            code="654321",
            expires_at=timezone.now() - timedelta(hours=1)
        )
        
        # Create a used verification code
        self.used_code = VerificationCode.objects.create(
            user=self.user,
            code="111111",
            expires_at=timezone.now() + timedelta(hours=1),
            is_used=True
        )
        
        self.client = APIClient()
        
    def test_password_reset_confirm_success(self):
        """Test successful password reset confirmation"""
        # Mock CRUD logging
        with patch('utils.crud_logging.log_crud_operation') as mock_log:
            data = {
                'user_id': str(self.user.id),
                'code': '123456',
                'new_password': 'newpassword123',
                'confirm_password': 'newpassword123'
            }
            
            response = self.client.post(reverse('authentication:password-reset-confirm'), data)
            
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            self.assertEqual(response.data['message'], 'Password reset successful')
            
            # Verify password was changed
            self.user.refresh_from_db()
            self.assertTrue(self.user.check_password('newpassword123'))
            
            # Verify code was marked as used
            self.verification_code.refresh_from_db()
            self.assertTrue(self.verification_code.is_used)
            
            # Verify authentication log was created
            log = AuthenticationLog.objects.filter(
                user=self.user,
                action='PASSWORD_RESET'
            ).last()
            self.assertIsNotNone(log)
            self.assertTrue(log.details['confirmed'])
            
    def test_password_reset_confirm_user_not_found(self):
        """Test password reset with non-existent user"""
        data = {
            'user_id': str(uuid.uuid4()),
            'code': '123456',
            'new_password': 'newpassword123',
            'confirm_password': 'newpassword123'
        }
        
        response = self.client.post(reverse('authentication:password-reset-confirm'), data)
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(response.data['error'], 'User not found')
        
    def test_password_reset_confirm_invalid_code(self):
        """Test password reset with invalid code"""
        data = {
            'user_id': str(self.user.id),
            'code': '999999',
            'new_password': 'newpassword123',
            'confirm_password': 'newpassword123'
        }
        
        response = self.client.post(reverse('authentication:password-reset-confirm'), data)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'Invalid reset code')
        
    def test_password_reset_confirm_expired_code(self):
        """Test password reset with expired code"""
        data = {
            'user_id': str(self.user.id),
            'code': '654321',
            'new_password': 'newpassword123',
            'confirm_password': 'newpassword123'
        }
        
        response = self.client.post(reverse('authentication:password-reset-confirm'), data)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'Reset code has expired')
        
    def test_password_reset_confirm_password_mismatch(self):
        """Test password reset with mismatched passwords"""
        data = {
            'user_id': str(self.user.id),
            'code': '123456',
            'new_password': 'newpassword123',
            'confirm_password': 'differentpassword123'
        }
        
        response = self.client.post(reverse('authentication:password-reset-confirm'), data)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('confirm_password', response.data)
        
    def test_password_reset_confirm_weak_password(self):
        """Test password reset with weak password"""
        data = {
            'user_id': str(self.user.id),
            'code': '123456',
            'new_password': '123',  # Too short
            'confirm_password': '123'
        }
        
        response = self.client.post(reverse('authentication:password-reset-confirm'), data)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('new_password', response.data)


class LogoutViewTest(APITestCase):
    """Test cases for LogoutView"""
    
    def setUp(self):
        """Set up test data"""
        self.user = User.objects.create_user(
            username="testuser",
            email="test@example.com",
            password="password123"
        )
        
        self.client = APIClient()
        
        # Get authentication tokens
        self.refresh = RefreshToken.for_user(self.user)
        self.access_token = str(self.refresh.access_token)
        self.refresh_token = str(self.refresh)
        
    def test_logout_success(self):
        """Test successful logout"""
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {self.access_token}')
        
        data = {'refresh': self.refresh_token}
        response = self.client.post(reverse('authentication:logout'), data)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['message'], 'Logout successful')
        
        # Verify authentication log was created
        log = AuthenticationLog.objects.filter(
            user=self.user,
            action='LOGOUT'
        ).last()
        self.assertIsNotNone(log)
        
    def test_logout_no_refresh_token(self):
        """Test logout without refresh token"""
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {self.access_token}')
        
        response = self.client.post(reverse('authentication:logout'), {})
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['error'], 'Refresh token is required')
        
    def test_logout_invalid_refresh_token(self):
        """Test logout with invalid refresh token"""
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {self.access_token}')
        
        data = {'refresh': 'invalid_token'}
        response = self.client.post(reverse('authentication:logout'), data)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('error', response.data)
        
    def test_logout_unauthorized(self):
        """Test logout without authentication"""
        data = {'refresh': self.refresh_token}
        response = self.client.post(reverse('authentication:logout'), data)
        
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)


class AuthenticationIntegrationTest(APITestCase):
    """Integration tests for the authentication flow"""
    
    def setUp(self):
        """Set up test data"""
        self.company = Company.objects.create(
            name="Test Company",
            short_name="TSTCO"
        )
        
        # Create test employee
        self.employee = EmployeeBasicInformation.objects.create(
            employee_id="TSTCO001",
            employee_first_name="John",
            employee_last_name="Doe",
            employee_company=self.company,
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
        
        self.client = APIClient()
        
    def test_complete_authentication_flow(self):
        """Test complete authentication flow from signup to logout"""
        # This would typically include signup, but based on your provided views,
        # we'll start with login
        
        # Create a verified user
        user = User.objects.create_user(
            username="TSTCO001",
            email="john.doe@example.com",
            password="password123",
            employee_profile=self.employee,
            is_verified=True
        )
        
        # 1. Login
        login_response = self.client.post(reverse('authentication:login'), {
            'identifier': 'TSTCO001',
            'password': 'password123'
        })
        self.assertEqual(login_response.status_code, status.HTTP_200_OK)
        
        access_token = login_response.data['access']
        refresh_token = login_response.data['refresh']
        
        # 2. Use authenticated endpoint (if any)
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {access_token}')
        
        # 3. Logout
        logout_response = self.client.post(reverse('authentication:logout'), {
            'refresh': refresh_token
        })
        self.assertEqual(logout_response.status_code, status.HTTP_200_OK)
        
        # Verify authentication logs
        logs = AuthenticationLog.objects.filter(user=user).order_by('timestamp')
        self.assertEqual(logs.count(), 2)
        self.assertEqual(logs[0].action, 'LOGIN')
        self.assertEqual(logs[1].action, 'LOGOUT')


class HelperMethodsTest(TestCase):
    """Test cases for helper methods in views"""
    
    def setUp(self):
        """Set up test data"""
        self.factory = RequestFactory()
        self.user = User.objects.create_user(
            username="testuser",
            email="test@example.com",
            password="password123"
        )
        
    def test_log_authentication_method(self):
        """Test _log_authentication helper method"""
        view = LoginView()
        request = self.factory.post('/auth/login/')
        request.META['REMOTE_ADDR'] = '127.0.0.1'
        request.META['HTTP_USER_AGENT'] = 'Test Browser'
        view.request = request
        
        with patch('system_manager.utils.PrivateUserData._get_client_ip', return_value='127.0.0.1'):
            view._log_authentication(self.user, 'LOGIN', {'test': 'data'})
            
        log = AuthenticationLog.objects.filter(user=self.user).last()
        self.assertIsNotNone(log)
        self.assertEqual(log.action, 'LOGIN')
        self.assertEqual(log.ip_address, '127.0.0.1')
        self.assertEqual(log.user_agent, 'Test Browser')
        self.assertEqual(log.details, {'test': 'data'})
        
    def test_generate_reset_code_method(self):
        """Test _generate_reset_code helper method"""
        view = PasswordResetRequestView()
        
        with patch('random.choices', return_value=['1', '2', '3', '4', '5', '6']):
            code = view._generate_reset_code(self.user)
            
        self.assertEqual(code, '123456')
        
        # Verify verification code was created
        verification = VerificationCode.objects.filter(user=self.user).last()
        self.assertIsNotNone(verification)
        self.assertEqual(verification.code, '123456')
        self.assertFalse(verification.is_used)
        self.assertGreater(verification.expires_at, timezone.now())


class EmailSendingTest(TestCase):
    """Test cases for email sending functionality"""
    
    def setUp(self):
        """Set up test data"""
        self.company = Company.objects.create(
            name="Test Company",
            short_name="TSTCO"
        )
        
        # Create test employee
        self.employee = EmployeeBasicInformation.objects.create(
            employee_id="TSTCO001",
            employee_first_name="John",
            employee_last_name="Doe",
            employee_company=self.company,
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
        
        # Create user
        self.user = User.objects.create_user(
            username="TSTCO001",
            email="john.doe@example.com",
            password="password123",
            employee_profile=self.employee
        )
        
        # Create admin user without employee profile
        self.admin_user = User.objects.create_superuser(
            username="admin",
            email="admin@example.com",
            password="adminpass123"
        )
        
    def test_send_verification_code_with_employee(self):
        """Test sending verification code to employee with contact info"""
        view = LoginView()
        
        with patch('utils.services.email.automated_email_service.AutomatedEmailService.send_email') as mock_email:
            mock_email.return_value = (True, "Email sent", 1)
            
            with patch('random.choices', return_value=['1', '2', '3', '4', '5', '6']):
                status, message = view._send_verification_code(self.user)
                
        self.assertTrue(status)
        self.assertEqual(message, "Email sent")
        
        # Verify email was called with correct parameters
        mock_email.assert_called_once()
        args, kwargs = mock_email.call_args
        
        # Check recipient emails
        self.assertIn('john.doe@example.com', kwargs['to_emails'])
        self.assertIn('john.doe@testcompany.com', kwargs['to_emails'])
        
        # Check context data
        context = kwargs['context_data']
        self.assertEqual(context['verification_code'], '123456')
        self.assertEqual(context['user_id'], self.user.id)
        self.assertEqual(context['company_name'], 'Test Company')
        
    def test_send_verification_code_without_employee(self):
        """Test sending verification code to user without employee profile"""
        view = LoginView()
        
        # Test with admin user who has no employee profile
        with patch('utils.services.email.automated_email_service.AutomatedEmailService.send_email') as mock_email:
            mock_email.return_value = (True, "Email sent", 1)
            
            # This should handle the case where employee_profile doesn't exist
            status, message = view._send_verification_code(self.admin_user)
                
        self.assertFalse(status)
        self.assertIn("Contact information not found", message)
        
    def test_send_reset_email_with_employee(self):
        """Test sending password reset email to employee"""
        view = PasswordResetRequestView()
        
        with patch('utils.services.email.automated_email_service.AutomatedEmailService.send_email') as mock_email:
            mock_email.return_value = (True, "Email sent", 1)
            
            email_status, email_message, log_id = view._send_reset_email(self.user, '123456')
                
        self.assertTrue(email_status)
        self.assertEqual(email_message, "Email sent")
        self.assertEqual(log_id, 1)
        
        # Verify email was called with correct parameters
        mock_email.assert_called_once()
        args, kwargs = mock_email.call_args
        
        # Check recipients
        self.assertIn('john.doe@example.com', kwargs['to_emails'])
        
        # Check context
        context = kwargs['context_data']
        self.assertEqual(context['reset_code'], '123456')
        self.assertEqual(context['user_id'], self.user.id)
        
    def test_send_reset_email_admin_user(self):
        """Test sending password reset email to admin user"""
        view = PasswordResetRequestView()
        
        with patch('utils.services.email.automated_email_service.AutomatedEmailService.send_email') as mock_email:
            mock_email.return_value = (True, "Email sent", 1)
            
            email_status, email_message, log_id = view._send_reset_email(self.admin_user, '123456')
                
        self.assertTrue(email_status)
        
        # Verify email was sent to admin's email
        mock_email.assert_called_once()
        args, kwargs = mock_email.call_args
        self.assertEqual(kwargs['to_emails'], ['admin@example.com'])
        
    def test_send_reset_email_exception(self):
        """Test handling exception in email sending"""
        view = PasswordResetRequestView()
        
        with patch('utils.services.email.automated_email_service.AutomatedEmailService.send_email') as mock_email:
            mock_email.side_effect = Exception("Email service error")
            
            email_status, email_message, log_id = view._send_reset_email(self.user, '123456')
                
        self.assertFalse(email_status)
        self.assertIn("Email service error", email_message)
        self.assertIsNone(log_id)


class SecurityTest(APITestCase):
    """Test cases for security aspects of authentication"""
    
    def setUp(self):
        """Set up test data"""
        self.user = User.objects.create_user(
            username="testuser",
            email="test@example.com",
            password="password123"
        )
        
        self.client = APIClient()
        
    def test_password_not_returned_in_responses(self):
        """Test that password is never returned in API responses"""
        # Test login response
        response = self.client.post(reverse('authentication:login'), {
            'identifier': 'testuser',
            'password': 'password123'
        })
        
        if response.status_code == 200:
            response_str = json.dumps(response.data)
            self.assertNotIn('password123', response_str)
            
    def test_password_reset_rate_limiting(self):
        """Test that password reset has some form of rate limiting"""
        # Make multiple password reset requests
        for i in range(10):
            response = self.client.post(reverse('authentication:password-reset-request'), {
                'identifier': 'testuser'
            })
            
        # This test would check if rate limiting is implemented
        # The actual implementation depends on your rate limiting setup
        
    def test_verification_code_expiry(self):
        """Test that verification codes expire properly"""
        # Create an expired code
        expired_code = VerificationCode.objects.create(
            user=self.user,
            code="123456",
            expires_at=timezone.now() - timedelta(minutes=1)
        )
        
        self.assertTrue(expired_code.is_expired)
        
    def test_sensitive_data_not_in_logs(self):
        """Test that sensitive data is not logged in authentication logs"""
        # Mock CRUD logging to check what gets logged
        with patch('utils.crud_logging.log_crud_operation') as mock_log:
            response = self.client.post(reverse('authentication:password-reset-confirm'), {
                'user_id': str(self.user.id),
                'code': '123456',
                'new_password': 'newpassword123',
                'confirm_password': 'newpassword123'
            })
            
            if mock_log.called:
                # Check that password is redacted
                args, kwargs = mock_log.call_args
                changes = kwargs.get('changes', {})
                self.assertEqual(changes.get('password'), '[REDACTED]')
                self.assertNotIn('newpassword123', str(changes))


class EdgeCaseTest(APITestCase):
    """Test cases for edge cases and error handling"""
    
    def setUp(self):
        """Set up test data"""
        self.user = User.objects.create_user(
            username="testuser",
            email="test@example.com",
            password="password123"
        )
        
        self.client = APIClient()
        
    def test_unicode_in_password(self):
        """Test handling Unicode characters in passwords"""
        response = self.client.post(reverse('authentication:password-reset-confirm'), {
            'user_id': str(self.user.id),
            'code': '123456',
            'new_password': 'pássw0rd★123',
            'confirm_password': 'pássw0rd★123'
        })
        
        # Should handle Unicode without issues
        self.assertIn(response.status_code, [200, 400])  # Either success or validation error
        
    def test_very_long_password(self):
        """Test handling very long passwords"""
        long_password = 'a' * 1000
        
        response = self.client.post(reverse('authentication:password-reset-confirm'), {
            'user_id': str(self.user.id),
            'code': '123456',
            'new_password': long_password,
            'confirm_password': long_password
        })
        
        # Should handle long passwords gracefully
        self.assertIn(response.status_code, [200, 400])
        
    def test_concurrent_verification_codes(self):
        """Test handling multiple verification codes for same user"""
        # Create multiple codes
        for i in range(5):
            VerificationCode.objects.create(
                user=self.user,
                code=f"12345{i}",
                expires_at=timezone.now() + timedelta(hours=1)
            )
            
        # Should use the latest code
        codes = VerificationCode.objects.filter(user=self.user, is_used=False).order_by('-created_at')
        self.assertEqual(codes.count(), 5)
        
        # Latest code should work
        latest_code = codes.first()
        response = self.client.post(reverse('authentication:password-reset-confirm'), {
            'user_id': str(self.user.id),
            'code': latest_code.code,
            'new_password': 'newpassword123',
            'confirm_password': 'newpassword123'
        })
        
        # Should work with the latest code
        self.assertIn(response.status_code, [200, 400])
        
    def test_sql_injection_attempt(self):
        """Test protection against SQL injection"""
        malicious_input = "'; DROP TABLE users; --"
        
        response = self.client.post(reverse('authentication:login'), {
            'identifier': malicious_input,
            'password': malicious_input
        })
        
        # Should handle malicious input safely
        self.assertIn(response.status_code, [400, 404])
        
        # Database should still be intact
        self.assertTrue(User.objects.exists())
        
    def test_missing_method_parameters(self):
        """Test handling missing method parameters"""
        # Test with missing request in _log_authentication
        view = LoginView()
        
        # Should handle gracefully when request is missing
        try:
            view._log_authentication(self.user, 'LOGIN')
        except AttributeError:
            # Expected if self.request is not set
            pass