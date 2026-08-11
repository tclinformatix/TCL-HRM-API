"""
Tests for the HRM -> ERP push outbox delivery task.

Covered:
- successful delivery marks the row delivered
- a rejected delivery schedules a retry (stays pending) until max_attempts, then
  dead-letters (status=failed)
- build_envelope carries the schema version
"""

from unittest.mock import patch

from celery.exceptions import Retry
from django.test import TestCase

from sync_provider.delivery import build_envelope, SCHEMA_VERSION
from sync_provider.models import SyncOutbox
from sync_provider.tasks import deliver_sync_event


def _row(**kw):
    defaults = dict(entity_type='company', entity_id='1', action='created',
                    payload={'id': 1}, max_attempts=3)
    defaults.update(kw)
    return SyncOutbox.objects.create(**defaults)


class EnvelopeTests(TestCase):
    def test_envelope_has_schema_version(self):
        env = build_envelope('company', 1, 'created', {'id': 1})
        self.assertEqual(env['schema_version'], SCHEMA_VERSION)
        self.assertEqual(env['entity_type'], 'company')
        self.assertEqual(env['action'], 'created')


class DeliveryTaskTests(TestCase):
    @patch('sync_provider.tasks.deliver_envelope', return_value=(True, 202, None))
    def test_success_marks_delivered(self, _mock):
        row = _row()
        deliver_sync_event(str(row.id))
        row.refresh_from_db()
        self.assertEqual(row.status, SyncOutbox.STATUS_DELIVERED)
        self.assertIsNotNone(row.delivered_at)
        self.assertEqual(row.attempts, 1)

    @patch('sync_provider.tasks.deliver_sync_event.retry', side_effect=Retry())
    @patch('sync_provider.tasks.deliver_envelope', return_value=(False, 503, 'ERP down'))
    def test_failure_schedules_retry(self, _mock_deliver, _mock_retry):
        row = _row()
        with self.assertRaises(Retry):
            deliver_sync_event(str(row.id))
        row.refresh_from_db()
        self.assertEqual(row.status, SyncOutbox.STATUS_PENDING)
        self.assertEqual(row.attempts, 1)
        self.assertIsNotNone(row.next_retry_at)
        self.assertEqual(row.last_error, 'ERP down')

    @patch('sync_provider.tasks.deliver_envelope', return_value=(False, 503, 'ERP down'))
    def test_dead_letters_after_max_attempts(self, _mock_deliver):
        # One attempt short of the cap; the next failure should dead-letter it.
        row = _row(attempts=2, max_attempts=3)
        deliver_sync_event(str(row.id))  # should NOT raise Retry — it dead-letters
        row.refresh_from_db()
        self.assertEqual(row.status, SyncOutbox.STATUS_FAILED)
        self.assertEqual(row.attempts, 3)

    @patch('sync_provider.tasks.deliver_envelope')
    def test_already_delivered_is_noop(self, mock_deliver):
        row = _row(status=SyncOutbox.STATUS_DELIVERED)
        deliver_sync_event(str(row.id))
        mock_deliver.assert_not_called()
