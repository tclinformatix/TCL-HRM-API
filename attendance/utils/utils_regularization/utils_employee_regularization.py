from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.pagination import Pagination
from rest_framework.exceptions import ValidationError
from system_manager.utils.audit_log import AuditLogMixin
from business_company.serializers import CompanyListSerializer
from django.db import transaction
from django.db.models import Q
from system_manager.utils.name_search import NameSearch
from django.shortcuts import get_object_or_404
from attendance.models import AttendanceRecord,AttendanceRegularizationRequest
from ...serializers.attendance_regularization_serializer import AttendanceRegularizationRequestListSerializer,AttendanceRegularizationRequestDetailSerializer
from datetime import datetime
from django.utils import timezone
from service_leave_management.models import CompanyLeavePolicy, LeaveRequest
from signatory_bridge.registry import get_task_handler
from signatory_bridge.client import ERPSignatoryClient, ERPSignatoryError

class EmployeeRegularizationUtils(AuditLogMixin):

    def __init__(self,request):
        self.request = request
        self.companies,self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static","false")
        leave = self.request.query_params.get("leave","false")

        if static == "true":
            builder.add_serializer("companies",self.companies,CompanyListSerializer)
            builder.add_choices("attendance_choices",AttendanceRegularizationRequest.ATTENDANCE_STATUS)
            builder.add_choices("status",{"pending":"Pending","approved":"Approved","rejected":"Rejected"})
        if leave == "true":
            builder.add_leave()
        return builder.build()

    def fetch_all(self):
        try:
            company_id = self.request.query_params.get('company_id')
            if not company_id:
                raise ValidationError("Company ID is required")
            PrivateUserData.can_action(self.request,company_id)

            requested_status = self.request.query_params.get('requested_status')
            status = self.request.query_params.get("status")
            employee_id = self.request.query_params.get('employee_id')
            start_date = self.request.query_params.get('start_date')
            end_date = self.request.query_params.get('end_date')
            search = self.request.query_params.get('search')

            queryset = AttendanceRegularizationRequest.objects.filter(
                attendance_record__employee__employee_company__id=company_id,
                attendance_record__employee__employee_working_location__in=self.locations,
                status__in=['pending','approved','rejected']
            ).order_by('-created_at')

            if requested_status:
                queryset = queryset.filter(requested_status=requested_status)
            if status:
                queryset = queryset.filter(status=status)
            if employee_id:
                queryset = queryset.filter(attendance_record__employee__employee_id=employee_id)
            if start_date:
                start_date = datetime.strptime(start_date, '%Y-%m-%d').date()
                queryset = queryset.filter(date__gte=start_date)
            if end_date:
                end_date = datetime.strptime(end_date, '%Y-%m-%d').date()
                queryset = queryset.filter(date__lte=end_date)
            if search:
                queryset = NameSearch.annotate(
                    queryset,
                    name_fields=(
                        'attendance_record__employee__employee_first_name',
                        'attendance_record__employee__employee_middle_name',
                        'attendance_record__employee__employee_last_name',
                    ),
                )
                queryset = queryset.filter(
                    NameSearch.build_q(search)|
                    Q(attendance_record__employee__employee_id__icontains=search)
                )
            paginator = Pagination()
            page = paginator.paginate_queryset(queryset, self.request)
            serializer = AttendanceRegularizationRequestListSerializer(page, many=True)
            data = paginator.get_paginated_response(serializer.data)
            self.log_action(
                request=self.request,
                action='READ',
                model_name='AttendanceRegularizationRequest',
                record_id='all'
            )
            return data
        except Exception:
            raise

    def details(self,pk):
        try:
            record = get_object_or_404(AttendanceRegularizationRequest,pk=pk)
            PrivateUserData.can_action(self.request,record.employee.employee_company.pk)
            return AttendanceRegularizationRequestDetailSerializer(record,context={'request':self.request}).data
        except Exception:
            raise

    @transaction.atomic
    def update_regularization(self,pk):
        try:
            regularization_request = get_object_or_404(AttendanceRegularizationRequest,pk=pk)
            PrivateUserData.can_action(self.request,regularization_request.employee.employee_company.pk)

            reviewer_comments = self.request.data.get('reviewer_comments', '')
            approved_check_in_str = self.request.data.get('approved_check_in_time')
            approved_check_out_str = self.request.data.get('approved_check_out_time')
            approved_status = self.request.data.get('approved_status')
            leave_type_id = self.request.data.get('leave_type') 
            
            if regularization_request.status != 'pending':
                raise ValidationError("Only regularization requests with status 'pending' can be updated.")

            if regularization_request.attendance_record.is_locked:
                raise ValidationError("This attendance record is locked and cannot be modified.")

            employee_id = self.request.user.username if self.request.user.is_authenticated else None
            if not employee_id:
                raise ValidationError("Unable to determine current employee.")
            try:
                can_action_result = ERPSignatoryClient().can_employee_action(
                    'attendance_regularization_request', regularization_request.pk, employee_id
                )
            except ERPSignatoryError as e:
                raise ValidationError(f"Unable to verify signatory turn: {e}")
            if not can_action_result.get('can_action'):
                raise ValidationError(
                    can_action_result.get('message') or "It is not your turn to act on this regularization request."
                )

            original_state = {
                'status': regularization_request.status,
                'reviewer_comments': regularization_request.reviewer_comments or '',
                'attendance_record_regularized': regularization_request.attendance_record.is_regularized
            }
            
            # Process HR overrides if action is approved
            final_approved_check_in = None
            final_approved_check_out = None
            final_approved_status = None
            leave_policy = None

            if approved_check_in_str:
                try:
                    final_approved_check_in = datetime.fromisoformat(approved_check_in_str)
                    if final_approved_check_in.tzinfo is None:
                        final_approved_check_in = timezone.make_aware(final_approved_check_in)
                    if timezone.localtime(final_approved_check_in).date() != regularization_request.date:
                        raise ValidationError("Approved check-in time must be on the same date as the original request.")
                except ValueError:
                    raise ValidationError("Invalid approved_check_in_time format. Use YYYY-MM-DD HH:MM:SS or ISO format.")
            else:
                final_approved_check_in = regularization_request.requested_check_in_time

            if approved_check_out_str:
                try:
                    final_approved_check_out = datetime.fromisoformat(approved_check_out_str)
                    if final_approved_check_out.tzinfo is None:
                        final_approved_check_out = timezone.make_aware(final_approved_check_out)
                    # Validate date matches the original request date
                    from attendance.shift_resolver import allowed_checkout_dates
                    if timezone.localtime(final_approved_check_out).date() not in allowed_checkout_dates(
                            regularization_request.employee, regularization_request.date):
                        raise ValidationError("Approved check-out time must be on the same date as the original request.")
                except ValueError:
                    raise ValidationError("Invalid approved_check_out_time format. Use YYYY-MM-DD HH:MM:SS or ISO format.")
            else:
                final_approved_check_out = regularization_request.requested_check_out_time

            if approved_status:
                valid_statuses = [choice[0] for choice in AttendanceRegularizationRequest.ATTENDANCE_STATUS]
                if approved_status not in valid_statuses:
                    raise ValidationError(f"Invalid approved status. Must be one of: {', '.join(valid_statuses)}")
                final_approved_status = approved_status
                if approved_status == 'on_leave':
                    if not leave_type_id:
                        raise ValidationError("leave_type is required when approved_status is 'on_leave'")
                    try:
                        leave_policy = CompanyLeavePolicy.objects.get(
                            id=leave_type_id,
                            company=regularization_request.employee.employee_company
                        )
                    except CompanyLeavePolicy.DoesNotExist:
                        raise ValidationError("Invalid leave type or leave type not available for this employee's company")
                    leave_request = LeaveRequest.objects.filter(employee=regularization_request.employee,
                                                        leave_start_date=regularization_request.date,
                                                        leave_end_date=regularization_request.date,
                                                        leave_days=1,
                                                        status='Pending',
                                                        balance_already_updated=False).first()
                    if leave_request is None:
                        leave_request = LeaveRequest(
                            employee=regularization_request.employee,
                            leave_start_date=regularization_request.date,
                            leave_end_date=regularization_request.date,
                            leave_days=1,
                            status='Pending',
                            leave_reason=f"Regularization request for {regularization_request.date}. Reason: {regularization_request.reason}",
                            balance_already_updated=False,
                        )
                    leave_request.leave_policy = leave_policy
                    leave_request.save(skip_custom_logic=True)

            else:
                final_approved_status = regularization_request.requested_status

            if final_approved_check_in and final_approved_check_out:
                if final_approved_check_in >= final_approved_check_out:
                    raise ValidationError("Approved check-out time must be after check-in time.")

            regularization_request.reviewer_comments = reviewer_comments
            regularization_request.reviewed_at = timezone.now()
            regularization_request.reviewed_by = self.request.user
            
            regularization_request.approved_check_in_time = final_approved_check_in
            regularization_request.approved_check_out_time = final_approved_check_out
            regularization_request.approved_requested_status = final_approved_status
            regularization_request.save()

            log_changes = {
                'before': original_state,
                'after': {
                    'reviewer_comments': reviewer_comments,
                    'reviewed_at': regularization_request.reviewed_at.isoformat()
                }
            }
            
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='AttendanceRegularizationRequest',
                record_id=regularization_request.id,
                changes=log_changes
            )
            
            # Serialize and return response
            serializer = AttendanceRegularizationRequestDetailSerializer(regularization_request, context={'request': self.request})
            response_message = "Regularization request updated successfully."
            response_message += " Attendance record has been updated and marked as regularized."
            hr_modifications = []
            if approved_check_in_str:
                 hr_modifications.append("check-in time")
            if approved_check_out_str:
                hr_modifications.append("check-out time")
            if approved_status:
                 hr_modifications.append("status")
            if leave_policy:
                hr_modifications.append(f"leave deducted: 1 day of {leave_policy.leave_type}")
                
            if hr_modifications:
                response_message += f" HR modified: {', '.join(hr_modifications)}."
            
            response_data = {
                "message": response_message,
                "regularization_request": serializer.data,
            }
            return response_data
        except Exception:
            raise