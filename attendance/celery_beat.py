from celery.schedules import crontab
from django_celery_beat.models import PeriodicTask, CrontabSchedule
from django.utils import timezone
from datetime import datetime, time
import json
import logging

from .models import AttendanceSettings, WorkShift
from business_company.models import Company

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


def setup_company_attendance_schedule(attendance_settings):
    """
    Set up Celery Beat schedule for a specific company.
    """
    company = attendance_settings.company
    
    # Get the earliest work shift for the company
    earliest_shift = WorkShift.objects.filter(
        company=company
    ).order_by('start_time').first()
    
    if not earliest_shift:
        logger.warning(f"No work shifts found for company {company.name}")
        return
    
    # Calculate run time (start time + grace period)
    start_hour = earliest_shift.start_time.hour
    start_minute = earliest_shift.start_time.minute + attendance_settings.grace_period_minutes
    
    # Handle minute overflow
    if start_minute >= 60:
        start_hour += start_minute // 60
        start_minute = start_minute % 60
    
    # Create crontab schedule for each working day
    for day_name in attendance_settings.working_days:
        day_number = get_weekday_number(day_name)
        
        if day_number is not None:
            # Create or update crontab schedule
            schedule, created = CrontabSchedule.objects.get_or_create(
                minute=start_minute,
                hour=start_hour,
                day_of_week=day_number,
                day_of_month='*',
                month_of_year='*'
            )
            
            # Create or update periodic task
            task_name = f"attendance_{company.id}_{day_name}"
            
            PeriodicTask.objects.update_or_create(
                name=task_name,
                defaults={
                    'task': 'attendance.tasks.process_company_attendance',
                    'crontab': schedule,
                    'args': json.dumps([str(company.id)]),
                    'kwargs': json.dumps({}),
                    'enabled': True,
                    'description': f'Process attendance for {company.name} on {day_name}'
                }
            )
    
    # Also set up late arrival check (30 minutes after grace period)
    late_check_minute = start_minute + 30
    late_check_hour = start_hour
    
    if late_check_minute >= 60:
        late_check_hour += late_check_minute // 60
        late_check_minute = late_check_minute % 60
    
    for day_name in attendance_settings.working_days:
        day_number = get_weekday_number(day_name)
        
        if day_number is not None:
            # Create late check schedule
            late_schedule, created = CrontabSchedule.objects.get_or_create(
                minute=late_check_minute,
                hour=late_check_hour,
                day_of_week=day_number,
                day_of_month='*',
                month_of_year='*'
            )
            
            # Create late check task
            late_task_name = f"late_check_{company.id}_{day_name}"
            
            PeriodicTask.objects.update_or_create(
                name=late_task_name,
                defaults={
                    'task': 'attendance.tasks.check_late_arrivals',
                    'crontab': late_schedule,
                    'args': json.dumps([str(company.id)]),
                    'kwargs': json.dumps({}),
                    'enabled': True,
                    'description': f'Check late arrivals for {company.name} on {day_name}'
                }
            )


def update_company_attendance_schedule(company_id):
    """
    Update attendance schedule for a specific company when settings change.
    """
    try:
        # Disable old tasks
        old_tasks = PeriodicTask.objects.filter(
            name__startswith=f"attendance_{company_id}_"
        )
        old_tasks.update(enabled=False)
        
        # Delete old tasks
        old_tasks.delete()
        
        # Set up new schedule
        attendance_settings = AttendanceSettings.objects.get(company_id=company_id)
        setup_company_attendance_schedule(attendance_settings)
        
        return True
    except Exception as e:
        logger.error(f"Error updating company attendance schedule: {str(e)}")
        return False


def disable_company_attendance_schedule(company_id):
    """
    Disable attendance schedule for a company.
    """
    try:
        # Find all tasks for this company
        tasks = PeriodicTask.objects.filter(
            name__contains=f"_{company_id}_"
        )
        
        # Disable them
        tasks.update(enabled=False)
        
        logger.info(f"Disabled {tasks.count()} attendance tasks for company {company_id}")
        return True
    except Exception as e:
        logger.error(f"Error disabling company attendance schedule: {str(e)}")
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