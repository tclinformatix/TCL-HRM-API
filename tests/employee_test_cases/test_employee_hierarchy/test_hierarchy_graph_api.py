"""
The `graph/` endpoint: company, department and per-employee scopes.

Includes the two things the previous tree builder got wrong -- an unguarded photo
URL that 500'd the whole response, and a per-node query pattern that made cost
grow with the size of the org chart.
"""

from rest_framework import status

from employee.models import EmployeeReportingHierarchy
from tests.employee_test_cases.test_employee_hierarchy.hierarchy_test_base import HierarchyAPITestBase


class HierarchyGraphScopeTest(HierarchyAPITestBase):

    def test_company_scope_returns_flat_nodes_and_edges(self):
        response = self.client.get(self.scoped('graph/'))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['scope']['type'], 'company')

        node_ids = {node['id'] for node in response.data['nodes']}
        self.assertEqual(node_ids, {'EMP001', 'EMP002', 'EMP003', 'EMP004'})

        edges = {(edge['source'], edge['target']) for edge in response.data['edges']}
        self.assertEqual(edges, {
            ('EMP001', 'EMP002'),
            ('EMP002', 'EMP003'),
            ('EMP001', 'EMP004'),
        })

    def test_edges_point_from_manager_to_report(self):
        """Direction is what the renderer draws; getting it backwards inverts the chart."""
        response = self.client.get(self.scoped('graph/'))
        edge = next(e for e in response.data['edges'] if e['target'] == 'EMP003')

        self.assertEqual(edge['source'], 'EMP002')
        self.assertEqual(edge['id'], 'EMP002->EMP003')

    def test_nodes_carry_depth_from_the_root(self):
        response = self.client.get(self.scoped('graph/'))
        depths = {node['id']: node['depth'] for node in response.data['nodes']}

        self.assertEqual(depths['EMP001'], 0)
        self.assertEqual(depths['EMP002'], 1)
        self.assertEqual(depths['EMP003'], 2)
        self.assertEqual(depths['EMP004'], 1)

    def test_nodes_carry_direct_and_total_report_counts(self):
        response = self.client.get(self.scoped('graph/'))
        counts = {
            node['id']: (node['direct_reports'], node['total_reports'])
            for node in response.data['nodes']
        }

        self.assertEqual(counts['EMP001'], (2, 3))   # lead + analyst, and the engineer below
        self.assertEqual(counts['EMP002'], (1, 1))
        self.assertEqual(counts['EMP003'], (0, 0))

    def test_stats_summarise_the_graph(self):
        response = self.client.get(self.scoped('graph/'))
        stats = response.data['stats']

        self.assertEqual(stats['node_count'], 4)
        self.assertEqual(stats['edge_count'], 3)
        self.assertEqual(stats['max_depth'], 2)
        self.assertEqual(stats['roots'], ['EMP001'])
        self.assertEqual(stats['primary_edges'], 3)

    def test_edges_report_whether_the_line_is_primary(self):
        self._line(self.engineer, self.analyst, level=2, primary=False)

        response = self.client.get(self.scoped('graph/'))
        secondary = next(
            e for e in response.data['edges'] if (e['source'], e['target']) == ('EMP004', 'EMP003')
        )

        self.assertFalse(secondary['is_primary'])
        self.assertEqual(secondary['hierarchy_level'], 2)

    def test_department_scope_narrows_the_graph(self):
        response = self.client.get(self.scoped('graph/', department_id=self.other_department.id))

        self.assertEqual(response.data['scope']['type'], 'department')
        node_ids = {node['id'] for node in response.data['nodes']}
        # The analyst, plus their manager: an edge that stops at the department
        # boundary would draw a line to nothing.
        self.assertEqual(node_ids, {'EMP004', 'EMP001'})

    def test_inactive_lines_are_excluded_by_default(self):
        self.analyst_line.is_active = False
        self.analyst_line.is_primary = False
        self.analyst_line.save()

        response = self.client.get(self.scoped('graph/'))

        self.assertNotIn('EMP004', {node['id'] for node in response.data['nodes']})

    def test_inactive_lines_can_be_included_on_request(self):
        self.analyst_line.is_active = False
        self.analyst_line.is_primary = False
        self.analyst_line.save()

        response = self.client.get(self.scoped('graph/', include_inactive='true'))

        self.assertIn('EMP004', {node['id'] for node in response.data['nodes']})


