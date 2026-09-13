"""CRUD, filtering and validation for the reporting-hierarchy endpoints."""

from rest_framework import status

from business_company.models import CompanyDepartment
from employee.models import EmployeeReportingHierarchy
from manage_permissions.models import UserExtentededPermission
from tests.employee_test_cases.test_employee_hierarchy.hierarchy_test_base import HierarchyAPITestBase


class HierarchyUtilsEndpointTest(HierarchyAPITestBase):

    def test_static_utils_returns_the_companies_the_user_may_act_on(self):
        response = self.client.get(self.url('utils/?static=true'))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('companies', response.data)
        self.assertEqual(
            [company['name'] for company in response.data['companies']], ['Acme Industries'],
        )

    def test_scoped_utils_returns_the_pickers_the_filter_bar_needs(self):
        response = self.client.get(self.scoped('utils/'))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        for key in ('locations', 'departments', 'designations', 'employees', 'hierarchy_levels'):
            self.assertIn(key, response.data)
        self.assertEqual(response.data['hierarchy_levels'], [1])

    def test_utils_requires_a_company(self):
        response = self.client.get(self.url('utils/'))

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class HierarchyListEndpointTest(HierarchyAPITestBase):

    def test_lists_only_the_requested_company(self):
        self._line(self.rival_employee, None, level=1)

        response = self.client.get(self.scoped('fetch-all/'))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        returned = {row['employee'] for row in response.data['results']}
        self.assertEqual(returned, {'EMP002', 'EMP003', 'EMP004'})
        self.assertNotIn('RIV001', returned)

    def test_requires_a_company(self):
        response = self.client.get(self.url('fetch-all/'))

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('Company ID is required', str(response.data['error']))

    def test_response_is_paginated(self):
        response = self.client.get(self.scoped('fetch-all/'))

        for key in ('count', 'total_pages', 'current_page', 'page_size', 'results'):
            self.assertIn(key, response.data)

    def test_filters_by_department(self):
        response = self.client.get(self.scoped('fetch-all/', department_id=self.other_department.id))

        self.assertEqual(
            [row['employee'] for row in response.data['results']], ['EMP004'],
        )

    def test_filters_by_hierarchy_level(self):
        self._line(self.engineer, self.ceo, level=2)

        response = self.client.get(self.scoped('fetch-all/', hierarchy_level=2))

        self.assertEqual([row['employee'] for row in response.data['results']], ['EMP003'])

    def test_filters_by_active_flag(self):
        self.analyst_line.is_active = False
        self.analyst_line.is_primary = False
        self.analyst_line.save()

        active = self.client.get(self.scoped('fetch-all/', is_active='true'))
        inactive = self.client.get(self.scoped('fetch-all/', is_active='false'))

        self.assertEqual({row['employee'] for row in active.data['results']}, {'EMP002', 'EMP003'})
        self.assertEqual([row['employee'] for row in inactive.data['results']], ['EMP004'])

    def test_filters_by_primary_flag(self):
        self._line(self.engineer, self.ceo, level=2, primary=False)

        response = self.client.get(self.scoped('fetch-all/', is_primary='false'))

        self.assertEqual([row['employee'] for row in response.data['results']], ['EMP003'])

    def test_filters_by_manager(self):
        response = self.client.get(self.scoped('fetch-all/', manager_id='EMP001'))

        self.assertEqual(
            {row['employee'] for row in response.data['results']}, {'EMP002', 'EMP004'},
        )

    def test_searches_across_employee_and_manager(self):
        by_employee = self.client.get(self.scoped('fetch-all/', search='Engineer'))
        by_manager = self.client.get(self.scoped('fetch-all/', search='Chief'))

        self.assertEqual([row['employee'] for row in by_employee.data['results']], ['EMP003'])
        self.assertEqual(
            {row['employee'] for row in by_manager.data['results']}, {'EMP002', 'EMP004'},
        )

    def test_rows_carry_the_names_the_table_renders(self):
        response = self.client.get(self.scoped('fetch-all/', employee_id='EMP003'))
        row = response.data['results'][0]

        self.assertEqual(row['employee_full_name'], self.engineer.employee_full_name())
        self.assertEqual(row['manager_full_name'], self.lead.employee_full_name())
        self.assertEqual(row['employee_designation'], 'Engineer')
        self.assertEqual(row['manager_designation'], 'Engineering Lead')
        self.assertEqual(row['department_name'], 'Engineering')


