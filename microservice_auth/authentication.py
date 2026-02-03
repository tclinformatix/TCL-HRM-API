"""
Service Communication - Authentication

DRF authentication classes for validating incoming service-to-service requests.
Validates HMAC signatures and timestamps to ensure request authenticity.

Usage in ViewSets:
    from microservice_auth.authentication import ServiceAuthentication
    
    class MySyncViewSet(viewsets.ViewSet):
        authentication_classes = [ServiceAuthentication]
        permission_classes = [AllowAny]  # Service auth is sufficient
        
        def list(self, request):
            # request.service_name contains the calling service name
            return Response({'data': 'synced'})

Combined with User Auth:
    from microservice_auth.authentication import ServiceOrUserAuthentication
    
    class MyViewSet(viewsets.ViewSet):
        authentication_classes = [ServiceOrUserAuthentication]
        
        def list(self, request):
            if request.service_name:
                # Called by another service
                pass
            else:
                # Called by a user
                pass
"""

import hmac
import hashlib
import time
import logging
from typing import Optional, Tuple
from django.conf import settings
from django.utils import timezone
from rest_framework import authentication, exceptions

from .registry import ServiceRegistry, ServiceSecretNotFoundError
from .config import get_setting

logger = logging.getLogger(__name__)

class ServiceUser:
    """
    Pseudo-user object for service-authenticated requests
    
    When a service authenticates (not a user), we create this object
    to satisfy DRF's user requirement while clearly indicating
    it's a service, not a user.
    """
    
    def __init__(self, service_name: str):
        self.service_name = service_name
        self.is_authenticated = True
        self.is_anonymous = False
        self.is_service = True
        
        # Django user compatibility
        self.pk = None
        self.id = None
        self.username = f"service:{service_name}"
        self.is_active = True
        self.is_staff = False
        self.is_superuser = False
    
    def __str__(self):
        return f"Service({self.service_name})"
    
    def __repr__(self):
        return f"ServiceUser(service_name='{self.service_name}')"
    
    def has_perm(self, perm):
        """Services have all permissions by default"""
        return True
    
    def has_module_perms(self, module):
        """Services have access to all modules"""
        return True


class ServiceAuthentication(authentication.BaseAuthentication):
    """
    DRF authentication class for service-to-service requests
    
    Validates:
    - X-Service-Name header (must be in ALLOWED_SERVICES)
    - X-Timestamp header (must be within tolerance window)
    - X-Service-Signature header (HMAC-SHA256 of service:timestamp:body)
    
    On success:
    - request.user = ServiceUser instance
    - request.service_name = name of calling service
    - request.auth = 'service'
    
    Usage:
        class MyViewSet(viewsets.ViewSet):
            authentication_classes = [ServiceAuthentication]
            permission_classes = [AllowAny]
    """
    
    def authenticate(self, request):
        """
        Authenticate service request
        
        Args:
            request: DRF request object
        
        Returns:
            (ServiceUser, 'service') tuple if authenticated
            None if not a service request (let other auth try)
        
        Raises:
            AuthenticationFailed if service auth headers present but invalid
        """
        # Check if this is a service request
        service_name = self._get_header(request, 'X-Service-Name')
        
        if not service_name:
            # Not a service request, let other auth methods try
            return None
        
        # Get other required headers
        signature = self._get_header(request, 'X-Service-Signature')
        timestamp = self._get_header(request, 'X-Timestamp')
        
        if not signature or not timestamp:
            logger.warning(
                f"Service request missing headers from {service_name}",
                extra={'service': service_name}
            )
            raise exceptions.AuthenticationFailed(
                "Missing service authentication headers"
            )
        
        # Validate service is allowed
        allowed_services = getattr(settings, 'ALLOWED_SERVICES', [])
        if service_name not in allowed_services:
            logger.warning(
                f"Unauthorized service attempted access: {service_name}",
                extra={'service': service_name, 'allowed': allowed_services}
            )
            raise exceptions.AuthenticationFailed(
                f"Service '{service_name}' is not authorized"
            )
        
        # Validate timestamp (prevent replay attacks)
        if not self._validate_timestamp(timestamp, service_name):
            raise exceptions.AuthenticationFailed("Request timestamp expired")
        
        # Validate signature
        if not self._validate_signature(request, service_name, signature, timestamp):
            raise exceptions.AuthenticationFailed("Invalid service signature")
        
        # Authentication successful
        logger.info(
            f"Service authenticated: {service_name}",
            extra={
                'event_type': 'service_auth_success',
                'service': service_name,
                'path': request.path,
                'method': request.method
            }
        )
        
        # Create service user and attach service name to request
        user = ServiceUser(service_name)
        request.service_name = service_name
        
        # Update credential last_used_at
        self._update_credential_usage(service_name)
        
        return (user, 'service')
    
    def _get_header(self, request, header_name: str) -> Optional[str]:
        """
        Get header value from request
        
        Handles both DRF request and Django request objects
        
        Args:
            request: Request object
            header_name: Header name (e.g., 'X-Service-Name')
        
        Returns:
            Header value or None
        """
        # Try DRF style first
        if hasattr(request, 'headers'):
            value = request.headers.get(header_name)
            if value:
                return value
        
        # Try Django META style
        meta_key = f"HTTP_{header_name.upper().replace('-', '_')}"
        return request.META.get(meta_key)
    
    def _validate_timestamp(self, timestamp: str, service_name: str) -> bool:
        """
        Validate request timestamp is within tolerance
        
        Args:
            timestamp: Unix timestamp as string
            service_name: Name of calling service (for logging)
        
        Returns:
            True if valid, False otherwise
        """
        try:
            request_time = float(timestamp)
            current_time = time.time()
            time_diff = abs(current_time - request_time)
            
            tolerance = get_setting('TIMESTAMP_TOLERANCE', 300)
            
            if time_diff > tolerance:
                logger.warning(
                    f"Service request timestamp expired: {time_diff}s old",
                    extra={
                        'service': service_name,
                        'time_diff': time_diff,
                        'tolerance': tolerance
                    }
                )
                return False
            
            return True
            
        except (ValueError, TypeError) as e:
            logger.warning(
                f"Invalid timestamp format from {service_name}: {timestamp}",
                extra={'service': service_name, 'timestamp': timestamp}
            )
            return False
    
    def _validate_signature(
        self,
        request,
        service_name: str,
        provided_signature: str,
        timestamp: str
    ) -> bool:
        """
        Validate HMAC signature
        
        Args:
            request: Request object
            service_name: Name of calling service
            provided_signature: Signature from request header
            timestamp: Timestamp from request header
        
        Returns:
            True if signature is valid, False otherwise
        """
        try:
            # Get request body
            body = self._get_request_body(request)
            
            # Get secret for this service pair
            current_service = ServiceRegistry.get_current_service_name()
            
            try:
                # Try to get secret for specific pair: source -> target
                secret = ServiceRegistry.get_secret(service_name, current_service)
            except ServiceSecretNotFoundError:
                logger.error(
                    f"Secret not found for {service_name} -> {current_service}",
                    extra={'source': service_name, 'target': current_service}
                )
                return False
            
            # Generate expected signature
            message = f"{service_name}:{timestamp}:{body}"
            expected_signature = hmac.new(
                secret.encode('utf-8'),
                message.encode('utf-8'),
                hashlib.sha256
            ).hexdigest()
            
            # Constant-time comparison to prevent timing attacks
            if not hmac.compare_digest(provided_signature, expected_signature):
                logger.warning(
                    f"Invalid signature from service: {service_name}",
                    extra={
                        'service': service_name,
                        'path': request.path
                    }
                )
                return False
            
            return True
            
        except Exception as e:
            logger.error(
                f"Error validating signature: {e}",
                extra={'service': service_name},
                exc_info=True
            )
            return False
    
    def _get_request_body(self, request) -> str:
        """
        Get request body as string
        
        Args:
            request: Request object
        
        Returns:
            Request body as string
        """
        try:
            if hasattr(request, 'body'):
                body = request.body
                if isinstance(body, bytes):
                    return body.decode('utf-8')
                return str(body)
            return ''
        except Exception:
            return ''
    
    def _update_credential_usage(self, service_name: str):
        """
        Update last_used_at for credential pair
        
        Args:
            service_name: Name of calling service
        """
        try:
            from .models import ServiceCredential
            
            current_service = ServiceRegistry.get_current_service_name()
            
            ServiceCredential.objects.filter(
                source_service__name=service_name,
                target_service__name=current_service
            ).update(last_used_at=timezone.now())
        except Exception as e:
            # Don't fail auth if this fails
            logger.debug(f"Failed to update credential usage: {e}")
    
    def authenticate_header(self, request):
        """
        Return WWW-Authenticate header for 401 responses
        """
        return 'Service realm="api"'


