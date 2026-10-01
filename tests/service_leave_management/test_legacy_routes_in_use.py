"""
The legacy leave routes (service_leave_management/views.py) that are still called.

Everything else on the legacy routes has moved to the router viewsets and is covered
by test_leave_request_flow.py. These two are still read by the attendance
regularization request page; approvals/pending-approvals/ (read by the Nexora AI
leave approval tool) is covered by test_pending_approvals_turn.py.
"""
from django.utils import timezone

from service_leave_management.models import CompanyLeavePolicy, EmployeeLeaveBalance

from ..dashboard_test_cases.test_workspace_foundation import WorkspaceTestBase

POLICIES = '/api/service_leave_management/policies/fetch-all/'
BALANCES = '/api/service_leave_management/balances/fetch-all/'


class LegacyRoutesInUseTest(WorkspaceTestBase):

    def setUp(self):
        super().setUp()
        self.year = timezone.now().year
        self.casual = CompanyLeavePolicy.objects.create(company=self.alpha, leave_type='Casual Leave', leave_days_per_year=10)
        self.sick = CompanyLeavePolicy.objects.create(company=self.alpha, leave_type='Sick Leave', leave_days_per_year=14)
        CompanyLeavePolicy.objects.create(company=self.alpha, leave_type='Old Leave', is_active=False)
        CompanyLeavePolicy.objects.create(company=self.beta, leave_type='Beta Leave', leave_days_per_year=5)

        self.subject = self.employee(self.alpha, self.alpha_hq)
        self.clerk = self.user('clerk', self.employee(self.alpha, self.alpha_hq))
        self.grant(self.clerk, ('attendance-regularization-request', 'view'))
        self.client = self.api(self.clerk)

    def balance(self, policy, employee=None, year=None, used=0):
        return EmployeeLeaveBalance.objects.create(
            employee=employee or self.subject, leave_policy=policy, year=year or self.year, total_used_days=used,
        )

    def test_policies_lists_the_companys_active_policies(self):
        response = self.client.get(POLICIES, {'company_id': self.alpha.pk, 'employee_id': self.subject.employee_id})

        self.assertEqual(response.status_code, 200)
        self.assertEqual({row['leave_type'] for row in response.data}, {'Casual Leave', 'Sick Leave'})

    def test_policies_never_include_another_companys(self):
        response = self.client.get(POLICIES, {'company_id': self.beta.pk})

        self.assertEqual(response.data, [])

    def test_balances_for_one_employee_policy_and_year(self):
        self.balance(self.casual, used=3)
        self.balance(self.sick)
        self.balance(self.casual, year=self.year - 1)

        response = self.client.get(BALANCES, {
            'employee_id': self.subject.employee_id, 'policy_id': self.casual.pk, 'year': self.year,
        })

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(response.data[0]['total_used_days'], 3)

    def test_balances_are_scoped_to_the_users_companies(self):
        outsider = self.employee(self.beta, self.beta_hq)
        beta_policy = CompanyLeavePolicy.objects.get(company=self.beta)
        self.balance(beta_policy, employee=outsider)

        response = self.client.get(BALANCES, {'employee_id': outsider.employee_id})

        self.assertEqual(response.data, [])

    def test_without_permission_both_routes_are_refused(self):
        stranger = self.user('stranger', self.employee(self.alpha, self.alpha_hq))

        self.assertEqual(self.api(stranger).get(POLICIES).status_code, 403)
        self.assertEqual(self.api(stranger).get(BALANCES).status_code, 403)
