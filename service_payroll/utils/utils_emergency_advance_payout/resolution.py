"""
How an emergency record gets resolved, and how it knows it has been.

A record is only ever a note that an employee needed money before payday. It moves no money
itself: it is resolved by one of the two real payment flows, and its status is *derived*
from them rather than set by hand —

=====================================  ==========================================
What the record is linked to / sees    Status
=====================================  ==========================================
a posted payroll payment                RESOLVED via payroll
an advance DRAFT / PENDING / APPROVED   IN_PROGRESS via advance
an advance DISBURSED (or recovered)     RESOLVED via advance
the employee's salary paid in full      RESOLVED via payroll — paid outside the
  for the period, by anything            record, by an early payout request, or
                                        from the record itself
none of the above                       UNRESOLVED
=====================================  ==========================================

:func:`refresh` applies that table and is safe to call at any time. The flows call it at the
moments that can change the answer — a payroll payment written (:func:`on_payment_recorded`),
a run's payments reversed (:func:`on_payments_reversed`), an advance's status changed or the
advance deleted (the signals at the bottom) — and each call leaves a line in the record's
event trail, so the record can say *how* it got where it is.
"""

from contextlib import contextmanager
from contextvars import ContextVar
from decimal import Decimal

from django.db.models.signals import post_save, pre_delete, pre_save
from django.utils import timezone

from service_payroll.models import (
    EmergencyAdvancePayout as Record,
    EmergencyAdvancePayoutEvent as Event,
    PayrollPaymentCollection, PayrollRecord, PayrollRecordPayment, SalaryAdvance,
)

ADVANCE_IN_FLIGHT = ('DRAFT', 'PENDING', 'APPROVED', 'PARTIALLY_DISBURSED')
ADVANCE_PAID_OUT = ('DISBURSED', 'PAID', 'RECOVERED')
ADVANCE_DEAD = ('REJECTED', 'CANCELLED')

#: The records a payroll payment is being made *from* (a frozenset of ids), so the payment
#: hook can tell a payment made from a record — on its page, or several ticked on the list —
#: from one made anywhere else.
_resolving = ContextVar('emergency_record_resolving', default=frozenset())


def resolving_ids():
    """Ids of the records making a payroll payment right now (empty when none)."""
    return _resolving.get()


def resolving_record_id(employee_id=None):
    """The record making a payroll payment right now, or ``None``.

    With several records resolving at once (a bulk payment), ``employee_id`` - the payment's
    employee FK value - says which of them is this employee's.
    """
    ids = _resolving.get()
    if not ids:
        return None
    if len(ids) == 1:
        return next(iter(ids))
    if employee_id is None:
        return None
    return (Record.objects.filter(pk__in=ids, employee_id=employee_id)
            .values_list('pk', flat=True).first())


@contextmanager
def resolving(records):
    """Mark ``records`` - one id, or several - as the ones a payroll payment is made from."""
    if records is None:
        ids = frozenset()
    elif isinstance(records, (list, tuple, set, frozenset)):
        ids = frozenset(r for r in records if r is not None)
    else:
        ids = frozenset([records])
    token = _resolving.set(ids)
    try:
        yield
    finally:
        _resolving.reset(token)


def _money(value):
    return f'{Decimal(value or 0):,.2f}'


def _actor():
    from service_payroll.payroll_sync.tracking import _current_actor
    try:
        return _current_actor()
    except Exception:
        return None


def log_event(record, event, message, actor=None, **payload):
    return Event.objects.create(
        record=record, event=event, message=message[:255],
        actor=actor if actor is not None else _actor(),
        payload={key: (str(value) if value is not None else None) for key, value in payload.items()},
    )


def employee_record_for_period(employee, pay_period):
    """The employee's PayrollRecord for ``pay_period`` in a live run, or None.

    Runs are cut per location, so it is always *their* run, never the latest in the company.
    """
    employee_id = getattr(employee, 'pk', employee)
    period_id = getattr(pay_period, 'pk', pay_period)
    return (
        PayrollRecord.objects
        .filter(employee_id=employee_id, payroll_run__pay_period_id=period_id)
        .exclude(payroll_run__status='CANCELLED')
        .select_related('payroll_run')
        .order_by('-payroll_run__created_at')
        .first()
    )


