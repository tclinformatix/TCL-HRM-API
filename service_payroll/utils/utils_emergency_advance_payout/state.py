"""
What the screens show about an emergency record: what can be raised (the create modal), and
where an existing record stands and what its next step is (the detail page, the list, the
payroll warnings). Read-only — nothing here writes.

The route is never the client's choice. It follows from the employee's own payroll for the
period:

* payroll **APPROVED**, salary not fully paid → it can be paid from that payroll (PAYROLL);
* anything earlier (no run, DRAFT, CALCULATED, FINALIZED) → there is no salary to pay yet,
  so it has to be a salary advance (ADVANCE), held to the advance caps.
"""

from decimal import Decimal, ROUND_HALF_UP

from django.db.models import Sum

from service_payroll.models import (
    EmergencyAdvancePayout as Record, PayrollPaymentCollection, PayrollRun,
)
from service_payroll.reports.base.recovery import SETTLED_PERIOD_STATUSES

from .resolution import (
    ADVANCE_DEAD, ADVANCE_IN_FLIGHT, employee_record_for_period,
)

ROUTE_PAYROLL = Record.ROUTE_PAYROLL
ROUTE_ADVANCE = Record.ROUTE_ADVANCE

# next_action keys
PAY_FROM_PAYROLL = 'PAY_FROM_PAYROLL'
START_ADVANCE = 'START_ADVANCE'
SUBMIT_ADVANCE = 'SUBMIT_ADVANCE'
CONVERT_ADVANCE = 'CONVERT_ADVANCE'
AWAIT_APPROVAL = 'AWAIT_APPROVAL'
DISBURSE_ADVANCE = 'DISBURSE_ADVANCE'
BLOCKED = 'BLOCKED'
NONE = 'NONE'

NEXT_ACTION_CHOICES = [
    (PAY_FROM_PAYROLL, 'Pay from payroll'),
    (START_ADVANCE, 'Raise salary advance'),
    (SUBMIT_ADVANCE, 'Submit advance'),
    (AWAIT_APPROVAL, 'Awaiting approval'),
    (DISBURSE_ADVANCE, 'Disburse advance'),
    (CONVERT_ADVANCE, 'Convert advance to salary payment'),
    (BLOCKED, 'Blocked'),
    (NONE, 'Resolved'),
]

LIVE_COLLECTION_STATUSES = ('PENDING', 'APPROVED')
ZERO = Decimal('0.00')


def money(value):
    return Decimal(value or 0).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def _run_for(employee, pay_period, record=None):
    if record is not None:
        return record.payroll_run
    return (
        PayrollRun.objects.filter(pay_period=pay_period, employees=employee)
        .exclude(status='CANCELLED').order_by('-created_at').first()
    )


def payroll_snapshot(employee, pay_period):
    """The employee's own payroll for the period, as every screen here describes it."""
    from service_payroll.utils.utils_payroll.utils_payroll_hold import PayrollHoldUtils

    payroll = employee_record_for_period(employee, pay_period)
    run = _run_for(employee, pay_period, payroll)
    on_hold = bool(run and payroll and payroll.employee_id in PayrollHoldUtils.active_hold_employee_ids(run))
    collection = None
    if run and payroll and run.status == 'APPROVED':
        collection = PayrollPaymentCollection.objects.filter(
            payroll_run=run, employee=employee, status__in=LIVE_COLLECTION_STATUSES,
        ).first()
    return payroll, run, {
        'status': run.status if run else 'NO_RUN',
        'status_display': run.get_status_display() if run else 'Not calculated',
        'run': {'id': run.pk, 'run_name': run.run_name} if run else None,
        'payroll_record_id': payroll.pk if payroll else None,
        'net_salary': money(payroll.net_salary) if payroll else None,
        'amount_paid': money(payroll.paid_to_date) if payroll else None,
        'outstanding': money(payroll.outstanding) if payroll else None,
        'payment_status': payroll.payment_status if payroll else None,
        'is_paid': bool(payroll and (payroll.is_paid or run.status == 'PAID')),
        'on_hold': on_hold,
        'early_payout_request': (
            {'id': collection.pk, 'status': collection.status,
             'status_display': collection.get_status_display()} if collection else None
        ),
    }


