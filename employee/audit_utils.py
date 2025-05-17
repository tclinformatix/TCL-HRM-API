from django.utils.deprecation import MiddlewareMixin
from audit.models import CRUDLog
import json
from django.contrib.auth import get_user_model

User = get_user_model()

class AuditLogMiddleware(MiddlewareMixin):
    """
    Middleware to capture IP address and user-agent for audit logging.
    This will be used by the viewsets to create audit logs with correct client info.
    """
    
    def process_request(self, request):
        # Store client IP address
        x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
        if x_forwarded_for:
            request.client_ip = x_forwarded_for.split(',')[0]
        else:
            request.client_ip = request.META.get('REMOTE_ADDR')
        
        # Store user agent
        request.client_user_agent = request.META.get('HTTP_USER_AGENT', '')
        
        return None


class AuditLogMixin:
    """
    Mixin for viewsets to create audit logs for CRUD operations.
    """
    
    def get_client_ip(self, request):
        return getattr(request, 'client_ip', None)
    
    def get_client_user_agent(self, request):
        return getattr(request, 'client_user_agent', None)
    
    def log_action(self, request, action, model_name, record_id, changes=None):
        """
        Create an audit log entry for the action
        """
        user = request.user if request.user.is_authenticated else None
        
        CRUDLog.objects.create(
            user=user,
            action=action,
            model_name=model_name,
            record_id=str(record_id),
            ip_address=self.get_client_ip(request),
            user_agent=self.get_client_user_agent(request),
            changes=changes
        )
    
    def _get_object_data(self, obj):
        """
        Get a serializable representation of an object
        """
        if hasattr(self, 'get_serializer'):
            return self.get_serializer(obj).data
        
        # Fallback for when serializer isn't available
        if hasattr(obj, '_meta'):
            data = {}
            for field in obj._meta.fields:
                field_name = field.name
                value = getattr(obj, field_name)
                # Handle special cases like ForeignKey
                if hasattr(field, 'remote_field') and field.remote_field:
                    if value is not None:
                        value = str(value)
                data[field_name] = value
            return data
        
        return str(obj)
    
    def _get_changes(self, old_data, new_data):
        """
        Compare old and new data to identify what changed
        """
        changes = {}
        for key, new_value in new_data.items():
            if key in old_data:
                old_value = old_data[key]
                if old_value != new_value:
                    changes[key] = {
                        'old': old_value,
                        'new': new_value
                    }
            else:
                changes[key] = {
                    'old': None,
                    'new': new_value
                }
        return changes