def _salary_paid(payroll):
    return bool(payroll) and (payroll.is_paid or payroll.payroll_run.status == 'PAID')


def _final_payment(payroll):
    return (
        PayrollRecordPayment.objects
        .filter(payroll_run_id=payroll.payroll_run_id, employee_id=payroll.employee_id,
                status=PayrollRecordPayment.STATUS_POSTED)
        .order_by('-is_final', '-created_at')
        .first()
    )


def _paid_by_early_payout_request(payroll):
    return PayrollPaymentCollection.objects.filter(
        payroll_run_id=payroll.payroll_run_id, employee_id=payroll.employee_id, status='PAID',
        # One closed because payroll paid the salary did not pay it itself.
        auto_closed_from__isnull=True,
    ).exists()


def excess_pending(record):
    """The record's excess advance (paid-from-payroll above the salary owed) is still to go out."""
    excess = record.excess_advance
    return excess is not None and excess.status in ADVANCE_IN_FLIGHT


def _target(record):
    """``(status, route, source, payroll_record, payroll_payment)`` the links call for.

    A record paid from payroll with an excess advance still to disburse stays in progress:
    the employee has not yet had everything the record was for.
    """
    payment = record.payroll_payment
    if payment is not None and payment.status == PayrollRecordPayment.STATUS_POSTED:
        status = Record.STATUS_IN_PROGRESS if excess_pending(record) else Record.STATUS_RESOLVED
        return (status, Record.ROUTE_PAYROLL,
                record.resolution_source or Record.SOURCE_RECORD,
                record.payroll_record_id and record.payroll_record or payment.payroll_record, payment)

    advance = record.salary_advance
    if advance is not None and advance.status in ADVANCE_PAID_OUT:
        return Record.STATUS_RESOLVED, Record.ROUTE_ADVANCE, Record.SOURCE_ADVANCE, None, None

    payroll = employee_record_for_period(record.employee_id, record.pay_period_id)
    if _salary_paid(payroll):
        # Whatever paid it, the need the record stood for has been met.
        from service_payroll.utils.utils_payroll_payment_collection.resolution import (
            paying_request_id,
        )
        if record.pk in _resolving.get():
            source = Record.SOURCE_RECORD
        elif paying_request_id() is not None or _paid_by_early_payout_request(payroll):
            # An early payout request paying through its own mark-as-paid is only marked PAID
            # after the payment is written, so while it is being paid it is known by the flag.
            source = Record.SOURCE_EARLY_PAYOUT_REQUEST
        else:
            source = Record.SOURCE_PAYROLL_EXTERNAL
        status = Record.STATUS_IN_PROGRESS if excess_pending(record) else Record.STATUS_RESOLVED
        return status, Record.ROUTE_PAYROLL, source, payroll, _final_payment(payroll)

    if advance is not None and advance.status in ADVANCE_IN_FLIGHT:
        return Record.STATUS_IN_PROGRESS, Record.ROUTE_ADVANCE, None, None, None
    return Record.STATUS_UNRESOLVED, None, None, None, None


_SOURCE_TEXT = {
    Record.SOURCE_RECORD: 'paid from payroll on this record',
    Record.SOURCE_PAYROLL_EXTERNAL: 'salary paid through payroll disbursement (outside this record)',
    Record.SOURCE_EARLY_PAYOUT_REQUEST: 'salary paid through an early payout request',
    Record.SOURCE_ADVANCE: 'salary advance disbursed',
}


