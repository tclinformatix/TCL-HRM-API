"""
Regression tests for the approval-chain bugs found in the leave-management audit
(B1-B4, B7): every decision about "who is the top layer" and "is the request
finished" must come from THIS request's own chain, never from the approver's other
policies, and an out-of-turn decision must be refused instead of silently dropped.
"""
from django.core.exceptions import ValidationError

from employee.models import EmployeeReportingHierarchy
from service_leave_management.models import (
    CompanyLeavePolicy,
    CompanyLeaveSignatoryLayer,
    LeaveRequest,
    LeaveRequestApproval,
)

from .test_leave_request_flow import HR, LeaveFlowTestBase


class ApprovalChainScopeTest(LeaveFlowTestBase):

    def test_being_top_layer_of_another_policy_does_not_finalise_this_request(self):
        sick = CompanyLeavePolicy.objects.create(company=self.alpha, leave_type='Sick Leave', leave_days_per_year=10)
        self.layer(sick, 1, self.first_approver)  # first_approver is the ONLY (so highest) layer of Sick Leave
        leave_request = self.requested(0, 1)

        response = self.act(self.first_user, leave_request, self.first_approver, 'approve')

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(leave_request.status, 'Pending')
        self.assertEqual(self.approval(leave_request, self.final_approver).status, 'Pending')
        self.assertFalse(leave_request.approvals.filter(status='Bypassed').exists())
        self.assertEqual(self.balance().total_used_days, 0)

    def test_a_cancelled_request_cannot_be_approved_again(self):
        sick = CompanyLeavePolicy.objects.create(company=self.alpha, leave_type='Sick Leave', leave_days_per_year=10)
        self.layer(sick, 1, self.first_approver)
        leave_request = self.requested(0, 0)
        LeaveRequest.objects.filter(pk=leave_request.pk).update(status='Cancelled')
        leave_request.refresh_from_db()

        response = self.act(self.first_user, leave_request, self.first_approver, 'approve')

        self.assertEqual(response.status_code, 400)
        self.assertEqual(leave_request.status, 'Cancelled')
        self.assertEqual(self.balance().total_used_days, 0)

    def test_the_top_layer_of_this_chain_can_still_approve_straight_away(self):
        leave_request = self.requested(0, 0)

        response = self.act(self.final_user, leave_request, self.final_approver, 'approve')

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(leave_request.status, 'Approved')
        self.assertEqual(self.balance().total_used_days, 1)


class LineManagerFinalisesTest(LeaveFlowTestBase):

    def test_line_manager_approval_finishes_a_request_with_no_signatory_rows(self):
        # The requester IS the only layer, so no layer rows exist -- but a layer above does not either.
        self.casual.is_line_manager_first_signatory = True
        self.casual.save()
        manager = self.employee(self.alpha, self.alpha_hq)
        manager_user = self.acting_user(manager)
        EmployeeReportingHierarchy.objects.create(
            employee=self.subject, manager=manager, is_active=True, hierarchy_level=1,
        )
        CompanyLeaveSignatoryLayer.objects.filter(company_leave_policy=self.casual).delete()
        self.layer(self.casual, 1, self.subject)

        # The only layer is the requester's own, so the chain is the line manager alone.
        # (Creation requires some approval row; the line manager row is it.)
        response = self.request_leave(0, 0)
        self.assertEqual(response.status_code, 200, response.data)
        leave_request = LeaveRequest.objects.get(pk=response.data['id'])
        row = LeaveRequestApproval.objects.get(leave_request=leave_request, line_manager=manager)

        result = self.api(manager_user).post(f'{HR}{row.pk}/approve/', {}, format='json')
        leave_request.refresh_from_db()

        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual(leave_request.status, 'Approved')
        self.assertEqual(self.balance().total_used_days, 1)


