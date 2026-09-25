"""
The run page's charts: net pay by location with what has been paid, and salary bands.

The fixture: Head Office pays ADV001 48,500 and ADV004 nothing; Mirpur Site pays ADV002
92,500 and ADV003 38,900.
"""

from rest_framework import status

from service_payroll.models import PayrollRun
from service_payroll.utils.utils_payroll import run_insights as insights_module
from service_payroll.utils.utils_payroll.run_insights import run_insights

from .test_partial_disbursement import _PartialFixture


class RunInsightsTests(_PartialFixture):

    def test_locations_biggest_first_with_what_was_paid(self):
        self._pay(['ADV001'], {'ADV001': '8500'})
        rows = run_insights(self.run)['by_location']
        self.assertEqual(rows, [
            {'name': 'Mirpur Site Project', 'headcount': 2, 'net': '131400.00', 'paid': '0.00'},
            {'name': 'Head Office', 'headcount': 2, 'net': '48500.00', 'paid': '8500.00'},
        ])

    def test_the_tail_of_locations_is_folded_into_other(self):
        with self._top(1):
            rows = run_insights(self.run)['by_location']
        self.assertEqual([r['name'] for r in rows], ['Mirpur Site Project', 'Other (1)'])
        self.assertEqual(rows[1]['net'], '48500.00')

    def test_salary_bands_count_everyone_once(self):
        bands = run_insights(self.run)['salary_bands']
        self.assertEqual(sum(b['headcount'] for b in bands), 4)
        by_label = {b['label']: b['headcount'] for b in bands}
        self.assertEqual(by_label['< 15k'], 1)      # ADV004, nothing to pay
        self.assertEqual(by_label['30k–50k'], 2)    # ADV001, ADV003
        self.assertEqual(by_label['80k–120k'], 1)   # ADV002

    def test_the_run_detail_carries_them_and_a_draft_does_not(self):
        url = f'/api/service_payroll/payroll-runs/{self.run.pk}/detail/'
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(len(response.data['insights']['by_location']), 2)
        PayrollRun.objects.filter(pk=self.run.pk).update(status='DRAFT')
        self.assertIsNone(self.client.get(url).data['insights'])

    @staticmethod
    def _top(count):
        from unittest import mock
        return mock.patch.object(insights_module, 'TOP_LOCATIONS', count)
