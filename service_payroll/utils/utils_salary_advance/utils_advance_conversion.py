"""
Turning an advance into a salary payment once its period's payroll is approved.

An advance is money handed over *ahead of* a period's salary and recovered from that salary.
That only works while the payroll is still open: the run deducts what was disbursed before it
was calculated. When an advance was requested before the run but is still not paid out by the
time the run is **approved**, the run has already been computed without it, and disbursing it
then would push the recovery to the next month - an advance against a salary that is already
sitting approved and unpaid.

What the employee is really getting at that point is part of that approved salary, early. So
the advance is no longer disbursed (``assert_disbursable`` refuses with
:func:`approved_run_reason`) and is *converted* instead: what is left of it is paid through the
ordinary payroll disbursement - the same ``PayrollUtils.mark_as_paid`` the Payroll Disbursement
page and emergency records use, as a part payment of the employee's record - and the advance
closes:

* nothing disbursed yet  -> ``CONVERTED``; it owes nothing (``recoverable_base`` is zero).
* part disbursed already -> ``DISBURSED`` for the part that was paid out (recovered by payroll as
  any advance is); the rest went as salary.

Reversing that salary payment (a payroll reversal) puts the advance back as it was, see
:func:`restore_converted_advances`.
"""
from decimal import Decimal

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

ZERO = Decimal('0.00')
CONVERTIBLE_STATUSES = ('APPROVED', 'PARTIALLY_DISBURSED')


def _record_for(advance):
    from service_payroll.utils.utils_emergency_advance_payout.resolution import (
        employee_record_for_period,
    )
    return employee_record_for_period(advance.employee, advance.recovery_start_period)


def undisbursed(advance):
    return max(Decimal(advance.advance_amount or 0) - Decimal(advance.disbursed_amount or 0), ZERO)


def approved_run_reason(advance):
    """Why ``advance`` must be converted rather than disbursed, or ``None``.

    Its recovery period's payroll is approved and the salary is not yet paid in full.
    """
    record = _record_for(advance)
    if record is None or record.is_paid or record.payroll_run.status != 'APPROVED':
        return None
    return (
        f"The {advance.recovery_start_period.period_name} payroll "
        f"({record.payroll_run.run_name}) is already approved, so this advance can no longer be "
        f"disbursed and recovered from it. Convert it to a salary payment instead: it is paid as "
        f"part of {advance.employee.employee_full_name()}'s approved salary."
    )


def conversion_state(advance):
    """``{available, reason, amount, outstanding, undisbursed, run}`` for the advance screens."""
    state = {'available': False, 'reason': None, 'amount': ZERO, 'outstanding': ZERO,
             'undisbursed': undisbursed(advance), 'run': None}
    if advance.status not in CONVERTIBLE_STATUSES:
        state['reason'] = 'Only an approved or partially disbursed advance can be converted.'
        return state
    if state['undisbursed'] <= ZERO:
        state['reason'] = 'Nothing is left of this advance to pay.'
        return state
    record = _record_for(advance)
    if record is None or record.payroll_run.status != 'APPROVED':
        state['reason'] = ("The advance's pay period has no approved payroll yet; disburse it "
                           "as an advance.")
        return state
    if record.is_paid:
        state['reason'] = 'The salary for this period has already been paid in full.'
        return state
    outstanding = Decimal(record.outstanding)
    state.update({
        'available': outstanding > ZERO,
        'outstanding': outstanding,
        'amount': min(state['undisbursed'], outstanding),
        'run': {'id': record.payroll_run_id, 'name': record.payroll_run.run_name,
                'period': advance.recovery_start_period.period_name,
                'net_salary': str(record.net_salary), 'amount_paid': str(record.amount_paid)},
    })
    if outstanding <= ZERO:
        state['reason'] = 'Nothing of the salary is left to pay.'
    return state


