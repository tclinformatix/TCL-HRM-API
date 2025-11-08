from django.db.models.signals import post_save, pre_save,post_delete
from django.dispatch import receiver
from django_celery_beat.models import PeriodicTask, CrontabSchedule
from .models import CompanyLeavePolicy
import json
from datetime import datetime

@receiver(post_save, sender=CompanyLeavePolicy)
def update_earned_leave_changes(sender, instance, **kwargs):


    if not instance.include_earned_leave or not instance.is_active:
        task_name = f"earned_leave_company_{instance.company.id}"
        PeriodicTask.objects.filter(name=task_name).delete()
        return

    task_name = f"earned_leave_company_{instance.company.id}"

    schedule, _ = CrontabSchedule.objects.get_or_create(
        minute='59',
        hour='23',
        day_of_month='last',
        month_of_year='*',
        day_of_week='*'
    )
    
    # Create or update periodic task
    task, task_created = PeriodicTask.objects.update_or_create(
        name=task_name,
        defaults={
            'crontab': schedule,
            'task': 'service_leave_management.tasks.process_monthly_earned_leave_accrual',
            'args': json.dumps([str(instance.company.id)]),
            'enabled': True,
            'description': f'Monthly earned leave accrual for {instance.company.name}'
        }
    )

@receiver(post_delete, sender=CompanyLeavePolicy)
def delete_earned_leave_changes(sender, instance, **kwargs):


    task_name = f"earned_leave_company_{instance.company.id}"
    PeriodicTask.objects.filter(name=task_name).delete()
    return