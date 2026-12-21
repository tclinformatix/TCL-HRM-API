import os
from rest_framework.decorators import action,api_view,permission_classes
from rest_framework import status, views, permissions
from rest_framework.response import Response
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.serializers import TokenRefreshSerializer
from rest_framework_simplejwt.tokens import RefreshToken
from django.contrib.auth import get_user_model, authenticate
from django.contrib.auth.hashers import make_password
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from datetime import timedelta
from django.utils import timezone
from rest_framework import viewsets
from .serializers import (PasswordResetRequestSerializer, SignupSerializer, LoginSerializer, VerifyEmailSerializer,
                          UserSerializer,PasswordResetConfirmSerializer,
                          UserDetailsSerializer)
from .models import VerificationCode, AuthenticationLog
from .session_security import (
    SID_CLAIM, auth_limit, bump_auth_version, clear_limit, clear_refresh_cookie,
    consume_code, cookie_request_is_same_origin, generate_code, invalidate_user_caches,
    issue_password_change_token, issue_tokens, limit_reached, rate_limit_exceeded,
    refresh_cookie_name, refresh_token_from_request, remember_rotation, revoke_session,
    rotation_successor, set_refresh_cookie,
    token_payload, token_rejection_reason, too_many_requests,
)
from employee.models import EmployeeContactInformation
from utils.services.email.automated_email_service import AutomatedEmailService
from system_manager.tasks import send_email
from system_manager.utils.private_user_data import PrivateUserData
from utils.crud_logging import log_crud_operation
from business_company.utils_audit import AuditLogMixin
from rest_framework.permissions import IsAuthenticated,AllowAny
from employee.models import EmployeeBasicInformation
from .employee_access import has_access_q
from employee.serializers import EmployeeDetailSerializer
from notification.utils.service import notification_service
from notification.utils.devices import (
    deactivate_for_sessions, device_payload, has_push_target, move_session, register_device,
    touch_session,
)
import logging
from django.conf import settings
from sync_provider.session_events import notify_erp_session_revoked
from utils.storage_helpers import delete_field_file, field_file_exists

logger = logging.getLogger(__name__)

User=get_user_model()

INVALID_CODE_MESSAGE = 'Invalid or expired verification code'
INACTIVE_ACCOUNT_MESSAGE = 'Your Account is no longer Active. Please contact IT'


def find_user_by_identifier(identifier):
    """The account an employee ID, username or email address refers to, or None."""
    identifier = (identifier or '').strip()
    if not identifier:
        return None
    user = None
    if '@' in identifier:
        user = User.objects.filter(email__iexact=identifier).first()
    return user or User.objects.filter(username=identifier).first()


def employee_is_active(user):
    """Superusers pass; everyone else needs an employee record that still has access."""
    if user.is_superuser:
        return True
    return (
        EmployeeBasicInformation.objects
        .filter(has_access_q(), employee_id=user.username)
        .exists()
    )


def _client_ip(request):
    return PrivateUserData._get_client_ip(request)


def send_verification_code(user, subject="Email Verification for new Signup"):
    """
    Email a fresh signup verification code to the employee's addresses.

    Returns (email_status, message). Any earlier unused code stops working.
    """
    code = generate_code(user, VerificationCode.PURPOSE_VERIFY)
    expires_at = timezone.now() + timedelta(hours=1)

    try:
        contact_info = EmployeeContactInformation.objects.get(employee_id=user.employee_profile)
    except EmployeeContactInformation.DoesNotExist:
        logger.warning("Contact information not found for employee %s", user.employee_profile)
        return False, f"Contact information not found for employee {user.employee_profile}"

    personal_email = contact_info.employee_personal_email
    work_email = contact_info.employee_office_email if contact_info.employee_office_email else ''

    context_data = {
        'verification_code': code,
        'user_id': user.id,
        'expires_at': expires_at.strftime('%Y-%m-%d %H:%M:%S'),
        'employee_name': contact_info.employee_id.employee_full_name(),
        'company_name': contact_info.employee_id.employee_company.name,
    }

    email_service = AutomatedEmailService()
    email_status, email_message, log_id = email_service.send_email(
        to_emails=[personal_email, work_email],
        subject=subject,
        text_content=f"Please verify your email using the code given below:",
        purpose='auth',
        template_name="signup_verification_code",
        context_data=context_data,
        attachments=None
    )
    return email_status, email_message


