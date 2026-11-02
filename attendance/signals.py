# signals.py
from django.db.models.signals import post_save, post_delete, m2m_changed, pre_save
from django.dispatch import receiver
from .models import AttendanceSettings, LocationAttendanceSettings, WorkShift
from business_company.models import Holiday
from celery.utils.log import get_task_logger
from .celery_beat import update_company_attendance_schedule, disable_company_attendance_schedule,update_company_auto_lock_schedule,disable_company_auto_lock_schedule
from django.core.exceptions import ValidationError
from django.db.models.signals import post_save, pre_delete
from signatory_bridge.client import ERPSignatoryClient, ERPSignatoryError
from attendance.models import AttendanceRegularizationRequest
from employee.models import EmployeeWorkSchedule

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


# ---------------------------------------------------------------------------
# Keeping attendance in step with the settings it was computed from
# ---------------------------------------------------------------------------
#
# Attendance is *derived* from a shift and from company settings. Change a shift's
# start time, grace period or break, or flip strict/overtime mode, and every record
# already computed under the old configuration is stale - showing a status and a work
# figure that no longer follow from the current rules.
#
# This could not reasonably be fixed before: correcting a month meant re-crawling the
# BioTime API for every affected day. Now that raw punches are stored, a recompute is
# a pure database operation, so a configuration change can simply mark the affected
# days dirty and let the existing drain task rebuild them.
#
# The window is deliberately bounded. Recomputing all history on every settings save
# would be both surprising and expensive, and older periods are usually locked anyway
# (locked and regularized records are skipped by the engine regardless).

#: How far back a configuration change invalidates already-computed attendance.
RECOMPUTE_WINDOW_DAYS = 62


def _enqueue_window_for(employees, reason):
    """Mark the recent past dirty for these employees. Best effort - never blocks a save."""
    from datetime import timedelta

    from django.db import transaction as db_transaction
    from django.utils import timezone as dj_timezone

    employees = list(employees)
    if not employees:
        return

    def _enqueue():
        try:
            from attendance.attendance_engine import enqueue_recompute

            today = dj_timezone.localdate()
            dates = [today - timedelta(days=offset) for offset in range(RECOMPUTE_WINDOW_DAYS)]
            enqueue_recompute(
                ((employee, date) for employee in employees for date in dates),
                reason=reason,
            )
        except Exception:
            logger.exception("Could not queue an attendance recompute after %s", reason)

    # on_commit so a rolled-back settings change does not leave work queued for a
    # configuration that never took effect.
    db_transaction.on_commit(_enqueue)


def _employees_on_workshift(workshift):
    from employee.models import EmployeeBasicInformation

    return EmployeeBasicInformation.objects.filter(
        employee_work_schedule__workshift=workshift
    ).distinct()


@receiver(post_save, sender=WorkShift)
def workshift_invalidates_attendance(sender, instance, created, **kwargs):
    """A shift's hours changed, so everything measured against it needs rebuilding."""
    if created:
        return
    _enqueue_window_for(_employees_on_workshift(instance), reason='workshift-changed')


#: Settings that feed the calculation. Lock day, geolocation and the like do not, and
#: saving them used to requeue 62 days of every employee.
_CALCULATION_SETTINGS = (
    'standard_work_hours', 'overtime_enabled', 'strict_attendance', 'time_zone', 'working_days',
    'punch_before_shift_minutes', 'punch_after_shift_minutes', 'day_start_time',
)


@receiver(pre_save, sender=AttendanceSettings)
def remember_attendance_settings(sender, instance, **kwargs):
    instance._previous_calculation_values = None
    if instance.pk:
        previous = AttendanceSettings.objects.filter(pk=instance.pk).first()
        if previous is not None:
            instance._previous_calculation_values = {
                f: getattr(previous, f, None) for f in _CALCULATION_SETTINGS
            }


@receiver(post_save, sender=AttendanceSettings)
def attendance_settings_invalidate_attendance(sender, instance, created, **kwargs):
    """
    Strict mode, overtime and timezone all feed the calculation.

    Changing any of them silently altered the meaning of every existing record until
    the next sync happened to touch it.
    """
    if created:
        return

    previous = getattr(instance, '_previous_calculation_values', None)
    if previous is not None and previous == {
        f: getattr(instance, f, None) for f in _CALCULATION_SETTINGS
    }:
        return

    from employee.models import EmployeeBasicInformation

    _enqueue_window_for(
        EmployeeBasicInformation.objects.filter(employee_company=instance.company),
        reason='attendance-settings-changed',
    )


@receiver([post_save, post_delete], sender=LocationAttendanceSettings)
def location_attendance_settings_invalidate_attendance(sender, instance, **kwargs):
    """A location's punch window decides which day owns each punch, so rebuild its people."""
    from employee.models import EmployeeBasicInformation

    _enqueue_window_for(
        EmployeeBasicInformation.objects.filter(employee_working_location_id=instance.location_id),
        reason='location-attendance-settings-changed',
    )


@receiver([post_save, post_delete], sender=Holiday)
def holiday_invalidates_attendance(sender, instance, **kwargs):
    """A holiday added, moved or removed changes which days are owed, so rebuild them."""
    from datetime import timedelta

    from django.utils import timezone as dj_timezone
    from employee.models import EmployeeBasicInformation

    recurring = (instance.is_recurring_weekly or instance.is_recurring_monthly
                 or instance.is_recurring_yearly)
    last_day = instance.end_date or instance.date
    if not recurring and last_day and last_day < dj_timezone.localdate() - timedelta(days=RECOMPUTE_WINDOW_DAYS):
        return  # entirely outside the window that gets rebuilt

    employees = EmployeeBasicInformation.objects.filter(employee_company_id=instance.company_id)
    if instance.location_id:
        employees = employees.filter(employee_working_location_id=instance.location_id)
    _enqueue_window_for(employees, reason='holiday-changed')


@receiver(post_save, sender=EmployeeWorkSchedule)
def work_schedule_invalidates_attendance(sender, instance, created, **kwargs):
    """
    Moving an employee between shifts re-dates their whole recent attendance.

    This is the case that matters most for night shifts: putting someone on a
    22:00-06:00 shift changes which calendar day owns each of their punches, so their
    existing records are not merely mis-scored, they are filed under the wrong dates.
    """
    if instance.employee_id is None:
        return
    _enqueue_window_for([instance.employee], reason='work-schedule-changed')