def refresh(record, actor=None):
    """Bring ``record`` in line with what it is linked to. Returns True if it changed."""
    before = (record.status, record.resolution_route, record.resolution_source)

    payment = record.payroll_payment
    if payment is not None and payment.status != PayrollRecordPayment.STATUS_POSTED:
        log_event(record, Event.PAYROLL_REVERSED,
                  f'The payroll payment of {_money(payment.amount)} was reversed; the record is open again.',
                  actor, payment_id=payment.pk)
        record.payroll_payment = None
        record.payroll_record = None
        record.resolution_source = None

    status, route, source, payroll, payment = _target(record)
    after = (status, route, source)
    if after == before and (status != Record.STATUS_RESOLVED or record.resolved_at):
        return False

    record.status, record.resolution_route, record.resolution_source = after
    if route == Record.ROUTE_PAYROLL:
        record.payroll_record = payroll or record.payroll_record
        record.payroll_payment = payment or record.payroll_payment
    if status == Record.STATUS_RESOLVED:
        if before[0] != Record.STATUS_RESOLVED or not record.resolved_at:
            record.resolved_at = timezone.now()
            record.resolved_by = actor if actor is not None else _actor()
    else:
        record.resolved_at = None
        record.resolved_by = None
        if route != Record.ROUTE_PAYROLL:
            record.payroll_record = None
            record.payroll_payment = None
    record.save(update_fields=[
        'status', 'resolution_route', 'resolution_source', 'payroll_record', 'payroll_payment',
        'resolved_at', 'resolved_by', 'updated_at',
    ])

    if status == Record.STATUS_RESOLVED and before[0] != Record.STATUS_RESOLVED:
        event = Event.AUTO_RESOLVED if source in (
            Record.SOURCE_PAYROLL_EXTERNAL, Record.SOURCE_EARLY_PAYOUT_REQUEST) else Event.RESOLVED
        text = f'Resolved — {_SOURCE_TEXT.get(source, "resolved")}.'
        advance = record.salary_advance
        # A part-paid advance is left out: its balance can still be paid, see
        # AdvanceDisbursementUtilsBase.assert_disbursable.
        if (route == Record.ROUTE_PAYROLL and advance is not None
                and advance.status in ADVANCE_IN_FLIGHT
                and advance.status != 'PARTIALLY_DISBURSED'):
            text += (f' Salary advance #{advance.pk} ({advance.get_status_display().lower()}) can no '
                     'longer be approved or disbursed and should be cancelled.')
        log_event(record, event, text, actor)
    elif before[0] == Record.STATUS_RESOLVED and status != Record.STATUS_RESOLVED:
        log_event(record, Event.REOPENED, f'Reopened — now {record.get_status_display().lower()}.', actor)
    return True


def open_records_for(employee_id, pay_period_id):
    return (
        Record.objects.select_for_update(of=('self',))
        .select_related('salary_advance', 'payroll_payment')
        .filter(employee_id=employee_id, pay_period_id=pay_period_id, status__in=Record.OPEN_STATUSES)
    )


# --- hooks from the payment flows ----------------------------------------------------------

def on_payment_recorded(payment):
    """A payroll payment was just written (``PayrollDisbursementUtils.record_payment``)."""
    from service_payroll.utils.utils_payroll_payment_collection.resolution import (
        paying_request_id,
    )

    period_id = payment.payroll_run.pay_period_id
    resolving_now = _resolving.get()
    for record in open_records_for(payment.employee_id, period_id):
        if record.pk in resolving_now:
            record.payroll_payment = payment
            record.payroll_record = payment.payroll_record
            record.resolution_source = Record.SOURCE_RECORD
            log_event(record, Event.PAYROLL_PAID,
                      f'{_money(payment.amount)} paid from payroll {payment.payroll_run.run_name} '
                      f'on {payment.payment_date}.', payment.paid_by, payment_id=payment.pk)
        elif paying_request_id() is not None:
            # Paid by an early payout request's own mark-as-paid: the same salary, one voucher.
            request_id = paying_request_id()
            log_event(record, Event.PAYROLL_PAID,
                      f'{_money(payment.amount)} of the salary was paid through early payout request '
                      f'#{request_id} ({payment.payroll_run.run_name})'
                      f'{"" if payment.is_final else " — part payment"}.',
                      payment.paid_by, payment_id=payment.pk, early_payout_request_id=request_id)
        else:
            log_event(record, Event.PAYROLL_PAID,
                      f'{_money(payment.amount)} of the salary was paid through payroll disbursement '
                      f'({payment.payroll_run.run_name}){"" if payment.is_final else " — part payment"}.',
                      payment.paid_by, payment_id=payment.pk)
        refresh(record, payment.paid_by)