class AllLocationsLayersTest(LeaveFlowTestBase):

    def test_layers_configured_for_all_locations_are_used(self):
        CompanyLeaveSignatoryLayer.objects.filter(company_leave_policy=self.casual).delete()
        for number, approver in ((1, self.first_approver), (2, self.final_approver)):
            layer = CompanyLeaveSignatoryLayer.objects.create(
                company_leave_policy=self.casual, signatory_layer=number, signatory_location=None,
            )
            layer.signatories.set([approver])

        leave_request = self.requested(0, 0)
        self.act(self.first_user, leave_request, self.first_approver, 'approve')
        self.assertEqual(leave_request.status, 'Pending')
        self.act(self.final_user, leave_request, self.final_approver, 'approve')

        self.assertEqual(leave_request.status, 'Approved')
        self.assertTrue(leave_request.is_highest_signatory(self.final_approver))
        self.assertFalse(leave_request.is_highest_signatory(self.first_approver))


class OutOfTurnDecisionTest(LeaveFlowTestBase):

    def test_an_out_of_turn_row_save_raises_instead_of_dropping_the_decision(self):
        third = self.employee(self.alpha, self.alpha_hq)
        # Layers 1 < 2 < 3: layer 2 may not decide before layer 1.
        self.layer(self.casual, 3, third)
        leave_request = self.requested(0, 0)
        row = self.approval(leave_request, self.final_approver)  # layer 2, no longer the top
        row.status = 'Approved'

        with self.assertRaises(ValidationError):
            row.save()

        row.refresh_from_db()
        self.assertEqual(row.status, 'Pending')


class UpdateRequestTest(LeaveFlowTestBase):

    def patch(self, leave_request, **payload):
        body = {
            'leave_policy': leave_request.leave_policy_id,
            'leave_start_date': leave_request.leave_start_date.isoformat(),
            'leave_end_date': leave_request.leave_end_date.isoformat(),
            'leave_reason': leave_request.leave_reason,
            **payload,
        }
        response = self.api(self.first_user).patch(f'{HR}{leave_request.pk}/update/', body, format='json')
        leave_request.refresh_from_db()
        return response

    def test_an_approver_cannot_move_a_request_to_another_employee(self):
        leave_request = self.requested(0, 0)
        other = self.employee(self.alpha, self.alpha_hq)

        response = self.patch(leave_request, employee=other.pk, leave_reason='Changed')

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(leave_request.employee_id, self.subject.pk)
        self.assertEqual(leave_request.leave_reason, 'Changed')

    def test_changing_the_policy_rebuilds_the_approval_chain(self):
        sick = CompanyLeavePolicy.objects.create(company=self.alpha, leave_type='Sick Leave', leave_days_per_year=10)
        sick_approver = self.employee(self.alpha, self.alpha_hq)
        self.layer(sick, 1, sick_approver)
        leave_request = self.requested(0, 0)

        response = self.patch(leave_request, leave_policy=sick.pk)

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(leave_request.leave_policy_id, sick.pk)
        self.assertEqual(
            set(leave_request.approvals.values_list('signatory_employee', flat=True)), {sick_approver.pk},
        )


class ChargedDaysSnapshotTest(LeaveFlowTestBase):

    def test_a_holiday_added_after_approval_does_not_change_what_is_restored(self):
        from business_company.models import Holiday
        leave_request = self.fully_approved(0, 2)  # Mon-Wed, 3 working days
        self.assertEqual(self.balance().total_used_days, 3)
        self.assertEqual(leave_request.charged_days_by_year, {str(self.year): 3})

        Holiday.objects.create(
            company=self.alpha, location=self.alpha_hq, name='Declared holiday',
            date=self.day(1), end_date=self.day(1),
        )
        response = self.act(self.final_user, leave_request, self.final_approver, 'override-reject', comments='Changed plans')

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(self.balance().total_used_days, 0)

    def test_restoring_more_than_was_used_clamps_at_zero(self):
        leave_request = self.fully_approved(0, 1)
        balance = self.balance()
        balance.total_used_days = 1  # drifted below the 2 days that approval charged
        balance.save()

        self.act(self.final_user, leave_request, self.final_approver, 'override-reject', comments='x')

        self.assertEqual(self.balance().total_used_days, 0)


