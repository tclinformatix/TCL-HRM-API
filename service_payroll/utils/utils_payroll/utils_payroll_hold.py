"""
Salary holds: HR stopping one employee's salary in one run from being paid.

A hold does not touch the calculation. The record is still computed, approved and accrued
— the company still owes the money, and the ledger should say so — but no disbursement may
pay it, by any route, until a hold is released by someone allowed to release it. The
routes are all ``PayrollUtils.mark_as_paid`` in the end (the disbursement page, the old
``mark-paid`` endpoint, an employee's early-collection request), which is where the refusal
lives; bank advice generation leaves held employees out so the bank is never told to pay
them either.

Holding and releasing are separate permissions (``hold`` and ``release-hold`` on
``payroll-disbursement``), so a company can let one person stop a salary and require
another to restart it. Every hold and release is audit-logged, and releasing needs a note:
"why was this person paid late?" should have an answer with a name on it.
"""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from system_manager.utils.audit_log import AuditLogMixin
from system_manager.utils.private_user_data import PrivateUserData

#: A hold is meaningful from the moment there is a calculated record to hold, until the
#: salary is paid. DRAFT has no records yet; PAID and CANCELLED have nothing left to stop.
HOLDABLE_RUN_STATUSES = ('CALCULATED', 'FINALIZED', 'APPROVED')


def _shown(names, limit=5):
    shown = ', '.join(names[:limit])
    if len(names) > limit:
        shown += f' and {len(names) - limit} more'
    return shown


