"""
The Approval Center's HRM half.

What this pins, in the order it matters:

1. **You only see what is actually yours.** The endpoint this replaces,
   `HRDashboardViewSet.pending_requests`, applied no company or location
   scoping at all -- anyone holding an approve permission saw every pending
   request in every company.

2. **Parity with each model's own rule.** The queue must agree with
   `get_current_approval_layer_people` / `_can_user_act_now` in both
   directions: no row the model would refuse, and no row it would allow.

3. **The four workflows that must NOT be here.** `payroll_run`,
   `salary_advance`, `employee_loan` and `attendance_regularization_request`
   are ERP-bridge task types and arrive through ERP's half. Registering them
   here as well would double-count every one of them.

4. **Deep links are relative and point at the right record.** Four of the seven
   blocks in the old endpoint built their URL from a leaked loop variable, so
   they all pointed at the last leave approval.
"""
import datetime as dt

from django.test import TestCase

from dashboard.approvals.registry import WORKFLOWS
from dashboard.approvals.service import ApprovalCenterService
from service_leave_management.models import (
    CompanyLeavePolicy,
    CompanyLeaveSignatoryLayer,
    LeaveRequest,
    LeaveRequestApproval,
)

from .test_workspace_foundation import WorkspaceTestBase

F_HR_DASHBOARD = 'hr-dashboard'

SUMMARY = '/api/dashboard/approvals/summary/'
QUEUE = '/api/dashboard/approvals/queue/'


class ApprovalTestBase(WorkspaceTestBase):
    """Leave requests with real signatory layers, in Alpha and in Beta."""

    def setUp(self):
        super().setUp()
        self.approver = self.employee(self.alpha, self.alpha_hq)

    def leave_policy(self, company):
        return CompanyLeavePolicy.objects.create(
            company=company, leave_type=f'Annual-{company.pk}', leave_days_per_year=10,
        )

    def signatory_layer(self, policy, approvers, location, layer=1):
        """
        A signatory layer for one location.

        `location` is required, not optional: `LeaveRequest._create_approval_records`
        looks up layers by `signatory_location=<the employee's working location>`
        and raises when none match -- its `signatory_location__isnull=True`
        fallback is commented out in the model. A fixture with a location-less
        layer therefore cannot create a leave request at all.
        """
        signatory = CompanyLeaveSignatoryLayer.objects.create(
            company_leave_policy=policy, signatory_layer=layer,
            signatory_location=location,
        )
        signatory.signatories.set(approvers)
        return signatory

    def leave_request(self, employee, policy, days=2):
        """
        A leave request, with its approval rows created by the model.

        `LeaveRequest.save()` calls `_create_approval_records()`, so the
        approvals come from the same code path production uses. Building them by
        hand would let the fixtures drift from the layer and policy rules the
        gate under test consults.
        """
        start = dt.date(2026, 7, 6)
        return LeaveRequest.objects.create(
            employee=employee, leave_policy=policy,
            leave_start_date=start, leave_end_date=start + dt.timedelta(days=days - 1),
            leave_days=days, leave_reason='Test', status='Pending',
        )

    def approvals_for(self, request):
        return LeaveRequestApproval.objects.filter(leave_request=request)

    def leave_awaiting(self, approver, company, location):
        """A pending leave request in `company` that `approver` is a signatory on."""
        policy = self.leave_policy(company)
        self.signatory_layer(policy, [approver], location)
        subject = self.employee(company, location)
        return self.leave_request(subject, policy)


