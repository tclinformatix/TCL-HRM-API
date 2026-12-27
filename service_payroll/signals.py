# payroll/signals.py
from django.core.exceptions import ValidationError
from django.db.models.signals import post_save, pre_delete, pre_save
from django.dispatch import receiver
import threading

from .models import AttendancePayrollRule, PayrollSettings, SalaryAdvance, EmployeeLoan, LoanSettlement, PayrollRun
from .celery_beat import setup_fiscal_year_schedule
from .utils.utils_payroll import attendance_rules
from celery.utils.log import get_task_logger
from signatory_bridge.client import ERPSignatoryClient, ERPSignatoryError

logger = get_task_logger(__name__)

#: Set while this module is writing one of the two sides of the PayrollSettings <->
#: late-rule mirror, so the other side's save does not bounce straight back.
_mirror_guard = threading.local()


def mirroring_in_progress():
    return getattr(_mirror_guard, 'active', False)


class suspend_late_rule_mirror:
    """Context manager the rules API uses when it writes the PayrollSettings side."""

    def __enter__(self):
        self._previous = mirroring_in_progress()
        _mirror_guard.active = True
        return self

    def __exit__(self, *exc):
        _mirror_guard.active = self._previous
        return False


@receiver(post_save, sender=PayrollSettings)
def payroll_settings_saved(sender, instance, created, **kwargs):
    logger.info(f"PayrollSettings {instance} {'created' if created else 'updated'}")
    setup_fiscal_year_schedule(instance.company)

    if created:
        # A company with payroll configured must have an attendance rule set, or its
        # attendance would silently cost nothing. The seeded set reproduces the
        # behaviour that used to be hardcoded, so this changes no numbers.
        attendance_rules.ensure_default_rules(instance.company, payroll_settings=instance)

    if not mirroring_in_progress():
        _mirror_late_settings_into_rule(instance)


def _mirror_late_settings_into_rule(payroll_settings):
    """
    Project ``PayrollSettings.late_*`` onto the company-wide late rule.

    The four late columns are the write surface the existing settings page and its API
    use, and they keep working: whatever they say becomes the company-level late rule,
    which is what the calculation now reads. Location- and department-scoped late rules
    are deliberately never touched — they have no ``PayrollSettings`` equivalent, so
    mirroring onto them would let editing the company page silently erase a site's own
    policy.
    """
    from attendance.models import AttendanceStatus

    rule = (AttendancePayrollRule.objects
            .filter(company=payroll_settings.company,
                    status=AttendanceStatus.LATE,
                    location__isnull=True,
                    department__isnull=True)
            .order_by('-effective_from', '-pk')
            .first())

    values = {
        'mode': AttendancePayrollRule.MODE_THRESHOLD,
        'occurrence_threshold': int(payroll_settings.late_days_threshold or 1),
        'penalty_days': payroll_settings.late_days_amount,
        'penalty_percentage': payroll_settings.late_penalty_percentage,
        'is_active': bool(payroll_settings.allow_late_penalty),
    }

    with suspend_late_rule_mirror():
        if rule is None:
            AttendancePayrollRule.objects.create(
                company=payroll_settings.company,
                status=AttendanceStatus.LATE,
                effective_from=attendance_rules.LEGACY_EFFECTIVE_FROM,
                **values,
            )
            return

        if all(getattr(rule, field) == value for field, value in values.items()):
            return
        for field, value in values.items():
            setattr(rule, field, value)
        rule.save()


def _refuse_if_disbursed(instance, related_name, label):
    """
    A disbursed loan or advance is money that left the business and a voucher in the ledger.

    Deleting the HRM record would strand that voucher pointing at nothing, and the employee's
    sub-ledger would keep a balance no document explains. Void the disbursement first — that
    reverses the voucher properly — and then the record can go.

    The FK is PROTECT as well, so the database refuses this too; this exists to say why.
    """
    posted = getattr(instance, related_name).filter(status='POSTED').count()
    if posted:
        raise ValidationError(
            f"Cannot delete this {label}: it has {posted} posted disbursement(s) with "
            f"vouchers in the ledger. Void the disbursement first, which reverses the "
            f"voucher, and then delete."
        )


