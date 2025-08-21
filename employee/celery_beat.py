from django_celery_beat.models import PeriodicTask, CrontabSchedule
import logging,json
from django.utils import timezone
from datetime import datetime, time
logger = logging.getLogger(__name__)


def setup_employee_termination_schedule(termination_instance, termination_type='resignation'):

    try:
        # Determine which notice period to use
        notice_days = termination_instance.actual_notice_period_days or termination_instance.standard_notice_period_days
        
        if not termination_instance.last_working_day:
            logger.warning(f"No last working day set for {termination_type} {termination_instance.id}")
            return False
            
        # Create crontab schedule for the last working day
        schedule, created = CrontabSchedule.objects.get_or_create(
            minute=59,
            hour=13,  # Run at 11:59 PM on the last working day
            day_of_week='*',
            day_of_month=termination_instance.last_working_day.day,
            month_of_year=termination_instance.last_working_day.month
        )
        
        # Create periodic task
        task_name = f"{termination_type}_status_update_{termination_instance.id}_{termination_instance.employee.employee_id}"
        
        PeriodicTask.objects.update_or_create(
            name=task_name,
            defaults={
                'task': 'employee.tasks.update_employee_termination_status',
                'crontab': schedule,
                'args': json.dumps([str(termination_instance.employee.employee_id), termination_type, str(termination_instance.id)]),
                'kwargs': json.dumps({}),
                'enabled': True,
                'one_off': True,  # Run only once
                'start_time': timezone.make_aware(datetime.combine(termination_instance.last_working_day, time(1, 0))),
                'description': f'Update employee status to inactive for {termination_type} - {termination_instance.employee.employee_id}'
            }
        )
        
        logger.info(f"Created termination status update task for {termination_type} {termination_instance.id}")
        return True
        
    except Exception as e:
        logger.error(f"Error setting up termination schedule: {str(e)}")
        return False


def disable_employee_termination_schedule(termination_instance, termination_type='resignation'):
    """
    Disable termination schedule for an employee.
    """
    try:
        task_name = f"{termination_type}_status_update_{termination_instance.id}_{termination_instance.employee.employee_id}"
        
        task = PeriodicTask.objects.filter(name=task_name)
        if task.exists():
            task.delete()
            logger.info(f"Disabled termination schedule for {termination_type} {termination_instance.id}")
        
        return True
        
    except Exception as e:
        logger.error(f"Error disabling termination schedule: {str(e)}")
        return False