"""
The emergency-specific rules that sit on top of salary advances.

An emergency record is HR saying "this person needs money now". Three things follow that an
ordinary advance application does not get:

* **No approval workflow.** The advance a record raises (or an advance the record adopts) is
  approved on the spot - the emergency *is* the decision. Nobody in the ERP signatory chain
  is asked; the approval is put in the name of the chain's final signatory (the managing
  director), whose authority it stands on, and the trail says who actually raised it.
* **The cap is advice, not a wall.** The system's predicted maximum (advance headroom, or the
  salary still owed) is shown, and going above it needs an explicit acknowledgement. Payroll
  then recovers the whole advance from the next salary; a shortfall carries forward as
  outstanding deductions, month after month, as for any deduction that does not fit.
* **It works alongside an advance already asked for.** An advance for the same period that
  is not yet paid out is linked to the record rather than blocking it.
"""
import logging

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

logger = logging.getLogger(__name__)

IN_FLIGHT = ('DRAFT', 'PENDING', 'APPROVED', 'PARTIALLY_DISBURSED')
PAID_OUT = ('DISBURSED', 'PAID', 'RECOVERED')


def adoptable_advance(employee, pay_period, exclude_record_id=None):
    """The employee's not-yet-disbursed advance recovering from ``pay_period``, if any, that
    no other open record already owns."""
    from service_payroll.models import EmergencyAdvancePayout as Record, SalaryAdvance

    owned = Record.objects.filter(
        Q(salary_advance__isnull=False), status__in=Record.OPEN_STATUSES)
    if exclude_record_id:
        owned = owned.exclude(pk=exclude_record_id)
    return (SalaryAdvance.objects
            .filter(employee=employee, recovery_start_period=pay_period, status__in=IN_FLIGHT)
            .exclude(pk__in=owned.values('salary_advance_id'))
            .order_by('created_at').first())


def disbursed_advance(employee, pay_period):
    """An advance for ``pay_period`` that has already been paid out - the period is done."""
    from service_payroll.models import SalaryAdvance

    return (SalaryAdvance.objects
            .filter(employee=employee, recovery_start_period=pay_period, status__in=PAID_OUT)
            .order_by('created_at').first())


def recovery_period_from(pay_period, employee, *, after=False):
    """The first pay period, from ``pay_period`` on (or after it), an advance can recover from.

    An emergency against a period that can no longer take a deduction is still met; it is
    simply recovered from the next payroll that can. ``None`` when no such period exists yet.
    """
    from service_payroll.models import PayPeriod
    from service_payroll.utils.utils_salary_advance.utils_advance_recovery_period import (
        is_valid_recovery_start,
    )

    periods = PayPeriod.objects.filter(company_id=pay_period.company_id)
    periods = (periods.filter(start_date__gt=pay_period.end_date) if after
               else periods.filter(start_date__gte=pay_period.start_date))
    for period in periods.order_by('start_date')[:24]:
        if is_valid_recovery_start(period, employee):
            return period
    return None


def uncapped(advance):
    """Whether ``advance`` was deliberately raised above the predicted maximum by an emergency
    record, so the disbursement re-check of the caps must not refuse it."""
    from service_payroll.models import EmergencyAdvancePayout as Record

    if advance is None or not advance.pk:
        return False
    return Record.objects.filter(
        Q(salary_advance=advance, over_cap_acknowledged=True) | Q(excess_advance=advance)).exists()


def final_approver(company_id):
    """The employee in the last layer of the company's salary advance signatory chain (the
    managing director), or ``None`` when ERP cannot say - unreachable, no chain configured,
    or a signatory HRM does not know. The first one when the last layer has several."""
    from employee.models import EmployeeBasicInformation

    try:
        from signatory_bridge.client import ERPSignatoryClient
        employee_ids = ERPSignatoryClient().get_final_signatories('salary_advance', company_id)
    except Exception as exc:
        logger.warning('Could not read the final salary advance signatory of company %s: %s',
                       company_id, exc)
        return None
    for employee_id in employee_ids or []:
        employee = EmployeeBasicInformation.objects.filter(employee_id=employee_id).first()
        if employee is not None:
            return employee
    if employee_ids:
        logger.warning('Final salary advance signatories %s of company %s are not HRM employees',
                       employee_ids, company_id)
    return None


