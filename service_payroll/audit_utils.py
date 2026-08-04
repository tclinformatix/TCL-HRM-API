from audit.models import CRUDLog
from django.utils import timezone
from system_manager.utils.private_user_data import PrivateUserData
from decimal import Decimal

class AuditLogMixin:
    """
    Mixin to add audit logging functionality to ViewSets.
    Tracks all CRUD operations with user, timestamp, and change details.
    """
    
    def log_action(self, request, action, model_name, record_id, changes=None):
        """
        Log CRUD action to audit trail
        
        Args:
            request: HTTP request object
            action: Action type ('CREATE', 'READ', 'UPDATE', 'DELETE')
            model_name: Name of the model being operated on
            record_id: ID or identifier of the record
            changes: Dictionary of changes made (for CREATE/UPDATE/DELETE)
        """
        try:
            # Get user from request
            user = request.user if request.user.is_authenticated else None
            
            # Get IP address
            ip_address = PrivateUserData._get_client_ip(request)
            
            # Get user agent
            user_agent = request.META.get('HTTP_USER_AGENT', '')
            
            if changes:
                changes = self._convert_decimals_to_strings(changes)
            
            # Create audit log entry
            CRUDLog.objects.create(
                user=user,
                action=action,
                model_name=model_name,
                record_id=str(record_id),
                timestamp=timezone.now(),
                ip_address=ip_address,
                user_agent=user_agent,
                changes=changes
            )
        except Exception as e:
            # Log the error but don't fail the main operation
            print(f"Failed to create audit log: {str(e)}")

    def _convert_decimals_to_strings(self, data):
        if isinstance(data, dict):
            return {
                key: self._convert_decimals_to_strings(value)
                for key, value in data.items()
            }

        elif isinstance(data, list):
            return [
                self._convert_decimals_to_strings(item)
                for item in data
            ]

        elif isinstance(data, set):
            return [
                self._convert_decimals_to_strings(item)
                for item in sorted(data)
            ]

        elif isinstance(data, Decimal):
            return str(data)

        elif hasattr(data, "_meta"):
            # Convert Django model instances to string
            return str(data)

        return data
    
    def _get_changes(self, old_data, new_data):
        """
        Compare old and new data to identify changes
        
        Args:
            old_data: Dictionary of old field values
            new_data: Dictionary of new field values
            
        Returns:
            Dictionary containing changed fields with old and new values
        """
        changes = {}
        
        # Get all unique keys from both dictionaries
        all_keys = set(old_data.keys()) | set(new_data.keys())
        
        for key in all_keys:
            old_value = old_data.get(key)
            new_value = new_data.get(key)
            
            # Skip timestamp fields and ID fields for change tracking
            if key in ['created_at', 'updated_at', 'id']:
                continue
            
            # Compare values (handle None values)
            if old_value != new_value:
                changes[key] = {
                    'old': old_value,
                    'new': new_value
                }
        
        return changes if changes else None