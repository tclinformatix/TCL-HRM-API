"""
Load-time guards for the access-control pages: the permission directory, the
role list and the sidebar feature tree must stay a constant number of queries.

These replaced endpoints that ran thousands of queries (user-role/fetch-all:
3,268; employees/fetch-all: 1,977; feature-permissions: 283), so a regression
here is a page that takes seconds again.
"""
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from rest_framework import status
from rest_framework.test import APIClient

from authentication.models import HRMUser
from employee.models import EmployeeBasicInformation
from manage_permissions.constants import DEFAULT_EMPLOYEE_ROLE
from manage_permissions.models import (
    Action, Feature, Permission, Role, RolePermission, UserPermission, UserRole,
)

LOCMEM = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
BASE = '/api/service_permission/'


@override_settings(CACHES=LOCMEM)
class PermissionPageQueryTests(TestCase):

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(
            HRMUser.objects.create_superuser(username='dir-root', email='r@e.com', password='x'))

        view = Action.objects.get_or_create(name='view')[0]
        parent = Feature.objects.create(name='dir-parent')
        self.permissions = []
        for index in range(15):
            feature = Feature.objects.create(name=f'dir-feature-{index}', parent_feature=parent)
            self.permissions.append(Permission.objects.create(feature=feature, action=view))

        self.default_role = Role.objects.create(name=DEFAULT_EMPLOYEE_ROLE, is_system_role=True)
        self.roles = [self.default_role] + [Role.objects.create(name=f'dir-role-{i}') for i in range(6)]
        for role in self.roles:
            RolePermission.objects.create(role=role).permission.set(self.permissions[:5])

        for index in range(12):
            employee_id = f'DIR{index:03d}'
            profile = EmployeeBasicInformation.objects.create(employee_id=employee_id, employee_first_name='Dir')
            user = HRMUser.objects.create_user(username=employee_id, email=f'{employee_id}@e.com', password='x')
            user.employee_profile = profile
            user.save()
            UserRole.objects.create(user=user).role.set(self.roles[:3])
            UserPermission.objects.create(user=user, permission_type='GRANT').permission.set(self.permissions[:2])

    def _get(self, path, **params):
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(path, params)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        return response.json(), len(queries.captured_queries)

    def test_directory_is_a_handful_of_queries(self):
        data, query_count = self._get(BASE + 'permission/directory/')

        self.assertLessEqual(query_count, 8)
        row = next(r for r in data['employees'] if r['employee_id'] == 'DIR003')
        self.assertEqual(row['direct_grants'], 2)
        self.assertEqual(len(row['roles']), 3)
        self.assertTrue(row['has_default_role'])
        self.assertEqual(data['default_role_id'], self.default_role.pk)

    def test_directory_entry_and_404(self):
        data, _ = self._get(BASE + 'permission/directory/DIR005/')
        self.assertEqual(data['employee']['id'], 'DIR005')

        missing = self.client.get(BASE + 'permission/directory/NOPE/')
        self.assertEqual(missing.status_code, status.HTTP_404_NOT_FOUND)

    def test_role_list_counts_in_constant_queries(self):
        data, query_count = self._get(BASE + 'role/fetch-all/')

        self.assertLessEqual(query_count, 3)
        default = next(r for r in data if r['id'] == self.default_role.pk)
        # Counts permissions, not RolePermission rows (which read 0 or 1).
        self.assertEqual(default['permissions_count'], 5)
        self.assertEqual(default['users_count'], 12)

    def test_sidebar_feature_tree_does_not_query_per_feature(self):
        _, query_count = self._get(BASE + 'permission-check/feature-permissions/', user_id='DIR001')

        self.assertLessEqual(query_count, 12)