def _login_response(user, status_code=status.HTTP_200_OK, extra=None, request=None, old_sid=None):
    """
    Tokens for a new login: access in the body, refresh in the HttpOnly cookie.

    A client may send its Firebase Installation ID with the request (`fid`,
    `device_type`, `device_id`, `device_name`, `app_version`); it is recorded
    under the new login's session. `old_sid` is the session this login
    replaces for the same client (password change): its device carries over.
    """
    # A new login starts from the current grants, not whatever was cached for
    # the user's previous session.
    invalidate_user_caches(user)
    refresh = issue_tokens(user)
    sid = refresh.get(SID_CLAIM)
    device = device_payload(request.data) if request is not None else {}
    if has_push_target(device):
        register_device(user, sid, **device)
    elif old_sid:
        move_session(old_sid, sid)
    body = {'user': UserSerializer(user).data, 'super_user': user.is_superuser}
    body.update(extra or {})
    response = Response(token_payload(refresh, body), status=status_code)
    set_refresh_cookie(response, refresh)
    return response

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
        """Generate and email a verification code; returns (email_status, message)."""
        return send_verification_code(user)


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
    as verified and JWT tokens are returned.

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
        6. Return JWT tokens for immediate login
        """
        limit, window = auth_limit('code_ip')
        if rate_limit_exceeded('code_ip', _client_ip(request), limit, window):
            return too_many_requests()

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

            # Wrong guesses count against the code, which is burnt after a few,
            # so the six digits cannot be walked through.
            if not consume_code(user, code, VerificationCode.PURPOSE_VERIFY):
                return Response({
                    'error': INVALID_CODE_MESSAGE
                }, status=status.HTTP_400_BAD_REQUEST)

            # Update user as verified
            user.is_verified = True
            user.save(update_fields=['is_verified'])

            # Log the verification action
            AuthenticationLog.objects.create(
                user=user,
                action='VERIFICATION',
                ip_address=_client_ip(request),
                user_agent=request.META.get('HTTP_USER_AGENT', '')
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
                logger.warning("Error logging user update CRUD operation: %s", e)

            return _login_response(user, extra={'message': 'Email verified successfully.'}, request=request)

        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)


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

        limit, window = auth_limit('email_ip')
        per_user, per_user_window = auth_limit('email_identifier')
        if (rate_limit_exceeded('email_ip', _client_ip(request), limit, window)
                or rate_limit_exceeded('email_identifier', f"verify:{user_id}", per_user, per_user_window)):
            return too_many_requests()

        # Find the user
        try:
            user = User.objects.get(id=user_id)
        except (User.DoesNotExist, DjangoValidationError, ValueError):
            return Response({
                'error': 'User not found'
            }, status=status.HTTP_404_NOT_FOUND)

        # Check if user is already verified
        if user.is_verified:
            return Response({
                'error': 'User is already verified'
            }, status=status.HTTP_400_BAD_REQUEST)

        # Create a new verification code (earlier ones stop working)
        email_sent, message = LoginView()._send_verification_code(user)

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
    Successful authentication returns JWT tokens for API access.

    Endpoint: POST /api/auth/login/

    Request Format:
    {
        "identifier": "string",  // Employee ID or email address
        "password": "string"     // User password
    }

    Response Format:
    Success (200):
    {
        "refresh": "jwt_refresh_token",
        "access": "jwt_access_token",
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
        7. Return tokens and user data
        """
        serializer = LoginSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        identifier = serializer.validated_data['identifier'].strip()
        password = serializer.validated_data['password']

        ip_limit, ip_window = auth_limit('login_ip')
        if rate_limit_exceeded('login_ip', _client_ip(request), ip_limit, ip_window):
            self._log_authentication(None, 'LOGIN_THROTTLED', {'identifier': identifier, 'reason': 'ip'})
            return too_many_requests()

        failure_limit, failure_window = auth_limit('login_failures')
        if limit_reached('login_failures', identifier, failure_limit):
            self._log_authentication(None, 'LOGIN_THROTTLED', {'identifier': identifier, 'reason': 'lockout'})
            return too_many_requests(
                'Too many failed sign-in attempts. Please wait 15 minutes and try again.'
            )

        # The password is checked before anything about the account is revealed.
        # An unknown identifier, a wrong password and a deactivated login all get
        # the same answer, and an unknown identifier still pays for one hash so
        # the response time does not give it away.
        account = find_user_by_identifier(identifier)
        user = None
        if account is None:
            make_password(password)
        else:
            user = authenticate(request=request, username=account.username, password=password)

        if not user:
            rate_limit_exceeded('login_failures', identifier, failure_limit, failure_window)
            self._log_authentication(None, 'LOGIN_FAILED', {'identifier': identifier})
            return Response({
                'error': 'Invalid credentials'
            }, status=status.HTTP_401_UNAUTHORIZED)

        clear_limit('login_failures', identifier)

        # Check if user is verified
        if not user.is_verified and not user.is_superuser:
            # Regenerate verification code
            self._send_verification_code(user)

            return Response({
                'error': 'Email not verified',
                'user_id': user.id,
                'message': 'Please verify your email. A new verification code has been sent to your personal and work email accounts.'
            }, status=status.HTTP_401_UNAUTHORIZED)

        if user.is_blocked or not employee_is_active(user):
            return Response({'error': INACTIVE_ACCOUNT_MESSAGE}, status=status.HTTP_403_FORBIDDEN)

        # Update last login
        user.last_login = timezone.now()
        user.save(update_fields=['last_login'])

        if user.must_change_password:
            # Still on the default password. The token this returns works only
            # on change-password, and there is no refresh token.
            self._log_authentication(user, 'LOGIN', {'password_change_required': True})
            change_token = issue_password_change_token(user)
            # Held, switched off, until the password is changed; change-password
            # then carries it over to the real session.
            register_device(user, change_token.get(SID_CLAIM), active=False,
                            **device_payload(request.data))
            return Response({
                'password_change_required': True,
                'access': str(change_token),
                'user': UserSerializer(user).data,
                'super_user': user.is_superuser,
                'message': 'Please set a new password to continue.',
            }, status=status.HTTP_200_OK)

        # Log successful login
        self._log_authentication(user, 'LOGIN')
        return _login_response(user, request=request)

    def _send_verification_code(self, user):
        """Generate and email a verification code; returns (email_status, message)."""
        return send_verification_code(user, subject="Email Re-verification for your account")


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
        "message": "If an account with this identifier exists, a password reset code has been sent."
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

        limit, window = auth_limit('email_ip')
        per_identifier, per_identifier_window = auth_limit('email_identifier')
        if (rate_limit_exceeded('email_ip', _client_ip(request), limit, window)
                or rate_limit_exceeded('email_identifier', f"reset:{identifier}", per_identifier, per_identifier_window)):
            return too_many_requests()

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

        # Identical to the unknown-account answer above. The confirm step takes
        # the identifier again, so nothing here needs to reveal the account.
        return Response({
            'message': 'If an account with this identifier exists, a password reset code has been sent.'
        }, status=status.HTTP_200_OK)

    def _generate_reset_code(self, user):
        """A fresh 6-digit reset code; earlier reset codes stop working."""
        return generate_code(user, VerificationCode.PURPOSE_RESET)

    def _send_reset_email(self, user, code):
        """
        Queue the password reset email for the user.

        Sent through the same Celery task leave notifications use, so the
        request does not wait on SMTP.

        Args:
            user (User): User to send reset email to
            code (str): Reset code

        Returns:
            tuple: (queued, message, log_id). log_id is always None: the email
            log is written by the worker once the email actually goes out.
        """
        try:
            expires_at = (timezone.now() + timedelta(hours=1)).strftime('%Y-%m-%d %H:%M:%S')
            if user.employee_profile:
                employee = user.employee_profile
                contact_info = EmployeeContactInformation.objects.get(employee_id=employee)
                personal_email = contact_info.employee_personal_email
                work_email = contact_info.employee_office_email if contact_info.employee_office_email else ''

                to_emails = [personal_email]
                if work_email:
                    to_emails.append(work_email)

                employee_id = employee.employee_id
                context_data = {
                    'reset_code': code,
                    'user_id': user.id,
                    'employee_id': employee_id,
                    'expires_at': expires_at,
                    'employee_name': employee.employee_full_name(),
                    'company_name': employee.employee_company.name if employee.employee_company else "Company"
                }
            else:
                # User without employee profile (e.g. admin)
                to_emails = [user.email] if user.email else []
                employee_id = user.username
                context_data = {
                    'reset_code': code,
                    'user_id': user.id,
                    'employee_id': employee_id,
                    'expires_at': expires_at,
                    'employee_name': user.username,
                    'company_name': "Company"
                }

            if not to_emails:
                return False, "No email address found", None

            send_email.delay(
                to_emails=to_emails,
                subject=f"Password Reset Code - {employee_id}",
                template_name="password_reset_code",
                context_data=context_data,
                purpose='auth'
            )
            return True, "Email queued", None

        except Exception as e:
            # Handle any error in queueing the email
            logger.error("Error queueing password reset email: %s", e)
            return False, str(e), None


