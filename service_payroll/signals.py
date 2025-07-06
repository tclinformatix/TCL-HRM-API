# payroll/signals.py
from django.db.models.signals import post_save
from django.dispatch import receiver
from .models import PayrollSettings
from .celery_beat import setup_fiscal_year_schedule
from celery.utils.log import get_task_logger

logger = get_task_logger(__name__)

@receiver(post_save, sender=PayrollSettings)
def payroll_settings_saved(sender, instance, created, **kwargs):
    logger.info(f"PayrollSettings {instance} {'created' if created else 'updated'}")
    setup_fiscal_year_schedule(instance.company)
