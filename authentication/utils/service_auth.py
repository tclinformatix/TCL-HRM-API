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

import jwt
import hashlib
import hmac
import time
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
from rest_framework.permissions import AllowAny

# Initialize Django User model
User = get_user_model()

# Configure logging for authentication events
logger = logging.getLogger(__name__)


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
            # Extract required headers from request
            service_name = request.headers.get('X-Service-Name')
            service_signature = request.headers.get('X-Service-Signature')
            timestamp = request.headers.get('X-Timestamp')
            
            # Validate presence of required authentication headers
            if not all([service_name, service_signature, timestamp]):
                logger.warning(f"Service auth failed: Missing headers. Service: {service_name}")
                return False, "Missing authentication headers"
            
            # Validate timestamp to prevent replay attacks
            # Requests must be made within 5 minutes (300 seconds) of timestamp
            try:
                request_time = float(timestamp)
                current_time = time.time()
                time_diff = abs(current_time - request_time)
                
                if time_diff > 300:  # 5 minutes in seconds
                    logger.warning(f"Service auth failed: Expired request. Service: {service_name}, "
                                 f"Time diff: {time_diff}s")
                    return False, "Request expired"
            except (ValueError, TypeError) as e:
                logger.warning(f"Service auth failed: Invalid timestamp format. Service: {service_name}, "
                             f"Timestamp: {timestamp}")
                return False, "Invalid timestamp"
            
            # Verify service is in whitelist
            # Only pre-approved services can make authentication requests
            allowed_services = getattr(settings, 'ALLOWED_SERVICES', [])
            if service_name not in allowed_services:
                logger.warning(f"Service auth failed: Unauthorized service. Service: {service_name}")
                return False, "Unauthorized service"
            
            # Validate HMAC signature for request integrity
            # Signature is computed over: service_name:timestamp:request_body
            service_secret = getattr(settings, 'SERVICE_AUTH_SECRET', '')
            
            if not service_secret:
                logger.error("SERVICE_AUTH_SECRET not configured")
                return False, "Service configuration error"
            
            try:
                request_body = request.body.decode('utf-8')
            except UnicodeDecodeError:
                logger.warning(f"Service auth failed: Invalid request body encoding. Service: {service_name}")
                return False, "Invalid request body"
            
            # Generate expected signature for comparison
            message = f"{service_name}:{timestamp}:{request_body}"
            expected_signature = hmac.new(
                service_secret.encode(),
                message.encode(),
                hashlib.sha256
            ).hexdigest()
            
            # Use constant-time comparison to prevent timing attacks
            if not hmac.compare_digest(service_signature, expected_signature):
                logger.warning(f"Service auth failed: Invalid signature. Service: {service_name}")
                return False, "Invalid signature"
            
            # All validations passed
            logger.info(f"Service auth successful. Service: {service_name}")
            return True, None
            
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
        - Successful validations are cached for 5 minutes using SHA256(token) as key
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
            # Cache key is SHA256 hash of token for security and uniqueness
            cache_key = f"token_validation:{hashlib.sha256(token.encode()).hexdigest()}"
            cached_result = cache.get(cache_key)
            
            if cached_result:
                logger.debug(f"Token validation cache hit for user: {cached_result.get('username', 'unknown')}")
                return JsonResponse(cached_result)
            
            # Step 4: Validate JWT token structure and claims
            try:
                # Decode JWT token using application secret key
                payload = jwt.decode(
                    token,
                    settings.SECRET_KEY,
                    algorithms=['HS256']
                )
                
                user_id = payload.get('user_id')
                if not user_id:
                    logger.warning("Token validation failed: Missing user_id in token payload")
                    return JsonResponse({
                        'valid': False,
                        'error': 'Invalid token payload'
                    }, status=401)
                    
            except jwt.ExpiredSignatureError:
                logger.info(f"Token validation failed: Token expired")
                return JsonResponse({
                    'valid': False,
                    'error': 'Token expired'
                }, status=401)
                
            except jwt.InvalidTokenError as e:
                logger.warning(f"Token validation failed: Invalid token structure - {str(e)}")
                return JsonResponse({
                    'valid': False,
                    'error': 'Invalid token'
                }, status=401)
            
            # Step 5: Retrieve user from database and verify status
            try:
                user = User.objects.get(id=user_id, is_active=True)
            except User.DoesNotExist:
                logger.warning(f"Token validation failed: User not found or inactive. User ID: {user_id}")
                return JsonResponse({
                    'valid': False,
                    'error': 'User not found or inactive'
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
                # Get user permissions as list of permission codenames
                'permissions': list(user.user_permissions.values_list('codename', flat=True)),
                # Get user groups as list of group names
                'groups': list(user.groups.values_list('name', flat=True))
            }
            
            # Step 7: Cache successful validation result
            # Cache for 5 minutes to improve performance for repeated requests
            cache.set(cache_key, user_data, 300)
            
            logger.info(f"Token validation successful for user: {user.username} (ID: {user.id})")
            return JsonResponse(user_data)
            
        except Exception as e:
            # Step 8: Handle unexpected errors
            logger.error(f"Unexpected error during token validation: {str(e)}", exc_info=True)
            return JsonResponse({
                'valid': False,
                'error': 'Token validation service error'
            }, status=500)

class IsSignedService(permissions.BasePermission):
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
        return bool(getattr(request, '_authenticated_service', None))


class IsSignedServiceOrSelf(permissions.BasePermission):
    """A signed sibling service, or a signed-in person asking about themselves.

    :class:`IsSignedService` is right for the endpoints only a service calls.
    ``permission-check/bulk-check/`` is not one of them, and assuming it was
    took every page in the product down: the browser asks it, with the user's
    own JWT, before rendering anything gated -- which is most of Nexora. With
    a service-only gate the call 401s, the frontend reads any non-OK response
    as "no", and a user with every permission they need is shown Access Denied
    on page after page.

    Widening it back to "anyone authenticated" would restore the hole that gate
    was closing, because the question this endpoint answers is *about a named
    user*: `{"user_name": "TCL10104", "checks": [...]}`. Any logged-in employee
    could enumerate a colleague's permissions, which is a map of what is worth
    attacking and whose account is worth having.

    So the subject is the dividing line, not the door. A service that proves
    itself may ask about anybody, because that is its whole job -- ERP and
    Nexora AI both authorise on behalf of a user they are serving. A person may
    ask about themselves and no one else, and the view enforces that by
    *overwriting* the subject with the authenticated username rather than
    comparing the two: there is then no spelling of the request that asks about
    somebody else, so nothing to get wrong.
    """

    message = (
        'This endpoint is callable by a signed Nexora service, or by a '
        'signed-in user about their own permissions.'
    )

    def has_permission(self, request, view):
        if getattr(request, '_authenticated_service', None):
            return True
        user = getattr(request, 'user', None)
        return bool(user and user.is_authenticated)


class ServiceAuthentication(authentication.BaseAuthentication):
    """
    Authentication backend for service-to-service communication
    
    This validates HMAC-signed requests from other services (like ERP).
    It checks the X-Service-Name, X-Service-Signature, and X-Timestamp headers.
    
    Usage in HRM views:
        class PermissionCheckViewSet(viewsets.ViewSet):
            authentication_classes = [ServiceAuthentication]
            permission_classes = [AllowAny]  # Service auth is enough
    """
    
    def authenticate(self, request):
        """
        Authenticate service request using HMAC signature
        
        Args:
            request: DRF Request object
            
        Returns:
            (None, None): Service authenticated (no user object needed)
            None: Not a service request (let other auth try)
            
        Raises:
            AuthenticationFailed: If service authentication fails
        """
        
        # Check if this is a service request
        service_name = request.META.get('HTTP_X_SERVICE_NAME')
        if not service_name:
            # Not a service request, let other auth methods try
            return None
        
        # Get signature and timestamp
        provided_signature = request.META.get('HTTP_X_SERVICE_SIGNATURE')
        timestamp = request.META.get('HTTP_X_TIMESTAMP')
        
        if not provided_signature or not timestamp:
            logger.warning(f"Service request missing signature or timestamp from {service_name}")
            raise exceptions.AuthenticationFailed("Missing service authentication headers")
        
        # Verify service is allowed
        allowed_services = getattr(settings, 'ALLOWED_SERVICES', [])
        
        if service_name not in allowed_services:
            logger.warning(f"Unauthorized service attempted access: {service_name}")
            raise exceptions.AuthenticationFailed(f"Service '{service_name}' is not authorized")
        
        # Verify timestamp is recent (prevent replay attacks)
        try:
            request_time = float(timestamp)
            current_time = time.time()
            time_diff = abs(current_time - request_time)
            
            # Allow 5 minute window
            max_time_diff = getattr(settings, 'SERVICE_AUTH_TIMESTAMP_WINDOW', 300)
            if time_diff > max_time_diff:
                logger.warning(f"Service request timestamp too old: {time_diff}s from {service_name}")
                raise exceptions.AuthenticationFailed("Request timestamp expired")
        except (ValueError, TypeError):
            logger.warning(f"Invalid timestamp format from {service_name}: {timestamp}")
            raise exceptions.AuthenticationFailed("Invalid timestamp format")
        
        # Get request body
        try:
            if hasattr(request, 'body'):
                body = request.body.decode('utf-8')
            else:
                body = ''
        except Exception as e:
            logger.error(f"Failed to read request body: {e}")
            raise exceptions.AuthenticationFailed("Failed to read request body")
        
        # Generate expected signature
        expected_signature = self._generate_signature(service_name, timestamp, body)
        # Compare signatures (constant time comparison to prevent timing attacks)
        if not hmac.compare_digest(provided_signature, expected_signature):
            logger.warning(f"Invalid signature from service: {service_name}")
            raise exceptions.AuthenticationFailed("Invalid service signature")
        
        # Authentication successful
        logger.info(f"Service authenticated: {service_name}")

        # Mark the request as having been signed, so `IsSignedService` below can
        # tell a verified sibling service from a caller who simply sent no
        # headers at all. Without this mark the two are indistinguishable: this
        # method returns None (not a failure) for a request with no
        # X-Service-Name, which is correct -- it lets session and JWT auth run
        # on the same view -- but on a view whose only other permission class is
        # AllowAny it means an unauthenticated stranger passes.
        request._authenticated_service = service_name

        # Return None for user (service requests don't need a user object)
        # DRF will set request.user to AnonymousUser
        return (None, None)
    
    def _generate_signature(self, service_name: str, timestamp: str, body: str) -> str:
        """
        Generate expected HMAC signature
        
        Args:
            service_name: Name of the service
            timestamp: Request timestamp
            body: Request body
            
        Returns:
            Hexadecimal HMAC-SHA256 signature
        """
        service_secret = settings.SERVICE_AUTH_SECRET
        message = f"{service_name}:{timestamp}:{body}"
        
        signature = hmac.new(
            service_secret.encode('utf-8'),
            message.encode('utf-8'),
            hashlib.sha256
        ).hexdigest()
        
        return signature
    
    def authenticate_header(self, request):
        """
        Return WWW-Authenticate header for 401 responses
        """
        return 'Service realm="api"'