class HierarchyMultiValueFilterTest(HierarchyAPITestBase):
    """
    The filter bar is multi-select, so every id filter arrives comma-separated:
    `?location_id=20,19,1`. Each of these previously went into an equality lookup,
    which raised on the integer columns and silently matched nothing on the char
    ones -- selecting a second plant emptied the list instead of widening it.
    """

    def setUp(self):
        super().setUp()
        # A third department and a second location, so a two-value filter can be
        # distinguished from both "one value" and "no filter at all".
        self.third_department = CompanyDepartment.objects.create(
            company=self.company, name='Logistics',
        )
        self.storekeeper = self._employee(
            'EMP005', 'Eli', 'Store', department=self.third_department,
            designation=self.designation, location=self.other_location,
        )
        self._line(self.storekeeper, self.ceo, level=1, primary=True)

        # The pickers are bounded by the locations the user may see, which for a
        # plain employee is only their own. A multi-location filter is only
        # meaningful for someone granted several -- which is the case that fails
        # in production, so the fixture has to reproduce it.
        extended = UserExtentededPermission.objects.create(user=self.user, is_active=True)
        extended.companies.set([self.company])
        extended.locations.set([self.location, self.other_location])

    def _employees(self, **params):
        response = self.client.get(self.scoped('fetch-all/', **params))
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        return {row['employee'] for row in response.data['results']}

    def test_filters_by_several_departments(self):
        returned = self._employees(
            department_id=f'{self.other_department.id},{self.third_department.id}',
        )

        self.assertEqual(returned, {'EMP004', 'EMP005'})

    def test_filters_by_several_locations(self):
        returned = self._employees(
            location_id=f'{self.location.id},{self.other_location.id}',
        )

        self.assertEqual(returned, {'EMP002', 'EMP003', 'EMP004', 'EMP005'})

    def test_a_single_location_still_narrows(self):
        """The multi-value path must not have turned the filter into a no-op."""
        self.assertEqual(self._employees(location_id=self.other_location.id), {'EMP005'})

    def test_filters_by_several_designations(self):
        returned = self._employees(
            designation_id=f'{self.designation.id},{self.lead_designation.id}',
        )

        self.assertEqual(returned, {'EMP002', 'EMP003', 'EMP004', 'EMP005'})

    def test_filters_by_several_employees(self):
        self.assertEqual(self._employees(employee_id='EMP003,EMP005'), {'EMP003', 'EMP005'})

    def test_filters_by_several_hierarchy_levels(self):
        self._line(self.engineer, self.ceo, level=2)
        self._line(self.storekeeper, self.lead, level=3)

        self.assertEqual(self._employees(hierarchy_level='2,3'), {'EMP003', 'EMP005'})

    def test_a_blank_multi_value_filter_is_not_a_filter(self):
        """`?location_id=,,` must list everything, not nothing."""
        self.assertEqual(
            self._employees(location_id=',,'),
            {'EMP002', 'EMP003', 'EMP004', 'EMP005'},
        )

    def test_utils_pickers_accept_several_locations(self):
        response = self.client.get(
            self.scoped('utils/', location_id=f'{self.location.id},{self.other_location.id}'),
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        # The employee picker must widen to cover both plants rather than 400 on
        # the comma -- this is the request the filter bar sends once a second
        # location is ticked.
        self.assertEqual(
            {row['employee_id'] for row in response.data['employees']['results']},
            {'EMP001', 'EMP002', 'EMP003', 'EMP004', 'EMP005'},
        )

    def test_utils_employee_picker_narrows_to_one_location(self):
        response = self.client.get(self.scoped('utils/', location_id=self.other_location.id))

        self.assertEqual(
            {row['employee_id'] for row in response.data['employees']['results']}, {'EMP005'},
        )

    def test_graph_accepts_several_locations(self):
        response = self.client.get(
            self.scoped('graph/', location_id=f'{self.location.id},{self.other_location.id}'),
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(
            {node['id'] for node in response.data['nodes']},
            {'EMP001', 'EMP002', 'EMP003', 'EMP004', 'EMP005'},
        )
        self.assertEqual(
            response.data['scope']['location_id'],
            [str(self.location.id), str(self.other_location.id)],
        )

    def test_graph_accepts_several_departments(self):
        response = self.client.get(
            self.scoped(
                'graph/',
                department_id=f'{self.other_department.id},{self.third_department.id}',
            ),
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        # The two filtered reports, plus their manager -- drawn even though the CEO
        # sits outside the slice, so the lines do not dangle.
        self.assertEqual(
            {node['id'] for node in response.data['nodes']}, {'EMP001', 'EMP004', 'EMP005'},
        )
        self.assertEqual(response.data['scope']['type'], 'department')

    def test_graph_narrows_to_one_department(self):
        response = self.client.get(self.scoped('graph/', department_id=self.third_department.id))

        self.assertEqual(
            {node['id'] for node in response.data['nodes']}, {'EMP001', 'EMP005'},
        )


class HierarchyDetailEndpointTest(HierarchyAPITestBase):

    def test_fetches_a_single_line(self):
        response = self.client.get(self.url(f'{self.engineer_line.id}/fetch/'))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['employee'], 'EMP003')
        self.assertEqual(response.data['manager'], 'EMP002')

    def test_fetch_by_employee_returns_every_line_in_level_order(self):
        self._line(self.engineer, self.ceo, level=3)
        self._line(self.engineer, self.analyst, level=2)

        response = self.client.get(self.scoped('fetch-by-employee/', employee_id='EMP003'))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual([row['hierarchy_level'] for row in response.data], [1, 2, 3])
        self.assertEqual([row['manager'] for row in response.data], ['EMP002', 'EMP004', 'EMP001'])

    def test_fetch_by_employee_without_an_id_is_a_400_not_a_500(self):
        """
        The endpoint this replaces looked the employee up BEFORE checking the
        parameter was present, so a missing employee_id raised inside the view and
        surfaced as a 500.
        """
        response = self.client.get(self.scoped('fetch-by-employee/'))

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('employee_id is required', str(response.data['error']))

    def test_fetch_subordinates_returns_direct_reports_only(self):
        response = self.client.get(self.scoped('fetch-subordinates/', manager_id='EMP001'))

        self.assertEqual({row['employee'] for row in response.data}, {'EMP002', 'EMP004'})
        self.assertNotIn('EMP003', {row['employee'] for row in response.data})

    def test_employees_by_level_groups_correctly(self):
        self._line(self.engineer, self.ceo, level=2)

        response = self.client.get(self.scoped('employees-by-level/'))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        grouped = {int(level): rows for level, rows in response.data.items()}
        self.assertEqual(sorted(grouped), [1, 2])
        self.assertEqual({row['employee_id'] for row in grouped[1]}, {'EMP002', 'EMP003', 'EMP004'})
        self.assertEqual([row['employee_id'] for row in grouped[2]], ['EMP003'])

    def test_employees_by_level_filters_to_one_level(self):
        self._line(self.engineer, self.ceo, level=2)

        response = self.client.get(self.scoped('employees-by-level/', level=2))

        grouped = {int(level): rows for level, rows in response.data.items()}
        self.assertEqual(sorted(grouped), [2])


class HierarchyCreateTest(HierarchyAPITestBase):

    def _payload(self, **overrides):
        payload = {
            'employee': 'EMP003',
            'manager': 'EMP001',
            'hierarchy_level': 2,
            'is_active': True,
        }
        payload.update(overrides)
        return payload

    def test_creates_a_reporting_line(self):
        response = self.client.post(self.url('create/'), self._payload(), format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        line = EmployeeReportingHierarchy.objects.get(
            employee=self.engineer, hierarchy_level=2,
        )
        self.assertEqual(line.manager, self.ceo)

    def test_denormalised_company_is_set_from_the_employee(self):
        self.client.post(self.url('create/'), self._payload(), format='json')

        line = EmployeeReportingHierarchy.objects.get(employee=self.engineer, hierarchy_level=2)
        self.assertEqual(line.company, self.company)

    def test_rejects_self_reporting(self):
        response = self.client.post(
            self.url('create/'), self._payload(employee='EMP003', manager='EMP003'), format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('cannot report to themselves', str(response.data['error']))

    def test_rejects_a_duplicate_level(self):
        response = self.client.post(
            self.url('create/'), self._payload(hierarchy_level=1), format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('already has a reporting line at level 1', str(response.data['error']))

    def test_rejects_a_duplicate_manager_at_another_level(self):
        response = self.client.post(
            self.url('create/'), self._payload(manager='EMP002', hierarchy_level=5), format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('already reports to', str(response.data['error']))

    def test_rejects_a_cycle(self):
        """EMP001 -> EMP002 -> EMP003 exists; making EMP001 report to EMP003 closes it."""
        response = self.client.post(
            self.url('create/'),
            self._payload(employee='EMP001', manager='EMP003', hierarchy_level=1),
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('would create a loop', str(response.data['error']))

    def test_rejects_a_manager_from_another_company(self):
        response = self.client.post(
            self.url('create/'),
            self._payload(employee='EMP003', manager='RIV001', hierarchy_level=4),
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('different company', str(response.data['error']))

    def test_rejects_a_second_primary_line(self):
        response = self.client.post(
            self.url('create/'), self._payload(hierarchy_level=2, is_primary=True), format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('already has a primary line manager', str(response.data['error']))

    def test_rejects_a_level_below_one(self):
        response = self.client.post(
            self.url('create/'), self._payload(hierarchy_level=0), format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_rejects_reversed_effective_dates(self):
        response = self.client.post(
            self.url('create/'),
            self._payload(effective_from='2026-06-01', effective_to='2026-01-01'),
            format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('cannot be earlier', str(response.data['error']))


class HierarchyUpdateTest(HierarchyAPITestBase):

    def test_updates_a_reporting_line(self):
        response = self.client.patch(
            self.url(f'{self.engineer_line.id}/update/'),
            {'manager': 'EMP004'}, format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.engineer_line.refresh_from_db()
        self.assertEqual(self.engineer_line.manager, self.analyst)

    def test_a_partial_update_leaves_untouched_fields_alone(self):
        """PATCH with only `hierarchy_level` must not clear the manager."""
        response = self.client.patch(
            self.url(f'{self.engineer_line.id}/update/'),
            {'hierarchy_level': 4}, format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.engineer_line.refresh_from_db()
        self.assertEqual(self.engineer_line.hierarchy_level, 4)
        self.assertEqual(self.engineer_line.manager, self.lead)

    def test_updating_to_a_cycle_is_rejected(self):
        response = self.client.patch(
            self.url(f'{self.lead_line.id}/update/'),
            {'manager': 'EMP003'}, format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('would create a loop', str(response.data['error']))

    def test_a_line_can_keep_its_own_values_on_update(self):
        """
        Re-saving a record unchanged must not trip the duplicate checks against
        itself -- the clash query has to exclude the instance being edited.
        """
        response = self.client.patch(
            self.url(f'{self.engineer_line.id}/update/'),
            {'manager': 'EMP002', 'hierarchy_level': 1}, format='json',
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)


class HierarchyDeleteAndDeactivateTest(HierarchyAPITestBase):

    def test_deletes_a_reporting_line(self):
        response = self.client.delete(self.url(f'{self.analyst_line.id}/delete/'))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(
            EmployeeReportingHierarchy.objects.filter(id=self.analyst_line.id).exists()
        )

    def test_deactivates_a_reporting_line(self):
        response = self.client.post(self.url(f'{self.analyst_line.id}/deactivate/'))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.analyst_line.refresh_from_db()
        self.assertFalse(self.analyst_line.is_active)

    def test_deactivating_clears_primary_and_stamps_the_end_date(self):
        """
        A deactivated line is nobody's manager of record. Leaving `is_primary` set
        would also block the next primary assignment on a unique constraint whose
        cause the user cannot see.
        """
        self.client.post(self.url(f'{self.analyst_line.id}/deactivate/'))

        self.analyst_line.refresh_from_db()
        self.assertFalse(self.analyst_line.is_primary)
        self.assertIsNotNone(self.analyst_line.effective_to)

    def test_deactivating_frees_the_level_for_reuse(self):
        self.client.post(self.url(f'{self.analyst_line.id}/deactivate/'))

        response = self.client.post(self.url('create/'), {
            'employee': 'EMP004', 'manager': 'EMP002', 'hierarchy_level': 1, 'is_primary': True,
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    def test_deactivating_twice_is_rejected(self):
        self.client.post(self.url(f'{self.analyst_line.id}/deactivate/'))
        response = self.client.post(self.url(f'{self.analyst_line.id}/deactivate/'))

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('already inactive', str(response.data['error']))
