"""
Service Communication - Integration Examples

This file contains complete examples of how to integrate the service
communication library into your ERP and HRM services.

Contents:
1. ERP Service Integration
2. HRM Service Integration
3. Common patterns and best practices
"""

# ============================================================================
# EXAMPLE 1: ERP SERVICE INTEGRATION
# ============================================================================

"""
ERP settings.py additions:
--------------------------
"""
ERP_SETTINGS_EXAMPLE = '''
# Add to INSTALLED_APPS
INSTALLED_APPS = [
    ...
    'service_comm',
]

# Service identification
SERVICE_NAME = 'erp'

# Services allowed to call this service
ALLOWED_SERVICES = ['hrm', 'inventory', 'accounting']

# Service communication settings (optional - these are defaults)
SERVICE_COMM = {
    'REQUEST_TIMEOUT': 10,
    'REQUEST_RETRY_COUNT': 3,
    'TIMESTAMP_TOLERANCE': 300,
    'LOG_TO_DATABASE': True,
}
'''

"""
ERP environment variables (.env):
---------------------------------
"""
ERP_ENV_EXAMPLE = '''
# Secrets for ERP calling other services
SERVICE_SECRET_ERP_TO_HRM=your-secret-for-erp-to-hrm
SERVICE_SECRET_ERP_TO_INVENTORY=your-secret-for-erp-to-inventory

# Secrets for other services calling ERP
SERVICE_SECRET_HRM_TO_ERP=your-secret-for-hrm-to-erp
SERVICE_SECRET_INVENTORY_TO_ERP=your-secret-for-inventory-to-erp
'''

"""
ERP urls.py:
------------
"""
ERP_URLS_EXAMPLE = '''
from django.urls import path, include
from service_comm.webhooks import WebhookReceiver

# Create your webhook receiver
class ERPWebhookView(WebhookReceiver):
    """Receives webhooks from other services"""
    pass

urlpatterns = [
    # ... your other urls ...
    
    # Webhook endpoint for receiving notifications from other services
    path('api/webhook/', ERPWebhookView.as_view(), name='webhook'),
    
    # Health check endpoint
    path('api/health/', health_check, name='health'),
]
'''

"""
ERP webhook_handlers.py - Register handlers for incoming webhooks:
------------------------------------------------------------------
"""
ERP_WEBHOOK_HANDLERS_EXAMPLE = '''
from service_comm.webhooks import webhook_handler
from snapshot.models import EmployeeModelSnapshot, CompanyModelSnapShot
import logging

logger = logging.getLogger(__name__)


@webhook_handler('employee.created')
def handle_employee_created(data, source_service):
    """
    Handle employee created event from HRM
    
    Args:
        data: Employee data from HRM
        source_service: Name of source service ('hrm')
    """
    logger.info(f"Creating employee snapshot from {source_service}")
    
    EmployeeModelSnapshot.objects.update_or_create(
        reference_id=data['employee_id'],
        reference_source=source_service,
        defaults={
            'employee_full_name': data.get('full_name'),
            'employee_email': data.get('email'),
            'employee_status': data.get('status', 'active'),
            # ... other fields
        }
    )
    return {'status': 'created', 'employee_id': data['employee_id']}


@webhook_handler('employee.updated')
def handle_employee_updated(data, source_service):
    """Handle employee updated event from HRM"""
    logger.info(f"Updating employee snapshot from {source_service}")
    
    EmployeeModelSnapshot.objects.filter(
        reference_id=data['employee_id'],
        reference_source=source_service
    ).update(
        employee_full_name=data.get('full_name'),
        employee_email=data.get('email'),
        employee_status=data.get('status'),
    )
    return {'status': 'updated', 'employee_id': data['employee_id']}


@webhook_handler('company.created')
@webhook_handler('company.updated')
def handle_company_change(data, source_service):
    """Handle company created/updated events"""
    CompanyModelSnapShot.objects.update_or_create(
        reference_id=data['company_id'],
        reference_source=source_service,
        defaults={
            'company_name': data.get('name'),
            'health': 'active',
        }
    )
    return {'status': 'synced'}
'''

"""
ERP views.py - Calling HRM service:
-----------------------------------
"""
ERP_VIEWS_EXAMPLE = '''
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status
from service_comm.client import ServiceClient, ServiceClientError
from authentication.permissions import IsAuthenticated


class EmployeeDetailView(APIView):
    """
    Get employee details from HRM service
    """
    permission_classes = [IsAuthenticated]
    
    def get(self, request, employee_id):
        try:
            # Create client for HRM service
            hrm_client = ServiceClient('hrm')
            
            # Make request to HRM
            employee = hrm_client.get(f'/api/employees/{employee_id}/')
            
            return Response(employee)
            
        except ServiceClientError as e:
            return Response(
                {'error': e.message},
                status=e.status_code or status.HTTP_503_SERVICE_UNAVAILABLE
            )


class CreateOrderView(APIView):
    """
    Create order and notify HRM (for leave/attendance tracking)
    """
    permission_classes = [IsAuthenticated]
    
    def post(self, request):
        # Create order in ERP
        order = Order.objects.create(**request.data)
        
        # Notify HRM about the order (async)
        from service_comm.webhooks import WebhookSender
        
        WebhookSender.send(
            target_service='hrm',
            event_type='order.created',
            data={
                'order_id': str(order.id),
                'created_by': request.user.employee_id,
                'total': str(order.total),
            }
        )
        
        return Response({'id': order.id}, status=status.HTTP_201_CREATED)
'''


