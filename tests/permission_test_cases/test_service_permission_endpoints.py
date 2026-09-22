"""
The service-to-service surface of `permission-check`, as ERP actually calls it.

Two of these routes have now been shipped broken in the same way: the handler
existed, the route was never registered, ERP's client 404'd, and because that
client treats any non-200 as "HRM is down" the failure surfaced only as an
empty permission set and a "HRM unavailable and no cache" line in the log.
`test_every_path_erp_calls_resolves` is the guard against a third.
"""
import hashlib
import hmac
import json
import time
from datetime import timedelta

from django.test import TestCase, override_settings
from django.urls import Resolver404, resolve
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from authentication.models import HRMUser
from business_company.models import Company
from manage_permissions.models import (
    Action, Feature, Permission, Role, RolePermission, UserPermission, UserRole,
)

BASE = '/api/service_permission/permission-check/'
SERVICE = 'erp_service'
SECRET = 'test-service-secret'


@override_settings(ALLOWED_SERVICES=[SERVICE], SERVICE_AUTH_SECRET=SECRET)
class ServicePermissionEndpointTests(TestCase):

    def setUp(self):
        self.client = APIClient()

        self.user = HRMUser.objects.create_user(
            username='TCL10095', email='u@example.com', password='x')
        self.superuser = HRMUser.objects.create_superuser(
            username='root', email='root@example.com', password='x')

        self.company_a = Company.objects.create(name='Company A')
        self.company_b = Company.objects.create(name='Company B')

        self.feature = Feature.objects.create(name='approval-center')
        self.other_feature = Feature.objects.create(name='accounting')
        self.view = Action.objects.create(name='view')
        self.export = Action.objects.create(name='export')
        self.delete = Action.objects.create(name='delete')

        self.p_view = self._permission(self.feature, self.view)
        self.p_export = self._permission(self.other_feature, self.export)
        self.p_delete = self._permission(self.feature, self.delete)

    # -- helpers ------------------------------------------------------------

    def _permission(self, feature, action):
        return Permission.objects.create(
            feature=feature, action=action,
            permission_name=f'{feature.name}.{action.name}', is_active=True,
        )

    def _grant_via_role(self, permissions, companies=()):
        role = Role.objects.create(name=f'role-{timezone.now().timestamp()}')
        UserRole.objects.create(
            user=self.user, is_active=True,
            effective_from=timezone.now() - timedelta(days=1),
        ).role.set([role])
        rp = RolePermission.objects.create(role=role)
        rp.permission.set(permissions)
        if companies:
            rp.companies.set(companies)
        return rp

    def _grant_direct(self, permissions, permission_type='GRANT', companies=()):
        up = UserPermission.objects.create(
            user=self.user, permission_type=permission_type, is_active=True,
            effective_from=timezone.now() - timedelta(days=1),
        )
        up.permission.set(permissions)
        if companies:
            up.companies.set(companies)
        return up

    def _post(self, path, payload):
        body = json.dumps(payload)
        ts = str(time.time())
        signature = hmac.new(
            SECRET.encode(), f'{SERVICE}:{ts}:{body}'.encode(), hashlib.sha256,
        ).hexdigest()
        return self.client.post(
            path, data=body, content_type='application/json',
            HTTP_X_SERVICE_NAME=SERVICE, HTTP_X_SERVICE_SIGNATURE=signature,
            HTTP_X_TIMESTAMP=ts,
        )

    def _permissions_for(self, **payload):
        response = self._post(BASE + 'get-user-permissions/',
                              {'user_id': 'TCL10095', **payload})
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        return response.json()['permissions']

    # -- the contract -------------------------------------------------------

    def test_every_path_erp_calls_resolves(self):
        """
        Mirrors the endpoint strings in ERP's `permission_manager/client.py`.
        Update both together; a route that stops resolving here is a silent
        outage there, not a test-only failure.
        """
        for endpoint in ['version/', 'check-permission/', 'get-user-permissions/',
                         'get-users-with-permission/', 'get-user-companies-locations/']:
            with self.subTest(endpoint=endpoint):
                try:
                    resolve(BASE + endpoint)
                except Resolver404:
                    self.fail(f'ERP calls {BASE + endpoint}, which HRM does not route.')

    def test_interactive_route_still_resolves(self):
        """The `get-` prefixed service route must not shadow `user-permissions/<id>/`."""
        self.assertEqual(resolve(BASE + 'user-permissions/TCL10095/').kwargs,
                         {'user_id': 'TCL10095'})

    # -- shape and semantics ------------------------------------------------

    def test_returns_feature_to_actions_map(self):
        """ERP reads `permissions[feature]` as a list of action names."""
        self._grant_via_role([self.p_view])
        self._grant_direct([self.p_export])

        self.assertEqual(self._permissions_for(),
                         {'accounting': ['export'], 'approval-center': ['view']})

    def test_direct_deny_outranks_role_grant(self):
        self._grant_via_role([self.p_view, self.p_delete])
        self._grant_direct([self.p_delete], permission_type='DENY')

        self.assertEqual(self._permissions_for(), {'approval-center': ['view']})

    def test_company_scoped_grant_is_not_returned_for_another_company(self):
        self._grant_via_role([self.p_view], companies=[self.company_a])

        self.assertEqual(self._permissions_for(company_id=self.company_a.pk),
                         {'approval-center': ['view']})
        self.assertEqual(self._permissions_for(company_id=self.company_b.pk), {})

    def test_grant_without_companies_applies_everywhere(self):
        self._grant_direct([self.p_view])

        self.assertEqual(self._permissions_for(company_id=self.company_b.pk),
                         {'approval-center': ['view']})

    def test_superuser_gets_the_whole_catalogue(self):
        response = self._post(BASE + 'get-user-permissions/', {'user_id': 'root'})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        body = response.json()
        self.assertTrue(body['is_superuser'])
        self.assertEqual(body['permissions'],
                         {'accounting': ['export'], 'approval-center': ['delete', 'view']})

    def test_agrees_with_check_permission(self):
        """
        The flattened map and the authoritative per-pair check must never
        disagree -- callers use them interchangeably.
        """
        self._grant_via_role([self.p_view, self.p_delete])
        self._grant_direct([self.p_delete], permission_type='DENY')
        granted = self._permissions_for()

        for feature, action in [('approval-center', 'view'), ('approval-center', 'delete'),
                                ('accounting', 'export')]:
            with self.subTest(feature=feature, action=action):
                response = self._post(BASE + 'check-permission/', {
                    'user_id': 'TCL10095', 'feature_name': feature, 'action_name': action,
                })
                self.assertEqual(response.json()['has_permission'],
                                 action in granted.get(feature, []))

    # -- rejections ---------------------------------------------------------

    def test_non_numeric_company_id_is_rejected(self):
        """
        A caller's local company id must not be answered as though it were
        unscoped -- that would return every company's permissions.
        """
        response = self._post(BASE + 'get-user-permissions/', {
            'user_id': 'TCL10095', 'company_id': '618e41db-f484-490e-ac7d-a7fe62c9e1ba',
        })
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_unknown_user_is_404(self):
        response = self._post(BASE + 'get-user-permissions/', {'user_id': 'nobody'})
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_unsigned_request_is_rejected(self):
        response = self.client.post(
            BASE + 'get-user-permissions/', data={'user_id': 'TCL10095'},
            HTTP_X_SERVICE_NAME=SERVICE,
        )
        self.assertIn(response.status_code,
                      [status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN])


