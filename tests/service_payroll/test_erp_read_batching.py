"""
HRM reads from ERP that used to run once per request or once per row.

Covered:
- a list of loans/advances fetches every row's signatory strip in one bulk call,
  and falls back to per-row reads when the bulk call fails
- a single record keeps its own read
- the ERP company uuid behind HRM's common payload is looked up once
"""

from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from rest_framework import serializers

from service_payroll.serializers import SignatoryBridgeMixin
from signatory_bridge.client import get_erp_company_uuid


class _Row:
    def __init__(self, pk):
        self.pk = pk


class _SignatoryStrip(SignatoryBridgeMixin, serializers.Serializer):
    signatory_task_type = 'employee_loan'
    signatory_details = serializers.SerializerMethodField()
    signatory_history = serializers.SerializerMethodField()


class SignatoryListPrefetchTests(SimpleTestCase):

    @patch('signatory_bridge.client.fetch_details_and_history')
    @patch('signatory_bridge.client.fetch_signatory_bulk', return_value={
        '1': {'details': {'layers': 1}, 'history': {'rounds': 1}},
        '2': {'details': None, 'history': {'rounds': 2}},
    })
    def test_a_list_makes_one_bulk_call(self, bulk, single):
        data = _SignatoryStrip([_Row(1), _Row(2)], many=True).data

        bulk.assert_called_once()
        single.assert_not_called()
        self.assertEqual(data[0]['signatory_details'], {'layers': 1})
        self.assertIsNone(data[1]['signatory_details'])
        self.assertEqual(data[1]['signatory_history'], {'rounds': 2})

    @patch('signatory_bridge.client.fetch_details_and_history', return_value=(None, None))
    @patch('signatory_bridge.client.fetch_signatory_bulk', return_value=None)
    def test_a_failed_bulk_call_falls_back_to_per_row_reads(self, bulk, single):
        _SignatoryStrip([_Row(1), _Row(2)], many=True).data

        bulk.assert_called_once()
        self.assertEqual(single.call_count, 2)

    @patch('signatory_bridge.client.fetch_details_and_history', return_value=({'layers': 1}, None))
    @patch('signatory_bridge.client.fetch_signatory_bulk')
    def test_a_single_record_keeps_its_own_read(self, bulk, single):
        data = _SignatoryStrip(_Row(1)).data

        bulk.assert_not_called()
        single.assert_called_once()
        self.assertEqual(data['signatory_details'], {'layers': 1})


@override_settings(ERP_WEBHOOK_URL='http://erp.test/api/sync_consumer/webhook/')
class ErpCompanyUuidCacheTests(TestCase):
    REFERENCE_ID = 987654

    def setUp(self):
        self.key = f"erp_company_uuid:{self.REFERENCE_ID}"
        cache.delete(self.key)
        self.addCleanup(cache.delete, self.key)

    def _erp_answers(self, get, payload):
        response = MagicMock(ok=True)
        response.json.return_value = payload
        get.return_value = response

    @patch('signatory_bridge.client.requests.get')
    def test_a_synced_company_is_looked_up_once(self, get):
        self._erp_answers(get, {'success': True, 'data': {'uuid': 'c0ffee'}})

        self.assertEqual(get_erp_company_uuid(self.REFERENCE_ID), 'c0ffee')
        self.assertEqual(get_erp_company_uuid(self.REFERENCE_ID), 'c0ffee')
        self.assertEqual(get.call_count, 1)

    @patch('signatory_bridge.client.requests.get')
    def test_an_unsynced_company_is_not_asked_again_immediately(self, get):
        self._erp_answers(get, {'success': False})

        self.assertIsNone(get_erp_company_uuid(self.REFERENCE_ID))
        self.assertIsNone(get_erp_company_uuid(self.REFERENCE_ID))
        self.assertEqual(get.call_count, 1)
