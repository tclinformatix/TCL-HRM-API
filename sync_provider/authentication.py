import logging
from rest_framework.authentication import BaseAuthentication
from rest_framework.exceptions import AuthenticationFailed

from authentication.utils.service_auth import SERVICE_AUTH
from authentication.utils.service_signing import ServiceSignatureError, verify_request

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
            tuple: (user, auth) - (None, SERVICE_AUTH), since this is service auth
        
        Raises:
            AuthenticationFailed: If authentication fails
        """
        # Unlike authentication.utils.service_auth.ServiceAuthentication, a request
        # without the service headers is refused here rather than passed on.
        try:
            service_name = verify_request(request)
        except ServiceSignatureError as e:
            logger.warning("Service auth failed: %s", e)
            raise AuthenticationFailed(str(e))

        logger.debug(f"Service auth successful. Service: {service_name}")
        request.service_name = service_name
        # No user object for a service; request.auth marks the request as one.
        return (None, SERVICE_AUTH)
