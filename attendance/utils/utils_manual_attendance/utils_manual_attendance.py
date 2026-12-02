from system_manager.utils.private_user_data import PrivateUserData
from system_manager.utils.metadata_builder import MetadataBuilder
from system_manager.utils.pagination import Pagination
from rest_framework.exceptions import ValidationError
from ...models import AttendanceRecord,AttendanceSettings,AttendanceStatus
from system_manager.utils.audit_log import AuditLogMixin
from business_company.serializers import CompanyListSerializer
from django.db import transaction
from attendance.serializers.attendance_record_serializer import AttendanceRecordSerializer
from ...serializers.manual_attendance_serializer import ManualAttendanceRecordSerializer
from business_company.models import Company,Holiday
from service_leave_management.models import CompanyLeavePolicy,EmployeeLeaveBalance,LeaveRequest
from employee.models import EmployeeBasicInformation,EmployeeWorkSchedule,EmployeeSpecificHoliday
from django.utils import timezone
import pytz
from django.db.models import Q, OuterRef, Subquery
from datetime import timedelta,datetime,date,time as dtime
from audit.models import CRUDLog
from attendance.audit_snapshot import attendance_snapshot
from django.utils.timezone import localtime, now as n
from service_leave_management.utils.utils_service_leavel_management import ServiceLeaveManagementUtils
from attendance.shift_resolver import (
    FALLBACK_BREAK_MINUTES,
    FALLBACK_STANDARD_HOURS,
    resolve_windows,
    shift_metrics,
    standard_hours_for,
)
from system_manager.utils.name_search import NameSearch

def is_holiday_for_employee(employee, target_date, date_off_cache, holiday_days_cache):
    """True when the date is a company/location holiday or one of the
    employee's own weekly off days. The two dicts are caller-owned caches,
    so a long run doesn't re-query the same holidays."""
    cache_key = (employee.employee_company_id, employee.employee_working_location_id, target_date)
    if cache_key not in date_off_cache:
        date_off_cache[cache_key] = Holiday.is_date_off(
            employee.employee_company, target_date, employee.employee_working_location
        )
    if date_off_cache[cache_key]:
        return True

    if employee.pk not in holiday_days_cache:
        holiday_days = set()
        for specific_holiday in EmployeeSpecificHoliday.objects.filter(employee=employee):
            holiday_days.update(str(day).strip().lower() for day in specific_holiday.holiday_days)
        holiday_days_cache[employee.pk] = holiday_days

    return target_date.strftime('%A').lower() in holiday_days_cache[employee.pk]


