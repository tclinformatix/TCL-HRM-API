"""
Audit logging for the permission viewsets.

This used to be a private fork of `audit.utils.AuditLogMixin` that had drifted:
it lacked `make_json_serializable`, so any `datetime`, `Decimal` or model
instance in `changes` raised inside the write and was swallowed by a bare
`except` — the audit row was silently lost, which is the worst possible failure
mode for an access-control trail. It also printed instead of logging, and
guessed `model_name` from the viewset class name when no instance was passed.

It now delegates to the shared mixin, keeping the `(action, instance, changes)`
call signature the ~40 existing call sites already use.
"""
import logging

from django.conf import settings

from audit.utils import AuditLogMixin as BaseAuditLogMixin

logger = logging.getLogger(__name__)

# Reads of permission configuration are not interesting, and logging them wrote
# a CRUDLog row on *every* list request — the dominant source of audit noise and
# write load. Opt back in per-environment if a compliance regime demands it.
LOG_READS = getattr(settings, 'PERMISSION_AUDIT_LOG_READS', False)


class AuditLogMixin(BaseAuditLogMixin):
    """
    Adapts the shared audit mixin to the viewsets' `log_action(action, instance,
    changes)` signature, which resolves `model_name`/`record_id` from the
    instance rather than requiring the caller to pass them.
    """

    def log_action(self, action, instance=None, changes=None, operation=None):
        action = (action or '').upper()

        if action == 'READ' and not LOG_READS:
            return

        request = getattr(self, 'request', None)
        if request is None:
            logger.warning("Skipping audit log for %s: no request on %s",
                           action, self.__class__.__name__)
            return

        if instance is not None:
            model_name = instance.__class__.__name__
            record_id = instance.pk
        else:
            # No instance means the row is not addressable and will never show
            # up in that record's history. Callers should pass one; this keeps
            # the entry rather than dropping it, but makes the gap explicit.
            model_name = getattr(self, 'audit_model_name', None) or self.__class__.__name__.replace('ViewSet', '')
            record_id = None
            logger.debug("Audit log for %s on %s has no instance; record_id will be null",
                         action, model_name)

        super().log_action(
            request=request,
            action=action,
            model_name=model_name,
            record_id=record_id,
            changes=changes,
            operation=operation,
        )

    def get_changes_dict(self, old_instance, new_data):
        """
        Diff an existing instance against incoming validated data.

        Kept for the existing call sites; `_get_changes` from the base mixin is
        the right choice when both sides are already dicts.
        """
        changes = {}
        for key, new_value in new_data.items():
            old_value = getattr(old_instance, key, None)
            if old_value != new_value:
                changes[key] = {
                    'old': str(old_value) if old_value is not None else None,
                    'new': str(new_value) if new_value is not None else None,
                }
        return changes
