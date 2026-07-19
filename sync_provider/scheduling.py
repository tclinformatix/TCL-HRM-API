"""
Register the outbox maintenance tasks with ``django_celery_beat``.

Real-time delivery happens on-commit via the signals, so these are backstops:
- ``drain_sync_outbox`` re-enqueues any pending events whose delivery was lost
  (e.g. the broker was down at commit time) or whose retry time is due.
- ``cleanup_sync_outbox`` purges old delivered rows.

``register_outbox_schedules`` is idempotent — safe to run on every deploy.
"""

import logging

logger = logging.getLogger(__name__)

# (name, dotted task path, 5-field cron)
SCHEDULES = [
    ('sync-outbox-drain', 'sync_provider.tasks.drain_sync_outbox', '*/5 * * * *'),
    ('sync-outbox-cleanup', 'sync_provider.tasks.cleanup_sync_outbox', '30 3 * * *'),
]


def register_outbox_schedules():
    from django_celery_beat.models import CrontabSchedule, PeriodicTask

    registered = []
    for name, task_path, cron in SCHEDULES:
        minute, hour, dom, mon, dow = cron.split()
        crontab, _ = CrontabSchedule.objects.get_or_create(
            minute=minute, hour=hour, day_of_month=dom,
            month_of_year=mon, day_of_week=dow,
        )
        PeriodicTask.objects.update_or_create(
            name=name,
            defaults={
                'task': task_path,
                'crontab': crontab,
                'enabled': True,
                'description': f"Sync outbox — {name}",
            },
        )
        registered.append(name)
        logger.info("Registered outbox schedule '%s' -> %s", name, task_path)
    return registered