class PasswordResetConfirmView(views.APIView):
    """
    Confirms password reset with code and sets new password.

    This endpoint completes the password reset flow by verifying the reset
    code and updating the user's password.

    Endpoint: POST /api/auth/password-reset/confirm/

    Request Format:
    {
        "identifier": "string", // Employee ID or email, as typed in the request step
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
        limit, window = auth_limit('code_ip')
        if rate_limit_exceeded('code_ip', _client_ip(request), limit, window):
            return too_many_requests()

        serializer = PasswordResetConfirmSerializer(data=request.data)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        code = serializer.validated_data['code']
        new_password = serializer.validated_data['new_password']

        identifier = serializer.validated_data.get('identifier')
        if identifier:
            user = find_user_by_identifier(identifier)
        else:
            user = User.objects.filter(id=serializer.validated_data['user_id']).first()

        # An unknown account and a wrong code get the same answer. Wrong guesses
        # count against the code, which is burnt after a few.
        if user is None or not consume_code(user, code, VerificationCode.PURPOSE_RESET):
            return Response({
                'error': 'Invalid or expired reset code'
            }, status=status.HTTP_400_BAD_REQUEST)

        # Update password. The user chose it, so it is no longer a default one.
        user.set_password(new_password)
        user.must_change_password = False
        user.save(update_fields=['password', 'must_change_password'])
        # Whoever knew the old password is signed out everywhere.
        bump_auth_version(user)

        # Log the password reset confirmation
        AuthenticationLog.objects.create(
            user=user,
            action='PASSWORD_RESET',
            ip_address=_client_ip(request),
            user_agent=request.META.get('HTTP_USER_AGENT', ''),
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
    Handles user logout by revoking the login's session.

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
    - The access and refresh tokens of this login stop working immediately
    - The refresh token may come from the HttpOnly cookie instead of the body
    - Logout action is logged for security audit
    """
    # A logged-in caller, or — when the access token has already lapsed — just
    # the HttpOnly refresh cookie, so logging out never leaves a live refresh
    # token behind in the browser.
    permission_classes = [permissions.AllowAny]

    def post(self, request):
        """
        End this login.

        The login's session id (``sid``, shared by its access and refresh
        tokens) is put on the denylist, so both stop working at once — here and,
        through the session-revoked call, in ERP. The refresh token is also
        blacklisted when one is sent (cookie or body), provided it belongs to
        the caller; someone else's token is ignored rather than revoked.
        """
        user = request.user if request.user and request.user.is_authenticated else None
        cookie_refresh = request.COOKIES.get(refresh_cookie_name())

        if user is None:
            if not cookie_refresh:
                return Response({'detail': 'Authentication credentials were not provided.'},
                                status=status.HTTP_401_UNAUTHORIZED)
            if not cookie_request_is_same_origin(request):
                return Response({'detail': 'Cross-site logout refused.', 'code': 'csrf'},
                                status=status.HTTP_403_FORBIDDEN)

        sids = set()
        access_token = request.auth
        if access_token is not None and access_token.get(SID_CLAIM):
            sids.add(access_token.get(SID_CLAIM))

        raw_refresh = cookie_refresh if user is None else refresh_token_from_request(request)
        if raw_refresh:
            try:
                refresh = RefreshToken(raw_refresh)
                if user is None:
                    user = User.objects.filter(pk=refresh.get('user_id')).first()
                if user is not None and str(refresh.get('user_id')) == str(user.pk):
                    refresh.blacklist()
                    if refresh.get(SID_CLAIM):
                        sids.add(refresh.get(SID_CLAIM))
            except TokenError:
                # Already expired or blacklisted: nothing left to revoke.
                pass

        if user is None:
            response = Response({'message': 'Logout successful'}, status=status.HTTP_200_OK)
            clear_refresh_cookie(response)
            return response

        for sid in sids:
            revoke_session(sid)
            notify_erp_session_revoked(sid)
        # This device stops receiving the account's push notifications.
        deactivate_for_sessions(sids)
        # The next login rebuilds the user's permissions from scratch.
        invalidate_user_caches(user)

        self._log_authentication(user, 'LOGOUT')

        response = Response({
            'message': 'Logout successful'
        }, status=status.HTTP_200_OK)
        clear_refresh_cookie(response)
        return response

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

    @action(detail=False,methods=['GET'])
    def get_user_details(self,request):

        if request.user.is_authenticated:

            if request.user.is_superuser:

                return Response({
                    'user': UserSerializer(request.user).data,
                    'super_user': request.user.is_superuser
                })

            # select_related because the serializer reads the company, the
            # department and the designation by name: without it this is four
            # queries for one profile, on an endpoint every page load hits.
            employee = (
                EmployeeBasicInformation.objects
                .select_related(
                    'employee_company', 'employee_department', 'employee_designation'
                )
                .get(employee_id=request.user.username)
            )
            serializer = UserDetailsSerializer(employee,context={'request': request})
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

        try:
            validate_password(new_password, user=request.user)
        except DjangoValidationError as e:
            return Response({'error': ' '.join(e.messages)}, status=status.HTTP_400_BAD_REQUEST)

        # Update password
        user = request.user
        user.set_password(new_password)
        user.must_change_password = False
        user.save(update_fields=['password', 'must_change_password'])
        # Every other login made with the old password ends; this one continues
        # with the fresh tokens returned below.
        old_sid = request.auth.get(SID_CLAIM) if request.auth is not None else None
        bump_auth_version(user)
        revoke_session(old_sid)
        notify_erp_session_revoked(old_sid)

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
            logger.warning("Error logging password change CRUD operation: %s", e)

        return _login_response(user, extra={'message': 'Password changed successfully'},
                               request=request, old_sid=old_sid)

    @action(detail=False,methods=['POST'])
    def update_profile(self,request):

        employee_id = request.data.get('employee_id')
        employee_first_name = request.data.get('employee_first_name','')
        employee_middle_name = request.data.get('employee_middle_name','')
        employee_last_name = request.data.get('employee_last_name','')
        employee_profile_picture = request.FILES.get('employee_profile_picture','')

        if not employee_id:
            return Response({'error':'Employee Id is required'},status=status.HTTP_400_BAD_REQUEST)

        # This is the "my profile" endpoint. It used to update whichever
        # employee_id was posted, so any user could rename anyone and replace or
        # delete their photo.
        if not request.user.is_superuser and employee_id != request.user.username:
            return Response({'error': 'You can only update your own profile.'},
                            status=status.HTTP_403_FORBIDDEN)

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
                if field_file_exists(employee.employee_photo):
                    delete_field_file(employee.employee_photo)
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