# ============================================================================
# EXAMPLE 2: HRM SERVICE INTEGRATION  
# ============================================================================

"""
HRM settings.py additions:
--------------------------
"""
HRM_SETTINGS_EXAMPLE = '''
# Add to INSTALLED_APPS
INSTALLED_APPS = [
    ...
    'service_comm',
]

# Service identification
SERVICE_NAME = 'hrm'

# Services allowed to call this service
ALLOWED_SERVICES = ['erp', 'payroll', 'attendance']

# Service communication settings
SERVICE_COMM = {
    'REQUEST_TIMEOUT': 10,
    'REQUEST_RETRY_COUNT': 3,
    'LOG_TO_DATABASE': True,
}
'''

"""
HRM signals.py - Send webhooks on model changes:
------------------------------------------------
"""
HRM_SIGNALS_EXAMPLE = '''
from django.db.models.signals import post_save, post_delete
from django.dispatch import receiver
from service_comm.webhooks import WebhookSender
from employee.models import EmployeeBasicInformation
from business_company.models import Company, CompanyLocation


@receiver(post_save, sender=EmployeeBasicInformation)
def employee_changed(sender, instance, created, **kwargs):
    """Send webhook when employee is created or updated"""
    from .serializers import EmployeeSerializer
    
    event_type = 'employee.created' if created else 'employee.updated'
    data = EmployeeSerializer(instance).data
    
    # Send to all services that need employee data
    WebhookSender.send(
        target_service='erp',
        event_type=event_type,
        data=data
    )


@receiver(post_delete, sender=EmployeeBasicInformation)
def employee_deleted(sender, instance, **kwargs):
    """Send webhook when employee is deleted"""
    WebhookSender.send(
        target_service='erp',
        event_type='employee.deleted',
        data={'employee_id': instance.employee_id}
    )


@receiver(post_save, sender=Company)
def company_changed(sender, instance, created, **kwargs):
    """Send webhook when company is created or updated"""
    from .serializers import CompanySerializer
    
    event_type = 'company.created' if created else 'company.updated'
    
    # Broadcast to all services
    WebhookSender.broadcast(
        event_type=event_type,
        data=CompanySerializer(instance).data
    )
'''

"""
HRM views.py - Endpoints for ERP to call:
-----------------------------------------
"""
HRM_VIEWS_EXAMPLE = '''
from rest_framework import viewsets, status
from rest_framework.response import Response
from rest_framework.decorators import action
from service_comm.authentication import ServiceAuthentication, ServiceOrUserAuthentication
from rest_framework.permissions import AllowAny
from employee.models import EmployeeBasicInformation
from .serializers import EmployeeSerializer


class EmployeeSyncViewSet(viewsets.ViewSet):
    """
    Endpoints for other services to sync employee data
    
    These endpoints accept both service authentication (for ERP)
    and user authentication (for admin tools).
    """
    authentication_classes = [ServiceOrUserAuthentication]
    permission_classes = [AllowAny]  # Auth check happens in authentication
    
    def list(self, request):
        """Get all employees for sync"""
        employees = EmployeeBasicInformation.objects.filter(is_active=True)
        serializer = EmployeeSerializer(employees, many=True)
        
        return Response({
            'success': True,
            'data': serializer.data,
            'count': employees.count(),
            'source': request.service_name if hasattr(request, 'service_name') else 'user'
        })
    
    def retrieve(self, request, pk=None):
        """Get single employee"""
        try:
            employee = EmployeeBasicInformation.objects.get(employee_id=pk)
            serializer = EmployeeSerializer(employee)
            return Response(serializer.data)
        except EmployeeBasicInformation.DoesNotExist:
            return Response(
                {'error': 'Employee not found'},
                status=status.HTTP_404_NOT_FOUND
            )
    
    @action(detail=False, methods=['post'])
    def bulk_check(self, request):
        """
        Check multiple employees exist
        
        Used by ERP to validate employee IDs before creating records
        """
        employee_ids = request.data.get('employee_ids', [])
        
        existing = EmployeeBasicInformation.objects.filter(
            employee_id__in=employee_ids,
            is_active=True
        ).values_list('employee_id', flat=True)
        
        return Response({
            'requested': employee_ids,
            'existing': list(existing),
            'missing': [eid for eid in employee_ids if eid not in existing]
        })
'''

