"""
Cross-Backend Service Authentication Module for HRM System

This module provides secure service-to-service authentication capabilities
for the HRM backend, allowing other services (like ERP) to validate JWT tokens
through a dedicated API endpoint with HMAC-based security.

Key Features:
- HMAC-SHA256 signature validation for service requests
- JWT token validation with comprehensive user data response
- Redis caching for performance optimization
- Timestamp-based replay attack prevention
- Service whitelist for authorization control

Security Model:
- Service requests must include X-Service-Name, X-Service-Signature, and X-Timestamp headers
- HMAC signature is generated using: service_name:timestamp:request_body
- Timestamps must be within 5-minute window to prevent replay attacks
- Only whitelisted services are allowed to make requests
"""

import hashlib
import logging
import json
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from django.utils.decorators import method_decorator
from rest_framework import authentication, exceptions, permissions
from rest_framework.views import APIView
from rest_framework.permissions import AllowAny, BasePermission

from authentication.utils.service_signing import ServiceSignatureError, verify_request
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.tokens import AccessToken

from authentication.session_security import (
    PASSWORD_CHANGE_SCOPE, SCOPE_CLAIM, SID_CLAIM, is_session_revoked, token_rejection_reason,
)

# Initialize Django User model
User = get_user_model()

# Configure logging for authentication events
logger = logging.getLogger(__name__)

# request.auth for a request authenticated by ServiceAuthentication.
SERVICE_AUTH = 'service'

TOKEN_VALIDATION_CACHE_TTL = 60


def _employee_is_active(user):
    from authentication.employee_access import has_access_q
    from employee.models import EmployeeBasicInformation
    return (
        EmployeeBasicInformation.objects
        .filter(has_access_q(), employee_id=user.username)
        .exists()
    )


class ServiceAuthMixin:
    """
    Mixin class providing service-to-service authentication functionality
    
    This mixin validates incoming requests from other services using HMAC
    signatures to ensure request authenticity and prevent unauthorized access.
    
    Security Features:
    - HMAC-SHA256 signature validation
    - Timestamp validation with 5-minute window
    - Service whitelist verification
    - Request body integrity checking
    """
    
    def validate_service_request(self, request):
        """
        Validate incoming service-to-service authentication request
        
        This method performs comprehensive validation of service requests including:
        1. Header presence validation
        2. Timestamp validation for replay attack prevention
        3. Service whitelist verification
        4. HMAC signature validation for request integrity
        
        Args:
            request (HttpRequest): Django HTTP request object containing:
                - X-Service-Name: Name of the requesting service
                - X-Service-Signature: HMAC-SHA256 signature
                - X-Timestamp: Unix timestamp of the request
                - Body: JSON payload to be validated
        
        Returns:
            tuple: (is_valid: bool, error_message: str or None)
                - (True, None) if validation passes
                - (False, error_message) if validation fails
        
        Raises:
            Exception: Logs but doesn't re-raise exceptions for security
        """
        try:
            verify_request(request)
            return True, None
        except ServiceSignatureError as e:
            logger.warning(f"Service auth failed: {e}")
            return False, str(e)
        except Exception as e:
            # Log unexpected errors but don't expose internal details
            logger.error(f"Service auth error: {str(e)}", exc_info=True)
            return False, "Authentication service error"


