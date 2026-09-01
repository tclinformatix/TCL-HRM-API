from system_manager.utils.audit_log import AuditLogMixin
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.private_user_data import PrivateUserData
from business_company.serializers import CompanyListSerializer
from ..models import LeaveRequest,CompanyLeavePolicy,LeaveRequestDocuments,LeaveRequestApproval,CompanyLeaveSignatoryLayer,EmployeeLeaveBalance
from employee.models import EmployeeBasicInformation
from rest_framework.exceptions import ValidationError
from system_manager.utils.name_search import NameSearch
from django.db.models import Q
import os
from django.db import transaction
from system_manager.utils.pagination import Pagination
from ..serializer.leave_management_serializer import LeaveRequestListSerializer,LeaveRequestDetailSerializer,LeaveRequestSerializer,get_current_turn_approval
from .utils_service_leavel_management import ServiceLeaveManagementUtils
from notification.utils.service import notification_service
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.db.models import Sum

class LeaveManagement(AuditLogMixin):

    def __init__(self,request):
        self.request = request

    def utils(self):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static","false")
        leave = self.request.query_params.get("leave","false")
        employee = self.request.query_params.get("employee","false")
        location = self.request.query_params.get("location","false")

        if static == "true":
            companies,locations = PrivateUserData._get_user_company_and_location(self.request)
            builder.add_serializer("companies",companies,CompanyListSerializer)
            builder.add_choices("status",LeaveRequest.STATUS_CHOICES)
        if employee == "true":
            builder.add_employee(status=['Active'])
        if location == "true":
            builder.add_location()
        if leave == "true":
            builder.add_leave()
        return builder.build()

    def fetch_employee_eligible_leave_policies(self):
        try:
            builder = MetadataBuilder(self.request)
            employee_id = self.request.query_params.get('employee_id')
            if not employee_id:
                raise ValidationError("Employee ID is required")
            requested_employee = EmployeeBasicInformation.objects.get(employee_id=employee_id)
            builder.add_employee_eligible_leave_policies(key="leave",limit=20,logged_in_employee=False,requested_employee=requested_employee)
            return builder.build()
        except Exception:
            raise

    def get_employee_leave_policy_breakdown(self):
        try:
            leave_policy_id = self.request.query_params.get("leave_policy_id")
            employee_id = self.request.query_params.get("employee_id")
            if not leave_policy_id:
                raise ValidationError("Leave Policy ID is required")
            if not employee_id:
                raise ValidationError("Employee ID is required")
            current_year = timezone.now().year
            leave_policy = CompanyLeavePolicy.objects.get(id=leave_policy_id)
            employee = EmployeeBasicInformation.objects.get(employee_id=employee_id)
            employee_leave_balance = EmployeeLeaveBalance.objects.get(employee=employee,year=current_year,leave_policy=leave_policy)
            pending_leave_days = LeaveRequest.objects.filter(employee=employee,leave_policy=leave_policy,status='Pending').aggregate(total=Sum('leave_days'))['total'] or 0

            leave_breakdown = {
                'annual_leave_entitlement': leave_policy.leave_days_per_year,
                'current_leave_balance': employee_leave_balance.leave_balance,
                'pending_leave_days': pending_leave_days,
                'usable_leave_days': max(
                    0,
                    employee_leave_balance.leave_balance - pending_leave_days
                )
            }
            return leave_breakdown
        except Exception:
            raise

    def fetch_leaves(self):
        try:
            company_id = self.request.query_params.get('company_id')
            if not company_id:
                raise ValidationError("Company ID is required")
            queryset = LeaveRequest.objects.filter(employee__employee_company__id=company_id).order_by('-created_at')

            leave_policy_id = self.request.query_params.get('leave_policy_id')
            location_ids = self.request.query_params.get('location_ids')
            if location_ids:
                location_ids = [
                    int(location_id.strip())
                    for location_id in location_ids.split(",")
                    if location_id.strip().isdigit()
                ]
            status_ = self.request.query_params.get("status")
            start_date = self.request.query_params.get("start_date")
            end_date = self.request.query_params.get("end_date")
            search = self.request.query_params.get("search")
            employee_id = self.request.query_params.get("employee_id")

            if leave_policy_id:
                queryset = queryset.filter(leave_policy__id=leave_policy_id)
            if location_ids:
                queryset = queryset.filter(employee__employee_working_location__in=location_ids)
            if status_:
                queryset = queryset.filter(status=status_)
            if start_date:
                queryset = queryset.filter(leave_start_date__gte=start_date)
            if end_date:
                queryset = queryset.filter(leave_start_date__lte=end_date)
            if employee_id:
                queryset = queryset.filter(employee__employee_id=employee_id)
            if search:
                name_fields = (
                    'employee__employee_first_name',
                    'employee__employee_middle_name',
                    'employee__employee_last_name',
                )
                queryset = NameSearch.annotate(queryset, name_fields=name_fields)
                queryset = queryset.filter(NameSearch.build_q(search)|
                            Q(employee__employee_id__icontains = search)|
                            Q(employee__employee_working_location__name__icontains = search)|
                            Q(employee__employee_department__name__icontains = search)|
                            Q(employee__employee_designation__title__icontains = search)|
                            Q(employee__employee_status__icontains=search))

            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = LeaveRequestListSerializer(page, many=True)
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
            leave_request = LeaveRequest.objects.get(pk=pk)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='LeaveRequest',
                record_id=f'{pk}'
            )
            return LeaveRequestDetailSerializer(leave_request,context={'request': self.request}).data
        except Exception:
            raise

    def _current_employee(self):
        return EmployeeBasicInformation.objects.get(employee_id=self.request.user.username)

    @transaction.atomic
    def create_request(self):
        try:
            data = self.request.data.copy()
            data['created_by_hr'] = True
            employee_id = data.get('employee')
            if not employee_id:
                raise ValidationError("Employee ID is required.")
            company_leave_policy_id = data.get('leave_policy')
            if not company_leave_policy_id:
                raise ValidationError("Company Leave Policy ID is required.")
            service_leave_management = ServiceLeaveManagementUtils()
            serializer = LeaveRequestSerializer(data=data,context={'request': self.request})

            employee = EmployeeBasicInformation.objects.get(employee_id=employee_id)
            company_leave_policy = CompanyLeavePolicy.objects.get(id=company_leave_policy_id)

            if not company_leave_policy.is_active:
                raise ValidationError("Leave Policy no longer active")
            if company_leave_policy.include_earned_leave:
                if not ServiceLeaveManagementUtils.can_take_earned_leave(employee,company_leave_policy):
                    raise ValidationError("You are not eligible for this leave policy")
            elif company_leave_policy.is_special_leave:
                if not ServiceLeaveManagementUtils.has_no_regular_leave_balance(employee):
                    raise ValidationError("Cannot take special leave, as other leave is available")
    
            service_leave_management.create_leave_balance(employee,data['leave_start_date'],company_leave_policy)
            service_leave_management.create_leave_balance(employee,data['leave_end_date'],company_leave_policy)
            
            serializer.is_valid(raise_exception=True)
            leave_request = serializer.save()
            documents = self.request.FILES.getlist('documents')
            for doc in documents:
                LeaveRequestDocuments.objects.create(
                    leave_request=leave_request,
                    document=doc
                )
            try:
                logged_in_user = EmployeeBasicInformation.objects.get(employee_id=self.request.user.username)
            except:
                logged_in_user  = None

            leave_request.created_by = logged_in_user
            leave_request.save()

            # Send confirmation to employee
            link = notification_service.generate_link(f'leave-management/employee-leave?id={leave_request.pk}')
            
            employee_title = "Leave Request Submitted"
            employee_notification = notification_service.create_notification(
                title=employee_title,
                link=link,
                description=f"Your {leave_request.leave_policy.leave_type} leave request for {leave_request.leave_days} days has been submitted and is pending approval. Leave Request created by HR.",
                company=employee.employee_company  
            )
            notification_service.send_to_user(employee_notification, employee.employee_id)
            employee_location = leave_request.employee.employee_working_location
            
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
                    signatory_description = f"Leave request from {leave_request.employee.employee_id} for {leave_request.leave_policy.leave_type} ({leave_request.leave_days} days) requires your approval at layer {first_layer_num}."
                    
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
            
            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='LeaveRequest',
                record_id=str(leave_request.id),
                changes=serializer.data
            )
            leave_request.refresh_from_db()
            return LeaveRequestDetailSerializer(leave_request,context={'request': self.request}).data
        except Exception:
            raise

    @transaction.atomic
    def update_request(self,pk):
        try:
            leave_request = get_object_or_404(LeaveRequest, pk=pk)

            if leave_request.status != 'Pending':
                raise ValidationError(f"Cannot update leave request with status '{leave_request.status}'")

            current_employee = self._current_employee()
            if not get_current_turn_approval(leave_request, current_employee):
                raise ValidationError("Only the current approver whose turn it is now can update this request.")

            leave_policy_id = self.request.data.get('leave_policy')
            leave_policy = CompanyLeavePolicy.objects.get(pk=leave_policy_id)

            if leave_policy != leave_request.leave_policy:
                if not leave_policy.is_active:
                    raise ValidationError('Leave Policy no longer active.')
                if leave_policy.include_earned_leave:
                    if not ServiceLeaveManagementUtils.can_take_earned_leave(leave_request.employee,leave_policy):
                        raise ValidationError("You are not eligible for this leave policy.")
                elif leave_policy.is_special_leave:
                    if not ServiceLeaveManagementUtils.has_no_regular_leave_balance(leave_request.employee):
                        raise ValidationError("Cannot take special leave, as other leave is available.")
            
            old_data = LeaveRequestDetailSerializer(leave_request,context={'request': self.request}).data
            serializer = LeaveRequestSerializer(leave_request, data=self.request.data,context={'request': self.request})
            serializer.is_valid(raise_exception=True)
            leave_request = serializer.save()
            documents = self.request.FILES.getlist('documents')
            removed_docs = self.request.data.getlist('removed_docs',[])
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
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='LeaveRequest',
                record_id=pk,
                changes=changes
            )
            leave_request.refresh_from_db()
            return LeaveRequestDetailSerializer(leave_request,context={'request': self.request}).data
        except Exception:
            raise

    @transaction.atomic
    def cancel_request(self,pk):
        try:
            leave_request = get_object_or_404(LeaveRequest, pk=pk)
            if leave_request.status in ['Cancelled','Rejected','Approved']:
                raise ValidationError(f"Already {leave_request.status}")

            current_employee = self._current_employee()
            if not get_current_turn_approval(leave_request, current_employee):
                raise ValidationError("Only the current approver whose turn it is now can cancel this request.")

            old_data = LeaveRequestDetailSerializer(leave_request,context={'request': self.request}).data
            leave_request.status = 'Cancelled'
            leave_request.save(update_fields=['status'])
            new_data = LeaveRequestDetailSerializer(leave_request,context={'request': self.request}).data
            changes = self._get_changes(old_data,new_data)
            self.log_action(
                request=self.request,
                action='CANCELLED',
                model_name='LeaveRequest',
                record_id=pk,
                changes=changes
            )
            leave_request.refresh_from_db()
            return LeaveRequestDetailSerializer(leave_request,context={'request': self.request}).data
        except Exception:
            raise

    def approve(self, pk):
        current_employee = self._current_employee()
        service = ServiceLeaveManagementUtils()
        return service.approve_leave(self.request, current_employee, pk)

    def reject(self, pk):
        current_employee = self._current_employee()
        service = ServiceLeaveManagementUtils()
        return service.reject_leave(self.request, current_employee, pk)

    def override_approve(self, pk):
        current_employee = self._current_employee()
        service = ServiceLeaveManagementUtils()
        return service.override_approve_leave(self.request, current_employee, pk)

    def override_reject(self, pk):
        current_employee = self._current_employee()
        service = ServiceLeaveManagementUtils()
        return service.override_reject_leave(self.request, current_employee, pk)

    

    
