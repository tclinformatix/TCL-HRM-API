"""
HRM -> ERP sync volume: no-op saves are not re-sent, bursts collapse into one event,
and delivery goes to ERP in batches.

Covered:
- an event identical to the entity's last one is dropped
- saves before delivery fold into one pending event carrying the latest state
- a commit schedules a debounced flush rather than one task per row
- a batch is one request; a row changed mid-flight stays pending
- an ERP without the batch endpoint still gets single deliveries
- a failed batch backs every row off instead of retrying in a loop
"""

from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase

from sync_provider import tasks
from sync_provider.models import SyncOutbox, payload_digest
from sync_provider.signals import queue_sync_event

ATTENDANCE = {
    'id': 5, 'employee_id': 'E1', 'company_id': 1, 'date': '2026-09-01',
    'status': 'present', 'workhours': '8.00', 'overtime_hours': '0.00',
}


class OutboxRecordingTests(TestCase):

    def _queue(self, action='updated', **changes):
        with self.captureOnCommitCallbacks(execute=False):
            queue_sync_event('attendance', 5, action, {**ATTENDANCE, **changes})

    def _mark_delivered(self):
        SyncOutbox.objects.update(status=SyncOutbox.STATUS_DELIVERED, attempts=1)

    def test_an_identical_save_is_not_resent(self):
        self._queue()
        self._mark_delivered()
        self._queue()
        self.assertEqual(SyncOutbox.objects.count(), 1)

    def test_a_burst_before_delivery_becomes_one_event_with_the_latest_state(self):
        for hours in ('1.00', '2.00', '3.00'):
            self._queue(workhours=hours)

        row = SyncOutbox.objects.get()
        self.assertEqual(row.payload['workhours'], '3.00')
        self.assertEqual(row.payload_hash, payload_digest(row.payload))

    def test_a_change_after_delivery_is_a_new_event(self):
        self._queue()
        self._mark_delivered()
        self._queue(workhours='9.00')
        self.assertEqual(SyncOutbox.objects.count(), 2)

    def test_a_delete_replaces_a_pending_update(self):
        self._queue()
        self._queue(action='deleted')
        self.assertEqual(SyncOutbox.objects.get().action, 'deleted')

    def test_a_pending_create_stays_a_create(self):
        self._queue(action='created')
        self._queue(workhours='2.00')
        self.assertEqual(SyncOutbox.objects.get().action, 'created')

    def test_an_attempted_event_is_not_rewritten(self):
        self._queue()
        SyncOutbox.objects.update(attempts=1, last_error='ERP down')
        self._queue(workhours='4.00')
        self.assertEqual(SyncOutbox.objects.count(), 2)

    def test_a_commit_schedules_a_flush(self):
        with patch('sync_provider.tasks.schedule_flush') as flush:
            with self.captureOnCommitCallbacks(execute=True):
                queue_sync_event('attendance', 5, 'updated', dict(ATTENDANCE))
        flush.assert_called_once()


def _row(n, **extra):
    payload = {**ATTENDANCE, 'id': n}
    return SyncOutbox.objects.create(
        entity_type='attendance', entity_id=str(n), action='updated',
        payload=payload, payload_hash=payload_digest(payload), **extra,
    )


class BatchFlushTests(TestCase):

    def setUp(self):
        # Targeted deletes: the test settings may point at a shared cache.
        for key in (tasks.FLUSH_LOCK_KEY, tasks.FLUSH_SCHEDULED_KEY):
            cache.delete(key)
        self.addCleanup(cache.delete, tasks.FLUSH_LOCK_KEY)
        self.addCleanup(cache.delete, tasks.FLUSH_SCHEDULED_KEY)

    @patch('sync_provider.tasks.deliver_batch', return_value=(True, 202, None))
    def test_pending_rows_go_to_erp_in_one_request(self, deliver):
        for n in range(5):
            _row(n)

        self.assertEqual(tasks.deliver_outbox_batch(), 5)

        deliver.assert_called_once()
        self.assertEqual(len(deliver.call_args[0][0]), 5)
        self.assertFalse(SyncOutbox.objects.exclude(status=SyncOutbox.STATUS_DELIVERED).exists())
        self.assertEqual(set(SyncOutbox.objects.values_list('attempts', flat=True)), {1})

    @patch('sync_provider.tasks.deliver_batch')
    def test_a_row_changed_while_in_flight_stays_pending(self, deliver):
        row = _row(1)

        def newer_save_lands_during_send(envelopes):
            SyncOutbox.objects.filter(pk=row.pk).update(payload={'id': 1, 'v': 2}, payload_hash='newer')
            return True, 202, None
        deliver.side_effect = newer_save_lands_during_send

        tasks.deliver_outbox_batch()

        row.refresh_from_db()
        self.assertEqual(row.status, SyncOutbox.STATUS_PENDING)

    @patch('sync_provider.tasks.deliver_envelope', return_value=(True, 202, None))
    @patch('sync_provider.tasks.deliver_batch', return_value=(False, 404, 'ERP responded 404'))
    def test_an_erp_without_the_batch_endpoint_gets_single_deliveries(self, _batch, single):
        for n in range(3):
            _row(n)

        self.assertEqual(tasks.deliver_outbox_batch(), 3)
        self.assertEqual(single.call_count, 3)

    @patch('sync_provider.tasks.deliver_batch', return_value=(False, 503, 'ERP down'))
    def test_a_failed_batch_backs_off_every_row(self, deliver):
        _row(1)
        _row(2)

        self.assertEqual(tasks.deliver_outbox_batch(), 0)

        deliver.assert_called_once()
        for row in SyncOutbox.objects.all():
            self.assertEqual(row.status, SyncOutbox.STATUS_PENDING)
            self.assertEqual(row.attempts, 1)
            self.assertIsNotNone(row.next_retry_at)

    @patch('sync_provider.tasks.deliver_batch')
    def test_only_one_flusher_runs_at_a_time(self, deliver):
        _row(1)
        cache.add(tasks.FLUSH_LOCK_KEY, 1, 60)

        self.assertEqual(tasks.deliver_outbox_batch(), 0)
        deliver.assert_not_called()

    @patch('sync_provider.tasks.deliver_outbox_batch')
    def test_flush_requests_are_debounced(self, flusher):
        tasks.schedule_flush()
        tasks.schedule_flush()
        flusher.apply_async.assert_called_once()
