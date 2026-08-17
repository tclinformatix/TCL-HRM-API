"""
Unfreeze the night-shift end-of-day attendance schedules.

``setup_company_attendance_schedule`` used to compute ``yesterday`` at *schedule
creation* time and bake the literal date into the PeriodicTask kwargs JSON. Those
rows are only rewritten when a WorkShift is saved, so the 11:59 night-shift task
kept reprocessing one long-past date on every run instead of closing out the
previous day.

The schedule builder now emits ``process_previous_day`` and the task resolves the
date at run time. This migration rewrites the rows already in the database, so a
deploy fixes them without needing every WorkShift to be re-saved by hand.
"""

import json

from django.db import migrations

NIGHT_SHIFT_TASK_MARKER = '_end_of_the_day_attendance_night_shift_'


def unfreeze(apps, schema_editor):
    PeriodicTask = apps.get_model('django_celery_beat', 'PeriodicTask')

    for task in PeriodicTask.objects.filter(name__contains=NIGHT_SHIFT_TASK_MARKER):
        try:
            kwargs = json.loads(task.kwargs or '{}')
        except ValueError:
            continue
        if not isinstance(kwargs, dict) or 'date' not in kwargs:
            continue

        kwargs.pop('date')
        kwargs['process_previous_day'] = True
        task.kwargs = json.dumps(kwargs)
        task.save(update_fields=['kwargs'])


class Migration(migrations.Migration):

    dependencies = [
        ('attendance', '0055_repair_deregularized_attendance'),
        ('django_celery_beat', '0018_improve_crontab_helptext'),
    ]

    operations = [
        # Irreversible: the reverse would have to re-freeze a stale date.
        migrations.RunPython(unfreeze, migrations.RunPython.noop),
    ]
