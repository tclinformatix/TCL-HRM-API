# celery_beat.py
from celery.schedules import crontab
from django_celery_beat.models import PeriodicTask, CrontabSchedule
import json
import logging

from .models import AttendanceSettings, WorkShift
from datetime import timedelta, date

logger = logging.getLogger(__name__)


def setup_company_attendance_schedule(attendance_settings,workshift):
    """
    Set up Celery Beat schedule for a specific company.
    Now handles multiple work shifts properly.
    """
    company = attendance_settings.company
    
    if not workshift:
        logger.warning(f"No work shifts found for company {company.name}")
        return
    
    # Use the earliest shift for the main attendance processing
    earliest_shift = workshift
    
    # Calculate run time (start time + grace period from attendance settings)
    start_hour = earliest_shift.start_time.hour
    start_minute = earliest_shift.start_time.minute + earliest_shift.grace_period_minutes
    
    # Handle minute overflow
    if start_minute >= 60:
        start_hour += start_minute // 60
        start_minute = start_minute % 60
    start_hour %= 24
    
    # Create crontab schedules for each working day
    for day_name in attendance_settings.working_days:
        day_number = get_weekday_number(day_name)
        
        if day_number is not None:
            # Create or update crontab schedule for attendance processing
            schedule, created = CrontabSchedule.objects.get_or_create(
                minute=start_minute,
                hour=start_hour,
                day_of_week=day_number,
                day_of_month='*',
                month_of_year='*'
            )
            
            # Create or update periodic task for attendance processing
            task_name = f"{workshift.pk}_attendance_{company.id}_{day_name}"
            
            PeriodicTask.objects.update_or_create(
                name=task_name,
                defaults={
                    'task': 'attendance.tasks.process_company_attendance',
                    'crontab': schedule,
                    'args': json.dumps([str(company.id)]),
                    'kwargs': json.dumps({'periodic_task_name': task_name}),
                    'enabled': True,
                    'description': f'Process attendance for {company.name} on {day_name} (Based on earliest shift: {earliest_shift.name})'
                }
            )

            end_of_the_day_attendance_schedule, created = CrontabSchedule.objects.get_or_create(
                minute=59,#earliest_shift.end_time.minute
                hour=23,#earliest_shift.end_time.hour,
                day_of_week=day_number,
                day_of_month='*',
                month_of_year='*'
            )

            end_of_the_day_task_attendance = f"{workshift.pk}_end_of_the_day_attendance_{company.id}_{day_name}"

            PeriodicTask.objects.update_or_create(
                name=end_of_the_day_task_attendance,
                defaults={
                    'task': 'attendance.tasks.process_company_attendance',
                    'crontab': end_of_the_day_attendance_schedule,
                    'args': json.dumps([str(company.id)]),
                    'kwargs': json.dumps({'periodic_task_name': end_of_the_day_task_attendance}),
                    'enabled': True,
                    'description': f'Process attendance for {company.name} on {day_name} (Based on earliest shift: {earliest_shift.name})'
                }
            )

            if WorkShift.objects.filter(company=company,is_night_shift=True).exists():

                end_of_the_day_attendance_schedule_night_shift, created = CrontabSchedule.objects.get_or_create(
                    minute=59,#earliest_shift.end_time.minute
                    hour=11,#earliest_shift.end_time.hour,
                    day_of_week=day_number,
                    day_of_month='*',
                    month_of_year='*'
                )

                end_of_the_day_task_attendance_night_shift = f"{workshift.pk}_end_of_the_day_attendance_night_shift_{company.id}_{day_name}"

                PeriodicTask.objects.update_or_create(
                    name=end_of_the_day_task_attendance_night_shift,
                    defaults={
                        'task': 'attendance.tasks.process_company_attendance',
                        'crontab': end_of_the_day_attendance_schedule_night_shift,
                        'args': json.dumps([str(company.id)]),
                        # Resolve "yesterday" at run time. This used to embed a literal
                        # date computed when the schedule was created, so the task
                        # reprocessed that one frozen date on every future run.
                        'kwargs': json.dumps({'process_previous_day': True,'periodic_task_name': end_of_the_day_task_attendance_night_shift}),
                        'enabled': True,
                        'description': f'Process attendance for {company.name} on {day_name} (Based on earliest shift: {earliest_shift.name})'
                    }
                )
            
            logger.info(f"Created/updated attendance task for {company.name} on {day_name}")
    
    # Set up late arrival checks for each shift
    if workshift.repeat_late_schedule > 0:
        setup_late_check_for_shift(company, workshift, attendance_settings.working_days)


