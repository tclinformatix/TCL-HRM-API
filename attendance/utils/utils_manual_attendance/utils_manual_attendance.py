from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.pagination import Pagination
from rest_framework.exceptions import ValidationError
from ...models import AttendanceRecord,AttendanceSettings
from system_manager.utils.audit_log import AuditLogMixin
from business_company.serializers import CompanyListSerializer
from django.db import transaction
from attendance.serializers.attendance_record_serializer import AttendanceRecordSerializer
from ...serializers.manual_attendance_serializer import ManualAttendanceRecordSerializer
from business_company.models import Company,Holiday
from service_leave_management.models import CompanyLeavePolicy,EmployeeLeaveBalance,LeaveRequest
from employee.models import EmployeeBasicInformation,EmployeeWorkSchedule
from django.utils import timezone
import pytz
from django.db.models import Q, OuterRef, Subquery, Case, When
from datetime import timedelta,datetime
from audit.models import CRUDLog

class ManualAttendanceUtils(AuditLogMixin):

    def __init__(self,request):
        self.request = request

    def utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static","false")
        location = self.request.query_params.get("location","false")
        department = self.request.query_params.get("department","false")
        employee = self.request.query_params.get("employee","false")
        leave = self.request.query_params.get("leave","false")

        if static == "true":
            companies,locations = PrivateUserData._get_user_company_and_location(self.request)
            builder.add_serializer("companies",companies,CompanyListSerializer)
            builder.add_choices("status",AttendanceRecord.ATTENDANCE_STATUS)
        if location == "true":
            builder.add_location()
        if department == "true":
            builder.add_department()
        if employee == "true":
            builder.add_employee(status=['Active'])
        if leave == "true":
            builder.add_leave()
        return builder.build()

    def fetch_employees(self):
        try:
            company_id = self.request.query_params.get('company_id')
            if not company_id:
                raise ValidationError("Company ID is required")
            location_id = self.request.query_params.get('location_id')

            if location_id:
                PrivateUserData.can_action(self.request,company_id,location_id)
            else:
                PrivateUserData.can_action(self.request,company_id)

            department_id = self.request.query_params.get('department_id')
            employee_id = self.request.query_params.get('employee_id')
            status_ = self.request.query_params.get('status')
            date_str = self.request.query_params.get('date')
            search = self.request.query_params.get('search')

            if not date_str:
                raise ValidationError("Date is required")

            try:
                target_date = datetime.strptime(date_str, '%Y-%m-%d').date()
            except ValueError:
                raise ValidationError("Invalid date format. Use YYYY-MM-DD.")

            queryset = EmployeeBasicInformation.objects.filter(
                employee_company__id=company_id,
                employee_status='Active'
            ).select_related(
                'employee_department',
                'employee_designation',
                'employee_company'
            )
            if location_id:
                queryset = queryset.filter(employee_working_location__id=location_id)
            if department_id:
                queryset = queryset.filter(employee_department__id=department_id)
            if search:
                queryset = queryset.filter(Q(employee_id__icontains=search)|
                                           Q(employee_first_name__icontains=search)|
                                           Q(employee_middle_name__icontains=search)|
                                           Q(employee_last_name__icontains=search))
            if employee_id:
                queryset = queryset.filter(employee_id=employee_id)

            queryset = queryset.annotate(
                attendance_status=Subquery(
                    AttendanceRecord.objects.filter(
                        employee=OuterRef('pk'), date=target_date
                    ).values('status')[:1]
                )
            )
            if status_:
                queryset = queryset.order_by(
                    Case(When(attendance_status=status_, then=0), default=1),
                    'employee_id'
                )
            else:
                queryset = queryset.order_by('attendance_status', 'employee_id')

            paginator = Pagination()
            paginated_qs = paginator.paginate_queryset(queryset, self.request)

            employees_data = []
            attendance_records = AttendanceRecord.objects.filter(date=target_date)
            if status_:
                attendance_records = attendance_records.filter(status=status_)

            for employee in paginated_qs:
                employee_attendance = attendance_records.filter(employee=employee).first()
                if not employee_attendance:
                    employee_attendance_data = {}
                else:
                    employee_attendance_data = ManualAttendanceRecordSerializer(employee_attendance).data
                employee_data = {
                    'employee_id': employee.employee_id,
                    'full_name': employee.employee_full_name(),
                    'department': {
                        'id': employee.employee_department.id if employee.employee_department else None,
                        'name': employee.employee_department.name if employee.employee_department else None
                    },
                    'designation': {
                        'id': employee.employee_designation.id if employee.employee_designation else None,
                        'title': employee.employee_designation.title if employee.employee_designation else None
                    },
                    'status': employee.employee_status,
                    'joining_date': employee.employee_joining_date.strftime('%Y-%m-%d') if employee.employee_joining_date else None,
                    'attendance_record':employee_attendance_data,
                    'is_holiday': Holiday.is_date_off(employee.employee_company,target_date,employee.employee_working_location)
                }
                employees_data.append(employee_data)

            paginated_data = paginator.get_paginated_response(employees_data)

            return {
                'total_employees': paginated_data['count'],
                'paginated_data': paginated_data
            }
        except Exception:
            raise

    @transaction.atomic
    def create_attendance_record(self):
        try:
            date_str = self.request.data.get('date')
            employee_id = self.request.data.get('employee_id')
            company_id = self.request.data.get('company_id')
            if not company_id:
                raise ValidationError("Company ID is required")
            PrivateUserData.can_action(self.request,company_id)

            if not employee_id:
                raise ValidationError("Employee ID is required")

            attendance_settings = AttendanceSettings.objects.filter(company__id=company_id).first()
            if not attendance_settings:
                raise ValidationError("No Attendance Settings Configured")

            try:
                target_date = datetime.strptime(date_str, '%Y-%m-%d').date()
            except ValueError:
                raise ValidationError("Invalid date format. Use YYYY-MM-DD.")

            employee = EmployeeBasicInformation.objects.get(employee_id=employee_id)
            existing_record = AttendanceRecord.objects.filter(
                employee=employee,
                date=target_date
            ).first()

            if existing_record:
                raise ValidationError(f"Attendance record already exists for {target_date}")

            # Parse times if provided
            check_in_time = None
            check_out_time = None

            check_in_str = self.request.data.get('check_in_time')
            check_out_str = self.request.data.get('check_out_time')

            if check_in_str:
                try:
                    # Parse time and combine with date
                    check_in_time_parsed = datetime.strptime(check_in_str, '%H:%M:%S').time()
                    check_in_time = timezone.make_aware(
                        datetime.combine(target_date, check_in_time_parsed),
                        pytz.timezone(attendance_settings.time_zone)
                    )
                except ValueError:
                    raise ValidationError("Invalid check-in time format. Use HH:MM:SS")

            if check_out_str:
                try:
                    check_out_time_parsed = datetime.strptime(check_out_str, '%H:%M:%S').time()
                    check_out_time = timezone.make_aware(
                        datetime.combine(target_date, check_out_time_parsed),
                        pytz.timezone(attendance_settings.time_zone)
                    )
                except ValueError:
                    raise ValidationError("Invalid check-out time format. Use HH:MM:SS")

            # Validate check-in is before check-out
            if check_in_time and check_out_time and check_in_time >= check_out_time:
                raise ValidationError("Check-out time must be after check-in time")

            # Calculate work hours if both times provided
            work_hours = 0.0
            overtime_hours = 0.0

            if check_in_time and check_out_time:
                # Calculate total minutes worked
                time_diff = check_out_time - check_in_time
                total_minutes = int(time_diff.total_seconds() / 60)

                # Get break duration from employee's work schedule
                work_schedule = EmployeeWorkSchedule.objects.filter(
                    employee=employee,
                    is_current=True,
                    effective_from__lte=target_date,
                    effective_to__gte=target_date
                ).first()

                break_minutes = 60  # Default break time
                standard_hours = 8.0  # Default standard hours

                if work_schedule and work_schedule.workshift:
                    break_minutes = work_schedule.workshift.break_duration_minutes

                    # Calculate standard hours from work schedule
                    shift = work_schedule.workshift
                    shift_start = datetime.combine(target_date, shift.start_time)
                    shift_end = datetime.combine(target_date, shift.end_time)

                    if shift.is_night_shift and shift.end_time <= shift.start_time:
                        shift_end = shift_end + timedelta(days=1)

                    standard_minutes = (shift_end - shift_start).total_seconds() / 60 - break_minutes
                    standard_hours = max(0, standard_minutes / 60)

                # Calculate net working hours
                net_working_minutes = max(0, total_minutes - break_minutes)
                work_hours = round(net_working_minutes / 60, 2)

                # Calculate overtime
                overtime_hours = max(0, work_hours - standard_hours)

            attendance_status = self.request.data.get('status', 'present')
            if attendance_status == 'on leave':

                leave_type_id = self.request.data.get('leave_id')
                if not leave_type_id:
                    raise ValidationError("No leave type provided")

                leave_type = CompanyLeavePolicy.objects.get(id=leave_type_id)
                current_year = timezone.now().year
                employee_leave_balance, created = EmployeeLeaveBalance.objects.get_or_create(employee=employee, leave_policy=leave_type, year=current_year)
                if employee_leave_balance.get_available_balance() > 0:

                    if LeaveRequest.objects.filter(employee=employee, leave_start_date__lte=target_date, leave_end_date__gte=target_date, status='Approved').exists():
                        raise ValidationError("Employee Already has a leave request approved on this date. Cannot add new leave request.")

                    leave_request = LeaveRequest(
                        employee=employee,
                        leave_policy=leave_type,
                        leave_start_date=target_date,
                        leave_end_date=target_date,
                        leave_days=1,
                        status='Approved',
                        balance_already_updated=True

                    )
                    leave_request.save(skip_custom_logic=True)
                    employee_leave_balance.total_used_days += 1
                    employee_leave_balance.save()
                else:
                    raise ValidationError(f"No more leave days available for this type - {leave_type.leave_type}.")

            # Create attendance record
            attendance_record  = AttendanceRecord.objects.create(
                employee=employee,
                date=target_date,
                check_in_time=check_in_time,
                check_out_time=check_out_time,
                status=attendance_status,
                check_in_method='manual',
                check_out_method='manual',
                check_in_location=self.request.data.get('check_in_location') or 'Manual Entry',
                check_out_location=self.request.data.get('check_out_location') or 'Manual Entry',
                workhours=work_hours,
                overtime_hours=overtime_hours,
                manually_attendance_notes=self.request.data.get('manually_attendance_notes', 'Manual attendance entry'),
                created_by=self.request.user,
                is_regularized=True
            )

            # Serialize the created record
            serializer = AttendanceRecordSerializer(attendance_record)

            self.log_action(
                request=self.request,
                action='CREATE',
                model_name='AttendanceRecord',
                record_id=attendance_record.id,
                changes={
                    'action': 'CREATE',
                    'date': date_str,
                    'company_id': company_id,
                    'employee_id': employee_id
                }
            )

            return {
                'message': 'Attendance record created successfully',
                'attendance_record': serializer.data
            }

        except Exception:
            raise

    @transaction.atomic
    def update_attendance_record(self):
        try:
            employee_id = self.request.data.get('employee_id')
            date_str = self.request.data.get('date')
            check_in_str = self.request.data.get('check_in_time')
            check_out_str = self.request.data.get('check_out_time')
            new_status = self.request.data.get('status')
            old_leave_id = self.request.data.get('old_leave_id')
            new_leave_id = self.request.data.get('new_leave_id')
            new_notes = self.request.data.get('notes', '')

            employee = EmployeeBasicInformation.objects.select_related('employee_company').get(employee_id=employee_id)
            PrivateUserData.can_action(self.request,employee.employee_company.pk)

            try:
                target_date = datetime.strptime(date_str, '%Y-%m-%d').date()
            except ValueError:
                raise ValidationError("Invalid date format. Use YYYY-MM-DD.")
            attendance_record = AttendanceRecord.objects.get(employee=employee,date=target_date)

            if attendance_record.is_locked:
                raise ValidationError("Attendance is Locked.")
            company = attendance_record.employee.employee_company
            attendance_settings = AttendanceSettings.objects.filter(company=company).first()

            if not attendance_settings:
                raise ValidationError("Attendance Settings not Configured")

            original_values = {
                'check_in_time': attendance_record.check_in_time,
                'check_out_time': attendance_record.check_out_time,
                'status': attendance_record.status,
                'workhours': attendance_record.workhours,
                'overtime_hours': attendance_record.overtime_hours,
                'manually_attendance_notes': attendance_record.manually_attendance_notes,
                'check_in_location': attendance_record.check_in_location,
                'check_out_location': attendance_record.check_out_location
            }
            updated_fields = []
            # Update check-in time
            if 'check_in_time' in self.request.data:
                if check_in_str:
                    try:
                        check_in_time_parsed = datetime.strptime(check_in_str, '%H:%M:%S').time()
                        attendance_record.check_in_time = timezone.make_aware(
                            datetime.combine(attendance_record.date, check_in_time_parsed),
                            pytz.timezone(attendance_settings.time_zone)
                        )
                        updated_fields.append('check_in_time')
                    except ValueError:
                        raise ValidationError("Invalid check-in time format. Use HH:MM:SS")
                else:
                    attendance_record.check_in_time = None
                    updated_fields.append('check_in_time')
            
            # Update check-out time
            if 'check_out_time' in self.request.data:
                if check_out_str:
                    try:
                        check_out_time_parsed = datetime.strptime(check_out_str, '%H:%M:%S').time()
                        attendance_record.check_out_time = timezone.make_aware(
                            datetime.combine(attendance_record.date, check_out_time_parsed),
                            pytz.timezone(attendance_settings.time_zone)
                        )
                        updated_fields.append('check_out_time')
                    except ValueError:
                        raise ValidationError("Invalid check-out time format. Use HH:MM:SS")
                else:
                    attendance_record.check_out_time = None
                    updated_fields.append('check_out_time')
            
            # Validate times
            if attendance_record.check_in_time and attendance_record.check_out_time:
                if attendance_record.check_in_time >= attendance_record.check_out_time:
                    raise ValidationError("Check-out time must be after check-in time")
            
            # Update other fields
            if 'status' in self.request.data:
                if new_status == 'holiday':
                    attendance_record.delete()
                    return {'success': 'Attendance record updated successfully'}
                
                valid_statuses = [choice[0] for choice in AttendanceRecord.ATTENDANCE_STATUS]
                if new_status in valid_statuses:
                    
                    old_status = attendance_record.status
                    if old_status == 'on leave':
                        leave_type = CompanyLeavePolicy.objects.get(pk=old_leave_id)
                        overlapping_leave_request = LeaveRequest.objects.filter(
                            employee=employee,
                            leave_policy=leave_type,
                            leave_start_date__lte=target_date,
                            leave_end_date__gte=target_date,
                            status='Approved'
                        ).first()
                        
                        if overlapping_leave_request:
                            leave_type = overlapping_leave_request.leave_policy
                            current_year = timezone.now().year
                            
                            # Get employee leave balance
                            employee_leave_balance, created = EmployeeLeaveBalance.objects.get_or_create(
                                employee=employee, 
                                leave_policy=leave_type, 
                                year=current_year
                            )
                            
                            # Store original leave request details
                            original_start = overlapping_leave_request.leave_start_date
                            original_end = overlapping_leave_request.leave_end_date
                            original_reason = overlapping_leave_request.leave_reason
                            
                            # Delete the original leave request
                            overlapping_leave_request.delete()
                            
                            # Restore one day to the balance (for the work day)
                            if not created:
                                employee_leave_balance.total_used_days = max(0, employee_leave_balance.total_used_days - 1)
                                employee_leave_balance.save()
                            
                            # Create new leave requests for periods before and after the work day
                            split_message = ""
                            
                            # Create leave request for period BEFORE work day (if any)
                            if original_start < target_date:
                                # Calculate working days for before period
                                before_working_days = 0
                                current_date = original_start
                                before_end = target_date - timedelta(days=1)
                                
                                while current_date <= before_end:
                                    if leave_type.include_holidays:
                                        before_working_days += 1
                                    elif not Holiday.is_date_off(company, current_date,employee.employee_working_location):
                                        before_working_days += 1
                                    current_date += timedelta(days=1)
                                
                                if before_working_days > 0:
                                    leave_request_before = LeaveRequest(
                                        employee=employee,
                                        leave_policy=leave_type,
                                        leave_start_date=original_start,
                                        leave_end_date=target_date - timedelta(days=1),
                                        leave_days=before_working_days,
                                        status='Approved',
                                        balance_already_updated=True,
                                        leave_reason=f"Split from original leave ({original_start} to {original_end}) - employee worked on {target_date}. Original reason: {original_reason or 'N/A'}"
                                    )
                                    leave_request_before.save(skip_custom_logic=True)
                                    employee_leave_balance.total_used_days += before_working_days
                                    split_message += f"Leave period {original_start} to {target_date - timedelta(days=1)} maintained. "
                            
                            # Create leave request for period AFTER work day (if any)
                            if original_end > target_date:
                                # Calculate working days for after period
                                after_working_days = 0
                                current_date = target_date + timedelta(days=1)
                                after_end = original_end
                                
                                while current_date <= after_end:
                                    if leave_type.include_holidays:
                                        after_working_days += 1
                                    elif not Holiday.is_date_off(company, current_date, employee.employee_working_location):
                                        after_working_days += 1
                                    current_date += timedelta(days=1)
                                
                                if after_working_days > 0:
                                    leave_request_after = LeaveRequest(
                                        employee=employee,
                                        leave_policy=leave_type,
                                        leave_start_date=target_date + timedelta(days=1),
                                        leave_end_date=original_end,
                                        leave_days=after_working_days,
                                        status='Approved',
                                        balance_already_updated=True,
                                        leave_reason=f"Split from original leave ({original_start} to {original_end}) - employee worked on {target_date}. Original reason: {original_reason or 'N/A'}"
                                    )
                                    leave_request_after.save(skip_custom_logic=True)
                                    employee_leave_balance.total_used_days += after_working_days
                                    split_message += f"Leave period {target_date + timedelta(days=1)} to {original_end} maintained."
                            
                            # Save the updated balance
                            employee_leave_balance.save()
                            
                            # Add split information to attendance notes
                            split_info = f"Original leave request ({original_start} to {original_end}) was split due to attendance on {target_date}. {split_message}"
                            existing_notes = attendance_record.notes or ''
                            timestamp = timezone.now().strftime('%Y-%m-%d %H:%M:%S')
                            attendance_record.notes = f"{existing_notes}\n[{timestamp}] Leave Split: {split_info}".strip()

                    if new_status == 'on leave':
                        leave_type = CompanyLeavePolicy.objects.get(pk=new_leave_id)
                        current_year = timezone.now().year
                        employee_leave_balance,created = EmployeeLeaveBalance.objects.get_or_create(employee=employee,leave_policy=leave_type,year=current_year)
                        if employee_leave_balance.get_available_balance() > 0:
                            if LeaveRequest.objects.filter(employee=employee,leave_start_date__lte = target_date,leave_end_date__gte = target_date,status='Approved').exists():
                                raise ValidationError(f"Employee {employee.employee_id} already has a leave request on this date")

                            leave_request = LeaveRequest(
                                employee=employee,
                                leave_policy=leave_type,
                                leave_start_date = target_date,
                                leave_end_date = target_date,
                                leave_days = 1,
                                status = 'Approved',
                                balance_already_updated = True
                            )
                            leave_request.save(skip_custom_logic=True)
                            employee_leave_balance.total_used_days += leave_request.leave_days
                            employee_leave_balance.save()
                        else:
                            raise ValidationError(f"No more leave days available for this type -{leave_type.leave_type} for the employee - {employee.employee_id}")

                    attendance_record.status = new_status
                    updated_fields.append('status')
                else:
                    raise ValidationError(f"Invalid status. Choose from: {valid_statuses}")
            
            if 'check_in_location' in self.request.data:
                attendance_record.check_in_location = self.request.data.get('check_in_location') or attendance_record.check_in_location
                updated_fields.append('check_in_location')

            if 'check_out_location' in self.request.data:
                attendance_record.check_out_location = self.request.data.get('check_out_location') or attendance_record.check_out_location
                updated_fields.append('check_out_location')
            
            if 'notes' in self.request.data:
                if new_notes:
                    existing_notes = attendance_record.notes or ''
                    timestamp = timezone.now().strftime('%Y-%m-%d %H:%M:%S')
                    attendance_record.notes = f"{existing_notes}\n[{timestamp}] Manual edit: {new_notes}".strip()
                updated_fields.append('notes')

            if 'manually_attendance_notes' in self.request.data:
                attendance_record.manually_attendance_notes = self.request.data.get('manually_attendance_notes','')
            
            # Recalculate work hours if times were updated
            if attendance_record.check_in_time and attendance_record.check_out_time:
                # Calculate total minutes worked
                time_diff = attendance_record.check_out_time - attendance_record.check_in_time
                total_minutes = int(time_diff.total_seconds() / 60)
                
                # Get break duration from employee's work schedule
                work_schedule = EmployeeWorkSchedule.objects.filter(
                    employee=attendance_record.employee,
                    is_current=True,
                    effective_from__lte=attendance_record.date,
                    effective_to__gte=attendance_record.date
                ).first()
                
                break_minutes = 60  # Default break time
                standard_hours = 8.0  # Default standard hours
                
                if work_schedule and work_schedule.workshift:
                    break_minutes = work_schedule.workshift.break_duration_minutes
                    
                    # Calculate standard hours from work schedule
                    shift = work_schedule.workshift
                    shift_start = datetime.combine(attendance_record.date, shift.start_time)
                    shift_end = datetime.combine(attendance_record.date, shift.end_time)
                    
                    if shift.is_night_shift and shift.end_time <= shift.start_time:
                        shift_end = shift_end + timedelta(days=1)
                    
                    standard_minutes = (shift_end - shift_start).total_seconds() / 60 - break_minutes
                    standard_hours = max(0, standard_minutes / 60)
                
                # Calculate net working hours
                net_working_minutes = max(0, total_minutes - break_minutes)
                work_hours = round(net_working_minutes / 60, 2)
                
                # Calculate overtime
                overtime_hours = max(0, work_hours - standard_hours)
                
                attendance_record.workhours = work_hours
                attendance_record.overtime_hours = overtime_hours
                updated_fields.extend(['workhours', 'overtime_hours'])
            
            attendance_record.updated_by = self.request.user
            attendance_record.is_regularized = True
            # Save the record
            attendance_record.save()
            
            # Prepare changes for logging
            changes = {
                'updated_fields': updated_fields,
                'original_values': {k: str(v) for k, v in original_values.items()},
                'new_values': {
                    'check_in_time': str(attendance_record.check_in_time),
                    'check_out_time': str(attendance_record.check_out_time),
                    'status': attendance_record.status,
                    'workhours': str(attendance_record.workhours),
                    'overtime_hours': str(attendance_record.overtime_hours),
                    'notes': attendance_record.notes,
                    'manually_attendance_notes':attendance_record.manually_attendance_notes,
                    'check_in_location': attendance_record.check_in_location,
                    'check_out_location': attendance_record.check_out_location
                }
            }
            serializer = AttendanceRecordSerializer(attendance_record)
            self.log_action(
                request=self.request,
                action='UPDATE',
                model_name='AttendanceRecord',
                record_id=attendance_record.id,
                changes=changes
            )

            return {
                'message': 'Attendance record updated successfully',
                'updated_fields': updated_fields,
                'attendance_record': serializer.data
            }
        except Exception:
            raise

    @transaction.atomic
    def bulk_update_attendance_record(self):
        try:
            employee_ids = self.request.data.get('employee_ids', [])
            start_date_str = self.request.data.get('start_date')
            end_date_str = self.request.data.get('end_date')
            status_ = self.request.data.get('status')
            check_in_str = self.request.data.get('check_in_time')
            check_out_str = self.request.data.get('check_out_time')
            check_in_location = self.request.data.get('check_in_location', 'Manual Entry')
            check_out_location = self.request.data.get('check_out_location', 'Manual Entry')
            remarks = self.request.data.get('remarks', '')

            if not employee_ids:
                raise ValidationError("Employee IDs are required")

            if not start_date_str or not end_date_str:
                raise ValidationError("Start date and end date are required")

            try:
                start_date = datetime.strptime(start_date_str, '%Y-%m-%d').date()
                end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
            except ValueError:
                raise ValidationError("Invalid date format. Use YYYY-MM-DD.")

            if start_date > end_date:
                raise ValidationError("Start date must be before or equal to end date")

            if end_date > timezone.localdate():
                raise ValidationError("End date cannot be in the future")

            valid_statuses = [choice[0] for choice in AttendanceRecord.ATTENDANCE_STATUS]
            if status_ and status_ not in valid_statuses:
                raise ValidationError(f"Invalid status. Choose from: {valid_statuses}")

            created_records = []
            updated_records = []
            errors = []
            pending_logs = []

            # Cache attendance settings per company so it is fetched once instead of
            # once per employee.
            attendance_settings_cache = {}

            for employee_id in employee_ids:
                try:
                    employee = EmployeeBasicInformation.objects.select_related('employee_company').get(employee_id=employee_id)
                    PrivateUserData.can_action(self.request,employee.employee_company.pk)
                except EmployeeBasicInformation.DoesNotExist:
                    errors.append({"employee_id": employee_id, "error": "Employee not found"})
                    continue

                company_id = employee.employee_company_id
                if company_id not in attendance_settings_cache:
                    attendance_settings_cache[company_id] = AttendanceSettings.objects.filter(company_id=company_id).first()
                attendance_settings = attendance_settings_cache[company_id]
                if not attendance_settings:
                    errors.append({"employee_id": employee_id, "error": "No Attendance Settings Configured"})
                    continue

                # Fetch existing attendance records and work schedules for the whole
                # range in one query each, instead of once per date in the loop.
                existing_records = {
                    record.date: record
                    for record in AttendanceRecord.objects.filter(
                        employee=employee, date__range=(start_date, end_date)
                    )
                }
                work_schedules = list(
                    EmployeeWorkSchedule.objects.filter(
                        employee=employee,
                        is_current=True,
                        effective_from__lte=end_date,
                        effective_to__gte=start_date
                    ).select_related('workshift')
                )

                def get_work_schedule_for_date(target_date):
                    for schedule in work_schedules:
                        if schedule.effective_from <= target_date <= schedule.effective_to:
                            return schedule
                    return None

                current_date = start_date
                while current_date <= end_date:
                    try:
                        check_in_time = None
                        check_out_time = None

                        if check_in_str:
                            try:
                                check_in_time_parsed = datetime.strptime(check_in_str, '%H:%M:%S').time()
                                check_in_time = timezone.make_aware(
                                    datetime.combine(current_date, check_in_time_parsed),
                                    pytz.timezone(attendance_settings.time_zone)
                                )
                            except ValueError:
                                errors.append({
                                    "employee_id": employee_id,
                                    "date": str(current_date),
                                    "error": "Invalid check-in time format. Use HH:MM:SS"
                                })
                                current_date += timedelta(days=1)
                                continue

                        if check_out_str:
                            try:
                                check_out_time_parsed = datetime.strptime(check_out_str, '%H:%M:%S').time()
                                check_out_time = timezone.make_aware(
                                    datetime.combine(current_date, check_out_time_parsed),
                                    pytz.timezone(attendance_settings.time_zone)
                                )
                            except ValueError:
                                errors.append({
                                    "employee_id": employee_id,
                                    "date": str(current_date),
                                    "error": "Invalid check-out time format. Use HH:MM:SS"
                                })
                                current_date += timedelta(days=1)
                                continue

                        if check_in_time and check_out_time and check_in_time >= check_out_time:
                            errors.append({
                                "employee_id": employee_id,
                                "date": str(current_date),
                                "error": "Check-out time must be after check-in time"
                            })
                            current_date += timedelta(days=1)
                            continue

                        existing_record = existing_records.get(current_date)
                        if existing_record and existing_record.is_locked:
                            errors.append({
                                "employee_id": employee_id,
                                "date": str(current_date),
                                "error": "Attendance is Locked."
                            })
                            current_date += timedelta(days=1)
                            continue

                        work_hours = 0.0
                        overtime_hours = 0.0

                        if check_in_time and check_out_time:
                            time_diff = check_out_time - check_in_time
                            total_minutes = int(time_diff.total_seconds() / 60)

                            work_schedule = get_work_schedule_for_date(current_date)

                            break_minutes = 60  # Default break time
                            standard_hours = 8.0  # Default standard hours

                            if work_schedule and work_schedule.workshift:
                                break_minutes = work_schedule.workshift.break_duration_minutes

                                shift = work_schedule.workshift
                                shift_start = datetime.combine(current_date, shift.start_time)
                                shift_end = datetime.combine(current_date, shift.end_time)

                                if shift.is_night_shift and shift.end_time <= shift.start_time:
                                    shift_end = shift_end + timedelta(days=1)

                                standard_minutes = (shift_end - shift_start).total_seconds() / 60 - break_minutes
                                standard_hours = max(0, standard_minutes / 60)

                            net_working_minutes = max(0, total_minutes - break_minutes)
                            work_hours = round(net_working_minutes / 60, 2)
                            overtime_hours = max(0, work_hours - standard_hours)

                        record_status = status_ or (existing_record.status if existing_record else 'present')

                        created = existing_record is None
                        if created:
                            attendance_record = AttendanceRecord(employee=employee, date=current_date)
                        else:
                            attendance_record = existing_record

                        attendance_record.check_in_time = check_in_time
                        attendance_record.check_out_time = check_out_time
                        attendance_record.status = record_status
                        attendance_record.check_in_method = 'manual'
                        attendance_record.check_out_method = 'manual'
                        attendance_record.check_in_location = check_in_location
                        attendance_record.check_out_location = check_out_location
                        attendance_record.workhours = work_hours
                        attendance_record.overtime_hours = overtime_hours
                        attendance_record.manually_attendance_notes = remarks
                        attendance_record.created_by = self.request.user
                        attendance_record.is_regularized = True
                        attendance_record.save()

                        existing_records[current_date] = attendance_record

                        serializer = AttendanceRecordSerializer(attendance_record)
                        if created:
                            created_records.append(serializer.data)
                        else:
                            updated_records.append(serializer.data)

                        pending_logs.append((
                            'CREATE' if created else 'UPDATE',
                            attendance_record.id,
                            {
                                'action': 'BULK_UPDATE',
                                'employee_id': employee_id,
                                'date': str(current_date)
                            }
                        ))

                    except Exception as e:
                        errors.append({
                            "employee_id": employee_id,
                            "date": str(current_date),
                            "error": str(e)
                        })

                    current_date += timedelta(days=1)

            if pending_logs:
                try:
                    user = self.request.user if self.request.user.is_authenticated else None
                    ip_address = PrivateUserData._get_client_ip(self.request)
                    user_agent = self.request.META.get('HTTP_USER_AGENT', '')
                    now = timezone.now()
                    CRUDLog.objects.bulk_create([
                        CRUDLog(
                            user=user,
                            action=action,
                            model_name='AttendanceRecord',
                            record_id=str(record_id),
                            timestamp=now,
                            ip_address=ip_address,
                            user_agent=user_agent,
                            changes=changes
                        )
                        for action, record_id, changes in pending_logs
                    ])
                except Exception as e:
                    print(f"Failed to create audit logs: {str(e)}")

            return {
                'start_date': start_date_str,
                'end_date': end_date_str,
                'summary': {
                    'total_employees': len(employee_ids),
                    'total_created': len(created_records),
                    'total_updated': len(updated_records),
                    'errors_count': len(errors)
                },
                'created_records': created_records,
                'updated_records': updated_records,
                'errors': errors
            }
        except Exception:
            raise

