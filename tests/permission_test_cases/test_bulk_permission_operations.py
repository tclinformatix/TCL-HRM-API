"""
Grant-all, revoke-all and undo — through the endpoints and the service layer.

Fixtures use the canonical `Permission(feature=, action=)` pair. The older
modules in this package still call the removed `permission.actions.set(...)`
and error in setUp, so nothing is shared with them.
"""
from datetime import timedelta

from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from authentication.models import HRMUser
from employee.models import EmployeeBasicInformation
from manage_permissions.cache import build_effective_set
from manage_permissions.constants import DEFAULT_EMPLOYEE_ROLE
from manage_permissions.models import (
    Action,
    Feature,
    Permission,
    PermissionBulkOperation,
    Role,
    RolePermission,
    UserPermission,
    UserRole,
)
from manage_permissions.utils.util_bulk_permissions import (
    BulkOperationError,
    grantable_permissions,
    resolve_target_users,
    snapshot_users,
    undo_operation,
)

LOCMEM = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
USERS = '/api/service_permission/user-permission/'
ROLES = '/api/service_permission/role-permission/'
OPERATIONS = '/api/service_permission/bulk-operation/'


class BulkFixtures:
    """Shared world: a small feature tree, employees, a default role."""

    def setUp(self):
        self.client = APIClient()
        self.root = HRMUser.objects.create_superuser(username='bulk-root', email='root@example.com', password='x')
        self.client.force_authenticate(self.root)

        self.view = Action.objects.get_or_create(name='view')[0]
        self.create = Action.objects.get_or_create(name='create')[0]

        parent = Feature.objects.create(name='bulk-module', description='Bulk Module')
        self.feature_a = Feature.objects.create(name='bulk-a', parent_feature=parent)
        self.feature_b = Feature.objects.create(name='bulk-b', parent_feature=parent)
        self.p_a_view = self._permission(self.feature_a, self.view)
        self.p_a_create = self._permission(self.feature_a, self.create)
        self.p_b_view = self._permission(self.feature_b, self.view)

        self.default_role = Role.objects.create(name=DEFAULT_EMPLOYEE_ROLE, is_system_role=True)
        RolePermission.objects.create(role=self.default_role).permission.set([self.p_b_view])
        self.other_role = Role.objects.create(name='bulk-other-role')
        RolePermission.objects.create(role=self.other_role).permission.set([self.p_a_view])

        self.alice = self._employee('BULK001')
        self.bob = self._employee('BULK002')
        self.gone = self._employee('BULK003', status_value='Resigned')

    # -- helpers ------------------------------------------------------------

    def _permission(self, feature, action):
        return Permission.objects.create(feature=feature, action=action, is_active=True)

    def _employee(self, employee_id, status_value='Active'):
        profile = EmployeeBasicInformation.objects.create(
            employee_id=employee_id, employee_first_name='Test', employee_last_name=employee_id,
            employee_status=status_value,
        )
        user = HRMUser.objects.create_user(username=employee_id, email=f'{employee_id}@example.com', password='x')
        user.employee_profile = profile
        user.save()
        return user

    def _roles(self, user):
        return set(UserRole.role.through.objects.filter(userrole__user=user).values_list('role_id', flat=True))

    def _keys(self, user, permission_type):
        return {
            f"{f}:{a}" for f, a in UserPermission.permission.through.objects.filter(
                userpermission__user=user, userpermission__permission_type=permission_type,
            ).values_list('permission__feature__name', 'permission__action__name')
        }

    def _give_roles(self, user, *roles):
        user_role, _ = UserRole.objects.get_or_create(user=user)
        user_role.role.add(*roles)

    def _bucket(self, user, permission_type, permissions, **fields):
        bucket = UserPermission.objects.create(
            user=user, permission_type=permission_type,
            effective_from=timezone.now() - timedelta(days=1), **fields,
        )
        bucket.permission.set(permissions)
        return bucket

    def _all_keys(self):
        return {p.key for p in grantable_permissions().select_related('feature', 'action')}


