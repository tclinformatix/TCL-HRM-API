"""
Service Communication - Models

Database models for dynamic service registry. Stores service URLs and metadata
while keeping secrets secure in environment variables.

Design Philosophy:
- URLs and metadata in database (can change without redeployment)
- Secrets in environment variables (secure, not in DB)
- Service pairs for unique secret management
"""

import uuid
from django.db import models
from django.core.validators import URLValidator
from django.utils import timezone

class Service(models.Model):
    """
    Registered service in the microservice ecosystem
    
    Each microservice (ERP, HRM, Inventory, etc.) registers here.
    URLs are stored in DB for dynamic updates, secrets are in env vars.
    
    Environment Variable Convention:
        Secret for service 'hrm' -> SERVICE_SECRET_HRM
        Secret for service 'erp' -> SERVICE_SECRET_ERP
    """
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    
    # Service identification
    name = models.CharField(
        max_length=50, 
        unique=True,
        help_text="Unique service identifier (e.g., 'hrm', 'erp', 'inventory')"
    )
    display_name = models.CharField(
        max_length=100,
        help_text="Human-readable name (e.g., 'Human Resource Management')"
    )
    
    # Service endpoints
    base_url = models.URLField(
        help_text="Base URL of the service (e.g., 'https://hrm.company.com')"
    )
    health_endpoint = models.CharField(
        max_length=200,
        default='/api/health/',
        help_text="Health check endpoint path"
    )
    
    # Service metadata
    description = models.TextField(blank=True)
    version = models.CharField(max_length=20, default='1.0.0')
    
    # Status tracking
    is_active = models.BooleanField(
        default=True,
        help_text="Whether this service is currently active"
    )
    last_health_check = models.DateTimeField(null=True, blank=True)
    is_healthy = models.BooleanField(default=True)
    
    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = 'Service'
        verbose_name_plural = 'Services'
        ordering = ['name']
    
    def __str__(self):
        return f"{self.display_name} ({self.name})"
    
    def get_full_url(self, endpoint):
        """
        Get full URL for an endpoint
        
        Args:
            endpoint: API endpoint path (e.g., '/api/users/')
        
        Returns:
            Full URL (e.g., 'https://hrm.company.com/api/users/')
        """
        base = self.base_url.rstrip('/')
        endpoint = endpoint if endpoint.startswith('/') else f'/{endpoint}'
        return f"{base}{endpoint}"
    
    def get_secret_env_var_name(self):
        """
        Get the environment variable name for this service's secret
        
        Returns:
            str: Environment variable name (e.g., 'SERVICE_SECRET_HRM')
        """
        return f"SERVICE_SECRET_{self.name.upper()}"
    

class ServiceEndpoint(models.Model):
    """
    Registered endpoints for a service
    
    Allows services to register their available endpoints for discovery.
    Other services can query what endpoints are available.
    """
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    
    service = models.ForeignKey(
        Service,
        on_delete=models.CASCADE,
        related_name='endpoints'
    )
    
    # Endpoint details
    name = models.CharField(
        max_length=100,
        help_text="Endpoint name (e.g., 'get_employees', 'validate_token')"
    )
    path = models.CharField(
        max_length=200,
        help_text="URL path (e.g., '/api/employees/', '/api/auth/validate/')"
    )
    method = models.CharField(
        max_length=10,
        choices=[
            ('GET', 'GET'),
            ('POST', 'POST'),
            ('PUT', 'PUT'),
            ('PATCH', 'PATCH'),
            ('DELETE', 'DELETE'),
        ],
        default='GET'
    )
    
    # Documentation
    description = models.TextField(blank=True)
    request_schema = models.JSONField(
        null=True, 
        blank=True,
        help_text="JSON schema for request body"
    )
    response_schema = models.JSONField(
        null=True, 
        blank=True,
        help_text="JSON schema for response"
    )
    
    # Access control
    requires_auth = models.BooleanField(
        default=True,
        help_text="Whether this endpoint requires service authentication"
    )
    
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = 'Service Endpoint'
        verbose_name_plural = 'Service Endpoints'
        unique_together = ['service', 'name']
        ordering = ['service', 'name']
    
    def __str__(self):
        return f"{self.service.name}:{self.name} [{self.method}]"


