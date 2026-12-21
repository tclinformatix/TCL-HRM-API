"""
FCM devices: registered with the login, tied to its session, switched off when
that session ends, and pushed to through send_each_for_multicast.
"""
from datetime import timedelta
from unittest import mock

from django.utils import timezone

from firebase_admin import exceptions as firebase_exceptions, messaging
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken

from authentication.session_security import (
    SID_CLAIM, bump_auth_version, default_password_for, set_default_password,
)
from notification.models import FCMDevice, UserNotification
from notification.utils import service as service_module
from notification.utils.service import notification_service
from tests.security.base import SecurityTestCase


def device_fields(fid, device_id='install-1', device_type='android'):
    return {'fid': fid, 'device_type': device_type, 'device_id': device_id,
            'device_name': 'Pixel', 'app_version': '1.0.0'}


class FCMDeviceSessionTests(SecurityTestCase):

    def login_device(self, fid=None, user=None, password=None, **fields):
        """Log in from a fresh client (one per phone); returns (client, response)."""
        client = APIClient()
        body = {'identifier': (user or self.user).username, 'password': password or self.password}
        if fid:
            body.update(device_fields(fid, **fields))
        response = client.post('/api/auth/login/', body, format='json', REMOTE_ADDR='10.0.0.1')
        self.assertEqual(response.status_code, 200, response.data)
        client.credentials(HTTP_AUTHORIZATION=f"Bearer {response.data['access']}")
        return client, response

    @staticmethod
    def sid_of(response):
        return AccessToken(response.data['access'])[SID_CLAIM]

    def test_login_with_fid_registers_device_under_its_session(self):
        _, response = self.login_device('fid-a')
        device = FCMDevice.objects.get(fid='fid-a')
        self.assertEqual(device.user, self.user)
        self.assertEqual(device.sid, self.sid_of(response))
        self.assertTrue(device.is_active)
        self.assertEqual(device.device_type, 'android')
        self.assertEqual(device.device_id, 'install-1')

    def test_login_without_fid_still_works(self):
        self.login_device()
        self.assertFalse(FCMDevice.objects.exists())

    def test_invalid_device_type_does_not_break_login(self):
        self.login_device('fid-a', device_type='toaster')
        self.assertFalse(FCMDevice.objects.exists())

    def test_two_phones_get_two_active_devices(self):
        self.login_device('fid-a', device_id='phone-a')
        self.login_device('fid-b', device_id='phone-b')
        self.assertEqual(FCMDevice.objects.filter(user=self.user, is_active=True).count(), 2)

    def test_logout_switches_off_only_that_phone(self):
        phone_a, _ = self.login_device('fid-a', device_id='phone-a')
        self.login_device('fid-b', device_id='phone-b')

        response = phone_a.post('/api/auth/logout/', {}, format='json')
        self.assertEqual(response.status_code, 200)

        self.assertFalse(FCMDevice.objects.get(fid='fid-a').is_active)
        self.assertTrue(FCMDevice.objects.get(fid='fid-b').is_active)

    def test_new_fid_from_same_install_replaces_old_one(self):
        self.login_device('fid-old', device_id='phone-a')
        self.login_device('fid-new', device_id='phone-a')
        self.assertFalse(FCMDevice.objects.get(fid='fid-old').is_active)
        self.assertTrue(FCMDevice.objects.get(fid='fid-new').is_active)

    def test_fid_moves_to_whoever_logs_in_on_a_shared_phone(self):
        _, other = self.make_employee_user('SEC002', 'sec002@example.com')
        self.login_device('fid-shared')
        self.login_device('fid-shared', user=other)
        device = FCMDevice.objects.get(fid='fid-shared')
        self.assertEqual(device.user, other)
        self.assertTrue(device.is_active)

    def test_plain_refresh_keeps_the_device_alive(self):
        _, response = self.login_device('fid-a')
        FCMDevice.objects.filter(fid='fid-a').update(updated_at=timezone.now() - timedelta(hours=20))
        refreshed = APIClient().post('/api/auth/token/refresh/', {'refresh': response.data['refresh']},
                                     format='json', REMOTE_ADDR='10.0.0.2')
        self.assertEqual(refreshed.status_code, 200, refreshed.data)
        device = FCMDevice.objects.get(fid='fid-a')
        self.assertGreater(device.updated_at, timezone.now() - timedelta(minutes=1))

    def test_web_device_registers_through_refresh(self):
        _, response = self.login_device()
        refreshed = APIClient().post('/api/auth/token/refresh/', {
            'refresh': response.data['refresh'], **device_fields('fid-web', device_type='web'),
        }, format='json', REMOTE_ADDR='10.0.0.2')
        self.assertEqual(refreshed.status_code, 200, refreshed.data)
        device = FCMDevice.objects.get(fid='fid-web')
        self.assertEqual(device.device_type, 'web')
        self.assertEqual(device.sid, self.sid_of(response))

    def test_refresh_with_new_fid_registers_it(self):
        client, response = self.login_device('fid-a')
        refreshed = APIClient().post('/api/auth/token/refresh/', {
            'refresh': response.data['refresh'], **device_fields('fid-rotated'),
        }, format='json', REMOTE_ADDR='10.0.0.2')
        self.assertEqual(refreshed.status_code, 200, refreshed.data)
        self.assertFalse(FCMDevice.objects.get(fid='fid-a').is_active)
        rotated = FCMDevice.objects.get(fid='fid-rotated')
        self.assertTrue(rotated.is_active)
        self.assertEqual(rotated.sid, self.sid_of(response))

    def test_legacy_fcm_token_is_ignored(self):
        client = APIClient()
        response = client.post('/api/auth/login/', {
            'identifier': self.user.username, 'password': self.password,
            'fcm_token': 'legacy-token', 'device_type': 'android',
        }, format='json', REMOTE_ADDR='10.0.0.1')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertFalse(FCMDevice.objects.exists())

    def test_fid_defaults_as_the_device_id(self):
        client = APIClient()
        response = client.post('/api/auth/login/', {
            'identifier': self.user.username, 'password': self.password,
            'fid': 'fid-a', 'device_type': 'web',
        }, format='json', REMOTE_ADDR='10.0.0.1')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(FCMDevice.objects.get(fid='fid-a').device_id, 'fid-a')

    def test_session_registering_a_new_fid_drops_its_old_one(self):
        # A browser whose FID was reset re-registers under the same session.
        _, response = self.login_device()
        first = APIClient().post('/api/auth/token/refresh/', {
            'refresh': response.data['refresh'], 'fid': 'fid-old', 'device_type': 'web',
        }, format='json', REMOTE_ADDR='10.0.0.2')
        self.assertEqual(first.status_code, 200, first.data)
        second = APIClient().post('/api/auth/token/refresh/', {
            'refresh': first.data['refresh'], 'fid': 'fid-new', 'device_type': 'web',
        }, format='json', REMOTE_ADDR='10.0.0.2')
        self.assertEqual(second.status_code, 200, second.data)
        self.assertFalse(FCMDevice.objects.get(fid='fid-old').is_active)
        self.assertTrue(FCMDevice.objects.get(fid='fid-new').is_active)

    def test_password_change_carries_the_device_to_the_new_session(self):
        phone_a, _ = self.login_device('fid-a', device_id='phone-a')
        self.login_device('fid-b', device_id='phone-b')

        response = phone_a.post('/api/auth/change-password/', {
            'current_password': self.password, 'new_password': 'Fr3sh!Passw0rd',
            'confirm_new_password': 'Fr3sh!Passw0rd',
        }, format='json')
        self.assertEqual(response.status_code, 200, response.data)

        device_a = FCMDevice.objects.get(fid='fid-a')
        self.assertTrue(device_a.is_active)
        self.assertEqual(device_a.sid, self.sid_of(response))
        # Every other login ended with the old password.
        self.assertFalse(FCMDevice.objects.get(fid='fid-b').is_active)

    def test_default_password_login_holds_device_until_password_changed(self):
        set_default_password(self.user, self.employee)
        self.user.save()
        default = default_password_for(self.employee)

        client, response = self.login_device('fid-a', password=default)
        self.assertTrue(response.data['password_change_required'])
        self.assertFalse(FCMDevice.objects.get(fid='fid-a').is_active)

        changed = client.post('/api/auth/change-password/', {
            'current_password': default, 'new_password': 'Fr3sh!Passw0rd',
            'confirm_new_password': 'Fr3sh!Passw0rd',
        }, format='json')
        self.assertEqual(changed.status_code, 200, changed.data)
        device = FCMDevice.objects.get(fid='fid-a')
        self.assertTrue(device.is_active)
        self.assertEqual(device.sid, self.sid_of(changed))

    def test_revoking_every_session_switches_off_every_device(self):
        self.login_device('fid-a', device_id='phone-a')
        self.login_device('fid-b', device_id='phone-b')
        bump_auth_version(self.user)
        self.assertFalse(FCMDevice.objects.filter(user=self.user, is_active=True).exists())

    def test_blocking_the_user_switches_off_their_devices(self):
        self.login_device('fid-a')
        self.user.is_blocked = True
        self.user.save()
        self.assertFalse(FCMDevice.objects.get(fid='fid-a').is_active)


