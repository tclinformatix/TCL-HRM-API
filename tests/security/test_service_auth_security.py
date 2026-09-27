"""
Service-to-service authentication and the permission API's identity rules.
"""
import hashlib
import hmac
import json
import time
from unittest import mock

from django.test import RequestFactory, override_settings

from authentication.utils.service_signing import (
    ServiceSignatureError, canonical_query, legacy_signature, sign_headers, verify_request,
)
from manage_permissions.models import Action, Feature, Permission, Role, RolePermission, UserRole

from .base import SECRET, SERVICE, SecurityTestCase

PERMISSION_BASE = '/api/service_permission/'

SERVICE_ONLY = [
    ('post', 'feature/bulk-create/', {'x': {'label': 'X'}}),
    ('post', 'feature/sync-registry/', {'service': 'erp', 'features': {'x': {'actions': ['view']}}}),
    ('post', 'permission-check/check-permission/', {'user_id': 'SEC001', 'feature_name': 'f', 'action_name': 'view'}),
    ('post', 'permission-check/get-user-companies-locations/', {'user_id': 'SEC001'}),
    ('post', 'permission-check/get-user-permissions/', {'user_id': 'SEC001'}),
    ('get', 'permission-check/get-users-with-permission/', {'feature': 'f', 'action': 'view'}),
]


def _headers_to_meta(headers):
    return {f"HTTP_{key.upper().replace('-', '_')}": value for key, value in headers.items()}


class SigningTests(SecurityTestCase):

    def _request(self, headers, body='{}', method='POST', query=''):
        factory = RequestFactory()
        path = '/api/x/' + (f'?{query}' if query else '')
        maker = factory.post if method == 'POST' else factory.get
        if method == 'POST':
            return maker(path, data=body, content_type='application/json', **_headers_to_meta(headers))
        return maker(path, **_headers_to_meta(headers))

    def test_a_v2_request_verifies_once(self):
        headers = sign_headers(SERVICE, SECRET, '{"a": 1}')
        self.assertEqual(verify_request(self._request(headers, '{"a": 1}')), SERVICE)
        with self.assertRaisesMessage(ServiceSignatureError, 'Replayed request'):
            verify_request(self._request(headers, '{"a": 1}'))

    def test_the_v2_signature_covers_the_body(self):
        headers = sign_headers(SERVICE, SECRET, '{"a": 1}')
        with override_settings(SERVICE_AUTH_ACCEPT_LEGACY=False):
            with self.assertRaises(ServiceSignatureError):
                verify_request(self._request(headers, '{"a": 2}'))

    def test_the_v2_signature_covers_the_method_and_query(self):
        params = {'reference_id': 5}
        headers = sign_headers(SERVICE, SECRET, '', method='GET', params=params)
        with override_settings(SERVICE_AUTH_ACCEPT_LEGACY=False):
            self.assertEqual(verify_request(self._request(headers, method='GET', query='reference_id=5')), SERVICE)
            headers = sign_headers(SERVICE, SECRET, '', method='GET', params=params)
            with self.assertRaises(ServiceSignatureError):
                verify_request(self._request(headers, method='GET', query='reference_id=6'))

    def test_legacy_signatures_follow_the_flag(self):
        timestamp = str(int(time.time()))
        headers = {
            'X-Service-Name': SERVICE, 'X-Timestamp': timestamp,
            'X-Service-Signature': legacy_signature(SECRET, SERVICE, timestamp, '{}'),
        }
        self.assertEqual(verify_request(self._request(headers)), SERVICE)
        with override_settings(SERVICE_AUTH_ACCEPT_LEGACY=False):
            with self.assertRaises(ServiceSignatureError):
                verify_request(self._request(headers))

    def test_expired_unknown_and_wrong_signatures_fail(self):
        old = sign_headers(SERVICE, SECRET, '{}', timestamp=int(time.time()) - 3600)
        with self.assertRaisesMessage(ServiceSignatureError, 'Request expired'):
            verify_request(self._request(old))
        stranger = sign_headers('stranger', SECRET, '{}')
        with self.assertRaisesMessage(ServiceSignatureError, 'Unauthorized service'):
            verify_request(self._request(stranger))
        forged = sign_headers(SERVICE, 'not-the-secret', '{}')
        with self.assertRaises(ServiceSignatureError):
            verify_request(self._request(forged))
        with self.assertRaisesMessage(ServiceSignatureError, 'Missing service authentication headers'):
            verify_request(self._request({}))

    def test_canonical_query_matches_what_requests_sends(self):
        self.assertEqual(canonical_query({'b': 2, 'a': [1, 3], 'c': None}), 'a=1&a=3&b=2')
        self.assertEqual(canonical_query(None), '')


class ServiceEndpointTests(SecurityTestCase):

    def test_every_service_endpoint_refuses_a_request_without_headers(self):
        for method, path, payload in SERVICE_ONLY:
            with self.subTest(path=path):
                call = getattr(self.client, method)
                response = call(PERMISSION_BASE + path, payload, format='json') if method == 'post' \
                    else call(PERMISSION_BASE + path, payload)
                self.assertIn(response.status_code, (401, 403), response.content)

    def test_a_logged_in_user_is_not_a_service(self):
        self.bearer(self.login().data['access'])
        for method, path, payload in SERVICE_ONLY:
            with self.subTest(path=path):
                call = getattr(self.client, method)
                response = call(PERMISSION_BASE + path, payload, format='json') if method == 'post' \
                    else call(PERMISSION_BASE + path, payload)
                self.assertIn(response.status_code, (401, 403))

    def test_a_signed_service_call_works(self):
        body = json.dumps({'user_id': self.user.username})
        headers = sign_headers(SERVICE, SECRET, body)
        response = self.client.post(
            PERMISSION_BASE + 'permission-check/get-user-permissions/', data=body,
            content_type='application/json', **_headers_to_meta(headers),
        )
        self.assertEqual(response.status_code, 200)

    def test_version_is_open_to_users_and_services_only(self):
        self.assertIn(self.client.get(PERMISSION_BASE + 'permission-check/version/').status_code, (401, 403))
        self.bearer(self.login().data['access'])
        self.assertEqual(self.client.get(PERMISSION_BASE + 'permission-check/version/').status_code, 200)


