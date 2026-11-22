"""
Permission changes are pushed down the notifications WebSocket.

Every open tab used to poll ``permission-check/version/``; from a whole office
behind one address that was steady traffic the host's abuse filter flagged. Now
``bump_version`` broadcasts to the ``perm_version`` group every notifications
socket joins, and a socket is told the current version when it connects.
"""

from unittest import mock

from channels.testing import WebsocketCommunicator
from django.core.cache import cache
from django.test import TransactionTestCase, override_settings

from manage_permissions import cache as perm_cache
from notification.consumers import NotificationConsumer

CHANNEL_LAYERS = {'default': {'BACKEND': 'channels.layers.InMemoryChannelLayer'}}
LOCMEM = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache', 'LOCATION': 'perm-push'}}


class _FakeUser:
    is_anonymous = False
    id = 1


@override_settings(CHANNEL_LAYERS=CHANNEL_LAYERS, CACHES=LOCMEM)
class PermissionVersionPushTest(TransactionTestCase):

    def setUp(self):
        cache.clear()
        # The notification list is not under test here.
        patcher = mock.patch.object(
            NotificationConsumer, 'get_notifications', lambda *a, **k: _empty(),
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def _communicator(self):
        communicator = WebsocketCommunicator(NotificationConsumer.as_asgi(), '/ws/notifications/')
        communicator.scope['user'] = _FakeUser()
        return communicator

    async def test_connect_sends_the_current_version(self):
        communicator = self._communicator()
        connected, _ = await communicator.connect()
        self.assertTrue(connected)

        self.assertEqual((await communicator.receive_json_from(timeout=5))['type'], 'initial')
        message = await communicator.receive_json_from(timeout=5)
        self.assertEqual(message, {'type': 'permission_version', 'version': 1})
        await communicator.disconnect()

    async def test_a_bump_reaches_open_sockets(self):
        from asgiref.sync import sync_to_async

        communicator = self._communicator()
        await communicator.connect()
        await communicator.receive_json_from(timeout=5)  # initial
        await communicator.receive_json_from(timeout=5)  # current version

        new_version = await sync_to_async(perm_cache.bump_version)()

        message = await communicator.receive_json_from(timeout=5)
        self.assertEqual(message, {'type': 'permission_version', 'version': new_version})
        await communicator.disconnect()

    def test_a_broadcast_failure_does_not_fail_the_bump(self):
        with mock.patch('channels.layers.get_channel_layer', side_effect=RuntimeError('redis down')):
            self.assertEqual(perm_cache.bump_version(), 2)
        self.assertEqual(perm_cache.get_version(), 2)

    def test_ping_is_answered(self):
        from asgiref.sync import async_to_sync

        async def run():
            communicator = self._communicator()
            await communicator.connect()
            await communicator.receive_json_from(timeout=5)
            await communicator.receive_json_from(timeout=5)
            await communicator.send_json_to({'action': 'ping'})
            message = await communicator.receive_json_from(timeout=5)
            await communicator.disconnect()
            return message

        self.assertEqual(async_to_sync(run)(), {'type': 'pong'})


async def _empty():
    return {'results': [], 'count': 0}