class FCMDeliveryTests(SecurityTestCase):

    def setUp(self):
        super().setUp()
        self.notification = notification_service.create_notification(
            title='Leave approved', description='Your leave was approved.')
        self.user_notification = UserNotification.objects.create(
            notification=self.notification, notification_to=self.user)
        apps_patch = mock.patch.object(service_module.firebase_admin, '_apps', {'[DEFAULT]': object()})
        apps_patch.start()
        self.addCleanup(apps_patch.stop)

    def add_devices(self, *fids):
        for fid in fids:
            FCMDevice.objects.create(user=self.user, fid=fid, device_type='android')

    @staticmethod
    def batch(*results):
        """A BatchResponse-like object; each result is None (sent) or an exception."""
        responses = [mock.Mock(success=r is None, exception=r) for r in results]
        return mock.Mock(responses=responses,
                         success_count=sum(r is None for r in results),
                         failure_count=sum(r is not None for r in results))

    def test_pushes_to_every_active_device(self):
        self.add_devices('fid-a', 'fid-b')
        FCMDevice.objects.create(user=self.user, fid='fid-off', device_type='ios', is_active=False)
        with mock.patch.object(messaging, 'send_each_for_multicast',
                               return_value=self.batch(None, None)) as send:
            delivered = notification_service.deliver_push(self.user_notification.pk)

        self.assertEqual(delivered, 2)
        message = send.call_args.args[0]
        self.assertCountEqual(message.fids, ['fid-a', 'fid-b'])
        self.assertEqual(message.data['notification_id'], str(self.notification.id))
        self.assertEqual(message.data['user_notification_id'], str(self.user_notification.pk))
        self.assertTrue(all(isinstance(v, str) for v in message.data.values()))
        self.user_notification.refresh_from_db()
        self.assertTrue(self.user_notification.push_sent)

    def test_only_dead_fids_are_switched_off(self):
        self.add_devices('fid-gone', 'fid-flaky')
        fids = list(FCMDevice.objects.values_list('fid', flat=True))
        errors = {
            'fid-gone': messaging.UnregisteredError('gone'),
            'fid-flaky': firebase_exceptions.UnavailableError('try later'),
        }
        with mock.patch.object(messaging, 'send_each_for_multicast',
                               return_value=self.batch(*(errors[f] for f in fids))):
            delivered = notification_service.deliver_push(self.user_notification)

        self.assertEqual(delivered, 0)
        self.assertFalse(FCMDevice.objects.get(fid='fid-gone').is_active)
        self.assertTrue(FCMDevice.objects.get(fid='fid-flaky').is_active)
        self.user_notification.refresh_from_db()
        self.assertFalse(self.user_notification.push_sent)

    def test_malformed_message_does_not_kill_fids(self):
        self.add_devices('fid-a')
        error = firebase_exceptions.InvalidArgumentError('Invalid link in webpush.fcm_options')
        with mock.patch.object(messaging, 'send_each_for_multicast', return_value=self.batch(error)):
            notification_service.deliver_push(self.user_notification)
        self.assertTrue(FCMDevice.objects.get(fid='fid-a').is_active)

    def test_devices_of_expired_sessions_are_skipped(self):
        self.add_devices('fid-live', 'fid-stale')
        FCMDevice.objects.filter(fid='fid-stale').update(updated_at=timezone.now() - timedelta(days=2))
        with mock.patch.object(messaging, 'send_each_for_multicast',
                               return_value=self.batch(None)) as send:
            notification_service.deliver_push(self.user_notification)
        self.assertEqual(send.call_args.args[0].fids, ['fid-live'])

    def test_web_click_link_only_for_https(self):
        self.add_devices('fid-a')
        for link, expected in (('https://hrm.example.com/leave/1', 'https://hrm.example.com/leave/1'),
                               ('http://localhost:3000/leave/1', None)):
            self.notification.link = link
            self.notification.save()
            self.user_notification.refresh_from_db()
            with mock.patch.object(messaging, 'send_each_for_multicast',
                                   return_value=self.batch(None)) as send:
                notification_service.deliver_push(self.user_notification)
            webpush = send.call_args.args[0].webpush
            self.assertEqual(webpush.fcm_options.link if webpush.fcm_options else None, expected)
            self.assertEqual(webpush.notification.title, 'Leave approved')

    def test_fids_are_sent_in_batches_of_500(self):
        FCMDevice.objects.bulk_create([
            FCMDevice(user=self.user, fid=f'fid-{i}', device_type='android') for i in range(501)
        ])
        with mock.patch.object(messaging, 'send_each_for_multicast',
                               side_effect=lambda m: self.batch(*([None] * len(m.fids)))) as send:
            delivered = notification_service.deliver_push(self.user_notification)

        self.assertEqual(send.call_count, 2)
        self.assertEqual([len(c.args[0].fids) for c in send.call_args_list], [500, 1])
        self.assertEqual(delivered, 501)

    def test_no_devices_sends_nothing(self):
        with mock.patch.object(messaging, 'send_each_for_multicast') as send:
            self.assertEqual(notification_service.deliver_push(self.user_notification), 0)
        send.assert_not_called()

    def test_send_to_user_queues_push_after_commit(self):
        notification = notification_service.create_notification(title='T', description='D')
        with mock.patch('notification.tasks.send_push_notification_task.delay') as delay, \
                self.captureOnCommitCallbacks(execute=True):
            user_notification = notification_service.send_to_user(notification, self.user)
        delay.assert_called_once_with(user_notification.pk)

    def test_purge_drops_devices_unseen_for_30_days_active_or_not(self):
        from notification.tasks import purge_inactive_fcm_devices
        self.add_devices('fid-fresh', 'fid-stale-on', 'fid-stale-off')
        old = timezone.now() - timedelta(days=31)
        FCMDevice.objects.filter(fid='fid-stale-on').update(updated_at=old)
        FCMDevice.objects.filter(fid='fid-stale-off').update(updated_at=old, is_active=False)

        self.assertEqual(purge_inactive_fcm_devices(), 2)
        self.assertEqual(list(FCMDevice.objects.values_list('fid', flat=True)), ['fid-fresh'])

    def test_purge_is_scheduled_daily(self):
        from django_celery_beat.models import PeriodicTask
        task = PeriodicTask.objects.get(name='purge_inactive_fcm_devices')
        self.assertEqual(task.task, 'notification.tasks.purge_inactive_fcm_devices')
        self.assertTrue(task.enabled)

    def test_invalid_installation_id_is_switched_off(self):
        self.add_devices('fid-a')
        error = firebase_exceptions.InvalidArgumentError('The installation ID is not valid')
        with mock.patch.object(messaging, 'send_each_for_multicast', return_value=self.batch(error)):
            notification_service.deliver_push(self.user_notification)
        self.assertFalse(FCMDevice.objects.get(fid='fid-a').is_active)

    def test_sends_target_fids_not_tokens(self):
        self.add_devices('fid-a')
        with mock.patch.object(messaging, 'send_each_for_multicast',
                               return_value=self.batch(None)) as send:
            notification_service.deliver_push(self.user_notification)
        message = send.call_args.args[0]
        self.assertEqual(message.fids, ['fid-a'])
        self.assertIsNone(message.tokens)
