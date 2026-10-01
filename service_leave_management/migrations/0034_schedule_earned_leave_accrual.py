"""
Put every active earned leave policy on the daily accrual schedule.

The schedule used to be saved as day_of_month='last', which Celery's crontab
cannot parse, so beat never ran the accrual. The post_save signal now writes a
valid daily schedule, but it only fires when a policy is saved; this migration
does the same for the policies that already exist, and drops the unusable
'last' schedules.
"""
import json

from django.conf import settings
from django.db import migrations

TASK = 'service_leave_management.tasks.process_monthly_earned_leave_accrual'


def schedule_earned_leave_accrual(apps, schema_editor):
    CompanyLeavePolicy = apps.get_model('service_leave_management', 'CompanyLeavePolicy')
    CrontabSchedule = apps.get_model('django_celery_beat', 'CrontabSchedule')
    PeriodicTask = apps.get_model('django_celery_beat', 'PeriodicTask')

    # Same fields the signal uses, so a later policy save reuses this row.
    schedule, _ = CrontabSchedule.objects.get_or_create(
        minute='59', hour='23', day_of_month='*', month_of_year='*', day_of_week='*',
        timezone=getattr(settings, 'CELERY_TIMEZONE', 'UTC'),
    )

    policies = CompanyLeavePolicy.objects.filter(include_earned_leave=True, is_active=True).select_related('company')
    for policy in policies:
        PeriodicTask.objects.update_or_create(
            name=f'earned_leave_company_{policy.company_id}',
            defaults={
                'crontab': schedule,
                'interval': None,
                'task': TASK,
                'args': json.dumps([str(policy.company_id)]),
                'enabled': True,
                'description': f'Daily earned leave accrual for {policy.company.name}',
            },
        )

    CrontabSchedule.objects.filter(day_of_month='last', periodictask__isnull=True).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('service_leave_management', '0033_recompute_earned_leave_balance'),
        ('django_celery_beat', '0018_improve_crontab_helptext'),
    ]

    operations = [
        migrations.RunPython(schedule_earned_leave_accrual, migrations.RunPython.noop),
    ]
