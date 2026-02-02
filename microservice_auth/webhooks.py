"""
Service Communication - Webhooks

Webhook system for push notifications between services.
Supports async delivery, retries, and dead letter queue.

Usage - Sending:
    from microservice_auth.webhooks import WebhookSender
    
    # Send to specific service
    WebhookSender.send(
        target_service='erp',
        event_type='employee.created',
        data={'employee_id': '123', 'name': 'John'}
    )
    
    # Send to all services subscribed to event
    WebhookSender.broadcast(
        event_type='company.updated',
        data={'company_id': '456'}
    )

Usage - Receiving:
    from microservice_auth.webhooks import WebhookReceiver, webhook_handler
    
    # Register handler for event type
    @webhook_handler('employee.created')
    def handle_employee_created(data, source_service):
        # Process the event
        Employee.objects.create(**data)
    
    # In views.py
    class WebhookView(WebhookReceiver):
        pass
    
    # In urls.py
    path('webhook/', WebhookView.as_view(), name='webhook'),
"""

import json
import logging
import threading
from typing import Dict, Any, List, Callable, Optional
from functools import wraps
from django.conf import settings
from django.utils import timezone
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status

from .client import ServiceClient, ServiceClientError
from .authentication import ServiceAuthentication
from .registry import ServiceRegistry

logger = logging.getLogger(__name__)

# Registry for webhook handlers
_webhook_handlers: Dict[str, List[Callable]] = {}

def webhook_handler(event_type: str):
    """
    Decorator to register a webhook handler for an event type
    
    Usage:
        @webhook_handler('employee.created')
        def handle_employee_created(data, source_service):
            print(f"Employee created by {source_service}: {data}")
    
    Args:
        event_type: Event type to handle (e.g., 'employee.created')
    
    Returns:
        Decorator function
    """
    def decorator(func: Callable):
        if event_type not in _webhook_handlers:
            _webhook_handlers[event_type] = []
        _webhook_handlers[event_type].append(func)
        
        logger.debug(f"Registered webhook handler for '{event_type}': {func.__name__}")
        
        @wraps(func)
        def wrapper(*args, **kwargs):
            return func(*args, **kwargs)
        return wrapper
    return decorator


def get_handlers(event_type: str) -> List[Callable]:
    """
    Get registered handlers for an event type
    
    Args:
        event_type: Event type
    
    Returns:
        List of handler functions
    """
    return _webhook_handlers.get(event_type, [])

