"""
Leave requests on the refactored API (view/ + utils/, registered on the router).

Covers the self-service flow (employee-leave-request), the HR / approver flow
(leave-management) and the balance and policy screens built on the same rules:

* a request is validated against each balance year it touches, counting pending
  requests as reserved, and never overlaps another Pending/Approved request;
* holidays are not charged unless the policy includes them;
* approval runs layer by layer, the highest layer can act at any time and override a
  decision, and the balance and attendance follow the final status;
* hand-edited balances and carry-forward stay within the policy.

The legacy routes (policies/, hr/requests/, employee/...) were removed; everything
here runs on the router.
"""
import datetime as dt

from django.utils import timezone

from attendance.models import AttendanceRecord
from business_company.models import Holiday
from service_leave_management.models import (
    CompanyLeavePolicy,
    CompanyLeaveSignatoryLayer,
    EmployeeLeaveBalance,
    LeaveRequest,
    LeaveRequestApproval,
)

from service_leave_management.utils.utils_service_leavel_management import ServiceLeaveManagementUtils

from ..dashboard_test_cases.test_workspace_foundation import WorkspaceTestBase

API = '/api/service_leave_management/'
SELF = f'{API}employee-leave-request/'
HR = f'{API}leave-management/'
BALANCES = f'{API}employee-leave-balances/'
POLICIES = f'{API}leave-policies/'
SELF_SERVICE = 'my-leave-requests'


class LeaveFlowTestBase(WorkspaceTestBase):

    def setUp(self):
        super().setUp()
        # Fri/Sat are the weekend at Alpha HQ.
        Holiday.objects.create(
            company=self.alpha, location=self.alpha_hq, name='Weekend',
            is_recurring_weekly=True, non_working_days='friday,saturday',
        )
        self.casual = CompanyLeavePolicy.objects.create(
            company=self.alpha, leave_type='Casual Leave', leave_days_per_year=10, max_carry_forward_percentage=50,
        )

        self.first_approver = self.employee(self.alpha, self.alpha_hq)
        self.final_approver = self.employee(self.alpha, self.alpha_hq)
        self.layer_one = self.layer(self.casual, 1, self.first_approver)
        self.layer_two = self.layer(self.casual, 2, self.final_approver)

        self.subject = self.employee(self.alpha, self.alpha_hq)
        self.subject_user = self.user(self.subject.employee_id, self.subject)
        self.grant(self.subject_user, *[(SELF_SERVICE, a) for a in ('view', 'create', 'update', 'cancel')])

        # Approvers act as themselves: the approval engine finds them by username and
        # notifications reach them through their user's employee_profile.
        self.first_user = self.acting_user(self.first_approver)
        self.final_user = self.acting_user(self.final_approver)
        self.hr_employee = self.employee(self.alpha, self.alpha_hq)
        self.hr_user = self.acting_user(self.hr_employee)

        # A future Monday, so self-service requests are never "previous date" ones.
        start = timezone.localdate() + dt.timedelta(days=14)
        self.monday = start + dt.timedelta(days=(7 - start.weekday()) % 7)
        # Keep the whole test window in one balance year: a week straddling New Year
        # is charged to two balances, which these tests do not mean to exercise.
        if (self.monday + dt.timedelta(days=30)).year != self.monday.year:
            january = dt.date(self.monday.year + 1, 1, 4)
            self.monday = january + dt.timedelta(days=(7 - january.weekday()) % 7)
        self.year = self.monday.year
        if self.year > timezone.localdate().year:
            # Use up this year's days, or the app counts their expected carry-forward
            # as extra balance in the test year.
            self.seed_balance(used=self.casual.leave_days_per_year, year=self.year - 1)

    # ---------------------------------------------------------------- fixtures
    def acting_user(self, employee):
        user = self.user(employee.employee_id, employee)
        user.is_superuser = True
        user.save()
        return user

    def layer(self, policy, number, *signatories, location=None):
        layer = CompanyLeaveSignatoryLayer.objects.create(
            company_leave_policy=policy, signatory_layer=number, signatory_location=location or self.alpha_hq,
        )
        layer.signatories.set(signatories)
        return layer

    def day(self, offset):
        return self.monday + dt.timedelta(days=offset)

    def seed_balance(self, used, policy=None, year=None, **fields):
        return EmployeeLeaveBalance.objects.create(
            employee=self.subject, leave_policy=policy or self.casual, year=year or self.year,
            total_used_days=used, **fields,
        )

    def balance(self, policy=None, year=None):
        return EmployeeLeaveBalance.objects.get(
            employee=self.subject, leave_policy=policy or self.casual, year=year or self.year,
        )

    def approval(self, leave_request, approver):
        return LeaveRequestApproval.objects.get(leave_request=leave_request, signatory_employee=approver)

    # ---------------------------------------------------------------- calls
    def request_leave(self, start_offset=0, end_offset=0, policy=None, **extra):
        payload = {
            'leave_policy': (policy or self.casual).pk,
            'leave_start_date': self.day(start_offset).isoformat(),
            'leave_end_date': self.day(end_offset).isoformat(),
            'leave_reason': 'Family',
            **extra,
        }
        return self.api(self.subject_user).post(f'{SELF}create/', payload, format='json')

    def requested(self, start_offset=0, end_offset=0, **extra):
        response = self.request_leave(start_offset, end_offset, **extra)
        self.assertEqual(response.status_code, 200, response.data)
        return LeaveRequest.objects.get(pk=response.data['id'])

    def act(self, user, leave_request, approver, verb, **payload):
        approval = self.approval(leave_request, approver)
        response = self.api(user).post(f'{HR}{approval.pk}/{verb}/', payload, format='json')
        leave_request.refresh_from_db()
        return response

    def fully_approved(self, start_offset=0, end_offset=0):
        leave_request = self.requested(start_offset, end_offset)
        self.act(self.first_user, leave_request, self.first_approver, 'approve')
        self.act(self.final_user, leave_request, self.final_approver, 'approve')
        self.assertEqual(leave_request.status, 'Approved')
        return leave_request


