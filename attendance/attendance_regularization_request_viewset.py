# attendance/attendance_record_viewset.py
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from django.db import transaction
from django.utils import timezone
from django.db.models import Q
from datetime import datetime, date, timedelta
import uuid
from .models import AttendanceRecord,AttendanceRegularizationRequest
from .serializers import AttendanceRecordSerializer,AttendanceRegularizationRequestSerializer
from employee.models import EmployeeBasicInformation,EmployeeWorkSchedule
from audit.models import CRUDLog
from business_company.models import Holiday
from system_manager.utils import PrivateUserData
from notification.service import notification_service
from manage_permissions.models import Permission
from manage_permissions.utils import ManagePermission
from business_company.models import Company,CompanyLocation
from business_company.serializers import CompanyLocationSerializer
from manage_permissions.manage_permission_decorators import require_permission
import os

DEVELOPEMENT_BASE_LINK = os.environ.get('DEVELOPMENT_BASE_LINK')
PRODUCTION_BASE_LINK = os.environ.get('PRODUCTION_BASE_LINK')

class AttendanceRegularizationRecordViewSet(viewsets.ModelViewSet):
    """
    ViewSet for managing attendance regularization.
    """
    queryset = AttendanceRegularizationRequest.objects.all()
    serializer_class = AttendanceRegularizationRequestSerializer
    permission_classes = [IsAuthenticated] 
    
    def get_client_info(self, request):
        """Get client IP and user agent for logging."""
        x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
        if x_forwarded_for:
            ip = x_forwarded_for.split(',')[0]
        else:
            ip = request.META.get('REMOTE_ADDR')
            
        return {
            'ip_address': ip,
            'user_agent': request.META.get('HTTP_USER_AGENT', '')
        }
    
    def create_log(self, request, action, model_name, record_id=None, changes=None):
        """Create a CRUD log entry."""
        client_info = self.get_client_info(request)
        user = request.user if request.user.is_authenticated else None
        
        try:
            CRUDLog.objects.create(
                id=uuid.uuid4(),
                user=user,
                action=action,
                model_name=model_name,
                record_id=str(record_id) if record_id else None,
                timestamp=timezone.now(),
                ip_address=client_info['ip_address'],
                user_agent=client_info['user_agent'],
                changes=changes
            )
        except Exception as e:
            print(f"Error creating CRUD log: {str(e)}")

    @require_permission(['attendance-regularization-request'],['create'])
    @action(detail=False, methods=['POST'], url_path='request-regularization', url_name='request-regularization')
    def request_regularization(self, request):
        """
        Create a new attendance regularization request.
        Expected payload:
        {
            "attendance_record_id": "pk",
            "employee_id": "string",
            "date": "YYYY-MM-DD",
            "requested_check_in_time": "YYYY-MM-DD HH:MM:SS", (optional for status-only requests)
            "requested_check_out_time": "YYYY-MM-DD HH:MM:SS", (optional for status-only requests)
            "requested_status": "present|absent|late|half day|on leave|exchanged leave", (case insensitive, optional)
            "leave_type": "leave_policy_id", (required when requested_status is "on leave")
            "reason": "string"
        }
        """
        try:
            with transaction.atomic():
                # Extract request data
                attendance_record_id = request.data.get('attendance_record_id')
                employee_id = request.data.get('employee_id')
                date_str = request.data.get('date')
                requested_check_in_str = request.data.get('requested_check_in_time')
                requested_check_out_str = request.data.get('requested_check_out_time')
                reason = request.data.get('reason', '')
                requested_status = request.data.get('requested_status')
                leave_type_id = request.data.get('leave_type')  

                # Validate requested status if provided
                if requested_status:
                    valid_statuses = [choice[0] for choice in AttendanceRegularizationRequest.ATTENDANCE_STATUS]
                    if requested_status not in valid_statuses:
                        return Response(
                            {"detail": f"Invalid status. Must be one of: {', '.join(valid_statuses)}"},
                            status=status.HTTP_400_BAD_REQUEST
                        )

                    # NEW: Validate leave_type when requested_status is "on leave"
                    if requested_status == 'on leave':
                        if not leave_type_id:
                            return Response(
                                {"detail": "leave_type is required when requested_status is 'on leave'"},
                                status=status.HTTP_400_BAD_REQUEST
                            )

                # Basic required field validations
                if not attendance_record_id:
                    return Response(
                        {"detail": "attendance_record_id is required."},
                        status=status.HTTP_400_BAD_REQUEST
                    )
                
                if not employee_id:
                    return Response(
                        {"detail": "employee_id is required."},
                        status=status.HTTP_400_BAD_REQUEST
                    )
                
                if not date_str:
                    return Response(
                        {"detail": "date is required."},
                        status=status.HTTP_400_BAD_REQUEST
                    )
                
                # At least one of time change or status change should be requested
                if not requested_check_in_str and not requested_check_out_str and not requested_status:
                    return Response(
                        {"detail": "At least one of requested_check_in_time, requested_check_out_time, or requested_status is required."},
                        status=status.HTTP_400_BAD_REQUEST
                    )
                
                # Parse and validate date
                try:
                    target_date = datetime.strptime(date_str, '%Y-%m-%d').date()
                except ValueError:
                    return Response(
                        {"detail": "Invalid date format. Use YYYY-MM-DD."},
                        status=status.HTTP_400_BAD_REQUEST
                    )

                # Initialize datetime variables
                requested_check_in = None
                requested_check_out = None

                # Parse datetime fields if provided
                if requested_check_in_str:
                    try:
                        requested_check_in = datetime.fromisoformat(requested_check_in_str)
                    except ValueError:
                        return Response(
                            {"detail": "Invalid check-in datetime format. Use YYYY-MM-DD HH:MM:SS or ISO format."},
                            status=status.HTTP_400_BAD_REQUEST
                        )

                if requested_check_out_str:
                    try:
                        requested_check_out = datetime.fromisoformat(requested_check_out_str)
                    except ValueError:
                        return Response(
                            {"detail": "Invalid check-out datetime format. Use YYYY-MM-DD HH:MM:SS or ISO format."},
                            status=status.HTTP_400_BAD_REQUEST
                        )
                
                # Validate time logic if both times are provided
                if requested_check_in and requested_check_out:
                    if requested_check_in >= requested_check_out:
                        return Response(
                            {"detail": "Requested check-out time must be after check-in time."},
                            status=status.HTTP_400_BAD_REQUEST
                        )
                
                # Validate date matches check-in date if check-in is provided
                if requested_check_in and target_date != requested_check_in.date():
                    return Response(
                        {"detail": "Date must match the date of requested check-in time."},
                        status=status.HTTP_400_BAD_REQUEST
                    )
                
                # Get and validate employee
                try:
                    employee = EmployeeBasicInformation.objects.get(employee_id=employee_id)
                except EmployeeBasicInformation.DoesNotExist:
                    return Response(
                        {"detail": f"Employee with ID {employee_id} not found."},
                        status=status.HTTP_404_NOT_FOUND
                    )
                

                leave_policy = None
                if requested_status == 'on leave' and leave_type_id:
                    try:
                        from service_leave_management.models import CompanyLeavePolicy, EmployeeLeaveBalance
                        leave_policy = CompanyLeavePolicy.objects.get(
                            id=leave_type_id,
                            company=employee.employee_company
                        )
                    except CompanyLeavePolicy.DoesNotExist:
                        return Response(
                            {"detail": "Invalid leave type or leave type not available for this employee's company"},
                            status=status.HTTP_400_BAD_REQUEST
                        )
                    
                    # NEW: Check employee's leave balance
                    current_year = timezone.now().year
                    try:
                        leave_balance = EmployeeLeaveBalance.objects.get(
                            employee=employee,
                            leave_policy=leave_policy,
                            year=current_year
                        )
                        
                        if leave_balance.get_available_balance() < 1:
                            return Response(
                                {"detail": f"Insufficient {leave_policy.leave_type} balance. Available: {leave_balance.get_available_balance()} days"},
                                status=status.HTTP_400_BAD_REQUEST
                            )
                    except EmployeeLeaveBalance.DoesNotExist:
                        # Create balance record if it doesn't exist
                        if leave_policy.leave_days_per_year < 1:
                            return Response(
                                {"detail": f"No {leave_policy.leave_type} balance available for this employee"},
                                status=status.HTTP_400_BAD_REQUEST
                            )
                        
                        leave_balance = EmployeeLeaveBalance.objects.create(
                            employee=employee,
                            leave_policy=leave_policy,
                            year=current_year,
                            total_used_days=0,
                            leave_balance=leave_policy.leave_days_per_year
                        )
                
                if requested_status=='on leave':
                    requested_check_in=None
                    requested_check_out=None
                    requested_check_in_str=None
                    requested_check_out_str=None

                
                # Get and validate attendance record
                try:
                    attendance_record = AttendanceRecord.objects.get(
                        id=attendance_record_id,
                        employee=employee,
                        date=target_date
                    )
                except AttendanceRecord.DoesNotExist:
                    return Response(
                        {"detail": f"Attendance record not found for employee {employee_id} on {date_str}."},
                        status=status.HTTP_404_NOT_FOUND
                    )
                
                # Check if regularization request already exists
                if hasattr(attendance_record, 'attendance_regularization_request'):
                    return Response(
                        {"detail": "A regularization request already exists for this attendance record."},
                        status=status.HTTP_400_BAD_REQUEST
                    )
                
                # Check if attendance record is already regularized
                if attendance_record.is_regularized:
                    return Response(
                        {"detail": "This attendance record is already regularized."},
                        status=status.HTTP_400_BAD_REQUEST
                    )
                
                if attendance_record.is_locked:
                    return Response(
                        {"detail": "This attendance record is locked and cannot be modified."},
                        status=status.HTTP_400_BAD_REQUEST
                    )

                # Create regularization request with all fields including leave_type
                regularization_request = AttendanceRegularizationRequest.objects.create(
                    attendance_record=attendance_record,
                    employee=employee,
                    date=target_date,
                    requested_check_in_time=requested_check_in,
                    requested_check_out_time=requested_check_out,
                    requested_status=requested_status,
                    requested_leave_type=leave_policy,  
                    reason=reason,
                    reviewer_comments="",  # Empty initially
                    status='pending',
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
                
                # Log the creation
                self.create_log(
                    request=request,
                    action='CREATE',
                    model_name='AttendanceRegularizationRequest',
                    record_id=regularization_request.id,
                    changes=changes
                )

                # Send notifications
                permissions = Permission.objects.filter(
                    feature__name='attendance-regularization-request',
                    actions__name__in=['approve', 'reject']
                )
                users = ManagePermission.get_users_with_permission(permissions)

                if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
                    link = f'{DEVELOPEMENT_BASE_LINK}attendance/attendance-regularization-request'
                else:
                    link = f'{PRODUCTION_BASE_LINK}attendance/attendance-regularization-request'

                # NEW: Enhanced notification message for leave requests
                notification_description = f"A New Attendance Regularization Request Has Been Made by {employee}"
                if requested_status == 'on leave' and leave_policy:
                    notification_description += f" for {leave_policy.leave_type} leave"

                notification = notification_service.create_notification(
                    title=f"Attendance Regularization Request",
                    description=notification_description,
                    link=link,
                    company=employee.employee_company
                )
                notification_service.send_to_multiple_users(notification=notification, users=users)
                
                # Serialize and return response
                serializer = AttendanceRegularizationRequestSerializer(regularization_request)
                
                # NEW: Enhanced response data including leave information
                response_data = {
                    "message": "Regularization request created successfully.",
                    "regularization_request": serializer.data,
                    "current_attendance_status": attendance_record.status,
                    "requested_changes": {
                        "check_in_time": requested_check_in_str,
                        "check_out_time": requested_check_out_str,
                        "status": requested_status
                    }
                }
                
                # NEW: Add leave information to response if applicable
                if requested_status == 'on leave' and leave_policy:
                    response_data["requested_changes"]["leave_type"] = {
                        "id": leave_policy.id,
                        "leave_type": leave_policy.leave_type
                    }
                    
                    # Add current balance information
                    try:
                        current_balance = EmployeeLeaveBalance.objects.get(
                            employee=employee,
                            leave_policy=leave_policy,
                            year=timezone.now().year
                        )
                        response_data["leave_balance_info"] = {
                            "current_balance": current_balance.get_available_balance(),
                            "total_balance": current_balance.leave_balance,
                            "used_balance": current_balance.total_used_days,
                            "pending_deduction": 1  # This will be deducted if approved
                        }
                    except EmployeeLeaveBalance.DoesNotExist:
                        pass
                
                return Response(response_data, status=status.HTTP_201_CREATED)
                        
        except Exception as e:
            return Response(
                {"detail": f"An error occurred: {str(e)}"},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
        
    @require_permission(['attendance-regularization-request'],['update'])
    @action(detail=True, methods=['PUT'], url_path='update-request', url_name='update-request')
    def update_regularization_request(self, request, pk=None):
        """
        Update an attendance regularization request (only if status is 'pending').
        Expected payload:
        {
            "requested_check_in_time": "YYYY-MM-DD HH:MM:SS", (optional)
            "requested_check_out_time": "YYYY-MM-DD HH:MM:SS", (optional)
            "requested_status": "present|absent|late|half day|on leave|exchanged leave", (optional)
            "leave_type": "leave_policy_id", (required when requested_status is "on leave")
            "reason": "string" (optional)
        }
        """
        try:
            with transaction.atomic():
                # Get the regularization request
                try:
                    regularization_request = AttendanceRegularizationRequest.objects.select_related(
                        'attendance_record', 'employee'
                    ).get(id=pk)
                except AttendanceRegularizationRequest.DoesNotExist:
                    return Response(
                        {"detail": "Regularization request not found."},
                        status=status.HTTP_404_NOT_FOUND
                    )
                
                # Check if request is still pending
                if regularization_request.status != 'pending':
                    return Response(
                        {"detail": f"Cannot update regularization request. Current status is '{regularization_request.status}'. Only 'pending' requests can be updated."},
                        status=status.HTTP_400_BAD_REQUEST
                    )
                
                if regularization_request.attendance_record.is_locked:
                    return Response(
                        {"detail": "This attendance record is locked and cannot be modified."},
                        status=status.HTTP_400_BAD_REQUEST
                    )

                # Extract and validate request data
                requested_check_in_str = request.data.get('requested_check_in_time')
                requested_check_out_str = request.data.get('requested_check_out_time')
                requested_status = request.data.get('requested_status')
                leave_type_id = request.data.get('leave_type')
                reason = request.data.get('reason')
                
                # Store original data for logging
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
                
                # Track what fields are being updated
                updated_fields = {}
                
                # Validate requested status if provided
                if requested_status:
                    valid_statuses = [choice[0] for choice in AttendanceRegularizationRequest.ATTENDANCE_STATUS]
                    if requested_status not in valid_statuses:
                        return Response(
                            {"detail": f"Invalid status. Must be one of: {', '.join(valid_statuses)}"},
                            status=status.HTTP_400_BAD_REQUEST
                        )

                    # Validate leave_type when requested_status is "on leave"
                    if requested_status == 'on leave':
                        if not leave_type_id:
                            return Response(
                                {"detail": "leave_type is required when requested_status is 'on leave'"},
                                status=status.HTTP_400_BAD_REQUEST
                            )
                
                # Handle leave policy validation
                leave_policy = None
                if requested_status == 'on leave' and leave_type_id:
                    try:
                        from service_leave_management.models import CompanyLeavePolicy, EmployeeLeaveBalance
                        leave_policy = CompanyLeavePolicy.objects.get(
                            id=leave_type_id,
                            company=regularization_request.employee.employee_company
                        )
                    except CompanyLeavePolicy.DoesNotExist:
                        return Response(
                            {"detail": "Invalid leave type or leave type not available for this employee's company"},
                            status=status.HTTP_400_BAD_REQUEST
                        )
                    
                    # Check employee's leave balance
                    current_year = timezone.now().year
                    try:
                        leave_balance = EmployeeLeaveBalance.objects.get(
                            employee=regularization_request.employee,
                            leave_policy=leave_policy,
                            year=current_year
                        )
                        
                        if leave_balance.get_available_balance() < 1:
                            return Response(
                                {"detail": f"Insufficient {leave_policy.leave_type} balance. Available: {leave_balance.get_available_balance()} days"},
                                status=status.HTTP_400_BAD_REQUEST
                            )
                    except EmployeeLeaveBalance.DoesNotExist:
                        # Create balance record if it doesn't exist
                        if leave_policy.leave_days_per_year < 1:
                            return Response(
                                {"detail": f"No {leave_policy.leave_type} balance available for this employee"},
                                status=status.HTTP_400_BAD_REQUEST
                            )
                        
                        leave_balance = EmployeeLeaveBalance.objects.create(
                            employee=regularization_request.employee,
                            leave_policy=leave_policy,
                            year=current_year,
                            total_used_days=0,
                            leave_balance=leave_policy.leave_days_per_year
                        )
                if requested_status == 'on leave':
                    regularization_request.requested_check_in_time = None
                    regularization_request.requested_check_out_time = None
                    updated_fields['requested_check_in_time'] = None
                    updated_fields['requested_check_out_time'] = None
                
                # Update requested_check_in_time if provided
                if requested_check_in_str is not None:
                    try:
                        requested_check_in = datetime.fromisoformat(requested_check_in_str)
                        
                        # Validate date matches the original request date
                        if requested_check_in.date() != regularization_request.date:
                            return Response(
                                {"detail": "Requested check-in time must be on the same date as the original request."},
                                status=status.HTTP_400_BAD_REQUEST
                            )
                        
                        regularization_request.requested_check_in_time = requested_check_in
                        updated_fields['requested_check_in_time'] = requested_check_in_str
                        
                    except ValueError:
                        return Response(
                            {"detail": "Invalid requested_check_in_time format. Use YYYY-MM-DD HH:MM:SS or ISO format."},
                            status=status.HTTP_400_BAD_REQUEST
                        )
                
                # Update requested_check_out_time if provided
                if requested_check_out_str is not None:
                    try:
                        requested_check_out = datetime.fromisoformat(requested_check_out_str)
                        
                        # Validate date matches the original request date
                        if requested_check_out.date() != regularization_request.date:
                            return Response(
                                {"detail": "Requested check-out time must be on the same date as the original request."},
                                status=status.HTTP_400_BAD_REQUEST
                            )
                        
                        regularization_request.requested_check_out_time = requested_check_out
                        updated_fields['requested_check_out_time'] = requested_check_out_str
                        
                    except ValueError:
                        return Response(
                            {"detail": "Invalid requested_check_out_time format. Use YYYY-MM-DD HH:MM:SS or ISO format."},
                            status=status.HTTP_400_BAD_REQUEST
                        )
                
                # Update requested_status if provided
                if requested_status:
                    regularization_request.requested_status = requested_status
                    updated_fields['requested_status'] = requested_status
                
                # Update requested_leave_type if leave policy is determined
                if requested_status == 'on leave' and leave_policy:
                    regularization_request.requested_leave_type = leave_policy
                    updated_fields['requested_leave_type'] = {
                        'id': leave_policy.id,
                        'leave_type': leave_policy.leave_type
                    }
                elif requested_status and requested_status != 'on leave':
                    # Clear leave type if status is changed to something other than 'on leave'
                    regularization_request.requested_leave_type = None
                    updated_fields['requested_leave_type'] = None
                
                # Update reason if provided
                if reason is not None:
                    regularization_request.reason = reason
                    updated_fields['reason'] = reason
                
                # Validate that check-in is before check-out (if both are being updated or already exist)
                if (regularization_request.requested_check_in_time and 
                    regularization_request.requested_check_out_time and
                    regularization_request.requested_check_in_time >= regularization_request.requested_check_out_time):
                    return Response(
                        {"detail": "Requested check-out time must be after check-in time."},
                        status=status.HTTP_400_BAD_REQUEST
                    )
                
                # Check if any fields were actually updated
                if not updated_fields:
                    return Response(
                        {"detail": "No valid fields provided for update. Provide at least one of: requested_check_in_time, requested_check_out_time, requested_status, leave_type, reason."},
                        status=status.HTTP_400_BAD_REQUEST
                    )
                
                # Save the updated request
                regularization_request.save()
                
                # Log the update
                self.create_log(
                    request=request,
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
                
                # Serialize and return response
                serializer = AttendanceRegularizationRequestSerializer(regularization_request)
                
                response_data = {
                    "message": "Regularization request updated successfully.",
                    "updated_fields": list(updated_fields.keys()),
                    "regularization_request": serializer.data
                }
                
                # Add leave balance information to response if applicable
                if requested_status == 'on leave' and leave_policy:
                    response_data["requested_changes"] = {
                        "leave_type": {
                            "id": leave_policy.id,
                            "leave_type": leave_policy.leave_type,
                            "description": getattr(leave_policy, 'description', '')
                        }
                    }
                    
                    # Add current balance information
                    try:
                        from service_leave_management.models import EmployeeLeaveBalance
                        current_balance = EmployeeLeaveBalance.objects.get(
                            employee=regularization_request.employee,
                            leave_policy=leave_policy,
                            year=timezone.now().year
                        )
                        response_data["leave_balance_info"] = {
                            "current_balance": current_balance.get_available_balance(),
                            "total_balance": current_balance.leave_balance,
                            "used_balance": current_balance.total_used_days,
                            "pending_deduction": 1  # This will be deducted if approved
                        }
                    except EmployeeLeaveBalance.DoesNotExist:
                        pass
                
                return Response(response_data, status=status.HTTP_200_OK)
                
        except Exception as e:
            return Response(
                {"detail": f"An error occurred: {str(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )
        
    @require_permission(['attendance-regularization-request'],['approve','reject'])
    @action(detail=True, methods=['PUT'], url_path='approve-regularization',url_name='approve-regularization')
    def approve_regularization(self, request, pk=None):
        """
        Approve or reject an attendance regularization request.
        Expected payload:
        {
            "action": "approved" or "rejected",
            "reviewer_comments": "string",
            
            # Optional HR override fields (only used when action is "approved")
            "approved_check_in_time": "YYYY-MM-DD HH:MM:SS", (optional)
            "approved_check_out_time": "YYYY-MM-DD HH:MM:SS", (optional)
            "approved_status": "present|absent|late|half day|on leave|exchanged leave" (optional)
            
            # New field for leave type when approved_status is "on leave"
            "leave_type": "leave_policy_id" (required when approved_status is "on leave")
        }
        """
        try:
            with transaction.atomic():
                # Get the regularization request
                try:
                    regularization_request = AttendanceRegularizationRequest.objects.select_related(
                        'attendance_record', 'employee'
                    ).get(id=pk)
                except AttendanceRegularizationRequest.DoesNotExist:
                    return Response(
                        {"detail": "Regularization request not found."},
                        status=status.HTTP_404_NOT_FOUND
                    )
                
                # Extract request data
                action_type = request.data.get('action', '').lower()
                reviewer_comments = request.data.get('reviewer_comments', '')
                
                # Extract optional HR override fields
                approved_check_in_str = request.data.get('approved_check_in_time')
                approved_check_out_str = request.data.get('approved_check_out_time')
                approved_status = request.data.get('approved_status')
                leave_type_id = request.data.get('leave_type')  # New field
                
                # Validate action
                if action_type not in ['approved', 'rejected']:
                    return Response(
                        {"detail": "Action must be either 'approved' or 'rejected'."},
                        status=status.HTTP_400_BAD_REQUEST
                    )
                
                # Check if already reviewed
                if regularization_request.status == 'approved' or regularization_request.status == 'rejected':
                    return Response(
                        {"detail": "This regularization request has already been reviewed."},
                        status=status.HTTP_400_BAD_REQUEST
                    )

                if regularization_request.attendance_record.is_locked:
                    return Response(
                        {"detail": "This attendance record is locked and cannot be modified."},
                        status=status.HTTP_400_BAD_REQUEST
                    )

                # Store original state for logging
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
                
                if action_type == 'approved':
                    # Validate and parse approved_check_in_time
                    if approved_check_in_str:
                        try:
                            final_approved_check_in = datetime.fromisoformat(approved_check_in_str)
                            # Make timezone-aware if needed
                            if final_approved_check_in.tzinfo is None:
                                final_approved_check_in = timezone.make_aware(final_approved_check_in)
                            # Validate date matches the original request date
                            if final_approved_check_in.date() != regularization_request.date:
                                return Response(
                                    {"detail": "Approved check-in time must be on the same date as the original request."},
                                    status=status.HTTP_400_BAD_REQUEST
                                )
                        except ValueError:
                            return Response(
                                {"detail": "Invalid approved_check_in_time format. Use YYYY-MM-DD HH:MM:SS or ISO format."},
                                status=status.HTTP_400_BAD_REQUEST
                            )
                    else:
                        # Use originally requested value
                        final_approved_check_in = regularization_request.requested_check_in_time
                    
                    # Validate and parse approved_check_out_time
                    if approved_check_out_str:
                        try:
                            final_approved_check_out = datetime.fromisoformat(approved_check_out_str)
                            # Make timezone-aware if needed
                            if final_approved_check_out.tzinfo is None:
                                final_approved_check_out = timezone.make_aware(final_approved_check_out)
                            # Validate date matches the original request date
                            if final_approved_check_out.date() != regularization_request.date:
                                return Response(
                                    {"detail": "Approved check-out time must be on the same date as the original request."},
                                    status=status.HTTP_400_BAD_REQUEST
                                )
                        except ValueError:
                            return Response(
                                {"detail": "Invalid approved_check_out_time format. Use YYYY-MM-DD HH:MM:SS or ISO format."},
                                status=status.HTTP_400_BAD_REQUEST
                            )
                    else:
                        # Use originally requested value
                        final_approved_check_out = regularization_request.requested_check_out_time
                    
                    # Validate approved_status
                    if approved_status:
                        valid_statuses = [choice[0] for choice in AttendanceRegularizationRequest.ATTENDANCE_STATUS]
                        if approved_status not in valid_statuses:
                            return Response(
                                {"detail": f"Invalid approved status. Must be one of: {', '.join(valid_statuses)}"},
                                status=status.HTTP_400_BAD_REQUEST
                            )
                        final_approved_status = approved_status
                        
                        # NEW: Handle 'on leave' status with leave type validation
                        if approved_status == 'on leave':
                            if not leave_type_id:
                                return Response(
                                    {"detail": "leave_type is required when approved_status is 'on leave'"},
                                    status=status.HTTP_400_BAD_REQUEST
                                )
                            
                            # Validate leave type exists and belongs to employee's company
                            try:
                                from service_leave_management.models import CompanyLeavePolicy, EmployeeLeaveBalance
                                leave_policy = CompanyLeavePolicy.objects.get(
                                    id=leave_type_id,
                                    company=regularization_request.employee.employee_company
                                )
                            except CompanyLeavePolicy.DoesNotExist:
                                return Response(
                                    {"detail": "Invalid leave type or leave type not available for this employee's company"},
                                    status=status.HTTP_400_BAD_REQUEST
                                )
                            
                            # Check employee's leave balance
                            current_year = timezone.now().year
                            try:
                                leave_balance = EmployeeLeaveBalance.objects.get(
                                    employee=regularization_request.employee,
                                    leave_policy=leave_policy,
                                    year=current_year
                                )
                                
                                if leave_balance.get_available_balance() < 1:
                                    return Response(
                                        {"detail": f"Insufficient {leave_policy.leave_type} balance. Available: {leave_balance.get_available_balance()} days"},
                                        status=status.HTTP_400_BAD_REQUEST
                                    )
                            except EmployeeLeaveBalance.DoesNotExist:
                                # Create balance record if it doesn't exist
                                if leave_policy.leave_days_per_year < 1:
                                    return Response(
                                        {"detail": f"No {leave_policy.leave_type} balance available for this employee"},
                                        status=status.HTTP_400_BAD_REQUEST
                                    )
                                
                                leave_balance = EmployeeLeaveBalance.objects.create(
                                    employee=regularization_request.employee,
                                    leave_policy=leave_policy,
                                    year=current_year,
                                    total_used_days=0,
                                    leave_balance=leave_policy.leave_days_per_year
                                )
                    
                    else:
                        # Use originally requested value
                        final_approved_status = regularization_request.requested_status
                    
                    # Validate time logic if both times are provided
                    if final_approved_check_in and final_approved_check_out:
                        if final_approved_check_in >= final_approved_check_out:
                            return Response(
                                {"detail": "Approved check-out time must be after check-in time."},
                                status=status.HTTP_400_BAD_REQUEST
                            )
                
                # Update regularization request
                regularization_request.reviewer_comments = reviewer_comments
                regularization_request.reviewed_at = timezone.now()
                regularization_request.reviewed_by = request.user
                
                # If approved, update the attendance record and store approved values
                if action_type == 'approved':
                    regularization_request.status = 'approved'
                    
                    # Store the approved values in the regularization request
                    regularization_request.approved_check_in_time = final_approved_check_in
                    regularization_request.approved_check_out_time = final_approved_check_out
                    regularization_request.approved_requested_status = final_approved_status
                    regularization_request.save()
                    
                    # Create HR modifications data structure (used for logging and response)
                    # Ensure all times are in local timezone for consistency
                    original_check_in_local = timezone.localtime(regularization_request.requested_check_in_time) if regularization_request.requested_check_in_time else None
                    original_check_out_local = timezone.localtime(regularization_request.requested_check_out_time) if regularization_request.requested_check_out_time else None
                    approved_check_in_local = timezone.localtime(final_approved_check_in) if final_approved_check_in else None
                    approved_check_out_local = timezone.localtime(final_approved_check_out) if final_approved_check_out else None
                    
                    hr_modifications_data = {
                        'original_requested': {
                            'check_in_time': original_check_in_local.isoformat() if original_check_in_local else None,
                            'check_out_time': original_check_out_local.isoformat() if original_check_out_local else None,
                            'status': regularization_request.requested_status
                        },
                        'hr_approved': {
                            'check_in_time': approved_check_in_local.isoformat() if approved_check_in_local else None,
                            'check_out_time': approved_check_out_local.isoformat() if approved_check_out_local else None,
                            'status': final_approved_status,
                            'leave_type': leave_policy.leave_type if leave_policy else None
                        },
                        'hr_overrides_applied': {
                            'check_in_time': approved_check_in_str is not None,
                            'check_out_time': approved_check_out_str is not None,
                            'status': approved_status is not None,
                            'leave_deduction_applied': leave_policy is not None
                        }
                    }
                    
                    attendance_record = regularization_request.attendance_record
                    
                    # Store original attendance data for logging
                    original_attendance_data = {
                        'check_in_time': attendance_record.check_in_time.isoformat() if attendance_record.check_in_time else None,
                        'check_out_time': attendance_record.check_out_time.isoformat() if attendance_record.check_out_time else None,
                        'status': attendance_record.status,
                        'is_regularized': attendance_record.is_regularized
                    }
                    
                    # Update attendance record with APPROVED values (not originally requested)
                    attendance_record.check_in_time = final_approved_check_in
                    attendance_record.check_out_time = final_approved_check_out
                    attendance_record.status = final_approved_status
                    attendance_record.is_regularized = True                    
                    
                    # Calculate work hours based on new times (only if not on leave)
                    if final_approved_status != 'on leave' and attendance_record.check_in_time and attendance_record.check_out_time:
                        # Calculate time difference
                        time_diff = attendance_record.check_out_time - attendance_record.check_in_time
                        total_minutes = int(time_diff.total_seconds() / 60) 
                        
                        try:
                            work_schedule = EmployeeWorkSchedule.objects.get(
                                employee=attendance_record.employee,
                                is_current=True,
                                effective_from__lte=attendance_record.date,
                                effective_to__gte=attendance_record.date
                            )
                            work_shift = work_schedule.workshift

                            shift_start = datetime.combine(attendance_record.date, work_shift.start_time)
                            shift_end = datetime.combine(attendance_record.date, work_shift.end_time)

                            standard_shift_duration = (shift_end - shift_start).total_seconds() / 60
                            standard_work_minutes = int(standard_shift_duration - work_shift.break_duration_minutes)

                            break_minutes = work_shift.break_duration_minutes
                            net_working_minutes = max(0, total_minutes - break_minutes)
                            overtime_minutes = max(0, net_working_minutes - standard_work_minutes)
                            

                            overtime_hours = overtime_minutes / 60
                            working_hours = net_working_minutes / 60
                            
                            attendance_record.workhours = working_hours
                            attendance_record.overtime_hours = overtime_hours
                            
                        except:
                            print("No work schedule found for employee, using default calculation.")
                            overtime_hours = 0
                            working_hours = total_minutes / 60
                            attendance_record.workhours = working_hours
                            attendance_record.overtime_hours = overtime_hours
                    else:
                        # For 'on leave' status, set work hours to 0
                        attendance_record.workhours = 0
                        attendance_record.overtime_hours = 0
                    
                    # NEW: Deduct from leave balance if status is 'on leave'
                    if final_approved_status == 'on leave' and leave_policy:
                        current_year = timezone.now().year
                        try:
                            leave_balance = EmployeeLeaveBalance.objects.get(
                                employee=regularization_request.employee,
                                leave_policy=leave_policy,
                                year=current_year
                            )
                            leave_balance.total_used_days += 1  # Deduct 1 day
                            leave_balance.save()
                            
                            print(f"Deducted 1 day from {regularization_request.employee.employee_id}'s {leave_policy.leave_type} balance")
                            
                        except EmployeeLeaveBalance.DoesNotExist:
                            # This shouldn't happen as we validated earlier, but handle just in case
                            EmployeeLeaveBalance.objects.create(
                                employee=regularization_request.employee,
                                leave_policy=leave_policy,
                                year=current_year,
                                total_used_days=1,
                                leave_balance=leave_policy.leave_days_per_year - 1
                            )
                            
                            print(f"Created new balance record and deducted 1 day from {regularization_request.employee.employee_id}'s {leave_policy.leave_type} balance")
                    
                    if final_approved_status == 'on leave':
                        final_approved_check_in = None
                        final_approved_check_out = None
                    # Add regularization note
                    existing_notes = attendance_record.notes or ''
                    regularization_note = f"Regularized on {timezone.now().strftime('%Y-%m-%d %H:%M:%S')}"
                    if reviewer_comments:
                        regularization_note += f" - {reviewer_comments}"
                    
                    # Add HR modification note if values were overridden
                    hr_overrides = []
                    if approved_check_in_str:
                        hr_overrides.append("check-in time")
                    if approved_check_out_str:
                        hr_overrides.append("check-out time")
                    if approved_status:
                        hr_overrides.append("status")
                    if leave_policy:
                        hr_overrides.append(f"leave type: {leave_policy.leave_type}")
                    
                    if hr_overrides:
                        regularization_note += f" (HR modified: {', '.join(hr_overrides)})"
                    
                    attendance_record.notes = f"{existing_notes}\n{regularization_note}".strip()
                    attendance_record.save()
                    
                    # Log attendance record update
                    self.create_log(
                        request=request,
                        action='UPDATE',
                        model_name='AttendanceRecord',
                        record_id=attendance_record.id,
                        changes={
                            'regularization_approved': True,
                            'hr_overrides_applied': {
                                'check_in_time': approved_check_in_str is not None,
                                'check_out_time': approved_check_out_str is not None,
                                'status': approved_status is not None,
                                'leave_deduction_applied': leave_policy is not None
                            },
                            'before': original_attendance_data,
                            'after': {
                                'check_in_time': attendance_record.check_in_time.isoformat() if attendance_record.check_in_time else None,
                                'check_out_time': attendance_record.check_out_time.isoformat() if attendance_record.check_out_time else None,
                                'status': attendance_record.status,
                                'is_regularized': attendance_record.is_regularized,
                                'workhours': float(attendance_record.workhours) if attendance_record.workhours else 0,
                                'overtime_hours': float(attendance_record.overtime_hours) if attendance_record.overtime_hours else 0
                            },
                            'approved_values': {
                                'check_in_time': final_approved_check_in.isoformat() if final_approved_check_in else None,
                                'check_out_time': final_approved_check_out.isoformat() if final_approved_check_out else None,
                                'status': final_approved_status,
                                'leave_type': leave_policy.leave_type if leave_policy else None
                            }
                        }
                    )
                elif action_type == 'rejected':
                    regularization_request.status = 'rejected'
                    regularization_request.save()
                
                # Log the approval/rejection
                log_changes = {
                    'action': action_type,
                    'before': original_state,
                    'after': {
                        'status': action_type,
                        'reviewer_comments': reviewer_comments,
                        'reviewed_at': regularization_request.reviewed_at.isoformat()
                    }
                }
                
                # Add HR override information to log if applicable
                if action_type == 'approved':
                    log_changes['hr_modifications'] = hr_modifications_data
                
                self.create_log(
                    request=request,
                    action='UPDATE',
                    model_name='AttendanceRegularizationRequest',
                    record_id=regularization_request.id,
                    changes=log_changes
                )
                
                # Serialize and return response
                serializer = AttendanceRegularizationRequestSerializer(regularization_request)

                if os.environ.get('PROJECT_ENVIRONMENT') == 'development':
                    link = f'{DEVELOPEMENT_BASE_LINK}attendance/attendance-regularization-request'
                else:
                    link = f'{PRODUCTION_BASE_LINK}attendance/attendance-regularization-request'
                
                response_message = f"Regularization request {action_type} successfully."
                if action_type == 'approved':
                    response_message += " Attendance record has been updated and marked as regularized."
                    
                    # Add information about HR modifications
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
                    
                    title= "Attendance Regularization Request Approved"
                    description = f"Your requested regularization has been approved by {request.user}"
                elif action_type == 'rejected':
                    response_message += " The request has been rejected."
                    title = "Attendance Regularization Request Rejected"
                    description = f"Your requested regularization has been rejected by {request.user}"

                notification = notification_service.create_notification(title=title, description=description,
                                                                    link=link,company=regularization_request.employee.employee_company)
                notification_service.send_to_user(notification,regularization_request.employee.employee_id)
                
                response_data = {
                    "message": response_message,
                    "regularization_request": serializer.data,
                    "action_taken": action_type
                }
                
                # Add HR modification details to response if approved
                if action_type == 'approved':
                    response_data["hr_modifications"] = {
                        "original_request": hr_modifications_data['original_requested'],
                        "approved_values": hr_modifications_data['hr_approved'],
                        "hr_overrides_applied": hr_modifications_data['hr_overrides_applied']
                    }
                    
                    # Add leave balance information if leave was deducted
                    if leave_policy:
                        try:
                            updated_balance = EmployeeLeaveBalance.objects.get(
                                employee=regularization_request.employee,
                                leave_policy=leave_policy,
                                year=timezone.now().year
                            )
                            response_data["leave_balance_update"] = {
                                "leave_type": leave_policy.leave_type,
                                "days_deducted": 1,
                                "remaining_balance": updated_balance.get_available_balance()
                            }
                        except EmployeeLeaveBalance.DoesNotExist:
                            pass
                
                return Response(response_data, status=status.HTTP_200_OK)
                    
        except Exception as e:
            return Response(
                {"detail": f"An error occurred: {str(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )
            
    @require_permission(['attendance-regularization-request'],['pending_request'])
    @action(detail=False, methods=['GET'], url_path='pending-requests',url_name='get_pending_requests')
    def get_pending_requests(self, request):
        """
        Get all pending regularization requests with optional filters.
        """
        try:
            # Get query parameters
            employee_id = request.query_params.get('employee_id')
            department_id = request.query_params.get('department_id')
            company_id = request.query_params.get('company_id')
            date_from = request.query_params.get('date_from')
            date_to = request.query_params.get('date_to')

            if not company_id:
                return Response(
                    {"detail": "company_id is required."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # FIXED: Check for both null AND empty string reviewer_comments
            from django.db.models import Q
            companies,locations = PrivateUserData._get_user_company_and_location(request)
            queryset = AttendanceRegularizationRequest.objects.filter(
                status='pending',
                employee__employee_company__in=companies,
                employee__employee_working_location__in=locations
            ).select_related('employee', 'attendance_record')
            
            
            # Apply filters
            if employee_id:
                queryset = queryset.filter(employee__employee_id=employee_id)
            
            if department_id:
                queryset = queryset.filter(employee__employee_department__id=department_id)
            
            if company_id:
                queryset = queryset.filter(employee__employee_company__id=company_id)
            
            if date_from:
                try:
                    from_date = datetime.strptime(date_from, '%Y-%m-%d').date()
                    queryset = queryset.filter(date__gte=from_date)
                except ValueError:
                    return Response(
                        {"detail": "Invalid date_from format. Use YYYY-MM-DD."},
                        status=status.HTTP_400_BAD_REQUEST
                    )
            
            if date_to:
                try:
                    to_date = datetime.strptime(date_to, '%Y-%m-%d').date()
                    queryset = queryset.filter(date__lte=to_date)
                except ValueError:
                    return Response(
                        {"detail": "Invalid date_to format. Use YYYY-MM-DD."},
                        status=status.HTTP_400_BAD_REQUEST
                    )
            
            # Order by creation date (oldest first)
            queryset = queryset.order_by('created_at')
            
            # Log the read action
            self.create_log(
                request=request,
                action='READ',
                model_name='AttendanceRegularizationRequest',
                changes={
                    'action': 'get_pending_requests',
                    'filters': {
                        'employee_id': employee_id,
                        'department_id': department_id,
                        'company_id': company_id,
                        'date_from': date_from,
                        'date_to': date_to
                    },
                    'total_pending': queryset.count(),
                }
            )
            
            # Serialize and return
            serializer = AttendanceRegularizationRequestSerializer(queryset, many=True)
            
            return Response({
                "total_pending_requests": queryset.count(),
                "filters_applied": {
                    'employee_id': employee_id,
                    'department_id': department_id,
                    'company_id': company_id,
                    'date_from': date_from,
                    'date_to': date_to
                },
                "pending_requests": serializer.data
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response(
                {"detail": f"An error occurred: {str(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )
        
    @require_permission(['attendance-regularization-request'],['view'])
    @action(detail=False, methods=['GET'], url_path='request-history',url_name='get_request_history')
    def get_request_history(self, request):
        """
        Get regularization request history with optional filters.
        Query parameters:
        - employee_id: Filter by employee ID
        - status: Filter by status (pending, approved, rejected)
        - date_from: Filter from date (YYYY-MM-DD)
        - date_to: Filter to date (YYYY-MM-DD)
        """
        try:
            # Get query parameters
            employee_id = request.query_params.get('employee_id')
            status_filter = request.query_params.get('status', '').lower()
            date_from = request.query_params.get('date_from')
            date_to = request.query_params.get('date_to')
            
            # Start with all requests
            companies,locations = PrivateUserData._get_user_company_and_location(request)
            if request.user.is_superuser:
                queryset = AttendanceRegularizationRequest.objects.filter(
                    employee__employee_company__in=companies,
                    employee__employee_working_location__in=locations
                ).select_related('employee', 'attendance_record')
            else:
                queryset = AttendanceRegularizationRequest.objects.filter(
                    employee__employee_id = request.user.username,
                    employee__employee_company__in=companies,
                    employee__employee_working_location__in=locations
                ).select_related('employee', 'attendance_record')
            # Apply filters
            if employee_id:
                queryset = queryset.filter(employee__employee_id=employee_id)
            
            if status_filter:
                if status_filter == 'pending':
                    queryset = queryset.filter(status='pending')
                elif status_filter == 'approved':
                    queryset = queryset.filter(status='approved')
                elif status_filter == 'rejected':
                    queryset = queryset.filter(status='rejected')
                else:
                    return Response(
                        {"detail": "Invalid status. Use 'pending', 'approved', or 'rejected'."},
                        status=status.HTTP_400_BAD_REQUEST
                    )
            
            if date_from:
                try:
                    from_date = datetime.strptime(date_from, '%Y-%m-%d').date()
                    queryset = queryset.filter(date__gte=from_date)
                except ValueError:
                    return Response(
                        {"detail": "Invalid date_from format. Use YYYY-MM-DD."},
                        status=status.HTTP_400_BAD_REQUEST
                    )
            
            if date_to:
                try:
                    to_date = datetime.strptime(date_to, '%Y-%m-%d').date()
                    queryset = queryset.filter(date__lte=to_date)
                except ValueError:
                    return Response(
                        {"detail": "Invalid date_to format. Use YYYY-MM-DD."},
                        status=status.HTTP_400_BAD_REQUEST
                    )
            
            # Order by creation date (newest first)
            queryset = queryset.order_by('-created_at')
            
            # Log the read action
            self.create_log(
                request=request,
                action='READ',
                model_name='AttendanceRegularizationRequest',
                changes={
                    'action': 'get_request_history',
                    'filters': {
                        'employee_id': employee_id,
                        'status': status_filter,
                        'date_from': date_from,
                        'date_to': date_to
                    },
                    'total_records': queryset.count()
                }
            )
            
            # Serialize and return
            serializer = AttendanceRegularizationRequestSerializer(queryset, many=True)
            
            return Response({
                "total_requests": queryset.count(),
                "filters_applied": {
                    'employee_id': employee_id,
                    'status': status_filter,
                    'date_from': date_from,
                    'date_to': date_to
                },
                "request_history": serializer.data
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            return Response(
                {"detail": f"An error occurred: {str(e)}"},
                status=status.HTTP_400_BAD_REQUEST
            )

    @require_permission(['attendance-regularization-request'],['view'])
    @action(detail=False, methods=['GET'], url_path='list-by-date',url_name='list-by-date')
    def list_by_date(self, request):
        """List attendance records for a specific date with optional filters."""
        try:
            # Get query parameters
            date_str = request.query_params.get('date')
            employee_id = request.query_params.get('employee_id')
            department_id = request.query_params.get('department_id')
            status_filter = request.query_params.get('status')
            company_id = request.query_params.get('company_id')
            location_id = request.query_params.get('location_id')
            location=None
            
            if not date_str:
                return Response(
                    {"detail": "Date parameter is required."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            if not company_id:
                return Response(
                    {"detail": "Company ID is required."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Parsing date
            try:
                target_date = datetime.strptime(date_str, '%Y-%m-%d').date()
            except ValueError:
                return Response(
                    {"detail": "Invalid date format. Use YYYY-MM-DD."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Build query
            if request.user.is_superuser:
                queryset = AttendanceRecord.objects.filter(date=target_date)
            else:
                queryset = AttendanceRecord.objects.filter(date=target_date,employee__employee_id = request.user.username)
            
            # Apply filters
            if company_id:
                queryset = queryset.filter(employee__employee_company__id=company_id)
            if employee_id:
                queryset = queryset.filter(employee__employee_id=employee_id)
            if department_id:
                queryset = queryset.filter(employee__employee_department__id=department_id)
            if status_filter:
                queryset = queryset.filter(status=status_filter)
            if location_id:
                location = CompanyLocation.objects.filter(pk=location_id).first()
            
            # Order by check-in time, then by employee name
            # queryset = queryset.order_by('check_in_time', 'employee__employee_first_name')
            queryset = queryset.order_by('employee__employee_id')
            
            serializer = AttendanceRecordSerializer(queryset, many=True)

            # Holiday information
            is_holiday = False
            holiday_name = None
            holiday_info = None
            company = None

            if company_id:
                try:
                    company = Company.objects.get(id=company_id)
                    is_holiday = Holiday.is_date_off(company, target_date,location)
                    if is_holiday:
                        # Try to get holiday details
                        from django.db.models import Q
                        if location:
                            location_filter = Q(location=location)
                        else:
                            location_filter = Q(location__isnull=True)
                        holiday = Holiday.objects.filter(
                            Q(company=company) & location_filter &
                            (Q(date=target_date, end_date__isnull=True) | 
                            Q(date__lte=target_date, end_date__gte=target_date) |
                            Q(is_recurring_monthly=True, date__day=target_date.day) |
                            Q(is_recurring_yearly=True, date__day=target_date.day, date__month=target_date.month)
                        )).first()
                        
                        # If not found, check weekly recurring holidays
                        if not holiday:
                            holiday = Holiday.objects.filter(
                                company=company,
                                is_recurring_weekly=True,
                            ).filter(location_filter).first()
                        
                        if holiday:
                            holiday_name = holiday.name
                            holiday_type = 'weekly' if holiday.is_recurring_weekly else \
                                        'monthly' if holiday.is_recurring_monthly else \
                                        'yearly' if holiday.is_recurring_yearly else 'one-time'
                            
                            holiday_info = {
                                'name': holiday.name,
                                'type': holiday_type,
                                'description': holiday.description or ''
                            }
                except Company.DoesNotExist:
                    pass
                except Exception:
                    pass
            
            # Get summary statistics
            total_records = queryset.count()
            
            # Status breakdown
            status_breakdown = {}
            for status_code, status_display in AttendanceRecord.ATTENDANCE_STATUS:
                count = queryset.filter(status=status_code).count()
                if count > 0:
                    status_breakdown[status_code] = {
                        'count': count,
                        'display': status_display
                    }
            
            # Department breakdown (if not filtering by specific department)
            department_breakdown = {}
            if not department_id:
                departments = queryset.values_list('employee__employee_department__name', flat=True).distinct()
                for dept in departments:
                    if dept:
                        dept_count = queryset.filter(employee__employee_department__name=dept).count()
                        department_breakdown[dept] = dept_count
            
            # Log the read action
            self.create_log(
                request=request,
                action='READ',
                model_name='AttendanceRecord',
                changes={
                    'query_params': request.query_params.dict(),
                    'total_records': total_records
                }
            )
            
            return Response({
                'date': date_str,
                'weekday': target_date.strftime('%A'),
                'is_holiday': is_holiday,
                'holiday_name': holiday_name,
                'holiday_info': holiday_info,
                'company': {
                    'id': company.id,
                    'name': company.name,
                    'company_location': CompanyLocationSerializer(CompanyLocation.objects.filter(company=company).first()).data
                } if company else None,
                'filters_applied': {
                    'company_id': company_id,
                    'employee_id': employee_id,
                    'department_id': department_id,
                    'status': status_filter
                },
                'summary': {
                    'total_records': total_records,
                    'status_breakdown': status_breakdown,
                    'department_breakdown': department_breakdown
                },
                'attendance_records': serializer.data
            })
            
        except Exception as e:
            return Response({"detail": str(e)}, status=status.HTTP_400_BAD_REQUEST)