"""
HRM urls.py:
------------
"""
HRM_URLS_EXAMPLE = '''
from django.urls import path, include
from rest_framework.routers import DefaultRouter
from service_comm.webhooks import WebhookReceiver
from .views import EmployeeSyncViewSet

router = DefaultRouter()
router.register(r'sync/employees', EmployeeSyncViewSet, basename='employee-sync')

class HRMWebhookView(WebhookReceiver):
    """Receives webhooks from other services"""
    pass

urlpatterns = [
    path('api/', include(router.urls)),
    path('api/webhook/', HRMWebhookView.as_view(), name='webhook'),
    path('api/health/', health_check, name='health'),
]
'''


# ============================================================================
# EXAMPLE 3: INITIAL SETUP COMMANDS
# ============================================================================

"""
After installing the library, run these commands to set up services:
--------------------------------------------------------------------
"""
SETUP_COMMANDS = '''
# 1. Run migrations
python manage.py migrate service_comm

# 2. Register services (run on each service, or once with all URLs)

# On ERP:
python manage.py service_registry register erp "Enterprise Resource Planning" https://erp.company.com
python manage.py service_registry register hrm "Human Resource Management" https://hrm.company.com
python manage.py service_registry register inventory "Inventory Management" https://inventory.company.com

# 3. Create credential pairs (bidirectional communication)
python manage.py service_registry credential erp hrm --bidirectional
python manage.py service_registry credential erp inventory --bidirectional

# 4. Generate secrets
python manage.py service_registry generate-secret
# Output: SERVICE_SECRET_SOURCE_TO_TARGET=<random-secret>

# 5. Register endpoints (optional, for documentation)
python manage.py service_registry endpoint hrm get_employees /api/sync/employees/ --method GET
python manage.py service_registry endpoint hrm get_employee /api/sync/employees/{id}/ --method GET

# 6. Check health of all services
python manage.py service_registry health

# 7. List all registered services
python manage.py service_registry list
'''


# ============================================================================
# EXAMPLE 4: USAGE PATTERNS
# ============================================================================

"""
Pattern 1: Simple request to another service
"""
PATTERN_SIMPLE_REQUEST = '''
from service_comm.client import ServiceClient

def get_employee_from_hrm(employee_id):
    client = ServiceClient('hrm')
    return client.get(f'/api/employees/{employee_id}/')
'''

"""
Pattern 2: Forward user token (user-context request)
"""
PATTERN_FORWARD_TOKEN = '''
from service_comm.client import ServiceClient

def get_user_profile_from_hrm(request):
    """Get user's own profile from HRM, forwarding their token"""
    client = ServiceClient('hrm')
    
    # Extract token from request
    token = request.META.get('HTTP_AUTHORIZATION', '').replace('Bearer ', '')
    
    # Forward user's token
    return client.get('/api/me/', user_token=token)
'''

"""
Pattern 3: Webhook with retry
"""
PATTERN_WEBHOOK_RETRY = '''
from service_comm.webhooks import WebhookSender

def notify_services_about_order(order):
    """Send order notification to multiple services"""
    
    # Send to ERP (async by default)
    WebhookSender.send(
        target_service='erp',
        event_type='order.created',
        data={'order_id': order.id}
    )
    
    # Send to inventory synchronously (wait for confirmation)
    success = WebhookSender.send(
        target_service='inventory',
        event_type='order.created',
        data={'order_id': order.id, 'items': order.items},
        async_send=False
    )
    
    if not success:
        # Handle immediate failure
        logger.error(f"Failed to notify inventory about order {order.id}")
'''

"""
Pattern 4: Bulk data sync
"""
PATTERN_BULK_SYNC = '''
from service_comm.client import ServiceClient

def sync_all_employees():
    """Sync all employees from HRM to local snapshot"""
    client = ServiceClient('hrm')
    
    # Get all employees
    response = client.get('/api/sync/employees/')
    
    for emp_data in response['data']:
        EmployeeSnapshot.objects.update_or_create(
            reference_id=emp_data['employee_id'],
            defaults={
                'name': emp_data['name'],
                'email': emp_data['email'],
                # ...
            }
        )
    
    return response['count']
'''

"""
Pattern 5: Error handling
"""
PATTERN_ERROR_HANDLING = '''
from service_comm.client import ServiceClient, ServiceClientError, ServiceUnavailableError
from rest_framework.response import Response

def get_data_with_fallback(request):
    try:
        client = ServiceClient('hrm')
        data = client.get('/api/employees/')
        return Response(data)
        
    except ServiceUnavailableError:
        # Service is down - use cached data
        cached = cache.get('employees_cache')
        if cached:
            return Response({'data': cached, 'cached': True})
        return Response(
            {'error': 'Service temporarily unavailable'},
            status=503
        )
        
    except ServiceClientError as e:
        # Other error (4xx, etc.)
        return Response(
            {'error': e.message},
            status=e.status_code or 500
        )
'''