class SelfServiceRequestTest(LeaveFlowTestBase):

    def test_request_is_pending_with_one_approval_per_signatory(self):
        leave_request = self.requested(0, 1)

        self.assertEqual(leave_request.status, 'Pending')
        self.assertEqual(leave_request.leave_days, 2)
        self.assertEqual(leave_request.created_by, self.subject)
        self.assertEqual(
            set(leave_request.approvals.values_list('signatory_employee', 'status')),
            {(self.first_approver.pk, 'Pending'), (self.final_approver.pk, 'Pending')},
        )
        # Nothing is charged until the request is approved.
        self.assertEqual(self.balance().total_used_days, 0)

    def test_weekend_days_are_not_charged(self):
        leave_request = self.requested(0, 6)  # Monday to Sunday

        self.assertEqual(leave_request.leave_days, 5)

    def test_weekend_days_are_charged_when_the_policy_includes_holidays(self):
        self.casual.include_holidays = True
        self.casual.save()

        self.assertEqual(self.requested(0, 6).leave_days, 7)

    def test_a_range_of_only_holidays_is_refused(self):
        response = self.request_leave(4, 5)  # Friday and Saturday

        self.assertEqual(response.status_code, 400)
        self.assertIn('only company holidays', str(response.data))

    def test_the_employee_cannot_approve_their_own_request_by_sending_a_status(self):
        response = self.request_leave(0, 1, status='Approved')

        self.assertEqual(response.status_code, 200, response.data)
        leave_request = LeaveRequest.objects.get(pk=response.data['id'])
        self.assertEqual(leave_request.status, 'Pending')
        self.assertEqual(self.balance().total_used_days, 0)

    def test_previous_dates_are_refused_unless_the_policy_allows_them(self):
        past = timezone.localdate() - dt.timedelta(days=3)
        payload = {
            'leave_policy': self.casual.pk,
            'leave_start_date': past.isoformat(), 'leave_end_date': past.isoformat(),
        }

        response = self.api(self.subject_user).post(f'{SELF}create/', payload, format='json')

        self.assertEqual(response.status_code, 400)
        self.assertIn('previous days', str(response.data))

    def test_overlapping_requests_are_refused(self):
        self.requested(0, 2)

        response = self.request_leave(2, 3)

        self.assertEqual(response.status_code, 400)
        self.assertIn('overlaps', str(response.data))

    def test_more_days_than_the_balance_are_refused(self):
        self.seed_balance(used=9)

        response = self.request_leave(0, 1)

        self.assertEqual(response.status_code, 400)
        self.assertIn('Insufficient leave balance', str(response.data))
        self.assertFalse(LeaveRequest.objects.filter(employee=self.subject).exists())

    def test_pending_requests_reserve_the_balance(self):
        self.seed_balance(used=7)
        self.requested(0, 1)  # reserves 2 of the 3 left

        response = self.request_leave(7, 8)

        self.assertEqual(response.status_code, 400)
        self.assertIn('pending requests', str(response.data))

    def test_inactive_policy_is_refused(self):
        self.casual.is_active = False
        self.casual.save()

        self.assertEqual(self.request_leave().status_code, 400)

    def test_policy_without_a_signatory_layer_for_the_location_is_refused(self):
        sick = CompanyLeavePolicy.objects.create(company=self.alpha, leave_type='Sick Leave', leave_days_per_year=14)

        response = self.request_leave(policy=sick)

        self.assertEqual(response.status_code, 400)
        self.assertIn('No signatory layer', str(response.data))
        self.assertFalse(LeaveRequest.objects.filter(employee=self.subject).exists())

    def test_inactive_signatory_blocks_the_request(self):
        self.final_approver.employee_status = 'Inactive'
        self.final_approver.save()

        response = self.request_leave()

        self.assertEqual(response.status_code, 400)
        self.assertIn('is not active', str(response.data))
        self.assertFalse(LeaveRequest.objects.filter(employee=self.subject).exists())

    def test_a_signatory_requesting_leave_only_needs_the_layers_above_them(self):
        response = self.api(self.first_user).post(f'{SELF}create/', {
            'leave_policy': self.casual.pk,
            'leave_start_date': self.day(0).isoformat(), 'leave_end_date': self.day(0).isoformat(),
        }, format='json')

        self.assertEqual(response.status_code, 200, response.data)
        leave_request = LeaveRequest.objects.get(pk=response.data['id'])
        self.assertEqual(list(leave_request.approvals.values_list('signatory_employee', flat=True)), [self.final_approver.pk])