class WebhookSender:
    """
    Send webhooks to other services
    
    Features:
    - Sync and async sending
    - Automatic retry on failure
    - Event logging
    """
    
    @classmethod
    def send(
        cls,
        target_service: str,
        event_type: str,
        data: Dict[str, Any],
        endpoint: str = '/api/webhook/',
        async_send: bool = True,
        retry_count: int = 3
    ) -> bool:
        """
        Send webhook to a specific service
        
        Args:
            target_service: Name of target service
            event_type: Event type (e.g., 'employee.created')
            data: Event data
            endpoint: Webhook endpoint on target service
            async_send: If True, send in background thread
            retry_count: Number of retries on failure
        
        Returns:
            True if sent successfully (or queued for async)
        """
        payload = {
            'event_type': event_type,
            'timestamp': timezone.now().isoformat(),
            'source_service': ServiceRegistry.get_current_service_name(),
            'data': data
        }
        
        if async_send:
            thread = threading.Thread(
                target=cls._send_sync,
                args=(target_service, endpoint, payload, retry_count)
            )
            thread.daemon = True
            thread.start()
            
            logger.debug(f"Webhook queued: {event_type} -> {target_service}")
            return True
        else:
            return cls._send_sync(target_service, endpoint, payload, retry_count)
    
    @classmethod
    def _send_sync(
        cls,
        target_service: str,
        endpoint: str,
        payload: Dict[str, Any],
        retry_count: int
    ) -> bool:
        """
        Send webhook synchronously with retries
        
        Args:
            target_service: Target service name
            endpoint: Webhook endpoint
            payload: Webhook payload
            retry_count: Number of retries
        
        Returns:
            True if successful
        """
        try:
            client = ServiceClient(target_service, retry_count=retry_count)
            response = client.post(endpoint, data=payload)
            
            logger.info(
                f"Webhook sent: {payload['event_type']} -> {target_service}",
                extra={
                    'event_type': 'webhook_sent',
                    'target': target_service,
                    'event': payload['event_type']
                }
            )
            return True
            
        except ServiceClientError as e:
            logger.error(
                f"Webhook failed: {payload['event_type']} -> {target_service}: {e.message}",
                extra={
                    'event_type': 'webhook_failed',
                    'target': target_service,
                    'event': payload['event_type'],
                    'error': e.message
                }
            )
            
            # Store in dead letter queue
            cls._store_failed_webhook(target_service, payload, str(e))
            return False
            
        except Exception as e:
            logger.error(
                f"Webhook error: {payload['event_type']} -> {target_service}: {e}",
                exc_info=True
            )
            cls._store_failed_webhook(target_service, payload, str(e))
            return False
    
    @classmethod
    def broadcast(
        cls,
        event_type: str,
        data: Dict[str, Any],
        endpoint: str = '/api/webhook/',
        exclude_services: List[str] = None
    ) -> Dict[str, bool]:
        """
        Broadcast webhook to all active services
        
        Args:
            event_type: Event type
            data: Event data
            endpoint: Webhook endpoint
            exclude_services: Services to exclude from broadcast
        
        Returns:
            Dict mapping service names to success status
        """
        current_service = ServiceRegistry.get_current_service_name()
        exclude = set(exclude_services or [])
        exclude.add(current_service)  # Don't send to self
        
        results = {}
        
        for service in ServiceRegistry.list_services(active_only=True):
            if service.name not in exclude:
                results[service.name] = cls.send(
                    target_service=service.name,
                    event_type=event_type,
                    data=data,
                    endpoint=endpoint
                )
        
        return results
    
    @classmethod
    def _store_failed_webhook(
        cls,
        target_service: str,
        payload: Dict[str, Any],
        error: str
    ):
        """
        Store failed webhook for later retry
        
        Args:
            target_service: Target service name
            payload: Webhook payload
            error: Error message
        """
        try:
            from .models import FailedWebhook
            
            FailedWebhook.objects.create(
                target_service=target_service,
                event_type=payload['event_type'],
                payload=payload,
                error_message=error
            )
        except Exception as e:
            logger.error(f"Failed to store failed webhook: {e}")