def _period(pay_period):
    return {
        'id': pay_period.pk, 'period_name': pay_period.period_name,
        'start_date': pay_period.start_date, 'end_date': pay_period.end_date,
        'status': pay_period.status,
    }


def _advance_summary(advance):
    return {
        'id': advance.pk, 'status': advance.status, 'status_display': advance.get_status_display(),
        'advance_amount': money(advance.advance_amount),
        'disbursed_amount': money(advance.disbursed_amount),
    }


def creation_state(employee, pay_period, exclude_record_id=None):
    """What the create modal may record for this employee and period, and how much.

    ``route`` says which flow will resolve it. ``cap`` (also ``max_amount``, its older name)
    is what the system predicts that flow
    can pay - the outstanding net salary for PAYROLL, the advance headroom (basic-salary and
    projected-net-pay caps) for ADVANCE - and ``suggested_amount`` the amount to start from.
    It is no longer a ceiling: an emergency may go above it (``over_cap`` on the amount,
    acknowledged by the user), and payroll recovers the excess, carrying forward what does
    not fit.

    Nothing can be recorded (``blocked_reason``) only when the salary for the period has
    already been disbursed in full, or another record is open for it. An advance for the
    period that is already paid out does not block: the rest of the limit can still be asked
    for, as a further advance.
    """
    from service_payroll.utils.utils_salary_advance.utils_advance_headroom import (
        AdvanceHeadroom, headroom_for,
    )

    from . import rules

    payroll, run, snapshot = payroll_snapshot(employee, pay_period)
    state = {
        'pay_period': _period(pay_period),
        'payroll': snapshot,
        'route': None,
        'suggested_amount': None,
        'max_amount': None,
        'cap': None,
        'amount_basis': None,
        'headroom_evaluation': None,
        'recovery_period': None,
        'excess_recovery_period': None,
        'adopt_advance': None,
        'suggested_from': None,
        'warnings': [],
        'blocked_reason': None,
        'existing_record_id': None,
    }

    def block(reason):
        state.update(route=None, suggested_amount=None, max_amount=None, cap=None,
                     blocked_reason=reason)
        return state

    if snapshot['is_paid']:
        return block(f'The salary for {pay_period.period_name} has already been paid — there is '
                     'nothing to pay early.')
    existing = Record.objects.filter(
        employee=employee, pay_period=pay_period, status__in=Record.OPEN_STATUSES,
    ).exclude(pk=exclude_record_id).first()
    if existing:
        state['existing_record_id'] = existing.pk
        return block(f'Emergency record #{existing.pk} is already open for {pay_period.period_name}. '
                     'Work from that one instead.')
    paid_out = rules.disbursed_advance(employee, pay_period)
    if paid_out:
        # Not a block: what is left of the limit can still be asked for. The headroom (and,
        # on the payroll route, the salary still owed) already counts this advance.
        state['warnings'].append(
            f'Salary advance #{paid_out.pk} ({money(paid_out.advance_amount):,.2f}) for '
            f'{pay_period.period_name} is already disbursed. This record is for what is left; '
            'the limit shown already counts that advance.')
    adopt = rules.adoptable_advance(employee, pay_period, exclude_record_id)

    if run and payroll and run.status == 'APPROVED':
        outstanding = money(payroll.outstanding)
        if outstanding <= ZERO:
            return block('Nothing is left to pay on this salary.')
        state.update(route=ROUTE_PAYROLL, suggested_amount=outstanding, cap=outstanding,
                     max_amount=outstanding, amount_basis=Record.AMOUNT_BASIS_PAYROLL_OUTSTANDING)
        excess_period = rules.recovery_period_from(pay_period, employee, after=True)
        state['excess_recovery_period'] = _period(excess_period) if excess_period else None
        if snapshot['on_hold']:
            state['warnings'].append('This salary is on hold. It can be recorded, but it cannot be '
                                     'paid from payroll until HR releases the hold.')
        if snapshot['early_payout_request']:
            request = snapshot['early_payout_request']
            state['warnings'].append(f'An early payout request (#{request["id"]}, '
                                     f'{request["status_display"].lower()}) is already open for this '
                                     'salary. Pay from either one: paying it there resolves this '
                                     'record, and paying the full salary from this record closes it.')
        if adopt:
            state['warnings'].append(
                f'Salary advance #{adopt.pk} ({adopt.get_status_display().lower()}) is open for '
                f'{pay_period.period_name}. Its payroll is approved, so the advance is converted to '
                'a salary payment from its own page rather than paid separately.')
        return state

    recovery = rules.recovery_period_from(pay_period, employee)
    if recovery is None:
        return block(f'No pay period from {pay_period.period_name} on can recover an advance yet. '
                     'Create the next pay period first.')
    state['recovery_period'] = _period(recovery)
    if recovery != pay_period:
        state['warnings'].append(
            f'{pay_period.period_name} can no longer take a deduction, so the advance is recovered '
            f'from {recovery.period_name}.')

    if adopt:
        evaluation = AdvanceHeadroom(employee, recovery, exclude_pk=adopt.pk).evaluate()
        state['adopt_advance'] = _advance_summary(adopt)
        # The screen explains the takeover beside the amount (adopt_advance, suggested_from).
    else:
        evaluation = headroom_for(employee, recovery.pk)
    state['headroom_evaluation'] = evaluation
    headroom = evaluation.get('headroom') if evaluation else None
    cap = money(headroom['max_requestable']) if headroom else None
    if headroom is None:
        state['warnings'].append(
            ((evaluation or {}).get('reason') or 'The advance limit could not be worked out.')
            + ' Any amount can still be recorded; check it against the salary.')
    elif cap <= ZERO:
        state['warnings'].append(
            'The predicted limit for this period is already used by other advances. Anything '
            'recorded is above it and is recovered from the next salary, carried forward if it '
            'does not fit.')
    # An advance the employee already applied for is what they asked for, so the record starts
    # from it (the screen says so and offers the predicted maximum instead); otherwise it starts
    # from the predicted maximum.
    suggested = cap if cap and cap > ZERO else None
    if adopt:
        suggested = money(adopt.advance_amount)
        state['suggested_from'] = 'ADVANCE'
    state.update(route=ROUTE_ADVANCE, suggested_amount=suggested, cap=cap, max_amount=cap,
                 amount_basis=Record.AMOUNT_BASIS_ADVANCE_HEADROOM)
    if run and run.status in ('CALCULATED', 'FINALIZED'):
        state['warnings'].append(
            f'Payroll for {pay_period.period_name} is already {run.get_status_display().lower()} '
            f'({run.run_name}). If this is resolved by an advance, the run has to be recalculated '
            'for it to be recovered.')
    return state