class RegularizationReversalTest(LeaveFlowTestBase):

    def revert(self, leave_request, requested_status='on_leave'):
        from types import SimpleNamespace
        from attendance.models import AttendanceRecord
        from attendance.utils.utils_regularization.utils_regularization_signatory import (
            AttendanceRegularizationSignatoryHandler,
        )
        record = AttendanceRecord.objects.get(employee=self.subject, date=leave_request.leave_start_date)
        stub = SimpleNamespace(
            id='stub', pk='stub', attendance_record=record, employee=self.subject, date=record.date,
            current_check_in_time=None, current_check_out_time=None, current_status='absent',
            current_workhours=0, current_overtime_hours=0,
            approved_requested_status=requested_status, requested_status=requested_status,
            requested_leave_type=self.casual, reason='forgot',
        )
        AttendanceRegularizationSignatoryHandler().revert_attendance_record(stub)

    def test_reversing_an_approved_one_day_leave_cancels_it_instead_of_orphaning_it(self):
        leave_request = self.fully_approved(0, 0)

        self.revert(leave_request)

        leave_request.refresh_from_db()
        self.assertEqual(leave_request.status, 'Cancelled')
        self.assertEqual(self.balance().total_used_days, 0)


class EngineAgreesWithApprovalOnDaysOffTest(LeaveFlowTestBase):

    def recompute(self, leave_request, offset):
        import datetime as dt
        from django.utils import timezone
        from attendance.attendance_engine import recompute_days
        recompute_days(self.alpha, [(self.subject.pk, leave_request.leave_start_date + dt.timedelta(days=offset))])
        from attendance.models import AttendanceRecord
        return AttendanceRecord.objects.filter(
            employee=self.subject, date=leave_request.leave_start_date + dt.timedelta(days=offset),
        ).values_list('status', flat=True).first()

    def make_past_leave(self, include_holidays):
        import datetime as dt
        from django.utils import timezone
        self.casual.include_holidays = include_holidays
        self.casual.save()
        monday = timezone.localdate() - dt.timedelta(days=21)
        monday -= dt.timedelta(days=monday.weekday())
        leave_request = LeaveRequest(
            employee=self.subject, leave_policy=self.casual, leave_start_date=monday,
            leave_end_date=monday + dt.timedelta(days=6), leave_days=5, status='Approved',
        )
        leave_request.save(skip_custom_logic=True)
        return leave_request

    def test_a_weekend_inside_leave_stays_a_holiday_when_the_policy_does_not_count_holidays(self):
        leave_request = self.make_past_leave(include_holidays=False)

        self.assertEqual(self.recompute(leave_request, 0), 'on_leave')   # Monday
        self.assertEqual(self.recompute(leave_request, 4), 'holiday')    # Friday (weekend here)

    def test_a_weekend_inside_leave_is_leave_when_the_policy_counts_holidays(self):
        leave_request = self.make_past_leave(include_holidays=True)

        self.assertEqual(self.recompute(leave_request, 4), 'on_leave')


class NotificationsWaitForCommitTest(LeaveFlowTestBase):

    def test_notifications_go_out_only_after_the_request_is_committed(self):
        from unittest import mock
        target = 'service_leave_management.utils.employee_leave.notification_service'

        with mock.patch(target) as service, self.captureOnCommitCallbacks(execute=False) as callbacks:
            response = self.request_leave(0, 0)
            self.assertEqual(response.status_code, 200, response.data)
            self.assertFalse(service.send_to_user.called)   # nothing sent while the transaction is open

        with mock.patch(target) as service:
            for callback in callbacks:
                callback()
        recipients = {call.args[1] for call in service.send_to_user.call_args_list}
        self.assertIn(self.subject.employee_id, recipients)
        self.assertIn(self.first_approver.employee_id, recipients)

    def test_a_notification_failure_does_not_undo_the_request(self):
        from unittest import mock
        target = 'service_leave_management.utils.employee_leave.notification_service'

        with mock.patch(target) as service, self.captureOnCommitCallbacks(execute=True):
            service.create_notification.side_effect = RuntimeError('mail server down')
            response = self.request_leave(0, 0)

        self.assertEqual(response.status_code, 200, response.data)
        self.assertTrue(LeaveRequest.objects.filter(pk=response.data['id']).exists())
