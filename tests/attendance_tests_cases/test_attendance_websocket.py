"""
The live-update websocket.

The recompute task broadcasts to ``attendance_company_<id>``. Before the consumer
existed, no one joined that group, so the broadcast was emitted into nothing - the
feature looked wired up and did nothing. These tests connect a real client and assert
the message arrives, which is the only way that gap stays closed.
"""

import datetime as dt
from unittest import mock

from channels.testing import WebsocketCommunicator
from django.test import TransactionTestCase, override_settings

from attendance.consumers import AttendanceConsumer
from attendance.models import AttendanceSettings
from business_company.models import Company, CompanyLocation
from employee.models import EmployeeBasicInformation

CHANNEL_LAYERS = {'default': {'BACKEND': 'channels.layers.InMemoryChannelLayer'}}


class _FakeUser:
    """Stands in for the authenticated user JWTAuthMiddleware puts on the scope."""

    is_anonymous = False

    def __init__(self, username):
        self.username = username
        self.id = 1


@override_settings(CHANNEL_LAYERS=CHANNEL_LAYERS)
class AttendanceConsumerTest(TransactionTestCase):

    def setUp(self):
        self.company = Company.objects.create(name='Socket Co')
        self.location = CompanyLocation.objects.create(company=self.company, name='HQ')
        AttendanceSettings.objects.create(
            company=self.company,
            tracking_methods=['biometric'],
            working_days=['monday'],
            standard_work_hours=8,
        )
        self.employee = EmployeeBasicInformation.objects.create(
            employee_id='SOCK001',
            employee_first_name='Socket',
            employee_last_name='User',
            employee_company=self.company,
            employee_working_location=self.location,
            employee_joining_date=dt.date(2025, 1, 1),
        )

    def _connect(self, username, company_ids):
        """
        A communicator whose company scoping is stubbed for the duration of the test.

        Patched through ``mock.patch.object`` with ``addCleanup`` rather than assigning
        to the class: a bare assignment would outlive the test and silently change
        behaviour for everything else running in the same process. What is under test
        here is the group wiring, not PrivateUserData, which has its own coverage.
        """
        async def _company_ids(_self, _user):
            return company_ids

        patcher = mock.patch.object(AttendanceConsumer, 'get_company_ids', _company_ids)
        patcher.start()
        self.addCleanup(patcher.stop)

        communicator = WebsocketCommunicator(AttendanceConsumer.as_asgi(), '/ws/attendance/')
        communicator.scope['user'] = _FakeUser(username)
        return communicator

    async def test_an_anonymous_connection_is_refused(self):
        communicator = WebsocketCommunicator(AttendanceConsumer.as_asgi(), '/ws/attendance/')

        class _Anon:
            is_anonymous = True

        communicator.scope['user'] = _Anon()
        connected, _ = await communicator.connect()
        self.assertFalse(connected, 'an unauthenticated socket was accepted')

    async def test_a_broadcast_reaches_a_subscribed_client(self):
        from channels.layers import get_channel_layer

        communicator = self._connect('SOCK001', [str(self.company.pk)])
        connected, _ = await communicator.connect()
        self.assertTrue(connected)

        layer = get_channel_layer()
        await layer.group_send(
            f"attendance_company_{self.company.pk}",
            {
                'type': 'attendance.updated',
                'company_id': str(self.company.pk),
                'dates': ['2026-09-01'],
            },
        )

        message = await communicator.receive_json_from(timeout=5)
        self.assertEqual(message['type'], 'attendance.updated')
        self.assertEqual(message['company_id'], str(self.company.pk))
        self.assertEqual(message['dates'], ['2026-09-01'])

        await communicator.disconnect()

    async def test_a_broadcast_for_another_company_is_not_delivered(self):
        from channels.layers import get_channel_layer

        other = await self._other_company()

        communicator = self._connect('SOCK001', [str(self.company.pk)])
        connected, _ = await communicator.connect()
        self.assertTrue(connected)

        layer = get_channel_layer()
        await layer.group_send(
            f"attendance_company_{other}",
            {'type': 'attendance.updated', 'company_id': str(other), 'dates': []},
        )

        self.assertTrue(
            await communicator.receive_nothing(timeout=1),
            'a client received another company\'s attendance update',
        )
        await communicator.disconnect()

    async def _other_company(self):
        from channels.db import database_sync_to_async

        @database_sync_to_async
        def make():
            return Company.objects.create(name='Other Co').pk

        return await make()

    async def test_a_user_scoped_to_no_company_is_refused(self):
        communicator = self._connect('SOCK001', [])
        connected, _ = await communicator.connect()
        self.assertFalse(connected)