def emergency_approver(employee, actor):
    """Who an emergency approval is recorded against: the final signatory, else ``actor``.
    Returns ``(approver, resolved)``; ``resolved`` is False when it fell back to ``actor``."""
    approver = final_approver(employee.employee_company_id)
    return (approver, True) if approver is not None else (actor, False)


def _name(employee):
    return employee.employee_full_name() if employee is not None else 'someone unknown'


def approve_now(advance, actor, record):
    """Approve ``advance`` without the signatory workflow, for an emergency record.

    The approval is recorded against the chain's final signatory (see
    :func:`emergency_approver`); ``actor`` is who raised it. A pending advance already has an
    approval chain in ERP; it is withdrawn first. ERP refuses that once a layer has signed -
    the approval then stands here regardless (the record is the authority), and the record's
    trail says the chain could not be withdrawn.
    """
    from service_payroll.models import EmergencyAdvancePayoutEvent as Event

    from .resolution import log_event

    note = ''
    if advance.status == 'PENDING':
        try:
            from signatory_bridge.client import ERPSignatoryClient
            ERPSignatoryClient().delete_approvals('salary_advance', advance.pk)
        except Exception as exc:  # pragma: no cover - depends on ERP
            logger.warning('Emergency record %s: could not withdraw approvals of advance %s: %s',
                           record.pk, advance.pk, exc)
            note = ' The approval chain in ERP could not be withdrawn and may still show it.'
    approver, resolved = emergency_approver(record.employee, actor)
    previous = advance.get_status_display().lower()
    advance.status = 'APPROVED'
    advance.approved_by = approver
    advance.approved_at = timezone.now()
    advance.save(update_fields=['status', 'approved_by', 'approved_at', 'updated_at',
                                'installment_amount', 'remaining_balance'])
    if resolved:
        text = (f'Salary advance #{advance.pk} ({previous}) approved by {_name(approver)} (final '
                f'signatory) for the emergency; raised by {_name(actor)}, no approval workflow.')
    else:
        text = (f'Salary advance #{advance.pk} ({previous}) approved for the emergency without the '
                'approval workflow. The final signatory could not be resolved, so it is recorded '
                f'against {_name(actor)}.')
    log_event(record, Event.APPROVAL_SKIPPED, text + note, approver,
              advance_id=advance.pk, raised_by=getattr(actor, 'employee_id', None))
    schedule_emergency_chain(advance)


def push_emergency_chain(advance):
    """Record an emergency approval in ERP, so the final signatory can still reject it.

    ERP gets one layer, already approved, holding the chain's final signatories. It is imported
    rather than created: nobody is asked to approve anything. The layer names no actor or time,
    because the signatory did not act personally - and with a time set, ERP's override window
    would expire and take Override Reject with it.

    Returns True when ERP holds a chain for the advance, False when no final signatory is
    configured. Raises ``ERPSignatoryError`` when ERP cannot be asked.
    """
    from signatory_bridge.client import ERPSignatoryClient, ERPSignatoryError
    from signatory_bridge.status_sync import erp_status_for

    company_id = advance.employee.employee_company_id
    client = ERPSignatoryClient()
    signatories = client.get_final_signatories('salary_advance', company_id)
    if not signatories:
        return False
    try:
        client.import_approvals(
            'salary_advance', advance.pk, company_id,
            layers=[{
                'sequence': 1,
                'role_type': 'signatory',
                'approver_employee_ids': list(signatories),
                'status': 'Approved',
                'comments': 'Approved for an emergency record, without the approval workflow.',
            }],
            submitter_employee_id=advance.employee.employee_id,
            status=erp_status_for('salary_advance', advance.status) or 'approved',
            payload={'advance_amount': str(advance.advance_amount), 'reason': advance.reason},
        )
    except ERPSignatoryError as exc:
        # It went through its own chain (an adopted advance), or was imported before.
        if 'already exist' not in str(exc):
            raise
    return True