@override_settings(CACHES=LOCMEM)
class UserGrantAllTests(BulkFixtures, TestCase):

    def test_grant_all_gives_selected_employee_every_permission(self):
        response = self.client.post(USERS + 'grant-all/', {'user_ids': ['BULK001']}, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        self.assertTrue(self._all_keys() <= build_effective_set(self.alice))
        self.assertEqual(self._keys(self.bob, 'GRANT'), set())
        operation = PermissionBulkOperation.objects.get(pk=response.json()['data']['id'])
        self.assertEqual(operation.operation, PermissionBulkOperation.GRANT_ALL)
        self.assertIn(str(self.alice.pk), operation.snapshot['users'])

    def test_grant_all_reactivates_an_emptied_bucket(self):
        # What the legacy remove endpoint leaves behind: inactive, expired.
        self._bucket(self.alice, 'GRANT', [], is_active=False, effective_to=timezone.now() - timedelta(hours=1))

        self.client.post(USERS + 'grant-all/', {'user_ids': ['BULK001']}, format='json')

        bucket = UserPermission.objects.get(user=self.alice, permission_type='GRANT')
        self.assertTrue(bucket.is_active)
        self.assertIsNone(bucket.effective_to)
        self.assertIn(self.p_a_create.key, build_effective_set(self.alice))

    def test_denies_still_win_unless_lifted(self):
        self._bucket(self.alice, 'DENY', [self.p_a_view])

        self.client.post(USERS + 'grant-all/', {'user_ids': ['BULK001']}, format='json')
        self.assertNotIn(self.p_a_view.key, build_effective_set(self.alice))

        self.client.post(USERS + 'grant-all/', {'user_ids': ['BULK001'], 'options': {'lift_denies': True}},
                         format='json')
        self.assertIn(self.p_a_view.key, build_effective_set(self.alice))

    def test_superusers_and_unknown_ids_are_skipped(self):
        response = self.client.post(USERS + 'grant-all/', {
            'user_ids': ['bulk-root', 'NOPE'], 'dry_run': True,
        }, format='json')

        reasons = {item['id']: item['reason'] for item in response.json()['skipped']}
        self.assertIn('Superuser', reasons['bulk-root'])
        self.assertEqual(reasons['NOPE'], 'User not found')
        self.assertEqual(response.json()['impact']['subjects'], 0)

        refused = self.client.post(USERS + 'grant-all/', {'user_ids': ['bulk-root', 'NOPE']}, format='json')
        self.assertEqual(refused.status_code, status.HTTP_400_BAD_REQUEST)

    def test_all_employees_needs_the_typed_phrase(self):
        missing = self.client.post(USERS + 'grant-all/', {'all_employees': True}, format='json')
        self.assertEqual(missing.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(missing.json()['confirmation_phrase'], 'GRANT ALL')
        self.assertFalse(PermissionBulkOperation.objects.exists())

        response = self.client.post(USERS + 'grant-all/', {
            'all_employees': True, 'confirm_text': 'GRANT ALL',
        }, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        self.assertIn(self.p_a_create.key, build_effective_set(self.bob))
        # Former employees are not "all employees".
        self.assertEqual(self._keys(self.gone, 'GRANT'), set())

    def test_dry_run_writes_nothing(self):
        response = self.client.post(USERS + 'grant-all/', {
            'user_ids': ['BULK001', 'BULK002'], 'dry_run': True,
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        impact = response.json()['impact']
        self.assertEqual(impact['subjects'], 2)
        self.assertEqual(impact['to_grant'], 2 * grantable_permissions().count())
        self.assertFalse(UserPermission.objects.filter(user__in=[self.alice, self.bob]).exists())
        self.assertFalse(PermissionBulkOperation.objects.exists())


@override_settings(CACHES=LOCMEM)
class UserRevokeAllTests(BulkFixtures, TestCase):

    def setUp(self):
        super().setUp()
        self._bucket(self.alice, 'GRANT', [self.p_a_view, self.p_a_create])
        self._bucket(self.alice, 'DENY', [self.p_b_view])
        self._give_roles(self.alice, self.default_role, self.other_role)

    def test_revoke_keeps_default_role_and_denies(self):
        response = self.client.post(USERS + 'revoke-all/', {
            'user_ids': ['BULK001'], 'reason': 'offboarding',
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        self.assertEqual(self._keys(self.alice, 'GRANT'), set())
        self.assertEqual(self._roles(self.alice), {self.default_role.pk})
        self.assertEqual(self._keys(self.alice, 'DENY'), {self.p_b_view.key})

    def test_revoke_can_remove_defaults_too(self):
        self.client.post(USERS + 'revoke-all/', {
            'user_ids': ['BULK001'], 'reason': 'offboarding',
            'options': {'include_roles': True, 'include_defaults': True},
        }, format='json')

        self.assertEqual(self._roles(self.alice), set())

    def test_revoke_can_leave_roles_alone(self):
        self.client.post(USERS + 'revoke-all/', {
            'user_ids': ['BULK001'], 'reason': 'tidy', 'options': {'include_roles': False},
        }, format='json')

        self.assertEqual(self._roles(self.alice), {self.default_role.pk, self.other_role.pk})
        self.assertEqual(self._keys(self.alice, 'GRANT'), set())

    def test_revoke_requires_a_reason(self):
        response = self.client.post(USERS + 'revoke-all/', {'user_ids': ['BULK001']}, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(len(self._keys(self.alice, 'GRANT')), 2)

    def test_revoke_all_employees_needs_the_typed_phrase(self):
        response = self.client.post(USERS + 'revoke-all/', {
            'all_employees': True, 'reason': 'x', 'confirm_text': 'GRANT ALL',
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json()['confirmation_phrase'], 'REVOKE ALL')

    def test_the_actor_is_never_a_revoke_target(self):
        users, skipped = resolve_target_users(user_ids=['BULK001'], actor=self.alice, exclude_actor=True)

        self.assertEqual(users, [])
        self.assertEqual(skipped[0]['reason'], 'Your own account')


@override_settings(CACHES=LOCMEM)
class BulkEndpointPermissionTests(BulkFixtures, TestCase):

    def setUp(self):
        super().setUp()
        feature = Feature.objects.create(name='employee-permissions')
        grant_all = Action.objects.get_or_create(name='grant-all')[0]
        Action.objects.get_or_create(name='revoke-all')
        self.carol = self._employee('BULK004')
        self._bucket(self.carol, 'GRANT', [Permission.objects.create(feature=feature, action=grant_all)])

    def test_no_capability_is_forbidden(self):
        self.client.force_authenticate(self.bob)
        response = self.client.post(USERS + 'grant-all/', {'user_ids': ['BULK001'], 'dry_run': True}, format='json')
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_grant_all_does_not_imply_revoke_all(self):
        self.client.force_authenticate(self.carol)

        allowed = self.client.post(USERS + 'grant-all/', {'user_ids': ['BULK001'], 'dry_run': True}, format='json')
        self.assertEqual(allowed.status_code, status.HTTP_200_OK, allowed.content)

        refused = self.client.post(USERS + 'revoke-all/', {'user_ids': ['BULK001'], 'dry_run': True}, format='json')
        self.assertEqual(refused.status_code, status.HTTP_403_FORBIDDEN)


@override_settings(CACHES=LOCMEM)
class RoleBulkTests(BulkFixtures, TestCase):

    def _role_keys(self, role):
        return {
            f"{f}:{a}" for f, a in RolePermission.permission.through.objects.filter(
                rolepermission__role=role,
            ).values_list('permission__feature__name', 'permission__action__name')
        }

    def test_system_roles_need_explicit_inclusion(self):
        body = {'role_ids': [self.default_role.pk, self.other_role.pk]}
        self.client.post(ROLES + 'grant-all/', body, format='json')

        self.assertEqual(self._role_keys(self.default_role), {self.p_b_view.key})
        self.assertTrue(self._all_keys() <= self._role_keys(self.other_role))

        self.client.post(ROLES + 'grant-all/', {**body, 'options': {'include_system_roles': True}}, format='json')
        self.assertTrue(self._all_keys() <= self._role_keys(self.default_role))

    def test_revoke_all_roles(self):
        refused = self.client.post(ROLES + 'revoke-all/', {'all_roles': True, 'reason': 'reset'}, format='json')
        self.assertEqual(refused.status_code, status.HTTP_400_BAD_REQUEST)

        response = self.client.post(ROLES + 'revoke-all/', {
            'all_roles': True, 'reason': 'reset', 'confirm_text': 'REVOKE ALL',
        }, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        self.assertEqual(self._role_keys(self.other_role), set())
        # The system role was skipped, not emptied.
        self.assertEqual(self._role_keys(self.default_role), {self.p_b_view.key})


@override_settings(CACHES=LOCMEM)
class UndoTests(BulkFixtures, TestCase):

    def setUp(self):
        super().setUp()
        self._bucket(self.alice, 'GRANT', [self.p_a_view], reason='original')
        self._bucket(self.alice, 'DENY', [self.p_b_view])
        self._give_roles(self.alice, self.other_role, self.default_role)

    def _comparable(self, user):
        state = snapshot_users([user])['users'][str(user.pk)]
        return state['grant'], state['deny'], state['roles'], state['buckets']

    def test_undo_restores_the_exact_previous_state(self):
        before_alice = self._comparable(self.alice)

        grant = self.client.post(USERS + 'grant-all/', {
            'user_ids': ['BULK001', 'BULK002'], 'options': {'lift_denies': True},
        }, format='json').json()['data']
        revoke = self.client.post(USERS + 'revoke-all/', {
            'user_ids': ['BULK001'], 'reason': 'x', 'options': {'include_defaults': True},
        }, format='json').json()['data']

        self.assertEqual(self.client.post(f"{OPERATIONS}{revoke['id']}/undo/", {}, format='json').status_code, 200)
        undo = self.client.post(f"{OPERATIONS}{grant['id']}/undo/", {}, format='json')
        self.assertEqual(undo.status_code, status.HTTP_200_OK, undo.content)

        self.assertEqual(self._comparable(self.alice), before_alice)
        # Bob had nothing before; a bucket may remain, but it is empty.
        self.assertEqual(self._keys(self.bob, 'GRANT'), set())
        self.assertEqual(undo.json()['data']['operation'], PermissionBulkOperation.UNDO)

    def test_an_operation_cannot_be_undone_twice(self):
        grant = self.client.post(USERS + 'grant-all/', {'user_ids': ['BULK001']}, format='json').json()['data']
        self.client.post(f"{OPERATIONS}{grant['id']}/undo/", {}, format='json')

        again = self.client.post(f"{OPERATIONS}{grant['id']}/undo/", {}, format='json')
        self.assertEqual(again.status_code, status.HTTP_409_CONFLICT)

    def test_undo_behind_a_later_change_needs_force(self):
        grant = self.client.post(USERS + 'grant-all/', {'user_ids': ['BULK001']}, format='json').json()['data']
        self.client.post(USERS + 'revoke-all/', {'user_ids': ['BULK001'], 'reason': 'x'}, format='json')

        refused = self.client.post(f"{OPERATIONS}{grant['id']}/undo/", {}, format='json')
        self.assertEqual(refused.status_code, status.HTTP_409_CONFLICT)
        self.assertEqual(len(refused.json()['conflicts']), 1)

        forced = self.client.post(f"{OPERATIONS}{grant['id']}/undo/", {'force': True}, format='json')
        self.assertEqual(forced.status_code, status.HTTP_200_OK, forced.content)
        self.assertEqual(self._keys(self.alice, 'GRANT'), {self.p_a_view.key})

    def test_an_undo_can_itself_be_undone(self):
        grant = self.client.post(USERS + 'grant-all/', {'user_ids': ['BULK001']}, format='json').json()['data']
        undo_row = undo_operation(PermissionBulkOperation.objects.get(pk=grant['id']), actor=self.root)

        undo_operation(undo_row, actor=self.root)

        self.assertTrue(self._all_keys() <= self._keys(self.alice, 'GRANT'))
        with self.assertRaises(BulkOperationError):
            undo_operation(undo_row, actor=self.root)