class PayrollHoldUtils:

    def __init__(self, request):
        self.request = request
        self.audit_logger = AuditLogMixin()

    # ------------------------------------------------------------------ reading

    @staticmethod
    def active_holds(payroll_run):
        """``{employee_id: PayrollRecordHold}`` for every active hold in the run."""
        from service_payroll.models import PayrollRecordHold

        return {
            hold.employee_id: hold
            for hold in PayrollRecordHold.objects.filter(
                payroll_run=payroll_run, status=PayrollRecordHold.STATUS_ACTIVE,
            ).select_related('held_by')
        }

    @staticmethod
    def active_hold_employee_ids(payroll_run):
        from service_payroll.models import PayrollRecordHold

        return set(
            PayrollRecordHold.objects.filter(
                payroll_run=payroll_run, status=PayrollRecordHold.STATUS_ACTIVE,
            ).values_list('employee_id', flat=True)
        )

    @classmethod
    def assert_not_held(cls, payroll_run, employee_ids):
        """Refuse, naming them, if any of these employees' salary is on hold in the run."""
        held = sorted(set(map(str, employee_ids)) & cls.active_hold_employee_ids(payroll_run))
        if held:
            raise ValidationError(
                f"The salary of {len(held)} employee(s) is on hold in "
                f"{payroll_run.run_name}: {_shown(held)}. A held salary cannot be paid until "
                f"the hold is released."
            )

    # ------------------------------------------------------------------ writing

    @transaction.atomic
    def place(self, payroll_run, employee_ids, category, reason):
        """Hold the salary of each named employee in ``payroll_run``. Returns the holds."""
        from service_payroll.models import PayrollRecord, PayrollRecordHold

        PrivateUserData.can_action(self.request, payroll_run.company_id)

        if payroll_run.status not in HOLDABLE_RUN_STATUSES:
            raise ValidationError(
                f"{payroll_run.run_name} is {payroll_run.status}. A salary can be held once "
                f"the run is calculated and until it is paid."
            )
        employee_ids = sorted({str(e) for e in (employee_ids or []) if str(e).strip()})
        if not employee_ids:
            raise ValidationError("Choose at least one employee whose salary to hold.")
        reason = str(reason or '').strip()
        if not reason:
            raise ValidationError("A reason is required to hold a salary.")
        category = str(category or 'OTHER').strip().upper()
        if category not in dict(PayrollRecordHold.CATEGORY_CHOICES):
            raise ValidationError(f"'{category}' is not a hold category.")

        # Locked so a disburser cannot pay someone in the instant they are being held.
        records = {
            record.employee_id: record
            for record in PayrollRecord.objects.select_for_update()
            .filter(payroll_run=payroll_run, employee_id__in=employee_ids)
        }
        missing = [e for e in employee_ids if e not in records]
        if missing:
            raise ValidationError(
                f"{len(missing)} employee(s) have no payroll record in "
                f"{payroll_run.run_name}: {_shown(missing)}."
            )
        paid = [e for e in employee_ids if records[e].is_paid]
        if paid:
            raise ValidationError(
                f"{len(paid)} employee(s) have already been paid in full, so there is "
                f"nothing to hold: {_shown(paid)}."
            )
        already = sorted(set(employee_ids) & self.active_hold_employee_ids(payroll_run))
        if already:
            raise ValidationError(
                f"The salary of {len(already)} employee(s) is already on hold: "
                f"{_shown(already)}."
            )

        acting = self._acting_employee()
        holds = []
        for employee_id in employee_ids:
            hold = PayrollRecordHold.objects.create(
                payroll_run=payroll_run, employee_id=employee_id,
                payroll_record=records[employee_id], category=category, reason=reason,
                held_by=acting, held_at=timezone.now(),
            )
            holds.append(hold)
            self.audit_logger.log_action(
                request=self.request, action='CREATE', model_name='PayrollRecordHold',
                record_id=str(hold.pk),
                changes={
                    'action': 'HOLD_SALARY',
                    'payroll_run': payroll_run.pk,
                    'employee_id': employee_id,
                    'category': category,
                    'reason': reason,
                    'amount_outstanding': str(records[employee_id].outstanding),
                },
            )
        return holds

    @transaction.atomic
    def release(self, hold_ids, note):
        """Release each named active hold. Returns the released holds."""
        from service_payroll.models import PayrollRecordHold

        note = str(note or '').strip()
        if not note:
            raise ValidationError("A note is required to release a salary hold.")
        try:
            hold_ids = sorted({int(h) for h in (hold_ids or [])})
        except (TypeError, ValueError):
            raise ValidationError("Hold ids must be numbers.")
        if not hold_ids:
            raise ValidationError("Choose at least one hold to release.")

        holds = list(
            PayrollRecordHold.objects.select_for_update()
            .select_related('payroll_run')
            .filter(pk__in=hold_ids)
        )
        found = {hold.pk for hold in holds}
        missing = [str(h) for h in hold_ids if h not in found]
        if missing:
            raise ValidationError(f"No salary hold found with id {_shown(missing)}.")
        inactive = [str(hold.pk) for hold in holds
                    if hold.status != PayrollRecordHold.STATUS_ACTIVE]
        if inactive:
            raise ValidationError(
                f"{len(inactive)} of these holds have already been released: "
                f"{_shown(inactive)}."
            )
        for company_id in {hold.payroll_run.company_id for hold in holds}:
            PrivateUserData.can_action(self.request, company_id)

        acting = self._acting_employee()
        now = timezone.now()
        for hold in holds:
            hold.status = PayrollRecordHold.STATUS_RELEASED
            hold.released_by = acting
            hold.released_at = now
            hold.release_note = note
            hold.save(update_fields=[
                'status', 'released_by', 'released_at', 'release_note', 'updated_at'])
            self.audit_logger.log_action(
                request=self.request, action='UPDATE', model_name='PayrollRecordHold',
                record_id=str(hold.pk),
                changes={
                    'action': 'RELEASE_HOLD',
                    'payroll_run': hold.payroll_run_id,
                    'employee_id': hold.employee_id,
                    'held_since': hold.held_at.isoformat() if hold.held_at else None,
                    'note': note,
                },
            )
        # A released salary of zero has nothing to wait for: it is settled now, as it would
        # have been when the accrual posted had it not been held.
        from service_payroll.utils.utils_payroll.utils_payroll_disbursement import (
            PayrollDisbursementUtils,
        )
        for run in {hold.payroll_run_id: hold.payroll_run for hold in holds}.values():
            PayrollDisbursementUtils.settle_zero_net_records(run)
        return holds

    def _acting_employee(self):
        from employee.models import EmployeeBasicInformation

        username = getattr(getattr(self.request, 'user', None), 'username', None)
        if not username:
            return None
        return EmployeeBasicInformation.objects.filter(employee_id=username).first()
