import json
from datetime import date, datetime
from audit.models import CRUDLog
from django.utils import timezone
from system_manager.utils.private_user_data import PrivateUserData

class JSONDateEncoder(json.JSONEncoder):
    """JSON encoder that can handle dates and datetimes"""
    def default(self, obj):
        if isinstance(obj, (date, datetime)):
            return obj.isoformat()
        return super().default(obj)

class AuditLogMixin:
    """
    Mixin to provide audit logging functionality for views.
    """
    def log_action(self, request, action, model_name, record_id, changes=None):
        """
        Log a CRUD action to the audit log.
        
        Args:
            request: The request object
            action: The action performed (CREATE, READ, UPDATE, DELETE)
            model_name: The name of the model being operated on
            record_id: The ID of the record being operated on
            changes: Optional dictionary of changes made (for UPDATE/DELETE)
        """
        try:
            # Get the user's IP address
            ip_address = PrivateUserData._get_client_ip(request)
            
            # Get the user agent
            user_agent = request.META.get('HTTP_USER_AGENT', '')
            
            # Create the audit log entry - serialize changes with custom encoder
            if changes:
                changes_json = json.dumps(changes, cls=JSONDateEncoder)
                changes = json.loads(changes_json)
            
            CRUDLog.objects.create(
                user=request.user,
                action=action,
                model_name=model_name,
                record_id=str(record_id),
                timestamp=timezone.now(),
                ip_address=ip_address,
                user_agent=user_agent,
                changes=changes
            )
        except Exception as e:
            # Log the error but don't block the main request
            print(f"Error creating audit log: {str(e)}")
    
    def _get_changes(self, old_data, new_data):
        """
        Compare old and new data to determine changes.
        
        Args:
            old_data: Dictionary containing old field values
            new_data: Dictionary containing new field values
            
        Returns:
            Dictionary with changed fields as keys and dicts of old/new values
        """
        changes = {}
        
        # Find fields that exist in both dictionaries and have changed
        for key in set(old_data.keys()) & set(new_data.keys()):
            if old_data[key] != new_data[key]:
                changes[key] = {
                    'old': old_data[key],
                    'new': new_data[key]
                }
        
        # Find fields that exist only in the old data (were removed)
        for key in set(old_data.keys()) - set(new_data.keys()):
            changes[key] = {
                'old': old_data[key],
                'new': None
            }
        
        # Find fields that exist only in the new data (were added)
        for key in set(new_data.keys()) - set(old_data.keys()):
            changes[key] = {
                'old': None,
                'new': new_data[key]
            }
        
        return changes