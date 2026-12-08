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

    **Every event may arrive more than once, late, or for a record that has moved on.**
    ERP retries a callback it could not deliver, ``reconcile_signatory_states`` replays
    decisions HRM missed, and a chain can resolve for a record that has since been paid.
    A handler therefore has to decide from the record's *current* status whether the event
    still applies — locking the row while it does, so two deliveries of the same decision
    cannot both pass the check — and must never let a notification failure undo, or fail,
    a state change it has already committed.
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

    def approval_refusal(self, hrm_object_id):
        """
        Why the task may not be approved right now, or None.

        ERP asks this (``SignatoryApprovalPrecheckView``) before it records an approval or
        an override-approve, so a refusal reaches the approver as an error instead of being
        discovered after the decision already stands in ERP. Read-only: it must not change
        the record.
        """
        return None

    def rejection_refusal(self, hrm_object_id):
        """
        Why the task may not be rejected right now, or None.

        The same question for a rejection or an override-reject
        (``SignatoryRejectionPrecheckView``): a record whose effects cannot be undone
        refuses here, so ERP does not record a rejection HRM would ignore. Read-only.
        """
        return None

    # ------------------------------------------------------------------ helpers

    @staticmethod
    def actor_employee(payload):
        """
        The HRM employee who took the deciding action, or None.

        Never raises. The handlers used ``.get()``, so an actor ERP knew but HRM did not —
        someone not yet synced, or an override by an ERP-only user — raised *after* the
        status was already written: an advance ended APPROVED with no approver, and a loan
        stayed PENDING while ERP recorded it approved.
        """
        actor = (payload or {}).get('actor')
        if not actor:
            return None
        from employee.models import EmployeeBasicInformation
        employee = EmployeeBasicInformation.objects.filter(employee_id=str(actor)).first()
        if employee is None:
            logger.warning("Signatory actor %s has no HRM employee record; approver left blank.", actor)
        return employee

    @staticmethod
    def notify_safely(label, send):
        """
        Run ``send`` and swallow its failure.

        Notifications are the tail of a handler, after the record's state is committed. A
        failure there used to escape as a 500 to ERP — which then reported the delivery as
        failed for a decision HRM had in fact applied.
        """
        try:
            send()
        except Exception:
            logger.exception(
                "Signatory notification failed (%s). The record's own state is already "
                "committed and is unaffected.", label,
            )

    @staticmethod
    def refuse(task_type, hrm_object_id, event, current_status, reason=''):
        """Record that an event was ignored because the record is past the point it applies to."""
        logger.error(
            "Ignoring ERP %s for %s:%s — the record is %s. %s",
            event, task_type, hrm_object_id, current_status, reason,
        )


def register_task_handler(task_type, handler: SignatoryTaskHandler):
    if task_type in _handlers:
        logger.warning("Overwriting signatory task handler for '%s'", task_type)
    _handlers[task_type] = handler


def get_task_handler(task_type):
    return _handlers.get(task_type)
