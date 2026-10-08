from django.db.models.signals import post_save, pre_save,post_delete
from django.dispatch import receiver
from django_celery_beat.models import PeriodicTask, CrontabSchedule
from .models import CompanyLeavePolicy
import json
from datetime import datetime

def _sync_earned_leave_task(company):
    """One beat task per company, present exactly when the company still has an
    active earned-leave policy. Decided from the company's whole policy set, so saving
    or deleting an unrelated policy (Casual, Sick...) never touches the schedule."""
    task_name = f"earned_leave_company_{company.id}"

    if not CompanyLeavePolicy.objects.filter(company=company, include_earned_leave=True, is_active=True).exists():
        PeriodicTask.objects.filter(name=task_name).delete()
        return

    # Daily at the end of the day. Celery's crontab has no 'last' day-of-month (beat
    # refused the old value, so the accrual never ran), and each run recomputes the
    # whole year from attendance, so running daily keeps balances current and still
    # performs the 31 December carry-forward.
    schedule, _ = CrontabSchedule.objects.get_or_create(
        minute='59',
        hour='23',
        day_of_month='*',
        month_of_year='*',
        day_of_week='*'
    )

    PeriodicTask.objects.update_or_create(
        name=task_name,
        defaults={
            'crontab': schedule,
            'task': 'service_leave_management.tasks.process_monthly_earned_leave_accrual',
            'args': json.dumps([str(company.id)]),
            'enabled': True,
            'description': f'Daily earned leave accrual for {company.name}'
        }
    )


@receiver(post_save, sender=CompanyLeavePolicy)
def update_earned_leave_changes(sender, instance, **kwargs):
    _sync_earned_leave_task(instance.company)


@receiver(post_delete, sender=CompanyLeavePolicy)
def delete_earned_leave_changes(sender, instance, **kwargs):
    _sync_earned_leave_task(instance.company)