class CookieTokenRefreshView(views.APIView):
    """
    Exchange a refresh token for a new access token (and, with rotation, a new
    refresh token).

    The refresh token comes from the HttpOnly cookie; the body is still read
    while AUTH_ACCEPT_REFRESH_IN_BODY is on, for the frontend that stores it.
    Besides simplejwt's own checks (signature, expiry, blacklist) the login
    must not have been logged out or revoked, and the user must still be
    active, unblocked and employed. The old `TokenRefreshView` checked none of
    these, so a deactivated employee could keep refreshing for a day.
    """
    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):
        limit, window = auth_limit('refresh_ip')
        if rate_limit_exceeded('refresh_ip', _client_ip(request), limit, window):
            return too_many_requests()

        from_cookie = bool(request.COOKIES.get(refresh_cookie_name()))
        if from_cookie and not cookie_request_is_same_origin(request):
            return Response({'detail': 'Cross-site refresh refused.', 'code': 'csrf'},
                            status=status.HTTP_403_FORBIDDEN)

        raw_refresh = refresh_token_from_request(request)
        if not raw_refresh:
            return self._refused('No refresh token.')

        reused = False
        try:
            refresh = RefreshToken(raw_refresh)
        except TokenError:
            # Blacklisted moments ago by a concurrent refresh from another tab?
            refresh = rotation_successor(raw_refresh)
            if refresh is None:
                return self._refused('Token is invalid or expired')
            raw_refresh = str(refresh)
            reused = True

        user = User.objects.filter(pk=refresh.get('user_id')).first()
        reason = 'user_missing' if user is None else token_rejection_reason(user, refresh)
        if reason is None and not employee_is_active(user):
            reason = 'employee_inactive'
        if reason:
            try:
                refresh.blacklist()
            except Exception:
                pass
            return self._refused('Your session has ended. Please sign in again.', reason)

        if reused:
            # Hand out the successor as it is; rotating it again would only
            # start the same race over.
            new_access = str(refresh.access_token)
            new_refresh = raw_refresh
        else:
            serializer = TokenRefreshSerializer(data={'refresh': raw_refresh})
            try:
                serializer.is_valid(raise_exception=True)
            except Exception:
                return self._refused('Token is invalid or expired')

            new_access = serializer.validated_data['access']
            new_refresh = serializer.validated_data.get('refresh', raw_refresh)
            if new_refresh != raw_refresh:
                remember_rotation(refresh, new_refresh)
        device = device_payload(request.data)
        if has_push_target(device):
            # The app's FCM token changed while it stayed logged in.
            register_device(user, refresh.get(SID_CLAIM), **device)
        else:
            # The session is alive, so its device keeps getting pushes.
            touch_session(refresh.get(SID_CLAIM))
        body = {'access': new_access}
        if getattr(settings, 'AUTH_RETURN_REFRESH_IN_BODY', True):
            body['refresh'] = new_refresh
        response = Response(body, status=status.HTTP_200_OK)
        set_refresh_cookie(response, new_refresh)
        return response

    @staticmethod
    def _refused(detail, code='token_not_valid'):
        response = Response({'detail': detail, 'code': code}, status=status.HTTP_401_UNAUTHORIZED)
        clear_refresh_cookie(response)
        return response


class WebSocketTicketView(views.APIView):
    """
    POST /api/auth/ws-ticket/ -> {"ticket": "..."}

    A single-use, one-minute ticket to open the notifications WebSocket with,
    so the JWT itself never appears in a URL (see notification/middleware.py).
    """
    permission_classes = [IsAuthenticated]

    def post(self, request):
        from notification.middleware import issue_ws_ticket
        return Response({'ticket': issue_ws_ticket(request.user, request.auth)})


class ServiceHealthCheck(viewsets.ViewSet):
    permission_classes=[AllowAny]

    @action(detail=False,methods=['GET'])
    def health(self,request):
        return Response(status=status.HTTP_200_OK)