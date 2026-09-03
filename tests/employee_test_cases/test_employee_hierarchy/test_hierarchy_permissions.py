"""
Permission gating and company scoping.

Two distinct guarantees, and the module previously had holes in both:

  * **Gating** -- four reads were decorated `@require_permission(['restricted'], ...)`.
    `manage_permissions/registry.py` defines 'restricted' as a SENTINEL feature that
    is deliberately never created, so those endpoints were superuser-only and the
    UI could not call them at all. `test_no_endpoint_is_gated_on_the_restricted_sentinel`
    is what stops that reappearing.

  * **Scoping** -- `fetch_all`, the tree and analytics never filtered by company and
    never called `PrivateUserData.can_action`, so any user holding
    `employee-hierarchy:view` could read every company's org chart.
"""

import inspect

from rest_framework import status

from employee.views import employee_hierarchy_viewset
from employee.views.employee_hierarchy_viewset import EmployeeHierarchyViewSet
from tests.employee_test_cases.test_employee_hierarchy.hierarchy_test_base import (
    ALL_ACTIONS,
    HierarchyAPITestBase,
)


class HierarchyPermissionGatingTest(HierarchyAPITestBase):

    def _endpoints(self):
        """(method, url, payload, required action) for every endpoint on the viewset."""
        return [
            ('get', self.scoped('utils/'), None, 'view'),
            ('get', self.scoped('fetch-all/'), None, 'view'),
            ('get', self.url(f'{self.engineer_line.id}/fetch/'), None, 'view'),
            ('get', self.scoped('fetch-by-employee/', employee_id='EMP003'), None, 'view'),
            ('get', self.scoped('fetch-subordinates/', manager_id='EMP001'), None, 'view'),
            ('get', self.scoped('employees-by-level/'), None, 'view'),
            ('get', self.scoped('graph/'), None, 'view'),
            ('get', self.scoped('analytics/'), None, 'analysis'),
            ('get', self.scoped('integrity/'), None, 'analysis'),
            ('post', self.url('create/'),
             {'employee': 'EMP003', 'manager': 'EMP001', 'hierarchy_level': 7}, 'create'),
            ('patch', self.url(f'{self.engineer_line.id}/update/'),
             {'hierarchy_level': 3}, 'update'),
            ('delete', self.url(f'{self.analyst_line.id}/delete/'), None, 'delete'),
            ('post', self.url(f'{self.analyst_line.id}/deactivate/'), None, 'update'),
            ('post', self.url('bulk-assign/'),
             {'assignments': [{'employee_id': 'EMP003', 'manager_id': 'EMP001',
                               'hierarchy_level': 8}]}, 'update'),
            ('post', self.url('reassign-manager/'),
             {'from_manager_id': 'EMP002', 'to_manager_id': 'EMP001'}, 'update'),
            ('get', self.url(f'{self.engineer_line.id}/history/'), None, 'audit-view'),
            ('get', self.url('model-history/'), None, 'audit-view-model'),
        ]

    def _call(self, method, url, payload):
        if payload is None:
            return getattr(self.client, method)(url)
        return getattr(self.client, method)(url, payload, format='json')

    def test_every_endpoint_is_forbidden_without_a_grant(self):
        self.revoke_all()

        for method, url, payload, action in self._endpoints():
            with self.subTest(endpoint=url, action=action):
                response = self._call(method, url, payload)
                self.assertEqual(
                    response.status_code, status.HTTP_403_FORBIDDEN,
                    f'{method.upper()} {url} should require {action}',
                )

    def test_every_endpoint_is_reachable_with_the_right_grant(self):
        for method, url, payload, action in self._endpoints():
            with self.subTest(endpoint=url, action=action):
                response = self._call(method, url, payload)
                self.assertNotEqual(
                    response.status_code, status.HTTP_403_FORBIDDEN,
                    f'{method.upper()} {url} rejected a caller holding {action}',
                )

    def test_a_view_only_grant_cannot_write(self):
        self.revoke_all()
        self.grant(['view'])

        create = self.client.post(self.url('create/'), {
            'employee': 'EMP003', 'manager': 'EMP001', 'hierarchy_level': 7,
        }, format='json')
        update = self.client.patch(
            self.url(f'{self.engineer_line.id}/update/'), {'hierarchy_level': 3}, format='json',
        )
        delete = self.client.delete(self.url(f'{self.analyst_line.id}/delete/'))

        self.assertEqual(self.client.get(self.scoped('fetch-all/')).status_code, status.HTTP_200_OK)
        self.assertEqual(create.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(update.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(delete.status_code, status.HTTP_403_FORBIDDEN)

    def test_view_does_not_imply_analysis(self):
        self.revoke_all()
        self.grant(['view'])

        self.assertEqual(
            self.client.get(self.scoped('analytics/')).status_code, status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.client.get(self.scoped('integrity/')).status_code, status.HTTP_403_FORBIDDEN,
        )

    def test_view_does_not_imply_audit_access(self):
        self.revoke_all()
        self.grant(['view'])

        self.assertEqual(
            self.client.get(self.url(f'{self.engineer_line.id}/history/')).status_code,
            status.HTTP_403_FORBIDDEN,
        )
        self.assertEqual(
            self.client.get(self.url('model-history/')).status_code, status.HTTP_403_FORBIDDEN,
        )

    @staticmethod
    def _decorator_lines():
        """
        Just the `@require_permission(...)` lines.

        Scanning the whole module would match the prose in its docstring, which
        explains the sentinel -- the test has to look at what the code declares,
        not at what the comments discuss.
        """
        return [
            line.strip()
            for line in inspect.getsource(employee_hierarchy_viewset).splitlines()
            if line.strip().startswith('@require_permission')
        ]

    def test_no_endpoint_is_gated_on_the_restricted_sentinel(self):
        """
        'restricted' is a sentinel that is never created as a Feature, so anything
        gated on it is superuser-only and unreachable from the UI. Four reads on
        this viewset used to be.
        """
        offenders = [line for line in self._decorator_lines() if 'restricted' in line]

        self.assertEqual(offenders, [], f'Endpoints still gated on the sentinel: {offenders}')

    def test_every_endpoint_is_gated_on_the_employee_hierarchy_feature(self):
        lines = self._decorator_lines()

        self.assertTrue(lines)
        for line in lines:
            with self.subTest(decorator=line):
                self.assertIn('[FEATURE]', line)

    def test_every_action_the_viewset_declares_is_a_known_action(self):
        """
        Guards against a typo in a decorator silently creating an ungrantable
        permission pair -- the same failure mode as 'restricted', arrived at by
        accident rather than design.
        """
        import re

        declared = set()
        for line in self._decorator_lines():
            declared.update(re.findall(r"\['([a-z\-]+)'\]\s*\)\s*$", line))

        self.assertTrue(declared)
        self.assertEqual(declared - set(ALL_ACTIONS), set())

    def test_superusers_bypass_the_gate(self):
        self.revoke_all()
        self.user.is_superuser = True
        self.user.save()

        self.assertEqual(self.client.get(self.scoped('fetch-all/')).status_code, status.HTTP_200_OK)


class HierarchyCompanyScopingTest(HierarchyAPITestBase):
    """
    Holding `employee-hierarchy:view` must not mean holding it everywhere.
    """

    def _cross_company(self, path, **params):
        query = ''.join(f'&{key}={value}' for key, value in params.items())
        return f'{self.url(path)}?company_id={self.other_company.id}{query}'

    def _assert_refused(self, response):
        """
        `can_action` and `MetadataBuilder.require_company` are both shared utilities
        and word the same refusal differently ("do not have permission for this
        company" vs "do not have access to this company"). Both are correct
        refusals; asserting on either alone would just pin which util a given
        endpoint happens to reach first.
        """
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        message = str(response.data['error']).lower()
        self.assertTrue(
            'permission' in message or 'access' in message,
            f'Refusal did not explain itself: {message!r}',
        )

    def test_reads_for_another_company_are_refused(self):
        for path in ('fetch-all/', 'utils/', 'graph/', 'analytics/', 'integrity/',
                     'employees-by-level/', 'fetch-subordinates/', 'fetch-by-employee/'):
            with self.subTest(path=path):
                self._assert_refused(self.client.get(self._cross_company(path)))

    def test_fetching_another_companys_record_by_id_is_refused(self):
        rival_line = self._line(self.rival_employee, None, level=1)

        response = self.client.get(self.url(f'{rival_line.id}/fetch/'))

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('permission', str(response.data['error']).lower())

    def test_updating_another_companys_record_is_refused(self):
        rival_line = self._line(self.rival_employee, None, level=1)

        response = self.client.patch(
            self.url(f'{rival_line.id}/update/'), {'hierarchy_level': 2}, format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_deleting_another_companys_record_is_refused(self):
        rival_line = self._line(self.rival_employee, None, level=1)

        response = self.client.delete(self.url(f'{rival_line.id}/delete/'))

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_deactivating_another_companys_record_is_refused(self):
        rival_line = self._line(self.rival_employee, None, level=1)

        response = self.client.post(self.url(f'{rival_line.id}/deactivate/'))

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_bulk_assign_cannot_reach_another_company(self):
        response = self.client.post(self.url('bulk-assign/'), {
            'assignments': [{'employee_id': 'RIV001', 'manager_id': None, 'hierarchy_level': 1}],
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('cannot act on', str(response.data['error']).lower())

    def test_another_companys_rows_never_appear_in_a_scoped_list(self):
        self._line(self.rival_employee, None, level=1)

        response = self.client.get(self.scoped('fetch-all/'))

        self.assertNotIn(
            'RIV001', {row['employee'] for row in response.data['results']},
        )
