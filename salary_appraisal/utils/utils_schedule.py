"""
When an approved increment or an HR appraisal takes effect.

Both are applied by a Celery task: straight away when the effective date has arrived,
otherwise by a one-off clocked ``PeriodicTask`` that fires at midnight on that date.
Tasks scheduled before this module existed were named ``<base>_<effective_from>`` on a
crontab; ``cancel`` removes those as well.
"""
import json
from datetime import datetime, time

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from django_celery_beat.models import ClockedSchedule, PeriodicTask


def increment_task_name(salary_increment_request):
    return f"apply_salary_increment_{salary_increment_request.pk}"


def appraisal_task_name(salary_appraisal):
    return f"apply_salary_appraisal_{salary_appraisal.pk}"


def cancel(task_name):
    PeriodicTask.objects.filter(Q(name=task_name) | Q(name__startswith=f"{task_name}_")).delete()


def apply_on(task, task_name, object_id, effective_from, description):
    """
    Run the Celery ``task`` for ``object_id`` on ``effective_from``.

    Today or earlier runs it once the surrounding transaction commits, so the task never
    reads a row the caller has not finished writing. A later date replaces any schedule
    already held under ``task_name``.
    """
    cancel(task_name)
    if effective_from is None or effective_from <= timezone.localdate():
        transaction.on_commit(lambda: task.delay(object_id))
        return 'applied'

    run_at = timezone.make_aware(datetime.combine(effective_from, time.min))
    clocked, _ = ClockedSchedule.objects.get_or_create(clocked_time=run_at)
    PeriodicTask.objects.update_or_create(
        name=task_name,
        defaults={
            'task': task.name,
            'clocked': clocked,
            'crontab': None,
            'args': json.dumps([object_id]),
            'kwargs': json.dumps({}),
            'enabled': True,
            'one_off': True,
            'description': description,
        },
    )
    return 'scheduled'