class ServiceCredential(models.Model):
    """
    Service-to-service credential pairs
    
    Stores which services can communicate with each other.
    Actual secrets are in environment variables, this just tracks relationships.
    
    Environment Variable Convention:
        For service pair (erp -> hrm): SERVICE_SECRET_ERP_TO_HRM
        For service pair (hrm -> erp): SERVICE_SECRET_HRM_TO_ERP
    """
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    
    # Service pair
    source_service = models.ForeignKey(
        Service,
        on_delete=models.CASCADE,
        related_name='outgoing_credentials',
        help_text="Service making the request"
    )
    target_service = models.ForeignKey(
        Service,
        on_delete=models.CASCADE,
        related_name='incoming_credentials',
        help_text="Service receiving the request"
    )
    
    # Status
    is_active = models.BooleanField(
        default=True,
        help_text="Whether this credential pair is active"
    )
    
    # Audit
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    last_used_at = models.DateTimeField(null=True, blank=True)
    
    class Meta:
        verbose_name = 'Service Credential'
        verbose_name_plural = 'Service Credentials'
        unique_together = ['source_service', 'target_service']
    
    def __str__(self):
        return f"{self.source_service.name} -> {self.target_service.name}"
    
    def get_secret_env_var_name(self):
        """
        Get the environment variable name for this service pair's secret
        
        Returns:
            str: Environment variable name 
                 (e.g., 'SERVICE_SECRET_ERP_TO_HRM')
        """
        source = self.source_service.name.upper()
        target = self.target_service.name.upper()
        return f"SERVICE_SECRET_{source}_TO_{target}"

class ServiceRequestLog(models.Model):
    """
    Log of service-to-service requests for debugging and monitoring
    
    Tracks all inter-service communication for:
    - Debugging failed requests
    - Performance monitoring
    - Security auditing
    """
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    
    # Request details
    source_service = models.CharField(max_length=50)
    target_service = models.CharField(max_length=50)
    endpoint = models.CharField(max_length=200)
    method = models.CharField(max_length=10)
    
    # Request/Response
    request_body = models.TextField(blank=True)
    response_status = models.IntegerField(null=True)
    response_body = models.TextField(blank=True)
    
    # Timing
    request_timestamp = models.DateTimeField(default=timezone.now)
    response_timestamp = models.DateTimeField(null=True)
    duration_ms = models.IntegerField(null=True)
    
    # Status
    success = models.BooleanField(default=False)
    error_message = models.TextField(blank=True)
    
    class Meta:
        verbose_name = 'Service Request Log'
        verbose_name_plural = 'Service Request Logs'
        ordering = ['-request_timestamp']
        indexes = [
            models.Index(fields=['source_service', 'target_service']),
            models.Index(fields=['request_timestamp']),
            models.Index(fields=['success']),
        ]
    
    def __str__(self):
        status = "✓" if self.success else "✗"
        return f"{status} {self.source_service}->{self.target_service} {self.method} {self.endpoint}"
    

class FailedWebhook(models.Model):
    """
    Dead letter queue for failed webhooks
    
    Stores webhooks that failed to deliver for later retry.
    """
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    
    # Target info
    target_service = models.CharField(max_length=50)
    event_type = models.CharField(max_length=100)
    
    # Payload
    payload = models.JSONField()
    
    # Error tracking
    error_message = models.TextField()
    retry_count = models.IntegerField(default=0)
    
    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    last_retry_at = models.DateTimeField(null=True, blank=True)
    
    # Resolution
    resolved = models.BooleanField(default=False)
    resolved_at = models.DateTimeField(null=True, blank=True)
    
    class Meta:
        verbose_name = 'Failed Webhook'
        verbose_name_plural = 'Failed Webhooks'
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['target_service']),
            models.Index(fields=['resolved']),
            models.Index(fields=['created_at']),
        ]
    
    def __str__(self):
        return f"{self.event_type} -> {self.target_service} (retries: {self.retry_count})"
