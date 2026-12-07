"""
Schedule the year-end leave carry forward.

Runs at 23:59 on 31 December (CELERY_TIMEZONE, Asia/Dhaka) and again at 00:30 on
1 January, which repeats the closed year's carry in case the first run was missed
or a request was decided in the last minute. The task is idempotent.
"""
from django.db import migrations

TASK = 'service_leave_management.tasks.carry_forward_leave_balances'
SCHEDULES = {
    'leave_year_end_carry_forward': dict(minute='59', hour='23', day_of_month='31', month_of_year='12'),
    'leave_carry_forward_catch_up': dict(minute='30', hour='0', day_of_month='1', month_of_year='1'),
}


def schedule(apps, schema_editor):
    CrontabSchedule = apps.get_model('django_celery_beat', 'CrontabSchedule')
    PeriodicTask = apps.get_model('django_celery_beat', 'PeriodicTask')
    for name, cron in SCHEDULES.items():
        crontab, _ = CrontabSchedule.objects.get_or_create(day_of_week='*', **cron)
        PeriodicTask.objects.update_or_create(
            name=name,
            defaults={
                'task': TASK,
                'crontab': crontab,
                'enabled': True,
                'one_off': False,
                'description': 'Carry unused leave (available less pending, up to the policy maximum) into next year',
            },
        )


def unschedule(apps, schema_editor):
    apps.get_model('django_celery_beat', 'PeriodicTask').objects.filter(name__in=list(SCHEDULES)).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('service_leave_management', '0036_encashment_balance_year'),
        ('django_celery_beat', '0018_improve_crontab_helptext'),
    ]

    operations = [
        migrations.RunPython(schedule, unschedule),
    ]