class HierarchyGraphEmployeeStatusTest(HierarchyAPITestBase):
    """
    An org chart shows who works here NOW.

    Two different things are called "inactive" around this model, and only one of
    them used to be filtered:

      * a deactivated reporting LINE (`is_active` on the row), and
      * a PERSON who has resigned, retired or been terminated
        (`employee_status`).

    The second was not filtered at all, so people who had left the company kept
    appearing in the chart indefinitely.
    """

    def test_a_resigned_employee_is_hidden_by_default(self):
        self.analyst.employee_status = 'Resigned'
        self.analyst.save()

        response = self.client.get(self.scoped('graph/'))

        self.assertNotIn('EMP004', {node['id'] for node in response.data['nodes']})

    def test_terminated_and_retired_employees_are_hidden_too(self):
        for status in ('Terminated', 'Retired', 'Inactive'):
            with self.subTest(status=status):
                self.analyst.employee_status = status
                self.analyst.save()

                response = self.client.get(self.scoped('graph/'))

                self.assertNotIn('EMP004', {node['id'] for node in response.data['nodes']})

    def test_an_employee_on_leave_is_still_shown(self):
        """
        'On Leave' is not 'gone'. Someone on maternity or sick leave still has a
        manager and still has reports escalating to them; removing them would tear
        a hole in the chart for a person who is coming back.
        """
        self.lead.employee_status = 'On Leave'
        self.lead.save()

        response = self.client.get(self.scoped('graph/'))

        self.assertIn('EMP002', {node['id'] for node in response.data['nodes']})

    def test_inactive_employees_appear_when_requested(self):
        self.analyst.employee_status = 'Resigned'
        self.analyst.save()

        response = self.client.get(self.scoped('graph/', include_inactive='true'))

        self.assertIn('EMP004', {node['id'] for node in response.data['nodes']})

    def test_a_departed_manager_is_dropped_but_their_report_stays(self):
        """
        The employee must NOT disappear along with their departed manager. Their
        line being vacant is exactly the thing that has to stay visible -- it is
        what the integrity report chases.
        """
        self.lead.employee_status = 'Resigned'
        self.lead.save()

        response = self.client.get(self.scoped('graph/'))
        node_ids = {node['id'] for node in response.data['nodes']}

        self.assertNotIn('EMP002', node_ids, 'The departed manager should be hidden')
        self.assertIn('EMP003', node_ids, 'Their report must remain on the chart')
        self.assertNotIn(
            ('EMP002', 'EMP003'),
            {(edge['source'], edge['target']) for edge in response.data['edges']},
        )

    def test_report_counts_exclude_departed_people(self):
        """
        Counts, depths and drawn edges must agree. A manager who is off the chart
        cannot still be counted as managing anyone.
        """
        self.engineer.employee_status = 'Resigned'
        self.engineer.save()

        response = self.client.get(self.scoped('graph/'))
        counts = {
            node['id']: (node['direct_reports'], node['total_reports'])
            for node in response.data['nodes']
        }

        self.assertEqual(counts['EMP002'], (0, 0))
        self.assertEqual(counts['EMP001'], (2, 2))

    def test_the_employee_ego_graph_hides_departed_people_too(self):
        self.engineer.employee_status = 'Resigned'
        self.engineer.save()

        response = self.client.get(self.scoped('graph/', employee_id='EMP002'))

        self.assertNotIn('EMP003', {node['id'] for node in response.data['nodes']})

    def test_the_ego_graph_shows_them_when_requested(self):
        self.engineer.employee_status = 'Resigned'
        self.engineer.save()

        response = self.client.get(
            self.scoped('graph/', employee_id='EMP002', include_inactive='true'),
        )

        self.assertIn('EMP003', {node['id'] for node in response.data['nodes']})

    def test_the_node_carries_the_status_so_the_chart_can_mute_it(self):
        self.analyst.employee_status = 'Resigned'
        self.analyst.save()

        response = self.client.get(self.scoped('graph/', include_inactive='true'))
        node = next(n for n in response.data['nodes'] if n['id'] == 'EMP004')

        self.assertEqual(node['status'], 'Resigned')

    def test_requires_a_company(self):
        response = self.client.get(self.url('graph/'))

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_another_company_is_refused(self):
        response = self.client.get(self.url(f'graph/?company_id={self.other_company.id}'))

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('permission', str(response.data['error']).lower())


class HierarchyGraphPhotoRegressionTest(HierarchyAPITestBase):
    """
    The builder this replaces read `employee_photo.url` with no null check in two
    of its three code paths, so ONE employee without a photo returned a 500 for the
    entire org chart. Every employee in this fixture is photoless, which is why
    every other test in this file is also a regression test for it -- these two
    just say so explicitly.
    """

    def test_a_company_graph_of_photoless_employees_succeeds(self):
        response = self.client.get(self.scoped('graph/'))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(all(node['photo'] is None for node in response.data['nodes']))

    def test_an_employee_graph_of_photoless_employees_succeeds(self):
        response = self.client.get(self.scoped('graph/', employee_id='EMP003'))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(all(node['photo'] is None for node in response.data['nodes']))