class ServiceOrUserAuthentication(authentication.BaseAuthentication):
    """
    Combined authentication supporting both services and users
    
    Tries service authentication first, then falls back to user authentication.
    This allows endpoints to accept requests from both services and users.
    
    Usage:
        class MyViewSet(viewsets.ViewSet):
            authentication_classes = [ServiceOrUserAuthentication]
            
            def list(self, request):
                if hasattr(request, 'service_name'):
                    # Service request
                    service = request.service_name
                else:
                    # User request
                    user = request.user
    """
    
    def __init__(self):
        self.service_auth = ServiceAuthentication()
        
        # Import user auth classes
        # You can customize this based on your auth setup
        self.user_auth_classes = self._get_user_auth_classes()
    
    def _get_user_auth_classes(self):
        """
        Get user authentication classes from settings or defaults
        
        Returns:
            List of authentication class instances
        """
        from rest_framework.authentication import SessionAuthentication
        
        # Try to import your custom auth
        try:
            return [SessionAuthentication()]
        except ImportError:
            pass
        
        # Fall back to session auth
        return [SessionAuthentication()]
    
    def authenticate(self, request):
        """
        Try service auth first, then user auth
        
        Returns:
            (user, auth) tuple if authenticated
            None if no authentication
        
        Raises:
            AuthenticationFailed if auth attempted but failed
        """
        # Try service authentication first
        try:
            result = self.service_auth.authenticate(request)
            if result is not None:
                return result
        except exceptions.AuthenticationFailed:
            # Service auth headers present but invalid
            raise
        
        # Try user authentication
        for auth_class in self.user_auth_classes:
            try:
                result = auth_class.authenticate(request)
                if result is not None:
                    return result
            except exceptions.AuthenticationFailed:
                continue
        
        # No authentication succeeded
        return None
    
    def authenticate_header(self, request):
        """
        Return authenticate header
        """
        return 'Bearer realm="api", Service realm="api"'


class AllowServiceOrAuthenticated:
    """
    Permission class that allows service requests or authenticated users
    
    Usage:
        class MyViewSet(viewsets.ViewSet):
            authentication_classes = [ServiceOrUserAuthentication]
            permission_classes = [AllowServiceOrAuthenticated]
    """
    
    def has_permission(self, request, view):
        # Allow service requests
        if hasattr(request, 'service_name') and request.service_name:
            return True
        
        # Require authenticated user
        return bool(request.user and request.user.is_authenticated)
    
    def has_object_permission(self, request, view, obj):
        return self.has_permission(request, view)