@receiver(pre_delete, sender=SalaryAdvance)
def salary_advance_pre_delete(sender, instance, **kwargs):
    _refuse_if_disbursed(instance, 'disbursements', 'salary advance')
    try:
        ERPSignatoryClient().delete_approvals('salary_advance', instance.pk)
    except ERPSignatoryError as e:
        raise ValidationError(f"Cannot delete salary advance: ERP signatory cleanup failed: {e}")

@receiver(pre_delete, sender=EmployeeLoan)
def employee_loan_pre_delete(sender, instance, **kwargs):
    _refuse_if_disbursed(instance, 'disbursements', 'employee loan')
    try:
        ERPSignatoryClient().delete_approvals('employee_loan', instance.pk)
    except ERPSignatoryError as e:
        raise ValidationError(f"Cannot delete employee loan: ERP signatory cleanup failed: {e}")

@receiver(pre_delete, sender=LoanSettlement)
def loan_settlement_pre_delete(sender, instance, **kwargs):
    if instance.receipts.exists():
        # PROTECT refuses this as well; this says why.
        raise ValidationError(
            "Cannot delete this loan settlement: payments have been recorded on it.")
    if instance.status == LoanSettlement.STATUS_DRAFT:
        return  # Never submitted, so ERP has no approvals for it.
    try:
        ERPSignatoryClient().delete_approvals('loan_settlement', instance.pk)
    except ERPSignatoryError as e:
        raise ValidationError(f"Cannot delete loan settlement: ERP signatory cleanup failed: {e}")

@receiver(pre_delete, sender=PayrollRun)
def payroll_run_pre_delete(sender, instance, **kwargs):
    try:
        ERPSignatoryClient().delete_approvals('payroll_run', instance.pk)
    except ERPSignatoryError as e:
        raise ValidationError(f"Cannot delete payroll run: ERP signatory cleanup failed: {e}")


@receiver(pre_save, sender=PayrollRun)
def payroll_run_status_regression_tripwire(sender, instance, **kwargs):
    """
    Refuse to move a run out of a voucher-bearing status while its vouchers still stand.

    Every deliberate path already unwinds the ledger before it moves a run backwards. This is
    here for the paths that do not — ``bulk_action``'s FINALIZE branch flipped an APPROVED run
    to FINALIZED with a bare ``save()`` and left the accrual voucher in place, so the ledger
    went on carrying a month of salary payable for a run that no longer claimed to be
    approved — and for the paths not yet written.

    It refuses rather than repairs, on purpose. A signal is the wrong place to make a
    blocking call to another service, and a signal that silently reversed a ledger behind
    someone's back would be a worse surprise than the bug. The message names the guard to
    call instead. See ``utils_payroll_status_guard``.
    """
    if not instance.pk:
        return
    update_fields = kwargs.get('update_fields')
    if update_fields is not None and 'status' not in update_fields:
        return

    previous_status = (
        PayrollRun.objects.filter(pk=instance.pk).values_list('status', flat=True).first()
    )
    if previous_status is None or previous_status == instance.status:
        return

    from service_payroll.utils.utils_payroll.utils_payroll_status_guard import (
        VOUCHER_BEARING_STATUSES, assert_no_live_vouchers,
    )

    if previous_status not in VOUCHER_BEARING_STATUSES:
        # Cheap exit before the voucher lookup: only a run that was carrying vouchers can
        # leave any behind.
        return

    # assert_no_live_vouchers reads the run's *current* status to decide, and `instance` has
    # already been mutated to the new one — so it is asked about a stand-in carrying the
    # status still in the database.
    probe = PayrollRun(pk=instance.pk, status=previous_status)
    assert_no_live_vouchers(probe, instance.status)