def on_payments_reversed(payroll_run):
    """Every payment of ``payroll_run`` was just reversed (``reverse_payments``)."""
    employee_ids = PayrollRecordPayment.objects.filter(
        payroll_run=payroll_run).values_list('employee_id', flat=True)
    records = (
        Record.objects.select_for_update(of=('self',))
        .select_related('salary_advance', 'payroll_payment')
        .filter(pay_period_id=payroll_run.pay_period_id, employee_id__in=employee_ids,
                resolution_route=Record.ROUTE_PAYROLL)
    )
    for record in records:
        refresh(record)


# --- hooks from salary advance --------------------------------------------------------------

_ADVANCE_EVENTS = {
    'PENDING': (Event.ADVANCE_SUBMITTED, 'submitted for approval'),
    'APPROVED': (Event.ADVANCE_APPROVED, 'approved'),
    'REJECTED': (Event.ADVANCE_REJECTED, 'rejected — raise a new advance or wait for payroll'),
    'CANCELLED': (Event.ADVANCE_REJECTED, 'cancelled'),
    'PARTIALLY_DISBURSED': (Event.ADVANCE_UPDATED, 'partially disbursed'),
    'DISBURSED': (Event.ADVANCE_DISBURSED, 'disbursed'),
    'PAID': (Event.ADVANCE_DISBURSED, 'disbursed'),
    'RECOVERED': (Event.ADVANCE_RECOVERED, 'fully recovered from salary'),
    'DRAFT': (Event.ADVANCE_CREATED, 'back in draft'),
    'CONVERTED': (Event.ADVANCE_UPDATED, 'converted to a salary payment'),
}


def _linked_record(advance):
    from django.db.models import Q
    return (
        Record.objects.select_for_update(of=('self',))
        .select_related('salary_advance', 'excess_advance', 'payroll_payment')
        .filter(Q(salary_advance_id=advance.pk) | Q(excess_advance_id=advance.pk)).first()
    )


def _advance_pre_save(sender, instance, raw=False, **kwargs):
    if raw or not instance.pk:
        instance._emergency_old_status = None
        return
    instance._emergency_old_status = (
        SalaryAdvance.objects.filter(pk=instance.pk).values_list('status', flat=True).first())


def _advance_post_save(sender, instance, created, raw=False, **kwargs):
    if raw or created:
        return
    old = getattr(instance, '_emergency_old_status', None)
    if old == instance.status:
        return
    record = _linked_record(instance)
    if record is None:
        return
    event, text = _ADVANCE_EVENTS.get(instance.status, (Event.ADVANCE_UPDATED, instance.status.lower()))
    if old == 'DISBURSED' and instance.status in ('APPROVED', 'PARTIALLY_DISBURSED'):
        event, text = Event.ADVANCE_VOIDED, 'disbursement voided — waiting to be disbursed again'
    log_event(record, event, f'Salary advance #{instance.pk} {text}.',
              advance_id=instance.pk, advance_status=instance.status)
    if record.excess_advance_id == instance.pk:
        record.excess_advance = instance
    else:
        record.salary_advance = instance
    refresh(record)


def _advance_pre_delete(sender, instance, **kwargs):
    record = _linked_record(instance)
    if record is None:
        return
    log_event(record, Event.ADVANCE_REMOVED,
              f'Salary advance #{instance.pk} was deleted; the record is back to unresolved.',
              advance_id=instance.pk)
    if record.excess_advance_id == instance.pk:
        record.excess_advance = None
        record.save(update_fields=['excess_advance', 'updated_at'])
    else:
        record.salary_advance = None
        record.save(update_fields=['salary_advance', 'updated_at'])
    refresh(record)


def connect_signals():
    pre_save.connect(_advance_pre_save, sender=SalaryAdvance, dispatch_uid='emergency_advance_pre_save')
    post_save.connect(_advance_post_save, sender=SalaryAdvance, dispatch_uid='emergency_advance_post_save')
    pre_delete.connect(_advance_pre_delete, sender=SalaryAdvance, dispatch_uid='emergency_advance_pre_delete')
