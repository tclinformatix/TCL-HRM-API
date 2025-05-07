from django.shortcuts import render
from rest_framework import status, views, permissions
from rest_framework.response import Response
from rest_framework_simplejwt.tokens import RefreshToken
from django.contrib.auth import get_user_model, authenticate
from django.utils import timezone
from django.conf import settings
from datetime import timedelta
import random
import string

from .serializers import SignupSerializer, LoginSerializer, VerifyEmailSerializer, UserSerializer, PasswordChangeSerializer
from .models import VerificationCode, AuthenticationLog
from employee.models import EmployeeBasicInformation,EmployeeContactInformation
from utils.services.email.automated_email_service import AutomatedEmailService
from system_manager.utils import PrivateUserData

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
            
            # Generate tokens
            refresh = RefreshToken.for_user(user)
            
            return Response({
                'refresh': str(refresh),
                'access': str(refresh.access_token),
                'message': 'Email verified successfully.'
            }, status=status.HTTP_200_OK)
        
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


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