class PermissionIdentityTests(SecurityTestCase):

    def setUp(self):
        super().setUp()
        self.admin_employee, self.admin = self.make_employee_user('SEC900', 'sec900@example.com')
        self.feature = Feature.objects.create(name='secret-reports')
        self.view = Action.objects.get_or_create(name='view')[0]
        self.permission = Permission.objects.create(
            feature=self.feature, action=self.view, permission_name='secret-reports:view',
        )
        self.role = Role.objects.create(name='Secret readers')
        RolePermission.objects.create(role=self.role).permission.set([self.permission])
        UserRole.objects.create(user=self.admin, is_active=True).role.set([self.role])

    def _bulk(self, user_name):
        return self.client.post(PERMISSION_BASE + 'permission-check/bulk-check/', {
            'user_name': user_name,
            'checks': [{'feature_name': 'secret-reports', 'action_name': 'view'}],
        }, format='json')

    def test_bulk_check_answers_for_the_caller_not_the_body(self):
        self.bearer(self.login().data['access'])
        response = self._bulk(self.admin.username)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['user'], self.user.username)
        self.assertFalse(response.data['results'][0]['has_permission'])

    def test_bulk_check_needs_a_login(self):
        self.assertIn(self._bulk(self.admin.username).status_code, (401, 403))

    def test_feature_permissions_ignore_another_user_id(self):
        self.bearer(self.login().data['access'])
        response = self.client.get(
            PERMISSION_BASE + 'permission-check/feature-permissions/', {'user_id': self.admin.username},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['user_info']['username'], self.user.username)

    def test_a_deactivated_role_stops_granting(self):
        self.client.credentials()
        self.bearer(self.client.post('/api/auth/login/', {
            'identifier': self.admin.username, 'password': self.password,
        }, format='json').data['access'])
        self.assertTrue(self._bulk('').data['results'][0]['has_permission'])
        with self.captureOnCommitCallbacks(execute=True):
            self.role.is_active = False
            self.role.save()
        self.assertFalse(self._bulk('').data['results'][0]['has_permission'])

    def test_a_deactivated_permission_stops_granting(self):
        self.bearer(self.client.post('/api/auth/login/', {
            'identifier': self.admin.username, 'password': self.password,
        }, format='json').data['access'])
        with self.captureOnCommitCallbacks(execute=True):
            self.permission.is_active = False
            self.permission.save()
        self.assertFalse(self._bulk('').data['results'][0]['has_permission'])

    def test_login_starts_from_fresh_grants(self):
        from manage_permissions import cache as permission_cache
        self.assertIn('secret-reports:view', permission_cache.get_effective_set(self.admin))
        # A change that bypassed signals (e.g. a queryset .update()) is picked
        # up at the next login, which drops the user's cached set.
        # Inside a TestCase transaction the on-commit invalidation never runs,
        # which stands in for a change that bypassed it.
        RolePermission.objects.filter(role=self.role).delete()
        self.client.post('/api/auth/login/', {'identifier': self.admin.username, 'password': self.password},
                         format='json')
        self.assertNotIn('secret-reports:view', permission_cache.get_effective_set(self.admin))


class EscalationTests(SecurityTestCase):

    def setUp(self):
        super().setUp()
        feature = Feature.objects.create(name='payroll-approve')
        action = Action.objects.get_or_create(name='approve')[0]
        self.powerful = Permission.objects.create(feature=feature, action=action,
                                                  permission_name='payroll-approve:approve')
        manage = Feature.objects.get_or_create(name='employee-permissions')[0]
        create = Action.objects.get_or_create(name='create')[0]
        self.manage_perm = Permission.objects.get_or_create(
            feature=manage, action=create, defaults={'permission_name': 'employee-permissions:create'},
        )[0]
        self.manager_role = Role.objects.create(name='Permission managers')
        RolePermission.objects.create(role=self.manager_role).permission.set([self.manage_perm])
        UserRole.objects.create(user=self.user, is_active=True).role.set([self.manager_role])
        self.bearer(self.login().data['access'])

    def test_a_manager_cannot_grant_themselves_more(self):
        from manage_permissions.escalation import escalation_response
        refused = escalation_response(self.user, [self.powerful], target_user=self.user)
        self.assertIsNotNone(refused)
        self.assertEqual(refused.status_code, 403)

    def test_a_manager_cannot_grow_a_role_they_hold(self):
        from manage_permissions.escalation import escalation_response
        refused = escalation_response(self.user, [self.powerful], target_role_ids=[self.manager_role.pk])
        self.assertIsNotNone(refused)

    def test_granting_others_is_unaffected(self):
        from manage_permissions.escalation import escalation_response
        _, other = self.make_employee_user('SEC005', 'sec005@example.com')
        self.assertIsNone(escalation_response(self.user, [self.powerful], target_user=other))

    def test_re_granting_what_you_hold_is_fine(self):
        from manage_permissions.escalation import escalation_response
        self.assertIsNone(escalation_response(self.user, [self.manage_perm], target_user=self.user))
