from django.db.models.signals import post_save, post_delete
from django.dispatch import receiver
from .models import AttendanceSettings
from celery.utils.log import get_task_logger
from .celery_beat import update_company_attendance_schedule,disable_company_attendance_schedule

logger = get_task_logger(__name__)

@receiver(post_save, sender=AttendanceSettings)
def attendance_settings_saved(sender, instance, created, **kwargs):
    """
    Update Celery Beat schedule when attendance settings are saved.
    """
    logger.info(f"Attendance settings 'created' for {instance.company.name}")
    update_company_attendance_schedule(instance.company.id)


@receiver(post_delete, sender=AttendanceSettings)
def attendance_settings_deleted(sender, instance, **kwargs):
    """
    Disable Celery Beat schedule when attendance settings are deleted.
    """
    logger.info(f"Attendance settings deleted for {instance.company.name}")
    disable_company_attendance_schedule(instance.company.id)