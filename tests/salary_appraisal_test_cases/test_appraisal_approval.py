"""
HR appraisals on the ERP signatory engine, and the two pages that list both kinds of
record. ERP is mocked; only HRM's calls to it and reaction to its callbacks are tested.
"""
import datetime as dt
from decimal import Decimal
from unittest import mock

from django_celery_beat.models import PeriodicTask

from business_company.models import CompanyLocation
from notification.models import Notification, UserNotification
from salary_appraisal.models import SalaryAppraisal, SalaryChangeHistory, SalaryIncrementRequest
from salary_appraisal.tasks import apply_salary_appraisal, apply_salary_increment
from salary_appraisal.utils.utils_schedule import appraisal_task_name
from signatory_bridge.registry import get_task_handler

from .test_salary_appraisal import HR_APPRAISALS, REQUESTS, SalaryAppraisalTestBase

APPRAISAL_ERP = 'salary_appraisal.utils.utils_salary_appraisal.ERPSignatoryClient'
HR_FEATURE = 'hr-salary-appraisal'
MANAGEMENT_FEATURE = 'employee-salary-increment-management'


class ApprovalTestBase(SalaryAppraisalTestBase):

    def setUp(self):
        super().setUp()
        self.handler = get_task_handler('salary_appraisal')
        self.hr_client = self.client_for(self.hr_user)
        self.own_client = self.client_for(self.subject_user)

    def draft(self, days=5, **overrides):
        payload = {
            'employee': self.subject.employee_id, 'final_salary': '12000',
            'final_designation': self.lead_designation.id,
            'effective_from': str(self.today + dt.timedelta(days=days)), **overrides,
        }
        response = self.hr_client.post(f'{HR_APPRAISALS}create/', payload, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        return SalaryAppraisal.objects.get(pk=response.data['id'])

    def pending(self, days=5, **overrides):
        appraisal = self.draft(days, **overrides)
        with mock.patch(APPRAISAL_ERP) as self.erp:
            response = self.hr_client.post(f'{HR_APPRAISALS}{appraisal.pk}/submit/')
        self.assertEqual(response.status_code, 200, response.data)
        appraisal.refresh_from_db()
        return appraisal

    def decide(self, event, appraisal, actor=None):
        """Deliver ERP's decision; whatever it queues for now is run."""
        with mock.patch('salary_appraisal.tasks.apply_salary_appraisal.delay', side_effect=apply_salary_appraisal.run) as delay, \
                self.captureOnCommitCallbacks(execute=True):
            getattr(self.handler, event)(appraisal.pk, {'actor': actor})
        appraisal.refresh_from_db()
        return delay

    def scheduled(self, appraisal):
        return PeriodicTask.objects.filter(name=appraisal_task_name(appraisal)).exists()

    def fetch(self, **params):
        response = self.hr_client.get(f'{HR_APPRAISALS}fetch/', {'company_id': self.alpha.id, **params})
        self.assertEqual(response.status_code, 200, response.data)
        return response.data


class SubmitTest(ApprovalTestBase):

    def test_submit_opens_the_chain_without_applying(self):
        appraisal = self.pending(days=-3)
        self.assertEqual(appraisal.approval_status, 'pending')
        kwargs = self.erp.return_value.create_approvals.call_args.kwargs
        self.assertIs(kwargs['replace_stale'], True)
        self.assertEqual(kwargs['task_type'], 'salary_appraisal')
        self.assertEqual(kwargs['hrm_object_id'], appraisal.pk)
        self.assertEqual(kwargs['company_id'], self.alpha.id)
        self.assertEqual(kwargs['submitter_employee_id'], self.hr.employee_id)
        self.assertEqual(kwargs['line_manager_employee_ids'], [self.manager.employee_id])
        self.assertFalse(appraisal.is_applied)
        self.assertFalse(self.scheduled(appraisal))

    def test_only_a_draft_is_edited_deleted_or_submitted(self):
        appraisal = self.pending()
        url = f'{HR_APPRAISALS}{appraisal.pk}/'
        for status in ('pending', 'approved', 'rejected'):
            SalaryAppraisal.objects.update(approval_status=status)
            self.assertEqual(self.hr_client.patch(f'{url}update/', {'final_salary': '13000'}, format='json').status_code, 400)
            self.assertEqual(self.hr_client.delete(f'{url}delete/').status_code, 400)
            with mock.patch(APPRAISAL_ERP) as erp:
                self.assertEqual(self.hr_client.post(f'{url}submit/').status_code, 400)
            erp.assert_not_called()

    def test_a_failed_submit_leaves_the_draft(self):
        from signatory_bridge.client import ERPSignatoryError
        appraisal = self.draft()
        with mock.patch(APPRAISAL_ERP) as erp:
            erp.return_value.create_approvals.side_effect = ERPSignatoryError('No active signatory engine')
            response = self.hr_client.post(f'{HR_APPRAISALS}{appraisal.pk}/submit/')
        self.assertEqual(response.status_code, 400)
        appraisal.refresh_from_db()
        self.assertEqual(appraisal.approval_status, 'draft')

    def test_submit_needs_the_permission(self):
        appraisal = self.draft()
        clerk = self.employee(self.alpha, self.alpha_hq)
        user = self.user(clerk.employee_id, clerk)
        self.grant(user, (HR_FEATURE, 'view'), (HR_FEATURE, 'update'))
        self.assertEqual(self.client_for(user).post(f'{HR_APPRAISALS}{appraisal.pk}/submit/').status_code, 403)


class DecisionTest(ApprovalTestBase):

    def test_approval_with_a_future_date_schedules(self):
        appraisal = self.pending(days=5)
        delay = self.decide('on_approved', appraisal)
        delay.assert_not_called()
        self.assertEqual((appraisal.approval_status, appraisal.workflow_status), ('approved', 'scheduled'))
        self.assertTrue(self.scheduled(appraisal))

    def test_approval_effective_today_or_earlier_applies(self):
        for days in (0, -5):
            appraisal = self.pending(days=days, final_salary=str(13000 + days))
            self.decide('on_approved', appraisal)
            self.assertEqual(appraisal.workflow_status, 'applied')
        self.assertEqual(SalaryChangeHistory.objects.filter(employee=self.subject).count(), 2)

    def test_duplicate_approval_applies_once(self):
        appraisal = self.pending(days=0)
        self.decide('on_approved', appraisal)
        self.decide('on_approved', appraisal)
        self.assertEqual(SalaryChangeHistory.objects.filter(employee=self.subject).count(), 1)

    def test_rejection(self):
        appraisal = self.pending()
        self.decide('on_rejected', appraisal)
        self.assertEqual((appraisal.approval_status, appraisal.workflow_status), ('rejected', None))

    def test_rejecting_a_scheduled_appraisal_drops_the_schedule(self):
        appraisal = self.pending()
        self.decide('on_approved', appraisal)
        self.decide('on_rejected', appraisal)
        self.assertEqual(appraisal.approval_status, 'rejected')
        self.assertFalse(self.scheduled(appraisal))

    def test_an_applied_appraisal_is_not_rejected(self):
        appraisal = self.pending(days=0)
        self.decide('on_approved', appraisal)
        self.decide('on_rejected', appraisal)
        self.assertEqual(appraisal.approval_status, 'approved')

    def test_a_reset_chain_reopens_it(self):
        appraisal = self.pending()
        self.decide('on_rejected', appraisal)
        self.handler.on_layer_advanced(appraisal.pk, [], {})
        appraisal.refresh_from_db()
        self.assertEqual(appraisal.approval_status, 'pending')

    def test_the_task_refuses_an_unapproved_appraisal(self):
        appraisal = self.draft(days=0)
        for status in ('draft', 'pending', 'rejected'):
            SalaryAppraisal.objects.update(approval_status=status)
            self.assertFalse(apply_salary_appraisal.run(appraisal.pk)['success'])
        self.assertFalse(SalaryChangeHistory.objects.exists())

    def test_one_made_before_approval_existed_still_applies(self):
        appraisal = self.draft()
        SalaryAppraisal.objects.update(approval_status=None)
        details = self.hr_client.get(f'{HR_APPRAISALS}{appraisal.pk}/details/').data
        self.assertEqual(
            (details['workflow_status'], details['approval_status'], details['can_edit'], details['can_delete']),
            ('scheduled', None, False, True),
        )
        self.assertTrue(apply_salary_appraisal.run(appraisal.pk)['success'])

    def test_decisions_and_drafts_of_automated_appraisals_are_left_alone(self):
        auto = SalaryAppraisal.objects.create(company=self.alpha, employee=self.subject, auto_created=True, current_salary=1)
        for event in ('on_approved', 'on_rejected'):
            self.decide(event, auto)
        self.assertIsNone(auto.approval_status)
        self.assertFalse(auto.is_applied)


class HRListTest(ApprovalTestBase):

    def test_status_filter(self):
        ids = {}
        for status in ('draft', 'pending', 'rejected'):
            appraisal = self.draft()
            SalaryAppraisal.objects.filter(pk=appraisal.pk).update(approval_status=status)
            ids[status] = {appraisal.pk}
        scheduled, applied, legacy = self.draft(), self.draft(), self.draft()
        SalaryAppraisal.objects.filter(pk=scheduled.pk).update(approval_status='approved')
        SalaryAppraisal.objects.filter(pk=applied.pk).update(approval_status='approved', is_applied=True)
        SalaryAppraisal.objects.filter(pk=legacy.pk).update(approval_status=None)
        ids['approved'] = {scheduled.pk, applied.pk}
        ids['scheduled'] = {scheduled.pk, legacy.pk}
        ids['applied'] = {applied.pk}
        for status, expected in ids.items():
            self.assertEqual({row['id'] for row in self.fetch(status=status)['results']}, expected, status)
        response = self.hr_client.get(f'{HR_APPRAISALS}fetch/', {'company_id': self.alpha.id, 'status': 'nope'})
        self.assertEqual(response.status_code, 400)

    def test_increment_requests_are_kept_out(self):
        request = self.create_own()
        for status in ('draft', 'pending', 'approved', 'rejected'):
            SalaryIncrementRequest.objects.update(status=status)
            self.assertEqual(self.fetch()['count'], 0)
        self.assertEqual(self.hr_client.get(f'{HR_APPRAISALS}request-{request.pk}/details/').status_code, 400)


class EmployeeListTest(ApprovalTestBase):

    def test_appraisals_are_kept_out(self):
        appraisal = self.pending()
        self.decide('on_approved', appraisal)
        self.assertEqual(self.own_client.get(f'{REQUESTS}fetch/').data['count'], 0)
        self.assertEqual(self.own_client.get(f'{REQUESTS}appraisal-{appraisal.pk}/details/').status_code, 400)


class NotificationTest(ApprovalTestBase):

    def setUp(self):
        super().setUp()
        self.clerk = self.employee(self.alpha, self.alpha_hq)
        self.clerk_user = self.user(self.clerk.employee_id, self.clerk)
        self.grant(self.clerk_user, (HR_FEATURE, 'view'), (MANAGEMENT_FEATURE, 'view'))

    def take(self, user):
        """The (title, link) pairs ``user`` was sent since the last look."""
        sent = UserNotification.objects.filter(notification_to=user)
        result = [(n.notification.title, n.notification.link or '') for n in sent.select_related('notification')]
        sent.delete()
        return result

    def assertSent(self, user, *expected):
        sent = self.take(user)
        self.assertEqual(sorted(title for title, _ in sent), sorted(title for title, _ in expected))
        for title, path in expected:
            link = dict(sent)[title]
            self.assertTrue(link.endswith(f'salary-appraisal/{path}?company={self.alpha.id}'), link)

    def test_appraisal_approved_then_applied(self):
        appraisal = self.pending(days=0)
        self.assertSent(self.subject_user)
        self.decide('on_approved', appraisal)
        hr = f'hr-salary-appraisal/{appraisal.pk}'
        self.assertSent(self.subject_user)
        self.assertSent(self.clerk_user, ('Salary Change Approved', hr), ('Salary Change Applied', hr))

    def test_hr_messages_carry_no_figures_and_skip_whoever_decided(self):
        appraisal = self.pending()
        self.decide('on_approved', appraisal, actor=self.clerk.employee_id)
        self.assertSent(self.clerk_user)
        self.assertFalse(Notification.objects.filter(description__contains='12000').exists())

    def test_appraisal_rejection_before_and_after_approval(self):
        appraisal = self.pending()
        self.decide('on_rejected', appraisal)
        self.assertSent(self.subject_user)
        self.assertSent(self.clerk_user, ('Salary Change Rejected', f'hr-salary-appraisal/{appraisal.pk}'))
        second = self.pending()
        self.decide('on_approved', second)
        self.decide('on_rejected', second)
        self.assertSent(self.subject_user)

    def test_signatories(self):
        appraisal = self.pending()
        self.handler.on_layer_advanced(appraisal.pk, [{'employee_id': self.clerk.employee_id}], {})
        (title, link), = self.take(self.clerk_user)
        self.assertIn('Approval Required', title)
        self.assertTrue(link.endswith(f'salary-appraisal/hr-salary-appraisal/{appraisal.pk}?company={self.alpha.id}'))

    def test_hr_elsewhere_hears_nothing(self):
        far = CompanyLocation.objects.create(company=self.alpha, name='Far')
        self.clerk.employee_working_location = far
        self.clerk.save()
        self.decide('on_approved', self.pending())
        self.assertSent(self.clerk_user)

    def test_each_hr_page_hears_only_of_its_own_records(self):
        other = self.employee(self.alpha, self.alpha_hq)
        manages_requests = self.user(other.employee_id, other)
        self.grant(manages_requests, (MANAGEMENT_FEATURE, 'view'))
        self.decide('on_approved', self.pending())
        self.assertSent(manages_requests)
        third = self.employee(self.alpha, self.alpha_hq)
        manages_appraisals = self.user(third.employee_id, third)
        self.grant(manages_appraisals, (HR_FEATURE, 'view'))
        request = self.create_own()
        with self.captureOnCommitCallbacks(execute=True):
            self.submit(request)
        self.assertSent(manages_appraisals)
        self.assertSent(manages_requests, ('Salary Increment Request Submitted', f'{MANAGEMENT_FEATURE}/{request.pk}'))

    def test_increment_request(self):
        request = self.create_own(effective_from=str(self.today))
        with self.captureOnCommitCallbacks(execute=True):
            self.submit(request)
        hr, own = f'employee-salary-increment-management/{request.pk}', f'employee-salary-increment-request/{request.pk}'
        self.assertSent(self.clerk_user, ('Salary Increment Request Submitted', hr))
        handler = get_task_handler('salary_increment_request')
        handler.on_layer_advanced(request.pk, [{'employee_id': self.clerk.employee_id}], {})
        (_, link), = self.take(self.clerk_user)
        self.assertTrue(link.endswith(f'salary-appraisal/employee-salary-increment-management/{request.pk}?company={self.alpha.id}'))
        with mock.patch('salary_appraisal.tasks.apply_salary_increment.delay', side_effect=apply_salary_increment.run), \
                self.captureOnCommitCallbacks(execute=True):
            handler.on_approved(request.pk, {})
        self.assertSent(self.clerk_user, ('Salary Increment Request Approved', hr), ('Salary Increment Request Applied', hr))
        self.assertSent(self.subject_user, ('Salary Increment Approved', own), ('Salary Increment Applied', own))


class PayrollForecastTest(ApprovalTestBase):

    def test_only_approved_unapplied_increments_are_counted(self):
        from types import SimpleNamespace
        from dashboard.providers.payroll import PayrollForecastProvider

        request = self.create_own()
        provider = SimpleNamespace(scope=SimpleNamespace(by_employee=lambda queryset: queryset))
        period = SimpleNamespace(end_date=self.today + dt.timedelta(days=30))
        for status, applied, expected in (
            ('pending', False, (0, Decimal('0'))),
            ('approved', False, (1, Decimal('1000'))),
            ('approved', True, (0, Decimal('0'))),
        ):
            SalaryIncrementRequest.objects.filter(pk=request.pk).update(status=status, is_applied=applied)
            self.assertEqual(PayrollForecastProvider._increments(provider, self.alpha, period), expected, (status, applied))


class RejectionPrecheckTest(ApprovalTestBase):

    def ask(self, task_type, pk):
        from signatory_bridge.views import SignatoryRejectionPrecheckView as View
        with mock.patch.object(View, 'authentication_classes', []), mock.patch.object(View, 'permission_classes', []):
            response = self.client.post(
                '/api/sync_provider/signatory-rejection-precheck/',
                {'task_type': task_type, 'hrm_object_id': str(pk)}, content_type='application/json',
            )
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()

    def test_an_applied_change_cannot_be_rejected(self):
        for task_type, record in (('salary_appraisal', self.pending()), ('salary_increment_request', self.create_own())):
            self.assertTrue(self.ask(task_type, record.pk)['allowed'], task_type)
            type(record).objects.filter(pk=record.pk).update(is_applied=True)
            answer = self.ask(task_type, record.pk)
            self.assertFalse(answer['allowed'], task_type)
            self.assertIn('already been applied', answer['reason'])

    def test_other_workflows_are_unaffected(self):
        self.assertTrue(self.ask('salary_advance', 1)['allowed'])
        self.assertTrue(self.ask('unknown', 1)['allowed'])

    def test_erp_must_authenticate(self):
        response = self.client.post('/api/sync_provider/signatory-rejection-precheck/', {}, content_type='application/json')
        self.assertIn(response.status_code, (401, 403))
