"""
Deliver pending sync outbox rows now, in this process, without a Celery worker.

Real-time delivery is a Celery task enqueued on commit, and the periodic
``drain_sync_outbox`` task is its backstop — both need a worker (and beat) running. When
neither is, rows simply sit in ``pending`` with zero attempts and ERP never hears about the
change. This is the same delivery, run by hand: each row gets exactly the attempt, backoff
and dead-letter bookkeeping the task would have given it.

``--retry-failed`` puts dead-lettered rows back in the queue first. Use it deliberately: a
failed row carries the payload as it was when it failed, and replaying an old attendance or
employee snapshot can overwrite newer data ERP has since received.
"""

from django.core.management.base import BaseCommand
from django.db.models import Q
from django.utils import timezone

from sync_provider.models import SyncOutbox
from sync_provider.tasks import attempt_delivery


class Command(BaseCommand):
    help = "Deliver due pending SyncOutbox rows inline (no Celery worker needed)."

    def add_arguments(self, parser):
        parser.add_argument('--limit', type=int, default=500)
        parser.add_argument('--entity-type', action='append', dest='entity_types',
                            help='Limit to one entity type. Repeat for several.')
        parser.add_argument('--include-not-due', action='store_true',
                            help='Also deliver rows whose backoff has not elapsed yet.')
        parser.add_argument('--retry-failed', action='store_true',
                            help='Re-queue dead-lettered rows before draining (see module docstring).')
        parser.add_argument('--dry-run', action='store_true')

    def handle(self, *args, **options):
        base = SyncOutbox.objects.all()
        if options.get('entity_types'):
            base = base.filter(entity_type__in=options['entity_types'])

        if options['retry_failed']:
            failed = base.filter(status=SyncOutbox.STATUS_FAILED)
            count = failed.count()
            if options['dry_run']:
                self.stdout.write(f"[dry-run] would re-queue {count} failed row(s)")
            else:
                failed.update(status=SyncOutbox.STATUS_PENDING, attempts=0, next_retry_at=None)
                self.stdout.write(f"Re-queued {count} failed row(s)")

        due = base.filter(status=SyncOutbox.STATUS_PENDING)
        if not options['include_not_due']:
            due = due.filter(Q(next_retry_at__isnull=True) | Q(next_retry_at__lte=timezone.now()))
        rows = list(due.order_by('created_at')[:options['limit']])

        if options['dry_run']:
            for row in rows:
                self.stdout.write(f"[dry-run] {row.entity_type}:{row.entity_id} ({row.action})")
            self.stdout.write(f"[dry-run] {len(rows)} row(s) would be delivered")
            return

        delivered = retrying = dead = 0
        for row in rows:
            outcome = attempt_delivery(row)
            if outcome == SyncOutbox.STATUS_DELIVERED:
                delivered += 1
            elif outcome == SyncOutbox.STATUS_FAILED:
                dead += 1
                self.stderr.write(f"dead-lettered {row.entity_type}:{row.entity_id}: {row.last_error}")
            else:
                retrying += 1
                self.stderr.write(f"will retry {row.entity_type}:{row.entity_id}: {row.last_error}")

        self.stdout.write(self.style.SUCCESS(
            f"delivered={delivered} retry_later={retrying} dead_lettered={dead}"
        ))
