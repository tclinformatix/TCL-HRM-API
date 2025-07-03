from celery.schedules import crontab
from django_celery_beat.models import PeriodicTask, CrontabSchedule
import json
import logging
from datetime import timedelta
from .models import PayrollSettings

logger = logging.getLogger(__name__)

def setup_fiscal_year_schedule(company):
    """
    Schedules a Celery beat task to update fiscal year immediately after current fiscal_end date.
    """
    try:
        settings = PayrollSettings.objects.get(company=company)
    except PayrollSettings.DoesNotExist:
        logger.warning(f"No PayrollSettings found for company {company.name}")
        return

    fiscal_end = settings.fiscal_end
    next_day = fiscal_end + timedelta(days=1)
    task_name = f"fiscal_year_update_{company.id}_{next_day.isoformat()}"

    # Schedule at 12:01 AM the day after fiscal_end
    schedule, _ = CrontabSchedule.objects.get_or_create(
        minute='1',
        hour='0',
        day_of_month=next_day.day,
        month_of_year=next_day.month,
        day_of_week='*',
    )

    PeriodicTask.objects.update_or_create(
        name=task_name,
        defaults={
            'task': 'service_payroll.tasks.auto_update_fiscal_years',
            'crontab': schedule,
            'args': json.dumps([str(company.id)]),
            'enabled': True,
            'one_off': True,  # Run once only
            'description': f'Auto fiscal year update for {company.name} on {next_day.isoformat()}'
        }
    )
    print("fiscal year schedule created")
    logger.info(f"Scheduled fiscal year rollover for {company.name} at 12:01 AM on {next_day.isoformat()}")