class WebhookReceiver(APIView):
    """
    Base view for receiving webhooks from other services
    
    Usage:
        # In views.py
        from microservice_auth.webhooks import WebhookReceiver
        
        class MyWebhookView(WebhookReceiver):
            pass
        
        # In urls.py
        path('webhook/', MyWebhookView.as_view(), name='webhook'),
        
        # Register handlers elsewhere
        from microservice_auth.webhooks import webhook_handler
        
        @webhook_handler('employee.created')
        def handle_employee(data, source_service):
            pass
    """
    
    authentication_classes = [ServiceAuthentication]
    permission_classes = []  # Service auth is sufficient
    
    def post(self, request):
        """
        Handle incoming webhook
        
        Expected payload:
        {
            "event_type": "employee.created",
            "timestamp": "2024-01-15T10:30:00Z",
            "source_service": "hrm",
            "data": { ... }
        }
        """
        try:
            # Get source service from authentication
            source_service = getattr(request, 'service_name', 'unknown')
            
            # Parse payload
            event_type = request.data.get('event_type')
            data = request.data.get('data', {})
            timestamp = request.data.get('timestamp')
            
            if not event_type:
                return Response(
                    {'error': 'Missing event_type'},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            logger.info(
                f"Webhook received: {event_type} from {source_service}",
                extra={
                    'event_type': 'webhook_received',
                    'source': source_service,
                    'event': event_type
                }
            )
            
            # Get handlers for this event type
            handlers = get_handlers(event_type)
            
            if not handlers:
                logger.warning(f"No handlers for webhook event: {event_type}")
                return Response({
                    'status': 'no_handler',
                    'event_type': event_type
                })
            
            # Execute handlers
            results = []
            for handler in handlers:
                try:
                    result = handler(data, source_service)
                    results.append({
                        'handler': handler.__name__,
                        'status': 'success',
                        'result': result
                    })
                except Exception as e:
                    logger.error(
                        f"Webhook handler error: {handler.__name__}: {e}",
                        exc_info=True
                    )
                    results.append({
                        'handler': handler.__name__,
                        'status': 'error',
                        'error': str(e)
                    })
            
            return Response({
                'status': 'processed',
                'event_type': event_type,
                'handlers_executed': len(results),
                'results': results
            })
            
        except Exception as e:
            logger.error(f"Webhook processing error: {e}", exc_info=True)
            return Response(
                {'error': 'Webhook processing failed'},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )

class WebhookRetryManager:
    """
    Manager for retrying failed webhooks
    
    Usage:
        # In a management command or celery task
        from microservice_auth.webhooks import WebhookRetryManager
        
        # Retry all failed webhooks
        WebhookRetryManager.retry_all()
        
        # Retry webhooks for specific service
        WebhookRetryManager.retry_for_service('erp')
    """
    
    @classmethod
    def retry_all(cls, max_retries: int = 5) -> Dict[str, int]:
        """
        Retry all failed webhooks
        
        Args:
            max_retries: Maximum retry attempts before giving up
        
        Returns:
            Dict with counts: {'retried': N, 'succeeded': N, 'failed': N}
        """
        try:
            from .models import FailedWebhook
        except ImportError:
            logger.warning("FailedWebhook model not available")
            return {'retried': 0, 'succeeded': 0, 'failed': 0}
        
        results = {'retried': 0, 'succeeded': 0, 'failed': 0}
        
        failed_webhooks = FailedWebhook.objects.filter(
            retry_count__lt=max_retries,
            resolved=False
        )
        
        for webhook in failed_webhooks:
            results['retried'] += 1
            
            success = WebhookSender._send_sync(
                target_service=webhook.target_service,
                endpoint='/api/webhook/',
                payload=webhook.payload,
                retry_count=1
            )
            
            if success:
                webhook.resolved = True
                webhook.resolved_at = timezone.now()
                webhook.save()
                results['succeeded'] += 1
            else:
                webhook.retry_count += 1
                webhook.last_retry_at = timezone.now()
                webhook.save()
                results['failed'] += 1
        
        logger.info(f"Webhook retry completed: {results}")
        return results
    
    @classmethod
    def retry_for_service(cls, service_name: str, max_retries: int = 5) -> Dict[str, int]:
        """
        Retry failed webhooks for a specific service
        
        Args:
            service_name: Target service name
            max_retries: Maximum retry attempts
        
        Returns:
            Dict with counts
        """
        try:
            from .models import FailedWebhook
        except ImportError:
            return {'retried': 0, 'succeeded': 0, 'failed': 0}
        
        results = {'retried': 0, 'succeeded': 0, 'failed': 0}
        
        failed_webhooks = FailedWebhook.objects.filter(
            target_service=service_name,
            retry_count__lt=max_retries,
            resolved=False
        )
        
        for webhook in failed_webhooks:
            results['retried'] += 1
            
            success = WebhookSender._send_sync(
                target_service=webhook.target_service,
                endpoint='/api/webhook/',
                payload=webhook.payload,
                retry_count=1
            )
            
            if success:
                webhook.resolved = True
                webhook.resolved_at = timezone.now()
                webhook.save()
                results['succeeded'] += 1
            else:
                webhook.retry_count += 1
                webhook.last_retry_at = timezone.now()
                webhook.save()
                results['failed'] += 1
        
        return results
    
    @classmethod
    def cleanup_old(cls, days: int = 30) -> int:
        """
        Clean up old resolved webhooks
        
        Args:
            days: Delete webhooks older than this many days
        
        Returns:
            Number of deleted records
        """
        try:
            from .models import FailedWebhook
            from datetime import timedelta
            
            cutoff = timezone.now() - timedelta(days=days)
            deleted, _ = FailedWebhook.objects.filter(
                resolved=True,
                resolved_at__lt=cutoff
            ).delete()
            
            logger.info(f"Cleaned up {deleted} old webhooks")
            return deleted
        except ImportError:
            return 0