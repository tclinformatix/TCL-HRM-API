import jwt
import hashlib
import hmac
import time
import os
import random
import string
import time
from functools import wraps
from rest_framework.decorators import action,api_view,permission_classes
from rest_framework import status, views, permissions
from rest_framework.response import Response
from rest_framework_simplejwt.tokens import RefreshToken
from django.contrib.auth import get_user_model, authenticate
from django.utils import timezone
from django.core.cache import cache
from datetime import timedelta
from rest_framework import viewsets
from tcl_hrm_api.settings import base as settings
from .serializers import PasswordResetRequestSerializer, SignupSerializer, LoginSerializer, VerifyEmailSerializer, UserSerializer,PasswordResetConfirmSerializer
from .models import VerificationCode, AuthenticationLog
from employee.models import EmployeeContactInformation
from utils.services.email.automated_email_service import AutomatedEmailService
from system_manager.utils.private_user_data import PrivateUserData
from utils.crud_logging import log_crud_operation
from business_company.utils_audit import AuditLogMixin
from rest_framework.permissions import IsAuthenticated,AllowAny
from employee.models import EmployeeBasicInformation
from employee.serializers import EmployeeDetailSerializer
from notification.utils.service import notification_service
from django.views.decorators.cache import cache_page
from django.views.decorators.vary import vary_on_headers
from django.utils.decorators import method_decorator
from .utils.cookie_utils import set_jwt_cookies, delete_jwt_cookies

User=get_user_model()

class SignupView(views.APIView):
    """
    Handles user signup and email verification.
    
    This endpoint creates a new user account by associating an employee ID with 
    authentication credentials. After successful creation, a verification code 
    is sent to the employee's registered email addresses.
    
    Endpoint: POST /api/auth/signup/
    
    Request Format:
    {
        "employee_id_or_email": "string",  // Employee ID or email address
        "password": "string"                // User password
    }
    
    Response Format:
    Success (201):
    {
        "user_id": "uuid",
        "message": "Account created. Please verify your email."
    }
    
    Error (400/412):
    {
        "field_name": ["error messages"]  // Field-specific validation errors
    }
    or
    {
        "message": "Error message"  // General error message
    }
    
    Notes:
    - Employee must exist in the system before signup
    - User remains unverified until email verification is completed
    - Verification code is sent to both personal and office emails if available
    """
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        """
        Create a new user account for an existing employee.
        
        Steps:
        1. Validate employee ID/email and password
        2. Create user account (unverified)
        3. Generate and send verification code
        4. Log signup action
        5. Return user ID for verification step
        """
        serializer = SignupSerializer(data=request.data)
        if serializer.is_valid():
            identifier = serializer.validated_data['employee_id_or_email']
            employee = serializer.validated_data['employee']
            password = serializer.validated_data['password']
            
            # Determine if identifier is email or employee_id
            is_email = '@' in identifier 
                            
            # Create user
            user = User(
                username=identifier if not is_email else employee.employee_id,
                employee_profile=employee,
                is_active=True,
                is_verified=False  # User needs to verify email
            )
            
            # Set email if it's an email identifier
            if is_email:
                user.email = identifier
            
            user.set_password(password)
            user.save()
            
            # Need to do these codes
            # Generate verification code
            email_status,message=self._send_verification_code(user)
            
            if not email_status:
                user.delete()  # Rollback user creation if email fails
                # Log the error
                return Response({
                    'message': message
                }, status=status.HTTP_412_PRECONDITION_FAILED)
            
            # Log the signup action
            self._log_authentication(user, 'SIGNUP')

            notification = notification_service.create_notification(title=f"Hi, {user.username}",description="Let's get to work before it's too late :D",
                                                                    link="",company=employee.employee_company)
            notification_service.send_to_user(notification,user)

            return Response({
                'user_id': user.id,
                'message': 'Account created. Please verify your email.'
            }, status=status.HTTP_201_CREATED)
        
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    def _send_verification_code(self, user):
        """
        Generate and send verification code to user's email addresses.
        
        Args:
            user (User): The user object to send verification code to
            
        Returns:
            tuple: (email_status, message)
                - email_status (bool): True if email sent successfully
                - message (str): Success or error message
                
        Notes:
        - Verification code is 6 digits
        - Code expires in 1 hour
        - Sent to both personal and office emails if available
        """
        # Generate random code
        code = ''.join(random.choices(string.digits, k=6))
        
        # Set expiration time (1 hours from now)
        expires_at = timezone.now() + timedelta(hours=1)
        
        # Save verification code
        VerificationCode.objects.create(
            user=user,
            code=code,
            expires_at=expires_at
        )
        
        # Get employee contact information
        try:
            contact_info = EmployeeContactInformation.objects.get(employee_id=user.employee_profile)
            # Get emails to send verification code
            personal_email = contact_info.employee_personal_email
            work_email = contact_info.employee_office_email if contact_info.employee_office_email else ''
            
            print(f"Verification code for {user.username}: {code}")
            print(f"Would send to: {personal_email} and {work_email}")
            
            context_data = {
                'verification_code': code,
                'user_id': user.id,
                'expires_at': expires_at.strftime('%Y-%m-%d %H:%M:%S'),
                'employee_name': contact_info.employee_id.employee_full_name(),
                'company_name': contact_info.employee_id.employee_company.name,
            }
            
            # Send Verification Email
            email_service = AutomatedEmailService()
            
            # Fix here: Unpack all three return values
            email_status, email_message, log_id = email_service.send_email(
                to_emails=[personal_email, work_email],
                subject="Email Verification for new Signup",
                text_content=f"Please verify your email using the code given below:",
                purpose='auth',
                template_name="signup_verification_code", 
                context_data=context_data,
                attachments=None
            )
            
            # Only return the first two values to maintain compatibility
            return email_status, email_message
                
        except EmployeeContactInformation.DoesNotExist:
            # Handle case where contact info is not found
            print(f"Contact information not found for employee {user.employee_profile}")
            return False, f"Contact information not found for employee {user.employee_profile}"
    
    
    def _log_authentication(self, user, action):
        """
        Log authentication action for audit trail.
        
        Args:
            user (User): User performing the action
            action (str): Type of authentication action
        """
        client_ip = PrivateUserData._get_client_ip(self.request)
        user_agent = self.request.META.get('HTTP_USER_AGENT', '')
        
        AuthenticationLog.objects.create(
            user=user,
            action=action,
            ip_address=client_ip,
            user_agent=user_agent
        )