class RegisteredWorkflowsTest(TestCase):

    def test_exactly_the_six_hrm_native_workflows_are_registered(self):
        self.assertEqual(
            set(WORKFLOWS),
            {
                'leave_request', 'leave_encashment', 'employee_investment',
                'working_location_transfer', 'salary_increment', 'termination_approval',
            },
        )

    def test_erp_bridge_workflows_are_not_registered_here(self):
        """
        These four live in ERP's signatory engine and reach the Approval Center
        through ERP's half. A descriptor here would double-count them -- and
        `PayrollSignatoryApprovalLayer` has no remaining writer at all, so its
        block in the old endpoint was reading a table nothing fills.
        """
        for key in ('payroll_run', 'salary_advance', 'employee_loan',
                    'attendance_regularization_request'):
            self.assertNotIn(key, WORKFLOWS)

    def test_every_workflow_delegates_its_gate(self):
        for workflow in WORKFLOWS.values():
            self.assertTrue(
                callable(workflow.is_current_approver),
                f'{workflow.key} has no approval gate.',
            )

    def test_every_deep_link_is_relative(self):
        """
        The old endpoint baked an absolute host in from an environment variable
        read inside every loop iteration. Relative paths work in development,
        behind a proxy and on a phone.
        """
        for workflow in WORKFLOWS.values():
            self.assertTrue(
                workflow.deep_link.startswith('/'),
                f'{workflow.key} deep link is not relative: {workflow.deep_link}',
            )
            self.assertNotIn('http', workflow.deep_link)


class ActionableRowsTest(ApprovalTestBase):

    def approver_service(self):
        user = self.user('approver', self.approver)
        self.grant(user, (F_HR_DASHBOARD, 'view'))
        return ApprovalCenterService(self.context_for(user))

    def test_a_named_approver_sees_the_row(self):
        request = self.leave_awaiting(self.approver, self.alpha, self.alpha_hq)
        expected = set(self.approvals_for(request).values_list('pk', flat=True))
        self.assertTrue(expected, 'fixture created no approval rows')

        found = self.approver_service().actionable(WORKFLOWS['leave_request'])

        self.assertEqual({row.pk for row in found}, expected)

    def test_someone_who_is_not_an_approver_sees_nothing(self):
        self.leave_awaiting(self.approver, self.alpha, self.alpha_hq)

        service = ApprovalCenterService(self.context_for(self.alice))

        self.assertEqual(service.actionable(WORKFLOWS['leave_request']), [])

    def test_another_companys_request_is_not_visible(self):
        """
        The scoping the old endpoint never applied. The approver is named on the
        row, but the subject employee belongs to a company they cannot see.
        """
        self.leave_awaiting(self.approver, self.beta, self.beta_hq)

        found = self.approver_service().actionable(WORKFLOWS['leave_request'])

        self.assertEqual(found, [])

    def test_a_resolved_row_is_not_offered(self):
        request = self.leave_awaiting(self.approver, self.alpha, self.alpha_hq)
        self.approvals_for(request).update(status='Approved')

        found = self.approver_service().actionable(WORKFLOWS['leave_request'])

        self.assertEqual(found, [])

    def test_you_cannot_approve_your_own_request(self):
        """
        The descriptor applies this uniformly; the models do not.

        `_create_approval_records` skips the layers at or below the requester's
        own, but a signatory who sits on *two* layers still gets a row naming
        themselves on the higher one -- exactly the fixture below. Only some of
        the six legacy models exclude self, so relying on them would leave gaps.
        """
        policy = self.leave_policy(self.alpha)
        self.signatory_layer(policy, [self.approver], self.alpha_hq, layer=1)
        self.signatory_layer(policy, [self.approver], self.alpha_hq, layer=2)
        request = self.leave_request(self.approver, policy)

        self.assertTrue(
            self.approvals_for(request).filter(
                signatory_employee=self.approver, status='Pending',
            ).exists(),
            'the model did not create the self-approval row this test is about',
        )
        found = self.approver_service().actionable(WORKFLOWS['leave_request'])

        self.assertEqual(found, [])

    def test_a_user_with_no_employee_profile_gets_an_empty_queue(self):
        self.leave_awaiting(self.approver, self.alpha, self.alpha_hq)
        stranger = self.user('stranger')
        self.grant(stranger, (F_HR_DASHBOARD, 'view'))

        found = ApprovalCenterService(
            self.context_for(stranger)
        ).actionable(WORKFLOWS['leave_request'])

        self.assertEqual(found, [])

    def test_being_named_on_the_layer_is_enough_to_see_the_queue(self):
        """
        The panel's whole purpose, and the bug it used to have.

        Signatory layers are configured in each module's signatory screen and
        grant no permission as a side effect, so an approver typically holds
        none of `leave-approval`, `investment-approval` or
        `employee-working-location-transfer-approval`. `visible_workflows` used
        to require one of them and this queue was therefore empty for exactly
        the people whose approvals were in it: the rows were computed correctly
        and then filtered away for want of a grant nobody had thought to give.

        Nothing is disclosed by dropping it. `_named_approver` prefilters to
        rows naming this caller and `is_current_approver` decides each one, so
        the queue can only ever contain their own work.
        """
        self.leave_awaiting(self.approver, self.alpha, self.alpha_hq)
        user = self.user('ungranted', self.approver)

        service = ApprovalCenterService(self.context_for(user))

        self.assertIn(
            WORKFLOWS['leave_request'], service.visible_workflows(),
            'an approver named on the layer was not offered their own queue',
        )
        self.assertEqual(service.summary()['total'], 1)

    def test_a_stranger_named_on_nothing_still_sees_an_empty_queue(self):
        """The other half of the rule above: visible is not the same as full."""
        self.leave_awaiting(self.approver, self.alpha, self.alpha_hq)
        outsider = self.employee(self.alpha, self.alpha_hq)
        user = self.user('outsider', outsider)

        service = ApprovalCenterService(self.context_for(user))

        self.assertEqual(service.summary()['total'], 0)
        self.assertEqual(service.actionable(WORKFLOWS['leave_request']), [])

    def test_a_workflow_with_no_approver_column_still_needs_the_grant(self):
        """
        Termination is the exception, and it has to stay one.

        `TerminationApproval` has no signatory layer and no employee-valued
        approver column, so `_named_approver` cannot narrow it at all -- the
        module permission is the only thing standing between a caller and every
        pending resignation in scope. It is checked here AND per row by
        `permission_gate`.
        """
        user = self.user('ungranted-termination', self.approver)

        service = ApprovalCenterService(self.context_for(user))

        self.assertNotIn(WORKFLOWS['termination_approval'], service.visible_workflows())


