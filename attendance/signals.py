# signals.py
from django.db.models.signals import post_save, post_delete, m2m_changed
from django.dispatch import receiver
from .models import AttendanceSettings, WorkShift
from celery.utils.log import get_task_logger
from .celery_beat import update_company_attendance_schedule, disable_company_attendance_schedule,update_company_auto_lock_schedule,disable_company_auto_lock_schedule
from django.core.exceptions import ValidationError
from django.db.models.signals import post_save, pre_delete
from signatory_bridge.client import ERPSignatoryClient, ERPSignatoryError
from attendance.models import AttendanceRegularizationRequest

logger = get_task_logger(__name__)

@receiver(post_save, sender=AttendanceSettings)
def attendance_settings_saved(sender, instance, created, **kwargs):
    """
    Update Celery Beat schedule when attendance settings are saved.
    """
    action = 'created' if created else 'updated'
    logger.info(f"Attendance settings {action} for {instance.company.name}")
    update_company_auto_lock_schedule(instance.company.id)


@receiver(post_delete, sender=AttendanceSettings)
def attendance_settings_deleted(sender, instance, **kwargs):
    """
    Disable Celery Beat schedule when attendance settings are deleted.
    """
    logger.info(f"Attendance settings deleted for {instance.company.name}")
    company = instance.company
    disable_company_auto_lock_schedule(instance.company.id)
    workshifts = WorkShift.objects.filter(company=company)  
    for workshift in workshifts: 
        disable_company_attendance_schedule(instance.company.id, workshift.pk)


@receiver(post_save, sender=WorkShift)
def workshift_saved(sender, instance, created, **kwargs):
    """
    Update Celery Beat schedules for all companies when a workshift is saved.
    """
    action = 'created' if created else 'updated'
    logger.info(f"WorkShift '{instance.name}' {action}")
    
    # Update schedules for all companies associated with this workshift
    for company in instance.company.all():
        logger.info(f"Updating attendance schedule for {company.name} due to workshift change")
        update_company_attendance_schedule(company.id,instance.pk)


@receiver(post_delete, sender=WorkShift)
def workshift_deleted(sender, instance, **kwargs):
    """
    Update Celery Beat schedules for all companies when a workshift is deleted.
    """
    logger.info(f"WorkShift '{instance.name}' deleted")
    
    # Update schedules for all companies that were associated with this workshift
    for company in instance.company.all():
        logger.info(f"Updating attendance schedule for {company.name} due to workshift deletion")
        disable_company_attendance_schedule(company.id,instance.pk)


@receiver(m2m_changed, sender=WorkShift.company.through)
def workshift_company_changed(sender, instance, action, pk_set, **kwargs):
    """
    Update Celery Beat schedules when companies are added/removed from a workshift.
    """
    if action in ['post_add', 'post_remove', 'post_clear']:
        logger.info(f"WorkShift-Company relationship changed for '{instance.name}' - action: {action}")
        
        # Update schedules for affected companies
        if action == 'post_add' and pk_set:
            from business_company.models import Company
            companies = Company.objects.filter(id__in=pk_set)
            for company in companies:
                logger.info(f"Updating schedule for {company.name} - workshift added")
                update_company_attendance_schedule(company.id, instance.pk)  # Added instance.pk
        
        elif action == 'post_remove' and pk_set:
            from business_company.models import Company
            companies = Company.objects.filter(id__in=pk_set)
            for company in companies:
                logger.info(f"Disabling schedule for {company.name} - workshift removed")
                disable_company_attendance_schedule(company.id, instance.pk)  # Changed to disable and added instance.pk
        
        elif action == 'post_clear':
            # When all companies are removed from workshift
            logger.info(f"All companies cleared from workshift '{instance.name}' - schedules will be cleaned up automatically")
            # Note: Tasks will be cleaned up when companies are individually removed or by cleanup functions

@receiver(pre_delete, sender=AttendanceRegularizationRequest)
def attendance_regularization_request_pre_delete(sender, instance, **kwargs):
    try:
        ERPSignatoryClient().delete_approvals('attendance_regularization_request', instance.pk)
    except ERPSignatoryError as e:
        raise ValidationError(f"Cannot delete attendance_regularization_request: ERP signatory cleanup failed: {e}")