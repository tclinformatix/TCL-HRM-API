"""
Registry mapping an HRM task_type key (e.g. "salary_advance") to the handler
that knows how to update the real HRM record when ERP reports a signatory
state change.

Adding a new HRM workflow to the ERP signatory engine means: register a
task_type in ERP's HRMTaskType table (data, not code — see hrm_bridge app in
the ERP project), push snapshots with that same key, and register a handler
here. Nothing else in the bridge changes.
"""

import logging

logger = logging.getLogger(__name__)

_handlers = {}


class SignatoryTaskHandler:
    """
    Subclass and implement the methods relevant to your workflow. Any method
    left as the default no-op is simply skipped when that event arrives.
    """

    def on_layer_advanced(self, hrm_object_id, pending_approvers, payload):
        """Called after every individual layer resolves — typically used to
        notify pending_approvers. `payload` is the full callback body."""
        pass

    def on_approved(self, hrm_object_id, payload):
        """Called once, when the whole task is fully approved."""
        pass

    def on_rejected(self, hrm_object_id, payload):
        """Called once, when the task is rejected (at any layer)."""
        pass


def register_task_handler(task_type, handler: SignatoryTaskHandler):
    if task_type in _handlers:
        logger.warning("Overwriting signatory task handler for '%s'", task_type)
    _handlers[task_type] = handler


def get_task_handler(task_type):
    return _handlers.get(task_type)
