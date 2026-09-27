> **Status (2026-09):** only the service registry (models, `registry.py`,
> `config.py`, the `service_registry` command) and `client.py` (used by the admin
> health check) remain. The webhook sender/receiver and this package's own
> `ServiceAuthentication` were removed: nothing sent or routed them, and that
> authentication class let requests without service headers through. Service calls
> between HRM and ERP are signed with `authentication/utils/service_signing.py`.

# Service Communication Library

A generic, reusable Django library for secure service-to-service communication in microservice architectures.

## Features

- **Dynamic Service Registry**: Database-backed service URLs with caching
- **Secure Authentication**: HMAC-SHA256 signed requests with unique secrets per service pair
- **DRF Integration**: Authentication classes for Django REST Framework
- **Webhook System**: Push notifications with retry logic and dead letter queue
- **Request Logging**: Track all inter-service communication
- **Health Checking**: Monitor service availability

## Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                    Service Communication Layer                   │
├─────────────────────────────────────────────────────────────────┤
│                                                                  │
│  ┌──────────┐     ServiceClient      ┌──────────┐               │
│  │   ERP    │ ◄──────────────────►   │   HRM    │               │
│  └──────────┘                        └──────────┘               │
│       ▲                                   ▲                      │
│       │         ServiceClient             │                      │
│       └───────────────┬───────────────────┘                      │
│                       ▼                                          │
│                 ┌──────────┐                                     │
│                 │Inventory │                                     │
│                 └──────────┘                                     │
│                                                                  │
│  Components:                                                     │
│  • ServiceClient - Make requests TO other services               │
│  • ServiceAuthentication - Validate requests FROM other services │
│  • ServiceRegistry - Dynamic service discovery                   │
│  • WebhookSender/Receiver - Async push notifications             │
│                                                                  │
└─────────────────────────────────────────────────────────────────┘
```

## Installation

1. Copy the `service_comm` folder to your Django project
2. Add to `INSTALLED_APPS`:

```python
INSTALLED_APPS = [
    ...
    'service_comm',
]
```

3. Run migrations:

```bash
python manage.py migrate service_comm
```

## Configuration

### settings.py

```python
# Required: Your service name
SERVICE_NAME = 'erp'

# Required: Services allowed to call your service
ALLOWED_SERVICES = ['hrm', 'inventory', 'accounting']

# Optional: Override defaults
SERVICE_COMM = {
    'REQUEST_TIMEOUT': 10,        # Request timeout in seconds
    'REQUEST_RETRY_COUNT': 3,     # Number of retries
    'TIMESTAMP_TOLERANCE': 300,   # Max age of request (5 min)
    'LOG_TO_DATABASE': True,      # Log requests to DB
}
```

### Environment Variables

Each service pair needs a unique shared secret:

```bash
# For ERP calling HRM
SERVICE_SECRET_ERP_TO_HRM=your-secret-here

# For HRM calling ERP (can be the same or different)
SERVICE_SECRET_HRM_TO_ERP=your-secret-here

# Generate secrets with:
python manage.py service_registry generate-secret
```

### Register Services

```bash
# Register services
python manage.py service_registry register erp "Enterprise Resource Planning" https://erp.company.com
python manage.py service_registry register hrm "Human Resource Management" https://hrm.company.com

# Create bidirectional credentials
python manage.py service_registry credential erp hrm --bidirectional

# Check health
python manage.py service_registry health

# List services
python manage.py service_registry list
```

## Usage

### Making Requests to Other Services

```python
from service_comm import ServiceClient

# Create client for target service
client = ServiceClient('hrm')

# GET request
employees = client.get('/api/employees/')

# POST request
result = client.post('/api/employees/', data={'name': 'John Doe'})

# With query parameters
filtered = client.get('/api/employees/', params={'department': 'IT'})

# Forward user token (for user-context requests)
token = request.META.get('HTTP_AUTHORIZATION', '').replace('Bearer ', '')
profile = client.get('/api/me/', user_token=token)
```

### Validating Incoming Service Requests

```python
from rest_framework import viewsets
from rest_framework.permissions import AllowAny
from service_comm import ServiceAuthentication

class EmployeeSyncViewSet(viewsets.ViewSet):
    """Endpoint for other services to sync data"""
    authentication_classes = [ServiceAuthentication]
    permission_classes = [AllowAny]  # Service auth is sufficient
    
    def list(self, request):
        # request.service_name contains the calling service
        print(f"Request from: {request.service_name}")
        return Response({'employees': [...]})
