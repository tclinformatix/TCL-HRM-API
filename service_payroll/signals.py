# payroll/signals.py
from django.core.exceptions import ValidationError
from django.db.models.signals import post_save, pre_delete
from django.dispatch import receiver
from .models import PayrollSettings, SalaryAdvance, EmployeeLoan, PayrollRun
from .celery_beat import setup_fiscal_year_schedule
from celery.utils.log import get_task_logger
from signatory_bridge.client import ERPSignatoryClient, ERPSignatoryError

logger = get_task_logger(__name__)

@receiver(post_save, sender=PayrollSettings)
def payroll_settings_saved(sender, instance, created, **kwargs):
    logger.info(f"PayrollSettings {instance} {'created' if created else 'updated'}")
    setup_fiscal_year_schedule(instance.company)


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

@receiver(pre_delete, sender=PayrollRun)
def payroll_run_pre_delete(sender, instance, **kwargs):
    try:
        ERPSignatoryClient().delete_approvals('payroll_run', instance.pk)
    except ERPSignatoryError as e:
        raise ValidationError(f"Cannot delete payroll run: ERP signatory cleanup failed: {e}")