def over_cap(state, amount):
    """How far ``amount`` is above the predicted maximum in ``state`` (zero if not)."""
    cap = state.get('cap')
    if cap is None or amount is None:
        return ZERO
    return max(money(amount) - money(cap), ZERO)


# --- an existing record ----------------------------------------------------------------------

def _advance_block(advance):
    if advance is None:
        return None
    disbursed = advance.disbursements.filter(status='POSTED').aggregate(
        total=Sum('disbursed_amount'))['total'] or ZERO
    return {
        'id': advance.pk,
        'status': advance.status,
        'status_display': advance.get_status_display(),
        'advance_amount': money(advance.advance_amount),
        'outstanding_to_disburse': money(advance.advance_amount - disbursed),
        'advance_date': advance.advance_date,
        'approved_at': advance.approved_at,
        'recovery_period_name': advance.recovery_start_period.period_name
        if advance.recovery_start_period_id else None,
        'remaining_balance': money(advance.remaining_balance),
    }


def _step(key, label, state, at=None, by=None, note=None):
    return {'key': key, 'label': label, 'state': state, 'at': at, 'by': by, 'note': note}


def _who(employee):
    return employee.employee_full_name() if employee else None


def _steps(record, route, payroll_status, advance):
    created = _step('RECORDED', 'Recorded', 'done', record.created_at, _who(record.created_by))
    resolved = record.status == Record.STATUS_RESOLVED
    if route == ROUTE_PAYROLL:
        approved = payroll_status in ('APPROVED', 'PAID') or resolved
        return [
            created,
            _step('PAYROLL_APPROVED', 'Payroll approved', 'done' if approved else 'current'),
            _step('PAID', 'Paid from payroll', 'done' if resolved else ('current' if approved else 'todo'),
                  record.resolved_at if resolved else None, _who(record.resolved_by) if resolved else None),
        ]
    status = advance.status if advance else None
    order = ['DRAFT', 'PENDING', 'APPROVED', 'DISBURSED']
    failed = status in ADVANCE_DEAD
    if failed:
        reached = 1  # drafted and submitted, then turned down
    elif status == 'PARTIALLY_DISBURSED':
        reached = order.index('APPROVED')  # still waiting on the rest of the money
    elif status in order:
        reached = order.index(status)
    else:
        reached = 3 if status in ('PAID', 'RECOVERED') else -1

    def state_for(index):
        if reached >= index:
            return 'done'
        if failed and index == 2:
            return 'failed'
        return 'current' if reached + 1 == index and not failed else 'todo'

    return [
        created,
        _step('ADVANCE_CREATED', 'Advance raised', state_for(0),
              record.route_started_at, _who(record.route_started_by)),
        _step('ADVANCE_SUBMITTED', 'Submitted', state_for(1)),
        _step('ADVANCE_APPROVED', 'Approved', state_for(2),
              advance.approved_at if advance and reached >= 2 else None,
              note=advance.get_status_display() if failed else None),
        _step('ADVANCE_DISBURSED', 'Disbursed', state_for(3),
              record.resolved_at if resolved else None),
    ]


