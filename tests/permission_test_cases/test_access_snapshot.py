"""
`access-snapshot` — the one call Nexora AI makes to find out what a person may
do and see.

Nexora AI has to decide, before a model is prompted, which of its abilities to
offer someone and which locations an answer may cover. Asking one question per
ability would be one HTTP call per tool per chat message, growing every time a
tool is added. So this endpoint answers all of it at once: the permission map,
the companies, the **named** locations, and the permission version that keys
the caller's cache.

Two properties matter more than the shape:

* the permission map must be **identical** to what `get-user-permissions/`
  returns, because the assistant's idea of what someone may do has to match
  what HRM will actually allow when the tool call arrives. Two answers that
  drift produce an assistant that offers an ability and is then refused;
* the locations must match what `get-user-companies-locations/` returns, for
  the same reason against the rest of HRM — the payroll filters and the
  attendance sync scope on the same helper.

Both are asserted against the other endpoint rather than against a literal, so
a change to either is caught here instead of in production.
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
from business_company.models import Company, CompanyLocation
from employee.models import EmployeeBasicInformation
from manage_permissions.models import (
    Action, Feature, Permission, Role, RolePermission, UserExtentededPermission,
    UserRole,
)

BASE = '/api/service_permission/permission-check/'
SERVICE = 'nexora_ai'
SECRET = 'test-service-secret'


@override_settings(ALLOWED_SERVICES=[SERVICE], SERVICE_AUTH_SECRET=SECRET)
class AccessSnapshotTests(TestCase):

    def setUp(self):
        self.client = APIClient()

        self.user = HRMUser.objects.create_user(
            username='TCL10104', email='f@example.com', password='x')
        self.superuser = HRMUser.objects.create_superuser(
            username='root', email='root@example.com', password='x')

        self.company = Company.objects.create(name='Tanvir Constructions Ltd')
        self.other_company = Company.objects.create(name='Other Co')

        self.gazipur = CompanyLocation.objects.create(
            company=self.company, name='Gazipur Plant')
        self.savar = CompanyLocation.objects.create(
            company=self.company, name='Savar Site')
        self.unreachable = CompanyLocation.objects.create(
            company=self.other_company, name='Chattogram Depot')

        # PrivateUserData reads companies and locations off the employee
        # profile and its extended grants; a user without a profile gets an
        # empty list whatever they were granted, which is how HRM behaves
        # everywhere else too (payroll filters, attendance sync).
        self.profile = EmployeeBasicInformation.objects.create(
            employee_id='TCL10104',
            employee_first_name='Farhan',
            employee_company=self.company,
            employee_working_location=self.gazipur,
        )
        self.user.employee_profile = self.profile
        self.user.save(update_fields=['employee_profile'])

        self.leave = Feature.objects.create(name='employee-leave')
        self.attendance = Feature.objects.create(name='record-attendance')
        self.view = Action.objects.create(name='view')
        self.create = Action.objects.create(name='create')

        self.leave_view = self._permission(self.leave, self.view)
        self.leave_create = self._permission(self.leave, self.create)
        self.attendance_view = self._permission(self.attendance, self.view)

    # -- helpers ------------------------------------------------------------

    def _permission(self, feature, action):
        return Permission.objects.create(
            feature=feature, action=action,
            permission_name=f'{feature.name}.{action.name}', is_active=True,
        )

    def _grant(self, permissions):
        role = Role.objects.create(name=f'role-{timezone.now().timestamp()}')
        UserRole.objects.create(
            user=self.user, is_active=True,
            effective_from=timezone.now() - timedelta(days=1),
        ).role.set([role])
        role_permission = RolePermission.objects.create(role=role)
        role_permission.permission.set(permissions)
        return role_permission

    def _give_locations(self, *locations):
        extended = UserExtentededPermission.objects.create(user=self.user)
        extended.companies.set([self.company])
        extended.locations.set(locations)
        return extended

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

    def _snapshot(self, user_id='TCL10104', **payload):
        response = self._post(BASE + 'access-snapshot/',
                              {'user_id': user_id, **payload})
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        return response.json()

    # -- routing and auth ---------------------------------------------------

    def test_the_route_resolves(self):
        """Nexora AI calls this path. A route that stops resolving is an outage
        there, which surfaces as the assistant having no abilities at all."""
        try:
            resolve(BASE + 'access-snapshot/')
        except Resolver404:
            self.fail(f'Nexora AI calls {BASE}access-snapshot/, which HRM does not route.')

    def test_an_unsigned_request_is_refused(self):
        response = self.client.post(
            BASE + 'access-snapshot/', data=json.dumps({'user_id': 'TCL10104'}),
            content_type='application/json',
        )
        self.assertIn(response.status_code,
                      (status.HTTP_401_UNAUTHORIZED, status.HTTP_403_FORBIDDEN))

    def test_an_unknown_user_is_a_404(self):
        response = self._post(BASE + 'access-snapshot/', {'user_id': 'nobody'})
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    # -- the permission map -------------------------------------------------

    def test_the_permission_map_matches_get_user_permissions(self):
        """The two must never disagree. See the module docstring."""
        self._grant([self.leave_view, self.attendance_view])

        snapshot = self._snapshot()
        other = self._post(BASE + 'get-user-permissions/',
                           {'user_id': 'TCL10104'}).json()

        self.assertEqual(snapshot['permissions'], other['permissions'])

    def test_actions_are_kept_apart_within_a_feature(self):
        """Holding employee-leave:view is not holding employee-leave:create.

        Nexora AI gates read tools and write tools on exactly this distinction,
        so a map that collapsed a feature to "has some access" would hand
        someone a write ability off a read grant.
        """
        self._grant([self.leave_view])
        self.assertEqual(self._snapshot()['permissions'],
                         {'employee-leave': ['view']})

    def test_a_superuser_gets_everything(self):
        snapshot = self._snapshot(user_id='root')
        self.assertTrue(snapshot['is_superuser'])
        self.assertIn('view', snapshot['permissions']['employee-leave'])

    def test_a_user_with_no_grants_gets_an_empty_map_not_an_error(self):
        snapshot = self._snapshot()
        self.assertEqual(snapshot['permissions'], {})
        self.assertEqual(snapshot['total_permissions'], 0)

    # -- companies and locations --------------------------------------------

    def test_locations_come_back_with_names(self):
        """The id-only endpoint cannot support "across Gazipur and Savar".

        Resolving those names in Nexora AI would need `designation`-style
        permissions most employees do not hold, so the names have to travel
        with the ids or the assistant reports location numbers at people.
        """
        self._give_locations(self.gazipur, self.savar)

        names = {loc['name'] for loc in self._snapshot()['locations']}
        self.assertEqual(names, {'Gazipur Plant', 'Savar Site'})

    def test_each_location_carries_its_company(self):
        """So two companies' sites are never mixed into one filter."""
        self._give_locations(self.gazipur)

        location = self._snapshot()['locations'][0]
        self.assertEqual(location['company_id'], self.company.pk)

    def test_location_ids_match_get_user_companies_locations(self):
        self._give_locations(self.gazipur, self.savar)

        snapshot = self._snapshot()
        other = self._post(BASE + 'get-user-companies-locations/',
                           {'user_id': 'TCL10104'}).json()

        self.assertEqual(
            sorted(loc['id'] for loc in snapshot['locations']),
            sorted(other['location_ids']),
        )

    def test_a_location_the_user_has_no_grant_for_is_absent(self):
        self._give_locations(self.gazipur)

        names = {loc['name'] for loc in self._snapshot()['locations']}
        self.assertNotIn('Chattogram Depot', names)

    def test_an_employee_always_sees_their_own_working_location(self):
        """With no extended grant at all, they still get their own site.

        Worth pinning, because it is what makes the location rule usable: an
        ordinary employee is not locked out of every location-scoped answer,
        they are narrowed to the one place they work. Nexora AI relies on this
        -- `capabilities.resolve` denies location-scoped tools to someone with
        no locations, and if that were everybody without an extended grant the
        feature would be invisible to almost the whole company.
        """
        locations = self._snapshot()['locations']
        self.assertEqual([loc['name'] for loc in locations], ['Gazipur Plant'])

    # -- cache keying --------------------------------------------------------

    def test_the_permission_version_is_included(self):
        """Nexora AI keys its cache on this, so a revocation anywhere in the
        suite retires every cached snapshot rather than waiting out a TTL."""
        self.assertIn('version', self._snapshot())

    def test_an_unreadable_company_id_is_refused_not_widened(self):
        """Quietly dropping it would answer for every company instead of one."""
        response = self._post(BASE + 'access-snapshot/',
                              {'user_id': 'TCL10104', 'company_id': 'not-an-id'})
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
