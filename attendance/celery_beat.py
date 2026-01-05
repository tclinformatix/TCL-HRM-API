# celery_beat.py
from celery.schedules import crontab
from django_celery_beat.models import PeriodicTask, CrontabSchedule
import json
import logging

from .models import AttendanceSettings, WorkShift
from datetime import timedelta, date

logger = logging.getLogger(__name__)


def setup_attendance_schedules():
    """
    Set up Celery Beat schedules for all companies based on their attendance settings.
    This should be called when attendance settings are created or updated.
    """
    try:
        # Get all companies with attendance settings
        companies_with_settings = AttendanceSettings.objects.select_related('company').all()
        
        for settings in companies_with_settings:
            if 'biometric' in settings.tracking_methods:
                setup_company_attendance_schedule(settings)
                logger.info(f"Set up attendance schedule for {settings.company.name}")
        
        return True
    except Exception as e:
        logger.error(f"Error setting up attendance schedules: {str(e)}")
        return False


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
                
                yesterday = (date.today() - timedelta(days=1)).strftime('%Y-%m-%d')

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
                        'kwargs': json.dumps({'date': yesterday,'periodic_task_name': end_of_the_day_task_attendance_night_shift}),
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
    Set up late arrival check for a specific workshift.
    """
    # Calculate late check time (30 minutes after shift start + grace period)
    late_check_minute = workshift.start_time.minute + workshift.grace_period_minutes + 30
    late_check_hour = workshift.start_time.hour
    
    # Handle minute overflow
    if late_check_minute >= 60:
        late_check_hour += late_check_minute // 60
        late_check_minute = late_check_minute % 60
    
    # Handle hour overflow
    if late_check_hour >= 24:
        late_check_hour = late_check_hour % 24
    
    for day_name in working_days:
        day_number = get_weekday_number(day_name)
        
        if day_number is not None:
            # Create late check schedule
            count = 0
            late_check_hours = late_check_hour
            while (late_check_hours < workshift.end_time.hour):
                late_schedule, created = CrontabSchedule.objects.get_or_create(
                    minute=late_check_minute,
                    hour=late_check_hours,
                    day_of_week=day_number,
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
                        'description': f'Check late arrivals for {company.name} - {workshift.name} on {day_name}'
                    }
                )
                
                logger.info(f"Created/updated late check task for {company.name} - {workshift.name} on {day_name}")
                late_check_hours += workshift.repeat_late_schedule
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
        
        # Count for logging
        total_old_tasks = old_attendance_tasks.count() + old_late_tasks.count()
        
        # Delete old tasks
        old_attendance_tasks.delete()
        old_late_tasks.delete()
        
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
        print("here deleteing")
        # Find all attendance and late check tasks for this company
        attendance_tasks = PeriodicTask.objects.filter(
            name__startswith=f"{workshift_id}_attendance_{company_id}_"
        )
        late_check_tasks = PeriodicTask.objects.filter(
            name__startswith=f"{workshift_id}_late_check_{company_id}_"
        )
        end_of_the_day_tasks = PeriodicTask.objects.filter(
            name__startswith=f"{workshift_id}_end_of_the_day_attendance_{company_id}_"
        )
        
        # Disable and delete them
        total_tasks = attendance_tasks.count() + late_check_tasks.count() + end_of_the_day_tasks.count()
        
        attendance_tasks.delete()
        late_check_tasks.delete()
        end_of_the_day_tasks.delete()
        print("deleted")
        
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


def create_daily_report_schedule():
    """
    Create a daily report generation schedule that runs at end of day.
    """
    # Run at 6 PM every day
    schedule, created = CrontabSchedule.objects.get_or_create(
        minute=0,
        hour=18,
        day_of_week='*',
        day_of_month='*',
        month_of_year='*'
    )
    
    PeriodicTask.objects.update_or_create(
        name='daily_attendance_report_all_companies',
        defaults={
            'task': 'attendance.tasks.generate_all_companies_daily_report',
            'crontab': schedule,
            'enabled': True,
            'description': 'Generate daily attendance reports for all companies'
        }
    )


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
    
    # Create crontab schedule - runs at 2 AM on the specified day of each month
    schedule, created = CrontabSchedule.objects.get_or_create(
        minute=0,
        hour=2,
        day_of_week='*',
        day_of_month=lock_day,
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