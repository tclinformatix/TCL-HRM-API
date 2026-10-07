from employee.models import EmployeeBasicInformation,EmployeeContactInformation
from django.utils import timezone
from datetime import timedelta
from django.shortcuts import get_object_or_404
from django.db import transaction
from rest_framework import status
from rest_framework.exceptions import ValidationError
from notification.utils.service import notification_service
from ..audit_utils import AuditLogMixin
from attendance.utils.utils_holiday.utils_employee_specific_holiday import EmployeeSpecificHolidayUtil
from datetime import datetime
from django.conf import settings
import json,os
from django.templatetags.static import static
from django.core.serializers.json import DjangoJSONEncoder
from django.utils.timezone import localtime,now
from system_manager.tasks import send_email
import logging


logger = logging.getLogger(__name__)

class ServiceLeaveManagementUtils(AuditLogMixin):

    def _get_all_layer_statuses(self, leave_request):
        from service_leave_management.models import LeaveRequestApproval

        """Get status of all layers for highest layer view"""
        all_approvals = LeaveRequestApproval.objects.filter(
            leave_request=leave_request
        ).order_by('signatory_layer__signatory_layer')
        
        layer_statuses = []
        
        for approval in all_approvals:
            if approval.department_lead:
                # Department head approval
                layer_statuses.append({
                    'layer': -100,
                    'layer_type': 'Department Head',
                    'signatory_name': approval.department_lead.employee_full_name(),
                    'employee_id': approval.department_lead.employee_id,
                    'department': approval.department_lead.employee_department.name if approval.department_lead.employee_department else None,
                    'status': approval.status,
                    'comments': approval.comments,
                    'action_date': approval.updated_at
                })
            elif approval.signatory_layer:
                # Signatory layer approval
                layer_statuses.append({
                    'layer': approval.signatory_layer.signatory_layer,
                    'layer_type': f'Signatory Layer {approval.signatory_layer.signatory_layer}',
                    'signatory_name': approval.signatory_employee.employee_full_name() if approval.signatory_employee else None,
                    'employee_id': approval.signatory_employee.employee_id if approval.signatory_employee else None,
                    'department': approval.signatory_layer.signatory_department.name if approval.signatory_layer.signatory_department else None,
                    'location': approval.signatory_layer.signatory_location.name if approval.signatory_layer.signatory_location else 'All Locations',
                    'status': approval.status,
                    'comments': approval.comments,
                    'action_date': approval.updated_at
                })
        
        return layer_statuses

    def _is_employees_turn_in_sequence(self, approval, employee):
        """Check if it's this employee's turn to approve in the sequence"""
        from service_leave_management.models import LeaveRequestApproval,CompanyLeaveSignatoryLayer

        all_layers = CompanyLeaveSignatoryLayer.objects.filter(
            company_leave_policy=approval.leave_request.leave_policy
        ).order_by('signatory_layer')
        
        employee_layer_num = approval.signatory.signatory_layer
        
        # Check if all previous layers have been approved
        previous_layers = all_layers.filter(
            signatory_layer__lt=employee_layer_num
        )
        
        for prev_layer in previous_layers:
            try:
                prev_approval = LeaveRequestApproval.objects.get(
                    leave_request=approval.leave_request,
                    signatory=prev_layer
                )
                if prev_approval.status != 'Approved':
                    return False
            except LeaveRequestApproval.DoesNotExist:
                return False
        
        return True
    
    @staticmethod
    def check_previous_date_leave_eligibility(leave_policy_id):
        from service_leave_management.models import CompanyLeavePolicy
        try:
            leave_policy = CompanyLeavePolicy.objects.get(pk=leave_policy_id)
            if leave_policy.allow_previous_date:
                return True
            else:
                return False
        except Exception as e:
            return False
    
    @staticmethod
    def employee_leave_email(leave_request):
        """Notify the employee that their request was approved/rejected/cancelled.

        Never raises. This runs inside LeaveRequest.save()'s atomic block, so an
        exception here would roll back the very approval it is announcing -- a
        broker outage or a missing logo file must not undo an HR decision. Failures
        are logged and the leave action stands.
        """
        try:
            employee = leave_request.employee
            employee_contact = EmployeeContactInformation.objects.filter(employee_id=employee).first()
            leave_request_details = {
                'leave_type':leave_request.leave_policy.leave_type,
                'leave_start_date':leave_request.leave_start_date.strftime('%d/%m/%Y'),
                'leave_end_date':leave_request.leave_end_date.strftime('%d/%m/%Y'),
                'leave_days':leave_request.leave_days,
                'leave_status':leave_request.get_status_display(),
                'reason':leave_request.leave_reason
            }
            employee_information = {
                'employee_id':leave_request.employee.employee_id,
                'employee_full_name':leave_request.employee.employee_full_name(),
                'employee_department':leave_request.employee.employee_department.name if leave_request.employee.employee_department else "",
                'employee_designation':leave_request.employee.employee_designation.title if leave_request.employee.employee_designation else "",
            }
            # employee_office_email is optional, so drop blanks rather than handing
            # the mail service a list with a None in it.
            if employee_contact:
                employee_information['emails'] = [
                    address for address in (employee_contact.employee_personal_email,
                                            employee_contact.employee_office_email)
                    if address
                ]
            else:
                employee_information['emails'] = []

            if not employee_information['emails']:
                logger.warning(
                    "No email address on file for employee %s; skipping leave "
                    "notification for leave request %s.",
                    employee.employee_id, leave_request.pk,
                )
                return

            message = f'Hi {employee_information.get("employee_full_name")} ({employee_information.get("employee_id")}). Your Leave Request from {leave_request_details.get("leave_start_date")} to {leave_request_details.get("leave_end_date")} has been {leave_request.get_status_display()}.'
            # The balance year the leave actually draws on, not the year the mail is
            # sent in: a January leave actioned in December must show January's.
            # balance_year is passed alongside so the template can name the year it
            # is showing rather than calling it "current".
            balance_year = leave_request.leave_start_date.year
            total_leave_balance = ServiceLeaveManagementUtils.calculate_leave_balance_for_year(
                balance_year, employee
            )

            if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
                url = os.environ.get('API_DEVELOPMENT_BASE_LINK')
            else:
                url =  os.environ.get('API_PRODUCTION_BASE_LINK')
            base_url = (url or '').rstrip('/')
            nexora_logo_url = f"{base_url}{static('images/nexora.png')}"
            company_logo_url = f"{base_url}{leave_request.employee.employee_company.logo.url}" if leave_request.employee.employee_company.logo else None
            current_time = localtime(now()).strftime('%Y-%m-%d %H:%M:%S')

            data = {
                'title':f"Leave Request {leave_request_details.get('leave_status')}",
                'company_name':leave_request.employee.employee_company.name,
                'leave_request_details':leave_request_details,
                'employee_information':employee_information,
                'message':message,
                'total_leave_balance':total_leave_balance,
                'balance_year':balance_year,
                'company_logo':company_logo_url,
                'nexora_logo':nexora_logo_url,
                'footer_text':f"© This email was auto generated by NEXORA at {current_time}.",
                'footer_text_2':"Developed by TCL Informatix."
            }

            json_context = json.loads(json.dumps(data, cls=DjangoJSONEncoder))
            send_email.delay(
                to_emails=data['employee_information']['emails'],
                subject=data['title'],
                template_name='leave_request',
                context_data=json_context,
                purpose='auth'
            )

        except Exception:
            logger.exception(
                "Failed to send leave notification email for leave request %s.",
                getattr(leave_request, 'pk', None),
            )

    @staticmethod
    def calculate_leave_balance_for_year(current_year,employee:EmployeeBasicInformation):
        """Per leave type, what the employee is allocated, has used, and has left.

        `remaining_leave` is the model's own get_available_balance(), never
        re-derived, because the rule differs by policy family and only the model
        knows which family a row belongs to. `total_allocated` is stated so that
        allocated - used == remaining for every family: earned leave accrues rather
        than being granted up front, so its allocation is the accrued figure plus
        what has already been taken out of it.

        A policy with no balance row for the year has simply never been touched, so
        it is reported at full entitlement rather than omitted.
        """
        from service_leave_management.models import EmployeeLeaveBalance, LeaveRequest
        from service_leave_management.models import CompanyLeavePolicy

        current_year = ServiceLeaveManagementUtils.resolve_year(current_year)
        leave_balance_dict = {}

        balances = {
            balance.leave_policy_id: balance
            for balance in EmployeeLeaveBalance.objects.select_related('leave_policy').filter(
                employee=employee, year=current_year, leave_policy__is_active=True,
            )
        }
        policies = CompanyLeavePolicy.objects.filter(
            company=employee.employee_company, is_active=True,
        )

        for policy in policies:
            balance = balances.get(policy.pk)
            if balance is None:
                # Never used this type: full entitlement, nothing taken, nothing pending.
                leave_balance_dict[policy.leave_type] = {
                    'total_allocated': policy.leave_days_per_year or 0,
                    'used_leave': 0,
                    'remaining_leave': policy.leave_days_per_year or 0,
                    'pending_leave': 0,
                }
                continue

            used = balance.total_used_days or 0
            remaining = balance.get_available_balance()
            leave_balance_dict[policy.leave_type] = {
                'total_allocated': remaining + used,
                'used_leave': used,
                'remaining_leave': remaining,
                'pending_leave': LeaveRequest.get_pending_days(
                    employee, policy, current_year
                ),
            }

        return leave_balance_dict

    @staticmethod
    def get_company_leave_policies(company):
        from service_leave_management.models import CompanyLeavePolicy

        leave_policy_dict={}
        leave_policies=CompanyLeavePolicy.objects.filter(company=company,is_active=True)
        for policy in leave_policies:
            leave_policy_dict[policy.leave_type] = {
                'leave_type':policy.leave_type,
                'leave_days_per_year': policy.leave_days_per_year,
                'max_carry_forward_days': policy.max_carry_forward_days,
                'is_paid': policy.is_paid,
                'terms_and_conditions': policy.terms_and_conditions,
            }
        return leave_policy_dict
    
    @staticmethod
    def resolve_year(value=None):
        """Year from a date/datetime, a 'YYYY-MM-DD' string, a year number, or now.

        Anything unparseable falls back to the current year rather than raising:
        callers pass raw request payloads, and a malformed date is the serializer's
        error to report, not a 500 from an eligibility check that runs before it.
        """
        if value is None:
            return timezone.now().year
        if isinstance(value, int):
            return value
        if isinstance(value, str):
            try:
                return datetime.strptime(value, '%Y-%m-%d').date().year
            except (TypeError, ValueError):
                return timezone.now().year
        return getattr(value, 'year', timezone.now().year)

    @staticmethod
    def usable_leave_days(employee, balance, year):
        """Days on this balance a new request could actually draw on.

        The available balance less the days already reserved by still-pending
        requests -- the same figure LeaveRequest.clean() checks a request against,
        so anything reported as usable here can actually be booked.
        """
        from service_leave_management.models import LeaveRequest

        available = balance.get_available_balance()
        if available <= 0:
            return 0
        pending_days = LeaveRequest.get_pending_days(
            employee, balance.leave_policy, year
        )
        return max(0, available - pending_days)

    @staticmethod
    def has_usable_regular_leave(employee, year=None):
        """Whether the employee can still book regular (non-special) leave in `year`.

        This is the single answer behind both special-leave gates: whether the
        special policy is offered in an eligible-policy listing, and whether a
        special leave request is allowed to be created. The two used to compute it
        differently -- the listing ignored pending days and the creation check
        ignored inactive policies -- so a policy could be hidden from the picker
        while the API would have accepted it, or offered and then rejected.
        """
        from service_leave_management.models import EmployeeLeaveBalance

        year = ServiceLeaveManagementUtils.resolve_year(year)
        balances = EmployeeLeaveBalance.objects.select_related('leave_policy').filter(
            employee=employee,
            year=year,
            leave_policy__is_special_leave=False,
            leave_policy__is_active=True,
        )
        for balance in balances:
            policy = balance.leave_policy
            if policy.include_earned_leave:
                if not ServiceLeaveManagementUtils.can_take_earned_leave(
                    employee,
                    policy
                ):
                    continue
            if ServiceLeaveManagementUtils.usable_leave_days(employee, balance, year) > 0:
                return True

        return False

    @staticmethod
    def has_no_regular_leave_balance(employee, year=None):
        """Inverse of has_usable_regular_leave -- the name the leave creation and
        update paths use when gating special leave."""
        return not ServiceLeaveManagementUtils.has_usable_regular_leave(employee, year)

    @staticmethod
    def can_take_earned_leave(employee,leave_policy):

        current_date = timezone.now().date()
        joining_date = employee.employee_joining_date
        months_completed = (
            (current_date.year - joining_date.year) * 12
            + (current_date.month - joining_date.month)
        )
        if months_completed >= leave_policy.employee_eligibilty:
            return True
        return False
        
    @staticmethod
    def locked_attendance_dates(employee, start_date, end_date):
        """Days in the range whose attendance payroll has already locked."""
        from attendance.models import AttendanceRecord
        return [
            str(day) for day in AttendanceRecord.objects.filter(
                employee=employee, date__range=(start_date, end_date), is_locked=True,
            ).order_by('date').values_list('date', flat=True)
        ]

    @staticmethod
    def update_attendance_record_on_approval(status,leave_policy,employee,leave_start_date,leave_end_date):

        from attendance.models import AttendanceRecord, AttendanceStatus
        from business_company.models import Holiday

        def approved_status_for(current_date):
            if leave_policy.include_holidays:
                return AttendanceStatus.ON_LEAVE
            if (Holiday.is_date_off(employee.employee_company, current_date, employee.employee_working_location)
                    or EmployeeSpecificHolidayUtil.employee_has_specific_holiday(employee, current_date)):
                return AttendanceStatus.HOLIDAY
            return AttendanceStatus.ON_LEAVE

        # A locked (payroll has run) or regularized (HR corrected) day is never
        # rewritten by a leave decision. It is skipped and reported; the rest of
        # the span still updates, so the approval itself is not blocked.
        skipped = []
        today = timezone.localdate()
        current_date = leave_start_date
        while current_date <= leave_end_date:
            attendance_record = AttendanceRecord.objects.filter(employee=employee, date=current_date).first()

            if attendance_record is not None and (attendance_record.is_locked or attendance_record.is_regularized):
                skipped.append(str(current_date))
                current_date += timedelta(days=1)
                continue

            if attendance_record is None:
                attendance_record = AttendanceRecord(employee=employee, date=current_date)

            if status == 'Approved':
                attendance_record.status = approved_status_for(current_date)
                attendance_record.save()
            elif status in ['Cancelled', 'Rejected']:
                # Never touch a real punch. A future day that the leave marked on_leave
                # goes back to "nothing recorded" so the engine decides it when the day
                # comes -- leaving on_leave there kept cancelled leave on the calendar
                # and in payroll. A past empty day is a working-day absence, or a plain
                # holiday when it was a day off.
                if attendance_record.pk is not None and not attendance_record.check_in_time:
                    is_day_off = (
                        Holiday.is_date_off(employee.employee_company, current_date, employee.employee_working_location)
                        or EmployeeSpecificHolidayUtil.employee_has_specific_holiday(employee, current_date)
                    )
                    if current_date > today:
                        if attendance_record.status == AttendanceStatus.ON_LEAVE:
                            attendance_record.delete()
                    elif not is_day_off:
                        attendance_record.status = AttendanceStatus.ABSENT
                        attendance_record.save()
                    elif attendance_record.status == AttendanceStatus.ON_LEAVE:
                        attendance_record.status = AttendanceStatus.HOLIDAY
                        attendance_record.save()

            current_date += timedelta(days=1)

        result = {'success': 'Attendance updated for leave period.'}
        if skipped:
            result['skipped'] = skipped
        return result
    
    @staticmethod
    def _approval_stage_index(approval):
        """Position of an approval row in the overall approval chain:
        line manager first, then department head, then signatory layers in order."""
        if approval.line_manager_id:
            return 0
        if approval.department_lead_id:
            return 1
        if approval.signatory_layer_id:
            return 2 + approval.signatory_layer.signatory_layer
        return 999

    def _cascade_consecutive_self_approvals(self, leave_request, current_employee, comments):
        """When one person sits in several consecutive layers of the same request
        (e.g. line manager AND department head), approving the lowest layer they
        hold should also approve the layers directly above it that they hold, as
        long as there is no other person's layer in between.

        Returns the list of extra approval rows that were auto-approved.
        """
        from ..models import LeaveRequestApproval

        all_approvals = list(
            LeaveRequestApproval.objects.filter(leave_request=leave_request)
            .select_related('signatory_layer')
        )
        if not all_approvals:
            return []

        # Distinct, ordered stages that actually exist for this request.
        stages = sorted({self._approval_stage_index(a) for a in all_approvals})

        # Rows the current user holds, grouped by stage.
        mine_by_stage = {}
        for approval in all_approvals:
            if current_employee.pk in (
                approval.signatory_employee_id,
                approval.department_lead_id,
                approval.line_manager_id,
            ):
                mine_by_stage.setdefault(self._approval_stage_index(approval), []).append(approval)

        acted_stages = [
            stage for stage, rows in mine_by_stage.items()
            if any(r.status == 'Approved' for r in rows)
        ]
        if not acted_stages:
            return []

        cascaded = []
        idx = stages.index(min(acted_stages))
        while idx + 1 < len(stages):
            next_stage = stages[idx + 1]
            pending_rows = [r for r in mine_by_stage.get(next_stage, []) if r.status == 'Pending']
            if not pending_rows:
                # A layer held by someone else (or nothing of ours) breaks the chain.
                break
            for row in pending_rows:
                if not row._can_user_act_now():
                    continue
                row.status = 'Approved'
                row.comments = comments or 'Approved'
                row.action_taker = True
                row.save()  # runs the same model-level cascade as a manual approval
                row.refresh_from_db()
                if row.status == 'Approved':
                    cascaded.append(row)
            idx += 1
        return cascaded

    @staticmethod
    def _is_closed_to_this_user(leave_request, employee):
        """A decided request is closed to everyone except the top layer of ITS OWN
        approval chain, and only while it is Approved or Rejected (they may override).
        A Cancelled request is closed to all."""
        if leave_request.status == 'Pending':
            return False
        if leave_request.status in ('Approved', 'Rejected'):
            return not leave_request.is_highest_signatory(employee)
        return True

    def approve_leave(self,request,current_employee,pk):
        from ..models import (
            LeaveRequestApproval, 
            CompanyLeaveSignatoryLayer
        )
        from ..serializers import (
            LeaveRequestApprovalSerializer
        )
        try:
            approval = get_object_or_404(LeaveRequestApproval, pk=pk)
            leave_request_data = {
                'leave_request_id': approval.leave_request.pk,
                'employee_name':approval.leave_request.employee.employee_full_name(),
                'employee_id':approval.leave_request.employee.employee_id,
                'start_date':approval.leave_request.leave_start_date,
                'end_date':approval.leave_request.leave_end_date
            }

            if self._is_closed_to_this_user(approval.leave_request, current_employee):
                return ({'error':f"Leave Request already {approval.leave_request.status}. Only Highest layer can override now","leave_request_data":leave_request_data},status.HTTP_400_BAD_REQUEST)
            
            if approval.line_manager:
                if approval.line_manager != current_employee:
                    return ({"error": "You are not authorized to approve this request","leave_request_data":leave_request_data},status.HTTP_403_FORBIDDEN)

                if not approval._can_user_act_now():
                    return ({"error": "You cannot approve this request at this time. Another line manager already decided it.","leave_request_data":leave_request_data},status.HTTP_400_BAD_REQUEST)
                
                approver_type = "Line Manager"
                approver_name = approval.line_manager.employee_id
                current_layer_info = "Line Manager"
            elif approval.department_lead:
                if approval.department_lead != current_employee:
                    return ({"error": "You are not authorized to approve this request","leave_request_data":leave_request_data},status.HTTP_403_FORBIDDEN)
            
                if not approval._can_user_act_now():
                    return ({"error": "You cannot approve this request at this time. Either the request got rejected/approved by line managers or you are not the current approver.","leave_request_data":leave_request_data},status.HTTP_400_BAD_REQUEST)
                
                approver_type = "Department Head"
                approver_name = approval.department_lead.employee_id
                current_layer_info = "Department Head"

            elif approval.signatory_layer:
                if approval.signatory_employee != current_employee:
                    return ({"error": "You are not authorized to approve this request","leave_request_data":leave_request_data},status.HTTP_403_FORBIDDEN)
                
                if not approval._can_user_act_now():
                    return ({"error": "You cannot approve this request at this time. Either the request got rejected/approved by previous signatory layers or you are not the current approver.","leave_request_data":leave_request_data},status.HTTP_400_BAD_REQUEST)
                
                approver_type = f"Signatory Layer {approval.signatory_layer.signatory_layer}"
                approver_name = approval.signatory_employee.employee_id
                current_layer_info = f"Layer {approval.signatory_layer.signatory_layer}"
            else:
                return ({"error": "Invalid approval record","leave_request_data":leave_request_data},status.HTTP_400_BAD_REQUEST)
        
            # Get old data for change tracking
            old_data = LeaveRequestApprovalSerializer(approval,context={'request': request}).data
            
            comments = request.data.get('comments', 'Approved')
            
            with transaction.atomic():
                # Store information before changing status
                leave_request = approval.leave_request
                employee = leave_request.employee
                leave_dates = f"{leave_request.leave_start_date} to {leave_request.leave_end_date}"
                employee_location = employee.employee_working_location
                
                # Update approval status
                approval.status = 'Approved'
                approval.comments = comments
                approval.save()  # This triggers model-level logic

                # If this user also holds the layers directly above the one they
                # just approved, approve those too (consecutive-layer cascade).
                cascaded_approvals = self._cascade_consecutive_self_approvals(
                    leave_request, current_employee, comments
                )

                # The model decides when the request is final (every row approved, or
                # the top layer of THIS request's chain approved); read its verdict.
                leave_request.refresh_from_db()
                all_approvals = LeaveRequestApproval.objects.filter(leave_request=leave_request)
                pending_approvals = all_approvals.filter(status='Pending')
                all_approvals_complete = leave_request.status == 'Approved'
                
                if all_approvals_complete:
                    try:
                        self.bypass_leave_approvals(all_approvals)
                        link = notification_service.generate_link(f'leave-management/my-leave-requests/{leave_request.id}')
                        
                        title = "Your Leave Request has been Approved"
                        description = f"Your leave request from {leave_dates} for {leave_request.leave_policy.leave_type} ({leave_request.leave_days} days) has been approved."
                        
                        notification = notification_service.create_notification(
                            title=title,
                            description=description,
                            link=link,
                            company=employee.employee_company
                        )
                        
                        notification_service.send_to_user(notification, employee.employee_id)
                        
                    except Exception as e:
                        print(f"Error sending final approval notification: {str(e)}")
                    
                    response_message = "Leave request fully approved successfully"
                    
                else:
                    # 2. Notify next approval layers
                    try:
                        pending_dept_approvals = pending_approvals.filter(department_lead__isnull=False)
                        pending_line_mgr_approvals = pending_approvals.filter(line_manager__isnull=False)
                        pending_signatory_approvals = pending_approvals.filter(signatory_layer__isnull=False)  
                        
                        if pending_approvals.exists():
                            next_approvers_to_notify = []
                            
                            # Determine next approval layer based on current approval type
                            if approval.line_manager:
                                # Line manager approved - check what's next
                                if pending_dept_approvals.exists():
                                    # Notify department heads next
                                    for dept_approval in pending_dept_approvals:
                                        next_approvers_to_notify.append({
                                            'approval': dept_approval,
                                            'type': 'Department Head',
                                            'layer_number': None
                                        })
                                elif pending_signatory_approvals.exists():
                                    # No dept head, go to first signatory layer
                                    first_signatory = pending_signatory_approvals.order_by('signatory_layer__signatory_layer').first()
                                    if first_signatory:
                                        first_layer_num = first_signatory.signatory_layer.signatory_layer
                                        first_layer_approvals = pending_signatory_approvals.filter(
                                            signatory_layer__signatory_layer=first_layer_num
                                        )
                                        for sig_approval in first_layer_approvals:
                                            next_approvers_to_notify.append({
                                                'approval': sig_approval,
                                                'type': f'Signatory Layer {first_layer_num}',
                                                'layer_number': first_layer_num
                                            })
                            
                            elif approval.department_lead:
                                # Department head approved - notify first signatory layer
                                if pending_signatory_approvals.exists():
                                    first_signatory = pending_signatory_approvals.order_by('signatory_layer__signatory_layer').first()
                                    if first_signatory:
                                        first_layer_num = first_signatory.signatory_layer.signatory_layer
                                        first_layer_approvals = pending_signatory_approvals.filter(
                                            signatory_layer__signatory_layer=first_layer_num
                                        )
                                        for sig_approval in first_layer_approvals:
                                            next_approvers_to_notify.append({
                                                'approval': sig_approval,
                                                'type': f'Signatory Layer {first_layer_num}',
                                                'layer_number': first_layer_num
                                            })
                            
                            elif approval.signatory_layer:
                                # Signatory approved - find next signatory layer
                                current_layer_num = approval.signatory_layer.signatory_layer
                                next_layer_approvals = pending_signatory_approvals.filter(
                                    signatory_layer__signatory_layer__gt=current_layer_num
                                ).order_by('signatory_layer__signatory_layer')
                                
                                if next_layer_approvals.exists():
                                    next_layer_num = next_layer_approvals.first().signatory_layer.signatory_layer
                                    next_layer_approvals_filtered = next_layer_approvals.filter(
                                        signatory_layer__signatory_layer=next_layer_num
                                    )
                                    for sig_approval in next_layer_approvals_filtered:
                                        next_approvers_to_notify.append({
                                            'approval': sig_approval,
                                            'type': f'Signatory Layer {next_layer_num}',
                                            'layer_number': next_layer_num
                                        })
                            
                            # Send notifications to identified approvers
                            title = "Leave Approval Required"
                            for notif_data in next_approvers_to_notify:
                                next_approval = notif_data['approval']
                                layer_type = notif_data['type']
                                
                                description = f"Leave request from {leave_request.employee.employee_id} for {leave_request.leave_policy.leave_type} ({leave_request.leave_days} days, {leave_request.leave_start_date} to {leave_request.leave_end_date}) is now ready for your approval."
                                
                                notification_link = notification_service.generate_link(f'leave-management/employee-leave-management/{leave_request.id}?company={leave_request.employee.employee_company.id}')
                                
                                notification = notification_service.create_notification(
                                    title=title,
                                    description=description,
                                    link=notification_link,
                                    company=leave_request.employee.employee_company
                                )
                                
                                if next_approval.signatory_employee:
                                    notification_service.send_to_user(notification, next_approval.signatory_employee.employee_id)
                                elif next_approval.department_lead:
                                    notification_service.send_to_user(notification, next_approval.department_lead.employee_id)
                                elif next_approval.line_manager:
                                    notification_service.send_to_user(notification, next_approval.line_manager.employee_id)
                            
                    except Exception as e:
                        print(f"Error notifying next approval layers: {str(e)}")
                    
                    response_message = f"Leave request approved by {approver_type}. Additional approvals pending."
                
                # Log the action
                new_data = LeaveRequestApprovalSerializer(approval,context={'request': request}).data
                changes = self._get_changes(old_data, new_data)
                
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='LeaveRequestApproval',
                    record_id=pk,
                    changes=changes
                )
                
                return ({
                    "message": response_message,
                    "leave_status": "Approved" if all_approvals_complete else "Pending",
                    "approved_by": approver_type,
                    "is_final_approval": all_approvals_complete,
                    "cascaded_layers": len(cascaded_approvals),
                    "approver": approver_name,
                    "pending_approvals": pending_approvals.count(),
                    'leave_request_id': approval.leave_request.pk,
                    'employee_name':approval.leave_request.employee.employee_full_name(),
                    'employee_id':approval.leave_request.employee.employee_id,
                    'start_date':approval.leave_request.leave_start_date,
                    'end_date':approval.leave_request.leave_end_date

                },status.HTTP_200_OK)


        except Exception as e:
            return ({'error':f'Error in approving leave approval: {str(e)}',"leave_request_data":leave_request_data},status.HTTP_400_BAD_REQUEST)
        
    def reject_leave(self,request,current_employee,pk):
        
        try:
            from ..models import (
                LeaveRequestApproval, 
                CompanyLeaveSignatoryLayer
            )
            from ..serializers import (
                LeaveRequestApprovalSerializer
            )
            approval = get_object_or_404(LeaveRequestApproval, pk=pk)
            leave_request_data = {
                'leave_request_id': approval.leave_request.pk,
                'employee_name':approval.leave_request.employee.employee_full_name(),
                'employee_id':approval.leave_request.employee.employee_id,
                'start_date':approval.leave_request.leave_start_date,
                'end_date':approval.leave_request.leave_end_date
            }
            if self._is_closed_to_this_user(approval.leave_request, current_employee):
                return ({'error':f"Leave Request already {approval.leave_request.status}. Only Highest layer can override now","leave_request_data":leave_request_data},status.HTTP_400_BAD_REQUEST)
            
            # Check if user is authorized to reject this request
            if approval.line_manager:
                if approval.line_manager != current_employee:
                    return ({"error": "You are not authorized to reject this request","leave_request_data":leave_request_data},status.HTTP_403_FORBIDDEN)
                rejector_type = "Line Manager"
                rejector_name = approval.line_manager.employee_id
            elif approval.department_lead:
                if approval.department_lead != current_employee:
                    return ({"error": "You are not authorized to reject this request","leave_request_data":leave_request_data},status.HTTP_403_FORBIDDEN)
                rejector_type = "Department Head"
                rejector_name = approval.department_lead.employee_id
            elif approval.signatory_layer:
                if approval.signatory_employee != current_employee:
                    return ({"error": "You are not authorized to reject this request","leave_request_data":leave_request_data},status.HTTP_403_FORBIDDEN)
                rejector_type = f"Signatory Layer {approval.signatory_layer.signatory_layer}"
                rejector_name = approval.signatory_employee.employee_id
            else:
                return ({"error": "Invalid approval record","leave_request_data":leave_request_data},status.HTTP_400_BAD_REQUEST)
            
            if not approval._can_user_act_now():
                return ({"error": "You cannot reject this request at this time. Either the request got rejected/approved by previous signatory layers or you are not the current approver.","leave_request_data":leave_request_data},status.HTTP_403_FORBIDDEN)

            # Get old data for change tracking
            old_data = LeaveRequestApprovalSerializer(approval,context={'request': request}).data
            
            # Comments required for rejection
            comments = request.data.get('comments')
            if not comments:
                return ({"error": "Rejection reason is required","leave_request_data":leave_request_data},status.HTTP_400_BAD_REQUEST)
            
            with transaction.atomic():
                # Store information before changing status
                leave_request = approval.leave_request
                employee = leave_request.employee
                leave_dates = f"{leave_request.leave_start_date} to {leave_request.leave_end_date}"
                
                # Update approval status
                approval.status = 'Rejected'
                approval.comments = comments
                approval.save()
                
                # Always update leave request status to Rejected when any approval is rejected
                leave_request.status = 'Rejected'
                leave_request.save()
                
                # Send detailed rejection notification to employee
                try:
                    title = "Leave Request Rejected"
                    description = f"Your leave request from {leave_dates} for {leave_request.leave_policy.leave_type} has been rejected by {rejector_name} ({rejector_type}). Reason: {comments}"
                    
                    link = notification_service.generate_link(f'leave-management/my-leave-requests/{leave_request.id}')
                    
                    notification = notification_service.create_notification(
                        title=title,
                        description=description,
                        link=link,  
                        company=employee.employee_company  
                    )
                    notification_service.send_to_user(notification, employee.employee_id)
                    
                except Exception as e:
                    logger.error(f"Error sending rejection notification: {str(e)}")
                
                # Get updated data for audit logging
                new_data = LeaveRequestApprovalSerializer(approval,context={'request': request}).data
                changes = self._get_changes(old_data, new_data)
                
                # Log the update action
                self.log_action(
                    request=request,
                    action='UPDATE',
                    model_name='LeaveRequestApproval',
                    record_id=pk,
                    changes=changes
                )
                
                return ({
                    "message": "Leave request rejected successfully",
                    "leave_status": "Rejected",
                    "rejected_by": rejector_type,
                    "rejector": rejector_name,
                    "rejection_reason": comments,
                    'leave_request_id': approval.leave_request.pk,
                    'employee_name':approval.leave_request.employee.employee_full_name(),
                    'employee_id':approval.leave_request.employee.employee_id,
                    'start_date':approval.leave_request.leave_start_date,
                    'end_date':approval.leave_request.leave_end_date
                },status.HTTP_200_OK)
            
        except Exception as e:
            return ({'error':f'Error in rejecting leave approval: {str(e)}',"leave_request_data":leave_request_data},status.HTTP_400_BAD_REQUEST)

    def _validate_override(self, current_employee, pk, required_leave_status):
        """Shared guard for override actions. Returns (approval, None) on success or
        (None, (payload, http_status)) on failure.

        `required_leave_status` may be a single status or a list of accepted
        statuses (e.g. a partially-approved request is still 'Pending' when the
        last layer decides to jump the queue)."""
        from ..models import LeaveRequestApproval
        if isinstance(required_leave_status, str):
            required_leave_status = [required_leave_status]
        approval = get_object_or_404(LeaveRequestApproval, pk=pk)
        leave_request_data = {
            'leave_request_id': approval.leave_request.pk,
            'employee_name': approval.leave_request.employee.employee_full_name(),
            'employee_id': approval.leave_request.employee.employee_id,
            'start_date': approval.leave_request.leave_start_date,
            'end_date': approval.leave_request.leave_end_date,
        }
        if not approval.signatory_layer or not approval.leave_request.is_highest_signatory(approval.signatory_employee):
            return None, ({"error": "Only the highest signatory layer can override a decision.",
                           "leave_request_data": leave_request_data}, status.HTTP_403_FORBIDDEN)
        if approval.signatory_employee != current_employee:
            return None, ({"error": "You are not authorized to override this request.",
                           "leave_request_data": leave_request_data}, status.HTTP_403_FORBIDDEN)
        if approval.leave_request.status not in required_leave_status:
            return None, ({"error": f"Nothing to override. Leave request is '{approval.leave_request.status}', "
                                    f"expected one of {required_leave_status}.",
                           "leave_request_data": leave_request_data}, status.HTTP_400_BAD_REQUEST)
        return approval, None

    @staticmethod
    def _reset_then(approval, action):
        """Reset the approval row to Pending and run `action` in one transaction, so a
        refused or failed action does not leave the row reset."""
        with transaction.atomic():
            approval.status = 'Pending'
            approval.save()
            payload, http_status = action()
            if http_status >= 400:
                transaction.set_rollback(True)
        return payload, http_status

    def override_approve_leave(self, request, current_employee, pk):
        """Highest layer approves a leave request that was already Rejected by a lower
        layer, or jumps the queue on a still-Pending request that lower layers
        haven't finished approving."""
        approval, error = self._validate_override(current_employee, pk, ['Rejected', 'Pending'])
        if error:
            return error
        # Reset this row to Pending so the highest-layer approval cascade
        # (_highest_layer_approve_override) runs through the normal approve_leave path.
        return self._reset_then(approval, lambda: self.approve_leave(request, current_employee, pk))

    def override_reject_leave(self, request, current_employee, pk):
        """Highest layer rejects a leave request that was already fully Approved, or
        jumps the queue on a still-Pending request that lower layers haven't
        finished approving."""
        approval, error = self._validate_override(current_employee, pk, ['Approved', 'Pending'])
        if error:
            return error
        if not request.data.get('comments'):
            return ({"error": "Rejection reason is required",
                     "leave_request_data": {
                         'leave_request_id': approval.leave_request.pk,
                         'employee_name': approval.leave_request.employee.employee_full_name(),
                         'employee_id': approval.leave_request.employee.employee_id,
                         'start_date': approval.leave_request.leave_start_date,
                         'end_date': approval.leave_request.leave_end_date,
                     }}, status.HTTP_400_BAD_REQUEST)
        return self._reset_then(approval, lambda: self.reject_leave(request, current_employee, pk))

    def bypass_leave_approvals(self,leave_approval_requests):
        """Utility function to change status to bypass"""
        try:
            for approval in leave_approval_requests:
                if approval.status == 'Pending':
                    approval.status = 'Bypassed'
                    approval.save()
        except Exception as e:
            return ({'error':f'Error in marking leave approvals to bypass: {str(e)}'},status.HTTP_400_BAD_REQUEST)
    
    def employee_earned_leave_eligibility(self,employee):
        from ..models import CompanyLeavePolicy
        earned_leave_policy = CompanyLeavePolicy.objects.filter(
            company=employee.employee_company,
            include_earned_leave=True,
            is_active=True
        ).first()

        if not earned_leave_policy:
            return False
        
        current_date = timezone.now().date()
        joining_date = employee.employee_joining_date
        months_completed = (
            (current_date.year - joining_date.year) * 12
            + (current_date.month - joining_date.month)
        )
        if months_completed >= earned_leave_policy.employee_eligibilty:
            return True
        return False
    
    def create_leave_balance(self,employee,year,policy):
        """Utility function to create leave balance"""
        from ..models import EmployeeLeaveBalance
        year = ServiceLeaveManagementUtils.resolve_year(year)
        # Balances are per (employee, year, policy) -- without the policy filter the
        # row is only ever created for whichever policy the employee used first, and
        # every other policy then falls through the balance checks in clean().
        if not EmployeeLeaveBalance.objects.filter(employee=employee,year=year,leave_policy=policy).exists():
            EmployeeLeaveBalance.objects.create(
                employee=employee,
                year=year,
                leave_policy=policy,
                total_used_days = 0,
                leave_balance = policy.leave_days_per_year,
                carry_forward_balance = 0
            )

    def can_edit(self,current_employee,pk):
        from ..models import LeaveRequestApproval
        try:
            approval = LeaveRequestApproval.objects.select_related('leave_request').get(pk=pk)
            if approval.leave_request.status in ['Approved','Rejected','Cancelled']:
                return False
            if approval.line_manager:
                if approval.line_manager != current_employee:
                    return False
            elif approval.department_lead:
                if approval.department_lead != current_employee:
                    return False
                if not approval._can_user_act_now():
                    return False
            elif approval.signatory_layer:
                if approval.signatory_employee != current_employee:
                    return False
                if not approval._can_user_act_now():
                    return False
            else:
                return False
            return True
        except Exception as e:
            return False

    @transaction.atomic
    def edit_leave(self,request,current_employee : EmployeeBasicInformation,pk):
        from ..models import LeaveRequestApproval,CompanyLeaveSignatoryLayer
        try:
            payload = request.data

            leave_start_date = datetime.strptime(payload.get('leave_start_date'), "%Y-%m-%d").date()
            leave_end_date = datetime.strptime(payload.get('leave_end_date'), "%Y-%m-%d").date()

            approval = LeaveRequestApproval.objects.select_related('leave_request').get(pk=pk)
            leave_request = approval.leave_request

            if leave_start_date > leave_end_date:
                return ({'error':f'Leave start date cannot be greater than leave end date'},status.HTTP_400_BAD_REQUEST)

            if self._is_closed_to_this_user(approval.leave_request, current_employee):
                return ({'error':f"Leave Request already {approval.leave_request.status}. Cannot edit now"},status.HTTP_400_BAD_REQUEST)
            
            if approval.line_manager:
                if approval.line_manager != current_employee:
                    return ({"error": "You cannot edit now"},status.HTTP_403_FORBIDDEN)
                
            elif approval.department_lead:
                if approval.department_lead != current_employee:
                    return ({"error": "You cannot edit now"},status.HTTP_403_FORBIDDEN)
            
                if not approval._can_user_act_now():
                    return ({"error": "You cannot edit now"},status.HTTP_400_BAD_REQUEST)


            elif approval.signatory_layer:
                if approval.signatory_employee != current_employee:
                    return ({"error": "You cannot edit now"},status.HTTP_403_FORBIDDEN)
                
                if not approval._can_user_act_now():
                    return ({"error": "You cannot edit now"},status.HTTP_400_BAD_REQUEST)
            else:
                return ({"error": "Invalid approval record"},status.HTTP_400_BAD_REQUEST)
            
            title = "Leave Dates Adjusted"
            description = f"Your leave request dates have been adjusted from ({leave_request.leave_start_date} - {leave_request.leave_end_date}) to ({leave_start_date} - {leave_end_date}) by {current_employee.employee_full_name()}({current_employee.employee_id})"
            leave_request.leave_start_date = leave_start_date
            leave_request.leave_end_date = leave_end_date
            leave_request.save()
            link = notification_service.generate_link(f'leave-management/my-leave-requests/{leave_request.id}')
            notification = notification_service.create_notification(
                title=title,
                description=description,
                link=link,
                company=approval.leave_request.employee.employee_company
            )
            notification_service.send_to_user(notification, approval.leave_request.employee.employee_id)
            return ({'success':'Updated'},status.HTTP_200_OK)
        except Exception as e:
            return ({'error':f'Error in editing leave: {str(e)}'},status.HTTP_400_BAD_REQUEST)

    @staticmethod
    def get_employee_eligible_leave_policies(employee,year=None,include_details=False,allow_finished_leave_balance=False):
        from ..models import EmployeeLeaveBalance,CompanyLeavePolicy

        current_year = ServiceLeaveManagementUtils.resolve_year(year)

        policies = CompanyLeavePolicy.objects.filter(company=employee.employee_company,is_active=True)
        balances = EmployeeLeaveBalance.objects.filter(employee=employee,year=current_year,leave_policy__is_active=True).select_related('leave_policy')

        balance_map = {
            balance.leave_policy_id: balance
            for balance in balances
        }
        eligible_policies = []
        # Same rule the creation path gates special leave on, so a policy is never
        # offered here and then refused on submit, or hidden here when it would be
        # accepted.
        has_usable_regular_leave = ServiceLeaveManagementUtils.has_usable_regular_leave(
            employee, current_year
        )

        for policy in policies:
            policy_detail = {
                'id':policy.id,
                'leave_type':policy.leave_type
            }
            if include_details:
                policy_detail['terms_and_conditions'] = policy.terms_and_conditions
                policy_detail['leave_days_per_year'] = policy.leave_days_per_year
                policy_detail['allow_document_upload'] = policy.allow_document_upload
                policy_detail['allow_previous_date'] = policy.allow_previous_date

            if policy.include_earned_leave:
                if not ServiceLeaveManagementUtils.can_take_earned_leave(
                    employee,
                    policy
                ):
                    continue
            if policy.is_special_leave:
                if has_usable_regular_leave:
                    continue

                eligible_policies.append(policy_detail)
                continue
            balance = balance_map.get(policy.id)

            # Offer a policy only when it has days a request could actually draw on;
            # callers that want the full list regardless pass allow_finished_leave_balance.
            if balance and (allow_finished_leave_balance
                            or ServiceLeaveManagementUtils.usable_leave_days(
                                employee, balance, current_year) > 0):
                eligible_policies.append(policy_detail)

        return eligible_policies
    @staticmethod
    def build_leave_request_preview(employee, leave_policy, start_date, end_date, exclude_pk=None):
        """What a leave over this date range would charge, per balance year.

        Built from an unsaved LeaveRequest so the day count comes from the same
        holiday-aware splitting that clean() and the balance deduction use. Nothing
        is written: evaluate_year_balances() is called read-only, so previewing a
        range never creates balance rows for a leave the employee may not file.

        The per-year rows carry the same keys as the single-year policy breakdown
        endpoint, so one UI component renders either.
        """
        from ..models import LeaveRequest

        if end_date < start_date:
            raise ValidationError("Leave end date cannot be before start date.")

        draft = LeaveRequest(
            employee=employee,
            leave_policy=leave_policy,
            leave_start_date=start_date,
            leave_end_date=end_date,
            leave_days=0,
            status='Pending',
        )

        year_rows = draft.evaluate_year_balances(exclude_pk=exclude_pk)
        # Years the range touches but charges nothing to (a boundary day that falls
        # on a holiday) would render as an empty ledger, so they are not reported.
        charged_rows = [row for row in year_rows if row['days_in_year'] > 0]
        leave_days = sum(row['days_in_year'] for row in year_rows)

        overlapping = LeaveRequest.objects.filter(
            employee=employee,
            status__in=['Pending', 'Approved'],
            leave_start_date__lte=end_date,
            leave_end_date__gte=start_date,
        )
        if exclude_pk is not None:
            overlapping = overlapping.exclude(pk=exclude_pk)
        overlapping_request = overlapping.first()

        blocking_reason = None
        if leave_days == 0:
            blocking_reason = (
                "The selected date range contains only company holidays or "
                "non-working days."
            )
        elif overlapping_request is not None:
            blocking_reason = (
                f"This leave request overlaps with an existing leave request "
                f"with id: {overlapping_request.pk}"
            )
        else:
            short = [row for row in charged_rows if not row['fits']]
            if short:
                # clean() names the year whenever the range touches more than one,
                # so the same test is used here to keep the two messages identical.
                blocking_reason = LeaveRequest.balance_shortfall_message(short[0], len(year_rows) > 1)

        return {
            'leave_days': leave_days,
            'leave_start_date': start_date,
            'leave_end_date': end_date,
            'spans_multiple_years': len(charged_rows) > 1,
            'can_submit': blocking_reason is None,
            'blocking_reason': blocking_reason,
            'overlapping_request_id': overlapping_request.pk if overlapping_request else None,
            'years': charged_rows,
        }

    @staticmethod
    def parse_preview_dates(start_value, end_value):
        """Parse the preview's date params, reporting bad input as a 400."""
        if not start_value or not end_value:
            raise ValidationError("Leave start date and end date are required")
        try:
            start_date = datetime.strptime(start_value, "%Y-%m-%d").date()
            end_date = datetime.strptime(end_value, "%Y-%m-%d").date()
        except (TypeError, ValueError):
            raise ValidationError("Dates must be in YYYY-MM-DD format")
        return start_date, end_date