class SelfServiceEditTest(LeaveFlowTestBase):

    def update(self, leave_request, start_offset, end_offset):
        return self.api(self.subject_user).patch(f'{SELF}{leave_request.pk}/update/', {
            'leave_policy': self.casual.pk,
            'leave_start_date': self.day(start_offset).isoformat(),
            'leave_end_date': self.day(end_offset).isoformat(),
        }, format='json')

    def test_pending_request_can_be_rescheduled(self):
        leave_request = self.requested(0, 0)

        response = self.update(leave_request, 0, 2)

        self.assertEqual(response.status_code, 200, response.data)
        leave_request.refresh_from_db()
        self.assertEqual((leave_request.leave_end_date, leave_request.leave_days), (self.day(2), 3))

    def test_editing_does_not_count_the_request_against_itself(self):
        self.seed_balance(used=7)
        leave_request = self.requested(0, 2)  # all 3 remaining days

        response = self.update(leave_request, 1, 3)

        self.assertEqual(response.status_code, 200, response.data)

    def test_cannot_edit_once_a_layer_has_acted(self):
        leave_request = self.requested(0, 0)
        self.act(self.first_user, leave_request, self.first_approver, 'approve')

        response = self.update(leave_request, 0, 1)

        self.assertEqual(response.status_code, 400)
        self.assertIn('already approved by signatory layers', str(response.data))

    def cancel(self, leave_request):
        response = self.api(self.subject_user).patch(f'{SELF}{leave_request.pk}/cancel/', format='json')
        leave_request.refresh_from_db()
        return response

    def test_employee_can_cancel_their_own_pending_request(self):
        leave_request = self.requested(0, 0)

        response = self.cancel(leave_request)

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(leave_request.status, 'Cancelled')
        self.assertEqual(self.balance().total_used_days, 0)

    def test_employee_can_cancel_an_approved_request_before_the_day_it_starts(self):
        leave_request = self.fully_approved(0, 1)
        self.assertEqual(self.balance().total_used_days, 2)

        response = self.cancel(leave_request)

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(leave_request.status, 'Cancelled')
        self.assertEqual(self.balance().total_used_days, 0)
        self.assertFalse(AttendanceRecord.objects.filter(employee=self.subject).exists())

    def test_employee_cannot_cancel_an_approved_request_once_the_cutoff_has_passed(self):
        leave_request = self.fully_approved(0, 0)
        LeaveRequest.objects.filter(pk=leave_request.pk).update(leave_start_date=timezone.localdate())

        response = self.cancel(leave_request)

        self.assertEqual(response.status_code, 400)
        self.assertIn('Cancellation is only allowed until', str(response.data))
        self.assertEqual(leave_request.status, 'Approved')
        self.assertEqual(self.balance().total_used_days, 1)

    def test_employee_cannot_cancel_a_decided_request_twice(self):
        leave_request = self.requested(0, 0)
        self.cancel(leave_request)

        self.assertEqual(self.cancel(leave_request).status_code, 400)

    def test_can_cancel_flag_follows_the_same_rule(self):
        leave_request = self.requested(0, 0)
        detail = self.api(self.subject_user).get(f'{SELF}{leave_request.pk}/detail/')

        self.assertEqual(detail.status_code, 200, detail.data)
        self.assertTrue(detail.data['can_cancel'])

    def test_another_employees_request_is_not_visible(self):
        other = self.employee(self.alpha, self.alpha_hq)
        other_user = self.user(other.employee_id, other)
        self.grant(other_user, (SELF_SERVICE, 'view'))
        leave_request = self.requested(0, 0)

        response = self.api(other_user).get(f'{SELF}{leave_request.pk}/detail/')

        self.assertNotEqual(response.status_code, 200)

    def test_breakdown_reports_pending_days_as_reserved(self):
        self.seed_balance(used=2)
        self.requested(0, 1)

        response = self.api(self.subject_user).get(
            f'{SELF}leave-policy-breakdown/', {'leave_policy_id': self.casual.pk, 'year': self.year},
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['current_leave_balance'], 8)
        self.assertEqual(response.data['pending_leave_days'], 2)
        self.assertEqual(response.data['usable_leave_days'], 6)