def resolution_state(record):
    """Where ``record`` stands and the one thing to do next. The detail page renders this."""
    from service_payroll.utils.utils_salary_advance.utils_advance_salary_paid import salary_paid_reason

    payroll, run, snapshot = payroll_snapshot(record.employee, record.pay_period)
    advance = record.salary_advance
    action = {'key': NONE, 'label': 'Resolved', 'hint': None}
    blocked_reason = None
    headroom_evaluation = None
    available_route = None

    def act(key, hint=None):
        action.update(key=key, label=dict(NEXT_ACTION_CHOICES)[key], hint=hint)

    from .resolution import excess_pending

    if record.status == Record.STATUS_RESOLVED:
        route = record.resolution_route
        # Paid from payroll with the rest as an advance: both legs are part of the outcome.
        advance = advance or record.excess_advance
    elif excess_pending(record):
        # Paid from payroll, and the part above the salary owed is still to go out as an
        # advance recovered from the next period.
        route = ROUTE_PAYROLL
        advance = record.excess_advance
        available_route = ROUTE_ADVANCE
        act(DISBURSE_ADVANCE,
            f'The salary is paid. Disburse salary advance #{advance.pk} '
            f'({money(advance.advance_amount - advance.disbursed_amount):,.2f}) for the rest; it is '
            f'recovered from {advance.recovery_start_period.period_name}.')
    elif advance is not None and advance.status in ADVANCE_IN_FLIGHT:
        route = ROUTE_ADVANCE
        available_route = ROUTE_ADVANCE
        # A part-paid advance may be finished regardless of the salary; see
        # AdvanceDisbursementUtilsBase.assert_disbursable.
        paid_reason = None if advance.status == 'PARTIALLY_DISBURSED' else salary_paid_reason(advance)
        if advance.status == 'DRAFT':
            act(SUBMIT_ADVANCE, f'Salary advance #{advance.pk} is a draft. Submit it so it goes to '
                                'the approvers.')
        elif advance.status == 'PENDING':
            act(AWAIT_APPROVAL, f'Salary advance #{advance.pk} is with the approvers. It moves on '
                                'here as soon as it is approved.')
        elif advance.status == 'PARTIALLY_DISBURSED':
            act(DISBURSE_ADVANCE, f'Salary advance #{advance.pk} is partly paid. Disburse the rest '
                                  'to finish paying the employee.')
        else:
            act(DISBURSE_ADVANCE, f'Salary advance #{advance.pk} is approved. Disburse it to pay the '
                                  'employee and resolve this record.')
        if advance.status in ('APPROVED', 'PARTIALLY_DISBURSED'):
            from service_payroll.utils.utils_salary_advance.utils_advance_conversion import (
                approved_run_reason,
            )
            if approved_run_reason(advance):
                act(CONVERT_ADVANCE, f'The {record.pay_period.period_name} payroll is approved, so '
                                     f'salary advance #{advance.pk} is paid as part of that salary: '
                                     'convert it from the advance\'s page.')
        if paid_reason:
            act(BLOCKED)
            blocked_reason = paid_reason
    elif run and payroll and run.status == 'APPROVED' and not snapshot['is_paid']:
        route = available_route = ROUTE_PAYROLL
        if snapshot['on_hold']:
            act(BLOCKED)
            blocked_reason = 'The salary is on hold. Release the hold in Payroll Disbursement to pay it.'
        elif snapshot['outstanding'] is not None and snapshot['outstanding'] <= ZERO:
            act(BLOCKED)
            blocked_reason = 'Nothing is left to pay on this salary.'
        else:
            act(PAY_FROM_PAYROLL, f'{run.run_name} is approved. Pay the employee from it now '
                                  'through payroll disbursement.')
            if snapshot['early_payout_request']:
                # Either side may pay: there is one salary and one voucher. Paying it in full
                # here closes the request; paying the request resolves this record.
                req = snapshot['early_payout_request']
                action['hint'] += (f' Early payout request #{req["id"]} '
                                   f'({req["status_display"].lower()}) is open for the same salary; '
                                   'paying it in full here closes that request too.')
            excess = money(record.amount) - money(snapshot['outstanding'] or ZERO)
            if snapshot['outstanding'] is not None and excess > ZERO:
                from .rules import recovery_period_from
                later = recovery_period_from(record.pay_period, record.employee, after=True)
                action['hint'] += (f' The {excess:,.2f} above the salary goes out in the same '
                                   'payment as a salary advance'
                                   + (f' recovered from {later.period_name}.' if later else '.'))
    else:
        route = ROUTE_ADVANCE
        from .rules import recovery_period_from
        recovery = recovery_period_from(record.pay_period, record.employee)
        if recovery is None:
            act(BLOCKED)
            blocked_reason = (f'No pay period from {record.pay_period.period_name} on can recover an '
                              'advance yet. Create the next pay period, or wait for payroll to be '
                              'approved and pay it from there.')
        else:
            available_route = ROUTE_ADVANCE
            dead = advance is not None and advance.status in ADVANCE_DEAD
            act(START_ADVANCE,
                (f'Salary advance #{advance.pk} was {advance.get_status_display().lower()}. '
                 if dead else '')
                + f'Payroll for {record.pay_period.period_name} is not approved, so the money goes '
                  'out as a salary advance: raise it (approved straight away for an emergency), '
                  'then disburse it'
                + (f'. It is recovered from {recovery.period_name}.' if recovery != record.pay_period
                   else '.'))
            if run and run.status in ('CALCULATED', 'FINALIZED'):
                action['hint'] += (f' {run.run_name} is {run.get_status_display().lower()}; '
                                   'recalculate it once the advance is disbursed.')
            from service_payroll.utils.utils_salary_advance.utils_advance_headroom import headroom_for
            headroom_evaluation = headroom_for(record.employee, recovery.pk)

    return {
        'status': record.status,
        'route': route,
        'available_route': available_route,
        'next_action': action,
        'blocked_reason': blocked_reason,
        'payroll': snapshot,
        'advance': _advance_block(advance),
        'pay_amount': (
            min(money(record.amount), snapshot['outstanding'])
            if available_route == ROUTE_PAYROLL and snapshot['outstanding'] is not None else None
        ),
        'steps': _steps(record, route, snapshot['status'], advance),
        # The advance caps, when the next step is to raise one: the modal shows them.
        'headroom_evaluation': headroom_evaluation,
    }


def next_action_key(record):
    return resolution_state(record)['next_action']['key']
