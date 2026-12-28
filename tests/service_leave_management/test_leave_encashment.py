"""
Earned-leave encashment on the ERP signatory engine.

Pins the encashment policy rules (eligibility, yearly limit, one open request, percentage cap,
pending leave reserved first), the self-service and HR flows (draft -> submit -> ERP chain), and
the handler's reaction to ERP's decisions: the balance is deducted exactly once on approval and
given back when an approval is reversed. ERP itself is mocked: only the calls HRM makes to it,
and what HRM does with its callbacks, are under test here.
"""
import datetime as dt
from decimal import Decimal
from unittest import mock

from django.utils import timezone
from rest_framework.test import APIClient

from service_leave_management.models import CompanyLeavePolicy, EmployeeLeaveBalance, EncashmentRequest
from service_leave_management.utils.utils_encashment.utils_encashment_calculations import (
    encashment_breakdown,
    validate_requested_days,
)
from service_leave_management.utils.utils_encashment.utils_signatory_handler import (
    LeaveEncashmentSignatoryHandler,
)
from signatory_bridge.registry import get_task_handler

from ..dashboard_test_cases.test_workspace_foundation import WorkspaceTestBase

REQUESTS = '/api/service_leave_management/leave-encashment-requests/'
MANAGEMENT = '/api/service_leave_management/leave-encashment-management/'
ERP_CLIENT = 'service_leave_management.utils.utils_encashment.leave_encashment_requests.ERPSignatoryClient'
HANDLER_RATE = 'service_leave_management.utils.utils_encashment.utils_signatory_handler.salary_per_day_for'
PENDING_LEAVE_DAYS = 'service_leave_management.models.LeaveRequest.get_pending_days'
REQUEST_FEATURE = 'employee-encashment'