class HierarchyEmployeeGraphTest(HierarchyAPITestBase):

    def test_both_directions_include_managers_and_reports(self):
        response = self.client.get(self.scoped('graph/', employee_id='EMP002'))

        self.assertEqual(response.data['scope']['type'], 'employee')
        relations = {node['id']: node['relation'] for node in response.data['nodes']}

        self.assertEqual(relations['EMP002'], 'self')
        self.assertEqual(relations['EMP001'], 'manager')
        self.assertEqual(relations['EMP003'], 'report')

    def test_depth_is_signed_around_the_focus(self):
        response = self.client.get(self.scoped('graph/', employee_id='EMP002'))
        depths = {node['id']: node['depth'] for node in response.data['nodes']}

        self.assertEqual(depths['EMP002'], 0)
        self.assertEqual(depths['EMP001'], -1)
        self.assertEqual(depths['EMP003'], 1)

    def test_the_focus_node_is_flagged(self):
        response = self.client.get(self.scoped('graph/', employee_id='EMP002'))
        focus = [node['id'] for node in response.data['nodes'] if node['is_focus']]

        self.assertEqual(focus, ['EMP002'])

    def test_direction_up_returns_only_managers(self):
        response = self.client.get(self.scoped('graph/', employee_id='EMP003', direction='up'))

        self.assertEqual(
            {node['id'] for node in response.data['nodes']}, {'EMP003', 'EMP002', 'EMP001'},
        )

    def test_direction_down_returns_only_reports(self):
        response = self.client.get(self.scoped('graph/', employee_id='EMP001', direction='down'))

        self.assertEqual(
            {node['id'] for node in response.data['nodes']}, {'EMP001', 'EMP002', 'EMP003', 'EMP004'},
        )

    def test_depth_bounds_the_walk(self):
        response = self.client.get(
            self.scoped('graph/', employee_id='EMP001', direction='down', depth=1),
        )

        self.assertEqual(
            {node['id'] for node in response.data['nodes']}, {'EMP001', 'EMP002', 'EMP004'},
        )

    def test_a_multi_manager_employee_shows_every_manager(self):
        """
        The shape leave approvals depend on. A tree would have to pick one of these
        managers or duplicate the employee; a flat graph shows both.
        """
        self._line(self.engineer, self.analyst, level=2)

        response = self.client.get(self.scoped('graph/', employee_id='EMP003', direction='up'))
        managers = {
            edge['source'] for edge in response.data['edges'] if edge['target'] == 'EMP003'
        }

        self.assertEqual(managers, {'EMP002', 'EMP004'})

    def test_an_employee_with_no_reporting_line_returns_a_lone_node(self):
        loner = self._employee('EMP009', 'Fay', 'Loner')

        response = self.client.get(self.scoped('graph/', employee_id=loner.employee_id))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual([node['id'] for node in response.data['nodes']], ['EMP009'])
        self.assertEqual(response.data['edges'], [])

    def test_an_unknown_employee_returns_an_empty_graph(self):
        response = self.client.get(self.scoped('graph/', employee_id='NOPE'))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['nodes'], [])
        self.assertEqual(response.data['stats']['node_count'], 0)

    def test_an_invalid_direction_is_rejected(self):
        response = self.client.get(self.scoped('graph/', employee_id='EMP002', direction='sideways'))

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    def test_a_non_numeric_depth_is_rejected(self):
        response = self.client.get(self.scoped('graph/', employee_id='EMP002', depth='deep'))

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)


class HierarchyGraphQueryBudgetTest(HierarchyAPITestBase):
    """
    The builder this replaces recursed per node, issuing at least one query for
    every employee in the chart. These tests pin that cost is now flat: the same
    query count for a 4-person org and a 40-person one.
    """

    def _build_wide_org(self, count):
        for index in range(count):
            employee = self._employee(f'BULK{index:03d}', 'Bulk', str(index))
            self._line(employee, self.lead, level=1, primary=True)

    def _warm_permission_cache(self, url):
        """
        Take one un-measured request first.

        `@require_permission` is served from the cached effective-permission set
        (`manage_permissions/cache.py`), which is populated on first use. Without
        this, the FIRST measurement pays for building that set and the second
        does not, so the two counts differ by three for a reason that has nothing
        to do with org size -- the very thing these tests exist to isolate.
        """
        self.client.get(url)

    def test_company_graph_query_count_does_not_grow_with_the_org(self):
        self._warm_permission_cache(self.scoped('graph/'))
        small = self._count_queries(self.scoped('graph/'))

        self._build_wide_org(40)
        large = self._count_queries(self.scoped('graph/'))

        self.assertEqual(
            small, large,
            f'Query count grew from {small} to {large} when the org grew by 40 employees',
        )

    def test_employee_graph_query_count_does_not_grow_with_the_org(self):
        self._warm_permission_cache(self.scoped('graph/', employee_id='EMP001'))
        small = self._count_queries(self.scoped('graph/', employee_id='EMP001'))

        self._build_wide_org(40)
        large = self._count_queries(self.scoped('graph/', employee_id='EMP001'))

        self.assertEqual(small, large)

    def test_a_wide_org_still_returns_every_node(self):
        self._build_wide_org(40)

        response = self.client.get(self.scoped('graph/'))

        self.assertEqual(response.data['stats']['node_count'], 44)
        self.assertEqual(
            EmployeeReportingHierarchy.objects.filter(is_active=True).count(),
            response.data['stats']['edge_count'],
        )

    def _count_queries(self, url):
        from django.db import connection, reset_queries
        from django.test.utils import CaptureQueriesContext

        reset_queries()
        with CaptureQueriesContext(connection) as captured:
            response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        return len(captured)