def setup_late_check_for_shift(company, workshift, working_days):
    """
    Set up the intra-day re-sync for a specific workshift.

    Named "late check" for historical reasons, but it schedules a full
    process_company_attendance run: re-ingesting BioTime through the day is how
    mid-day punches actually land on the record, and late/present is decided there.
    """
    # Calculate late check time (30 minutes after shift start + grace period)
    late_check_minute = workshift.start_time.minute + workshift.grace_period_minutes + 30
    late_check_hour = workshift.start_time.hour
    
    # Handle minute overflow
    if late_check_minute >= 60:
        late_check_hour += late_check_minute // 60
        late_check_minute = late_check_minute % 60
    
    # A shift that ends at or before its start crosses midnight; its hours run past 24
    # and the cron day rolls over with them. Without this the loop below never ran for
    # a night shift (end hour < start hour), so night shifts got no intra-day checks.
    end_hour = workshift.end_time.hour
    if end_hour <= workshift.start_time.hour:
        end_hour += 24
    step = max(1, workshift.repeat_late_schedule or 1)  # 0 would loop forever
    
    for day_name in working_days:
        day_number = get_weekday_number(day_name)
        
        if day_number is not None:
            # Create late check schedule
            count = 0
            late_check_hours = late_check_hour
            while (late_check_hours < end_hour):
                late_schedule, created = CrontabSchedule.objects.get_or_create(
                    minute=late_check_minute,
                    hour=late_check_hours % 24,
                    day_of_week=(day_number + late_check_hours // 24) % 7,
                    day_of_month='*',
                    month_of_year='*'
                )
                
                # Create late check task with shift-specific name
                late_task_name = f"{workshift.pk}_late_check_{company.id}_{workshift.id}_{day_name}_{count}"
                
                PeriodicTask.objects.update_or_create(
                    name=late_task_name,
                    defaults={
                        'task': 'attendance.tasks.process_company_attendance',
                        'crontab': late_schedule,
                        'args': json.dumps([str(company.id)]),
                        'kwargs': json.dumps({'periodic_task_name': late_task_name}),
                        'enabled': True,
                        'description': f'Intra-day attendance re-sync for {company.name} - {workshift.name} on {day_name}'
                    }
                )
                
                logger.info(f"Created/updated late check task for {company.name} - {workshift.name} on {day_name}")
                late_check_hours += step
                count += 1

def update_company_attendance_schedule(company_id,workshift_id):
    """
    Update attendance schedule for a specific company when settings change.
    Now handles both attendance settings and workshift changes.
    """
    try:
        # Clean up ALL old tasks for this company (attendance and late checks)
        old_attendance_tasks = PeriodicTask.objects.filter(
            name__startswith=f"{workshift_id}_attendance_{company_id}_"
        )
        old_late_tasks = PeriodicTask.objects.filter(
            name__startswith=f"{workshift_id}_late_check_{company_id}_"
        )
        # Left behind by an update they would run on forever with workshift=None.
        old_end_of_day_tasks = PeriodicTask.objects.filter(
            name__startswith=f"{workshift_id}_end_of_the_day_attendance_{company_id}_"
        ) | PeriodicTask.objects.filter(
            name__startswith=f"{workshift_id}_end_of_the_day_attendance_night_shift_{company_id}_"
        )
        
        # Count for logging
        total_old_tasks = (old_attendance_tasks.count() + old_late_tasks.count()
                           + old_end_of_day_tasks.count())
        
        # Delete old tasks
        old_attendance_tasks.delete()
        old_late_tasks.delete()
        old_end_of_day_tasks.delete()
        
        logger.info(f"Deleted {total_old_tasks} old tasks for company {company_id}")
        
        # Check if company has attendance settings
        try:
            attendance_settings = AttendanceSettings.objects.get(company_id=company_id)
            workshift = WorkShift.objects.get(pk=workshift_id)
            
            # Only set up new schedule if biometric tracking is enabled
            if 'biometric' in attendance_settings.tracking_methods:
                setup_company_attendance_schedule(attendance_settings,workshift)
                logger.info(f"Successfully updated attendance schedules for company {company_id}")
            else:
                logger.info(f"Biometric tracking not enabled for company {company_id} - schedules not created")
                
        except AttendanceSettings.DoesNotExist:
            logger.warning(f"No attendance settings found for company {company_id} - schedules not created")
        
        return True
        
    except Exception as e:
        logger.error(f"Error updating company attendance schedule for {company_id}: {str(e)}")
        return False


def disable_company_attendance_schedule(company_id,workshift_id):
    """
    Disable attendance schedule for a company.
    Now handles both attendance and late check tasks.
    """
    try:
        # Find all attendance and late check tasks for this company
        attendance_tasks = PeriodicTask.objects.filter(
            name__startswith=f"{workshift_id}_attendance_{company_id}_"
        )
        late_check_tasks = PeriodicTask.objects.filter(
            name__startswith=f"{workshift_id}_late_check_{company_id}_"
        )
        # The night-shift variant has "night_shift_" before the company id, so the plain
        # prefix misses it and its task kept running after the shift was removed.
        end_of_the_day_tasks = PeriodicTask.objects.filter(
            name__startswith=f"{workshift_id}_end_of_the_day_attendance_{company_id}_"
        ) | PeriodicTask.objects.filter(
            name__startswith=f"{workshift_id}_end_of_the_day_attendance_night_shift_{company_id}_"
        )
        total_tasks = attendance_tasks.count() + late_check_tasks.count() + end_of_the_day_tasks.count()
        attendance_tasks.delete()
        late_check_tasks.delete()
        end_of_the_day_tasks.delete()
        logger.info(f"Disabled and deleted {total_tasks} attendance tasks for company {company_id}")
        return True
        
    except Exception as e:
        logger.error(f"Error disabling company attendance schedule for {company_id}: {str(e)}")
        return False


def get_weekday_number(day_name):
    """
    Convert day name to crontab day number.
    Sunday = 0, Monday = 1, ..., Saturday = 6
    """
    day_map = {
        'sunday': 0,
        'monday': 1,
        'tuesday': 2,
        'wednesday': 3,
        'thursday': 4,
        'friday': 5,
        'saturday': 6
    }
    return day_map.get(day_name.lower())


def cleanup_orphaned_schedules():
    """
    Clean up orphaned crontab schedules that are no longer used by any periodic tasks.
    Call this periodically to keep the database clean.
    """
    try:
        # Find CrontabSchedules that are not referenced by any PeriodicTask
        orphaned_schedules = CrontabSchedule.objects.filter(
            periodictask__isnull=True
        )
        
        count = orphaned_schedules.count()
        orphaned_schedules.delete()
        
        logger.info(f"Cleaned up {count} orphaned crontab schedules")
        return count
        
    except Exception as e:
        logger.error(f"Error cleaning up orphaned schedules: {str(e)}")
        return 0
    

def setup_auto_lock_schedule(attendance_settings):
    """
    Set up auto lock schedule for a specific company.
    """
    if not attendance_settings.auto_lock_enabled:
        return
    
    company = attendance_settings.company
    lock_day = attendance_settings.lock_day_of_month
    
    # Create crontab schedule - runs at 2 AM on the specified day of each month.
    # A lock day of 29-31 does not exist in every month, so it fires on days 28-31 and
    # AttendanceLock.check_and_lock_attendance picks the clamped day.
    schedule, created = CrontabSchedule.objects.get_or_create(
        minute=0,
        hour=2,
        day_of_week='*',
        day_of_month=str(lock_day) if lock_day <= 28 else '28-31',
        month_of_year='*'
    )
    
    # Create or update periodic task
    task_name = f"auto_lock_{company.id}"
    
    PeriodicTask.objects.update_or_create(
        name=task_name,
        defaults={
            'task': 'attendance.tasks.auto_lock_attendance',
            'crontab': schedule,
            'args': json.dumps([str(company.id)]),
            'kwargs': json.dumps({}),
            'enabled': True,
            'description': f'Auto lock attendance for {company.name} on day {lock_day} of each month'
        }
    )
    
    logger.info(f"Created/updated auto lock task for {company.name} - runs on day {lock_day}")


def update_company_auto_lock_schedule(company_id):
    """
    Update auto lock schedule for a specific company.
    """
    try:
        # Clean up old auto lock task
        old_task = PeriodicTask.objects.filter(name=f"auto_lock_{company_id}")
        if old_task.exists():
            old_task.delete()
            logger.info(f"Deleted old auto lock task for company {company_id}")
        
        # Check if company has attendance settings with auto lock enabled
        try:
            attendance_settings = AttendanceSettings.objects.get(company_id=company_id)
            
            if attendance_settings.auto_lock_enabled:
                setup_auto_lock_schedule(attendance_settings)
                logger.info(f"Successfully updated auto lock schedule for company {company_id}")
            else:
                logger.info(f"Auto lock disabled for company {company_id} - schedule not created")
                
        except AttendanceSettings.DoesNotExist:
            logger.warning(f"No attendance settings found for company {company_id} - auto lock not created")
        
        return True
        
    except Exception as e:
        logger.error(f"Error updating auto lock schedule for company {company_id}: {str(e)}")
        return False


def disable_company_auto_lock_schedule(company_id):
    """
    Disable auto lock schedule for a company.
    """
    try:
        # Find and delete auto lock task for this company
        auto_lock_task = PeriodicTask.objects.filter(name=f"auto_lock_{company_id}")
        
        if auto_lock_task.exists():
            auto_lock_task.delete()
            logger.info(f"Disabled auto lock task for company {company_id}")
        
        return True
        
    except Exception as e:
        logger.error(f"Error disabling auto lock schedule for company {company_id}: {str(e)}")
        return False