class LeaveEncashmentTestBase(WorkspaceTestBase):

    def setUp(self):
        super().setUp()
        bulk = mock.patch('signatory_bridge.client.fetch_signatory_bulk', return_value={})
        bulk.start()
        self.addCleanup(bulk.stop)

        self.year = timezone.now().year
        self.policy = CompanyLeavePolicy.objects.create(
            company=self.alpha,
            leave_type='Earned Leave',
            include_earned_leave=True,
            employee_eligibilty=6,
            encashment_requests_per_year=2,
            encashment_policy=Decimal('50'),
        )

        self.subject = self.employee(self.alpha, self.alpha_hq)
        self.subject_user = self.user(self.subject.employee_id, self.subject)
        self.grant(self.subject_user, *[(REQUEST_FEATURE, a) for a in ('view', 'create', 'update', 'cancel', 'submit')])
        self.balance = self.earned_balance(self.subject, 20)

        self.hr = self.employee(self.alpha, self.alpha_hq)
        self.hr_user = self.user(self.hr.employee_id, superuser=True)

    def earned_balance(self, employee, days):
        return EmployeeLeaveBalance.objects.create(
            employee=employee, year=self.year, leave_policy=self.policy, leave_balance=days,
        )

    def balance_days(self):
        self.balance.refresh_from_db()
        return self.balance.leave_balance

    def client_for(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    def create_own(self, days=5, **overrides):
        payload = {'number_of_days_requested': days, **overrides}
        response = self.client_for(self.subject_user).post(f'{REQUESTS}create/', payload, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        return EncashmentRequest.objects.get(pk=response.data['id'])

    def submit_own(self, encashment):
        with mock.patch(ERP_CLIENT) as erp:
            response = self.client_for(self.subject_user).post(f'{REQUESTS}{encashment.pk}/submit/')
        encashment.refresh_from_db()
        return response, erp


class EncashmentPolicyTest(LeaveEncashmentTestBase):

    def test_breakdown_caps_at_the_policy_percentage_of_the_balance(self):
        breakdown = encashment_breakdown(self.subject)

        self.assertTrue(breakdown['can_encash'], breakdown['reasons'])
        self.assertEqual(breakdown['earned_leave_balance'], 20)
        self.assertEqual(breakdown['usable_balance'], 20)
        self.assertEqual(breakdown['max_encashable_days'], 10)
        self.assertEqual(breakdown['requests_remaining'], 2)

    def test_pending_earned_leave_is_reserved_before_the_cap_applies(self):
        with mock.patch(PENDING_LEAVE_DAYS, return_value=4):
            breakdown = encashment_breakdown(self.subject)

        self.assertEqual(breakdown['pending_leave_days'], 4)
        self.assertEqual(breakdown['usable_balance'], 16)
        self.assertEqual(breakdown['max_encashable_days'], 8)

    def test_cap_rounds_down_to_whole_days(self):
        self.balance.leave_balance = 7
        self.balance.save()

        self.assertEqual(encashment_breakdown(self.subject)['max_encashable_days'], 3)

    def test_employee_must_meet_the_earned_leave_eligibility_period(self):
        self.subject.employee_joining_date = timezone.localdate() - dt.timedelta(days=30)
        self.subject.save(update_fields=['employee_joining_date'])

        breakdown = encashment_breakdown(self.subject)
        self.assertFalse(breakdown['can_encash'])
        self.assertTrue(any('months of service' in reason for reason in breakdown['reasons']))

    def test_no_earned_leave_policy_means_no_encashment(self):
        self.policy.is_active = False
        self.policy.save()

        breakdown = encashment_breakdown(self.subject)
        self.assertFalse(breakdown['can_encash'])
        self.assertIsNone(breakdown['earned_leave_policy'])
        self.assertEqual(breakdown['max_encashable_days'], 0)

    def test_only_active_employees_can_encash(self):
        self.subject.employee_status = 'Resigned'
        self.subject.save(update_fields=['employee_status'])

        self.assertFalse(encashment_breakdown(self.subject)['can_encash'])

    def test_yearly_request_limit(self):
        for _ in range(2):
            EncashmentRequest.objects.create(employee=self.subject, number_of_days_requested=1, status='Approved')

        breakdown = encashment_breakdown(self.subject)
        self.assertEqual(breakdown['requests_remaining'], 0)
        self.assertFalse(breakdown['can_encash'])

    def test_rejected_and_cancelled_requests_do_not_count_towards_the_limit(self):
        EncashmentRequest.objects.create(employee=self.subject, number_of_days_requested=1, status='Rejected')
        EncashmentRequest.objects.create(employee=self.subject, number_of_days_requested=1, status='Cancelled')

        breakdown = encashment_breakdown(self.subject)
        self.assertEqual(breakdown['requests_used_this_year'], 0)
        self.assertTrue(breakdown['can_encash'])

    def test_an_open_request_blocks_another_but_not_itself(self):
        draft = EncashmentRequest.objects.create(employee=self.subject, number_of_days_requested=1, status='Draft')

        self.assertFalse(encashment_breakdown(self.subject)['can_encash'])
        self.assertTrue(encashment_breakdown(self.subject, exclude_pk=draft.pk)['can_encash'])

    def test_requested_days_validation(self):
        self.assertEqual(validate_requested_days(self.subject, 10), [])
        self.assertTrue(validate_requested_days(self.subject, 11))   # over the 50% cap
        self.assertTrue(validate_requested_days(self.subject, 25))   # over the balance
        self.assertTrue(validate_requested_days(self.subject, 0))


class SelfServiceFlowTest(LeaveEncashmentTestBase):

    def test_create_is_a_draft_owned_by_the_employee(self):
        encashment = self.create_own(employee_comments='  Family need  ')

        self.assertEqual(encashment.status, 'Draft')
        self.assertEqual(encashment.employee, self.subject)
        self.assertFalse(encashment.created_by_hr)
        self.assertEqual(encashment.employee_comments, 'Family need')
        self.assertEqual(encashment.total_amount_encashed, 0)

    def test_create_refuses_what_the_policy_does_not_allow(self):
        client = self.client_for(self.subject_user)
        for days in (0, 11, 25):
            response = client.post(f'{REQUESTS}create/', {'number_of_days_requested': days}, format='json')
            self.assertEqual(response.status_code, 400, days)
        self.assertFalse(EncashmentRequest.objects.exists())

    def test_server_owned_fields_are_ignored(self):
        encashment = self.create_own(status='Approved', total_amount_encashed='99999', created_by_hr=True)

        self.assertEqual(encashment.status, 'Draft')
        self.assertEqual(encashment.total_amount_encashed, 0)
        self.assertFalse(encashment.created_by_hr)

    def test_one_open_request_at_a_time_unless_cancelled(self):
        encashment = self.create_own()
        client = self.client_for(self.subject_user)
        self.assertEqual(client.post(f'{REQUESTS}create/', {'number_of_days_requested': 2}, format='json').status_code, 400)

        self.assertEqual(client.patch(f'{REQUESTS}{encashment.pk}/cancel/').status_code, 200)
        self.create_own(days=2)

    def test_update_a_draft(self):
        encashment = self.create_own()
        client = self.client_for(self.subject_user)

        response = client.patch(f'{REQUESTS}{encashment.pk}/update/', {'number_of_days_requested': 8}, format='json')
        self.assertEqual(response.status_code, 200, response.data)
        encashment.refresh_from_db()
        self.assertEqual(encashment.number_of_days_requested, 8)

        over_cap = client.patch(f'{REQUESTS}{encashment.pk}/update/', {'number_of_days_requested': 11}, format='json')
        self.assertEqual(over_cap.status_code, 400)

    def test_list_and_detail_flags(self):
        encashment = self.create_own()
        client = self.client_for(self.subject_user)

        row = client.get(f'{REQUESTS}fetch/').data['results'][0]
        self.assertTrue(row['can_edit'])
        self.assertTrue(row['can_cancel'])

        detail = client.get(f'{REQUESTS}{encashment.pk}/details/').data
        self.assertTrue(detail['can_submit'])
        self.assertIsNone(detail['signatory_details'])

    def test_submit_opens_the_erp_chain(self):
        encashment = self.create_own()

        response, erp = self.submit_own(encashment)

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(encashment.status, 'Pending')
        kwargs = erp.return_value.create_approvals.call_args.kwargs
        self.assertIs(kwargs['replace_stale'], True)
        self.assertEqual(kwargs['task_type'], 'leave_encashment')
        self.assertEqual(kwargs['hrm_object_id'], encashment.pk)
        self.assertEqual(kwargs['company_id'], self.alpha.pk)
        self.assertEqual(kwargs['submitter_employee_id'], self.subject.employee_id)
        self.assertEqual(kwargs['payload']['number_of_days_requested'], 5)
        # Nothing is deducted until ERP approves.
        self.assertEqual(self.balance_days(), 20)

    def test_submit_rechecks_the_policy(self):
        encashment = self.create_own(days=10)
        self.balance.leave_balance = 10
        self.balance.save()

        response, erp = self.submit_own(encashment)

        self.assertEqual(response.status_code, 400)
        self.assertEqual(encashment.status, 'Draft')
        erp.return_value.create_approvals.assert_not_called()

    def test_a_submitted_request_cannot_be_edited_cancelled_or_resubmitted(self):
        encashment = self.create_own()
        self.submit_own(encashment)

        client = self.client_for(self.subject_user)
        self.assertEqual(client.patch(f'{REQUESTS}{encashment.pk}/update/', {'number_of_days_requested': 2}, format='json').status_code, 400)
        self.assertEqual(client.patch(f'{REQUESTS}{encashment.pk}/cancel/').status_code, 400)
        response, erp = self.submit_own(encashment)
        self.assertEqual(response.status_code, 400)
        erp.return_value.create_approvals.assert_not_called()

    def test_another_employee_cannot_read_it(self):
        encashment = self.create_own()
        other = self.employee(self.alpha, self.alpha_hq)
        other_user = self.user(other.employee_id, other)
        self.grant(other_user, (REQUEST_FEATURE, 'view'))

        response = self.client_for(other_user).get(f'{REQUESTS}{encashment.pk}/details/')
        self.assertEqual(response.status_code, 400)

    def test_utils_reports_what_can_be_encashed(self):
        client = self.client_for(self.subject_user)

        response = client.get(f'{REQUESTS}utils/', {'static': 'true', 'encashable': 'true'})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertIn('status', response.data)
        self.assertEqual(response.data['encashable']['max_encashable_days'], 10)
        self.assertTrue(response.data['encashable']['can_encash'])

        self.assertNotIn('encashable', client.get(f'{REQUESTS}utils/', {'static': 'true'}).data)

    def test_utils_excludes_the_draft_being_edited(self):
        draft = self.create_own()
        client = self.client_for(self.subject_user)

        blocked = client.get(f'{REQUESTS}utils/', {'encashable': 'true'}).data['encashable']
        self.assertFalse(blocked['can_encash'])
        self.assertEqual(blocked['open_request_id'], draft.pk)

        editing = client.get(f'{REQUESTS}utils/', {'encashable': 'true', 'encashment_id': draft.pk}).data['encashable']
        self.assertTrue(editing['can_encash'])


class ManagementFlowTest(LeaveEncashmentTestBase):

    def test_hr_does_not_see_an_employees_draft_until_submitted(self):
        encashment = self.create_own()
        client = self.client_for(self.hr_user)

        self.assertEqual(client.get(f'{MANAGEMENT}fetch/', {'company_id': self.alpha.pk}).data['count'], 0)
        self.assertEqual(client.get(f'{MANAGEMENT}{encashment.pk}/details/').status_code, 400)

        self.submit_own(encashment)
        self.assertEqual(client.get(f'{MANAGEMENT}fetch/', {'company_id': self.alpha.pk}).data['count'], 1)
        self.assertEqual(client.get(f'{MANAGEMENT}{encashment.pk}/details/').status_code, 200)

    def test_hr_creates_and_submits_on_behalf_of_an_employee(self):
        client = self.client_for(self.hr_user)
        response = client.post(
            f'{MANAGEMENT}create/',
            {'employee': self.subject.employee_id, 'number_of_days_requested': 6},
            format='json',
        )
        self.assertEqual(response.status_code, 200, response.data)
        encashment = EncashmentRequest.objects.get(pk=response.data['id'])
        self.assertTrue(encashment.created_by_hr)
        self.assertEqual(encashment.employee, self.subject)
        self.assertEqual(encashment.status, 'Draft')

        with mock.patch(ERP_CLIENT) as erp:
            self.assertEqual(client.post(f'{MANAGEMENT}{encashment.pk}/submit/').status_code, 200)
        encashment.refresh_from_db()
        self.assertEqual(encashment.status, 'Pending')
        erp.return_value.create_approvals.assert_called_once()

    def test_hr_create_applies_the_same_policy(self):
        response = self.client_for(self.hr_user).post(
            f'{MANAGEMENT}create/',
            {'employee': self.subject.employee_id, 'number_of_days_requested': 11},
            format='json',
        )
        self.assertEqual(response.status_code, 400)

    def test_hr_can_cancel_a_pending_request(self):
        encashment = self.create_own()
        self.submit_own(encashment)

        response = self.client_for(self.hr_user).patch(f'{MANAGEMENT}{encashment.pk}/cancel/')
        self.assertEqual(response.status_code, 200, response.data)
        encashment.refresh_from_db()
        self.assertEqual(encashment.status, 'Cancelled')

    def test_hr_utils_reports_what_an_employee_can_encash(self):
        client = self.client_for(self.hr_user)
        response = client.get(
            f'{MANAGEMENT}utils/', {'encashable': 'true', 'employee_id': self.subject.employee_id},
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['encashable']['max_encashable_days'], 10)

        missing = client.get(f'{MANAGEMENT}utils/', {'encashable': 'true'})
        self.assertEqual(missing.status_code, 400)

    def test_fetch_requires_a_company(self):
        self.assertEqual(self.client_for(self.hr_user).get(f'{MANAGEMENT}fetch/').status_code, 400)

    def test_employee_without_the_hr_grant_is_refused(self):
        response = self.client_for(self.subject_user).get(f'{MANAGEMENT}fetch/', {'company_id': self.alpha.pk})
        self.assertEqual(response.status_code, 403)


class SignatoryHandlerTest(LeaveEncashmentTestBase):

    def setUp(self):
        super().setUp()
        self.handler = LeaveEncashmentSignatoryHandler()
        self.encashment = EncashmentRequest.objects.create(
            employee=self.subject, number_of_days_requested=5, status='Pending',
        )
        rate = mock.patch(HANDLER_RATE, return_value=Decimal('1000'))
        rate.start()
        self.addCleanup(rate.stop)

    def refreshed(self):
        self.encashment.refresh_from_db()
        return self.encashment

    def test_is_registered(self):
        self.assertIsInstance(get_task_handler('leave_encashment'), LeaveEncashmentSignatoryHandler)

    def test_approval_deducts_the_balance_and_prices_the_encashment(self):
        self.handler.on_approved(self.encashment.pk, {})

        self.assertEqual(self.refreshed().status, 'Approved')
        self.assertEqual(self.encashment.total_amount_encashed, Decimal('5000'))
        self.assertEqual(self.balance_days(), 15)

    def test_approval_deducts_from_the_year_the_request_was_raised(self):
        # Raised last December, approved now: last year's balance pays, this year's is untouched.
        last_year = EmployeeLeaveBalance.objects.create(
            employee=self.subject, year=self.year - 1, leave_policy=self.policy, leave_balance=8,
        )
        EncashmentRequest.objects.filter(pk=self.encashment.pk).update(balance_year=self.year - 1)

        self.handler.on_approved(self.encashment.pk, {})

        last_year.refresh_from_db()
        self.assertEqual(last_year.leave_balance, 3)
        self.assertEqual(self.balance_days(), 20)

    def test_approval_is_refused_when_the_balance_no_longer_covers_the_days(self):
        self.balance.leave_balance = 2
        self.balance.save()

        self.handler.on_approved(self.encashment.pk, {})

        self.assertEqual(self.refreshed().status, 'Pending')
        self.assertEqual(self.balance_days(), 2)

    def test_a_repeated_approval_deducts_only_once(self):
        self.handler.on_approved(self.encashment.pk, {})
        self.handler.on_approved(self.encashment.pk, {})

        self.assertEqual(self.balance_days(), 15)

    def test_an_unpriceable_employee_is_approved_at_zero(self):
        with mock.patch(HANDLER_RATE, return_value=None):
            self.handler.on_approved(self.encashment.pk, {})

        self.assertEqual(self.refreshed().status, 'Approved')
        self.assertEqual(self.encashment.total_amount_encashed, 0)
        self.assertEqual(self.balance_days(), 15)

    def test_no_balance_row_leaves_the_request_pending(self):
        self.balance.delete()

        self.handler.on_approved(self.encashment.pk, {})

        self.assertEqual(self.refreshed().status, 'Pending')

    def test_rejecting_an_approval_gives_the_days_back(self):
        self.handler.on_approved(self.encashment.pk, {})
        self.handler.on_rejected(self.encashment.pk, {})

        self.assertEqual(self.refreshed().status, 'Rejected')
        self.assertEqual(self.encashment.total_amount_encashed, 0)
        self.assertEqual(self.balance_days(), 20)

    def test_rejecting_a_pending_request_leaves_the_balance_alone(self):
        self.handler.on_rejected(self.encashment.pk, {})
        self.handler.on_rejected(self.encashment.pk, {})

        self.assertEqual(self.refreshed().status, 'Rejected')
        self.assertEqual(self.balance_days(), 20)

    def test_layer_advance_reopens_a_rejected_request(self):
        self.handler.on_rejected(self.encashment.pk, {})
        self.handler.on_layer_advanced(self.encashment.pk, [], {})

        self.assertEqual(self.refreshed().status, 'Pending')

    def test_cancelled_and_draft_requests_ignore_erp(self):
        for status_ in ('Cancelled', 'Draft'):
            self.encashment.status = status_
            self.encashment.save(update_fields=['status'])

            self.handler.on_approved(self.encashment.pk, {})
            self.handler.on_rejected(self.encashment.pk, {})

            self.assertEqual(self.refreshed().status, status_)
            self.assertEqual(self.balance_days(), 20)

    def test_a_notification_failure_does_not_undo_the_approval(self):
        with mock.patch.object(LeaveEncashmentSignatoryHandler, '_notify_decision', side_effect=RuntimeError):
            self.handler.on_approved(self.encashment.pk, {})

        self.assertEqual(self.refreshed().status, 'Approved')
        self.assertEqual(self.balance_days(), 15)


class EarnedLeaveUsageTest(LeaveEncashmentTestBase):
    """leave_balance on an earned leave row is only recomputed by the monthly accrual, so
    days used in between must come off it as they are charged -- otherwise an employee
    who used all 20 earned days still shows 20 available and can take a 21st."""

    def test_charging_used_days_reduces_the_earned_balance(self):
        self.balance.total_used_days += 3
        self.balance.save()
        self.assertEqual(self.balance_days(), 17)

    def test_releasing_used_days_gives_the_earned_balance_back(self):
        self.balance.total_used_days += 3
        self.balance.save()
        self.balance.total_used_days -= 1
        self.balance.save()
        self.assertEqual(self.balance_days(), 18)

    def test_saving_without_a_usage_change_keeps_the_accrued_balance(self):
        self.balance.leave_balance = 25
        self.balance.save()
        self.assertEqual(self.balance_days(), 25)