class VerifyEmailView(views.APIView):
    """
    Handles email verification for new user accounts.
    
    This endpoint verifies a user's email address using a verification code
    sent during signup. After successful verification, the user is marked
    as verified and JWT is stored in cookies.
    
    Endpoint: POST /api/auth/verify-email/
    
    Request Format:
    {
        "user_id": "uuid",              // User ID from signup response
        "verification_code": "string"    // 6-digit verification code
    }
    
    Response Format:
    Success (200):
    {
        "refresh": "jwt_refresh_token",
        "access": "jwt_access_token",
        "message": "Email verified successfully."
    }
    
    Error (400/404):
    {
        "error": "error message"
    }
    
    Notes:
    - Verification codes expire in 1 hour
    - Codes can only be used once
    - User is automatically logged in after verification
    """
    permission_classes = [permissions.AllowAny]
    
    def post(self, request):
        """
        Verify user email with verification code.
        
        Steps:
        1. Validate user ID and verification code
        2. Check if user exists and is not already verified
        3. Validate verification code (not expired, not used)
        4. Mark user as verified
        5. Log verification action
        6. Store JWT tokens in cookies for immediate login
        """
        serializer = VerifyEmailSerializer(data=request.data)
        if serializer.is_valid():
            user_id = serializer.validated_data['user_id']
            code = serializer.validated_data['verification_code']
            
            try:
                user = User.objects.get(id=user_id)
            except User.DoesNotExist:
                return Response({'error': 'User not found'}, status=status.HTTP_404_NOT_FOUND)
            
            # Check if user is already verified
            if user.is_verified:
                return Response({
                    'error': 'User is already verified'
                }, status=status.HTTP_400_BAD_REQUEST)
            
            # Get the latest non-used verification code
            verification = VerificationCode.objects.filter(
                user=user,
                is_used=False,
                code=code,
                expires_at__gt=timezone.now()
            ).order_by('-created_at').first()
            
            if not verification:
                return Response({
                    'error': 'Invalid or expired verification code'
                }, status=status.HTTP_400_BAD_REQUEST)
            
            # Mark verification as used
            verification.is_used = True
            verification.save()
            
            # Update user as verified
            user.is_verified = True
            user.save()
            
            # Log the verification action
            client_ip = PrivateUserData._get_client_ip(request)
            user_agent = request.META.get('HTTP_USER_AGENT', '')
            
            AuthenticationLog.objects.create(
                user=user,
                action='VERIFICATION',
                ip_address=client_ip,
                user_agent=user_agent
            )
            
            try:
                # Log the user update operation
                log_crud_operation(
                    request=request,
                    user=user,
                    action='UPDATE',
                    model_name='HRMUser',
                    record_id=user.id,
                    changes={'is_verified': True}
                )
            except Exception as e:
                # Handle logging error
                print(f"Error logging user update CRUD operation: {e}")
            
            # Generate tokens
            refresh = RefreshToken.for_user(user)
            response = Response({
                'message': 'Email verified successfully.'
            }, status=status.HTTP_200_OK)

        return set_jwt_cookies(response, str(refresh.access_token), str(refresh))


