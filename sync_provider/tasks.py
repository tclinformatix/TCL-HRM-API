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
from django.core.cache import cache
from django.db.models import F, Q
from django.utils import timezone

from .delivery import build_envelope, deliver_batch, deliver_envelope
from .models import SyncOutbox

logger = logging.getLogger(__name__)

# Exponential backoff (seconds) indexed by attempt number, capped at the last value.
_BACKOFF = [30, 120, 300, 900, 3600]

# Batched delivery. Commits only ask for a flush; at most one is scheduled per
# debounce window and one runs at a time, so a burst of thousands of saves becomes
# a handful of requests to ERP a couple of seconds later.
BATCH_SIZE = 200
MAX_BATCHES_PER_FLUSH = 25
FLUSH_DEBOUNCE_SECONDS = 2
FLUSH_SCHEDULED_KEY = 'sync_outbox:flush_scheduled'
FLUSH_LOCK_KEY = 'sync_outbox:flushing'
FLUSH_LOCK_TTL = 300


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
    if ok:
        return _record_success(row)
    return _record_failure(row, error)


def _record_success(row):
    now = timezone.now()
    # Conditional on the payload that was sent: a newer save may have been folded into
    # this row while it was on the wire, and that version still has to be delivered.
    updated = SyncOutbox.objects.filter(pk=row.pk, payload_hash=row.payload_hash).update(
        status=SyncOutbox.STATUS_DELIVERED, delivered_at=now, next_retry_at=None,
        last_error=None, attempts=F('attempts') + 1, updated_at=now,
    )
    if not updated:
        return SyncOutbox.STATUS_PENDING
    row.status = SyncOutbox.STATUS_DELIVERED
    row.attempts += 1
    return SyncOutbox.STATUS_DELIVERED


def _record_failure(row, error):
    row.attempts += 1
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


def _due_rows():
    now = timezone.now()
    return SyncOutbox.objects.filter(
        status=SyncOutbox.STATUS_PENDING,
    ).filter(
        Q(next_retry_at__isnull=True) | Q(next_retry_at__lte=now)
    ).order_by('created_at')


def schedule_flush():
    """Ask for a batch flush shortly. Called on commit by the sync signals."""
    try:
        if cache.add(FLUSH_SCHEDULED_KEY, 1, FLUSH_DEBOUNCE_SECONDS):
            deliver_outbox_batch.apply_async(countdown=FLUSH_DEBOUNCE_SECONDS)
    except Exception:
        # Broker or cache unreachable — the drain sweeper picks the rows up later.
        logger.warning("Could not schedule an outbox flush; left for drain", exc_info=True)


@shared_task
def deliver_outbox_batch():
    """
    Deliver due outbox rows to ERP in batches, oldest first.

    One flusher at a time (cache lock); it keeps reading until the outbox has no due
    rows, then re-schedules itself if more arrived meanwhile. A failed batch applies
    the usual backoff to its rows, so an ERP outage never turns into a tight loop.
    """
    if not cache.add(FLUSH_LOCK_KEY, 1, FLUSH_LOCK_TTL):
        return 0

    delivered = 0
    try:
        for _ in range(MAX_BATCHES_PER_FLUSH):
            rows = list(_due_rows()[:BATCH_SIZE])
            if not rows:
                break
            sent, failed = _deliver_rows(rows)
            delivered += sent
            if failed or len(rows) < BATCH_SIZE:
                break
    finally:
        cache.delete(FLUSH_LOCK_KEY)

    if _due_rows().exists():
        schedule_flush()
    return delivered


def _deliver_rows(rows):
    """Send ``rows`` as one batch. Returns ``(delivered_count, batch_failed)``."""
    envelopes = [build_envelope(r.entity_type, r.entity_id, r.action, r.payload) for r in rows]
    ok, status_code, error = deliver_batch(envelopes)

    if status_code in (404, 405):
        # ERP without the batch receiver (e.g. mid-rollout): the single webhook still works.
        sent = sum(1 for row in rows if attempt_delivery(row) == SyncOutbox.STATUS_DELIVERED)
        return sent, False

    if ok:
        now = timezone.now()
        sent_versions = Q()
        for row in rows:
            sent_versions |= Q(pk=row.pk, payload_hash=row.payload_hash)
        sent = SyncOutbox.objects.filter(sent_versions).update(
            status=SyncOutbox.STATUS_DELIVERED, delivered_at=now, next_retry_at=None,
            last_error=None, attempts=F('attempts') + 1, updated_at=now,
        )
        return sent, False

    for row in rows:
        _record_failure(row, error)
    return 0, True


@shared_task
def drain_sync_outbox(batch_size=BATCH_SIZE):
    """
    Backstop sweeper: hand any pending rows that are due to the batch flusher.

    Covers the window where an ``on_commit`` flush request was lost (broker outage)
    or a backoff retry is due. ``batch_size`` is kept for existing beat schedules.
    """
    due = _due_rows().count()
    if due:
        logger.info("drain_sync_outbox: %s pending events due; flushing", due)
        deliver_outbox_batch.delay()
    return due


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
