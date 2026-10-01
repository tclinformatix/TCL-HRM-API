"""
The role management screen: the paged, searchable, alphabetical role list, the
delete-impact preview, and the delete response.
"""
from datetime import timedelta

from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from authentication.models import HRMUser
from employee.models import EmployeeBasicInformation
from manage_permissions.models import (
    Action, Feature, Permission, Role, RolePermission, UserPermission, UserRole,
)

LOCMEM = {'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}}
BASE = '/api/service_permission/role/'


def _employee(employee_id, first_name):
    profile = EmployeeBasicInformation.objects.create(employee_id=employee_id, employee_first_name=first_name)
    user = HRMUser.objects.create_user(username=employee_id, email=f'{employee_id}@e.com', password='x')
    user.employee_profile = profile
    user.save()
    return user


@override_settings(CACHES=LOCMEM)
class RoleListTests(TestCase):

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(
            HRMUser.objects.create_superuser(username='role-root', email='r@e.com', password='x'))

        Role.objects.create(name='zebra keeper', description='Looks after stripes')
        Role.objects.create(name='Alpha Lead', description='First in line')
        Role.objects.create(name='beta tester', description='Finds the payroll bugs')
        Role.objects.create(name='Retired', description='No longer used', is_active=False)
        Role.objects.create(name='Core', description='Built in', is_system_role=True)

    def test_unpaged_list_is_an_alphabetical_array_of_active_roles(self):
        response = self.client.get(BASE + 'fetch-all/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIsInstance(response.json(), list)
        self.assertEqual(
            [role['name'] for role in response.json()],
            ['Alpha Lead', 'beta tester', 'Core', 'zebra keeper'],
        )

    def test_unpaged_list_can_include_inactive_roles(self):
        names = [r['name'] for r in self.client.get(BASE + 'fetch-all/', {'include_inactive': 'true'}).json()]
        self.assertIn('Retired', names)

    def test_paged_list_shape_order_and_summary(self):
        data = self.client.get(BASE + 'fetch-all/', {'page': 1, 'page_size': 2}).json()

        self.assertEqual(data['count'], 5)
        self.assertEqual(data['page'], 1)
        self.assertEqual(data['page_size'], 2)
        self.assertEqual(data['total_pages'], 3)
        self.assertEqual([r['name'] for r in data['results']], ['Alpha Lead', 'beta tester'])
        self.assertEqual(data['summary']['total'], 5)
        self.assertEqual(data['summary']['active'], 4)
        self.assertEqual(data['summary']['inactive'], 1)
        self.assertEqual(data['summary']['system'], 1)

        last = self.client.get(BASE + 'fetch-all/', {'page': 3, 'page_size': 2}).json()
        self.assertEqual([r['name'] for r in last['results']], ['zebra keeper'])

    def test_page_past_the_end_clamps_to_the_last_page(self):
        data = self.client.get(BASE + 'fetch-all/', {'page': 99, 'page_size': 2}).json()
        self.assertEqual(data['page'], 3)
        self.assertEqual(len(data['results']), 1)

    def test_search_matches_name_and_description(self):
        by_name = self.client.get(BASE + 'fetch-all/', {'page': 1, 'search': 'ALPHA'}).json()
        self.assertEqual([r['name'] for r in by_name['results']], ['Alpha Lead'])

        by_description = self.client.get(BASE + 'fetch-all/', {'page': 1, 'search': 'payroll'}).json()
        self.assertEqual([r['name'] for r in by_description['results']], ['beta tester'])
        # The tiles describe every role, not the search result.
        self.assertEqual(by_description['summary']['total'], 5)

        unpaged = self.client.get(BASE + 'fetch-all/', {'search': 'stripes'}).json()
        self.assertEqual([r['name'] for r in unpaged], ['zebra keeper'])

    def test_status_and_type_filters(self):
        inactive = self.client.get(BASE + 'fetch-all/', {'page': 1, 'status': 'inactive'}).json()
        self.assertEqual([r['name'] for r in inactive['results']], ['Retired'])

        system = self.client.get(BASE + 'fetch-all/', {'page': 1, 'type': 'system'}).json()
        self.assertEqual([r['name'] for r in system['results']], ['Core'])

    def test_paged_list_is_a_constant_number_of_queries(self):
        with CaptureQueriesContext(connection) as queries:
            self.client.get(BASE + 'fetch-all/', {'page': 1, 'page_size': 50})
        self.assertLessEqual(len(queries.captured_queries), 4)


@override_settings(CACHES=LOCMEM)
class RoleDeleteTests(TestCase):

    def setUp(self):
        self.client = APIClient()
        self.client.force_authenticate(
            HRMUser.objects.create_superuser(username='role-root', email='r@e.com', password='x'))

        view = Action.objects.get_or_create(name='view')[0]
        update = Action.objects.get_or_create(name='update')[0]
        leave = Feature.objects.create(name='leave-list', description='Leave List')
        payroll = Feature.objects.create(name='payroll-run', description='Payroll Run')
        self.leave_view = Permission.objects.create(feature=leave, action=view)
        self.leave_update = Permission.objects.create(feature=leave, action=update)
        self.payroll_view = Permission.objects.create(feature=payroll, action=view)

        self.role = Role.objects.create(name='HR Officer')
        RolePermission.objects.create(role=self.role).permission.set(
            [self.leave_view, self.leave_update, self.payroll_view])

        self.other_role = Role.objects.create(name='Leave Viewer')
        RolePermission.objects.create(role=self.other_role).permission.set([self.leave_view])

        # Loses everything: holds only this role.
        self.only = _employee('RM001', 'Only')
        UserRole.objects.create(user=self.only).role.set([self.role])

        # Keeps leave:view through another role and payroll:view through a direct grant.
        self.covered = _employee('RM002', 'Covered')
        UserRole.objects.create(user=self.covered).role.set([self.role, self.other_role])
        UserPermission.objects.create(user=self.covered, permission_type='GRANT').permission.set([self.payroll_view])

        # Assignment already expired: nothing to lose today.
        self.expired = _employee('RM003', 'Expired')
        UserRole.objects.create(
            user=self.expired, effective_to=timezone.now() - timedelta(days=1),
        ).role.set([self.role])

    def _impact(self, role=None):
        response = self.client.get(f'{BASE}{(role or self.role).pk}/delete-impact/')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        return response.json()

    def test_impact_lists_who_loses_what(self):
        impact = self._impact()

        self.assertTrue(impact['can_delete'])
        self.assertEqual(impact['permissions_count'], 3)
        self.assertEqual(impact['members_count'], 2)
        self.assertEqual(impact['dormant_members_count'], 1)
        self.assertEqual(impact['affected_count'], 2)
        self.assertEqual(impact['permissions_lost_total'], 4)

        members = {member['id']: member for member in impact['members']}
        self.assertNotIn('RM003', members)

        only = members['RM001']
        self.assertEqual(only['name'], 'Only')
        self.assertEqual(only['lost_count'], 3)
        self.assertEqual(only['lost'], [
            {'feature': 'leave-list', 'label': 'Leave List', 'actions': ['Update', 'View']},
            {'feature': 'payroll-run', 'label': 'Payroll Run', 'actions': ['View']},
        ])

        covered = members['RM002']
        self.assertEqual(covered['lost_count'], 1)
        self.assertEqual(covered['kept_count'], 2)
        self.assertEqual(covered['lost'], [
            {'feature': 'leave-list', 'label': 'Leave List', 'actions': ['Update']},
        ])
        # Worst hit first.
        self.assertEqual(impact['members'][0]['id'], 'RM001')

    def test_denied_permission_is_not_counted_as_a_loss(self):
        UserPermission.objects.create(user=self.only, permission_type='DENY').permission.set([self.payroll_view])

        only = next(m for m in self._impact()['members'] if m['id'] == 'RM001')
        self.assertEqual(only['lost_count'], 2)

    def test_inactive_role_takes_nothing_away(self):
        self.role.is_active = False
        self.role.save()

        impact = self._impact()
        self.assertEqual(impact['affected_count'], 0)
        self.assertEqual(impact['members'], [])

    def test_impact_for_system_role_is_blocked(self):
        system = Role.objects.create(name='Core', is_system_role=True)
        impact = self._impact(system)
        self.assertFalse(impact['can_delete'])
        self.assertEqual(impact['blocked_reason'], 'System roles cannot be deleted')

    def test_impact_404(self):
        response = self.client.get(f'{BASE}999999/delete-impact/')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_impact_is_a_constant_number_of_queries(self):
        for index in range(20):
            UserRole.objects.create(user=_employee(f'RMX{index:02d}', 'Extra')).role.set([self.role])

        with CaptureQueriesContext(connection) as queries:
            impact = self._impact()
        self.assertEqual(impact['members_count'], 22)
        self.assertLessEqual(len(queries.captured_queries), 12)

    def test_delete_answers_200_with_a_summary(self):
        response = self.client.delete(f'{BASE}{self.role.pk}/delete/')

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        body = response.json()
        self.assertTrue(body['success'])
        self.assertIn('HR Officer', body['message'])
        self.assertEqual(body['data']['role'], {'id': self.role.pk, 'name': 'HR Officer'})
        self.assertEqual(body['data']['members_unassigned'], 3)
        self.assertEqual(body['data']['members_affected'], 2)
        self.assertEqual(body['data']['permissions_removed'], 3)
        self.assertFalse(Role.objects.filter(pk=self.role.pk).exists())
        # The other role and the people are untouched.
        self.assertTrue(Role.objects.filter(pk=self.other_role.pk).exists())
        self.assertTrue(HRMUser.objects.filter(username='RM001').exists())

    def test_delete_system_role_is_refused(self):
        system = Role.objects.create(name='Core', is_system_role=True)
        response = self.client.delete(f'{BASE}{system.pk}/delete/')

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(response.json()['error'], 'System roles cannot be deleted')
        self.assertEqual(response.json()['code'], 'system_role')
        self.assertTrue(Role.objects.filter(pk=system.pk).exists())

    def test_delete_missing_role(self):
        response = self.client.delete(f'{BASE}999999/delete/')
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(response.json()['error'], 'Role not found')


@override_settings(CACHES=LOCMEM)
class DataScopeTests(TestCase):
    """The Data Scope tab: its option list, and assigning / removing scope."""

    SP = '/api/service_permission/'

    def setUp(self):
        from business_company.models import Company, CompanyLocation

        self.client = APIClient()
        self.client.force_authenticate(
            HRMUser.objects.create_superuser(username='scope-root', email='r@e.com', password='x'))

        self.companies = [Company.objects.create(name=f'Scope Co {i}') for i in range(3)]
        self.locations = [
            CompanyLocation.objects.create(
                company=company, name=f'Site {index}', address_line1='x', city='Dhaka')
            for index, company in enumerate(self.companies)
        ]
        self.role = Role.objects.create(name='Scoped Role')
        self.user = _employee('SC001', 'Scoped')

    def test_scope_options_lists_everything_without_a_company_id(self):
        with CaptureQueriesContext(connection) as queries:
            response = self.client.get(self.SP + 'permission/scope-options/')

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        data = response.json()
        self.assertEqual({c['name'] for c in data['companies']}, {'Scope Co 0', 'Scope Co 1', 'Scope Co 2'})
        self.assertEqual(len(data['locations']), 3)
        location = next(l for l in data['locations'] if l['id'] == self.locations[1].pk)
        self.assertEqual(location['company_id'], self.companies[1].pk)
        self.assertEqual(location['company_name'], 'Scope Co 1')
        self.assertLessEqual(len(queries.captured_queries), 3)

    def _role_scope(self):
        rows = self.client.get(f'{self.SP}role-extended-permission/by-role/{self.role.pk}/').json()
        return (
            sorted(c for row in rows for c in row['companies']),
            sorted(l for row in rows for l in row['locations']),
        )

    def test_role_scope_round_trip_with_string_ids(self):
        # The browser sends ids as strings, sometimes repeated.
        ids = [str(self.companies[0].pk), str(self.companies[1].pk), str(self.companies[0].pk)]
        response = self.client.post(self.SP + 'role-extended-permission/assign/', {
            'role_id': self.role.pk, 'company_ids': ids, 'location_ids': [str(self.locations[0].pk)],
        }, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        self.assertEqual(self._role_scope(), (
            sorted([self.companies[0].pk, self.companies[1].pk]), [self.locations[0].pk],
        ))

        response = self.client.post(self.SP + 'role-extended-permission/remove/', {
            'role_id': self.role.pk, 'company_ids': [str(self.companies[1].pk)], 'location_ids': [],
        }, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        self.assertEqual(self._role_scope(), ([self.companies[0].pk], [self.locations[0].pk]))

    def test_unknown_company_is_named_exactly(self):
        response = self.client.post(self.SP + 'role-extended-permission/assign/', {
            'role_id': self.role.pk, 'company_ids': [str(self.companies[0].pk), '999999'], 'location_ids': [],
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.json()['error'], 'Invalid companies')
        # Only the id that really is missing, not every id that was sent.
        self.assertEqual(response.json()['details'], 'Company IDs not found: [999999]')

    def test_non_numeric_id_is_a_400_not_a_500(self):
        response = self.client.post(self.SP + 'role-extended-permission/assign/', {
            'role_id': self.role.pk, 'company_ids': ['[object Object]'], 'location_ids': [],
        }, format='json')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('company_ids', response.json()['error'])

    def test_assign_reuses_an_inactive_or_duplicate_row(self):
        from manage_permissions.models import RoleExtentededPermission

        RoleExtentededPermission.objects.create(role=self.role, is_active=False)
        RoleExtentededPermission.objects.create(role=self.role, is_active=False)

        response = self.client.post(self.SP + 'role-extended-permission/assign/', {
            'role_id': self.role.pk, 'company_ids': [self.companies[2].pk], 'location_ids': [],
        }, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
        self.assertEqual(self._role_scope()[0], [self.companies[2].pk])

    def test_user_scope_round_trip(self):
        response = self.client.post(self.SP + 'user-extended-permission/assign/', {
            'user_id': 'SC001',
            'company_ids': [str(self.companies[0].pk)],
            'location_ids': [str(self.locations[0].pk), str(self.locations[1].pk)],
        }, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)

        rows = self.client.get(self.SP + 'user-extended-permission/by-user/SC001/').json()
        rows = rows if isinstance(rows, list) else rows.get('results', [rows])
        self.assertEqual(sorted(l for row in rows for l in row['locations']),
                         sorted([self.locations[0].pk, self.locations[1].pk]))

        response = self.client.post(self.SP + 'user-extended-permission/remove/', {
            'user_id': 'SC001', 'company_ids': [], 'location_ids': [str(self.locations[1].pk)],
        }, format='json')
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.content)
