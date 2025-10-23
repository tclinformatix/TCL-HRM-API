from audit.models import CRUDLog

class AuditLogMixin:
    """Mixin to add audit logging functionality to viewsets"""
    
    def log_action(self, action, instance=None, changes=None):
        """Create an audit log entry"""

        if instance:
            model_name = instance._meta.model_name 
            record_id = str(instance.pk)
        else:
            model_name = getattr(self, 'model', None)
            if model_name:
                model_name = model_name._meta.model_name
            else:
                viewset_name = self.__class__.__name__
                if 'ViewSet' in viewset_name:
                    model_name = viewset_name.replace('ViewSet', '').lower()
                else:
                    model_name = 'unknown'
            record_id = None
        
        print(f"Action: {action}")
        print(f"Instance: {instance}")
        print(f"Model name: {model_name}")
        print(f"Record ID: {record_id}")
        
        ip_address = self.request.META.get('REMOTE_ADDR')
        user_agent = self.request.META.get('HTTP_USER_AGENT', '')
        
        try:
            CRUDLog.objects.create(
                user=self.request.user,
                action=action,
                model_name=model_name,
                record_id=record_id,
                ip_address=ip_address,
                user_agent=user_agent,
                changes=changes or {}  # Ensure changes is never None
            )
            print(f"Audit log created successfully for {action} on {model_name}")
        except Exception as e:
            print(f"Could not save in CRUDLog: {str(e)}")
            
    def get_changes_dict(self, old_instance, new_data):
        """Get dictionary of changes between old and new data"""
        changes = {}
        for key, new_value in new_data.items():
            old_value = getattr(old_instance, key, None)
            if old_value != new_value:
                changes[key] = {
                    'old': str(old_value) if old_value is not None else None,
                    'new': str(new_value) if new_value is not None else None
                }
        return changes


