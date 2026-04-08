from employee.models import EmployeeBasicInformation
from django.utils import timezone
from datetime import timedelta
from django.shortcuts import get_object_or_404
from django.db import transaction
from rest_framework import status
from notification.utils.service import notification_service
from ..audit_utils import AuditLogMixin
from business_company.utils.utils_employee_specific_holiday_funcs import EmployeeSpecificHolidayUtil
from datetime import datetime
from django.utils.timezone import now
from datetime import timedelta,time
import os 

class ServiceLeaveManagementUtils(AuditLogMixin):

    def fetch_employee_leave_requests(self,request,employee_id):
        """Returns the latest 20 leave requests"""
        try:
            from ..models import LeaveRequest
            from ..serializers import LeaveRequestSerializer
            employee = EmployeeBasicInformation.objects.get(employee_id=employee_id)
            queryset = LeaveRequest.objects.filter(employee=employee).order_by('-created_at')[:20]
            serializer = LeaveRequestSerializer(queryset, many=True,context={'request': request})
            return serializer.data
        except Exception:
            raise
    
    @transaction.atomic
    def employee_requested_leave(self,request,leave_policy_id: str,leave_start_date: str,leave_end_date: str,leave_reason: str,employee_id: str,documents=None):
        from ..models import CompanyLeavePolicy,LeaveRequestDocuments, LeaveRequestApproval, CompanyLeaveSignatoryLayer
        from ..serializers import LeaveRequestSerializer,LeaveRequestDetailSerializer
        """Create leave request when employee want to create a request on his own"""
        try:
            employee = EmployeeBasicInformation.objects.get(employee_id=employee_id)
            current_date = now().date()
            leave_start_date = datetime.strptime(leave_start_date, "%Y-%m-%d").date()
            leave_end_date  = datetime.strptime(leave_end_date, "%Y-%m-%d").date()
            if leave_start_date < current_date:
                if not ServiceLeaveManagementUtils.check_previous_date_leave_eligibility(leave_policy_id):
                    return False, "You cannot take previous days leave"
            
            leave_policy = CompanyLeavePolicy.objects.get(id=leave_policy_id)
            if not leave_policy.is_active:
                return False, "Leave Policy no longer active"
            
            if leave_policy.include_earned_leave:
                if not ServiceLeaveManagementUtils.can_take_earned_leave(employee,leave_policy):
                    return False, "You are not eligible for this leave policy"
            elif leave_policy.is_special_leave:
                if not ServiceLeaveManagementUtils.has_no_regular_leave_balance(employee):
                    return False, 'Cannot take special leave, as other leave is available'
                
            data_body = {
                "leave_policy": leave_policy_id,
                "leave_start_date": leave_start_date,
                "leave_end_date": leave_end_date,
                "leave_reason": leave_reason,
                "employee": employee.employee_id
            }
            if documents:
                data_body['documents'] = documents
            serializer = LeaveRequestSerializer(data=data_body,context={'request': request})
            service_leave_management = ServiceLeaveManagementUtils()
            service_leave_management.create_leave_balance(employee,leave_start_date.year,leave_policy)
            service_leave_management.create_leave_balance(employee,leave_end_date.year,leave_policy)

            if serializer.is_valid():
                try:
                    leave_request = serializer.save()  
                    if documents:                  
                        for doc in documents:
                            LeaveRequestDocuments.objects.create(
                                leave_request = leave_request,
                                document = doc
                            )
                    try:
                        logged_in_user = EmployeeBasicInformation.objects.get(employee_id=request.user.username)
                    except:
                        logged_in_user  = None
                        
                    leave_request.created_by = logged_in_user
                    leave_request.save()
                    link = notification_service.generate_link(f'leave-management/employee-leave?id={leave_request.pk}')
                    employee_title = "Leave Request Submitted"
                    employee_notification = notification_service.create_notification(
                        title=employee_title,
                        link=link,
                        description=f"Your {leave_request.leave_policy.leave_type} leave request for {leave_request.leave_days} days has been submitted and is pending approval.",
                        company=employee.employee_company  
                    )
                    notification_service.send_to_user(employee_notification, employee.employee_id)
                    
                    # Send notifications to relevant approvers
                    employee_location = leave_request.employee.employee_working_location

                    pending_line_mgr_approvals = LeaveRequestApproval.objects.filter(
                        leave_request=leave_request,
                        line_manager__isnull=False,
                        status='Pending'
                    )
                    if pending_line_mgr_approvals.exists():
                        # Notify line managers first
                        title = "New Leave Request for Approval"
                        for approval in pending_line_mgr_approvals:
                            description = f"Leave request from {leave_request.employee.employee_id} ({leave_request.employee.employee_full_name()}) for {leave_request.leave_policy.leave_type} ({leave_request.leave_days} days, {leave_request.leave_start_date} to {leave_request.leave_end_date}) requires your approval as Line Manager."
                            
                            link = notification_service.generate_link(f'leave-management/leave-approval?id={approval.pk}')
                            
                            notification = notification_service.create_notification(
                                title=title,
                                link=link,
                                description=description,
                                company=employee.employee_company
                            )
                            
                            notification_service.send_to_user(notification, approval.line_manager.employee_id)

                    # If no line managers, check department heads
                    elif LeaveRequestApproval.objects.filter(
                        leave_request=leave_request,
                        department_lead__isnull=False,
                        status='Pending'
                    ).exists():
                        pending_dept_approvals = LeaveRequestApproval.objects.filter(
                            leave_request=leave_request,
                            department_lead__isnull=False,
                            status='Pending'
                        )
                        
                        title = "New Leave Request for Approval"
                        for approval in pending_dept_approvals:
                            description = f"Leave request from {leave_request.employee.employee_id} ({leave_request.employee.employee_full_name()}) for {leave_request.leave_policy.leave_type} ({leave_request.leave_days} days, {leave_request.leave_start_date} to {leave_request.leave_end_date}) requires your approval as Department Head."
                            
                            link = notification_service.generate_link(f'leave-management/leave-approval?id={approval.pk}')
                            
                            notification = notification_service.create_notification(
                                title=title,
                                link=link,
                                description=description,
                                company=employee.employee_company
                            )
                            
                            notification_service.send_to_user(notification, approval.department_lead.employee_id)

                    # If neither line manager nor dept head, notify first signatory layer
                    else:
                        first_approval = LeaveRequestApproval.objects.filter(
                            leave_request=leave_request,
                            signatory_layer__isnull=False,
                            status='Pending'
                        ).order_by('signatory_layer__signatory_layer').first()

                        if first_approval:
                            # Get the layer number of the first approval
                            first_layer_num = first_approval.signatory_layer.signatory_layer
                            
                            # Get ALL signatories in this first layer
                            first_layer_signatories = CompanyLeaveSignatoryLayer.objects.filter(
                                company_leave_policy=leave_request.leave_policy,
                                signatory_location=employee_location,
                                signatory_layer=first_layer_num
                            ).prefetch_related('signatories')

                            if not first_layer_signatories.exists():
                                first_layer_signatories = CompanyLeaveSignatoryLayer.objects.filter(
                                    company_leave_policy=leave_request.leave_policy,
                                    signatory_location__isnull=True,
                                    signatory_layer=first_layer_num
                                ).prefetch_related('signatories')

                            # Get all approvals for this layer
                            created_approvals = LeaveRequestApproval.objects.filter(
                                leave_request=leave_request,
                                signatory_layer__in=first_layer_signatories,
                                status='Pending'
                            )
                            
                            signatory_title = "New Leave Request for Approval"
                            for approval in created_approvals:
                                layer = approval.signatory_layer
                                signatory_description = f"Leave request from {leave_request.employee.employee_id} ({leave_request.employee.employee_full_name()}) for {leave_request.leave_policy.leave_type} ({leave_request.leave_days} days, {leave_request.leave_start_date} to {leave_request.leave_end_date}) requires your approval at layer {first_layer_num}."
                                
                                signatory_link = notification_service.generate_link(f'leave-management/leave-approval?id={approval.pk}')
                                    
                                signatory_notification = notification_service.create_notification(
                                    title=signatory_title,
                                    link=signatory_link,
                                    description=signatory_description,
                                    company=employee.employee_company
                                )
                                
                                if approval.signatory_employee and approval.signatory_employee != leave_request.employee:
                                    notification_service.send_to_user(signatory_notification, approval.signatory_employee.employee_id)
                                elif layer.signatory_department:
                                    department_employees = layer.signatory_department.employees.all()
                                    for dept_employee in department_employees:
                                        notification_service.send_to_user(signatory_notification, dept_employee.employee_id)
                except Exception as e:
                    return False, f"error: {str(e)}"
            
            data = {
                'leave_request_pk':leave_request.pk,
                'changes':serializer.data,
                'leave_request_details':LeaveRequestDetailSerializer(leave_request).data
            }
            return True,data

        except Exception:
            raise

    @transaction.atomic
    def employee_update_requested_leave(self,request,leave_request_pk,leave_policy_id,leave_start_date,leave_end_date,leave_reason,removed_docs=[],documents=[]):
        try:
            from ..models import LeaveRequest, LeaveRequestApproval,CompanyLeavePolicy,LeaveRequestDocuments
            from ..serializers import LeaveRequestSerializer
            employee = request.user.employee_profile
            leave_request = get_object_or_404(LeaveRequest, pk=leave_request_pk, employee=employee)
            try:
                logged_in_user = EmployeeBasicInformation.objects.get(employee_id=request.user.username)
            except:
                logged_in_user  = None
            leave_request.created_by = logged_in_user
            leave_request.save()

            if leave_request.status != 'Pending':
                return False, f"Cannot update leave request with status '{leave_request.status}'. You may delete the request and apply for new one."
            if LeaveRequestApproval.objects.filter(leave_request=leave_request,status__in=['Approved','Rejected']).exists():
                return False, f"Cannot update leave request now, as already approved by signatory layers. You may delete the request and apply for new one."
            
            old_data = LeaveRequestSerializer(leave_request,context={'request': request}).data
            current_date = now().date()
            leave_start_date = datetime.strptime(leave_start_date, "%Y-%m-%d").date()
            if leave_start_date != leave_request.leave_start_date:
                if leave_start_date < current_date:
                    if not ServiceLeaveManagementUtils.check_previous_date_leave_eligibility(leave_policy_id):
                        return False,"You cannot take previous days leave"
                    
            leave_policy = CompanyLeavePolicy.objects.get(id=leave_policy_id)
            if leave_request.leave_policy != leave_policy:
                if not leave_policy.is_active:
                    return False, "Leave Policy no longer active"
                
                if leave_policy.include_earned_leave:
                    if not ServiceLeaveManagementUtils.can_take_earned_leave(leave_request.employee,leave_policy):
                        return False, "You are not eligible for this leave policy"
                elif leave_policy.is_special_leave:
                    if not ServiceLeaveManagementUtils.has_no_regular_leave_balance(leave_request.employee):
                        return False, "Cannot take special leave, as other leave is available"
            data_body = {
                "leave_policy": leave_policy_id,
                "leave_start_date": leave_start_date,
                "leave_end_date": leave_end_date,
                "leave_reason": leave_reason,
                "employee": employee.employee_id
            }
            serializer = LeaveRequestSerializer(leave_request, data=data_body, partial=True,context={'request': request})
            if serializer.is_valid():
                serializer.save()
                for doc in removed_docs:
                    file = LeaveRequestDocuments.objects.get(pk=doc)
                    path = file.document.path
                    if os.path.isfile(path):
                        os.remove(path)
                    file.delete()
                for doc in documents:
                    LeaveRequestDocuments.objects.create(
                        leave_request=leave_request,
                        document=doc
                    )
                new_data = serializer.data
                changes = self._get_changes(old_data, new_data)
            
            data = {
                'changes':changes,
                'data':serializer.data
            }
            return True, data
        except Exception:
            raise
    
    @transaction.atomic
    def employee_cancel_requested_leave(self,request,leave_request_pk):
        try:
            from ..models import LeaveRequest,EmployeeLeaveBalance,LeaveRequestDocuments
            from ..serializers import LeaveRequestSerializer
            employee = request.user.employee_profile
            leave_request = get_object_or_404(LeaveRequest, pk=leave_request_pk, employee=employee)
            service_leave_management = ServiceLeaveManagementUtils()

            cutoff_date = leave_request.leave_start_date - timedelta(days=1)
            cutoff_datetime = timezone.make_aware(
                datetime.combine(cutoff_date, time(23, 59, 59))
            )
            if timezone.now() > cutoff_datetime and not leave_request.leave_policy.allow_previous_date:
                return False, f"Cannot cancel leave request. Cancellation is only allowed until 11:59 PM on {cutoff_date.strftime('%d %B %Y')}"
            old_data = LeaveRequestSerializer(leave_request,context={'request': request}).data

            if leave_request.status == 'Approved':
                leave_policy = leave_request.leave_policy
                if leave_request.leave_start_date.year != leave_request.leave_end_date.year:
                    days_per_year = service_leave_management.get_days_breakdown_for_year_interval()
                    for key,value in days_per_year.items():
                        try:
                            balance_for_prev_year = EmployeeLeaveBalance.objects.get(
                                employee = leave_request.employee,
                                leave_policy = leave_policy,
                                year = key
                            )
                            if balance_for_prev_year.total_used_days >= value:
                                balance_for_prev_year.total_used_days -= value
                                balance_for_prev_year.save()
                        except EmployeeLeaveBalance.DoesNotExist:
                            print(f"Warning: No leave balance record found for {leave_request.employee.employee_id} - {leave_policy.leave_type}")
                else:
                    employee_leave_balance = EmployeeLeaveBalance.objects.get(employee=leave_request.employee,year=leave_request.leave_start_date.year,leave_policy=leave_policy)
                    employee_leave_balance.total_used_days -= leave_request.leave_days
                    employee_leave_balance.save()
            new_data = LeaveRequestSerializer(leave_request,context={'request': request}).data
            changes = self._get_changes(old_data, new_data)

            docs = LeaveRequestDocuments.objects.filter(leave_request=leave_request)
            for doc in docs:
                path = doc.document.path
                if os.path.isfile(path):
                    os.remove(path)
                doc.delete()

            leave_request.delete()
            data = {
                'changes':changes,
                'data':"Cancelled Successfully"
            }
            return True, data
        except Exception:
            raise
    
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
    def calculate_leave_balance_for_year(current_year,employee:EmployeeBasicInformation):

        from service_leave_management.models import EmployeeLeaveBalance
        from service_leave_management.models import CompanyLeavePolicy
        try:
            leave_balance_dict={}
            employee_leave_balances = EmployeeLeaveBalance.objects.filter(employee=employee, year=current_year)
            for leave_balance in employee_leave_balances:
                if leave_balance.leave_policy.include_earned_leave:
                    leave_balance_dict[leave_balance.leave_policy.leave_type] = {
                        'total_allocated': leave_balance.leave_balance,
                        'used_leave': leave_balance.total_used_days,
                        'remaining_leave': ((leave_balance.leave_balance or 0) - (leave_balance.total_used_days or 0))
                    }
                else:
                    leave_balance_dict[leave_balance.leave_policy.leave_type] = {
                        'total_allocated': leave_balance.leave_policy.leave_days_per_year,
                        'used_leave': leave_balance.total_used_days,
                        'remaining_leave': ((leave_balance.leave_policy.leave_days_per_year or 0) - (leave_balance.total_used_days or 0))
                    }
            return leave_balance_dict
        except EmployeeLeaveBalance.DoesNotExist:
            leave_policies=CompanyLeavePolicy.objects.filter(company=employee.employee_company,is_active=True)
            for policy in leave_policies:
                leave_balance_dict[policy.leave_type] = {
                    'total_allocated': policy.leave_days_per_year,
                    'used_leave': 0,
                    'remaining_leave': policy.leave_days_per_year
                }
            return leave_balance_dict
    
    @staticmethod
    def get_company_leave_policies(company):
        from service_leave_management.models import CompanyLeavePolicy

        leave_policy_dict={}
        leave_policies=CompanyLeavePolicy.objects.filter(company=company,is_active=True)
        for policy in leave_policies:
            leave_policy_dict[policy.leave_type] = {
                'leave_type_pk':policy.pk,
                'leave_type':policy.leave_type,
                'leave_days_per_year': policy.leave_days_per_year,
                'max_carry_forward_days': policy.max_carry_forward_days,
                'is_paid': policy.is_paid,
                'terms_and_conditions': policy.terms_and_conditions,
            }
        return leave_policy_dict
    
    @staticmethod
    def has_no_regular_leave_balance(employee):
        from service_leave_management.models import EmployeeLeaveBalance

        current_year = timezone.now().year
        balances = EmployeeLeaveBalance.objects.filter(
            employee=employee,
            year=current_year,
            leave_policy__is_special_leave=False
        )
        if not balances.exists():
            return True
        
        return all(balance.leave_balance == 0 for balance in balances)
    
    @staticmethod
    def can_take_earned_leave(employee,leave_policy):

        current_date = timezone.now().year
        joining_date = employee.employee_joining_date
        months_completed = (
            (current_date.year - joining_date.year) * 12
            + (current_date.month - joining_date.month)
        )
        if months_completed >= leave_policy.employee_eligibilty:
            return True
        return False
        
    @staticmethod
    def update_attendance_record_on_approval(status,leave_policy,employee,leave_start_date,leave_end_date):

        from attendance.models import AttendanceRecord
        from business_company.models import Holiday
        current_date = leave_start_date
        while current_date <= leave_end_date:
            try:
                attendance_record = AttendanceRecord.objects.get(employee=employee, date=current_date)
                if hasattr(attendance_record, 'is_locked') and attendance_record.is_locked:
                    return {'error': f'Attendance for {current_date} is locked, cannot update.'}
                
                if status == 'Approved':
                    attendance_record.status = 'on leave'
                    if leave_policy.include_holidays:
                        attendance_record.status = 'on leave'
                    else:
                        if Holiday.is_date_off(employee.employee_company,current_date,employee.employee_working_location) or EmployeeSpecificHolidayUtil.employee_has_specific_holiday(employee,current_date):
                            attendance_record.status = 'holiday'
                        else:
                            attendance_record.status = 'on leave'
                    attendance_record.save()
                elif status in ['Cancelled','Rejected']:
                    attendance_record.status = 'absent'
                    attendance_record.save()

            except AttendanceRecord.DoesNotExist:
                attendance_record = AttendanceRecord.objects.create(
                    employee=employee,
                    date=current_date
                )
                if status == 'Approved':
                    attendance_record.status = 'on leave'
                    if leave_policy.include_holidays:
                        attendance_record.status = 'on leave'
                    else:
                        if Holiday.is_date_off(employee.employee_company,current_date,employee.employee_working_location) or EmployeeSpecificHolidayUtil.employee_has_specific_holiday(employee,current_date):
                            attendance_record.status = 'holiday'
                        else:
                            attendance_record.status = 'on leave'
                    attendance_record.save()
                elif status in ['Cancelled','Rejected']:
                    attendance_record.status = 'absent'
                    attendance_record.save()

            current_date += timedelta(days=1) 

        return {'success': 'Attendance updated for leave period.'}
    
    def approve_leave(self,request,current_employee,pk):
        from ..models import (
            LeaveRequestApproval, 
            CompanyLeaveSignatoryLayer
        )
        from ..serializers import (
            LeaveRequestApprovalSerializer
        )
        try:
            user_signatory_layers = CompanyLeaveSignatoryLayer.objects.filter(signatories=current_employee)
            is_highest_in_any = any(layer.is_highest_layer() for layer in user_signatory_layers)
            approval = get_object_or_404(LeaveRequestApproval, pk=pk)
            leave_request_data = {
                'leave_request_id': approval.leave_request.pk,
                'employee_name':approval.leave_request.employee.employee_full_name(),
                'employee_id':approval.leave_request.employee.employee_id,
                'start_date':approval.leave_request.leave_start_date,
                'end_date':approval.leave_request.leave_end_date
            }

            if approval.leave_request.status in ['Approved','Rejected','Cancelled'] and not is_highest_in_any:
                return ({'error':f"Leave Request already {approval.leave_request.status}. Only Highest layer can override now","leave_request_data":leave_request_data},status.HTTP_400_BAD_REQUEST)
            
            if approval.line_manager:
                if approval.line_manager != current_employee:
                    return ({"error": "You are not authorized to approve this request","leave_request_data":leave_request_data},status.HTTP_403_FORBIDDEN)
                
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
                
                # Check if ALL approvals are now complete
                all_approvals = LeaveRequestApproval.objects.filter(leave_request=leave_request)
                pending_approvals = all_approvals.filter(status='Pending')
                all_approvals_complete = not pending_approvals.exists()

                user_signatory_layers = CompanyLeaveSignatoryLayer.objects.filter(signatories=current_employee)
                is_highest_in_any = any(layer.is_highest_layer() for layer in user_signatory_layers)
                
                # Refresh to get updated status
                leave_request.refresh_from_db()
                
                if all_approvals_complete or is_highest_in_any:
                    try:
                        self.bypass_leave_approvals(all_approvals)
                        link = notification_service.generate_link(f'leave-management/employee-leave?id={approval.leave_request.pk}')
                        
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
                                
                                notification_link = notification_service.generate_link(f'leave-management/leave-approval?id={next_approval.pk}')
                                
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
            user_signatory_layers = CompanyLeaveSignatoryLayer.objects.filter(signatories=current_employee)
            is_highest_in_any = any(layer.is_highest_layer() for layer in user_signatory_layers)
            approval = get_object_or_404(LeaveRequestApproval, pk=pk)
            leave_request_data = {
                'leave_request_id': approval.leave_request.pk,
                'employee_name':approval.leave_request.employee.employee_full_name(),
                'employee_id':approval.leave_request.employee.employee_id,
                'start_date':approval.leave_request.leave_start_date,
                'end_date':approval.leave_request.leave_end_date
            }
            if approval.leave_request.status in ['Approved','Rejected','Cancelled'] and not is_highest_in_any:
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
                    
                    link = notification_service.generate_link(f'leave-management/employee-leave?id={approval.leave_request.pk}')
                    
                    notification = notification_service.create_notification(
                        title=title,
                        description=description,
                        link=link,  
                        company=employee.employee_company  
                    )
                    notification_service.send_to_user(notification, employee.employee_id)
                    
                    print(f"Rejection notification sent to employee {employee.employee_id} - rejected by {rejector_name} ({rejector_type})")
                    
                except Exception as e:
                    print(f"Error sending rejection notification: {str(e)}")
                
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
    
    def get_days_breakdown_for_year_interval(self,leave):
        """Util function to get breakdown of leave balance days per year"""
        days_per_year = {}
        prev_year_days = (31 - leave.leave_start_date.day) + 1
        current_year_days = (leave.leave_end_date.day - 1) + 1
        days_per_year[leave.leave_start_date.year] = prev_year_days
        days_per_year[leave.leave_end_date.year] = current_year_days
        return  days_per_year
    
    def create_leave_balance(self,employee,year,policy):
        """Utility function to create leave balance"""
        from ..models import EmployeeLeaveBalance
        if isinstance(year, str):
            year = datetime.strptime(year, '%Y-%m-%d').date().year
        if not EmployeeLeaveBalance.objects.filter(employee=employee,year=year).exists():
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
            user_signatory_layers = CompanyLeaveSignatoryLayer.objects.filter(signatories=current_employee)
            is_highest_in_any = any(layer.is_highest_layer() for layer in user_signatory_layers)

            if leave_start_date > leave_end_date:
                return ({'error':f'Leave start date cannot be greater than leave end date'},status.HTTP_400_BAD_REQUEST)

            if approval.leave_request.status in ['Approved','Rejected','Cancelled'] and not is_highest_in_any:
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
            link = notification_service.generate_link(f'leave-management/employee-leave?id={approval.leave_request.pk}')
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




