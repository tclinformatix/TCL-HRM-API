import time
import hmac
import hashlib
import logging
from django.conf import settings
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed

logger = logging.getLogger(__name__)


class ServiceAuthentication(BaseAuthentication):
    """
    REST Framework authentication class for service-to-service requests
    Compatible with existing ServiceAuthMixin pattern
    """
    
    def authenticate(self, request):
        """
        Authenticate service-to-service request
        
        Returns:
            tuple: (user, auth) - We return (None, None) since this is service auth
        
        Raises:
            AuthenticationFailed: If authentication fails
        """
        # Extract required headers
        service_name = request.headers.get('X-Service-Name')
        service_signature = request.headers.get('X-Service-Signature')
        timestamp = request.headers.get('X-Timestamp')
        
        # Validate presence of required headers
        if not all([service_name, service_signature, timestamp]):
            logger.warning("Service auth failed: Missing headers")
            raise AuthenticationFailed('Missing authentication headers')
        
        # Validate timestamp (prevent replay attacks)
        try:
            request_time = float(timestamp)
            current_time = time.time()
            time_diff = abs(current_time - request_time)
            
            if time_diff > 300:  # 5 minutes
                logger.warning(
                    f"Service auth failed: Expired request. "
                    f"Service: {service_name}, Time diff: {time_diff}s"
                )
                raise AuthenticationFailed('Request expired')
        except (ValueError, TypeError):
            logger.warning(
                f"Service auth failed: Invalid timestamp format. "
                f"Service: {service_name}, Timestamp: {timestamp}"
            )
            raise AuthenticationFailed('Invalid timestamp')
        
        # Verify service is in whitelist
        allowed_services = getattr(settings, 'ALLOWED_SERVICES', [])
        if service_name not in allowed_services:
            logger.warning(f"Service auth failed: Unauthorized service: {service_name}")
            raise AuthenticationFailed('Unauthorized service')
        
        # Validate HMAC signature
        service_secret = getattr(settings, 'SERVICE_AUTH_SECRET', '')
        
        if not service_secret:
            logger.error("SERVICE_AUTH_SECRET not configured")
            raise AuthenticationFailed('Service configuration error')
        
        # Get request body
        try:
            request_body = request.body.decode('utf-8')
        except UnicodeDecodeError:
            logger.warning(f"Service auth failed: Invalid request body encoding")
            raise AuthenticationFailed('Invalid request body')
        
        # Generate expected signature: service_name:timestamp:request_body
        message = f"{service_name}:{timestamp}:{request_body}"
        expected_signature = hmac.new(
            service_secret.encode(),
            message.encode(),
            hashlib.sha256
        ).hexdigest()
        
        # Constant-time comparison
        if not hmac.compare_digest(service_signature, expected_signature):
            logger.warning(f"Service auth failed: Invalid signature. Service: {service_name}")
            raise AuthenticationFailed('Invalid signature')
        
        # Authentication successful
        logger.info(f"Service auth successful. Service: {service_name}")
        
        # Return (None, None) since this is service-to-service (no user object)
        return (None, None)