@method_decorator(csrf_exempt, name='dispatch')
@method_decorator(require_http_methods(["POST"]), name='dispatch')
class TokenValidationView(APIView, ServiceAuthMixin):
    """
    API endpoint for validating JWT tokens from other services
    
    This view provides secure token validation services for external systems
    like ERP backends. It validates both the service request authentication
    and the JWT token, returning comprehensive user information.
    
    Endpoint: POST /api/auth/service/validate-token/
    
    Request Headers (Required for service authentication):
        X-Service-Name: Name of requesting service (must be in ALLOWED_SERVICES)
        X-Service-Signature: HMAC-SHA256 signature of request
        X-Timestamp: Unix timestamp of request (max 5 minutes old)
    
    Request Body:
        {
            "token": "jwt_token_string"
        }
    
    Response (Success):
        {
            "valid": true,
            "user_id": 123,
            "username": "john.doe",
            "employee_id": "EMP001",
            "is_admin": false,
            "is_blocked": false,
            "is_verified": true,
            "is_staff": false,
            "is_superuser": false,
            "is_active": true,
            "permissions": ["perm1", "perm2"],
            "groups": ["group1", "group2"]
        }
    
    Response (Error):
        {
            "valid": false,
            "error": "error_description"
        }
    
    Caching:
        - Successful validations are cached for 60 seconds using SHA256(token) as key
        - Cache prevents redundant database queries and JWT validations
        - Cache key format: "token_validation:{sha256_hash}"
    """
    
    permission_classes = [AllowAny]  # Service auth handled by mixin
    
    def post(self, request):
        """
        Handle JWT token validation requests from authenticated services
        
        Process Flow:
        1. Validate service authentication (HMAC signature, timestamp, whitelist)
        2. Extract JWT token from request body
        3. Check cache for previous validation result
        4. Validate JWT token structure and claims
        5. Retrieve user from database and verify status
        6. Build comprehensive user data response
        7. Cache successful validation result
        8. Return user data or error response
        
        Args:
            request (HttpRequest): HTTP POST request containing token to validate
        
        Returns:
            JsonResponse: User data if valid, error message if invalid
        """
        
        # Step 1: Validate service-to-service authentication
        is_valid, error = self.validate_service_request(request)
        if not is_valid:
            logger.warning(f"Token validation failed at service auth: {error}")
            return JsonResponse({'error': error}, status=401)
        
        try:
            # Step 2: Parse request body and extract token
            try:
                data = json.loads(request.body)
                token = data.get('token')
            except json.JSONDecodeError as e:
                logger.warning(f"Token validation failed: Invalid JSON in request body")
                return JsonResponse({
                    'valid': False,
                    'error': 'Invalid JSON format'
                }, status=400)
            
            if not token:
                logger.warning("Token validation failed: No token provided")
                return JsonResponse({
                    'valid': False,
                    'error': 'Token required'
                }, status=400)
            
            # Step 3: Check cache for previous validation result
            # Cache key is SHA256 hash of token for security and uniqueness.
            # A cached answer is still re-checked against the logout denylist,
            # so logging out takes effect at once rather than after the TTL.
            cache_key = f"token_validation:{hashlib.sha256(token.encode()).hexdigest()}"
            cached_result = cache.get(cache_key)

            if cached_result and not is_session_revoked(cached_result.get('sid')):
                logger.debug(f"Token validation cache hit for user: {cached_result.get('username', 'unknown')}")
                return JsonResponse(cached_result)

            # Step 4: Validate JWT token structure and claims.
            # AccessToken also refuses a refresh token (token_type), which the
            # bare jwt.decode used here before accepted as a valid login.
            try:
                payload = AccessToken(token)
            except TokenError as e:
                message = 'Token expired' if 'expired' in str(e).lower() else 'Invalid token'
                logger.info(f"Token validation failed: {message}")
                return JsonResponse({
                    'valid': False,
                    'error': message
                }, status=401)

            user_id = payload.get('user_id')
            if not user_id or payload.get(SCOPE_CLAIM) == PASSWORD_CHANGE_SCOPE:
                logger.warning("Token validation failed: token is not a login token")
                return JsonResponse({
                    'valid': False,
                    'error': 'Invalid token payload'
                }, status=401)

            # Step 5: Retrieve user from database and verify status
            user = (
                User.objects
                .select_related('employee_profile__employee_company', 'employee_profile__employee_working_location')
                .filter(id=user_id)
                .first()
            )
            reason = 'user_missing' if user is None else token_rejection_reason(user, payload)
            if reason is None and not user.is_superuser and not _employee_is_active(user):
                reason = 'employee_inactive'
            if reason:
                logger.warning(f"Token validation refused ({reason}). User ID: {user_id}")
                return JsonResponse({
                    'valid': False,
                    'error': 'User not found or inactive',
                    'code': reason,
                }, status=401)

            # Step 6: Build comprehensive user data response
            # This response contains all necessary user information for ERP system
            user_data = {
                'valid': True,
                'user_id': user.id,
                'username': user.username,
                'email': getattr(user, 'email', ''),  # Safe attribute access
                'employee_id': (
                    user.employee_profile.employee_id 
                    if hasattr(user, 'employee_profile') and user.employee_profile 
                    else None
                ),
                'company_reference_id': (
                    user.employee_profile.employee_company.id 
                    if hasattr(user, 'employee_profile') and user.employee_profile and 
                       hasattr(user.employee_profile, 'employee_company') and user.employee_profile.employee_company 
                    else None
                ),
                'location_reference_id': (
                    user.employee_profile.employee_working_location.id
                    if hasattr(user, 'employee_profile') and user.employee_profile and 
                       hasattr(user.employee_profile, 'employee_working_location') and user.employee_profile.employee_working_location
                    else None
                ),
                'is_admin': getattr(user, 'is_admin', False),
                'is_blocked': getattr(user, 'is_blocked', False),
                'is_verified': getattr(user, 'is_verified', False),
                'is_staff': user.is_staff,
                'is_superuser': user.is_superuser,
                'is_active': user.is_active,
                # The login this token belongs to. ERP keys its caches on it so a
                # new login starts clean and a logout drops them.
                'sid': payload.get(SID_CLAIM),
                'auth_version': user.auth_version,
                # Get user permissions as list of permission codenames
                'permissions': list(user.user_permissions.values_list('codename', flat=True)),
                # Get user groups as list of group names
                'groups': list(user.groups.values_list('name', flat=True))
            }
            
            # Step 7: Cache successful validation result, briefly: a block,
            # deactivation or password change must reach ERP quickly.
            cache.set(cache_key, user_data, TOKEN_VALIDATION_CACHE_TTL)
            
            logger.info(f"Token validation successful for user: {user.username} (ID: {user.id})")
            return JsonResponse(user_data)
            
        except Exception as e:
            # Step 8: Handle unexpected errors
            logger.error(f"Unexpected error during token validation: {str(e)}", exc_info=True)
            return JsonResponse({
                'valid': False,
                'error': 'Token validation service error'
            }, status=500)