```

### Combined Service + User Authentication

```python
from service_comm import ServiceOrUserAuthentication

class MyViewSet(viewsets.ViewSet):
    """Accept both service and user requests"""
    authentication_classes = [ServiceOrUserAuthentication]
    
    def list(self, request):
        if hasattr(request, 'service_name'):
            # Request from another service
            return self.handle_service_request(request)
        else:
            # Request from a user
            return self.handle_user_request(request)
```

### Sending Webhooks

```python
from service_comm import WebhookSender

# Send to specific service (async by default)
WebhookSender.send(
    target_service='erp',
    event_type='employee.created',
    data={'employee_id': '123', 'name': 'John'}
)

# Send synchronously
success = WebhookSender.send(
    target_service='erp',
    event_type='employee.created',
    data={'employee_id': '123'},
    async_send=False
)

# Broadcast to all services
WebhookSender.broadcast(
    event_type='company.updated',
    data={'company_id': '456'}
)
```

### Receiving Webhooks

```python
# views.py
from service_comm import WebhookReceiver

class MyWebhookView(WebhookReceiver):
    pass

# urls.py
urlpatterns = [
    path('api/webhook/', MyWebhookView.as_view(), name='webhook'),
]

# handlers.py (register handlers anywhere in your app)
from service_comm import webhook_handler

@webhook_handler('employee.created')
def handle_employee_created(data, source_service):
    """Handle employee created event"""
    EmployeeSnapshot.objects.create(
        reference_id=data['employee_id'],
        name=data['name'],
        source=source_service
    )
    return {'status': 'created'}

@webhook_handler('employee.updated')
def handle_employee_updated(data, source_service):
    """Handle employee updated event"""
    EmployeeSnapshot.objects.filter(
        reference_id=data['employee_id']
    ).update(name=data['name'])
```

### Error Handling

```python
from service_comm import (
    ServiceClient,
    ServiceClientError,
    ServiceUnavailableError
)

try:
    client = ServiceClient('hrm')
    data = client.get('/api/employees/')
    
except ServiceUnavailableError:
    # Service is down after all retries
    return Response({'error': 'HRM service unavailable'}, status=503)
    
except ServiceClientError as e:
    # Other error (4xx, auth failure, etc.)
    return Response({'error': e.message}, status=e.status_code or 500)
```

## Django Admin

The library includes admin interfaces for:
- **Services**: View/edit registered services
- **Endpoints**: Document available endpoints
- **Credentials**: Manage service pairs
- **Request Logs**: Debug inter-service communication
- **Failed Webhooks**: View and retry failed webhooks

## Management Commands

```bash
# Register a service
python manage.py service_registry register <name> <display_name> <url>

# List all services
python manage.py service_registry list

# Check service health
python manage.py service_registry health

# Create credential pair
python manage.py service_registry credential <source> <target> [--bidirectional]

# Generate secure secret
python manage.py service_registry generate-secret

# Register an endpoint (for documentation)
python manage.py service_registry endpoint <service> <name> <path> [--method GET]

# Clear registry cache
python manage.py service_registry clear-cache
```

## Security

- **HMAC-SHA256 Signing**: All requests are signed with shared secrets
- **Timestamp Validation**: Prevents replay attacks (5-minute window)
- **Service Whitelisting**: Only allowed services can authenticate
- **Unique Secrets**: Each service pair has its own secret
- **Constant-Time Comparison**: Prevents timing attacks

## File Structure

```
service_comm/
├── __init__.py          # Public API exports
├── models.py            # Database models
├── registry.py          # Service discovery
├── client.py            # HTTP client
├── authentication.py    # DRF auth classes
├── webhooks.py          # Webhook system
├── config.py            # Configuration
├── admin.py             # Django admin
├── examples.py          # Integration examples
└── management/
    └── commands/
        └── service_registry.py  # CLI commands
```

## Integration with Your Existing Code

This library is designed to work alongside your existing authentication system:

1. **For user requests**: Continue using your `HRMJWTAuthentication`
2. **For service requests**: Add `ServiceAuthentication` 
3. **For both**: Use `ServiceOrUserAuthentication`

Your existing `service_auth.py` logic is preserved and enhanced with:
- Database-backed service registry
- Automatic request logging
- Webhook system
- Management commands