class ManualAttendanceUtils(AuditLogMixin):

    def __init__(self,request):
        self.request = request
        # Caches for the holiday lookups done per employee/date inside the bulk
        # flows, so a long date range doesn't re-query the same holidays.
        self._date_off_cache = {}
        self._employee_holiday_days_cache = {}
        self.companies,self.locations = PrivateUserData._get_user_company_and_location(self.request)

    @staticmethod
    def _validate_manual_leave_balance(employee, leave_policy, target_date, requested_days=1):
        """
        Validate leave balance for manual attendance leave creation.

        Available balance must be enough for the requested leave AND
        existing pending leave requests of the same leave type must also
        be considered.
        """
        if not leave_policy.is_active:
            raise ValidationError("Leave Policy no longer active")
        if leave_policy.include_earned_leave:
            if not ServiceLeaveManagementUtils.can_take_earned_leave(
                employee,
                leave_policy
            ):
                raise ValidationError(
                    "Not eligible for this leave policy"
                )
        elif leave_policy.is_special_leave:
            if not ServiceLeaveManagementUtils.has_no_regular_leave_balance(
                employee, target_date
            ):
                raise ValidationError(
                    "Cannot take special leave, as other leave is available"
                )
            
        if LeaveRequest.objects.filter(
            employee=employee,
            leave_start_date__lte=target_date,
            leave_end_date__gte=target_date,
            status__in=['Approved','Pending']
        ).exists():
            raise ValidationError(
                "Employee already has approved/pending leave request on this date."
            )
        
        current_year = target_date.year
        employee_leave_balance, created = EmployeeLeaveBalance.objects.get_or_create(
            employee=employee,
            leave_policy=leave_policy,
            year=current_year,
            defaults={
                'total_used_days': 0,
                'leave_balance': leave_policy.leave_days_per_year
            }
        )

        available_balance = employee_leave_balance.get_available_balance()
        pending_days_total = LeaveRequest.get_pending_days(
            employee, leave_policy, current_year
        )

        # Basic balance check
        if requested_days > available_balance:
            raise ValidationError(
                f"Insufficient leave balance for '{leave_policy.leave_type}'. "
                f"Available: {available_balance}, Requested: {requested_days}"
            )

        # Consider other pending leave requests
        if requested_days + pending_days_total > available_balance:
            raise ValidationError(
                f"Insufficient leave balance considering pending requests for "
                f"'{leave_policy.leave_type}'. "
                f"Available: {available_balance}, "
                f"Already Pending: {pending_days_total}, "
                f"Requested: {requested_days}"
            )

        return employee_leave_balance

    def _is_holiday_for_employee(self,employee,target_date):
        """True when the date is a company/location holiday or one of the
        employee's own weekly off days."""
        return is_holiday_for_employee(
            employee, target_date, self._date_off_cache, self._employee_holiday_days_cache
        )

    def utils(self):
        builder = MetadataBuilder(self.request)

        static = self.request.query_params.get("static","false")
        location = self.request.query_params.get("location","false")
        department = self.request.query_params.get("department","false")
        employee = self.request.query_params.get("employee","false")
        leave = self.request.query_params.get("leave","false")
        workshift = self.request.query_params.get("workshift","false")

        if static == "true":
            builder.add_serializer("companies",self.companies,CompanyListSerializer)
            builder.add_choices("status",AttendanceRecord.ATTENDANCE_STATUS)
        if location == "true":
            builder.add_location()
        if department == "true":
            builder.add_department()
        if employee == "true":
            builder.add_employee(status=['Active'],limit=50)
        if leave == "true":
            builder.add_leave()
        if workshift == "true":
            builder.add_workshift()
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
                employee_status='Active',
                employee_working_location__in=self.locations,
                employee_joining_date__lte=target_date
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
                queryset = NameSearch.annotate(
                    queryset,
                    name_fields=(
                        'employee_first_name',
                        'employee_middle_name',
                        'employee_last_name',
                    ),
                )
                queryset = queryset.filter(
                    NameSearch.build_q(search) |
                    Q(employee_id__icontains=search)
                )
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
                queryset = queryset.filter(
                    attendance_records__date=target_date,
                    attendance_records__status=status_
                ).distinct()
            queryset = queryset.order_by('employee_id')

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
                    'is_holiday': Holiday.is_date_off(employee.employee_company,target_date,employee.employee_working_location),
                    'employee_eligible_leave_policies': ServiceLeaveManagementUtils.get_employee_eligible_leave_policies(employee=employee, include_details=False)
                }
                employees_data.append(employee_data)

            paginated_data = paginator.get_paginated_response(employees_data)

            return {
                'total_employees': paginated_data['count'],
                'paginated_data': paginated_data
            }
        except Exception:
            raise

    @staticmethod
    def _roll_night_checkout(employee, target_date, check_in_time, check_out_time):
        """
        Times arrive as HH:MM:SS on the record's date. On a shift that crosses
        midnight a check-out earlier than the check-in belongs to the next day.
        """
        if not (check_in_time and check_out_time) or check_out_time > check_in_time:
            return check_out_time
        from attendance.shift_resolver import resolve_window
        try:
            window = resolve_window(employee, target_date)
        except Exception:
            return check_out_time
        if window.workshift is not None and window.end_dt.date() > target_date:
            return check_out_time + timedelta(days=1)
        return check_out_time

    @transaction.atomic
    def create_attendance_record(self, data=None):
        data = self.request.data if data is None else data
        try:
            date_str = data.get('date')
            employee_id = data.get('employee_id')
            company_id = data.get('company_id')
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

            employee = EmployeeBasicInformation.objects.get(
                employee_id=employee_id, employee_company_id=company_id
            )
            existing_record = AttendanceRecord.objects.filter(
                employee=employee,
                date=target_date
            ).first()

            if existing_record:
                raise ValidationError(f"Attendance record already exists for {target_date}")

            # Locking is a per-row flag, so a closed period is recognised by the
            # company's other locked rows on that date.
            if AttendanceRecord.objects.filter(
                employee__employee_company_id=company_id, date=target_date, is_locked=True
            ).exists():
                raise ValidationError(f"Attendance for {target_date} is locked; no new record can be added.")

            # Parse times if provided
            check_in_time = None
            check_out_time = None

            check_in_str = data.get('check_in_time')
            check_out_str = data.get('check_out_time')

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

            check_out_time = self._roll_night_checkout(employee, target_date, check_in_time, check_out_time)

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

                # Shared with the BioTime sync, so a manually entered day and a synced
                # day are measured against the same shift. See shift_resolver.shift_metrics
                # for the two defects the inline version had.
                standard_hours, break_minutes = shift_metrics(employee, target_date)

                # Calculate net working hours
                net_working_minutes = max(0, total_minutes - break_minutes)
                work_hours = round(net_working_minutes / 60, 2)

                # Calculate overtime
                overtime_hours = max(0, work_hours - standard_hours)

            attendance_status = data.get('status', 'present')
            if attendance_status not in AttendanceStatus.values:
                raise ValidationError(f"Invalid status. Must be one of: {', '.join(AttendanceStatus.values)}")
            if target_date > timezone.localdate():
                raise ValidationError("Attendance cannot be entered for a future date.")
            if attendance_status == 'on_leave':

                leave_type_id = data.get('leave_id')
                if not leave_type_id:
                    raise ValidationError("No leave type provided")

                leave_type = CompanyLeavePolicy.objects.get(id=leave_type_id, company_id=company_id)
                employee_leave_balance = self._validate_manual_leave_balance(
                    employee=employee,
                    leave_policy=leave_type,
                    target_date=target_date,
                    requested_days=1
                )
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

            # Create attendance record
            attendance_record  = AttendanceRecord.objects.create(
                employee=employee,
                date=target_date,
                check_in_time=check_in_time,
                check_out_time=check_out_time,
                status=attendance_status,
                check_in_method='manual',
                check_out_method='manual',
                check_in_location=data.get('check_in_location') or 'Manual Entry',
                check_out_location=data.get('check_out_location') or 'Manual Entry',
                workhours=work_hours,
                overtime_hours=overtime_hours,
                manually_attendance_notes=data.get('manually_attendance_notes', 'Manual attendance entry'),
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
                    'employee_id': employee_id,
                    # Full snapshot so this entry can restore the record if an
                    # automated process ever overwrites it.
                    'new_values': attendance_snapshot(attendance_record)
                }
            )

            return {
                'message': 'Attendance record created successfully',
                'attendance_record': serializer.data
            }

        except Exception:
            raise

    @transaction.atomic
    def update_attendance_record(self, data=None):
        data = self.request.data if data is None else data
        try:
            employee_id = data.get('employee_id')
            date_str = data.get('date')
            check_in_str = data.get('check_in_time')
            check_out_str = data.get('check_out_time')
            new_status = data.get('status')
            old_leave_id = data.get('old_leave_id')
            new_leave_id = data.get('new_leave_id')
            new_notes = data.get('notes', '')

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
            if 'check_in_time' in data:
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
            if 'check_out_time' in data:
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
                attendance_record.check_out_time = self._roll_night_checkout(
                    attendance_record.employee, attendance_record.date,
                    attendance_record.check_in_time, attendance_record.check_out_time,
                )
                if attendance_record.check_in_time >= attendance_record.check_out_time:
                    raise ValidationError("Check-out time must be after check-in time")
            
            # Update other fields
            if 'status' in data:
                if new_status == 'holiday':
                    attendance_record.status = 'holiday'
                    updated_fields.append('status')
                
                valid_statuses = [choice[0] for choice in AttendanceRecord.ATTENDANCE_STATUS]
                if new_status in valid_statuses:
                    
                    old_status = attendance_record.status
                    if old_status == 'on_leave':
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

                            # Store original leave request details
                            original_start = overlapping_leave_request.leave_start_date
                            original_end = overlapping_leave_request.leave_end_date
                            original_reason = overlapping_leave_request.leave_reason

                            # Release the ENTIRE original request from the balance
                            # before replacing it with the split parts. Deleting a
                            # LeaveRequest does not touch the balance by itself, so
                            # releasing only the worked day here would leave the
                            # surviving days counted twice once the split requests
                            # charge them again. _restore_leave_balance() also credits
                            # each balance year the leave actually touched, which
                            # matters for a leave spanning a year boundary.
                            overlapping_leave_request._restore_leave_balance()
                            overlapping_leave_request.delete()

                            # Create new leave requests for periods before and after the work day
                            split_message = ""

                            # Create leave request for period BEFORE work day (if any)
                            if original_start < target_date:
                                leave_request_before = LeaveRequest(
                                    employee=employee,
                                    leave_policy=leave_type,
                                    leave_start_date=original_start,
                                    leave_end_date=target_date - timedelta(days=1),
                                    leave_days=0,
                                    status='Approved',
                                    balance_already_updated=True,
                                    leave_reason=f"Split from original leave ({original_start} to {original_end}) - employee worked on {target_date}. Original reason: {original_reason or 'N/A'}"
                                )
                                # Same holiday rule the leave request itself charges by,
                                # so the days written and the days deducted agree.
                                leave_request_before.leave_days = sum(
                                    leave_request_before.get_days_breakdown_for_year_interval().values()
                                )

                                if leave_request_before.leave_days > 0:
                                    leave_request_before.save(skip_custom_logic=True)
                                    leave_request_before._update_leave_balance()
                                    split_message += f"Leave period {original_start} to {target_date - timedelta(days=1)} maintained. "

                            # Create leave request for period AFTER work day (if any)
                            if original_end > target_date:
                                leave_request_after = LeaveRequest(
                                    employee=employee,
                                    leave_policy=leave_type,
                                    leave_start_date=target_date + timedelta(days=1),
                                    leave_end_date=original_end,
                                    leave_days=0,
                                    status='Approved',
                                    balance_already_updated=True,
                                    leave_reason=f"Split from original leave ({original_start} to {original_end}) - employee worked on {target_date}. Original reason: {original_reason or 'N/A'}"
                                )
                                leave_request_after.leave_days = sum(
                                    leave_request_after.get_days_breakdown_for_year_interval().values()
                                )

                                if leave_request_after.leave_days > 0:
                                    leave_request_after.save(skip_custom_logic=True)
                                    leave_request_after._update_leave_balance()
                                    split_message += f"Leave period {target_date + timedelta(days=1)} to {original_end} maintained."

                            # Add split information to attendance notes
                            split_info = f"Original leave request ({original_start} to {original_end}) was split due to attendance on {target_date}. {split_message}"
                            existing_notes = attendance_record.notes or ''
                            timestamp = timezone.now().strftime('%Y-%m-%d %H:%M:%S')
                            attendance_record.notes = f"{existing_notes}\n[{timestamp}] Leave Split: {split_info}".strip()

                    if new_status == 'on_leave':
                        leave_type = CompanyLeavePolicy.objects.get(pk=new_leave_id)
                        employee_leave_balance = self._validate_manual_leave_balance(
                            employee=employee,
                            leave_policy=leave_type,
                            target_date=target_date,
                            requested_days=1
                        )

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

                    attendance_record.status = new_status
                    updated_fields.append('status')
                else:
                    raise ValidationError(f"Invalid status. Choose from: {valid_statuses}")
            
            if 'check_in_location' in data:
                attendance_record.check_in_location = data.get('check_in_location') or attendance_record.check_in_location
                updated_fields.append('check_in_location')

            if 'check_out_location' in data:
                attendance_record.check_out_location = data.get('check_out_location') or attendance_record.check_out_location
                updated_fields.append('check_out_location')
            
            if 'notes' in data:
                if new_notes:
                    existing_notes = attendance_record.notes or ''
                    timestamp = timezone.now().strftime('%Y-%m-%d %H:%M:%S')
                    attendance_record.notes = f"{existing_notes}\n[{timestamp}] Manual edit: {new_notes}".strip()
                updated_fields.append('notes')

            if 'manually_attendance_notes' in data:
                attendance_record.manually_attendance_notes = data.get('manually_attendance_notes','')
            
            # Recalculate work hours if times were updated
            if attendance_record.check_in_time and attendance_record.check_out_time:
                # Calculate total minutes worked
                time_diff = attendance_record.check_out_time - attendance_record.check_in_time
                total_minutes = int(time_diff.total_seconds() / 60)
                
                standard_hours, break_minutes = shift_metrics(
                    attendance_record.employee, attendance_record.date
                )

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
            attendance_record.recompute_late_minutes()
            
            # Prepare changes for logging
            changes = {
                'action': 'UPDATE',
                'updated_fields': updated_fields,
                'original_values': {k: str(v) for k, v in original_values.items()},
                'new_values': attendance_snapshot(attendance_record)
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

    @staticmethod
    def _approved_leave_policy_id(employee, target_date):
        """Policy id of the approved leave covering this day, if any. Same lookup
        ManualAttendanceRecordSerializer.get_leave uses for the manual page."""
        leave_request = LeaveRequest.objects.filter(
            employee=employee,
            leave_start_date__lte=target_date,
            leave_end_date__gte=target_date,
            status='Approved',
        ).select_related('leave_policy').first()
        return leave_request.leave_policy_id if leave_request else None

    def _user_can(self, action_name):
        from manage_permissions.manage_permission_decorators import check_user_permission
        user = self.request.user
        if user.is_superuser:
            return True
        company_id = getattr(
            getattr(user.employee_profile, 'employee_company', None), 'id', None
        ) if hasattr(user, 'employee_profile') else None
        return check_user_permission(user, 'manual-attendance', action_name, company_id)

    def employee_bulk_save(self):
        """Create or update several days of ONE employee's attendance, each day
        with its own values, all-or-nothing.

        Each row goes through the same create/update path as the single-row
        manual attendance endpoints, so validation, leave handling, hours,
        late minutes and audit logging are identical.

        Returns (payload, ok). When ok is False nothing was saved and
        payload['errors'] lists each failing date.
        """
        from system_manager.utils.error_handler import flatten_error

        data = self.request.data
        employee_id = data.get('employee_id')
        company_id = data.get('company_id')
        shared_remarks = (data.get('remarks') or '').strip()
        rows = data.get('rows') or []

        if not employee_id:
            raise ValidationError("Employee ID is required")
        if not company_id:
            raise ValidationError("Company ID is required")
        if not isinstance(rows, list) or not rows:
            raise ValidationError("No attendance rows provided")
        PrivateUserData.can_action(self.request, company_id)

        employee = EmployeeBasicInformation.objects.filter(
            employee_id=employee_id, employee_company_id=company_id
        ).first()
        if not employee:
            raise ValidationError("Employee not found in this company")

        # Up-front checks, so the user sees every bad row in one go.
        errors = []
        seen_dates = set()
        parsed_rows = []
        for row in rows:
            date_str = (row or {}).get('date')
            try:
                target_date = datetime.strptime(date_str or '', '%Y-%m-%d').date()
            except ValueError:
                errors.append({'date': date_str, 'error': 'Invalid date format. Use YYYY-MM-DD.'})
                continue
            if date_str in seen_dates:
                errors.append({'date': date_str, 'error': 'Date appears more than once.'})
                continue
            seen_dates.add(date_str)
            remarks = (row.get('remarks') or '').strip() or shared_remarks
            if not remarks:
                errors.append({'date': date_str, 'error': 'Remarks are required.'})
                continue
            parsed_rows.append((row, date_str, target_date, remarks))
        if errors:
            return {'errors': errors}, False

        can_update = self._user_can('update')
        can_create = self._user_can('create')

        created, updated = [], []
        with transaction.atomic():
            for row, date_str, target_date, remarks in parsed_rows:
                status_ = row.get('status')
                record = AttendanceRecord.objects.filter(employee=employee, date=target_date).first()
                try:
                    if record:
                        if not can_update:
                            raise ValidationError("You do not have permission to update attendance.")
                        payload = {
                            'employee_id': employee_id,
                            'date': date_str,
                            'check_in_time': row.get('check_in_time') or '',
                            'check_out_time': row.get('check_out_time') or '',
                            'manually_attendance_notes': remarks,
                        }
                        for key in ('check_in_location', 'check_out_location'):
                            if row.get(key):
                                payload[key] = row.get(key)

                        old_status = record.status
                        old_leave_id = self._approved_leave_policy_id(employee, target_date) if old_status == 'on_leave' else None
                        new_leave_id = row.get('leave_id')
                        new_leave_id = int(new_leave_id) if new_leave_id else None
                        if status_ == 'on_leave' and not new_leave_id:
                            raise ValidationError("Leave type is required for On Leave.")

                        # Only send status when it really changes. Re-sending an
                        # unchanged on_leave would split and re-charge the leave.
                        status_changed = status_ and (
                            status_ != old_status
                            or (status_ == 'on_leave' and new_leave_id != old_leave_id)
                        )
                        if status_changed:
                            payload['status'] = status_
                            if old_status == 'on_leave':
                                if not old_leave_id:
                                    raise ValidationError("Could not find the approved leave for this day.")
                                payload['old_leave_id'] = old_leave_id
                            if status_ == 'on_leave':
                                payload['new_leave_id'] = new_leave_id

                        result = self.update_attendance_record(data=payload)
                        updated.append(result['attendance_record'])
                    else:
                        if not can_create:
                            raise ValidationError("You do not have permission to create attendance.")
                        payload = {
                            'employee_id': employee_id,
                            'company_id': company_id,
                            'date': date_str,
                            'status': status_ or 'present',
                            'check_in_time': row.get('check_in_time') or None,
                            'check_out_time': row.get('check_out_time') or None,
                            'check_in_location': row.get('check_in_location') or None,
                            'check_out_location': row.get('check_out_location') or None,
                            'manually_attendance_notes': remarks,
                        }
                        if status_ == 'on_leave':
                            if not row.get('leave_id'):
                                raise ValidationError("Leave type is required for On Leave.")
                            payload['leave_id'] = row.get('leave_id')
                        result = self.create_attendance_record(data=payload)
                        created.append(result['attendance_record'])
                except Exception as e:
                    # create/update are atomic themselves, so a failing row only
                    # rolls back its own savepoint; keep going to report them all.
                    errors.append({'date': date_str, 'error': flatten_error(e)})

            if errors:
                transaction.set_rollback(True)
                return {'errors': errors}, False

        return {
            'message': f'Attendance saved for {len(created) + len(updated)} day(s)',
            'summary': {'created': len(created), 'updated': len(updated)},
            'created_records': created,
            'updated_records': updated,
        }, True

    @transaction.atomic
    def bulk_update_attendance_record(self):
        try:
            employee_ids = self.request.data.get('employee_ids', [])
            start_date_str = self.request.data.get('start_date')
            end_date_str = self.request.data.get('end_date')
            status_ = self.request.data.get('status')
            check_in_str = self.request.data.get('check_in_time')
            check_out_str = self.request.data.get('check_out_time')
            check_in_location = self.request.data.get('check_in_location') or 'Manual Entry'
            check_out_location = self.request.data.get('check_out_location') or 'Manual Entry'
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

            leave_policy = None
            if status_ == 'on_leave':
                leave_type_id = self.request.data.get('leave_id')
                if not leave_type_id:
                    raise ValidationError("No leave type provided")
                leave_policy = CompanyLeavePolicy.objects.filter(id=leave_type_id).first()
                if not leave_policy:
                    raise ValidationError("Invalid leave type")

            created_records = []
            updated_records = []
            errors = []
            pending_logs = []
            holiday_overrides = []

            # Cache attendance settings per company so it is fetched once instead of
            # once per employee.
            attendance_settings_cache = {}
            # Locked dates in the range, per company. Locking is a per-row flag, so a
            # closed day is recognised by the company's other locked rows on that date.
            locked_dates_cache = {}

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

                if leave_policy and leave_policy.company_id != company_id:
                    errors.append({"employee_id": employee_id, "error": "Leave type does not belong to the employee's company"})
                    continue

                if company_id not in locked_dates_cache:
                    locked_dates_cache[company_id] = set(
                        AttendanceRecord.objects.filter(
                            employee__employee_company_id=company_id,
                            date__range=(start_date, end_date),
                            is_locked=True,
                        ).values_list('date', flat=True).distinct()
                    )
                locked_dates = locked_dates_cache[company_id]

                # Fetch existing attendance records and work schedules for the whole
                # range in one query each, instead of once per date in the loop.
                existing_records = {
                    record.date: record
                    for record in AttendanceRecord.objects.filter(
                        employee=employee, date__range=(start_date, end_date)
                    )
                }
                # Resolve the whole range up front, in one query, through the shared
                # resolver. The previous local helper compared
                # ``schedule.effective_from <= target_date <= schedule.effective_to``
                # on fields that are both nullable, so an open-ended schedule raised
                # TypeError - and the query that fed it excluded those schedules
                # anyway.
                bulk_dates = [start_date + timedelta(days=offset)
                              for offset in range((end_date - start_date).days + 1)]
                bulk_windows = resolve_windows([employee], bulk_dates)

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

                        check_out_time = self._roll_night_checkout(employee, current_date, check_in_time, check_out_time)
                        if check_in_time and check_out_time and check_in_time >= check_out_time:
                            errors.append({
                                "employee_id": employee_id,
                                "date": str(current_date),
                                "error": "Check-out time must be after check-in time"
                            })
                            current_date += timedelta(days=1)
                            continue

                        existing_record = existing_records.get(current_date)
                        if (existing_record and existing_record.is_locked) or (
                            existing_record is None and current_date in locked_dates
                        ):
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

                            shift_window = bulk_windows.get((employee.pk, current_date))
                            if shift_window is not None and shift_window.workshift is not None:
                                break_minutes = shift_window.break_minutes
                                standard_hours = standard_hours_for(shift_window)
                            else:
                                break_minutes = FALLBACK_BREAK_MINUTES
                                standard_hours = FALLBACK_STANDARD_HOURS

                            net_working_minutes = max(0, total_minutes - break_minutes)
                            work_hours = round(net_working_minutes / 60, 2)
                            overtime_hours = max(0, work_hours - standard_hours)

                        record_status = status_ or (existing_record.status if existing_record else 'present')

                        # A holiday for this employee always wins over the status
                        # sent in the payload.
                        if self._is_holiday_for_employee(employee, current_date):
                            if record_status != 'holiday':
                                holiday_overrides.append({
                                    "employee_id": employee_id,
                                    "date": str(current_date),
                                    "requested_status": record_status,
                                    "applied_status": 'holiday'
                                })
                            record_status = 'holiday'

                        created = existing_record is None
                        if created:
                            attendance_record = AttendanceRecord(employee=employee, date=current_date)
                        else:
                            attendance_record = existing_record

                        # Captured before mutation so the audit entry records what this
                        # bulk edit replaced, not just what it produced.
                        previous_values = None if created else attendance_snapshot(existing_record)

                        # Savepoint per date: a leave validation failure is reported for
                        # this date only, without leaving a half-written leave request.
                        with transaction.atomic():
                            was_on_leave = existing_record is not None and existing_record.status == 'on_leave'

                            # Release the same-day approved leave request when the
                            # employee is moved off 'on_leave' status.
                            if was_on_leave and record_status != 'on_leave':
                                released_leave_request = LeaveRequest.objects.filter(
                                    employee=employee, leave_start_date=current_date, leave_end_date=current_date, status='Approved'
                                ).first()
                                if released_leave_request:
                                    released_balance, _created = EmployeeLeaveBalance.objects.get_or_create(
                                        employee=employee, leave_policy=released_leave_request.leave_policy, year=current_date.year
                                    )
                                    released_balance.total_used_days = max(0, released_balance.total_used_days - released_leave_request.leave_days)
                                    released_balance.save()
                                    released_leave_request.delete()

                            # Every manual 'on_leave' day is backed by an approved leave
                            # request and charged to the balance, as in single create.
                            if record_status == 'on_leave' and not was_on_leave:
                                employee_leave_balance = self._validate_manual_leave_balance(
                                    employee=employee,
                                    leave_policy=leave_policy,
                                    target_date=current_date,
                                    requested_days=1
                                )
                                leave_request = LeaveRequest(
                                    employee=employee,
                                    leave_policy=leave_policy,
                                    leave_start_date=current_date,
                                    leave_end_date=current_date,
                                    leave_days=1,
                                    status='Approved',
                                    balance_already_updated=True
                                )
                                leave_request.save(skip_custom_logic=True)
                                employee_leave_balance.total_used_days += 1
                                employee_leave_balance.save()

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
                            if attendance_record.created_by_id is None:
                                attendance_record.created_by = self.request.user
                            attendance_record.updated_by = self.request.user
                            attendance_record.is_regularized = True
                            attendance_record.save()
                            attendance_record.recompute_late_minutes()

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
                                'date': str(current_date),
                                'new_values': attendance_snapshot(attendance_record),
                                'original_values': previous_values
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
                    'errors_count': len(errors),
                    'holiday_overrides_count': len(holiday_overrides)
                },
                'created_records': created_records,
                'updated_records': updated_records,
                'holiday_overrides': holiday_overrides,
                'errors': errors
            }
        except Exception:
            raise