class ServiceAuthentication(authentication.BaseAuthentication):
    """
    Authentication backend for service-to-service communication
    
    This validates HMAC-signed requests from other services (like ERP).
    It checks the X-Service-Name, X-Service-Signature, and X-Timestamp headers.
    
    Usage in HRM views:
        class PermissionCheckViewSet(viewsets.ViewSet):
            authentication_classes = [ServiceAuthentication]
            permission_classes = [IsVerifiedService]
    """
    
    def authenticate(self, request):
        """
        Authenticate service request using HMAC signature
        
        Args:
            request: DRF Request object
            
        Returns:
            (None, SERVICE_AUTH): Service authenticated (no user object needed)
            None: Not a service request (let other auth try)
            
        Raises:
            AuthenticationFailed: If service authentication fails
        """
        
        # Check if this is a service request
        service_name = request.META.get('HTTP_X_SERVICE_NAME')
        if not service_name:
            # Not a service request, let other auth methods try. Views that only
            # serve services must pair this class with IsVerifiedService: on its
            # own, returning None here leaves the request anonymous, and an
            # AllowAny view then runs for anyone who simply omits the header.
            return None

        try:
            verify_request(request)
        except ServiceSignatureError as e:
            raise exceptions.AuthenticationFailed(str(e))

        request.service_name = service_name
        logger.debug(f"Service authenticated: {service_name}")
        # No user object for a service; request.auth marks the request as one
        # for `is_service_request`.
        return (None, SERVICE_AUTH)

    def authenticate_header(self, request):
        """
        Return WWW-Authenticate header for 401 responses
        """
        return 'Service realm="api"'

def is_service_request(request):
    return getattr(request, 'auth', None) == SERVICE_AUTH


class IsVerifiedService(BasePermission):
    """
    The caller proved it is a whitelisted sibling service.

    Required on every endpoint that pairs `ServiceAuthentication` with
    `AllowAny`. That pair reads as "service auth is enough", and it is not:
    `ServiceAuthentication.authenticate` returns None for a request carrying no
    `X-Service-Name` -- deliberately, so session and JWT auth can run on the
    same view -- and `AllowAny` then admits it. A request with no headers at
    all therefore passed, and these endpoints answer questions like "what may
    this employee do" and "which locations may they see" about any named user.

    A bad signature was always refused. Sending none at all was not, which is
    the inversion that makes this worth a class of its own rather than a note.
    """

    message = 'This endpoint is only callable by a signed Nexora service.'

    def has_permission(self, request, view):
        return is_service_request(request)


class IsServiceOrAuthenticated(BasePermission):
    """
    A signed service call, or a logged-in user.

    For endpoints both ERP and the frontend call. The view must still decide
    which user a JWT caller may ask about (see `permission_subject`).

    ``permission-check/bulk-check/`` is the case this exists for: the browser
    asks it, with the user's own JWT, before rendering anything gated -- which
    is most of Nexora. A service-only gate 401s that call, the frontend reads
    any non-OK response as "no", and a user with every permission they need is
    shown Access Denied on page after page. Widening it back to "anyone
    authenticated" would instead let any logged-in employee ask about a
    colleague, because the question these endpoints answer is *about a named
    user*. So the subject, not the door, is what the view must narrow for a
    JWT caller -- overwriting it with the authenticated username rather than
    comparing the two, so there is no spelling of the request that asks about
    somebody else.
    """

    def has_permission(self, request, view):
        if is_service_request(request):
            return True
        user = getattr(request, 'user', None)
        return bool(user and user.is_authenticated)
