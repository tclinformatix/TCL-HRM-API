from system_manager.utils.audit_log import AuditLogMixin
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.private_user_data import PrivateUserData
from business_company.serializers import CompanyListSerializer
from employee.models import EmployeeBasicInformation
from .utils_service_leavel_management import ServiceLeaveManagementUtils
from ..models import LeaveRequest,CompanyLeavePolicy,EmployeeLeaveBalance,LeaveRequestDocuments,LeaveRequestApproval,CompanyLeaveSignatoryLayer
from django.utils import timezone
from system_manager.utils.pagination import Pagination
from ..serializer.employee_leave_serializer import EmployeeLeaveRequestListSerializer,EmployeeLeaveRequestDetailSerializer,EmployeeLeaveRequestSerializer
import logging
from django.db import transaction
from rest_framework.exceptions import ValidationError
from datetime import datetime
from notification.utils.service import notification_service
from django.shortcuts import get_object_or_404
import os
from ..report_generators.generate_pdf_leave_requests import LeaveRequestPDFGenerator
from datetime import timedelta,time

logger = logging.getLogger(__name__)


class EmployeeLeaveRequestUtils(AuditLogMixin):

    def __init__(self,request):
        self.request = request
        self.companies,self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def utils(self):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static","false")
        leave = self.request.query_params.get("leave","false")

        if static == "true":
            builder.add_serializer("companies",self.companies,CompanyListSerializer)
            builder.add_choices("status",LeaveRequest.STATUS_CHOICES)
        if leave == "true":
            builder.add_employee_eligible_leave_policies(key="leave",limit=20,logged_in_employee=True,requested_employee=None)

        return builder.build()

    def get_employee_leave_policy_breakdown(self):
        try:
            leave_policy_id = self.request.query_params.get("leave_policy_id")
            if not leave_policy_id:
                raise ValidationError("Leave Policy ID is required")
            # Per balance-year: defaults to the current year but accepts the year the
            # employee is booking into, so the numbers shown match what
            # LeaveRequest.clean() will validate the request against.
            year = self.request.query_params.get("year")
            try:
                current_year = int(year) if year else timezone.now().year
            except (TypeError, ValueError):
                raise ValidationError("Year must be a valid four digit year")
            leave_policy = CompanyLeavePolicy.objects.get(id=leave_policy_id)
            employee = EmployeeBasicInformation.objects.select_related('employee_company','employee_working_location').get(employee_id=self.request.user.username)
            PrivateUserData.can_action(self.request,employee.employee_company.pk,employee.employee_working_location_id)
            try:
                employee_leave_balance = EmployeeLeaveBalance.objects.get(employee=employee,year=current_year,leave_policy=leave_policy)
            except EmployeeLeaveBalance.DoesNotExist:
                employee_leave_balance = EmployeeLeaveBalance.objects.create(employee=employee,year=current_year,leave_policy=leave_policy,total_used_days=0,leave_balance=leave_policy.leave_days_per_year)
            # Same rule as LeaveRequest.clean(): every pending day in the year is a
            # hard reservation, so the UI and the create/update API never disagree.
            pending_leave_days = LeaveRequest.get_pending_days(employee, leave_policy, current_year)

            # Carried-over and used days are reported alongside the entitlement so the
            # figures reconcile on screen: entitlement + carry forward - used = balance.
            # Without them a carried-over balance looks like it exceeds the entitlement
            # for no visible reason.
            available_balance = employee_leave_balance.get_available_balance()
            leave_breakdown = {
                'annual_leave_entitlement': leave_policy.leave_days_per_year,
                'carry_forward_balance': employee_leave_balance.get_applied_carry_forward(),
                'total_used_days': employee_leave_balance.total_used_days,
                'current_leave_balance': available_balance,
                'pending_leave_days': pending_leave_days,
                'year': current_year,
                'usable_leave_days': max(
                    0,
                    available_balance - pending_leave_days
                )
            }
            return leave_breakdown
        except Exception:
            raise

    def get_leave_request_preview(self):
        """Per-year breakdown for a date range the employee is about to request.

        Unlike get_employee_leave_policy_breakdown(), which answers "how do I stand
        in one year", this answers "would this specific leave be accepted" -- and for
        a leave crossing a year boundary that is a question about each year it
        touches, since the balances are never pooled.
        """
        try:
            leave_policy_id = self.request.query_params.get("leave_policy_id")
            if not leave_policy_id:
                raise ValidationError("Leave Policy ID is required")
            start_date, end_date = ServiceLeaveManagementUtils.parse_preview_dates(
                self.request.query_params.get("leave_start_date"),
                self.request.query_params.get("leave_end_date"),
            )
            # Editing an existing request must not count its own pending days
            # against itself.
            exclude_pk = self.request.query_params.get("leave_request_id") or None

            leave_policy = CompanyLeavePolicy.objects.get(id=leave_policy_id)
            employee = EmployeeBasicInformation.objects.select_related(
                'employee_company', 'employee_working_location',
            ).get(employee_id=self.request.user.username)
            PrivateUserData.can_action(
                self.request,
                employee.employee_company.pk,
                employee.employee_working_location_id,
            )
            return ServiceLeaveManagementUtils.build_leave_request_preview(
                employee, leave_policy, start_date, end_date, exclude_pk=exclude_pk,
            )
        except Exception:
            raise

    def get_employee_leave_balances(self):
        try:
            year = self.request.query_params.get('year')
            try:
                year = int(year) if year else timezone.now().year
            except (TypeError, ValueError):
                raise ValidationError("Year must be a valid four digit year")
            employee = EmployeeBasicInformation.objects.select_related('employee_company','employee_working_location').get(employee_id=self.request.user.username)
            PrivateUserData.can_action(self.request,employee.employee_company.pk,employee.employee_working_location_id)
            leave_policies = ServiceLeaveManagementUtils.get_employee_eligible_leave_policies(employee,year,include_details=True,allow_finished_leave_balance=True)

            # One query for every policy's balance instead of one per policy.
            balance_map = {
                balance.leave_policy_id: balance
                for balance in EmployeeLeaveBalance.objects.select_related('leave_policy').filter(
                    employee=employee,
                    year=year,
                    leave_policy__id__in=[policy.get('id') for policy in leave_policies],
                )
            }

            data = []
            for policy in leave_policies:
                employee_leave_balance = balance_map.get(policy.get('id'))
                if employee_leave_balance:
                    # Pending days are reserved against the balance by
                    # LeaveRequest.clean(), so the usable figure shown here is what a
                    # new request will actually be allowed to draw on.
                    available_balance = employee_leave_balance.get_available_balance()
                    pending_leave_days = LeaveRequest.get_pending_days(
                        employee, employee_leave_balance.leave_policy, year
                    )
                    data.append({
                        'id':employee_leave_balance.id,
                        'year':employee_leave_balance.year,
                        'policy_name':policy.get('leave_type'),
                        'total_used_days':employee_leave_balance.total_used_days,
                        'annual_leave_entitlement':policy.get('leave_days_per_year'),
                        'carry_forward_balance':employee_leave_balance.get_applied_carry_forward(),
                        'leave_balance':available_balance,
                        'pending_leave_days':pending_leave_days,
                        'usable_leave_days':max(0, available_balance - pending_leave_days),
                    })
            return data
        except Exception:
            raise

    def fetch_employee_leave_requests(self):
        try:
            employee = EmployeeBasicInformation.objects.select_related('employee_company','employee_working_location').get(employee_id=self.request.user.username)
            PrivateUserData.can_action(self.request,employee.employee_company.pk,employee.employee_working_location_id)
            queryset = LeaveRequest.objects.filter(employee=employee).order_by('-created_at')
            leave_policy_id = self.request.query_params.get('leave_policy_id')
            status_ = self.request.query_params.get("status")
            start_date = self.request.query_params.get("start_date")
            end_date = self.request.query_params.get("end_date")
            search = self.request.query_params.get("search")

            if leave_policy_id:
                queryset = queryset.filter(leave_policy__id=leave_policy_id)
            if status_:
                queryset = queryset.filter(status=status_)
            if start_date:
                queryset = queryset.filter(leave_start_date__gte=start_date)
            if end_date:
                queryset = queryset.filter(leave_start_date__lte=end_date)
            if search:
                queryset = queryset.filter(leave_policy__leave_type__icontains=search)

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = EmployeeLeaveRequestListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            
            self.log_action(
                request=self.request,
                action='READ',
                model_name='LeaveRequest',
                record_id='all'
            )
            return data

        except Exception:
            raise

    def get_leave_details(self,pk):
        try:
            employee = self.request.user.employee_profile
            leave_request = get_object_or_404(LeaveRequest, pk=pk, employee=employee)
            PrivateUserData.can_action(self.request,leave_request.employee.employee_company.pk,leave_request.employee.employee_working_location_id)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='LeaveRequest',
                record_id=f'{pk}'
            )
            return EmployeeLeaveRequestDetailSerializer(leave_request,context={'request':self.request}).data
        except Exception:
            raise

    @staticmethod
    def _notify_new_request(leave_request_id):
        """Tell the employee and the first approvers about a new request. Runs after
        the request is committed, so a rolled-back request never notifies anyone and a
        notification failure can never undo a saved request."""
        try:
            leave_request = LeaveRequest.objects.select_related(
                'employee__employee_company', 'employee__employee_working_location', 'leave_policy',
            ).get(pk=leave_request_id)
            employee = leave_request.employee
            link = notification_service.generate_link(f'leave-management/my-leave-requests/{leave_request.id}')
        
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
                
                    link = notification_service.generate_link(f'leave-management/employee-leave-management/{leave_request.id}?company={leave_request.employee.employee_company.id}')
                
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
                
                    link = notification_service.generate_link(f'leave-management/employee-leave-management/{leave_request.id}?company={leave_request.employee.employee_company.id}')
                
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
                    
                        signatory_link = notification_service.generate_link(f'leave-management/employee-leave-management/{leave_request.id}?company={leave_request.employee.employee_company.id}')
                        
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

        except Exception:
            logger.exception("Could not send notifications for leave request %s", leave_request_id)

    @transaction.atomic
    def create_request(self):
        try:
            # Get the employee profile for the current user
            employee = self.request.user.employee_profile
            if not employee:
                raise ValueError("No employee profile found for this user")
            data = self.request.data.copy()
            data['employee'] = employee.employee_id
            current_date = timezone.now().date()

            leave_start_date = datetime.strptime(data.get('leave_start_date'), "%Y-%m-%d").date()
            if leave_start_date < current_date:
                if not ServiceLeaveManagementUtils.check_previous_date_leave_eligibility(data.get('leave_policy')):
                    raise ValidationError("You cannot take previous days leave")
                
            leave_policy_id = self.request.data.get('leave_policy')
            leave_policy = CompanyLeavePolicy.objects.get(id=leave_policy_id)

            if not leave_policy.is_active:
                raise ValidationError("Leave Policy no longer active")
            
            if leave_policy.include_earned_leave:
                if not ServiceLeaveManagementUtils.can_take_earned_leave(employee,leave_policy):
                    raise ValidationError("You are not eligible for this leave policy")
            elif leave_policy.is_special_leave:
                if not ServiceLeaveManagementUtils.has_no_regular_leave_balance(employee,leave_start_date):
                    raise ValidationError("Cannot take special leave, as other leave is available")

            serializer = EmployeeLeaveRequestSerializer(data=data,context={'request': self.request})

            service_leave_management = ServiceLeaveManagementUtils()
            service_leave_management.create_leave_balance(employee,data['leave_start_date'],leave_policy)
            service_leave_management.create_leave_balance(employee,data['leave_end_date'],leave_policy)

            try:
                logged_in_user = EmployeeBasicInformation.objects.get(employee_id=self.request.user.username)
            except EmployeeBasicInformation.DoesNotExist:
                logged_in_user  = None

            serializer.is_valid(raise_exception=True)
            leave_request = serializer.save(created_by=logged_in_user)
            documents = self.request.FILES.getlist('documents')

            for doc in documents:
                LeaveRequestDocuments.objects.create(
                    leave_request = leave_request,
                    document = doc
                )
            transaction.on_commit(lambda: self._notify_new_request(leave_request.pk))
        
            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='LeaveRequest',
                record_id=str(leave_request.id),
                changes=serializer.data
            )
            return EmployeeLeaveRequestDetailSerializer(leave_request,context={'request': self.request}).data
        except Exception:
            raise

    @transaction.atomic
    def update_request(self,pk):
        try:
            employee = self.request.user.employee_profile
            leave_request = get_object_or_404(LeaveRequest, pk=pk, employee=employee)
            PrivateUserData.can_action(self.request,leave_request.employee.employee_company.pk,leave_request.employee.employee_working_location_id)
            
            if leave_request.status != 'Pending':
                raise ValidationError(f"Cannot update leave request with status '{leave_request.status}'.")
            if LeaveRequestApproval.objects.filter(leave_request=leave_request,status__in=['Approved','Rejected']).exists():
                raise ValidationError(f"Cannot update leave request now, as already approved by signatory layers. You may cancel the request and apply for new one.")
            
            old_data = EmployeeLeaveRequestDetailSerializer(leave_request,context={'request': self.request}).data
            data = self.request.data.copy()
            data['employee'] = employee.employee_id

            current_date = timezone.now().date()
            leave_start_date = data.get('leave_start_date')
            leave_start_date = datetime.strptime(leave_start_date, "%Y-%m-%d").date()
            if leave_start_date != leave_request.leave_start_date:
                if leave_start_date < current_date:
                    if not ServiceLeaveManagementUtils.check_previous_date_leave_eligibility(data.get('leave_policy')):
                        raise ValidationError("You cannot take previous days leave")
            
            leave_policy_id = data.get('leave_policy')
            leave_policy = CompanyLeavePolicy.objects.get(id=leave_policy_id)
            if leave_request.leave_policy != leave_policy:
                if not leave_policy.is_active:
                    raise ValidationError("Leave Policy no longer active")
                if leave_policy.include_earned_leave:
                    if not ServiceLeaveManagementUtils.can_take_earned_leave(leave_request.employee,leave_policy):
                        raise ValidationError("You are not eligible for this leave policy")
                elif leave_policy.is_special_leave:
                    if not ServiceLeaveManagementUtils.has_no_regular_leave_balance(leave_request.employee,leave_start_date):
                        raise ValidationError("Cannot take special leave, as other leave is available")
            
            serializer = EmployeeLeaveRequestSerializer(leave_request, data=data, partial=True,context={'request': self.request})
            serializer.is_valid(raise_exception=True)
            policy_changed = leave_request.leave_policy != leave_policy
            leave_request = serializer.save()
            if policy_changed:
                leave_request.rebuild_approval_records()
            removed_docs = self.request.data.getlist('removed_docs', []) if hasattr(self.request.data, 'getlist') else self.request.data.get('removed_docs', [])
            for doc in removed_docs:
                file = LeaveRequestDocuments.objects.get(pk=doc)
                path = file.document.path
                if os.path.isfile(path):
                    os.remove(path)
                file.delete()
            documents = self.request.FILES.getlist('documents')
            for doc in documents:
                LeaveRequestDocuments.objects.create(
                    leave_request=leave_request,
                    document=doc
                )
            new_data = serializer.data
            changes = self._get_changes(old_data, new_data)
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='LeaveRequest',
                record_id=pk,
                changes=changes
            )
            leave_request.refresh_from_db()
            return EmployeeLeaveRequestDetailSerializer(leave_request,context={'request': self.request}).data
        except Exception:
            raise

    @transaction.atomic
    def cancel_request(self,pk):
        try:
            employee = self.request.user.employee_profile
            leave_request = get_object_or_404(LeaveRequest, pk=pk, employee=employee)
            PrivateUserData.can_action(self.request,leave_request.employee.employee_company.pk,leave_request.employee.employee_working_location_id)
            if leave_request.status not in ('Pending', 'Approved'):
                raise ValidationError(f"Already {leave_request.status}")

            if not leave_request.can_be_cancelled_by_owner():
                cutoff_date = leave_request.leave_start_date - timedelta(days=1)
                raise ValidationError(f"Cannot cancel leave request. Cancellation is only allowed until 11:59 PM on {cutoff_date.strftime('%d %B %Y')}")
            
            old_data = EmployeeLeaveRequestDetailSerializer(leave_request,context={'request': self.request}).data
            leave_request.status = 'Cancelled'
            leave_request.save(update_fields=['status'])
            new_data = EmployeeLeaveRequestDetailSerializer(leave_request,context={'request': self.request}).data
            changes = self._get_changes(old_data,new_data)
            self.log_action(
                request=self.request,
                action='CANCELLED',
                model_name='LeaveRequest',
                record_id=pk,
                changes=changes
            )
            leave_request.refresh_from_db()
            return EmployeeLeaveRequestDetailSerializer(leave_request,context={'request': self.request}).data
        except Exception:
            raise

    def download_leave_request_pdf(self,pk=None):
        try:
            leave_request=LeaveRequest.objects.get(id=pk)
            PrivateUserData.can_action(self.request,leave_request.employee.employee_company.pk,leave_request.employee.employee_working_location_id)
            pdf_generator = LeaveRequestPDFGenerator(request=self.request)
            response=pdf_generator.generate_pdf(leave_request=leave_request)
            self.log_action(
                request=self.request,
                action='EXPORT',
                model_name='LeaveRequest',
                record_id=pk
            )
            return response
        except Exception:
            raise

    