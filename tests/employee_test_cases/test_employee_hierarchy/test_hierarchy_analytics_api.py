"""Analytics and the integrity report."""

from rest_framework import status

from tests.employee_test_cases.test_employee_hierarchy.hierarchy_test_base import HierarchyAPITestBase


class HierarchyAnalyticsTest(HierarchyAPITestBase):

    def test_counts_reporting_lines_employees_and_managers(self):
        response = self.client.get(self.scoped('analytics/'))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['total_reporting_lines'], 3)
        self.assertEqual(response.data['total_employees'], 3)
        self.assertEqual(response.data['total_managers'], 2)

    def test_span_of_control(self):
        response = self.client.get(self.scoped('analytics/'))

        self.assertEqual(response.data['max_span_of_control'], 2)   # the CEO's two reports
        self.assertEqual(response.data['min_span_of_control'], 1)
        self.assertEqual(response.data['average_span_of_control'], 1.5)

    def test_level_distribution(self):
        self._line(self.engineer, self.ceo, level=2)

        response = self.client.get(self.scoped('analytics/'))
        levels = {int(level): count for level, count in response.data['hierarchy_levels'].items()}

        self.assertEqual(levels, {1: 3, 2: 1})
        self.assertEqual(response.data['max_hierarchy_level'], 2)

    def test_counts_primary_and_secondary_lines(self):
        self._line(self.engineer, self.ceo, level=2, primary=False)

        response = self.client.get(self.scoped('analytics/'))

        self.assertEqual(response.data['primary_lines'], 3)
        self.assertEqual(response.data['secondary_lines'], 1)

    def test_counts_employees_with_no_reporting_line(self):
        """The CEO has no line of their own, and neither does a brand-new joiner."""
        self._employee('EMP010', 'Fay', 'New')

        response = self.client.get(self.scoped('analytics/'))

        self.assertEqual(response.data['employees_without_any_reporting_line'], 2)

    def test_top_managers_are_ranked(self):
        response = self.client.get(self.scoped('analytics/'))
        top = response.data['managers_with_most_subordinates'][0]

        self.assertEqual(top['manager__employee_id'], 'EMP001')
        self.assertEqual(top['subordinate_count'], 2)

    def test_another_companys_lines_are_not_counted(self):
        """
        The endpoint this replaces aggregated over every company in the database
        and presented the result as the caller's own organisation.
        """
        rival_manager = self._employee(
            'RIV002', 'Gus', 'RivalBoss', company=self.other_company,
        )
        self._line(self.rival_employee, rival_manager, level=1)

        response = self.client.get(self.scoped('analytics/'))

        self.assertEqual(response.data['total_reporting_lines'], 3)

    def test_inactive_lines_are_excluded(self):
        self.analyst_line.is_active = False
        self.analyst_line.is_primary = False
        self.analyst_line.save()

        response = self.client.get(self.scoped('analytics/'))

        self.assertEqual(response.data['total_reporting_lines'], 2)


