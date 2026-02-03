"""
Service Communication - Registry

Service registry for dynamic service discovery. Handles:
- Finding service URLs
- Retrieving secrets from environment
- Caching for performance
- Health checking

Usage:
    from microservice_auth.registry import ServiceRegistry
    
    # Get a service
    hrm = ServiceRegistry.get_service('hrm')
    url = hrm.get_full_url('/api/employees/')
    
    # Get secret for service pair
    secret = ServiceRegistry.get_secret('erp', 'hrm')
"""

import os
import logging
from typing import Optional, Tuple
from django.core.cache import cache
from django.conf import settings
from django.utils import timezone

logger = logging.getLogger(__name__)

# Cache timeout for service registry (5 minutes)
REGISTRY_CACHE_TIMEOUT = getattr(settings, 'SERVICE_REGISTRY_CACHE_TIMEOUT', 300)


class ServiceNotFoundError(Exception):
    """Raised when a service is not found in the registry"""
    pass


class ServiceSecretNotFoundError(Exception):
    """Raised when a service secret is not found in environment"""
    pass


class ServiceInactiveError(Exception):
    """Raised when trying to communicate with an inactive service"""
    pass


class ServiceRegistry:
    """
    Central registry for service discovery and configuration
    
    Provides:
    - Service lookup by name
    - Secret retrieval from environment
    - Caching for performance
    - Health status tracking
    
    Thread-safe and suitable for production use.
    """
    
    # Cache key prefixes
    CACHE_PREFIX_SERVICE = 'svc_registry:service:'
    CACHE_PREFIX_ENDPOINT = 'svc_registry:endpoint:'
    CACHE_PREFIX_CREDENTIAL = 'svc_registry:credential:'
    
    
    @classmethod
    def get_service(cls, service_name: str, allow_inactive: bool = False):
        """
        Get a service by name
        
        Args:
            service_name: Unique service identifier (e.g., 'hrm', 'erp')
            allow_inactive: If True, return inactive services too
        
        Returns:
            Service model instance
        
        Raises:
            ServiceNotFoundError: If service doesn't exist
            ServiceInactiveError: If service is inactive and allow_inactive=False
        """
        # Import here to avoid circular imports
        from .models import Service
        
        # Try cache first
        cache_key = f"{cls.CACHE_PREFIX_SERVICE}{service_name}"
        service = cache.get(cache_key)
        
        if service is None:
            try:
                service = Service.objects.get(name=service_name)
                cache.set(cache_key, service, REGISTRY_CACHE_TIMEOUT)
            except Service.DoesNotExist:
                logger.error(f"Service not found: {service_name}")
                raise ServiceNotFoundError(f"Service '{service_name}' not found in registry")
        
        if not service.is_active and not allow_inactive:
            logger.warning(f"Attempted to access inactive service: {service_name}")
            raise ServiceInactiveError(f"Service '{service_name}' is currently inactive")
        
        return service
    
    @classmethod
    def get_service_url(cls, service_name: str, endpoint: str = '') -> str:
        """
        Get full URL for a service endpoint
        
        Args:
            service_name: Service identifier
            endpoint: Optional endpoint path
        
        Returns:
            Full URL string
        """
        service = cls.get_service(service_name)
        
        if endpoint:
            return service.get_full_url(endpoint)
        return service.base_url
    
    @classmethod
    def get_secret(cls, source_service: str, target_service: str) -> str:
        """
        Get the shared secret for a service pair
        
        Secrets are stored in environment variables with naming convention:
        SERVICE_SECRET_{SOURCE}_TO_{TARGET}
        
        Args:
            source_service: Name of the calling service
            target_service: Name of the target service
        
        Returns:
            Secret string
        
        Raises:
            ServiceSecretNotFoundError: If secret not found in environment
        """
        # Build environment variable name
        env_var = f"SERVICE_SECRET_{source_service.upper()}_TO_{target_service.upper()}"
        
        secret = os.environ.get(env_var)
        
        if not secret:
            # Try fallback: single service secret
            fallback_var = f"SERVICE_SECRET_{source_service.upper()}"
            secret = os.environ.get(fallback_var)
            
            if secret:
                logger.debug(f"Using fallback secret {fallback_var} for {source_service}->{target_service}")
        
        if not secret:
            logger.error(f"Secret not found for {source_service}->{target_service}. "
                        f"Expected env var: {env_var}")
            raise ServiceSecretNotFoundError(
                f"Secret not found. Set environment variable: {env_var}"
            )
        
        return secret
    
    @classmethod
    def get_current_service_name(cls) -> str:
        """
        Get the name of the current service
        
        Returns:
            Current service name from settings
        """
        service_name = getattr(settings, 'SERVICE_NAME', None)
        
        if not service_name:
            raise ValueError("SERVICE_NAME not configured in settings")
        
        return service_name
    
    @classmethod
    def get_endpoint(cls, service_name: str, endpoint_name: str):
        """
        Get a specific endpoint configuration
        
        Args:
            service_name: Service identifier
            endpoint_name: Endpoint name (e.g., 'get_employees')
        
        Returns:
            ServiceEndpoint model instance
        """
        from .models import ServiceEndpoint
        
        cache_key = f"{cls.CACHE_PREFIX_ENDPOINT}{service_name}:{endpoint_name}"
        endpoint = cache.get(cache_key)
        
        if endpoint is None:
            try:
                endpoint = ServiceEndpoint.objects.select_related('service').get(
                    service__name=service_name,
                    name=endpoint_name,
                    is_active=True
                )
                cache.set(cache_key, endpoint, REGISTRY_CACHE_TIMEOUT)
            except ServiceEndpoint.DoesNotExist:
                logger.warning(f"Endpoint not found: {service_name}:{endpoint_name}")
                return None
        
        return endpoint
    
    @classmethod
    def list_services(cls, active_only: bool = True):
        """
        List all registered services
        
        Args:
            active_only: If True, only return active services
        
        Returns:
            QuerySet of Service objects
        """
        from .models import Service
        
        queryset = Service.objects.all()
        
        if active_only:
            queryset = queryset.filter(is_active=True)
        
        return queryset
    
    @classmethod
    def list_service_endpoints(cls, service_name: str):
        """
        List all endpoints for a service
        
        Args:
            service_name: Service identifier
        
        Returns:
            QuerySet of ServiceEndpoint objects
        """
        from .models import ServiceEndpoint
        
        return ServiceEndpoint.objects.filter(
            service__name=service_name,
            is_active=True
        )
    
    @classmethod
    def can_communicate(cls, source: str, target: str) -> bool:
        """
        Check if source service can communicate with target service
        
        Args:
            source: Source service name
            target: Target service name
        
        Returns:
            True if communication is allowed
        """
        from .models import ServiceCredential
        
        cache_key = f"{cls.CACHE_PREFIX_CREDENTIAL}{source}:{target}"
        result = cache.get(cache_key)
        
        if result is None:
            result = ServiceCredential.objects.filter(
                source_service__name=source,
                target_service__name=target,
                is_active=True
            ).exists()
            cache.set(cache_key, result, REGISTRY_CACHE_TIMEOUT)
        
        return result
    
    @classmethod
    def update_health_status(cls, service_name: str, is_healthy: bool):
        """
        Update the health status of a service
        
        Args:
            service_name: Service identifier
            is_healthy: Current health status
        """
        from .models import Service
        
        Service.objects.filter(name=service_name).update(
            is_healthy=is_healthy,
            last_health_check=timezone.now()
        )
        
        # Invalidate cache
        cache_key = f"{cls.CACHE_PREFIX_SERVICE}{service_name}"
        cache.delete(cache_key)
        
        logger.info(f"Updated health status for {service_name}: {is_healthy}")
    
    @classmethod
    def clear_cache(cls):
        """
        Clear all registry caches
        
        Useful after making changes to service configuration
        """
        # This is a simple implementation
        # In production, you might want pattern-based deletion
        from .models import Service
        
        for service in Service.objects.all():
            cache.delete(f"{cls.CACHE_PREFIX_SERVICE}{service.name}")
        
        logger.info("Service registry cache cleared")
    
    @classmethod
    def register_service(
        cls,
        name: str,
        display_name: str,
        base_url: str,
        description: str = '',
        health_endpoint: str = '/api/auth/health/'
    ):
        """
        Register or update a service in the registry
        
        Args:
            name: Unique service identifier
            display_name: Human-readable name
            base_url: Base URL of the service
            description: Service description
            health_endpoint: Health check endpoint path
        
        Returns:
            Tuple of (Service instance, created boolean)
        """
        from .models import Service
        
        service, created = Service.objects.update_or_create(
            name=name,
            defaults={
                'display_name': display_name,
                'base_url': base_url,
                'description': description,
                'health_endpoint': health_endpoint,
                'is_active': True
            }
        )
        
        # Clear cache
        cache_key = f"{cls.CACHE_PREFIX_SERVICE}{name}"
        cache.delete(cache_key)
        
        action = "Registered" if created else "Updated"
        logger.info(f"{action} service: {name} at {base_url}")
        
        return service, created
    
    @classmethod
    def register_credential(cls, source_name: str, target_name: str):
        """
        Register a credential relationship between services
        
        Args:
            source_name: Source service name
            target_name: Target service name
        
        Returns:
            Tuple of (ServiceCredential instance, created boolean)
        """
        from .models import ServiceCredential
        
        source = cls.get_service(source_name, allow_inactive=True)
        target = cls.get_service(target_name, allow_inactive=True)
        
        credential, created = ServiceCredential.objects.update_or_create(
            source_service=source,
            target_service=target,
            defaults={'is_active': True}
        )
        
        # Clear cache
        cache_key = f"{cls.CACHE_PREFIX_CREDENTIAL}{source_name}:{target_name}"
        cache.delete(cache_key)
        
        action = "Registered" if created else "Updated"
        logger.info(f"{action} credential: {source_name} -> {target_name}")
        
        return credential, created