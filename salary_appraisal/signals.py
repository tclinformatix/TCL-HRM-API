from django.db.models.signals import post_save, post_delete
from django.dispatch import receiver
from django_celery_beat.models import PeriodicTask, CrontabSchedule
import json
from datetime import datetime
from .models import CompanySalaryAppraisalSettings


@receiver(post_save, sender=CompanySalaryAppraisalSettings)
def update_salary_increment_task(sender, instance, created, **kwargs):

    try:
        if instance.date:
            schedule, _ = CrontabSchedule.objects.get_or_create(
                minute='0',
                hour='0',  # Midnight
                day_of_month=str(instance.date.day),
                month_of_year=str(instance.date.month),
                day_of_week='*',
            )
            
            # Task name unique to this company
            task_name = f"salary_appraisal_policy_{instance.company.id}"
            
            # Create or update periodic task
            task, task_created = PeriodicTask.objects.update_or_create(
                name=task_name,
                defaults={
                    'task': 'salary_appraisal.tasks.apply_salary_increment_policy',  #add function here
                    'crontab': schedule,
                    'args': json.dumps([instance.company.id, instance.policy]),
                    'kwargs': json.dumps({}),
                    'enabled': True,
                    'start_time': datetime.combine(instance.date, datetime.min.time()) if instance.date else None,
                    'description': f'Apply {instance.policy}% salary appraisal policy for {instance.company.name} on {instance.date}'
                }
            )
            
            action = "created" if task_created else "updated"
        else:
            # If date is None, disable the task
            task_name = f"salary_appraisal_policy_{instance.company.id}"
            try:
                task = PeriodicTask.objects.get(name=task_name)
                task.enabled = False
                task.save()
                print(f"Celery task '{task_name}' disabled (no date set)")
            except PeriodicTask.DoesNotExist:
                pass
    
    except Exception as e:
        print(f"Error updating Celery task: {str(e)}")


@receiver(post_delete, sender=CompanySalaryAppraisalSettings)
def delete_salary_increment_task(sender, instance, **kwargs):
    """
    Signal to delete Celery Beat periodic task when settings are deleted
    """
    try:
        task_name = f"salary_appraisal_policy_{instance.company.id}"
        
        # Delete the periodic task
        PeriodicTask.objects.filter(name=task_name).delete()
        
        print(f"Celery task '{task_name}' deleted for company {instance.company.name}")
    
    except Exception as e:
        print(f"Error deleting Celery task: {str(e)}")