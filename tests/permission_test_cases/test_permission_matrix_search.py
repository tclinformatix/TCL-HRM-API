"""
Matrix search: a matched feature brings its subtree, an action match does not.
"""
from django.test import TestCase, override_settings
from rest_framework import status
from rest_framework.test import APIClient

from authentication.models import HRMUser
from manage_permissions.models import Action, Feature, Permission, Role
from manage_permissions.utils.util_permission_matrix import build_matrix, effective_access

LOCMEM = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}


@override_settings(CACHES=LOCMEM)
class MatrixSearchTests(TestCase):

    def setUp(self):
        view = Action.objects.get_or_create(name='view')[0]
        approve = Action.objects.get_or_create(name='zqapprove')[0]

        self.root = Feature.objects.create(name='zq-root', description='Zq Root')
        self.dashboard = Feature.objects.create(name='zq-dashboard', description='Zq Dashboards',
                                                parent_feature=self.root)
        self.analytics = Feature.objects.create(name='zq-analytics', description='Zq Analytics',
                                                parent_feature=self.dashboard)
        self.deep = Feature.objects.create(name='zq-deep', description='Zq Deep', parent_feature=self.analytics)
        self.sibling = Feature.objects.create(name='zq-sibling', description='Zq Sibling', parent_feature=self.root)

        for feature in (self.root, self.dashboard, self.analytics, self.deep, self.sibling):
            Permission.objects.create(feature=feature, action=view)
        Permission.objects.create(feature=self.analytics, action=approve)

        self.role = Role.objects.create(name='zq-role')

    def _rows(self, search):
        matrix = build_matrix('role', self.role.pk, search=search, compact=True)
        return {row['name']: row['search_match'] for row in matrix['features'] if row['name'].startswith('zq-')}

    def test_name_match_includes_every_descendant_and_the_ancestors(self):
        rows = self._rows('zq-dashboard')

        self.assertEqual(rows, {
            'zq-root': 'ancestor',
            'zq-dashboard': 'match',
            'zq-analytics': 'descendant',
            'zq-deep': 'descendant',
        })

    def test_label_match_expands_too(self):
        self.assertIn('zq-deep', self._rows('Zq Dashboards'))

    def test_action_match_does_not_pull_in_children(self):
        rows = self._rows('zqapprove')

        self.assertEqual(rows, {'zq-root': 'ancestor', 'zq-dashboard': 'ancestor', 'zq-analytics': 'match'})

    def test_compact_cells_are_plain_states_without_unavailable(self):
        matrix = build_matrix('role', self.role.pk, search='zq-', compact=True)
        row = next(r for r in matrix['features'] if r['name'] == 'zq-analytics')

        self.assertEqual(row['cells'], {'view': 'none', 'zqapprove': 'none'})
        root = next(r for r in matrix['features'] if r['name'] == 'zq-root')
        self.assertNotIn('zqapprove', root['cells'])

    def test_full_cells_keep_their_shape(self):
        matrix = build_matrix('role', self.role.pk, search='zq-root')
        row = next(r for r in matrix['features'] if r['name'] == 'zq-root')

        self.assertEqual(row['cells']['zqapprove'], {'state': 'unavailable', 'source': None})
        self.assertEqual(row['depth'], 0)
        self.assertEqual(next(r for r in matrix['features'] if r['name'] == 'zq-deep')['depth'], 3)

    def test_endpoint_passes_compact_through(self):
        client = APIClient()
        client.force_authenticate(HRMUser.objects.create_superuser(username='zq-root-user', email='r@e.com', password='x'))

        response = client.get('/api/service_permission/permission/matrix/',
                              {'scope': 'role', 'id': self.role.pk, 'search': 'zq-dashboard', 'compact': 1})

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        names = {row['name'] for row in response.json()['features']}
        self.assertIn('zq-deep', names)

    def test_effective_access_carries_the_ancestor_path(self):
        from manage_permissions.models import UserPermission

        user = HRMUser.objects.create_user(username='zq-user', email='z@e.com', password='x')
        bucket = UserPermission.objects.create(user=user, permission_type='GRANT')
        bucket.permission.set(Permission.objects.filter(feature=self.deep))

        entry = effective_access(user)['permissions'][0]

        self.assertEqual([step['name'] for step in entry['feature_path']], ['zq-root', 'zq-dashboard', 'zq-analytics'])