class ParityWithTheModelTest(ApprovalTestBase):
    """The queue and the model's own rule must agree, both ways."""

    def test_parity_for_leave(self):
        first = self.leave_awaiting(self.approver, self.alpha, self.alpha_hq)
        policy = first.leave_policy
        for _ in range(3):
            self.leave_request(self.employee(self.alpha, self.alpha_hq), policy)
        self.approvals_for(first).update(status='Approved')

        user = self.user('approver', self.approver)
        self.grant(user, (F_HR_DASHBOARD, 'view'))
        service = ApprovalCenterService(self.context_for(user))

        queue_says = {row.pk for row in service.actionable(WORKFLOWS['leave_request'])}
        model_says = {
            row.pk
            for row in LeaveRequestApproval.objects.filter(status='Pending')
            if row._can_user_act_now()
            and row.leave_request.employee_id != self.approver.pk
            and self.approver.pk in {
                row.signatory_employee_id, row.line_manager_id, row.department_lead_id,
            }
        }

        self.assertEqual(
            queue_says - model_says, set(),
            'The queue offered approvals the model would refuse.',
        )
        self.assertEqual(
            model_says - queue_says, set(),
            'The queue hid approvals the model would allow.',
        )


class EndpointTest(ApprovalTestBase):

    def approver_user(self, *pairs):
        user = self.user('approver', self.approver)
        self.grant(user, *pairs)
        return user

    def test_summary_requires_one_of_the_two_grants(self):
        """
        `hr-dashboard:view` is not one of them.

        The screen opens on `approval-center:view` or `analytics:view` -- the
        workspace baseline, held by everyone who can open a dashboard at all.
        Somebody holding neither has no dashboard to put this on.
        """
        user = self.approver_user((F_HR_DASHBOARD, 'view'))

        response = self.api(user).get(SUMMARY)

        self.assertEqual(response.status_code, 403)

    def test_summary_returns_the_shared_envelope(self):
        self.leave_awaiting(self.approver, self.alpha, self.alpha_hq)
        user = self.approver_user(('approval-center', 'view'), (F_HR_DASHBOARD, 'view'))

        body = self.api(user).get(SUMMARY).data

        self.assertEqual(body['service'], 'hrm')
        self.assertGreaterEqual(body['total'], 1)
        self.assertTrue(body['groups'])
        self.assertIn('generated_at', body)
        # Never cached: a stale authorisation decision shows someone an approve
        # button for work that is no longer theirs.
        self.assertEqual(body['cache'], 'bypass')
        self.assertFalse(body['is_stale'])

    def test_summary_groups_carry_counts_and_aging(self):
        self.leave_awaiting(self.approver, self.alpha, self.alpha_hq)
        user = self.approver_user(('approval-center', 'view'), (F_HR_DASHBOARD, 'view'))

        group = self.api(user).get(SUMMARY).data['groups'][0]

        self.assertEqual(group['key'], 'leave_request')
        self.assertEqual(group['module'], 'Leave Management')
        self.assertEqual(sum(group['aging'].values()), group['count'])
        self.assertIn('workflow=leave_request', group['queue_url'])

    def test_queue_rows_carry_a_relative_deep_link_to_the_right_record(self):
        request = self.leave_awaiting(self.approver, self.alpha, self.alpha_hq)
        user = self.approver_user(('approval-center', 'view'), (F_HR_DASHBOARD, 'view'))

        rows = self.api(user).get(QUEUE).data['rows']

        self.assertTrue(rows)
        row = rows[0]
        self.assertEqual(row['record_id'], request.pk)
        self.assertTrue(row['deep_link'].startswith('/'))
        self.assertIn(str(request.pk), row['deep_link'])
        self.assertEqual(row['source'], 'hrm')

    def test_an_unknown_workflow_is_rejected(self):
        user = self.approver_user(('approval-center', 'view'))

        response = self.api(user).get(QUEUE, {'workflow': 'nonsense'})

        self.assertEqual(response.status_code, 400)

    def test_the_manifest_advertises_the_panel(self):
        user = self.approver_user(('analytics', 'view'), ('approval-center', 'view'))

        block = self.api(user).get('/api/dashboard/manifest/').data['approvals']

        self.assertIsNotNone(block)
        self.assertIn('hrm', {source['service'] for source in block['sources']})

    def test_the_manifest_offers_the_panel_on_the_workspace_grant_alone(self):
        """
        `analytics:view` is enough, and it has to be.

        Work reaches this panel by signatory membership, which no permission
        records. Gating the manifest block on `approval-center:view` meant
        `ApprovalCenterPanel` received `null` and rendered nothing at all -- an
        approver with a fortnight-old leave request waiting on them opened the
        workspace to no sign that an Approval Center existed. The two endpoints
        behind it accept the same pair of grants, so the widening is in all
        three places or in none.
        """
        user = self.approver_user(('analytics', 'view'))

        block = self.api(user).get('/api/dashboard/manifest/').data['approvals']

        self.assertIsNotNone(block)
        self.assertIn('hrm', {source['service'] for source in block['sources']})

    def test_the_queue_is_reachable_on_the_workspace_grant_alone(self):
        """The endpoint must agree with the manifest that advertises it."""
        self.leave_awaiting(self.approver, self.alpha, self.alpha_hq)
        user = self.approver_user(('analytics', 'view'))

        response = self.api(user).get(SUMMARY)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['total'], 1)