class HierarchyIntegrityTest(HierarchyAPITestBase):
    """
    Each section is paged (`{count, page, page_size, total_pages, results}`),
    because these lists scale with headcount rather than with the size of the
    problem -- a company that has never set up reporting lines produces one row
    per employee.
    """

    UNMANAGED = 'employees_without_reporting_line'

    def test_a_clean_hierarchy_reports_only_the_unmanaged_ceo(self):
        response = self.client.get(self.scoped('integrity/'))

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['duplicate_active_levels']['count'], 0)
        self.assertEqual(response.data['self_reporting']['count'], 0)
        self.assertEqual(response.data['cycles'], [])
        self.assertEqual(
            [row['employee_id'] for row in response.data[self.UNMANAGED]['results']],
            ['EMP001'],
        )

    def test_every_section_carries_pagination_metadata(self):
        response = self.client.get(self.scoped('integrity/'))

        for key in ('duplicate_active_levels', 'self_reporting',
                    'managers_without_reporting_lines', self.UNMANAGED,
                    'lines_managed_by_inactive_employees'):
            with self.subTest(section=key):
                section = response.data[key]
                for field in ('count', 'page', 'page_size', 'total_pages', 'results'):
                    self.assertIn(field, section)

    def test_reports_a_manager_with_no_reporting_line_of_their_own(self):
        response = self.client.get(self.scoped('integrity/'))
        flagged = {
            row['manager_id']
            for row in response.data['managers_without_reporting_lines']['results']
        }

        self.assertEqual(flagged, {'EMP001'})

    def test_reports_lines_managed_by_an_inactive_employee(self):
        self.lead.employee_status = 'Resigned'
        self.lead.save()

        response = self.client.get(self.scoped('integrity/'))
        flagged = response.data['lines_managed_by_inactive_employees']['results']

        self.assertEqual([row['manager_id'] for row in flagged], ['EMP002'])
        self.assertEqual(flagged[0]['manager_status'], 'Resigned')

    def test_reports_employees_with_no_reporting_line(self):
        self._employee('EMP010', 'Fay', 'New')

        response = self.client.get(self.scoped('integrity/'))
        unmanaged = {row['employee_id'] for row in response.data[self.UNMANAGED]['results']}

        self.assertEqual(unmanaged, {'EMP001', 'EMP010'})

    def test_a_large_section_is_paged_rather_than_returned_whole(self):
        for index in range(25):
            self._employee(f'BULK{index:03d}', 'Bulk', str(index))

        response = self.client.get(self.scoped('integrity/'))
        section = response.data[self.UNMANAGED]

        self.assertEqual(section['count'], 26)         # 25 new + the CEO
        self.assertEqual(len(section['results']), 10)  # default page size
        self.assertEqual(section['total_pages'], 3)
        self.assertEqual(section['page'], 1)

    def test_paging_walks_the_whole_section_without_gaps_or_repeats(self):
        for index in range(25):
            self._employee(f'BULK{index:03d}', 'Bulk', str(index))

        seen = []
        for page in (1, 2, 3):
            response = self.client.get(
                self.scoped('integrity/', **{f'{self.UNMANAGED}_page': page}),
            )
            seen.extend(row['employee_id'] for row in response.data[self.UNMANAGED]['results'])

        self.assertEqual(len(seen), 26)
        self.assertEqual(len(set(seen)), 26)

    def test_page_size_is_configurable_and_capped(self):
        for index in range(25):
            self._employee(f'BULK{index:03d}', 'Bulk', str(index))

        sized = self.client.get(self.scoped('integrity/', issue_page_size=5))
        self.assertEqual(len(sized.data[self.UNMANAGED]['results']), 5)

        capped = self.client.get(self.scoped('integrity/', issue_page_size=99999))
        self.assertEqual(capped.data[self.UNMANAGED]['page_size'], 100)

    def test_a_page_past_the_end_returns_the_last_page(self):
        """Fixing rows shrinks a section; the reader must not be stranded."""
        response = self.client.get(
            self.scoped('integrity/', **{f'{self.UNMANAGED}_page': 99}),
        )
        section = response.data[self.UNMANAGED]

        self.assertEqual(section['page'], 1)
        self.assertEqual(len(section['results']), 1)

    def test_a_bad_page_value_falls_back_to_the_first_page(self):
        response = self.client.get(
            self.scoped('integrity/', **{f'{self.UNMANAGED}_page': 'abc'}),
        )

        self.assertEqual(response.data[self.UNMANAGED]['page'], 1)

    def test_sections_page_independently(self):
        """
        The UI is an accordion: paging one open section must not disturb another,
        which is why each has its own page parameter.
        """
        for index in range(25):
            self._employee(f'BULK{index:03d}', 'Bulk', str(index))

        response = self.client.get(
            self.scoped('integrity/', **{f'{self.UNMANAGED}_page': 2}),
        )

        self.assertEqual(response.data[self.UNMANAGED]['page'], 2)
        self.assertEqual(response.data['managers_without_reporting_lines']['page'], 1)

    def test_the_issue_count_is_the_total_not_the_page(self):
        """
        The badge has to describe the problem. With 26 unassigned employees and a
        10-row page, a count taken from `len(results)` would read "10 issues".
        """
        for index in range(25):
            self._employee(f'BULK{index:03d}', 'Bulk', str(index))

        response = self.client.get(self.scoped('integrity/'))
        data = response.data

        expected = sum(
            data[key]['count'] for key in (
                'duplicate_active_levels', 'self_reporting',
                'managers_without_reporting_lines', self.UNMANAGED,
                'lines_managed_by_inactive_employees',
            )
        ) + len(data['cycles'])

        self.assertEqual(data['issue_count'], expected)
        self.assertGreater(data['issue_count'], len(data[self.UNMANAGED]['results']))

    def test_another_companys_problems_are_not_reported(self):
        self._employee('RIV002', 'Gus', 'Stray', company=self.other_company)

        response = self.client.get(self.scoped('integrity/'))
        unmanaged = {row['employee_id'] for row in response.data[self.UNMANAGED]['results']}

        self.assertNotIn('RIV002', unmanaged)
