"""
Service Communication - Django Admin

Admin interface for managing service registry.
Provides easy management of services, endpoints, and credentials.
"""

from django.contrib import admin
from django.utils.html import format_html
from django.urls import reverse
from django.utils import timezone
from .models import *


@admin.register(Service)
class ServiceAdmin(admin.ModelAdmin):
    """Admin for Service model"""
    
    list_display = [
        'name', 
        'display_name', 
        'base_url', 
        'is_active',
        'health_status_display',
        'last_health_check',
        'endpoint_count'
    ]
    list_filter = ['is_active', 'is_healthy']
    search_fields = ['name', 'display_name', 'base_url']
    readonly_fields = ['id', 'created_at', 'updated_at', 'last_health_check', 'is_healthy']
    
    fieldsets = (
        ('Identification', {
            'fields': ('id', 'name', 'display_name')
        }),
        ('Connection', {
            'fields': ('base_url', 'health_endpoint')
        }),
        ('Details', {
            'fields': ('description', 'version')
        }),
        ('Status', {
            'fields': ('is_active', 'is_healthy', 'last_health_check')
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )
    
    def health_status_display(self, obj):
        """Display health status with color coding"""
        if obj.is_healthy:
            return format_html(
                '<span style="color: green;">● Healthy</span>'
            )
        return format_html(
            '<span style="color: red;">● Unhealthy</span>'
        )
    health_status_display.short_description = 'Health'
    
    def endpoint_count(self, obj):
        """Display number of registered endpoints"""
        count = obj.endpoints.filter(is_active=True).count()
        return count
    endpoint_count.short_description = 'Endpoints'
    
    actions = ['check_health', 'activate_services', 'deactivate_services']
    
    @admin.action(description="Check health of selected services")
    def check_health(self, request, queryset):
        """Check health of selected services"""
        from .client import ServiceClient
        
        for service in queryset:
            try:
                # Simple health check
                client = ServiceClient(service.name)
                is_healthy = client.health_check()
                service.is_healthy = is_healthy
                service.last_health_check = timezone.now()
                service.save()
            except Exception as e:
                service.is_healthy = False
                service.last_health_check = timezone.now()
                service.save()
        
        self.message_user(request, f"Health checked for {queryset.count()} services")
    
    @admin.action(description="Activate selected services")
    def activate_services(self, request, queryset):
        queryset.update(is_active=True)
        self.message_user(request, f"Activated {queryset.count()} services")
    
    @admin.action(description="Deactivate selected services")
    def deactivate_services(self, request, queryset):
        queryset.update(is_active=False)
        self.message_user(request, f"Deactivated {queryset.count()} services")


@admin.register(ServiceEndpoint)
class ServiceEndpointAdmin(admin.ModelAdmin):
    """Admin for ServiceEndpoint model"""
    
    list_display = [
        'name',
        'service',
        'method',
        'path',
        'requires_auth',
        'is_active'
    ]
    list_filter = ['service', 'method', 'requires_auth', 'is_active']
    search_fields = ['name', 'path', 'description']
    readonly_fields = ['id', 'created_at', 'updated_at']
    
    fieldsets = (
        ('Identification', {
            'fields': ('id', 'service', 'name')
        }),
        ('Endpoint', {
            'fields': ('method', 'path')
        }),
        ('Documentation', {
            'fields': ('description', 'request_schema', 'response_schema')
        }),
        ('Settings', {
            'fields': ('requires_auth', 'is_active')
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )


@admin.register(ServiceCredential)
class ServiceCredentialAdmin(admin.ModelAdmin):
    """Admin for ServiceCredential model"""
    
    list_display = [
        'source_service',
        'arrow_display',
        'target_service',
        'is_active',
        'secret_env_var',
        'last_used_at'
    ]
    list_filter = ['is_active', 'source_service', 'target_service']
    readonly_fields = ['id', 'created_at', 'updated_at', 'last_used_at']
    
    fieldsets = (
        ('Service Pair', {
            'fields': ('id', 'source_service', 'target_service')
        }),
        ('Status', {
            'fields': ('is_active', 'last_used_at')
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )
    
    def arrow_display(self, obj):
        return '→'
    arrow_display.short_description = ''
    
    def secret_env_var(self, obj):
        """Display the expected environment variable name"""
        return format_html(
            '<code>{}</code>',
            obj.get_secret_env_var_name()
        )
    secret_env_var.short_description = 'Secret Env Var'


@admin.register(ServiceRequestLog)
class ServiceRequestLogAdmin(admin.ModelAdmin):
    """Admin for ServiceRequestLog model"""
    
    list_display = [
        'request_timestamp',
        'source_service',
        'arrow_display',
        'target_service',
        'method',
        'endpoint',
        'status_display',
        'duration_display'
    ]
    list_filter = [
        'success',
        'source_service',
        'target_service',
        'method',
        ('request_timestamp', admin.DateFieldListFilter)
    ]
    search_fields = ['endpoint', 'error_message']
    readonly_fields = [
        'id', 'source_service', 'target_service', 'endpoint', 'method',
        'request_body', 'response_status', 'response_body',
        'request_timestamp', 'response_timestamp', 'duration_ms',
        'success', 'error_message'
    ]
    
    fieldsets = (
        ('Request', {
            'fields': (
                'id', 'source_service', 'target_service',
                'method', 'endpoint', 'request_timestamp'
            )
        }),
        ('Request Body', {
            'fields': ('request_body',),
            'classes': ('collapse',)
        }),
        ('Response', {
            'fields': (
                'response_status', 'response_timestamp', 
                'duration_ms', 'success'
            )
        }),
        ('Response Body', {
            'fields': ('response_body',),
            'classes': ('collapse',)
        }),
        ('Error', {
            'fields': ('error_message',),
            'classes': ('collapse',)
        }),
    )
    
    def arrow_display(self, obj):
        return '→'
    arrow_display.short_description = ''
    
    def status_display(self, obj):
        """Display success/failure with color coding"""
        if obj.success:
            return format_html(
                '<span style="color: green;">✓ {}</span>',
                obj.response_status or 'OK'
            )
        return format_html(
            '<span style="color: red;">✗ {}</span>',
            obj.response_status or 'Error'
        )
    status_display.short_description = 'Status'
    
    def duration_display(self, obj):
        """Display duration in human-readable format"""
        if obj.duration_ms is None:
            return '-'
        if obj.duration_ms < 1000:
            return f'{obj.duration_ms}ms'
        return f'{obj.duration_ms/1000:.2f}s'
    duration_display.short_description = 'Duration'
    
    def has_add_permission(self, request):
        return False
    
    def has_change_permission(self, request, obj=None):
        return False
    
    actions = ['delete_old_logs']
    
    @admin.action(description="Delete logs older than 30 days")
    def delete_old_logs(self, request, queryset):
        from datetime import timedelta
        cutoff = timezone.now() - timedelta(days=30)
        deleted, _ = ServiceRequestLog.objects.filter(
            request_timestamp__lt=cutoff
        ).delete()
        self.message_user(request, f"Deleted {deleted} old log entries")