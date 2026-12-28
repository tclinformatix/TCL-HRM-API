from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.pagination import Pagination
from rest_framework.exceptions import ValidationError
from system_manager.utils.audit_log import AuditLogMixin
from business_company.serializers import CompanyListSerializer
from ...serializers.attendance_regularization_serializer import AttendanceRegularizationRequestListSerializer,AttendanceRegularizationRequestDetailSerializer
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from attendance.models import AttendanceRegularizationRequest,AttendanceRecord
from employee.models import EmployeeBasicInformation
from datetime import datetime
from ...serializers.attendance_record_serializer import AttendanceRecordSerializer
from service_leave_management.models import CompanyLeavePolicy,LeaveRequest
from signatory_bridge.client import ERPSignatoryClient


def _parse_local(value, field):
    """
    Parse a submitted timestamp into an *aware* datetime.

    The request bodies carry wall-clock times with no offset. Storing those naive
    meant Django read them as UTC, so an employee in Asia/Dhaka asking to be credited
    from 09:00 had 09:00 UTC - a quarter past three in the afternoon - written to the
    row that a reviewer then approved.

    It also made `update` fail outright: a freshly parsed naive check-in compared
    against the aware check-out already on the record raised "can't compare
    offset-naive and offset-aware datetimes", so editing one half of a draft's times
    was impossible. The reviewer-side util has always made its input aware here; this
    is the same treatment.
    """
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise ValidationError(
            f"Invalid {field} format. Use YYYY-MM-DD HH:MM:SS or ISO format."
        )
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed)
    return parsed


