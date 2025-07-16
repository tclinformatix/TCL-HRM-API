# core_hr/celery_beat_setup.py

from celery.schedules import crontab
from django_celery_beat.models import PeriodicTask, CrontabSchedule
import json
import logging

logger = logging.getLogger(__name__)

def setup_document_reminder_schedule():
    """
    Schedules a Celery beat task to run every minute, 
    which sends reminders for document requests due in exactly 2 minutes.
    """

    task_name = "document_reminders"

    # Schedule to run every four hours
    schedule, _ = CrontabSchedule.objects.get_or_create(
        minute='*',
        hour='*/4',
        day_of_month='*',
        month_of_year='*',
        day_of_week='*',
    )

    PeriodicTask.objects.update_or_create(
        name=task_name,
        defaults={
            'task': 'core_hr.tasks.send_document_reminders',
            'crontab': schedule,
            'enabled': True,
            'one_off': False,
            'description': 'Send reminders for document requests due in exactly 2 minutes'
        }
    )
    print("Document 2-minute reminder schedule created")
    logger.info("Scheduled document 2-minute reminders to run every minute")

if __name__ == "__main__":
    import django
    import os
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'tcl_hrm_api.settings')
    django.setup()
    
    setup_document_reminder_schedule()
    print("Setup completed!")