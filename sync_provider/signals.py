import requests
import hmac
import hashlib
import json
import time
import logging
from django.conf import settings
from django.db.models.signals import post_save, post_delete
from django.dispatch import receiver
from business_company.models import Company, CompanyLocation
from employee.models import EmployeeBasicInformation

logger = logging.getLogger(__name__)


def send_push_notification(entity_type, entity_id, action, data):
    """
    Send push notification to ERP webhook using service authentication
    
    Args:
        entity_type (str): Type of entity ('company', 'location', 'employee')
        entity_id: ID of the entity
        action (str): Action performed ('created', 'updated', 'deleted')
        data (dict): Entity data
        
    Returns:
        bool: True if successful, False otherwise
    """
    try:
        webhook_url = settings.ERP_WEBHOOK_URL
        service_name = settings.SERVICE_NAME
        service_secret = settings.SERVICE_AUTH_SECRET
        
        timestamp = str(int(time.time()))
        
        payload = {
            'entity_type': entity_type,
            'entity_id': str(entity_id),
            'action': action,
            'data': data,
            'timestamp': timestamp
        }
        
        body = json.dumps(payload)
        
        # Generate signature: service_name:timestamp:request_body
        message = f"{service_name}:{timestamp}:{body}"
        signature = hmac.new(
            service_secret.encode(),
            message.encode(),
            hashlib.sha256
        ).hexdigest()
        
        headers = {
            'Content-Type': 'application/json',
            'X-Service-Name': service_name,
            'X-Service-Signature': signature,
            'X-Timestamp': timestamp
        }
        
        response = requests.post(
            webhook_url,
            data=body,  # Use 'data' with string body, not 'json'
            headers=headers,
            timeout=10
        )
        
        if response.status_code == 200:
            logger.info(f"Webhook sent successfully: {entity_type} {action} (ID: {entity_id})")
            return True
        else:
            logger.warning(f"Webhook failed: {entity_type} {action} - Status: {response.status_code}")
            return False
        
    except Exception as e:
        # Log the error but don't fail the save operation
        logger.error(f"Webhook notification failed: {str(e)}", exc_info=True)
        return False


@receiver(post_save, sender=Company)
def company_changed(sender, instance, created, **kwargs):
    from .serializers import CompanySerializer
    
    action = 'created' if created else 'updated'
    data = CompanySerializer(instance).data
    
    send_push_notification('company', instance.id, action, data)


@receiver(post_save, sender=CompanyLocation)
def location_changed(sender, instance, created, **kwargs):
    from .serializers import CompanyLocationSerializer
    
    action = 'created' if created else 'updated'
    data = CompanyLocationSerializer(instance).data
    
    send_push_notification('location', instance.id, action, data)


@receiver(post_save, sender=EmployeeBasicInformation)
def employee_changed(sender, instance, created, **kwargs):
    from .serializers import EmployeeSerializer
    
    action = 'created' if created else 'updated'
    data = EmployeeSerializer(instance).data
    
    send_push_notification('employee', instance.employee_id, action, data)


@receiver(post_delete, sender=Company)
def company_deleted(sender, instance, **kwargs):
    send_push_notification('company', instance.id, 'deleted', {'id': instance.id})


@receiver(post_delete, sender=CompanyLocation)
def location_deleted(sender, instance, **kwargs):
    send_push_notification('location', instance.id, 'deleted', {'id': instance.id})


@receiver(post_delete, sender=EmployeeBasicInformation)
def employee_deleted(sender, instance, **kwargs):
    send_push_notification('employee', instance.employee_id, 'deleted', {'employee_id': instance.employee_id})