def convert(request, advance_pk):
    """Pay what is left of the advance as part of the employee's approved salary."""
    from service_payroll.models import (
        EmergencyAdvancePayout, PayrollRecordPayment, PayrollRun, SalaryAdvance,
    )
    from service_payroll.utils.utils_emergency_advance_payout.resolution import resolving
    from service_payroll.utils.utils_payroll.utils_payroll import PayrollUtils

    data = request.data
    payment_date = data.get('payment_date') or timezone.localdate()
    with transaction.atomic():
        advance = (SalaryAdvance.objects.select_for_update(of=('self',))
                   .select_related('employee', 'recovery_start_period').get(pk=advance_pk))
        state = conversion_state(advance)
        if not state['available']:
            raise ValidationError(state['reason'] or 'This advance cannot be converted.')

        # Always all that can go: the advance's remainder, capped at what the salary still owes.
        # A remainder bigger than the salary leaves the excess on the advance (see below).
        amount = state['amount']

        run = PayrollRun.objects.select_related('company', 'pay_period').get(pk=state['run']['id'])
        employee_id = advance.employee.employee_id
        linked = (EmergencyAdvancePayout.objects
                  .filter(salary_advance=advance, status__in=EmergencyAdvancePayout.OPEN_STATUSES)
                  .first())
        with resolving(linked.pk if linked else None):
            result = PayrollUtils(request).mark_as_paid(
                request, run, [employee_id], payment_date, data.get('send_emails', True),
                disbursement=data.get('disbursement') or None,
                amounts=({str(employee_id): str(amount)}
                         if amount < state['outstanding'] else None),
            )
        if not result or employee_id not in (result.get('paid') or []) + (result.get('part_paid') or []):
            raise ValidationError('Nothing was paid: the salary is already paid or on hold.')

        payment = (PayrollRecordPayment.objects
                   .filter(payroll_run=run, employee=advance.employee,
                           status=PayrollRecordPayment.STATUS_POSTED)
                   .order_by('-created_at', '-pk').first())
        actor = getattr(request.user, 'employee_profile', None)
        advance.converted_payment = payment
        advance.converted_amount = amount
        advance.converted_at = timezone.now()
        advance.converted_by = actor
        leftover = state['undisbursed'] - amount
        if Decimal(advance.disbursed_amount or 0) > ZERO or leftover > ZERO:
            # Keep what was paid out (and any part not converted) as a live advance; only the
            # converted part leaves it.
            advance.advance_amount = Decimal(advance.advance_amount) - amount
            advance.status = ('DISBURSED' if leftover <= ZERO else
                              ('PARTIALLY_DISBURSED' if advance.disbursed_amount else 'APPROVED'))
        else:
            advance.status = 'CONVERTED'
        advance.remarks = (f'{advance.remarks}\n' if advance.remarks else '') + (
            f'{amount:,.2f} converted to a salary payment from {run.run_name} on {payment_date}.')
        advance.save()
    return {'advance_id': advance.pk, 'status': advance.status, 'converted_amount': str(amount),
            'left_on_advance': str(leftover), 'payroll_run': run.pk,
            'payment_id': getattr(payment, 'pk', None),
            'note': (f'{leftover:,.2f} was more than the salary still owed and stays on the '
                     f'advance; cancel it and raise a new advance for the next period if the '
                     f'employee still needs it.') if leftover > ZERO else None}


def restore_converted_advances(payroll_run):
    """Undo :func:`convert` for every advance whose salary payment in the run was reversed."""
    from service_payroll.models import PayrollRecordPayment, SalaryAdvance

    advances = (SalaryAdvance.objects.select_for_update()
                .filter(converted_payment__payroll_run=payroll_run,
                        converted_payment__status=PayrollRecordPayment.STATUS_REVERSED))
    restored = 0
    for advance in advances:
        if advance.status == 'CONVERTED':
            advance.status = 'PARTIALLY_DISBURSED' if advance.disbursed_amount else 'APPROVED'
        else:
            advance.advance_amount = Decimal(advance.advance_amount) + Decimal(advance.converted_amount)
            if advance.status == 'DISBURSED':
                advance.status = 'PARTIALLY_DISBURSED'
        advance.remarks = (f'{advance.remarks}\n' if advance.remarks else '') + (
            f'Salary payment of {advance.converted_amount:,.2f} reversed; the advance is open again.')
        advance.converted_payment = None
        advance.converted_amount = ZERO
        advance.converted_at = None
        advance.converted_by = None
        advance.save()
        restored += 1
    return restored