def schedule_emergency_chain(advance):
    """Push the chain once the approval is committed. Never fatal: the advance stands without
    it, and ``manage.py backfill_emergency_signatories`` adds it later."""
    from service_payroll.models import SalaryAdvance

    def push():
        try:
            fresh = SalaryAdvance.objects.select_related('employee').filter(pk=advance.pk).first()
            if fresh is not None and not push_emergency_chain(fresh):
                logger.warning('Advance %s has no final signatory to record its emergency approval '
                               'against', advance.pk)
        except Exception:
            logger.exception('Could not record the emergency approval of advance %s in ERP',
                             advance.pk)

    transaction.on_commit(push)


def reapproval_refusal(advance):
    """Why a rejected ``advance`` may not be approved again, or ``None``.

    Once an emergency advance is rejected its record can be edited and can raise another one;
    approving the first again would leave two to pay out.
    """
    from service_payroll.models import EmergencyAdvancePayout as Record
    from service_payroll.models import EmergencyAdvancePayoutEvent as Event
    from service_payroll.utils.utils_salary_advance.utils_advance_same_period import (
        same_period_conflict,
    )

    if advance.status != 'REJECTED':
        return None
    replaced = (Event.objects.filter(payload__advance_id=str(advance.pk))
                .exclude(record__in=Record.objects.filter(
                    Q(salary_advance=advance) | Q(excess_advance=advance)))
                .first())
    if replaced is not None:
        return (f'Emergency record #{replaced.record_id} has since raised another advance in '
                f'place of #{advance.pk}.')
    record = Record.objects.filter(salary_advance=advance).first()
    if record is not None and record.route_started_at and record.events.filter(
            event=Event.EDITED, created_at__gt=record.route_started_at).exists():
        return (f'Emergency record #{record.pk} was edited after advance #{advance.pk} was raised. '
                'Raise a new advance from the record instead.')
    return same_period_conflict(
        advance.employee, advance.recovery_start_period, exclude_advance_pk=advance.pk,
        exclude_record_pk=record.pk if record else None)


def notify_disbursers(records, actor=None):
    """Tell the people who pay salaries and advances that emergency records were raised.

    Sent after commit, one notification per batch, and never fatal: the records are saved
    whether or not the bell rings.
    """
    if not records:
        return
    try:
        from manage_permissions.models import Permission
        from manage_permissions.utils.util_manage_permission import ManagePermission
        from notification.utils.service import notification_service

        company = records[0].employee.employee_company
        first = records[0]
        if len(records) == 1:
            title = f'Emergency payout recorded: {first.employee.employee_full_name()}'
            description = (f'{first.amount:,.2f} for {first.pay_period.period_name} is waiting to '
                           f'be paid (emergency record #{first.pk}).')
            path = f'salary/emergency-advance-payouts/{first.pk}?company_id={company.pk}'
        else:
            total = sum(r.amount for r in records)
            people = len({r.employee_id for r in records})
            title = f'{len(records)} emergency payouts recorded'
            description = (f'{total:,.2f} for {people} employee(s) is waiting to be paid.')
            path = f'salary/emergency-advance-payouts?company_id={company.pk}&status=UNRESOLVED'
        notification = notification_service.create_notification(
            title=title, description=description,
            link=notification_service.generate_link(path), company=company)
        permissions = Permission.objects.filter(
            Q(feature__name='salary-advance-management', action__name='disburse')
            | Q(feature__name='payroll-disbursement', action__name='mark-as-pay')
            | Q(feature__name='payroll-run-management', action__name='mark-as-pay'))
        actor_username = getattr(actor, 'employee_id', None)
        users = [
            user for user in ManagePermission.get_users_with_permission(
                permissions, company_id=company.pk)
            if not actor_username or user.username != actor_username
        ]
        if users:
            notification_service.send_to_multiple_users(notification=notification, users=users)
        return users
    except Exception:
        logger.exception('Could not notify disbursers of emergency records %s',
                         [r.pk for r in records])
        return None
