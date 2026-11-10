import logging
from django.core.exceptions import ValidationError
from django.db import transaction
from notification.utils.service import notification_service
from signatory_bridge.registry import SignatoryTaskHandler, register_task_handler

logger = logging.getLogger(__name__)


TASK_TYPE = 'attendance_regularization_request'


class AttendanceRegularizationSignatoryHandler(SignatoryTaskHandler):

    #: Awaiting a decision, or rejected at a layer and being re-decided. A draft was never
    #: submitted, so a decision arriving for one belongs to a chain that no longer applies.
    APPROVABLE_STATUSES = ('pending', 'rejected')
    #: Awaiting a decision, or approved and now being reversed (which restores attendance).
    REJECTABLE_STATUSES = ('pending', 'approved')

    def _get_regularization(self, hrm_object_id, lock=False):
        from attendance.models import AttendanceRegularizationRequest
        queryset = AttendanceRegularizationRequest.objects.select_related(
            'employee', 'employee__employee_company', 'attendance_record'
        )
        if lock:
            queryset = queryset.select_for_update(of=('self',))
        return queryset.filter(pk=hrm_object_id).first()

    def actor_user(self, payload):
        """The login of the employee who decided, for reviewed_by (a User FK), or None."""
        from authentication.models import HRMUser
        actor = self.actor_employee(payload)
        if actor is None:
            return None
        return HRMUser.objects.filter(employee_profile=actor).first()

    def on_layer_advanced(self, hrm_object_id, pending_approvers, payload):
        regularization_req = self._get_regularization(hrm_object_id)
        if not regularization_req:
            return
        link = notification_service.generate_link(
            f'attendance/employee-regularization/{regularization_req.pk}?company={regularization_req.employee.employee_company.pk}'
        )
        if regularization_req.status == 'rejected':
            regularization_req.status = 'pending'
            regularization_req.save(update_fields=['status'])

        for approver in pending_approvers:
            def send(approver=approver):
                notification = notification_service.create_notification(
                    title="Approval Required for Attendance Regularization Request",
                    link=link,
                    description=(
                        f"Employee, {regularization_req.employee.employee_full_name()}"
                        f"({regularization_req.employee.employee_id}), has a regularization request "
                        f"on: {regularization_req.date}"
                    ),
                    company=regularization_req.employee.employee_company,
                )
                notification_service.send_to_user(notification, approver.get('employee_id'))
            self.notify_safely(f'{TASK_TYPE}:{hrm_object_id} approver', send)

    def on_approved(self, hrm_object_id, payload):
        with transaction.atomic():
            # Locked, so a retried delivery waits for this one and then sees 'approved',
            # instead of both applying the regularization to the attendance record.
            regularization_req = self._get_regularization(hrm_object_id, lock=True)
            if not regularization_req:
                return None
            if regularization_req.status not in self.APPROVABLE_STATUSES:
                if regularization_req.status != 'approved':
                    self.refuse(TASK_TYPE, hrm_object_id, 'approval', regularization_req.status)
                return None

            # A locked day has been closed (payroll ran on it); approving would rewrite
            # it. The request stays as it is and the refusal is logged.
            if regularization_req.attendance_record.is_locked:
                self.refuse(TASK_TYPE, hrm_object_id, 'approval', regularization_req.status,
                            'the attendance record is locked')
                return None

            regularization_req.status = 'approved'
            regularization_req.reviewed_by = self.actor_user(payload)
            regularization_req.save(update_fields=['status', 'reviewed_by'])
            self.update_attendance_record(regularization_req)

        def send():
            link = notification_service.generate_link(
                f'attendance/my-regularization-request/{regularization_req.pk}?company={regularization_req.employee.employee_company.pk}'
            )
            notification = notification_service.create_notification(
                title="Regularization Request Approved",
                description=f"Your regularization request on {regularization_req.date} has been approved.",
                link=link,
                company=regularization_req.employee.employee_company,
            )
            notification_service.send_to_user(notification, regularization_req.employee.employee_id)
        self.notify_safely(f'{TASK_TYPE}:{hrm_object_id} approved', send)

    def on_rejected(self, hrm_object_id, payload):
        with transaction.atomic():
            regularization_req = self._get_regularization(hrm_object_id, lock=True)
            if not regularization_req or regularization_req.status not in self.REJECTABLE_STATUSES:
                return

            if regularization_req.status == 'approved':
                # Marking the request rejected while the record stays regularized
                # would leave the two disagreeing, so a locked record blocks it.
                if regularization_req.attendance_record.is_locked:
                    self.refuse(TASK_TYPE, hrm_object_id, 'rejection', regularization_req.status,
                                'the attendance record is locked')
                    return
                self.revert_attendance_record(regularization_req)

            regularization_req.status = 'rejected'
            regularization_req.reviewed_by = self.actor_user(payload)
            regularization_req.save(update_fields=['status', 'reviewed_by'])

        def send():
            link = notification_service.generate_link(
                f'attendance/my-regularization-request/{regularization_req.pk}?company={regularization_req.employee.employee_company.pk}'
            )
            notification = notification_service.create_notification(
                title="Regularization Request Rejected",
                description=f"Your regularization request on {regularization_req.date} has been rejected.",
                link=link,
                company=regularization_req.employee.employee_company,
            )
            notification_service.send_to_user(notification, regularization_req.employee.employee_id)
        self.notify_safely(f'{TASK_TYPE}:{hrm_object_id} rejected', send)

    def revert_attendance_record(self, regularization_request):
        """
        Undoes update_attendance_record's effects when an already-approved
        regularization request is rejected afterwards (a signatory can reverse
        a prior approval). Restores the attendance record to the snapshot taken
        at request-creation time and reverses any leave-balance/leave-request
        side effects the approval made.
        """
        from django.utils import timezone
        from attendance.audit_snapshot import attendance_snapshot
        from audit.utils import log_system_action
        from service_leave_management.models import EmployeeLeaveBalance, LeaveRequest

        attendance_record = regularization_request.attendance_record
        original_attendance_data = attendance_snapshot(attendance_record)

        if attendance_record.is_locked:
            logger.warning(
                "Attendance record %s is locked; skipping attendance revert for "
                "rejected regularization request %s (status/leave changes were not undone).",
                attendance_record.id, regularization_request.id
            )
            return

        attendance_record.check_in_time = regularization_request.current_check_in_time
        attendance_record.check_out_time = regularization_request.current_check_out_time
        attendance_record.status = regularization_request.current_status
        attendance_record.workhours = regularization_request.current_workhours
        attendance_record.overtime_hours = regularization_request.current_overtime_hours
        attendance_record.is_regularized = False

        existing_notes = attendance_record.notes or ''
        reversal_note = f"Regularization approval reversed on {timezone.now().strftime('%Y-%m-%d %H:%M:%S')}"
        attendance_record.notes = f"{existing_notes}\n{reversal_note}".strip()
        attendance_record.save()
        attendance_record.recompute_late_minutes()

        # This is the one legitimate path that clears is_regularized, so it needs a
        # trail: the repair tooling treats an unregularized manual record as damage
        # unless it can see a deliberate reversal like this one.
        log_system_action(
            action='UPDATE',
            model_name='AttendanceRecord',
            record_id=attendance_record.id,
            operation='Attendance regularization approval reversed',
            actor_label='ERP Signatory Rejection',
            changes={
                'action': 'REGULARIZATION_REVERTED',
                'regularization_request_id': str(regularization_request.id),
                'employee_id': regularization_request.employee.employee_id,
                'date': str(regularization_request.date),
                'original_values': original_attendance_data,
                'new_values': attendance_snapshot(attendance_record),
            },
        )

        final_approved_status = regularization_request.approved_requested_status or regularization_request.requested_status

        if final_approved_status == 'on_leave':
            # Approval had approved the leave and deducted the balance — reverse both.
            leave_request = LeaveRequest.objects.filter(
                employee=regularization_request.employee,
                leave_start_date=regularization_request.date,
                leave_end_date=regularization_request.date,
                leave_days=1,
                status='Approved',
                balance_already_updated=False
            ).first()
            if leave_request:
                leave_policy = leave_request.leave_policy
                # Cancelled, not Pending: a Pending request needs approval rows, and
                # this one has none left, so nobody could ever act on it.
                leave_request.status = 'Cancelled'
                leave_request.save(skip_custom_logic=True)

                current_year = regularization_request.date.year
                try:
                    leave_balance = EmployeeLeaveBalance.objects.get(
                        employee=regularization_request.employee,
                        leave_policy=leave_policy,
                        year=current_year
                    )
                    leave_balance.total_used_days = max(0, leave_balance.total_used_days - 1)
                    leave_balance.save()
                except EmployeeLeaveBalance.DoesNotExist:
                    pass
        elif regularization_request.requested_status == 'on_leave':
            # Approval had approved with a different status, which hard-deletes
            # the originally-requested pending leave request — recreate it so
            # rejection fully restores the employee's original leave request.
            already_exists = LeaveRequest.objects.filter(
                employee=regularization_request.employee,
                leave_start_date__lte=regularization_request.date,
                leave_end_date__gte=regularization_request.date,
            ).exists()
            if not already_exists:
                leave_request = LeaveRequest(
                    employee=regularization_request.employee,
                    leave_policy=regularization_request.requested_leave_type,
                    leave_start_date=regularization_request.date,
                    leave_end_date=regularization_request.date,
                    leave_days=1,
                    status='Pending',
                    leave_reason=f"Regularization request for {regularization_request.date}. Reason: {regularization_request.reason}",
                    balance_already_updated=False
                )
                try:
                    # Full save so the request gets its approval rows; a request
                    # saved without them would sit Pending with nobody able to act.
                    leave_request.save()
                except ValidationError as error:
                    logger.warning(
                        "Could not restore the leave request for rejected regularization %s: %s",
                        regularization_request.pk, error,
                    )

    def update_attendance_record(self, regularization_request):
        """
        Applies an approved regularization decision to the linked AttendanceRecord.
        Reads the decision from persisted fields on regularization_request (rather
        than a live request) so it works whether the approval came from the direct
        HR review endpoint or from the ERP signatory approval webhook.
        """
        from datetime import datetime
        from django.utils import timezone
        from attendance.audit_snapshot import attendance_snapshot
        from audit.utils import log_system_action
        from employee.models import EmployeeWorkSchedule
        from service_leave_management.models import EmployeeLeaveBalance, LeaveRequest

        reviewer_comments = regularization_request.reviewer_comments or ''
        attendance_record = regularization_request.attendance_record
        # A request may change only the times or only the status; whatever it leaves
        # unset keeps the record's current value instead of being nulled.
        final_approved_check_in = (regularization_request.approved_check_in_time
                                   or regularization_request.requested_check_in_time
                                   or attendance_record.check_in_time)
        final_approved_check_out = (regularization_request.approved_check_out_time
                                    or regularization_request.requested_check_out_time
                                    or attendance_record.check_out_time)
        final_approved_status = (regularization_request.approved_requested_status
                                 or regularization_request.requested_status
                                 or attendance_record.status)

        check_in_overridden = final_approved_check_in != regularization_request.requested_check_in_time
        check_out_overridden = final_approved_check_out != regularization_request.requested_check_out_time
        status_overridden = final_approved_status != regularization_request.requested_status

        original_attendance_data = attendance_snapshot(attendance_record)
        attendance_record.check_in_time = final_approved_check_in
        attendance_record.check_out_time = final_approved_check_out
        attendance_record.status = final_approved_status
        attendance_record.is_regularized = True

        pending_leave_request = LeaveRequest.objects.filter(
            employee=regularization_request.employee,
            leave_start_date=regularization_request.date,
            leave_end_date=regularization_request.date,
            leave_days=1,
            status='Pending',
            balance_already_updated=False
        ).first()

        leave_policy = None
        if final_approved_status == 'on_leave':
            leave_policy = pending_leave_request.leave_policy if pending_leave_request else regularization_request.requested_leave_type
        elif pending_leave_request and (pending_leave_request.leave_reason or '').startswith('Regularization request for'):
            # Only the leave this request created; an unrelated one-day leave stays.
            pending_leave_request.delete()

        if final_approved_status != 'on_leave' and attendance_record.check_in_time and attendance_record.check_out_time:
            # Calculate time difference
            time_diff = attendance_record.check_out_time - attendance_record.check_in_time
            total_minutes = int(time_diff.total_seconds() / 60)

            try:
                # Via the shared resolver, so an approved regularization is measured
                # against the same shift the sync would use.
                #
                # This previously built the shift window as
                # ``combine(date, end_time) - combine(date, start_time)`` with no
                # midnight handling, so a 22:00-06:00 shift gave a *negative* standard
                # duration of -16 hours. ``overtime = net - (-1020 minutes)`` then
                # credited every regularized night shift with roughly 17 hours of
                # overtime. It also used ``.get()``, which raises whenever an employee
                # has zero or two overlapping schedules - and the bare ``except`` below
                # turned that into a silent fallback.
                from attendance.shift_resolver import resolve_window

                window = resolve_window(attendance_record.employee, attendance_record.date)
                if window.workshift is None:
                    raise ValueError('no work schedule for this employee on this date')

                break_minutes = window.break_minutes
                standard_work_minutes = max(0, (window.duration_hours * 60) - break_minutes)

                net_working_minutes = max(0, total_minutes - break_minutes)
                overtime_minutes = max(0, net_working_minutes - standard_work_minutes)

                overtime_hours = overtime_minutes / 60
                working_hours = net_working_minutes / 60

                attendance_record.workhours = working_hours
                attendance_record.overtime_hours = overtime_hours

            except Exception:
                overtime_hours = 0
                working_hours = total_minutes / 60
                attendance_record.workhours = working_hours
                attendance_record.overtime_hours = overtime_hours
        else:
            # For 'on_leave' status, set work hours to 0
            attendance_record.workhours = 0
            attendance_record.overtime_hours = 0

        if final_approved_status == 'on_leave' and leave_policy and pending_leave_request:
            pending_leave_request.status = 'Approved'
            pending_leave_request.save(skip_custom_logic=True)
            current_year = regularization_request.date.year
            try:
                leave_balance = EmployeeLeaveBalance.objects.get(
                    employee=regularization_request.employee,
                    leave_policy=leave_policy,
                    year=current_year
                )
                leave_balance.total_used_days += 1  # Deduct 1 day
                leave_balance.save()

                logger.info(
                    "Deducted 1 day from %s's %s balance",
                    regularization_request.employee.employee_id, leave_policy.leave_type
                )

            except EmployeeLeaveBalance.DoesNotExist:
                EmployeeLeaveBalance.objects.create(
                    employee=regularization_request.employee,
                    leave_policy=leave_policy,
                    year=current_year,
                    total_used_days=1,
                    leave_balance=leave_policy.leave_days_per_year - 1
                )

                logger.info(
                    "Created new balance record and deducted 1 day from %s's %s balance",
                    regularization_request.employee.employee_id, leave_policy.leave_type
                )

        if final_approved_status == 'on_leave':
            final_approved_check_in = None
            final_approved_check_out = None

        # Add regularization note
        existing_notes = attendance_record.notes or ''
        regularization_note = f"Regularized on {timezone.now().strftime('%Y-%m-%d %H:%M:%S')}"
        if reviewer_comments:
            regularization_note += f" - {reviewer_comments}"

        # Add HR modification note if values were overridden
        hr_overrides = []
        if check_in_overridden:
            hr_overrides.append("check-in time")
        if check_out_overridden:
            hr_overrides.append("check-out time")
        if status_overridden:
            hr_overrides.append("status")
        if final_approved_status == 'on_leave' and leave_policy:
            hr_overrides.append(f"leave type: {leave_policy.leave_type}")

        if hr_overrides:
            regularization_note += f" (HR modified: {', '.join(hr_overrides)})"

        attendance_record.notes = f"{existing_notes}\n{regularization_note}".strip()
        attendance_record.save()
        attendance_record.recompute_late_minutes()

        log_system_action(
            action='UPDATE',
            model_name='AttendanceRecord',
            record_id=attendance_record.id,
            operation='Attendance regularization approved',
            actor_label='ERP Signatory Approval',
            changes={
                'action': 'REGULARIZATION_APPROVED',
                'regularization_request_id': str(regularization_request.id),
                'employee_id': regularization_request.employee.employee_id,
                'date': str(regularization_request.date),
                'hr_overrides': hr_overrides,
                'original_values': original_attendance_data,
                'new_values': attendance_snapshot(attendance_record),
            },
        )


def register():
    register_task_handler(TASK_TYPE, AttendanceRegularizationSignatoryHandler())
