import random
import string

from django.shortcuts import render
from rest_framework import status, views, permissions
from rest_framework.response import Response
from rest_framework_simplejwt.tokens import RefreshToken
from django.contrib.auth import get_user_model, authenticate
from django.utils import timezone
from django.conf import settings
from datetime import timedelta

from .serializers import PasswordResetRequestSerializer, SignupSerializer, LoginSerializer, VerifyEmailSerializer, UserSerializer, PasswordChangeSerializer,PasswordResetConfirmSerializer
from .models import VerificationCode, AuthenticationLog
from employee.models import EmployeeBasicInformation,EmployeeContactInformation
from utils.services.email.automated_email_service import AutomatedEmailService
from system_manager.utils import PrivateUserData
from utils.crud_logging import log_crud_operation

User=get_user_model()

class SignupView(views.APIView):
    """
    Handles user signup and email verification.
    """
    permission_classes = [permissions.AllowAny]

    def post(self, request):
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
            
            return Response({
                'user_id': user.id,
                'message': 'Account created. Please verify your email.'
            }, status=status.HTTP_201_CREATED)
        
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    def _send_verification_code(self, user):
        """Generate and send verification code"""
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
            work_email = contact_info.employee_office_email
            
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
        """Log authentication action"""
        client_ip = PrivateUserData._get_client_ip(self.request)
        user_agent = self.request.META.get('HTTP_USER_AGENT', '')
        
        AuthenticationLog.objects.create(
            user=user,
            action=action,
            ip_address=client_ip,
            user_agent=user_agent
        )
class VerifyEmailView(views.APIView):
    permission_classes = [permissions.AllowAny]
    
    def post(self, request):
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
            
            return Response({
                'refresh': str(refresh),
                'access': str(refresh.access_token),
                'message': 'Email verified successfully.'
            }, status=status.HTTP_200_OK)
        
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

class ResendVerificationView(views.APIView):
    """
    View to resend verification code
    """
    permission_classes = [permissions.AllowAny]
    
    def post(self, request):
        """
        Resend verification code to user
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
    permission_classes = [permissions.AllowAny]
    
    def post(self, request):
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
            if not user.is_verified:
                # Regenerate verification code
                self._send_verification_code(user)
                
                return Response({
                    'error': 'Email not verified',
                    'user_id': user.id,
                    'message': 'Please verify your email. A new verification code has been sent.'
                }, status=status.HTTP_401_UNAUTHORIZED)
            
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
            
            return Response({
                'refresh': str(refresh),
                'access': str(refresh.access_token),
                'user': UserSerializer(user).data
            }, status=status.HTTP_200_OK)
        
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)
    
    def _send_verification_code(self, user):
        """Generate and send verification code"""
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
            work_email = contact_info.employee_office_email
            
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
        """Log authentication action"""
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
    View to request a password reset
    """
    permission_classes = [permissions.AllowAny]
    
    def post(self, request):
        """
        Request a password reset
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
        Generate a password reset code and save it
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
        Send password reset email to user
        """
        # Get email addresses
        try:
            if user.employee_profile:
                contact_info = EmployeeContactInformation.objects.get(employee_id=user.employee_profile)
                personal_email = contact_info.employee_personal_email
                work_email = contact_info.employee_office_email
                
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
                to_emails = [user.email]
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
    View to confirm password reset with code and set new password
    """
    permission_classes = [permissions.AllowAny]
    
    def post(self, request):
        """
        Confirm password reset and set new password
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
    View to handle user logout
    """
    permission_classes = [permissions.IsAuthenticated]
    
    def post(self, request):
        """
        Logout user by blacklisting their refresh token
        """
        try:
            # Get the refresh token
            refresh_token = request.data.get('refresh')
            if not refresh_token:
                return Response({
                    'error': 'Refresh token is required'
                }, status=status.HTTP_400_BAD_REQUEST)
            
            # Blacklist the token
            token = RefreshToken(refresh_token)
            token.blacklist()
            
            # Log the logout
            self._log_authentication(request.user, 'LOGOUT')
            
            return Response({
                'message': 'Logout successful'
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response({
                'error': str(e)
            }, status=status.HTTP_400_BAD_REQUEST)
    
    def _log_authentication(self, user, action, details=None):
        """Log authentication action"""
        client_ip = PrivateUserData._get_client_ip(self.request)
        user_agent = self.request.META.get('HTTP_USER_AGENT', '')
        
        AuthenticationLog.objects.create(
            user=user,
            action=action,
            ip_address=client_ip,
            user_agent=user_agent,
            details=details
        )