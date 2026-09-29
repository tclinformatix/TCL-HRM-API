"""
The default employee role: seeding, provisioning, the page endpoints, undo.
"""
from io import StringIO

from django.core.management import call_command
from django.test import TestCase, override_settings
from rest_framework import status
from rest_framework.test import APIClient

from authentication.models import HRMUser
from business_company.models import Company
from employee.models import EmployeeBasicInformation
from employee.utils.utils_employee.employee_utils import EmployeeUtils
from manage_permissions.constants import DEFAULT_EMPLOYEE_ROLE
from manage_permissions.models import (
    Action, Feature, Permission, PermissionBulkOperation, Role, RolePermission, UserRole,
)
from manage_permissions.utils.util_default_permissions import ensure_default_role, get_default_role

LOCMEM = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
BASE = '/api/service_permission/default-permission/'


@override_settings(CACHES=LOCMEM)
class DefaultPermissionTests(TestCase):

    def setUp(self):
        view = Action.objects.get_or_create(name='view')[0]
        create = Action.objects.get_or_create(name='create')[0]

        # Two pairs from DEFAULT_PERMISSION_SET, one that is not in it.
        self.analytics_view = Permission.objects.create(
            feature=Feature.objects.get_or_create(name='analytics')[0], action=view)
        self.leave_create = Permission.objects.create(
            feature=Feature.objects.get_or_create(name='my-leave-requests')[0], action=create)
        self.employees_view = Permission.objects.create(
            feature=Feature.objects.get_or_create(name='employees')[0], action=view)

        self.alice = self._employee('DEF001')
        self.bob = self._employee('DEF002')

    def _employee(self, employee_id):
        profile = EmployeeBasicInformation.objects.create(employee_id=employee_id, employee_first_name='Def')
        user = HRMUser.objects.create_user(username=employee_id, email=f'{employee_id}@e.com', password='x')
        user.employee_profile = profile
        user.save()
        return user

    def _holds_default(self, user):
        role = get_default_role()
        return UserRole.role.through.objects.filter(userrole__user=user, role=role).exists()

    def _role_keys(self, role):
        return set(RolePermission.permission.through.objects.filter(
            rolepermission__role=role).values_list('permission__permission_name', flat=True))

    def test_seed_dry_run_changes_nothing(self):
        call_command('seed_default_permissions', stdout=StringIO())

        self.assertIsNone(get_default_role())
        self.assertFalse(PermissionBulkOperation.objects.exists())

    def test_seed_protects_syncs_and_backfills_idempotently(self):
        role = Role.objects.create(name=DEFAULT_EMPLOYEE_ROLE)
        RolePermission.objects.create(role=role).permission.set([self.employees_view])

        call_command('seed_default_permissions', '--apply', stdout=StringIO())

        role.refresh_from_db()
        self.assertTrue(role.is_system_role)
        self.assertEqual(self._role_keys(role), {self.analytics_view.key, self.leave_create.key})
        self.assertTrue(self._holds_default(self.alice))
        self.assertTrue(self._holds_default(self.bob))
        self.assertEqual(PermissionBulkOperation.objects.count(), 2)

        out = StringIO()
        call_command('seed_default_permissions', '--apply', stdout=out)
        self.assertIn('Nothing to do', out.getvalue())
        self.assertEqual(PermissionBulkOperation.objects.count(), 2)

    def test_ensure_default_role_is_idempotent_and_quiet_without_a_role(self):
        self.assertFalse(ensure_default_role(self.alice))

        Role.objects.create(name=DEFAULT_EMPLOYEE_ROLE, is_system_role=True)
        self.assertTrue(ensure_default_role(self.alice))
        self.assertTrue(ensure_default_role(self.alice))
        self.assertEqual(UserRole.role.through.objects.filter(userrole__user=self.alice).count(), 1)

    def test_new_employees_receive_the_default_role(self):
        Role.objects.create(name=DEFAULT_EMPLOYEE_ROLE, is_system_role=True)
        company = Company.objects.create(name='Def Co', employee_id_prefix='DEF')
        profile = EmployeeBasicInformation.objects.create(employee_id='DEF099', employee_company=company)

        EmployeeUtils._provision_new_employee(profile)

        self.assertTrue(self._holds_default(HRMUser.objects.get(username='DEF099')))

    def test_page_endpoints_summary_apply_and_undo(self):
        role = Role.objects.create(name=DEFAULT_EMPLOYEE_ROLE, is_system_role=True)
        ensure_default_role(self.alice)

        client = APIClient()
        client.force_authenticate(HRMUser.objects.create_superuser(username='def-root', email='r@e.com', password='x'))

        summary = client.get(BASE + 'summary/').json()
        self.assertEqual(summary['role']['id'], role.pk)
        self.assertEqual([row['id'] for row in summary['missing_employees']], ['DEF002'])

        preview = client.post(BASE + 'apply/', {'missing_only': True, 'dry_run': True}, format='json').json()
        self.assertEqual(preview['impact']['subjects'], 1)
        self.assertFalse(self._holds_default(self.bob))

        applied = client.post(BASE + 'apply/', {'missing_only': True}, format='json')
        self.assertEqual(applied.status_code, status.HTTP_200_OK, applied.content)
        self.assertTrue(self._holds_default(self.bob))
        self.assertEqual(client.get(BASE + 'summary/').json()['missing'], 0)

        undone = client.post(f"{BASE}{applied.json()['data']['id']}/undo/", {}, format='json')
        self.assertEqual(undone.status_code, status.HTTP_200_OK, undone.content)
        self.assertFalse(self._holds_default(self.bob))
        self.assertTrue(self._holds_default(self.alice))

        grid = client.post(BASE + 'set-matrix/', {
            'grants': [{'feature': 'analytics', 'action': 'view'}],
        }, format='json')
        self.assertEqual(grid.status_code, status.HTTP_200_OK, grid.content)
        self.assertIn(self.analytics_view.key, self._role_keys(role))

    def test_page_undo_refuses_other_operations(self):
        Role.objects.create(name=DEFAULT_EMPLOYEE_ROLE, is_system_role=True)
        other = PermissionBulkOperation.objects.create(
            operation=PermissionBulkOperation.GRANT_ALL, target_type=PermissionBulkOperation.TARGET_USER,
        )
        client = APIClient()
        client.force_authenticate(HRMUser.objects.create_superuser(username='def-root2', email='r2@e.com', password='x'))

        response = client.post(f"{BASE}{other.pk}/undo/", {}, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