class ApprovalFlowTest(LeaveFlowTestBase):

    def test_layers_approve_in_order_and_the_last_one_finalises(self):
        leave_request = self.requested(0, 6)

        response = self.act(self.first_user, leave_request, self.first_approver, 'approve')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(leave_request.status, 'Pending')

        response = self.act(self.final_user, leave_request, self.final_approver, 'approve')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(leave_request.status, 'Approved')
        self.assertEqual(self.balance().total_used_days, 5)

    def test_approval_writes_attendance_leave_on_working_days_and_holiday_on_the_weekend(self):
        self.fully_approved(0, 6)

        statuses = dict(AttendanceRecord.objects.filter(employee=self.subject).values_list('date', 'status'))
        self.assertEqual(statuses[self.day(0)], 'on_leave')
        self.assertEqual(statuses[self.day(4)], 'holiday')
        self.assertEqual(statuses[self.day(6)], 'on_leave')

    def test_the_highest_layer_can_approve_without_waiting(self):
        leave_request = self.requested(0, 0)

        response = self.act(self.final_user, leave_request, self.final_approver, 'approve')

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(leave_request.status, 'Approved')
        self.assertEqual(self.approval(leave_request, self.first_approver).status, 'Bypassed')

    def test_someone_outside_the_chain_cannot_approve(self):
        leave_request = self.requested(0, 0)
        approval = self.approval(leave_request, self.first_approver)

        response = self.api(self.hr_user).post(f'{HR}{approval.pk}/approve/', format='json')

        self.assertEqual(response.status_code, 403)
        leave_request.refresh_from_db()
        self.assertEqual(leave_request.status, 'Pending')

    def test_rejection_needs_a_reason(self):
        leave_request = self.requested(0, 0)

        response = self.act(self.first_user, leave_request, self.first_approver, 'reject')

        self.assertEqual(response.status_code, 400)
        self.assertEqual(leave_request.status, 'Pending')

    def test_a_rejection_ends_the_request_without_charging(self):
        leave_request = self.requested(0, 0)

        response = self.act(self.first_user, leave_request, self.first_approver, 'reject', comments='Busy week')

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(leave_request.status, 'Rejected')
        self.assertEqual(self.balance().total_used_days, 0)

    def test_highest_layer_can_override_a_lower_rejection(self):
        leave_request = self.requested(0, 1)
        self.act(self.first_user, leave_request, self.first_approver, 'reject', comments='Busy week')

        response = self.act(self.final_user, leave_request, self.final_approver, 'override-approve')

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(leave_request.status, 'Approved')
        self.assertEqual(self.balance().total_used_days, 2)

    def test_highest_layer_can_reject_an_approved_request_and_the_days_come_back(self):
        leave_request = self.fully_approved(0, 1)

        response = self.act(self.final_user, leave_request, self.final_approver, 'override-reject', comments='Changed plans')

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(leave_request.status, 'Rejected')
        self.assertEqual(self.balance().total_used_days, 0)
        # The days are in the future: the leave's on_leave records are removed and the
        # engine decides each day when it comes, instead of cancelled leave staying on the calendar.
        self.assertFalse(AttendanceRecord.objects.filter(employee=self.subject).exists())

    def test_a_lower_layer_cannot_override(self):
        leave_request = self.requested(0, 0)
        self.act(self.final_user, leave_request, self.final_approver, 'reject', comments='No')

        response = self.act(self.first_user, leave_request, self.first_approver, 'override-approve')

        self.assertEqual(response.status_code, 403)
        self.assertEqual(leave_request.status, 'Rejected')

    def test_a_locked_day_is_left_alone_when_leave_is_approved(self):
        leave_request = self.requested(0, 1)
        AttendanceRecord.objects.create(employee=self.subject, date=self.day(0), status='absent', is_locked=True)

        response = self.act(self.final_user, leave_request, self.final_approver, 'approve')

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(leave_request.status, 'Approved')
        self.assertEqual(AttendanceRecord.objects.get(employee=self.subject, date=self.day(0)).status, 'absent')
        self.assertEqual(AttendanceRecord.objects.get(employee=self.subject, date=self.day(1)).status, 'on_leave')

    def test_approved_leave_cannot_be_reversed_over_a_locked_day(self):
        leave_request = self.fully_approved(0, 1)
        AttendanceRecord.objects.filter(employee=self.subject, date=self.day(1)).update(is_locked=True)

        response = self.act(self.final_user, leave_request, self.final_approver, 'override-reject', comments='Changed plans')

        self.assertEqual(response.status_code, 400)
        self.assertIn(str(self.day(1)), str(response.data))
        self.assertEqual(leave_request.status, 'Approved')
        self.assertEqual(self.balance().total_used_days, 2)
        self.assertEqual(self.approval(leave_request, self.final_approver).status, 'Approved')


