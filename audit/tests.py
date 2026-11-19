from django.test import TestCase

from audit.models import CRUDLog


class ReadAuditLogDroppedTests(TestCase):
    """READ rows are dropped at the model, whichever write path a caller uses."""

    def test_create_drops_read(self):
        CRUDLog.objects.create(action='READ', model_name='Employee', record_id='1')
        CRUDLog.objects.create(action='read', model_name='Employee', record_id='1')
        self.assertFalse(CRUDLog.objects.filter(action__iexact='READ').exists())

    def test_bulk_create_drops_read(self):
        CRUDLog.objects.bulk_create([
            CRUDLog(action='READ', model_name='Employee', record_id='1'),
            CRUDLog(action='CREATE', model_name='Employee', record_id='1'),
        ])
        self.assertEqual(list(CRUDLog.objects.values_list('action', flat=True)), ['CREATE'])

    def test_save_drops_read(self):
        CRUDLog(action='READ', model_name='Employee', record_id='1').save()
        self.assertFalse(CRUDLog.objects.exists())

    def test_other_actions_still_written(self):
        CRUDLog.objects.create(action='UPDATE', model_name='Employee', record_id='1')
        self.assertTrue(CRUDLog.objects.filter(action='UPDATE').exists())
