"""
Early payout requests paid by something other than themselves.

A request (``PayrollPaymentCollection``) asks for one employee's salary from one run ahead of
the rest. Its own ``mark_as_paid`` pays it. But the same salary can also be paid from
somewhere else: the Payroll Disbursement page, an emergency record, an advance conversion,
or the zero-net settlement. Before this module, a request whose salary had been paid that way
stayed DRAFT, PENDING or APPROVED for good. It looked like money was still owed, ERP
approvers could still act on it, and the advance same-period rule still counted it as in
flight.

So when the employee's record for the run is paid **in full** outside the request, the
request closes:

* APPROVED          -> PAID       (the money it was approved for went out)
* DRAFT / PENDING   -> CANCELLED  (nothing left to collect; never approved)

``auto_closed_from`` keeps the status it was closed from, and ``closed_by_emergency_record``
the emergency record whose page made the payment, when one did. A payroll reversal puts it back
(:func:`on_payments_reversed`). A part payment leaves the request open, because what is
still owed can be collected through it.

A request paid through its *own* mark-as-paid is not auto-closed, but its payment is still
a payroll payment: when the run's payments are reversed (a reversal, or a payroll rejected
after approval), its voucher is reversed with the rest, so it goes back to APPROVED and can
be paid again once the run is approved again. Left PAID, it claimed a payment the ledger had
taken back while the emergency record for the same salary correctly reopened.

Status sync pushes PAID/CANCELLED to ERP, which closes the signatory task, and pushes the
earlier status again on restore.
"""

from contextlib import contextmanager
from contextvars import ContextVar

from django.utils import timezone

OPEN_STATUSES = ('DRAFT', 'PENDING', 'APPROVED')
_CLOSE_TO = {'DRAFT': 'CANCELLED', 'PENDING': 'CANCELLED', 'APPROVED': 'PAID'}

#: The request whose own mark-as-paid is moving the money. It is closed by that flow,
#: not here.
_paying = ContextVar('payment_collection_paying', default=None)


def paying_request_id():
    """The request whose own mark-as-paid is moving the money right now, or ``None``."""
    return _paying.get()


@contextmanager
def paying_request(collection_id):
    token = _paying.set(collection_id)
    try:
        yield
    finally:
        _paying.reset(token)


def _audit(collection, changes, operation):
    from types import SimpleNamespace

    from service_payroll.payroll_sync.tracking import _state
    from system_manager.utils.audit_log import AuditLogMixin

    # The request that paid the salary (CurrentRequestMiddleware), so the row names who did
    # it. Outside a request (shell, Celery) a bare stand-in: the audit log reads META.
    request = getattr(_state, 'request', None) or SimpleNamespace(META={}, user=None)
    AuditLogMixin().log_action(
        request=request, action='UPDATE', model_name='PayrollPaymentCollection',
        record_id=str(collection.pk), changes=changes, operation=operation,
    )


def on_payment_recorded(payment):
    """A payroll payment was just written (``PayrollDisbursementUtils.record_payment``)."""
    from service_payroll.models import PayrollPaymentCollection

    record = payment.payroll_record
    if record is None or not record.is_paid:
        return
    collections = (
        PayrollPaymentCollection.objects.select_for_update(of=('self',))
        .filter(payroll_run_id=payment.payroll_run_id, employee_id=payment.employee_id,
                status__in=OPEN_STATUSES)
    )
    paying = _paying.get()
    if paying is not None:
        collections = collections.exclude(pk=paying)

    # Paid from an emergency record's page: the request names that record, so both sides
    # show the one payment (and its one voucher) that settled the salary.
    from service_payroll.utils.utils_emergency_advance_payout.resolution import (
        resolving_record_id,
    )
    emergency_id = resolving_record_id(payment.employee_id)

    now = timezone.now()
    for collection in collections:
        previous = collection.status
        collection.auto_closed_from = previous
        collection.auto_closed_at = now
        collection.status = _CLOSE_TO[previous]
        collection.closed_by_emergency_record_id = emergency_id
        collection.save(update_fields=['status', 'auto_closed_from', 'auto_closed_at',
                                       'closed_by_emergency_record', 'updated_at'])
        changes = {
            'action': 'AUTO_CLOSED',
            'status': {'old': previous, 'new': collection.status},
            'payroll_payment_id': str(payment.pk),
            'payroll_run': payment.payroll_run.run_name,
            'payment_date': str(payment.payment_date),
        }
        if emergency_id:
            changes['emergency_record_id'] = str(emergency_id)
        _audit(collection, changes,
               f'Closed: salary paid from emergency record #{emergency_id}' if emergency_id
               else 'Closed: salary paid through payroll disbursement')


def on_payments_reversed(payroll_run):
    """Every payment of ``payroll_run`` was just reversed (``reverse_payments``)."""
    from service_payroll.models import PayrollPaymentCollection, PayrollRecordPayment

    # Paid through their own mark-as-paid: the payment that paid them is reversed, so they
    # are approved and unpaid again. Only where nothing posted is left for the employee.
    payments = PayrollRecordPayment.objects.filter(payroll_run=payroll_run)
    unpaid_employees = (
        payments.filter(status=PayrollRecordPayment.STATUS_REVERSED)
        .exclude(employee_id__in=payments.filter(status=PayrollRecordPayment.STATUS_POSTED)
                 .values('employee_id'))
        .values('employee_id')
    )
    paid_themselves = (
        PayrollPaymentCollection.objects.select_for_update(of=('self',))
        .filter(payroll_run=payroll_run, status='PAID', auto_closed_from__isnull=True,
                employee_id__in=unpaid_employees)
    )
    for collection in paid_themselves:
        collection.status = 'APPROVED'
        collection.save(update_fields=['status', 'updated_at'])
        _audit(collection, {
            'action': 'PAYMENT_REVERSED',
            'status': {'old': 'PAID', 'new': 'APPROVED'},
            'payroll_run': payroll_run.run_name,
        }, 'Reopened: its payroll payment was reversed')

    collections = (
        PayrollPaymentCollection.objects.select_for_update(of=('self',))
        .filter(payroll_run=payroll_run, auto_closed_from__isnull=False)
    )
    for collection in collections:
        closed = collection.status
        collection.status = collection.auto_closed_from
        collection.auto_closed_from = None
        collection.auto_closed_at = None
        collection.closed_by_emergency_record = None
        collection.save(update_fields=['status', 'auto_closed_from', 'auto_closed_at',
                                       'closed_by_emergency_record', 'updated_at'])
        _audit(collection, {
            'action': 'AUTO_CLOSE_REVERSED',
            'status': {'old': closed, 'new': collection.status},
            'payroll_run': payroll_run.run_name,
        }, 'Reopened: payroll payment reversed')
