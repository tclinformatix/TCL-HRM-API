# payroll/signals.py
from django.core.exceptions import ValidationError
from django.db.models.signals import post_save, pre_delete
from django.dispatch import receiver
from .models import PayrollSettings, SalaryAdvance
from .celery_beat import setup_fiscal_year_schedule
from celery.utils.log import get_task_logger
from signatory_bridge.client import ERPSignatoryClient, ERPSignatoryError

logger = get_task_logger(__name__)

@receiver(post_save, sender=PayrollSettings)
def payroll_settings_saved(sender, instance, created, **kwargs):
    logger.info(f"PayrollSettings {instance} {'created' if created else 'updated'}")
    setup_fiscal_year_schedule(instance.company)


@receiver(pre_delete, sender=SalaryAdvance)
def salary_advance_pre_delete(sender, instance, **kwargs):
    """
    Fires on every deletion path (admin, SalaryAdvanceUtils.delete_salary_advance_request,
    shell) since it's a model signal, not something callers have to remember
    to invoke. Raising here aborts the delete (pre_delete runs inside the
    same transaction Model.delete() wraps itself in) — a salary advance
    can't be removed from HRM while ERP still holds an approved signatory
    chain for it, mirroring the same fail-loud-and-rollback approach used on
    creation.
    """
    try:
        ERPSignatoryClient().delete_approvals('salary_advance', instance.pk)
    except ERPSignatoryError as e:
        raise ValidationError(f"Cannot delete salary advance: ERP signatory cleanup failed: {e}")