class HRLeaveManagementTest(LeaveFlowTestBase):

    def hr_create(self, start_offset=0, end_offset=0, **extra):
        return self.api(self.hr_user).post(f'{HR}create/', {
            'employee': self.subject.employee_id,
            'leave_policy': self.casual.pk,
            'leave_start_date': self.day(start_offset).isoformat(),
            'leave_end_date': self.day(end_offset).isoformat(),
            **extra,
        }, format='json')

    def test_hr_request_is_flagged_and_follows_the_same_chain(self):
        response = self.hr_create(0, 1)

        self.assertEqual(response.status_code, 200, response.data)
        leave_request = LeaveRequest.objects.get(pk=response.data['id'])
        self.assertTrue(leave_request.created_by_hr)
        self.assertEqual(leave_request.created_by, self.hr_employee)
        self.assertEqual(leave_request.status, 'Pending')
        self.assertEqual(leave_request.approvals.count(), 2)

    def test_hr_request_is_checked_against_the_balance(self):
        self.seed_balance(used=10)

        self.assertEqual(self.hr_create().status_code, 400)

    def test_only_the_approver_whose_turn_it_is_can_cancel(self):
        leave_request = self.requested(0, 0)

        refused = self.api(self.hr_user).patch(f'{HR}{leave_request.pk}/cancel/', format='json')
        allowed = self.api(self.first_user).patch(f'{HR}{leave_request.pk}/cancel/', format='json')

        self.assertEqual(refused.status_code, 400)
        self.assertEqual(allowed.status_code, 200, allowed.data)
        leave_request.refresh_from_db()
        self.assertEqual(leave_request.status, 'Cancelled')

    def test_bulk_approve_settles_each_request(self):
        first = self.requested(0, 0)
        second = self.requested(7, 7)

        response = self.api(self.final_user).post(
            f'{HR}bulk-action/', {'action': 'approve', 'leave_request_ids': [second.pk, first.pk]}, format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual((response.data['succeeded'], response.data['failed']), (2, 0))
        self.assertEqual(set(LeaveRequest.objects.values_list('status', flat=True)), {'Approved'})
        self.assertEqual(self.balance().total_used_days, 2)

    def test_bulk_reject_requires_a_comment(self):
        leave_request = self.requested(0, 0)

        response = self.api(self.final_user).post(
            f'{HR}bulk-action/', {'action': 'reject', 'leave_request_ids': [leave_request.pk]}, format='json',
        )

        self.assertEqual(response.status_code, 400)

    def test_bulk_reports_requests_that_are_not_the_users_turn(self):
        leave_request = self.requested(0, 0)
        outsider = self.employee(self.alpha, self.alpha_hq)
        outsider_user = self.acting_user(outsider)

        response = self.api(outsider_user).post(
            f'{HR}bulk-action/', {'action': 'approve', 'leave_request_ids': [leave_request.pk]}, format='json',
        )

        self.assertEqual(response.data['failed'], 1)
        leave_request.refresh_from_db()
        self.assertEqual(leave_request.status, 'Pending')


class LeavePolicyRulesTest(LeaveFlowTestBase):

    def create_policy(self, **fields):
        return self.api(self.hr_user).post(f'{POLICIES}create/', {
            'company': self.alpha.pk, 'leave_days_per_year': 0, **fields,
        }, format='json')

    def test_only_one_active_earned_leave_policy_per_company(self):
        self.assertEqual(self.create_policy(leave_type='Earned Leave', include_earned_leave=True, employee_eligibilty=6).status_code, 201)

        response = self.create_policy(leave_type='Earned Leave 2', include_earned_leave=True, employee_eligibilty=6)

        self.assertEqual(response.status_code, 400)

    def test_a_policy_cannot_be_both_earned_and_special(self):
        response = self.create_policy(leave_type='Odd', include_earned_leave=True, is_special_leave=True)

        self.assertEqual(response.status_code, 400)

    def test_a_policy_in_use_cannot_be_deleted(self):
        self.requested(0, 0)

        response = self.api(self.hr_user).delete(f'{POLICIES}{self.casual.pk}/delete/')

        self.assertEqual(response.status_code, 400)
        self.assertTrue(CompanyLeavePolicy.objects.filter(pk=self.casual.pk).exists())


class PolicyAddedAfterHiringTest(LeaveFlowTestBase):
    """Balance rows are made at hiring; a policy created later is still offered."""

    def setUp(self):
        super().setUp()
        self.added = CompanyLeavePolicy.objects.create(
            company=self.alpha, leave_type='Added Leave', leave_days_per_year=30,
        )
        self.layer(self.added, 1, self.first_approver)

    def offered(self, year=None, **options):
        policies = ServiceLeaveManagementUtils.get_employee_eligible_leave_policies(
            self.subject, year or self.year, **options,
        )
        return {policy['id']: policy['available_leave_days'] for policy in policies}

    def test_it_is_offered_with_its_full_days_and_nothing_is_written(self):
        before = EmployeeLeaveBalance.objects.count()

        self.assertEqual(self.offered()[self.added.pk], 30)
        self.assertEqual(EmployeeLeaveBalance.objects.count(), before)

    def test_the_request_form_lists_it(self):
        response = self.api(self.subject_user).get(
            f'{SELF}utils/', {'leave': 'true', 'company_id': self.alpha.pk})

        self.assertEqual(response.status_code, 200, response.data)
        self.assertIn('Added Leave', str(response.data))

    def test_it_can_be_requested(self):
        self.requested(0, 1, policy=self.added)

        self.assertEqual(self.balance(self.added).leave_balance, 30)

    def test_the_balance_tab_shows_it_with_a_unique_id(self):
        response = self.api(self.subject_user).get(f'{SELF}leave-balance/', {'year': self.year})

        self.assertEqual(response.status_code, 200, response.data)
        rows = {row['policy_name']: row for row in response.data}
        self.assertEqual(rows['Added Leave']['usable_leave_days'], 30)
        self.assertEqual(rows['Added Leave']['id'], f'policy-{self.added.pk}')

    def test_a_used_up_policy_is_not_offered(self):
        self.seed_balance(used=30, policy=self.added)

        self.assertNotIn(self.added.pk, self.offered())

    def test_a_past_year_without_a_row_is_not_invented(self):
        past = timezone.localdate().year - 1

        self.assertNotIn(self.added.pk, self.offered(past, allow_finished_leave_balance=True))

    def test_special_leave_waits_until_the_untouched_policy_is_used(self):
        special = CompanyLeavePolicy.objects.create(
            company=self.alpha, leave_type='Special', leave_days_per_year=5, is_special_leave=True,
        )
        self.seed_balance(used=10)
        self.assertNotIn(special.pk, self.offered())
        self.assertFalse(ServiceLeaveManagementUtils.has_no_regular_leave_balance(self.subject, self.year))

        self.seed_balance(used=30, policy=self.added)
        self.assertIn(special.pk, self.offered())
        self.assertTrue(ServiceLeaveManagementUtils.has_no_regular_leave_balance(self.subject, self.year))

    def test_earned_leave_without_a_row_is_not_offered(self):
        earned = CompanyLeavePolicy.objects.create(
            company=self.alpha, leave_type='Earned', leave_days_per_year=10, include_earned_leave=True,
        )

        self.assertNotIn(earned.pk, self.offered(allow_finished_leave_balance=True))


class LeaveBalanceRulesTest(LeaveFlowTestBase):

    def patch_balance(self, balance, **fields):
        return self.api(self.hr_user).patch(f'{BALANCES}{balance.pk}/update/', fields, format='json')

    def test_used_days_cannot_go_negative(self):
        balance = self.seed_balance(used=2)

        self.assertEqual(self.patch_balance(balance, total_used_days=-1).status_code, 400)

    def test_used_days_cannot_exceed_entitlement_plus_carry_forward(self):
        balance = self.seed_balance(used=2, carry_forward_balance=2)

        self.assertEqual(self.patch_balance(balance, total_used_days=12).status_code, 200)
        self.assertEqual(self.patch_balance(balance, total_used_days=13).status_code, 400)

    def test_carry_forward_is_refused_on_a_policy_that_does_not_carry(self):
        balance = self.seed_balance(used=0)
        self.assertEqual(self.patch_balance(balance, carry_forward_balance=4).status_code, 200)

        self.casual.max_carry_forward_percentage = 0
        self.casual.save()
        self.assertEqual(self.patch_balance(balance, carry_forward_balance=4).status_code, 400)

    def test_carry_forward_moves_the_policy_percentage_of_unused_days(self):
        balance = self.seed_balance(used=4)

        response = self.api(self.hr_user).post(f'{BALANCES}{balance.pk}/carry-forward/', format='json')

        self.assertEqual(response.status_code, 200, response.data)
        next_year = self.balance(year=self.year + 1)
        self.assertEqual(next_year.carry_forward_balance, 3)
        self.assertEqual(next_year.get_available_balance(), 13)

    def test_bulk_carry_forward_covers_employees_who_never_used_the_policy(self):
        # subject has no balance row at all for this year: an untouched policy is a full entitlement.
        self.assertFalse(EmployeeLeaveBalance.objects.filter(employee=self.subject, year=self.year).exists())

        response = self.api(self.hr_user).post(
            f'{BALANCES}bulk-carry-forward/', {'company_id': self.alpha.pk, 'year': self.year}, format='json',
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(self.balance(year=self.year + 1).carry_forward_balance, 5)   # 50% of 10

    def test_balance_list_filters_by_employee_code(self):
        self.seed_balance(used=1)

        response = self.api(self.hr_user).get(
            f'{BALANCES}fetch/', {'company_id': self.alpha.pk, 'employee_id': self.subject.employee_id, 'year': self.year},
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(len(response.data['results']), 1)

    def test_carry_forward_twice_does_not_reset_next_years_usage(self):
        balance = self.seed_balance(used=4)
        EmployeeLeaveBalance.objects.create(
            employee=self.subject, leave_policy=self.casual, year=self.year + 1, total_used_days=2,
        )

        self.api(self.hr_user).post(f'{BALANCES}{balance.pk}/carry-forward/', format='json')
        self.api(self.hr_user).post(f'{BALANCES}{balance.pk}/carry-forward/', format='json')

        next_year = self.balance(year=self.year + 1)
        self.assertEqual((next_year.carry_forward_balance, next_year.total_used_days), (3, 2))

    def test_earned_leave_is_not_carried_forward_by_hand(self):
        earned = CompanyLeavePolicy.objects.create(
            company=self.alpha, leave_type='Earned Leave', include_earned_leave=True, employee_eligibilty=6,
        )
        balance = self.seed_balance(used=0, policy=earned, leave_balance=5)

        response = self.api(self.hr_user).post(f'{BALANCES}{balance.pk}/carry-forward/', format='json')

        self.assertEqual(response.status_code, 400)

    # Earned leave has no yearly allowance or carry-forward maximum (both 0 on the
    # policy), so the rules above would refuse nearly every edit to its rows.
    def earned_balance(self, carry=8, earned_left=7, used=3):
        earned = CompanyLeavePolicy.objects.create(
            company=self.alpha, leave_type='Earned Leave', include_earned_leave=True, employee_eligibilty=6,
        )
        return self.seed_balance(used=used, policy=earned, carry_forward_balance=carry, leave_balance=earned_left)

    def test_earned_leave_used_days_can_be_corrected_and_the_balance_follows(self):
        balance = self.earned_balance()

        response = self.patch_balance(balance, total_used_days=5)

        self.assertEqual(response.status_code, 200, response.data)
        balance.refresh_from_db()
        self.assertEqual((balance.total_used_days, balance.leave_balance), (5, 5))

    def test_earned_leave_used_days_can_be_lowered(self):
        balance = self.earned_balance()

        self.assertEqual(self.patch_balance(balance, total_used_days=1).status_code, 200)
        balance.refresh_from_db()
        self.assertEqual(balance.leave_balance, 9)

    def test_earned_leave_used_days_cannot_exceed_what_is_left(self):
        balance = self.earned_balance()

        self.assertEqual(self.patch_balance(balance, total_used_days=10).status_code, 200)
        self.assertEqual(self.patch_balance(balance, total_used_days=11).status_code, 400)

    def test_earned_leave_carry_forward_is_not_edited_by_hand(self):
        balance = self.earned_balance()

        self.assertEqual(self.patch_balance(balance, carry_forward_balance=8).status_code, 200)
        response = self.patch_balance(balance, carry_forward_balance=9)

        self.assertEqual(response.status_code, 400)
        self.assertIn('last year', str(response.data))

    def test_a_new_earned_leave_row_starts_empty(self):
        earned = CompanyLeavePolicy.objects.create(
            company=self.alpha, leave_type='Earned Leave', include_earned_leave=True, employee_eligibilty=6,
        )

        def create(**fields):
            return self.api(self.hr_user).post(f'{BALANCES}create/', {
                'employee': self.subject.pk, 'leave_policy': earned.pk, 'year': self.year, **fields,
            }, format='json')

        self.assertEqual(create(carry_forward_balance=3).status_code, 400)
        self.assertEqual(create(total_used_days=1).status_code, 400)
        self.assertEqual(create().status_code, 201)

    def test_earned_leave_total_is_what_was_accrued(self):
        earned = CompanyLeavePolicy.objects.create(
            company=self.alpha, leave_type='Earned Leave', include_earned_leave=True, employee_eligibilty=6,
        )
        balance = self.seed_balance(used=0, policy=earned, leave_balance=10)
        balance.total_used_days = 9
        balance.save()

        response = self.api(self.hr_user).get(f'{BALANCES}fetch/', {
            'company_id': self.alpha.pk, 'leave_policy_id': earned.pk,
        })

        self.assertEqual(response.status_code, 200, response.data)
        row = response.data['results'][0]
        self.assertEqual((row['leave_balance'], row['total_used_days'], row['available_balance']), (10, 9, 1))
