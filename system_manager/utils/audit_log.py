import logging

from audit.models import CRUDLog
from audit.utils import get_actor_display_name
from django.db import transaction
from django.utils import timezone
from system_manager.utils.private_user_data import PrivateUserData

logger = logging.getLogger(__name__)


class AuditLogMixin:
    """
    Mixin to add audit logging functionality to ViewSets.
    Tracks all CRUD operations with user, timestamp, and change details.
    """

    def log_action(self, request, action, model_name, record_id, changes=None, operation=None):
        """
        Log CRUD action to audit trail

        Args:
            request: HTTP request object
            action: Action type ('CREATE', 'READ', 'UPDATE', 'DELETE')
            model_name: Name of the model being operated on
            record_id: ID or identifier of the record
            changes: Dictionary of changes made (for CREATE/UPDATE/DELETE)
            operation: Optional one-line description; the history view shows it
                as the entry's headline instead of the bare action name.

        Never raises: audit logging must not fail the operation it is recording.

        The ``atomic`` block below is what makes that promise true. Almost every caller runs
        inside a transaction, and on PostgreSQL a failed statement aborts the whole
        transaction — so catching the exception here was not enough. The INSERT had already
        poisoned the transaction, and the *next* query, somewhere in the caller, died with a
        confusing ``TransactionManagementError`` that pointed nowhere near the audit log.
        Wrapping the INSERT in its own savepoint means a failure rolls back only the INSERT
        and the caller's transaction survives intact.
        """
        try:
            # Get user from request. Tolerates an unauthenticated or absent user — service
            # calls and management commands have neither, and CRUDLog allows a null user.
            user = getattr(request, 'user', None)
            if user is not None and not getattr(user, 'is_authenticated', False):
                user = None

            # Get IP address
            ip_address = PrivateUserData._get_client_ip(request)

            # Get user agent
            user_agent = getattr(request, 'META', {}).get('HTTP_USER_AGENT', '')

            if changes:
                changes = self._convert_decimals_to_strings(changes)

            # A request that carries its own headline (a change applied from an approved
            # onboarding request) stamps it on every entry it causes.
            headline = getattr(request, 'audit_operation', None)
            if operation is None and isinstance(headline, str):
                operation = headline

            # Savepoint: see the docstring. Without it a failed INSERT takes the caller's
            # transaction down with it.
            with transaction.atomic():
                CRUDLog.objects.create(
                    user=user,
                    # `CRUDLog.user` is SET_NULL, so once the actor's account is
                    # removed the FK is NULL and this cached label is the only
                    # remaining record of who performed the action. The mixin in
                    # `audit/utils.py` has always captured it; this one did not,
                    # so every module moved onto this newer mixin was quietly
                    # writing audit rows that could not answer "who did this?".
                    user_display_name=get_actor_display_name(user),
                    action=action,
                    operation=operation,
                    model_name=model_name,
                    record_id=str(record_id),
                    timestamp=timezone.now(),
                    ip_address=ip_address,
                    user_agent=user_agent,
                    changes=changes
                )
        except Exception as e:
            # Log the error but don't fail the main operation
            logger.warning(
                "Failed to create audit log for %s %s on %s: %s",
                action, record_id, model_name, e,
            )

    def _convert_decimals_to_strings(self, data):
        """Convert Decimal, date and time values to strings for JSON serialization"""
        if isinstance(data, dict):
            return {key: self._convert_decimals_to_strings(value) for key, value in data.items()}
        elif isinstance(data, list):
            return [self._convert_decimals_to_strings(item) for item in data]
        elif hasattr(data, '_meta') and hasattr(data._meta, 'get_field'):
            # Handle Decimal fields in Django model instances
            return str(data)
        else:
            from datetime import date, time
            from decimal import Decimal
            if isinstance(data, Decimal):
                return str(data)
            if isinstance(data, (date, time)):
                return data.isoformat()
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