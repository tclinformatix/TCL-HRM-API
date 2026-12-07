import logging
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
from ..serializer.leave_approval_serializer import LeaveRequestApprovalSerializer
from ..serializer.leave_management_serializer import LeaveRequestListSerializer,LeaveRequestDetailSerializer,LeaveRequestSerializer,get_current_turn_approval
from .utils_service_leavel_management import ServiceLeaveManagementUtils
from notification.utils.service import notification_service
from django.shortcuts import get_object_or_404
from django.utils import timezone
from utils.storage_helpers import field_file_exists

logger = logging.getLogger(__name__)


class _RequestProxy:
    """Wraps the real DRF request but swaps in a custom `data` payload so the
    per-item approve/reject service helpers (which read `request.data['comments']`)
    can be reused from the bulk flow. Everything else delegates to the real
    request (`user`, `META`, `build_absolute_uri`, ...)."""

    def __init__(self, request, data):
        self._request = request
        self.data = data

    def __getattr__(self, item):
        return getattr(self._request, item)


class LeaveManagement(AuditLogMixin):

    def __init__(self,request):
        self.request = request
        self.companies,self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def utils(self):
        builder = MetadataBuilder(self.request)
        static = self.request.query_params.get("static","false")
        leave = self.request.query_params.get("leave","false")
        employee = self.request.query_params.get("employee","false")
        location = self.request.query_params.get("location","false")

        if static == "true":
            builder.add_serializer("companies",self.companies,CompanyListSerializer)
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
            # The breakdown is per balance-year: it defaults to the current year but
            # accepts the year the employee is actually booking into, so the numbers
            # shown match what LeaveRequest.clean() will validate against.
            year = self.request.query_params.get("year")
            try:
                current_year = int(year) if year else timezone.now().year
            except (TypeError, ValueError):
                raise ValidationError("Year must be a valid four digit year")
            leave_policy = CompanyLeavePolicy.objects.get(id=leave_policy_id)
            employee = EmployeeBasicInformation.objects.select_related('employee_company','employee_working_location').get(employee_id=employee_id)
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
        """Per-year breakdown for a date range HR is about to request for an employee.

        Mirrors the self-service preview; the employee is named explicitly rather
        than taken from the caller.
        """
        try:
            leave_policy_id = self.request.query_params.get("leave_policy_id")
            employee_id = self.request.query_params.get("employee_id")
            if not leave_policy_id:
                raise ValidationError("Leave Policy ID is required")
            if not employee_id:
                raise ValidationError("Employee ID is required")
            start_date, end_date = ServiceLeaveManagementUtils.parse_preview_dates(
                self.request.query_params.get("leave_start_date"),
                self.request.query_params.get("leave_end_date"),
            )
            exclude_pk = self.request.query_params.get("leave_request_id") or None

            leave_policy = CompanyLeavePolicy.objects.get(id=leave_policy_id)
            employee = EmployeeBasicInformation.objects.select_related(
                'employee_company', 'employee_working_location',
            ).get(employee_id=employee_id)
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

    def fetch_leaves(self):
        try:
            company_id = self.request.query_params.get('company_id')
            if not company_id:
                raise ValidationError("Company ID is required")
            queryset = LeaveRequest.objects.filter(employee__employee_company__id=company_id,
                                                   employee__employee_working_location__in=self.locations).order_by('-created_at')
            PrivateUserData.can_action(self.request,company_id)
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
            leave_request = LeaveRequest.objects.select_related('employee__employee_company',
                                                                'employee__employee_working_location').get(pk=pk)
            PrivateUserData.can_action(self.request,leave_request.employee.employee_company.pk,leave_request.employee.employee_working_location_id)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='LeaveRequest',
                record_id=f'{pk}'
            )
            return LeaveRequestDetailSerializer(leave_request,context={'request': self.request}).data
        except Exception:
            raise

    def _scoped_leave_request(self,pk):
        leave_request = get_object_or_404(
            LeaveRequest.objects.select_related('employee__employee_company','employee__employee_working_location'),
            pk=pk,
        )
        PrivateUserData.can_action(self.request,leave_request.employee.employee_company.pk,leave_request.employee.employee_working_location_id)
        return leave_request

    def get_leave_document(self,pk,document_id):
        """The stored file behind one of this request's documents, for streaming.

        Scoped like the detail view; the document must belong to this request so an
        id from another request cannot be fetched through it.
        """
        leave_request = self._scoped_leave_request(pk)
        document = get_object_or_404(LeaveRequestDocuments,pk=document_id,leave_request=leave_request)
        if not document.document or not field_file_exists(document.document):
            raise ValidationError("Document file not found")
        self.log_action(
            request=self.request,
            action='READ',
            model_name='LeaveRequestDocuments',
            record_id=f'{document_id}'
        )
        return document

    def get_employee_leave_history(self,pk):
        """The employee's other leave requests, newest start date first.

        `year` (default: current year) keeps requests that touch that year, so a
        request crossing the year boundary shows under both years.
        """
        leave_request = self._scoped_leave_request(pk)
        year = self.request.query_params.get("year")
        try:
            year = int(year) if year else timezone.now().year
        except (TypeError, ValueError):
            raise ValidationError("Year must be a valid four digit year")
        queryset = LeaveRequest.objects.select_related('leave_policy').filter(
            employee=leave_request.employee,
            leave_start_date__year__lte=year,
            leave_end_date__year__gte=year,
        ).exclude(pk=leave_request.pk).order_by('-leave_start_date','-id')

        paginator = Pagination()
        page = paginator.paginate_queryset(queryset, self.request)
        results = [
            {
                'id':item.id,
                'leave_type':item.leave_policy.leave_type if item.leave_policy else None,
                'leave_start_date':item.leave_start_date,
                'leave_end_date':item.leave_end_date,
                'leave_days':item.leave_days,
                'status':item.status,
            }
            for item in page
        ]
        return paginator.get_paginated_response(results)

    def get_employee_leave_availability(self,pk):
        """Current-year figures for each active leave type the employee holds a balance for.

        available_days is what a new request could still draw on: the balance less
        the days already reserved by pending requests, the same rule
        LeaveRequest.clean() validates against.
        """
        leave_request = self._scoped_leave_request(pk)
        employee = leave_request.employee
        year = timezone.now().year
        balances = EmployeeLeaveBalance.objects.select_related('leave_policy').filter(
            employee=employee,
            year=year,
            leave_policy__is_active=True,
            leave_policy__company=employee.employee_company,
        ).order_by('leave_policy__leave_type')

        rows = []
        for balance in balances:
            policy = balance.leave_policy
            available_balance = balance.get_available_balance()
            pending_days = LeaveRequest.get_pending_days(employee, policy, year)
            if policy.include_earned_leave:
                # Earned leave has no yearly allowance; its total is what has accrued.
                total_days = available_balance + balance.total_used_days
            else:
                total_days = policy.leave_days_per_year
            rows.append({
                'leave_policy_id':policy.id,
                'leave_type':policy.leave_type,
                'total_days':total_days,
                'availed_days':balance.total_used_days,
                'pending_days':pending_days,
                'available_days':max(0, available_balance - pending_days),
            })
        return {'year':year,'results':rows}

    def _current_employee(self):
        return EmployeeBasicInformation.objects.get(employee_id=self.request.user.username)

    @staticmethod
    def _notify_new_request(leave_request_id):
        """Notify the employee and the first-layer approvers once the HR-created request
        is committed (see EmployeeLeaveRequestUtils._notify_new_request)."""
        try:
            leave_request = LeaveRequest.objects.select_related(
                'employee__employee_company', 'employee__employee_working_location', 'leave_policy',
            ).get(pk=leave_request_id)
            employee = leave_request.employee
            # Send confirmation to employee
            link = notification_service.generate_link(f'leave-management/my-leave-requests/{leave_request.id}')
        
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
                first_layer_signatories = leave_request.layers_for_request().filter(signatory_layer=first_layer_num)

                # Get all approvals for this layer
                created_approvals = LeaveRequestApproval.objects.filter(
                    leave_request=leave_request,
                    signatory_layer__in=first_layer_signatories,
                    status='Pending'
                )
            
                signatory_title = "New Leave Request for Approval"
                for approval in created_approvals:
                    layer = approval.signatory_layer 
                    signatory_description = f"Leave request from {leave_request.employee.employee_id} ({leave_request.employee.employee_full_name()}) for {leave_request.leave_policy.leave_type} ({leave_request.leave_days} days) requires your approval at layer {first_layer_num}."
                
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

            employee = EmployeeBasicInformation.objects.select_related(
                'employee_company', 'employee_working_location'
            ).get(employee_id=employee_id)
            # The same scope rule the breakdown and preview endpoints already
            # apply. Without it, anyone holding the create permission could file
            # leave for an employee in a company or location they cannot see.
            PrivateUserData.can_action(
                self.request,
                employee.employee_company.pk,
                employee.employee_working_location.pk if employee.employee_working_location else None,
                message="You do not have access to this employee, so leave cannot be applied on their behalf.",
            )
            company_leave_policy = CompanyLeavePolicy.objects.get(id=company_leave_policy_id)

            if not company_leave_policy.is_active:
                raise ValidationError("Leave Policy no longer active")
            if company_leave_policy.include_earned_leave:
                if not ServiceLeaveManagementUtils.can_take_earned_leave(employee,company_leave_policy):
                    raise ValidationError("You are not eligible for this leave policy")
            elif company_leave_policy.is_special_leave:
                if not ServiceLeaveManagementUtils.has_no_regular_leave_balance(employee,data.get('leave_start_date')):
                    raise ValidationError("Cannot take special leave, as other leave is available")
    
            service_leave_management.create_leave_balance(employee,data['leave_start_date'],company_leave_policy)
            service_leave_management.create_leave_balance(employee,data['leave_end_date'],company_leave_policy)
            
            try:
                logged_in_user = EmployeeBasicInformation.objects.get(employee_id=self.request.user.username)
            except EmployeeBasicInformation.DoesNotExist:
                logged_in_user  = None

            serializer.is_valid(raise_exception=True)
            leave_request = serializer.save(created_by=logged_in_user)
            documents = self.request.FILES.getlist('documents')
            for doc in documents:
                LeaveRequestDocuments.objects.create(
                    leave_request=leave_request,
                    document=doc
                )

            transaction.on_commit(lambda: self._notify_new_request(leave_request.pk))
            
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
            leave_request = get_object_or_404(LeaveRequest.objects.select_related('employee__employee_company',
                                                                                  'employee__employee_working_location'), pk=pk)
            PrivateUserData.can_action(self.request,leave_request.employee.employee_company.pk,leave_request.employee.employee_working_location_id)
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
                    if not ServiceLeaveManagementUtils.has_no_regular_leave_balance(leave_request.employee,self.request.data.get('leave_start_date') or leave_request.leave_start_date):
                        raise ValidationError("Cannot take special leave, as other leave is available.")
            
            old_data = LeaveRequestDetailSerializer(leave_request,context={'request': self.request}).data
            serializer = LeaveRequestSerializer(leave_request, data=self.request.data,context={'request': self.request})
            serializer.is_valid(raise_exception=True)
            policy_changed = leave_policy != leave_request.leave_policy
            leave_request = serializer.save()
            if policy_changed:
                leave_request.rebuild_approval_records()
            documents = self.request.FILES.getlist('documents')
            removed_docs = self.request.data.getlist('removed_docs', []) if hasattr(self.request.data, 'getlist') else self.request.data.get('removed_docs', [])
            for doc in removed_docs:
                file = LeaveRequestDocuments.objects.get(pk=doc)
                # The model's delete() removes the stored file too.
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
            leave_request = get_object_or_404(LeaveRequest.objects.select_related('employee__employee_company',
                                                                                'employee__employee_working_location'), pk=pk)
            PrivateUserData.can_action(self.request,leave_request.employee.employee_company.pk,leave_request.employee.employee_working_location_id)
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

    def pending_approvals(self):
        """The signed-in approver's open approval rows.

        `can_act_now` is the same `_can_user_act_now()` that approve/reject enforce, so
        a row that is named on you but not yet your turn is returned and labelled
        rather than hidden. The top layer of a request's chain can always act (that is
        what overriding means) and sees every layer's status.
        """
        employee = self._current_employee()
        rows = LeaveRequestApproval.objects.filter(
            Q(signatory_employee=employee) | Q(department_lead=employee) | Q(line_manager=employee),
            status='Pending',
            leave_request__status='Pending',
        ).select_related('leave_request__employee', 'leave_request__leave_policy', 'signatory_layer')

        service = ServiceLeaveManagementUtils()
        queue = []
        for approval in rows:
            policy = approval.leave_request.leave_policy
            if approval.line_manager_id:
                if not policy.is_line_manager_first_signatory:
                    continue
                can_override, can_act, label = False, approval._can_user_act_now(), 'Line Manager'
            elif approval.department_lead_id:
                if not policy.is_department_lead_first_signatory:
                    continue
                can_override, can_act, label = False, approval._can_user_act_now(), 'Department Head'
            elif approval.signatory_layer_id:
                top = approval.leave_request.highest_layer_number()
                number = approval.signatory_layer.signatory_layer
                if number == top:
                    can_override, can_act, label = True, True, f'Highest Layer ({number})'
                elif approval._can_user_act_now():
                    can_override, can_act, label = False, True, f'Layer {number}'
                else:
                    continue
            else:
                continue

            row = LeaveRequestApprovalSerializer(approval, context={'request': self.request}).data
            row['can_override'] = can_override
            row['can_act_now'] = can_act
            row['approver_type'] = label
            if can_override:
                row['all_layer_statuses'] = service._get_all_layer_statuses(approval.leave_request)
            queue.append(row)
        return queue

    def approve(self, pk):
        current_employee = self._current_employee()
        PrivateUserData.can_action(self.request,current_employee.employee_company.pk,current_employee.employee_working_location_id)
        service = ServiceLeaveManagementUtils()
        return service.approve_leave(self.request, current_employee, pk)

    def reject(self, pk):
        current_employee = self._current_employee()
        PrivateUserData.can_action(self.request,current_employee.employee_company.pk,current_employee.employee_working_location_id)
        service = ServiceLeaveManagementUtils()
        return service.reject_leave(self.request, current_employee, pk)

    def override_approve(self, pk):
        current_employee = self._current_employee()
        PrivateUserData.can_action(self.request,current_employee.employee_company.pk,current_employee.employee_working_location_id)
        service = ServiceLeaveManagementUtils()
        return service.override_approve_leave(self.request, current_employee, pk)

    def override_reject(self, pk):
        current_employee = self._current_employee()
        PrivateUserData.can_action(self.request,current_employee.employee_company.pk,current_employee.employee_working_location_id)
        service = ServiceLeaveManagementUtils()
        return service.override_reject_leave(self.request, current_employee, pk)

    # ------------------------------------------------------------------
    # Bulk approve / reject
    # ------------------------------------------------------------------
    def _highest_layer_row(self, leave_request, employee):
        """The pending-or-decided signatory approval row that `employee` holds in
        the highest signatory layer of this request, or None."""
        for approval in leave_request.approvals.filter(signatory_employee=employee):
            if approval.signatory_layer and approval.signatory_layer.is_highest_layer():
                return approval
        return None

    def _bulk_one(self, service, current_employee, leave_request_id, action, comments):
        try:
            leave_request = LeaveRequest.objects.filter(pk=leave_request_id).first()
            if not leave_request:
                return {'leave_request_id': leave_request_id, 'success': False,
                        'message': 'Leave request not found'}

            base = {
                'leave_request_id': leave_request.pk,
                'employee_id': leave_request.employee.employee_id,
                'employee_name': leave_request.employee.employee_full_name(),
            }

            highest_row = self._highest_layer_row(leave_request, current_employee)
            is_highest = highest_row is not None

            proxy_comments = comments
            if proxy_comments is None and action == 'approve':
                proxy_comments = 'Approved'
            proxy = _RequestProxy(self.request, {'comments': proxy_comments})

            leave_status = leave_request.status

            with transaction.atomic():
                if leave_status == 'Pending':
                    turn_approval = get_current_turn_approval(leave_request, current_employee)
                    if turn_approval is not None:
                        # It is genuinely this user's turn (this also covers the
                        # highest layer jumping the queue - its turn check always
                        # passes - which then cascades as an override).
                        if action == 'approve':
                            payload, code = service.approve_leave(proxy, current_employee, turn_approval.pk)
                        else:
                            payload, code = service.reject_leave(proxy, current_employee, turn_approval.pk)
                    elif is_highest:
                        if action == 'approve':
                            payload, code = service.override_approve_leave(proxy, current_employee, highest_row.pk)
                        else:
                            payload, code = service.override_reject_leave(proxy, current_employee, highest_row.pk)
                    else:
                        return {**base, 'success': False,
                                'message': 'It is not your turn to act on this request'}

                elif leave_status in ('Approved', 'Rejected'):
                    if not is_highest:
                        return {**base, 'success': False,
                                'message': f'Leave request already {leave_status}. '
                                           f'Only the highest layer can override now.'}
                    if leave_status == 'Rejected' and action == 'approve':
                        payload, code = service.override_approve_leave(proxy, current_employee, highest_row.pk)
                    elif leave_status == 'Approved' and action == 'reject':
                        payload, code = service.override_reject_leave(proxy, current_employee, highest_row.pk)
                    else:
                        return {**base, 'success': False,
                                'message': f'Nothing to override. Leave request is already {leave_status}.'}
                else:
                    return {**base, 'success': False,
                            'message': f'Cannot act on a {leave_status} leave request'}

                success = 200 <= code < 300
                if not success:
                    # Roll this item back but keep processing the rest.
                    transaction.set_rollback(True)
                message = (payload or {}).get('message') or (payload or {}).get('error') \
                    or ('Done' if success else 'Failed')
                return {**base, 'success': success, 'message': message}

        except Exception as e:
            return {'leave_request_id': leave_request_id, 'success': False, 'message': str(e)}

    def bulk_approve_reject(self):
        data = self.request.data
        action = str(data.get('action') or '').lower()
        leave_request_ids = data.get('leave_request_ids') or []
        comments = data.get('comments')

        if action not in ('approve', 'reject'):
            raise ValidationError("`action` must be either 'approve' or 'reject'.")
        if not isinstance(leave_request_ids, (list, tuple)) or not leave_request_ids:
            raise ValidationError('`leave_request_ids` must be a non-empty list.')
        if action == 'reject' and not (comments and str(comments).strip()):
            raise ValidationError('A comment is required when rejecting.')

        current_employee = self._current_employee()
        service = ServiceLeaveManagementUtils()

        # De-duplicate while preserving the caller-supplied ids, then always
        # process oldest leaves first (ascending leave_start_date) so bulk
        # approve/reject settles older requests before newer ones.
        seen = set()
        unique_ids = []
        for leave_request_id in leave_request_ids:
            if leave_request_id in seen:
                continue
            seen.add(leave_request_id)
            unique_ids.append(leave_request_id)

        ordered_ids = list(
            LeaveRequest.objects.filter(id__in=unique_ids)
            .order_by('leave_start_date', 'id')
            .values_list('id', flat=True)
        )
        # Keep any ids that did not resolve to a row so _bulk_one can report them.
        resolved = {str(i) for i in ordered_ids}
        ordered_ids += [i for i in unique_ids if str(i) not in resolved]

        results = []
        for leave_request_id in ordered_ids:
            results.append(self._bulk_one(service, current_employee, leave_request_id, action, comments))

        succeeded = [r for r in results if r['success']]
        self.log_action(
            request=self.request,
            action='UPDATE',
            model_name='LeaveRequest',
            record_id=','.join(str(r['leave_request_id']) for r in succeeded) or 'none',
            changes={'bulk_action': action, 'results': results},
        )
        return {
            'action': action,
            'total': len(results),
            'succeeded': len(succeeded),
            'failed': len(results) - len(succeeded),
            'results': results,
        }
