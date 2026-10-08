"""
Keep ERP's copy of an HRM task's status (``HRMTaskSnapshot.status``) honest.

ERP decides whether a signatory may still approve or reject an HRM task by reading that
snapshot (``ERPSignatoryApprovalUtils.get_main_status``). Nothing wrote it after
``create_approvals`` set it to ``pending``, so every HRM task read ``pending`` forever and
ERP's "already ..., cannot approve now" guard never fired for any of them. A payroll run
that was already PAID stayed approvable in ERP, and approving it would have handed HRM an
``approved`` callback for money that had already left.

Responsibility is split so that a late delivery can never do harm:

* ERP writes the statuses it is the authority for, synchronously, at the moment it knows
  them — ``pending`` when a chain is created or reset, ``approved``/``rejected`` when it
  resolves.
* HRM pushes the statuses only it can know: the ones that mean money has moved or the
  record is closed (``paid``, ``disbursed``, ``completed``, ``cancelled``), and the status a
  record returns to when one of those is undone (a reversed disbursement goes back to
  ``approved``). Closing statuses can only *block* signatory action, so a push that lands
  late blocks late; it never refuses a legitimate approval.

The push rides the existing outbox (``push_hrm_task``) with ``status_only`` set, so ERP
updates a snapshot that already exists and never creates one for a record nobody submitted.
"""

import logging

from django.db.models.signals import post_save, pre_save

from .push import build_hrm_task_data, push_hrm_task

logger = logging.getLogger(__name__)

#: ERP ``TASK_STATUS_CHOICES`` keys that close a task to any further signatory action.
ERP_PAID = 'paid'
ERP_DISBURSED = 'disbursed'
ERP_COMPLETED = 'completed'
ERP_CANCELLED = 'cancelled'
CLOSING_ERP_STATUSES = frozenset({ERP_PAID, ERP_DISBURSED, ERP_COMPLETED, ERP_CANCELLED})

_registrations = {}


def register_status_sync(task_type, model, mapping, company_getter, status_field='status'):
    """
    Mirror ``model``'s closing statuses into ERP for ``task_type``.

    ``mapping`` is ``{hrm_status: erp_status}`` covering every HRM status the record can
    reach. Only transitions *into* or *out of* a closing status are pushed; everything
    else ERP already writes itself. ``company_getter(instance)`` returns the HRM company id.
    ``status_field`` names the model field holding the status.
    """
    _registrations[task_type] = {
        'model': model,
        'mapping': dict(mapping),
        'company_getter': company_getter,
        'status_field': status_field,
    }
    uid = f'signatory_status_sync:{task_type}'
    pre_save.connect(_remember_previous_status(status_field), sender=model,
                     dispatch_uid=f'{uid}:pre', weak=False)
    post_save.connect(_push_on_transition(task_type), sender=model,
                      dispatch_uid=f'{uid}:post', weak=False)


def registered_task_types():
    return dict(_registrations)


def status_of(task_type, instance):
    """``instance``'s HRM status, read from the field its registration names."""
    registration = _registrations.get(task_type)
    status_field = registration['status_field'] if registration else 'status'
    return getattr(instance, status_field, None)


def erp_status_for(task_type, hrm_status):
    registration = _registrations.get(task_type)
    if registration is None:
        return None
    return registration['mapping'].get(hrm_status)


def is_closing(task_type, hrm_status):
    return erp_status_for(task_type, hrm_status) in CLOSING_ERP_STATUSES


def status_event_data(task_type, instance):
    """The ``hrm_task`` body announcing ``instance``'s current status, or None if unmapped."""
    registration = _registrations.get(task_type)
    if registration is None:
        return None
    erp_status = registration['mapping'].get(status_of(task_type, instance))
    if erp_status is None:
        return None
    return build_hrm_task_data(
        task_type, instance.pk, registration['company_getter'](instance),
        status=erp_status, status_only=True,
    )


def push_status(task_type, instance):
    """Queue ``instance``'s current status for ERP. Returns the ERP status, or None."""
    data = status_event_data(task_type, instance)
    if data is None:
        return None
    push_hrm_task(
        task_type, instance.pk, 'updated', data['company_id'],
        status=data['status'], status_only=True,
    )
    return data['status']


def _remember_previous_status(status_field):
    def receiver(sender, instance, update_fields=None, **kwargs):
        if not instance.pk:
            instance._signatory_previous_status = None
            return
        if update_fields is not None and status_field not in update_fields:
            # The status is not being written, so it cannot be changing.
            instance._signatory_previous_status = getattr(instance, status_field, None)
            return
        try:
            instance._signatory_previous_status = (
                sender.objects.filter(pk=instance.pk).values_list(status_field, flat=True).first()
            )
        except Exception:
            instance._signatory_previous_status = None
    return receiver


def _push_on_transition(task_type):
    def receiver(sender, instance, created, **kwargs):
        if created:
            # A new record has no ERP snapshot yet; create_approvals makes it.
            return
        previous = getattr(instance, '_signatory_previous_status', None)
        current = status_of(task_type, instance)
        if previous == current:
            return
        if not (is_closing(task_type, current) or is_closing(task_type, previous)):
            return
        try:
            push_status(task_type, instance)
        except Exception:
            # Never let the bookkeeping break the business save it follows.
            logger.exception(
                "Could not queue ERP status sync for %s:%s (%s -> %s)",
                task_type, instance.pk, previous, current,
            )
    return receiver
