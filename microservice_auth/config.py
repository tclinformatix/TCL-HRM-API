"""
Service Communication - Configuration
This file serves as documentation and can be imported.

Usage in settings.py:
    from microservice_auth.config import get_default_settings
    
    # Get defaults and customize
    SERVICE_COMM_SETTINGS = get_default_settings()
    SERVICE_COMM_SETTINGS['REQUEST_TIMEOUT'] = 15
"""

def get_default_settings():
    """
    Get default settings for service communication
    
    Returns:
        dict: Default configuration values
    """
    return {
        # Current service identification
        'SERVICE_NAME': 'hrm',  
        
        # Request settings
        'REQUEST_TIMEOUT': 10,  # Seconds
        'REQUEST_RETRY_COUNT': 3,
        'REQUEST_RETRY_DELAY': 1,  # Seconds between retries
        
        # Caching
        'REGISTRY_CACHE_TIMEOUT': 300,  # 5 minutes
        'TOKEN_CACHE_TIMEOUT': 300,  # 5 minutes
        
        # Security
        'TIMESTAMP_TOLERANCE': 300,  # 5 minutes - max age of request timestamp
        'SIGNATURE_ALGORITHM': 'sha256',
        
        # Logging
        'LOG_REQUEST_BODY': False,  # Set True for debugging (careful in production!)
        'LOG_RESPONSE_BODY': False,
        'LOG_TO_DATABASE': True,  # Log requests to ServiceRequestLog table
        
        # Health checks
        'HEALTH_CHECK_INTERVAL': 60,  # Seconds between health checks
        'HEALTH_CHECK_TIMEOUT': 5,  # Seconds
    }

def get_setting(name: str, default=None):
    """
    Get a service communication setting
    
    Checks settings.SERVICE_COMM dict first, then falls back to default
    
    Args:
        name: Setting name
        default: Default value if not found
    
    Returns:
        Setting value
    """
    from django.conf import settings
    
    # Check SERVICE_COMM dict first
    service_comm_settings = getattr(settings, 'SERVICE_COMM', {})
    if name in service_comm_settings:
        return service_comm_settings[name]
    
    # Check direct settings
    if hasattr(settings, name):
        return getattr(settings, name)
    
    # Return default
    if default is not None:
        return default
    
    # Return from defaults
    defaults = get_default_settings()
    return defaults.get(name)


def validate_settings():
    """
    Validate that required settings are configured
    
    Raises:
        ValueError: If required settings are missing
    
    Returns:
        list: Warnings for optional missing settings
    """
    from django.conf import settings
    
    errors = []
    warnings = []
    
    # Check SERVICE_NAME
    if not getattr(settings, 'SERVICE_NAME', None):
        errors.append("SERVICE_NAME is required in settings.py")
    
    # Check ALLOWED_SERVICES
    if not getattr(settings, 'ALLOWED_SERVICES', None):
        warnings.append("ALLOWED_SERVICES not set - no services can authenticate")
    
    if errors:
        raise ValueError(f"Service Communication configuration errors: {errors}")
    
    return warnings