class MyRegularizationUtils(AuditLogMixin):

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
            builder.add_choices("status",AttendanceRegularizationRequest.STATUS_CHOICES)
        if leave == "true":
            builder.add_leave()
        return builder.build()

    def fetch_attendance(self):
        try:
            company_id = self.request.query_params.get('company_id')
            date_str = self.request.query_params.get('date')
            if not company_id:
                raise ValidationError("Company ID is required")
            if not date_str:
                raise ValidationError("date is required")
            PrivateUserData.can_action(self.request,company_id)
            try:
                target_date = datetime.strptime(date_str, '%Y-%m-%d').date()
            except ValueError:
                raise ValidationError("Invalid date format. Use YYYY-MM-DD.")

            employee = self.request.user.username
            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=employee)
            except Exception:
                raise ValidationError("Current user does not have Employee instance")
            try:
                record = AttendanceRecord.objects.get(date=target_date,employee=employee)
            except Exception:
                raise ValidationError("No Attendance Record exists on this date for the current employee.")
            return AttendanceRecordSerializer(record).data
        except Exception:
            raise

    def fetch_all(self):
        try:
            employee = EmployeeBasicInformation.objects.get(employee_id=self.request.user.username)
            requested_status = self.request.query_params.get('requested_status')
            status = self.request.query_params.get("status")
            start_date = self.request.query_params.get('start_date')
            end_date = self.request.query_params.get('end_date')

            queryset = AttendanceRegularizationRequest.objects.filter(employee=employee).order_by('-created_at')
            if requested_status:
                queryset = queryset.filter(requested_status=requested_status)
            if status:
                queryset = queryset.filter(status=status)
            if start_date:
                start_date = datetime.strptime(start_date, '%Y-%m-%d').date()
                queryset = queryset.filter(date__gte=start_date)
            if end_date:
                end_date = datetime.strptime(end_date, '%Y-%m-%d').date()
                queryset = queryset.filter(date__lte=end_date)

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
            if record.employee.employee_id != self.request.user.username:
                raise ValidationError("Permission Denied")
            PrivateUserData.can_action(self.request,record.employee.employee_company.pk)
            return AttendanceRegularizationRequestDetailSerializer(record,context={'request':self.request,'all_false':True}).data
        except Exception:
            raise

    @transaction.atomic
    def create_request(self):
        try:
            attendance_record_id = self.request.data.get('attendance_record_id')
            date_str = self.request.data.get('date')
            requested_check_in_str = self.request.data.get('requested_check_in_time')
            requested_check_out_str = self.request.data.get('requested_check_out_time')
            reason = self.request.data.get('reason', '')
            requested_status = self.request.data.get('requested_status')
            leave_type_id = self.request.data.get('leave_type')  
            employee_id = self.request.user.username

            try:
                employee = EmployeeBasicInformation.objects.get(employee_id=employee_id)
            except Exception:
                raise ValidationError("Current user does not have employee instance")
            PrivateUserData.can_action(self.request,employee.employee_company.pk)
            if requested_status:
                valid_statuses = [choice[0] for choice in AttendanceRegularizationRequest.ATTENDANCE_STATUS]
                if requested_status not in valid_statuses:
                    raise ValidationError(f"Invalid status. Must be one of: {', '.join(valid_statuses)}")
                if requested_status == 'on_leave':
                    if not leave_type_id:
                        raise ValidationError( "leave_type is required when requested_status is 'on leave'")

            if not attendance_record_id:
                raise ValidationError("attendance_record_id is required.")     
            if not date_str:
                raise ValidationError("date is required.")
            if not requested_check_in_str and not requested_check_out_str and not requested_status:
                raise ValidationError("At least one of requested_check_in_time, requested_check_out_time, or requested_status is required.")
            try:
                target_date = datetime.strptime(date_str, '%Y-%m-%d').date()
            except ValueError:
                raise ValidationError("Invalid date format. Use YYYY-MM-DD.")
            requested_check_in = None
            requested_check_out = None

            if requested_check_in_str:
                requested_check_in = _parse_local(
                    requested_check_in_str, 'check-in datetime',
                )

            if requested_check_out_str:
                requested_check_out = _parse_local(
                    requested_check_out_str, 'check-out datetime',
                )

            if requested_check_in and requested_check_out:
                if requested_check_in >= requested_check_out:
                    raise ValidationError("Requested check-out time must be after check-in time.")

            if requested_check_in and target_date != requested_check_in.date():
                raise ValidationError("Date must match the date of requested check-in time.")
            
            leave_policy = None
            if requested_status == 'on_leave' and leave_type_id:
                try:
                    leave_policy = CompanyLeavePolicy.objects.get(
                        id=leave_type_id,
                        company=employee.employee_company
                    )
                except CompanyLeavePolicy.DoesNotExist:
                    raise ValidationError( "Invalid leave type or leave type not available for this employee's company")

                if LeaveRequest.objects.filter(
                    employee=employee,
                    leave_start_date__lte=target_date,
                    leave_end_date__gte=target_date,
                    ).exclude(status__in=['Rejected', 'Cancelled']).exists():
                    raise ValidationError(f"You already has a leave request on {target_date}")

                leave_request = LeaveRequest(
                    employee=employee,
                    leave_policy=leave_policy,
                    leave_start_date=target_date,
                    leave_end_date=target_date,
                    leave_days=1,
                    status='Pending',
                    leave_reason=f"Regularization request for {target_date}. Reason: {reason}",
                    balance_already_updated=False
                )
                leave_request.save(skip_custom_logic=True)
            
            if requested_status=='on_leave':
                requested_check_in=None
                requested_check_out=None
                requested_check_in_str=None
                requested_check_out_str=None


            try:
                attendance_record = AttendanceRecord.objects.get(
                    id=attendance_record_id,
                    employee=employee,
                    date=target_date
                )
            except AttendanceRecord.DoesNotExist:
                raise ValidationError( f"Attendance record not found for employee with ID: {employee_id} on {date_str}.")
            
            if attendance_record.attendance_regularization_request.exclude(status='rejected').exists():
                raise ValidationError("A regularization request already exists for this attendance record.")
            
            if attendance_record.is_regularized:
                raise ValidationError("This attendance record is already regularized.")
            
            if attendance_record.is_locked:
                raise ValidationError("This attendance record is locked and cannot be modified.")

            regularization_request = AttendanceRegularizationRequest.objects.create(
                attendance_record=attendance_record,
                employee=employee,
                date=target_date,
                current_check_in_time=attendance_record.check_in_time,
                current_check_out_time=attendance_record.check_out_time,
                current_status=attendance_record.status,
                current_workhours=attendance_record.workhours,
                current_overtime_hours=attendance_record.overtime_hours,
                requested_check_in_time=requested_check_in,
                requested_check_out_time=requested_check_out,
                requested_status=requested_status,
                requested_leave_type=leave_policy,  
                reason=reason,
                reviewer_comments="", 
                status='draft'
            )
            
            # Prepare changes for logging
            changes = {
                'attendance_record_id': str(attendance_record_id),
                'employee_id': employee_id,
                'date': date_str,
                'reason': reason,
                'status': 'pending',
            }
            
            if requested_check_in_str:
                changes['requested_check_in_time'] = requested_check_in_str
            if requested_check_out_str:
                changes['requested_check_out_time'] = requested_check_out_str
            if requested_status:
                changes['requested_status'] = requested_status
            if leave_policy:
                changes['requested_leave_type'] = {
                    'id': leave_policy.id,
                    'leave_type': leave_policy.leave_type
                }

            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='AttendanceRegularizationRequest',
                record_id=regularization_request.id,
                changes=changes
            )

            serializer = AttendanceRegularizationRequestDetailSerializer(regularization_request,context={'request':self.request,'all_false':True})
            return serializer.data
        except Exception:
            raise

    @transaction.atomic
    def update(self,pk):
        try:
            regularization_request = AttendanceRegularizationRequest.objects.select_related(
                'attendance_record', 'employee'
            ).get(id=pk)
            if regularization_request.employee.employee_id != self.request.user.username:
                raise ValidationError("Permission Denied")
            PrivateUserData.can_action(self.request,regularization_request.employee.employee_company.pk)
            if regularization_request.status != 'draft':
                raise ValidationError(f"Cannot update regularization request. Current status is '{regularization_request.status}'. Only 'draft' requests can be updated.")
            
            if regularization_request.attendance_record.is_locked:
                raise ValidationError("This attendance record is locked and cannot be modified.")


            requested_check_in_str = self.request.data.get('requested_check_in_time')
            requested_check_out_str = self.request.data.get('requested_check_out_time')
            requested_status = self.request.data.get('requested_status')
            leave_type_id = self.request.data.get('leave_type')
            reason = self.request.data.get('reason')

            original_data = {
                'requested_check_in_time': regularization_request.requested_check_in_time.isoformat() if regularization_request.requested_check_in_time else None,
                'requested_check_out_time': regularization_request.requested_check_out_time.isoformat() if regularization_request.requested_check_out_time else None,
                'requested_status': regularization_request.requested_status,
                'requested_leave_type': {
                    'id': regularization_request.requested_leave_type.id,
                    'leave_type': regularization_request.requested_leave_type.leave_type
                } if regularization_request.requested_leave_type else None,
                'reason': regularization_request.reason
            }
            updated_fields = {}
            if requested_status:
                valid_statuses = [choice[0] for choice in AttendanceRegularizationRequest.ATTENDANCE_STATUS]
                if requested_status not in valid_statuses:
                    raise ValidationError(f"Invalid status. Must be one of: {', '.join(valid_statuses)}")

                if requested_status == 'on_leave':
                    if not leave_type_id:
                        raise ValidationError("leave_type is required when requested_status is 'on leave'")
            
            leave_policy = None
            # Omitted means unchanged: only a real switch away from leave drops the leave.
            if requested_status and requested_status != 'on_leave':
                leave_request = LeaveRequest.objects.filter(employee=regularization_request.employee,
                                                            leave_start_date=regularization_request.date,
                                                            leave_end_date=regularization_request.date,
                                                            leave_days=1,
                                                            status='Pending',
                                                            balance_already_updated=False).first()
                if leave_request:
                    leave_request.delete() 

            if requested_status == 'on_leave' and leave_type_id:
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
                if leave_request:
                    leave_request.leave_policy = leave_policy
                    leave_request.save(skip_custom_logic=True)
                else:
                    leave_request = LeaveRequest(
                    employee=regularization_request.employee,
                    leave_policy=leave_policy,
                    leave_start_date=regularization_request.date,
                    leave_end_date=regularization_request.date,
                    leave_days=1,
                    status='Pending',
                    leave_reason=f"Regularization request for {regularization_request.date}. Reason: {reason}",
                    balance_already_updated=False
                )
                leave_request.save(skip_custom_logic=True)

            if requested_status == 'on_leave':
                regularization_request.requested_check_in_time = None
                regularization_request.requested_check_out_time = None
                updated_fields['requested_check_in_time'] = None
                updated_fields['requested_check_out_time'] = None
            
            if requested_check_in_str is not None:
                requested_check_in = _parse_local(
                    requested_check_in_str, 'requested_check_in_time',
                )
                if timezone.localtime(requested_check_in).date() != regularization_request.date:
                    raise ValidationError("Requested check-in time must be on the same date as the original request.")
                regularization_request.requested_check_in_time = requested_check_in
                updated_fields['requested_check_in_time'] = requested_check_in_str

            if requested_check_out_str is not None:
                requested_check_out = _parse_local(
                    requested_check_out_str, 'requested_check_out_time',
                )
                from attendance.shift_resolver import allowed_checkout_dates
                if timezone.localtime(requested_check_out).date() not in allowed_checkout_dates(
                        regularization_request.employee, regularization_request.date):
                    raise ValidationError("Requested check-out time must be on the same date as the original request.")
                regularization_request.requested_check_out_time = requested_check_out
                updated_fields['requested_check_out_time'] = requested_check_out_str

            if requested_status:
                regularization_request.requested_status = requested_status
                updated_fields['requested_status'] = requested_status
            
            if requested_status == 'on_leave' and leave_policy:
                regularization_request.requested_leave_type = leave_policy
                updated_fields['requested_leave_type'] = {
                    'id': leave_policy.id,
                    'leave_type': leave_policy.leave_type
                }
            elif requested_status and requested_status != 'on_leave':
                regularization_request.requested_leave_type = None
                updated_fields['requested_leave_type'] = None

            if reason is not None:
                regularization_request.reason = reason
                updated_fields['reason'] = reason
            if (regularization_request.requested_check_in_time and 
                regularization_request.requested_check_out_time and
                regularization_request.requested_check_in_time >= regularization_request.requested_check_out_time):
                raise ValidationError("Requested check-out time must be after check-in time.")
            
            if not updated_fields:
                raise ValidationError("No valid fields provided for update. Provide at least one of: requested_check_in_time, requested_check_out_time, requested_status, leave_type, reason.")
            
            regularization_request.save()
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='AttendanceRegularizationRequest',
                record_id=regularization_request.id,
                changes={
                    'action': 'update_request',
                    'updated_fields': updated_fields,
                    'before': original_data,
                    'after': {
                        'requested_check_in_time': regularization_request.requested_check_in_time.isoformat() if regularization_request.requested_check_in_time else None,
                        'requested_check_out_time': regularization_request.requested_check_out_time.isoformat() if regularization_request.requested_check_out_time else None,
                        'requested_status': regularization_request.requested_status,
                        'requested_leave_type': {
                            'id': regularization_request.requested_leave_type.id,
                            'leave_type': regularization_request.requested_leave_type.leave_type
                        } if regularization_request.requested_leave_type else None,
                        'reason': regularization_request.reason
                    }
                }
            )
            serializer = AttendanceRegularizationRequestDetailSerializer(regularization_request,context={'request':self.request,'all_false':True})
            return serializer.data
        except Exception:
            raise

    @transaction.atomic
    def delete_request(self,pk):
        try:
            record =get_object_or_404(AttendanceRegularizationRequest,pk=pk)
            if record.employee.employee_id != self.request.user.username:
                raise ValidationError("Permission Denied")
            PrivateUserData.can_action(self.request,record.employee.employee_company.pk)
            if record.status != 'draft':
                raise ValidationError("Request can only be deleted in draft status")
            # The draft's own pending leave would otherwise be orphaned.
            if record.requested_status == 'on_leave':
                LeaveRequest.objects.filter(
                    employee=record.employee,
                    leave_start_date=record.date,
                    leave_end_date=record.date,
                    leave_days=1,
                    status='Pending',
                    balance_already_updated=False,
                ).delete()
            record.delete()
            return {'successful':'Attendance Regularization Request deleted successfully'}
        except Exception:
            raise

    @transaction.atomic
    def submit(self,regularization_id,all_false=False):
        # Locked: a second submit must wait, or it would archive the chain this one creates.
        instance = AttendanceRegularizationRequest.objects.select_for_update(of=('self',)).select_related('employee','employee__employee_company').get(pk=regularization_id)
        if instance.employee.employee_id != self.request.user.username:
            raise ValidationError("Permission Denied")
        PrivateUserData.can_action(self.request,instance.employee.employee_company.pk)
        if instance.status != 'draft':
            raise ValidationError('Only draft status can be submitted')
        self._push_erp_signatory(instance.pk)
        return AttendanceRegularizationRequestDetailSerializer(instance,context={'request': self.request,'all_false':all_false}).data

    def _push_erp_signatory(self, regularization_request_id):
        regularization_request = AttendanceRegularizationRequest.objects.select_related(
            'employee', 'employee__employee_company'
        ).get(pk=regularization_request_id)

        if regularization_request.status != 'draft':
            return

        regularization_request.status = 'pending'
        regularization_request.save(update_fields=['status'])

        employee = regularization_request.employee
        company = employee.employee_company
        if not company:
            raise ValueError(
                f"Cannot route regularization request {regularization_request} to ERP signatory engine: "
                f"employee {employee.employee_id} has no company."
            )
        department_heads = regularization_request._get_department_heads(employee) or []
        department_head_ids = [h.employee_id for h in department_heads if h.pk != employee.pk]
        ERPSignatoryClient().create_approvals(
            replace_stale=True,
            task_type='attendance_regularization_request',
            hrm_object_id=regularization_request.pk,
            company_id=company.id,
            department_head_employee_ids=department_head_ids,
            submitter_employee_id=employee.employee_id,
            status='pending'
        )

    