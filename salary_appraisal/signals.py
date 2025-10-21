from django.db.models.signals import post_save, post_delete
from django.dispatch import receiver
from django_celery_beat.models import PeriodicTask, CrontabSchedule
import json
from datetime import datetime
from .models import CompanySalaryAppraisalSettings
import logging

logger = logging.getLogger(__name__)


@receiver(post_save, sender=CompanySalaryAppraisalSettings)
def update_salary_increment_task(sender, instance, created, **kwargs):

    try:
        if instance.policy > 0:
            if instance.date or instance.month:
                schedule, _ = CrontabSchedule.objects.get_or_create(
                    minute='0',
                    hour='0',  # Midnight
                    day_of_month=str(instance.date),
                    month_of_year=str(instance.month),
                    day_of_week='*',
                )
                start_time = datetime(datetime.now().year, instance.month, instance.date, 0, 0)
                # Task name unique to this company
                task_name = f"salary_appraisal_policy_{instance.company.id}"
                
                # Create or update periodic task
                task, task_created = PeriodicTask.objects.update_or_create(
                    name=task_name,
                    defaults={
                        'task': 'salary_appraisal.tasks.apply_company_salary_increment_policy',
                        'crontab': schedule,
                        'args': json.dumps([instance.company.id, instance.policy]),
                        'kwargs': json.dumps({}),
                        'enabled': True,
                        'start_time': start_time,
                        'description': (
                            f"Apply salary appraisal policy {instance.policy}% "
                            f"for company {instance.company.name} on day {instance.date} month {instance.month}"
                        ),
                    }
                )
                logger.info(f"Celery task '{task_name}' created/updated for {instance.company.name}.")
                
            else:
                # If date is None, disable the task
                task = PeriodicTask.objects.filter(name=task_name).first()
                if task:
                    task.enabled = False
                    task.save()
                    logger.info(f"Celery task '{task_name}' disabled (missing date/month).")
        else:
            try:
                task_name = f"salary_appraisal_policy_{instance.company.id}"
                PeriodicTask.objects.filter(name=task_name).delete()
                logger.info(f"Celery task '{task_name}' deleted for company {instance.company.name}.")
            except Exception as e:
                logger.error(f"Error deleting Celery task for company {instance.company.name}: {e}")
    
    except Exception as e:
        logger.error(f"Error updating Celery task for company {instance.company.name}: {e}")

@receiver(post_delete, sender=CompanySalaryAppraisalSettings)
def delete_salary_increment_task(sender, instance, **kwargs):
    try:
        task_name = f"salary_appraisal_policy_{instance.company.id}"
        PeriodicTask.objects.filter(name=task_name).delete()
        logger.info(f"Celery task '{task_name}' deleted for company {instance.company.name}.")
    except Exception as e:
        logger.error(f"Error deleting Celery task for company {instance.company.name}: {e}")