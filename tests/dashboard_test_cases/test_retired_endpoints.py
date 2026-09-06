"""
The retired dashboard endpoints.

Seven routes that used to serve the two legacy dashboard pages now answer 410.
The pages are gone, and this pins the fact that removing a page does **not**
close an endpoint — two of these were live disclosures right up until the route
was retired, reachable by anyone who could call them directly:

``hr-dashboard/attendace-analytics/``
    Built ``AttendanceRecord.objects.filter(date__gte=, date__lte=)`` — the
    whole table — and narrowed it only when the *caller* supplied ``company_id``
    or ``location_id``, neither of which was ever checked against the caller's
    grant. Omit them and you received every company's attendance; supply
    somebody else's and you received theirs.

``employee-dashboard/employee-calendar/``
    When it could not resolve the caller it fell through to
    ``EmployeeBasicInformation.objects.filter(employee_status='Active').first()``
    and returned that employee's leave, salary payments and loan repayments.
    Reachable by any authenticated user with no employee profile, because
    ``analytics`` is a public feature that needs no grant.

410 rather than 404 so a stale client is told the resource is deliberately gone
and where its replacement lives, and rather than deletion so that answer is
actually given. `ReplacementTest` checks the successors are real routes — a
``Link`` header pointing at nothing would be worse than none at all.
"""
from django.urls import resolve

from dashboard.core import features as F

from .test_workspace_foundation import WorkspaceTestBase

HR = '/api/dashboard/hr-dashboard/'
ME = '/api/dashboard/employee-dashboard/'

#: `path -> (feature, action)` needed to reach it. The gate is unchanged: a 410
#: is still only shown to somebody entitled to ask.
RETIRED = {
    f'{HR}employees-on-leave/': (F.HR_DASHBOARD, F.VIEW),
    f'{HR}holidays-list/': (F.HR_DASHBOARD, F.VIEW),
    # The url_path typo is deliberate and preserved: a stale client asking for
    # the misspelled route must reach the 410, not a 404.
    f'{HR}attendace-analytics/': (F.HR_DASHBOARD, F.VIEW),
    f'{HR}pending-requests/': (F.HR_DASHBOARD, F.VIEW),
    f'{ME}employee-hierarchy-tree/': (F.ANALYTICS, F.VIEW),
    f'{ME}employee-calendar/': (F.ANALYTICS, F.VIEW),
    f'{ME}employee-summary-stats/': (F.ANALYTICS, F.VIEW),
}


class RetiredEndpointTest(WorkspaceTestBase):

    def setUp(self):
        super().setUp()
        self.grant(self.alice, (F.HR_DASHBOARD, F.VIEW), (F.ANALYTICS, F.VIEW))

    def test_every_retired_route_answers_gone(self):
        for path in RETIRED:
            with self.subTest(path=path):
                response = self.api(self.alice).get(path)
                self.assertEqual(response.status_code, 410, response.data)

    def test_the_answer_names_its_successor(self):
        for path in RETIRED:
            with self.subTest(path=path):
                response = self.api(self.alice).get(path)
                self.assertEqual(response.data['code'], 'endpoint_gone')
                self.assertTrue(response.data['successor'].startswith('/api/'))
                self.assertIn('rel="successor-version"', response['Link'])
                self.assertEqual(response['Deprecation'], 'true')

    def test_no_data_comes_back(self):
        """
        The point of retiring rather than deprecating. A body carrying rows
        would still be a disclosure however loudly the headers said otherwise.
        """
        leaky = (f'{HR}attendace-analytics/', f'{ME}employee-calendar/')
        for path in leaky:
            with self.subTest(path=path):
                response = self.api(self.alice).get(path)
                self.assertEqual(set(response.data),
                                 {'error', 'code', 'successor', 'detail'})

    def test_the_gate_is_still_in_front(self):
        """
        A caller without the feature is refused before being told anything at
        all -- including that the endpoint used to exist.
        """
        stranger = self.user('stranger', self.employee(self.beta, self.beta_hq))
        for path in (f'{HR}pending-requests/', f'{HR}attendace-analytics/'):
            with self.subTest(path=path):
                self.assertEqual(self.api(stranger).get(path).status_code, 403)


class ReplacementTest(WorkspaceTestBase):
    """Every successor named in a 410 has to be a route that exists."""

    def setUp(self):
        super().setUp()
        self.grant(self.alice, (F.HR_DASHBOARD, F.VIEW), (F.ANALYTICS, F.VIEW))

    def test_each_successor_resolves(self):
        for path in RETIRED:
            successor = self.api(self.alice).get(path).data['successor']
            with self.subTest(path=path, successor=successor):
                # Raises Resolver404 if the successor was renamed or never
                # existed, which is the failure a Link header cannot show.
                self.assertIsNotNone(resolve(successor))