@override_settings(ALLOWED_SERVICES=[SERVICE], SERVICE_AUTH_SECRET=SECRET)
class BulkCheckCallerTests(TestCase):
    """Who may call `bulk-check`, and about whom.

    This endpoint has two callers with different auth and different rights, and
    treating it as service-only took the product down. The browser asks it --
    with the user's own JWT -- before rendering anything permission-gated,
    which is most of Nexora. Behind a signature-only gate the call 401s, the
    frontend reads any non-OK response as "no", and somebody holding every
    permission they need is shown Access Denied on page after page.

    Widening it back to "anyone authenticated" would reopen what the gate
    closed, because the question is *about a named user*: any logged-in
    employee could enumerate a colleague's permissions. So the dividing line is
    the subject, not the door -- a service may ask about anybody, a person only
    about themselves.
    """

    def setUp(self):
        self.client = APIClient()
        self.user = HRMUser.objects.create_user(
            username='TCL10095', email='u@example.com', password='x')
        self.colleague = HRMUser.objects.create_user(
            username='TCL10104', email='c@example.com', password='x')

        self.feature = Feature.objects.create(name='my-leave-requests')
        self.view = Action.objects.create(name='view')
        permission = Permission.objects.create(
            feature=self.feature, action=self.view,
            permission_name='my-leave-requests.view', is_active=True,
        )
        # The colleague holds it; TCL10095 does not. That asymmetry is what
        # makes the impersonation test meaningful.
        up = UserPermission.objects.create(
            user=self.colleague, permission_type='GRANT', is_active=True,
            effective_from=timezone.now() - timedelta(days=1),
        )
        up.permission.set([permission])

    CHECKS = [{'feature_name': 'my-leave-requests', 'action_name': 'view'}]

    def _body(self, **extra):
        return json.dumps({'checks': self.CHECKS, **extra})

    def _signed(self, payload):
        body = json.dumps(payload)
        ts = str(time.time())
        signature = hmac.new(
            SECRET.encode(), f'{SERVICE}:{ts}:{body}'.encode(), hashlib.sha256,
        ).hexdigest()
        return self.client.post(
            BASE + 'bulk-check/', data=body, content_type='application/json',
            HTTP_X_SERVICE_NAME=SERVICE, HTTP_X_SERVICE_SIGNATURE=signature,
            HTTP_X_TIMESTAMP=ts,
        )

    def test_an_unauthenticated_caller_is_still_refused(self):
        """The hole the signature gate was added to close. It stays closed."""
        response = self.client.post(
            BASE + 'bulk-check/', data=self._body(user_name='TCL10104'),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_a_signed_service_may_ask_about_anybody(self):
        """ERP and Nexora AI authorise on behalf of somebody they are serving,
        so the subject is legitimately not the caller."""
        response = self._signed({'user_name': 'TCL10104', 'checks': self.CHECKS})
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        body = response.json()
        self.assertEqual(body['user'], 'TCL10104')
        self.assertTrue(body['results'][0]['has_permission'])

    def test_a_signed_in_user_may_ask_about_themselves(self):
        """The browser's case, and the one that was broken."""
        self.client.force_authenticate(user=self.colleague)
        response = self.client.post(
            BASE + 'bulk-check/', data=self._body(), content_type='application/json',
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        body = response.json()
        self.assertEqual(body['user'], 'TCL10104')
        self.assertTrue(body['results'][0]['has_permission'])

    def test_a_user_cannot_ask_about_a_colleague(self):
        """Not refused -- answered about themselves.

        Overwriting the subject rather than comparing it means there is no
        spelling of the request that asks about somebody else, so no case to
        get wrong later. TCL10095 does not hold the permission and TCL10104
        does, so a leak would be visible as a `True` here.
        """
        self.client.force_authenticate(user=self.user)
        response = self.client.post(
            BASE + 'bulk-check/', data=self._body(user_name='TCL10104'),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        body = response.json()
        self.assertEqual(body['user'], 'TCL10095')
        self.assertFalse(body['results'][0]['has_permission'])

    def test_the_browser_need_not_send_a_subject_at_all(self):
        self.client.force_authenticate(user=self.colleague)
        response = self.client.post(
            BASE + 'bulk-check/', data=self._body(), content_type='application/json',
        )
        self.assertEqual(response.json()['user'], 'TCL10104')
