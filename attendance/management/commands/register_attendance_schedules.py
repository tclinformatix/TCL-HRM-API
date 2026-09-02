"""
Register the periodic tasks that make attendance real-time.

Follows the same shape as ``sync_provider``'s ``register_sync_schedules``: schedules
live as ``django_celery_beat`` rows and are declared here rather than in a static
``beat_schedule``, because that is the scheduler this project runs.

Run after deploying:

    python manage.py register_attendance_schedules
    celery -A tcl_hrm_api beat -l info 

Note that ``.github/workflows/deploy.yml`` does not currently run
``register_sync_schedules`` either, so neither set of schedules exists in production
unless someone runs the command by hand. Worth adding both to the deploy step.
"""

from django.core.management.base import BaseCommand
from django_celery_beat.models import CrontabSchedule, IntervalSchedule, PeriodicTask

#: (task name, dotted task path, every, period)
INTERVAL_SCHEDULES = [
    (
        'attendance-biotime-poll',
        'attendance.tasks.poll_all_biotime_punches',
        60, IntervalSchedule.SECONDS,
        'Real-time BioTime poll - short trailing window, sub-second per company',
    ),
    (
        'attendance-recompute-drain',
        'attendance.tasks.drain_attendance_recompute_queue',
        60, IntervalSchedule.SECONDS,
        'Rebuild attendance days that ingestion marked dirty',
    ),
    (
        'attendance-biotime-reconcile',
        'attendance.tasks.reconcile_all_biotime_punches',
        15, IntervalSchedule.MINUTES,
        'Catch punches uploaded late - BioTime lag reaches ~13 hours',
    ),
    (
        'attendance-ingest-health',
        'attendance.tasks.check_attendance_ingest_health',
        5, IntervalSchedule.MINUTES,
        'Notify when ingestion stalls or a company starts failing',
    ),
]

#: (task name, dotted task path, hour, minute, description)
CRON_SCHEDULES = [
    (
        'attendance-biotime-sweep',
        'attendance.tasks.sweep_all_biotime_punches',
        2, 30,
        'Nightly 14-day backstop sweep of BioTime punches',
    ),
]


class Command(BaseCommand):
    help = "Register the BioTime real-time ingestion and recompute schedules."

    def add_arguments(self, parser):
        parser.add_argument('--disable', action='store_true',
                            help='Disable these schedules instead of enabling them')

    def handle(self, *args, **options):
        enabled = not options['disable']

        for name, task, every, period, description in INTERVAL_SCHEDULES:
            schedule, _ = IntervalSchedule.objects.get_or_create(every=every, period=period)
            _, created = PeriodicTask.objects.update_or_create(
                name=name,
                defaults={
                    'task': task,
                    'interval': schedule,
                    'crontab': None,
                    'enabled': enabled,
                    'description': description,
                },
            )
            self._report(name, created, enabled)

        for name, task, hour, minute, description in CRON_SCHEDULES:
            schedule, _ = CrontabSchedule.objects.get_or_create(
                minute=str(minute), hour=str(hour),
                day_of_week='*', day_of_month='*', month_of_year='*',
            )
            _, created = PeriodicTask.objects.update_or_create(
                name=name,
                defaults={
                    'task': task,
                    'crontab': schedule,
                    'interval': None,
                    'enabled': enabled,
                    'description': description,
                },
            )
            self._report(name, created, enabled)

    def _report(self, name, created, enabled):
        verb = 'Created' if created else 'Updated'
        state = 'enabled' if enabled else 'disabled'
        self.stdout.write(self.style.SUCCESS(f"{verb} {name} ({state})"))