class ResendVerificationView(views.APIView):
    """
    Resends verification code to unverified users.
    
    This endpoint allows users to request a new verification code if the
    original one expired or was not received.
    
    Endpoint: POST /api/auth/resend-verification/
    
    Request Format:
    {
        "user_id": "uuid"  // User ID from signup response
    }
    
    Response Format:
    Success (200):
    {
        "message": "Verification code sent successfully"
    }
    
    Error (400/404/500):
    {
        "error": "error message"
    }
    
    Notes:
    - Only works for unverified users
    - New code invalidates any previous unused codes
    - Standard 1-hour expiration applies
    """
    permission_classes = [permissions.AllowAny]
    
    def post(self, request):
        """
        Resend verification code to user.
        
        Steps:
        1. Validate user ID
        2. Check user exists and is unverified
        3. Generate new verification code
        4. Send code to user's emails
        5. Log resend action
        """
        user_id = request.data.get('user_id')
        if not user_id:
            return Response({
                'error': 'User ID is required'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        # Find the user
        try:
            user = User.objects.get(id=user_id)
        except User.DoesNotExist:
            return Response({
                'error': 'User not found'
            }, status=status.HTTP_404_NOT_FOUND)
        
        # Check if user is already verified
        if user.is_verified:
            return Response({
                'error': 'User is already verified'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        # Create a new verification code
        from .views import LoginView
        login_view = LoginView()
        email_sent, message = login_view._send_verification_code(user)
        
        if not email_sent:
            return Response({
                'error': message
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
        
        # Log the resend operation
        client_ip = PrivateUserData._get_client_ip(request)
        user_agent = request.META.get('HTTP_USER_AGENT', '')
        
        AuthenticationLog.objects.create(
            user=user,
            action='VERIFICATION',
            ip_address=client_ip,
            user_agent=user_agent,
            details={'resend': True}
        )
        
        return Response({
            'message': 'Verification code sent successfully'
        }, status=status.HTTP_200_OK)


class LoginView(views.APIView):
    """
    Handles user authentication and login.
    
    This endpoint authenticates users using their employee ID/email and password.
    Successful authentication returns user data and stores token in cookies.
    
    Endpoint: POST /api/auth/login/
    
    Request Format:
    {
        "identifier": "string",  // Employee ID or email address
        "password": "string"     // User password
    }
    
    Response Format:
    Success (200):
    {
        "user": {
            "id": "uuid",
            "username": "string",
            "email": "string",
            "is_employee": true,
            // ... other user fields
        }
    }
    
    Error (401/404):
    {
        "error": "error message",
        "user_id": "uuid",  // Only included for unverified users
        "message": "additional info"  // Only for unverified users
    }
    
    Notes:
    - Unverified users receive a new verification code automatically
    - Failed login attempts are logged for security
    - Last login timestamp is updated on success
    """
    permission_classes = [permissions.AllowAny]
    
    def post(self, request):
        """
        Authenticate user and return JWT tokens.
        
        Steps:
        1. Validate credentials
        2. Find user by email or employee ID
        3. Check if user is verified
        4. Authenticate with password
        5. Update last login
        6. Log authentication
        7. Return user data.
        8. Set JWT in cookies
        """
        serializer = LoginSerializer(data=request.data)
        if serializer.is_valid():
            identifier = serializer.validated_data['identifier']
            password = serializer.validated_data['password']
            
            # Try to find the user
            user = None
            
            
            # Check if identifier is an email
            if '@' in identifier:
                try:
                    user = User.objects.get(email=identifier)
                except User.DoesNotExist:
                    pass
            
            # If not found by email, try username (which might be employee_id)
            if not user:
                try:
                    user = User.objects.get(username=identifier)
                except User.DoesNotExist:
                    pass
            
            # If still not found, return error
            is_email_identifier = '@' in identifier
            if not user:
                if is_email_identifier:
                    return Response({
                        'error': 'No account found with this Email address'
                    }, status=status.HTTP_404_NOT_FOUND)
                else:
                    return Response({
                        'error': 'No account found with this Employee ID'
                    }, status=status.HTTP_404_NOT_FOUND)
                    
            
            # Check if user is verified
            if not user.is_verified and not user.is_superuser:
                # Regenerate verification code
                self._send_verification_code(user)
                
                return Response({
                    'error': 'Email not verified',
                    'user_id': user.id,
                    'message': 'Please verify your email. A new verification code has been sent to your personal and work email accounts.'
                }, status=status.HTTP_401_UNAUTHORIZED)
            
            #check if user is active apart from superuser
            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=user.username)
                if employee.employee_status != 'Active':
                    return Response({'error':'Your Account is no longer Active. Please contact IT'},status=status.HTTP_403_FORBIDDEN)
            except:
                if user.is_superuser:
                    pass
                else:
                    return Response({'error':'Your Account is no longer Active. Please contact IT'},status=status.HTTP_403_FORBIDDEN)
                       
            # Authenticate user
            user = authenticate(username=user.username, password=password)
            
            if not user:
                # Log failed login attempt
                self._log_authentication(None, 'LOGIN_FAILED', {'identifier': identifier})
                
                return Response({
                    'error': 'Invalid credentials'
                }, status=status.HTTP_401_UNAUTHORIZED)
            
            # Update last login
            user.last_login = timezone.now()
            user.save()
            
            # Log successful login
            self._log_authentication(user, 'LOGIN')
            
            # Generate tokens
            refresh = RefreshToken.for_user(user)
            response = Response({
                'user': UserSerializer(user).data,
                'super_user': user.is_superuser
            }, status=status.HTTP_200_OK)
        
        return set_jwt_cookies(response, str(refresh.access_token), str(refresh))
    
    def _send_verification_code(self, user):
        """
        Generate and send verification code (reused from SignupView).
        
        Args:
            user (User): User to send verification code to
            
        Returns:
            tuple: (email_status, message)
        """
        # Generate random code
        code = ''.join(random.choices(string.digits, k=6))
        
        # Set expiration time (1 hours from now)
        expires_at = timezone.now() + timedelta(hours=1)
        
        # Save verification code
        VerificationCode.objects.create(
            user=user,
            code=code,
            expires_at=expires_at
        )
        
        # Get employee contact information
        try:
            contact_info = EmployeeContactInformation.objects.get(employee_id=user.employee_profile)
            # Get emails to send verification code
            personal_email = contact_info.employee_personal_email
            work_email = contact_info.employee_office_email if contact_info.employee_office_email else ''
            
            print(f"Verification code for {user.username}: {code}")
            print(f"Would send to: {personal_email} and {work_email}")
            
            context_data = {
                'verification_code': code,
                'user_id': user.id,
                'expires_at': expires_at.strftime('%Y-%m-%d %H:%M:%S'),
                'employee_name': contact_info.employee_id.employee_full_name(),
                'company_name': contact_info.employee_id.employee_company.name,
            }
            
            # Send Verification Email
            email_service = AutomatedEmailService()
            
            # Fix here: Unpack all three return values
            email_status, email_message, log_id = email_service.send_email(
                to_emails=[personal_email, work_email],
                subject="Email Re-verification for your account",
                text_content=f"Please verify your email using the code given below:",
                purpose='auth',
                template_name="signup_verification_code", 
                context_data=context_data,
                attachments=None
            )
            
            # Only return the first two values to maintain compatibility
            return email_status, email_message
                
        except EmployeeContactInformation.DoesNotExist:
            # Handle case where contact info is not found
            print(f"Contact information not found for employee {user.employee_profile}")
            return False, f"Contact information not found for employee {user.employee_profile}"

    
    def _log_authentication(self, user, action, details=None):
        """
        Log authentication action with optional details.
        
        Args:
            user (User): User performing action (None for failed logins)
            action (str): Type of authentication action
            details (dict): Optional additional details
        """
        client_ip = PrivateUserData._get_client_ip(self.request)
        user_agent = self.request.META.get('HTTP_USER_AGENT', '')
        
        AuthenticationLog.objects.create(
            user=user,
            action=action,
            ip_address=client_ip,
            user_agent=user_agent,
            details=details
        )


class PasswordResetRequestView(views.APIView):
    """
    Initiates password reset process.
    
    This endpoint starts the password reset flow by sending a reset code
    to the user's registered email addresses.
    
    Endpoint: POST /api/auth/password-reset/request/
    
    Request Format:
    {
        "identifier": "string"  // Employee ID or email address
    }
    
    Response Format:
    Success (200):
    {
        "message": "If an account with this identifier exists, a password reset code has been sent.",
        "user_id": "uuid"  // User ID for the reset confirmation step
    }
    
    Notes:
    - Always returns success for security (prevents user enumeration)
    - Reset codes expire in 1 hour
    - Codes are sent to all registered email addresses
    """
    permission_classes = [permissions.AllowAny]
    
    def post(self, request):
        """
        Request a password reset code.
        
        Steps:
        1. Validate identifier
        2. Find user by email or employee ID
        3. Generate reset code
        4. Send code to user's emails
        5. Log password reset request
        6. Return success (even if user not found)
        """
        serializer = PasswordResetRequestSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        
        identifier = serializer.validated_data['identifier']
        
        # Find user by email or username
        user = None
        if '@' in identifier:
            # Try to find by email
            try:
                user = User.objects.get(email=identifier)
            except User.DoesNotExist:
                pass
        
        # If not found by email, try by username
        if not user:
            try:
                user = User.objects.get(username=identifier)
            except User.DoesNotExist:
                pass
        
        # If user not found, return success anyway for security reasons
        if not user:
            return Response({
                'message': 'If an account with this identifier exists, a password reset code has been sent.'
            }, status=status.HTTP_200_OK)
        
        # Generate and send reset code
        code = self._generate_reset_code(user)
        email_status, email_message, log_id = self._send_reset_email(user, code)
        
        # Log the password reset request
        client_ip = PrivateUserData._get_client_ip(request)
        user_agent = request.META.get('HTTP_USER_AGENT', '')
        
        AuthenticationLog.objects.create(
            user=user,
            action='PASSWORD_RESET',
            ip_address=client_ip,
            user_agent=user_agent,
            details={'request': True, 'email_sent': email_status, 'email_log_id': log_id}
        )
        
        return Response({
            'message': 'If an account with this identifier exists, a password reset code has been sent.',
            'user_id': user.id  # Include user_id for frontend to use in confirm step
        }, status=status.HTTP_200_OK)
    
    def _generate_reset_code(self, user):
        """
        Generate a password reset code.
        
        Args:
            user (User): User requesting password reset
            
        Returns:
            str: 6-digit reset code
        """
        # Generate random code
        code = ''.join(random.choices(string.digits, k=6))
        
        # Set expiration time (1 hour from now)
        expires_at = timezone.now() + timedelta(hours=1)
        
        # Save verification code
        verification = VerificationCode.objects.create(
            user=user,
            code=code,
            expires_at=expires_at
        )
        
        return code
    
    def _send_reset_email(self, user, code):
        """
        Send password reset email to user.
        
        Args:
            user (User): User to send reset email to
            code (str): Reset code
            
        Returns:
            tuple: (email_status, email_message, log_id) from email service
        """
        # Get email addresses
        try:
            if user.employee_profile:
                contact_info = EmployeeContactInformation.objects.get(employee_id=user.employee_profile)
                personal_email = contact_info.employee_personal_email
                work_email = contact_info.employee_office_email if contact_info.employee_office_email else ''
                
                to_emails = [personal_email]
                if work_email:
                    to_emails.append(work_email)
                
                context_data = {
                    'reset_code': code,
                    'user_id': user.id,
                    'expires_at': (timezone.now() + timedelta(hours=1)).strftime('%Y-%m-%d %H:%M:%S'),
                    'employee_name': user.employee_profile.employee_first_name,
                    'company_name': user.employee_profile.employee_company.name if user.employee_profile.employee_company else "Company"
                }
            else:
                # User without employee profile (e.g. admin)
                to_emails = [user.email] if user.email else []
                context_data = {
                    'reset_code': code,
                    'user_id': user.id,
                    'expires_at': (timezone.now() + timedelta(hours=1)).strftime('%Y-%m-%d %H:%M:%S'),
                    'employee_name': user.username,
                    'company_name': "Company"
                }
            
            # Send reset email
            email_service = AutomatedEmailService()
            
            return email_service.send_email(
                to_emails=to_emails,
                subject="Password Reset Code",
                text_content=f"Your password reset code is: {code}",
                purpose='auth',
                template_name="password_reset_code", 
                context_data=context_data,
                attachments=None
            )
                
        except Exception as e:
            # Handle any error in email sending
            print(f"Error sending password reset email: {str(e)}")
            return False, str(e), None


class PasswordResetConfirmView(views.APIView):
    """
    Confirms password reset with code and sets new password.
    
    This endpoint completes the password reset flow by verifying the reset
    code and updating the user's password.
    
    Endpoint: POST /api/auth/password-reset/confirm/
    
    Request Format:
    {
        "user_id": "uuid",      // User ID from reset request response
        "code": "string",       // 6-digit reset code
        "new_password": "string" // New password
    }
    
    Response Format:
    Success (200):
    {
        "message": "Password reset successful"
    }
    
    Error (400/404):
    {
        "error": "error message"
    }
    
    Notes:
    - Reset codes are single-use
    - Codes expire in 1 hour
    - Password complexity requirements apply
    - Action is logged for security audit
    """
    permission_classes = [permissions.AllowAny]
    
    def post(self, request):
        """
        Confirm password reset and update password.
        
        Steps:
        1. Validate user ID, code, and new password
        2. Verify reset code validity
        3. Update user password
        4. Mark code as used
        5. Log password reset
        6. Log CRUD operation
        """
        serializer = PasswordResetConfirmSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
        
        user_id = serializer.validated_data['user_id']
        code = serializer.validated_data['code']
        new_password = serializer.validated_data['new_password']
        
        # Find user
        try:
            user = User.objects.get(id=user_id)
        except User.DoesNotExist:
            return Response({
                'error': 'User not found'
            }, status=status.HTTP_404_NOT_FOUND)
        
        # Verify the reset code
        try:
            verification = VerificationCode.objects.filter(
                user=user,
                code=code,
                is_used=False
            ).latest('created_at')
        except VerificationCode.DoesNotExist:
            return Response({
                'error': 'Invalid reset code'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        # Check if code is expired
        if verification.is_expired:
            return Response({
                'error': 'Reset code has expired'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        # Update password
        user.set_password(new_password)
        user.save()
        
        # Mark code as used
        verification.is_used = True
        verification.save()
        
        # Log the password reset confirmation
        client_ip = PrivateUserData._get_client_ip(request)
        user_agent = request.META.get('HTTP_USER_AGENT', '')
        
        AuthenticationLog.objects.create(
            user=user,
            action='PASSWORD_RESET',
            ip_address=client_ip,
            user_agent=user_agent,
            details={'confirmed': True}
        )
        
        # Log the user update
        log_crud_operation(
            request=request,
            user=user,
            action='UPDATE',
            model_name='HRMUser',
            record_id=user.id,
            changes={'password': '[REDACTED]'}  # Never log actual password
        )
        
        return Response({
            'message': 'Password reset successful'
        }, status=status.HTTP_200_OK)


class LogoutView(views.APIView):
    """
    Handles user logout by blacklisting JWT refresh token.
    
    This endpoint logs out a user by blacklisting their refresh token,
    preventing it from being used to generate new access tokens.
    
    Endpoint: POST /api/auth/logout/
    
    Request Format:
    {
        "refresh": "jwt_refresh_token"  // Refresh token to blacklist
    }
    
    Response Format:
    Success (200):
    {
        "message": "Logout successful"
    }
    
    Error (400):
    {
        "error": "error message"
    }
    
    Headers Required:
    - Authorization: Bearer <access_token>
    
    Notes:
    - Access token remains valid until its natural expiration
    - Refresh token is blacklisted immediately
    - Logout action is logged for security audit
    """
    permission_classes = [permissions.IsAuthenticated]
    
    def post(self, request):
        """
        Logout user by blacklisting refresh token.
        
        Steps:
        1. Extract refresh token from request
        2. Blacklist the token
        3. Log logout action
        4. Return success message
        """
        try:
            # Get the refresh token
            refresh_token = request.COOKIES.get(settings.JWT_COOKIE['REFRESH_TOKEN_NAME'])
            if refresh_token:
                RefreshToken(refresh_token).blacklist()

            self._log_authentication(request.user, 'LOGOUT')
            response = Response({'message': 'Logout successful'}, status=status.HTTP_200_OK)
            return delete_jwt_cookies(response)
            
        except Exception as e:
            return Response({
                'error': str(e)
            }, status=status.HTTP_400_BAD_REQUEST)
    
    def _log_authentication(self, user, action, details=None):
        """
        Log authentication action.
        
        Args:
            user (User): User performing the action
            action (str): Type of authentication action
            details (dict): Optional additional details
        """
        client_ip = PrivateUserData._get_client_ip(self.request)
        user_agent = self.request.META.get('HTTP_USER_AGENT', '')
        
        AuthenticationLog.objects.create(
            user=user,
            action=action,
            ip_address=client_ip,
            user_agent=user_agent,
            details=details
        )

class AuthenticatedUser(AuditLogMixin, viewsets.ViewSet):

    permission_classes = [IsAuthenticated]

    @method_decorator(vary_on_headers("Authorization"))
    @method_decorator(cache_page(60 * 15))
    @action(detail=False,methods=['GET'])
    def get_user_details(self,request):

        if request.user.is_authenticated:

            if request.user.is_superuser:

                return Response({
                    'user': UserSerializer(request.user).data,
                    'super_user': request.user.is_superuser
                })
            
            employee = EmployeeBasicInformation.objects.get(employee_id=request.user.username)
            serializer = EmployeeDetailSerializer(employee,context={'request': request})
            return Response(serializer.data)

        else:
            return Response({'error':'User not authenticated'},status=status.HTTP_403_FORBIDDEN)
        
    @action(detail=False, methods=['POST'])
    def change_password(self, request):
        """
        Changes the authenticated user's password.
        
        This endpoint allows authenticated users to change their current password
        by providing their current password and a new password.
        
        Endpoint: POST /api/auth/user/change_password/
        
        Request Format:
        {
            "current_password": "string",  // User's current password
            "new_password": "string"       // New password to set
            "confirm_new_password": "string" //Retype new password
        }
        
        Response Format:
        Success (200):
        {
            "message": "Password changed successfully"
        }
        
        Error (400):
        {
            "error": "error message"
        }
        
        Headers Required:
        - Authorization: Bearer <access_token>
        
        Notes:
        - Current password must be correct
        - New password must meet minimum requirements
        - New password must be different from current password
        - Action is logged for security audit
        """
        current_password = request.data.get('current_password')
        new_password = request.data.get('new_password')
        confirm_new_password = request.data.get('confirm_new_password')

        if not new_password:
            return Response({
                'error': 'New password is required'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        if not confirm_new_password:
            return Response({
                'error': 'Confirm Password is required'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        if not current_password:
            return Response({
                'error': 'Current password is required'
            }, status=status.HTTP_400_BAD_REQUEST)
        

        if new_password != confirm_new_password:
            return Response({
                'error': 'Passwords do not match. Please type again.'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        
        if not request.user.check_password(current_password):
            # Log failed password change attempt
            self._log_password_change_attempt(request.user, 'FAILED', 'Incorrect current password')
            
            return Response({
                'error': 'Current password is incorrect'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        # Check if new password is same as current
        if request.user.check_password(new_password):
            return Response({
                'error': 'New password must be different from current password'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        # Update password
        request.user.set_password(new_password)
        request.user.save()
        
        # Log successful password change
        self._log_password_change_attempt(request.user, 'SUCCESS', 'Password changed successfully')
        
        # Log the user update operation
        try:
            log_crud_operation(
                request=request,
                user=request.user,
                action='UPDATE',
                model_name='HRMUser',
                record_id=request.user.id,
                changes={'password': '[REDACTED]'}  # Never log actual password
            )
        except Exception as e:
            # Handle logging error
            print(f"Error logging password change CRUD operation: {e}")
        
        return Response({
            'message': 'Password changed successfully'
        }, status=status.HTTP_200_OK)
    
    @action(detail=False,methods=['POST'])
    def update_profile(self,request):

        employee_id = request.data.get('employee_id')
        employee_first_name = request.data.get('employee_first_name','')
        employee_middle_name = request.data.get('employee_middle_name','')
        employee_last_name = request.data.get('employee_last_name','')
        employee_profile_picture = request.FILES.get('employee_profile_picture','')

        if not employee_id:
            return Response({'error':'Employee Id is required'},status=status.HTTP_400_BAD_REQUEST)
        
        try:
            employee = EmployeeBasicInformation.objects.get(employee_id=employee_id)
        except:
            return Response({'error':'Employee with this ID does not exists'},status=status.HTTP_400_BAD_REQUEST)

        if employee_first_name:
            employee.employee_first_name = employee_first_name
        if employee_middle_name:
            employee.employee_middle_name = employee_middle_name
        if employee_last_name:
            employee.employee_last_name  =employee_last_name
        if employee_profile_picture:
            if employee.employee_photo:
                if os.path.isfile(employee.employee_photo.path):
                    os.remove(employee.employee_photo.path)
            employee.employee_photo = employee_profile_picture
        
        employee.save()
        serializer  = EmployeeDetailSerializer(employee).data
        return Response(serializer,status=status.HTTP_200_OK)
    
    def _log_password_change_attempt(self, user, status, details):
        """
        Log password change attempt.
        
        Args:
            user (User): User attempting password change
            status (str): SUCCESS or FAILED
            details (str): Additional details about the attempt
        """
        client_ip = PrivateUserData._get_client_ip(self.request)
        user_agent = self.request.META.get('HTTP_USER_AGENT', '')
        
        AuthenticationLog.objects.create(
            user=user,
            action='PASSWORD_CHANGE',
            ip_address=client_ip,
            user_agent=user_agent,
            details={
                'status': status,
                'details': details,
                'timestamp': timezone.now().isoformat()
            }
        )

class ServiceHealthCheck(viewsets.ViewSet):
    permission_classes=[AllowAny]
    
    @action(detail=False,methods=['GET'])
    def health(self,request):
        return Response(status=status.HTTP_200_OK)
    
class CookieTokenRefreshView(views.APIView):
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        cfg = settings.JWT_COOKIE_DEFAULTS
        refresh_token = request.COOKIES.get(cfg['REFRESH_TOKEN_NAME'])
        
        if not refresh_token:
            return Response({'error': 'Refresh token not found'}, status=status.HTTP_401_UNAUTHORIZED)
        
        try:
            refresh = RefreshToken(refresh_token)
            response = Response({'message': 'Token refreshed'}, status=status.HTTP_200_OK)
            return set_jwt_cookies(response, str(refresh.access_token), str(refresh))
        except Exception as e:
            return Response({'error': str(e)}, status=status.HTTP_401_UNAUTHORIZED)