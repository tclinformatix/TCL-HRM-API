"""
Celery tasks for the HRM -> ERP real-time push outbox.

- ``deliver_sync_event`` delivers a single outbox row (enqueued on_commit by the
  signals, and by the drain sweeper).
- ``drain_sync_outbox`` is a periodic backstop that re-enqueues any pending rows
  whose delivery was lost (e.g. the broker was down at commit time) or whose
  retry time has come.
- ``cleanup_sync_outbox`` purges old delivered rows so the table stays small.

``attempt_delivery`` is the one place a delivery attempt is made and recorded. The Celery
task and the inline ``manage.py drain_sync_outbox`` command both use it, so a row gets the
same attempt, backoff and dead-letter bookkeeping whichever of them delivered it.
"""

import logging
from datetime import timedelta

from celery import shared_task
from django.db.models import Q
from django.utils import timezone

from .delivery import build_envelope, deliver_envelope
from .models import SyncOutbox

logger = logging.getLogger(__name__)

# Exponential backoff (seconds) indexed by attempt number, capped at the last value.
_BACKOFF = [30, 120, 300, 900, 3600]


def _backoff_for(attempts):
    return _BACKOFF[min(attempts, len(_BACKOFF) - 1)]


def attempt_delivery(row):
    """
    Make one delivery attempt for ``row`` and record the outcome on it.

    Returns the row's resulting status: ``STATUS_DELIVERED``, ``STATUS_FAILED`` once
    ``max_attempts`` is reached, or ``STATUS_PENDING`` with ``next_retry_at`` set.
    """
    envelope = build_envelope(row.entity_type, row.entity_id, row.action, row.payload)
    ok, status_code, error = deliver_envelope(envelope)

    row.attempts += 1
    if ok:
        row.status = SyncOutbox.STATUS_DELIVERED
        row.delivered_at = timezone.now()
        row.next_retry_at = None
        row.last_error = None
        row.save(update_fields=['status', 'delivered_at', 'next_retry_at',
                                'last_error', 'attempts', 'updated_at'])
        return SyncOutbox.STATUS_DELIVERED

    row.last_error = error
    if row.attempts >= row.max_attempts:
        row.status = SyncOutbox.STATUS_FAILED
        row.next_retry_at = None
        row.save(update_fields=['status', 'next_retry_at', 'last_error',
                                'attempts', 'updated_at'])
        logger.error(
            "Sync event %s dead-lettered after %s attempts: %s",
            row.id, row.attempts, error,
        )
        return SyncOutbox.STATUS_FAILED

    row.status = SyncOutbox.STATUS_PENDING
    row.next_retry_at = timezone.now() + timedelta(seconds=_backoff_for(row.attempts))
    row.save(update_fields=['status', 'next_retry_at', 'last_error',
                            'attempts', 'updated_at'])
    return SyncOutbox.STATUS_PENDING


@shared_task(bind=True, max_retries=None)
def deliver_sync_event(self, outbox_id):
    """
    Deliver one outbox row to the ERP webhook.

    On success -> mark delivered. On failure -> increment attempts and either
    schedule a backoff retry or move the row to the ``failed`` dead-letter state
    once ``max_attempts`` is reached.
    """
    try:
        row = SyncOutbox.objects.get(id=outbox_id)
    except SyncOutbox.DoesNotExist:
        logger.warning("deliver_sync_event: outbox row %s missing", outbox_id)
        return

    if row.status == SyncOutbox.STATUS_DELIVERED:
        return

    if attempt_delivery(row) == SyncOutbox.STATUS_PENDING:
        raise self.retry(countdown=_backoff_for(row.attempts))


@shared_task
def drain_sync_outbox(batch_size=200):
    """
    Backstop sweeper: re-enqueue pending rows that are due for delivery.

    Covers the window where an ``on_commit`` enqueue was lost (broker outage) or
    a backoff retry is due. Idempotent — ``deliver_sync_event`` no-ops delivered
    rows.
    """
    now = timezone.now()
    due = SyncOutbox.objects.filter(
        status=SyncOutbox.STATUS_PENDING,
    ).filter(
        Q(next_retry_at__isnull=True) | Q(next_retry_at__lte=now)
    ).order_by('created_at').values_list('id', flat=True)[:batch_size]

    count = 0
    for outbox_id in list(due):
        deliver_sync_event.delay(str(outbox_id))
        count += 1

    if count:
        logger.info("drain_sync_outbox: re-enqueued %s pending events", count)
    return count


@shared_task
def cleanup_sync_outbox(days=7):
    """Delete delivered outbox rows older than ``days`` to keep the table small."""
    cutoff = timezone.now() - timedelta(days=days)
    deleted, _ = SyncOutbox.objects.filter(
        status=SyncOutbox.STATUS_DELIVERED, delivered_at__lt=cutoff
    ).delete()
    if deleted:
        logger.info("cleanup_sync_outbox: deleted %s delivered rows", deleted)
    return deleted
