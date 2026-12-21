"""Run purge_inactive_fcm_devices daily (Firebase's recommended stale-token prune)."""
from django.db import migrations

TASK_NAME = 'purge_inactive_fcm_devices'


def schedule(apps, schema_editor):
    CrontabSchedule = apps.get_model('django_celery_beat', 'CrontabSchedule')
    PeriodicTask = apps.get_model('django_celery_beat', 'PeriodicTask')
    crontab, _ = CrontabSchedule.objects.get_or_create(
        minute='30', hour='3', day_of_month='*', month_of_year='*', day_of_week='*',
    )
    PeriodicTask.objects.update_or_create(
        name=TASK_NAME,
        defaults={
            'task': 'notification.tasks.purge_inactive_fcm_devices',
            'crontab': crontab,
            'enabled': True,
            'one_off': False,
            'description': 'Delete FCM device tokens not seen for 30 days',
        },
    )


def unschedule(apps, schema_editor):
    apps.get_model('django_celery_beat', 'PeriodicTask').objects.filter(name=TASK_NAME).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('notification', '0002_fcmdevice_app_version_fcmdevice_device_id_and_more'),
        ('django_celery_beat', '0018_improve_crontab_helptext'),
    ]

    operations = [
        migrations.RunPython(schedule, unschedule),
    ]
