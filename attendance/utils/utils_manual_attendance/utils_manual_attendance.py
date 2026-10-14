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
import io
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill, Protection
from django.utils.timezone import localtime, now as n
from openpyxl.worksheet.datavalidation import DataValidation
from service_leave_management.utils.utils_service_leavel_management import ServiceLeaveManagementUtils
from attendance.shift_resolver import (
    FALLBACK_BREAK_MINUTES,
    FALLBACK_STANDARD_HOURS,
    resolve_windows,
    shift_metrics,
    standard_hours_for,
)
from system_manager.utils.name_search import NameSearch

class ManualAttendanceUtils(AuditLogMixin):

    def __init__(self,request):
        self.request = request
        # Caches for the holiday lookups done per employee/date inside the bulk
        # flows, so a long date range doesn't re-query the same holidays.
        self._date_off_cache = {}
        self._employee_holiday_days_cache = {}
        self.companies,self.locations = PrivateUserData._get_user_company_and_location(self.request)

    def _validate_manual_leave_balance(self, employee, leave_policy, target_date, requested_days=1):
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
        cache_key = (employee.employee_company_id, employee.employee_working_location_id, target_date)
        if cache_key not in self._date_off_cache:
            self._date_off_cache[cache_key] = Holiday.is_date_off(
                employee.employee_company, target_date, employee.employee_working_location
            )
        if self._date_off_cache[cache_key]:
            return True

        if employee.pk not in self._employee_holiday_days_cache:
            holiday_days = set()
            for specific_holiday in EmployeeSpecificHoliday.objects.filter(employee=employee):
                holiday_days.update(str(day).strip().lower() for day in specific_holiday.holiday_days)
            self._employee_holiday_days_cache[employee.pk] = holiday_days

        return target_date.strftime('%A').lower() in self._employee_holiday_days_cache[employee.pk]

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

            attendance_status = self.request.data.get('status', 'present')
            if attendance_status not in AttendanceStatus.values:
                raise ValidationError(f"Invalid status. Must be one of: {', '.join(AttendanceStatus.values)}")
            if target_date > timezone.localdate():
                raise ValidationError("Attendance cannot be entered for a future date.")
            if attendance_status == 'on_leave':

                leave_type_id = self.request.data.get('leave_id')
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
                attendance_record.check_out_time = self._roll_night_checkout(
                    attendance_record.employee, attendance_record.date,
                    attendance_record.check_in_time, attendance_record.check_out_time,
                )
                if attendance_record.check_in_time >= attendance_record.check_out_time:
                    raise ValidationError("Check-out time must be after check-in time")
            
            # Update other fields
            if 'status' in self.request.data:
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

    def _row_error(self,row,message,employee_id=None):
        if employee_id:
            return f"Row {row} (Employee {employee_id}): {message}"
        return f"Row {row}: {message}"

    def _bulk_upload_status_choices(self):
        # 'holiday' removes the record rather than setting a status, so it is
        # excluded from the choices offered for the excel upload.
        return [choice for choice in AttendanceRecord.ATTENDANCE_STATUS if choice[0] != 'holiday']

    def _parse_excel_date(self,value):
        if value in (None,''):
            return None
        if isinstance(value,datetime):
            return value.date()
        if isinstance(value,date):
            return value
        text = str(value).strip()
        for fmt in ('%d/%m/%Y','%d-%m-%Y','%Y-%m-%d'):
            try:
                return datetime.strptime(text,fmt).date()
            except ValueError:
                continue
        raise ValueError(f"Invalid date '{value}'. Use DD/MM/YYYY")

    def _parse_excel_time(self,value):
        if value in (None,''):
            return None
        if isinstance(value,datetime):
            return value.time()
        if isinstance(value,dtime):
            return value
        text = str(value).strip()
        for fmt in ('%H:%M:%S','%H:%M'):
            try:
                return datetime.strptime(text,fmt).time()
            except ValueError:
                continue
        raise ValueError(f"Invalid time '{value}'. Use HH:MM:SS")

    def _calculate_work_hours(self,employee,target_date,check_in_time,check_out_time):
        work_hours = 0.0
        overtime_hours = 0.0

        if check_in_time and check_out_time:
            time_diff = check_out_time - check_in_time
            total_minutes = int(time_diff.total_seconds() / 60)

            standard_hours, break_minutes = shift_metrics(employee, target_date)

            net_working_minutes = max(0, total_minutes - break_minutes)
            work_hours = round(net_working_minutes / 60, 2)
            overtime_hours = max(0, work_hours - standard_hours)

        return work_hours, overtime_hours

    def generate_bulk_upload_template(self):
        try:
            company_id = self.request.query_params.get('company_id')
            if not company_id:
                raise ValidationError("Company ID is required")
            PrivateUserData.can_action(self.request,company_id)

            company = Company.objects.filter(pk=company_id).first()
            if not company:
                raise ValidationError("Company not found")

            status_choices = self._bulk_upload_status_choices()
            leave_policies = list(
                CompanyLeavePolicy.objects.filter(company_id=company_id,is_active=True).order_by('leave_type')
            )

            wb = Workbook()
            ws = wb.active
            ws.title = 'Bulk Attendance Upload'

            headers = [
                'S/N','Employee ID*','Date (DD/MM/YYYY)*',
                'Check In (HH:MM:SS)','Check Out (HH:MM:SS)',
                'Status*','Leave Type','Remarks'
            ]
            ws.append(headers)

            header_fill = PatternFill(start_color="00B050", end_color="00B050", fill_type="solid")
            header_font = Font(bold=True, color="FFFFFF")
            for col_idx in range(1, len(headers) + 1):
                cell = ws.cell(1, col_idx)
                cell.fill = header_fill
                cell.font = header_font

            ws.append([
                None,'TCL0001', timezone.localdate().strftime('%d/%m/%Y'),
                '09:00:00','18:00:00', status_choices[0][1] if status_choices else '', '',''
            ])

            total_rows = 500
            last_data_row = total_rows + 1

            # S/N is a formula (=ROW()-1) rather than a static number so that it
            # renumbers itself automatically when rows are inserted/deleted, and
            # the column is left locked (see sheet protection below) so users
            # can't overwrite it by hand.
            for row_idx in range(2, last_data_row + 1):
                ws.cell(row_idx, 1, "=ROW()-1")
                ws.cell(row_idx, 1).protection = Protection(locked=True)
                for col_idx in range(2, len(headers) + 1):
                    ws.cell(row_idx, col_idx).protection = Protection(locked=False)

            # Lock the sheet but explicitly allow the actions needed for the
            # S/N formula to keep working (inserting/deleting/sorting rows);
            # only the S/N column itself stays locked/uneditable.
            ws.protection.sheet = True
            ws.protection.formatCells = False
            ws.protection.formatRows = False
            ws.protection.formatColumns = False
            ws.protection.insertRows = False
            ws.protection.deleteRows = False
            ws.protection.sort = False
            ws.protection.autoFilter = False

            # Hidden reference sheet backing the dropdown lists so that the
            # cells show human readable labels while the code maps them back
            # to the underlying status/leave-policy values on upload.
            ws_lists = wb.create_sheet('Lists')
            ws_lists.sheet_state = 'hidden'
            ws_lists.cell(1, 1, 'Status')
            ws_lists.cell(1, 2, 'Leave Type')
            for i, (_, label) in enumerate(status_choices, start=2):
                ws_lists.cell(i, 1, label)
            for i, leave_policy in enumerate(leave_policies, start=2):
                ws_lists.cell(i, 2, leave_policy.leave_type)

            status_count = max(len(status_choices), 1)
            leave_count = max(len(leave_policies), 1)

            status_dv = DataValidation(
                type="list",
                formula1=f"=Lists!$A$2:$A${status_count + 1}",
                allow_blank=True,
                showErrorMessage=True,
                errorTitle="Invalid Status",
                error="Please select a status from the dropdown list."
            )
            ws.add_data_validation(status_dv)
            status_dv.add(f"F2:F{total_rows + 1}")

            leave_dv = DataValidation(
                type="list",
                formula1=f"=Lists!$B$2:$B${leave_count + 1}",
                allow_blank=True,
                showErrorMessage=True,
                errorTitle="Invalid Leave Type",
                error="Please select a leave type from the dropdown list."
            )
            ws.add_data_validation(leave_dv)
            leave_dv.add(f"G2:G{total_rows + 1}")

            ws_info = wb.create_sheet('Instructions')
            ws_info.append(['BULK ATTENDANCE UPLOAD - INSTRUCTIONS'])
            ws_info.append([])
            ws_info.append(['Date format: DD/MM/YYYY (e.g. 11/08/2026)'])
            ws_info.append(['Check In / Check Out format: HH:MM:SS (24-hour). Leave blank if not applicable'])
            ws_info.append(['Status: select from the dropdown. Choose "On Leave" to mark the employee on approved leave'])
            ws_info.append(['Leave Type: required only when Status is "On Leave". Select from the dropdown'])
            ws_info.append(['If a row date already has an attendance record, it will be updated. Locked records are skipped and reported as errors'])
            ws_info.append(['Uploaded records are marked as regularized, same as the manual bulk update'])
            ws_info.append(['Dates that are holidays for the employee (company/location holidays or the employee weekly off days) are always saved as "Holiday", whatever status the row carries'])
            ws_info.append(['Remarks: optional. If an attendance record already has remarks, the uploaded remark will be appended to the existing remarks.'])

            column_widths = {'A': 6, 'B': 16, 'C': 20, 'D': 20, 'E': 20, 'F': 16, 'G': 22,'H': 40,}
            for col, width in column_widths.items():
                ws.column_dimensions[col].width = width

            output = io.BytesIO()
            wb.save(output)
            output.seek(0)

            return output, company.name
        except Exception:
            raise

    @transaction.atomic
    def bulk_upload_attendance_record(self):
        try:
            company_id = self.request.data.get('company_id')
            file_obj = self.request.FILES.get('file')

            if not company_id:
                raise ValidationError("Company ID is required")
            if not file_obj:
                raise ValidationError("Excel file is required")

            PrivateUserData.can_action(self.request,company_id)

            attendance_settings = AttendanceSettings.objects.filter(company_id=company_id).first()
            if not attendance_settings:
                raise ValidationError("No Attendance Settings Configured")

            try:
                wb = load_workbook(filename=io.BytesIO(file_obj.read()), data_only=True)
            except Exception:
                raise ValidationError("Invalid Excel file")

            ws = wb['Bulk Attendance Upload'] if 'Bulk Attendance Upload' in wb.sheetnames else wb.active

            status_choices = self._bulk_upload_status_choices()
            status_label_to_code = {label.strip().lower(): code for code, label in status_choices}
            status_label_to_code.update({code.lower(): code for code, _ in status_choices})

            leave_policies = {
                leave_policy.leave_type.strip().lower(): leave_policy
                for leave_policy in CompanyLeavePolicy.objects.filter(company_id=company_id)
            }

            created_records = []
            updated_records = []
            errors = []
            pending_logs = []
            holiday_overrides = []

            # Locking is a per-row flag, so a closed day is recognised by the
            # company's other locked rows on that date. No new row may appear inside it.
            locked_dates = set(
                AttendanceRecord.objects.filter(
                    employee__employee_company_id=company_id, is_locked=True
                ).values_list('date', flat=True).distinct()
            )

            for index, row in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
                if not row or all(cell in (None, '') for cell in row[1:6]):
                    continue

                employee_id = None

                try:
                    employee_id = str(row[1]).strip() if len(row) > 1 and row[1] not in (None, '') else None
                    date_value = row[2] if len(row) > 2 else None
                    check_in_value = row[3] if len(row) > 3 else None
                    check_out_value = row[4] if len(row) > 4 else None
                    status_value = str(row[5]).strip() if len(row) > 5 and row[5] not in (None, '') else None
                    leave_value = str(row[6]).strip() if len(row) > 6 and row[6] not in (None, '') else None
                    remarks_value = str(row[7]).strip() if len(row) > 7 and row[7] not in (None, '') else ''

                    if not employee_id:
                        errors.append(self._row_error(index, "Employee ID is required"))
                        continue
                    if not date_value:
                        errors.append(self._row_error(index, "Date is required"))
                        continue
                    if not status_value:
                        errors.append(self._row_error(index, "Status is required", employee_id))
                        continue

                    try:
                        employee = EmployeeBasicInformation.objects.select_related('employee_company').get(
                            employee_id=employee_id, employee_company_id=company_id
                        )
                    except EmployeeBasicInformation.DoesNotExist:
                        errors.append(self._row_error(index, "Employee not found in this company", employee_id))
                        continue

                    try:
                        target_date = self._parse_excel_date(date_value)
                    except ValueError as e:
                        errors.append(self._row_error(index, str(e), employee_id))
                        continue

                    if target_date > timezone.localdate():
                        errors.append(self._row_error(index, "Date cannot be in the future", employee_id))
                        continue

                    try:
                        check_in_time_only = self._parse_excel_time(check_in_value)
                        check_out_time_only = self._parse_excel_time(check_out_value)
                    except ValueError as e:
                        errors.append(self._row_error(index, str(e), employee_id))
                        continue

                    status_code = status_label_to_code.get(status_value.lower())
                    if not status_code:
                        errors.append(self._row_error(
                            index,
                            f"Invalid status '{status_value}'. Choose from: {[label for _, label in status_choices]}",
                            employee_id
                        ))
                        continue

                    # A holiday for this employee always wins over the status in
                    # the sheet, so no leave is consumed and no working status is
                    # written on an off day.
                    if self._is_holiday_for_employee(employee, target_date):
                        if status_code != 'holiday':
                            holiday_overrides.append({
                                "employee_id": employee_id,
                                "date": str(target_date),
                                "requested_status": status_value,
                                "applied_status": 'holiday'
                            })
                        status_code = 'holiday'

                    leave_policy = None
                    if status_code == 'on_leave':
                        if not leave_value:
                            errors.append(self._row_error(index, "Leave Type is required when Status is On Leave", employee_id))
                            continue
                        leave_policy = leave_policies.get(leave_value.lower())
                        if not leave_policy:
                            errors.append(self._row_error(index, f"Invalid leave type '{leave_value}'", employee_id))
                            continue

                    check_in_time = None
                    check_out_time = None
                    if check_in_time_only:
                        check_in_time = timezone.make_aware(
                            datetime.combine(target_date, check_in_time_only),
                            pytz.timezone(attendance_settings.time_zone)
                        )
                    if check_out_time_only:
                        check_out_time = timezone.make_aware(
                            datetime.combine(target_date, check_out_time_only),
                            pytz.timezone(attendance_settings.time_zone)
                        )

                    check_out_time = self._roll_night_checkout(employee, target_date, check_in_time, check_out_time)
                    if check_in_time and check_out_time and check_in_time >= check_out_time:
                        errors.append(self._row_error(index, "Check-out time must be after check-in time", employee_id))
                        continue

                    existing_record = AttendanceRecord.objects.filter(employee=employee, date=target_date).first()
                    if (existing_record and existing_record.is_locked) or (
                        existing_record is None and target_date in locked_dates
                    ):
                        errors.append(self._row_error(index, "Attendance is Locked.", employee_id))
                        continue

                    # Release a same-day approved leave request when the row moves the
                    # employee off 'on_leave' status.
                    if existing_record and existing_record.status == 'on_leave' and status_code != 'on_leave':
                        released_leave_request = LeaveRequest.objects.filter(
                            employee=employee, leave_start_date=target_date, leave_end_date=target_date, status='Approved'
                        ).first()
                        if released_leave_request:
                            released_balance, _created = EmployeeLeaveBalance.objects.get_or_create(
                                employee=employee, leave_policy=released_leave_request.leave_policy, year=target_date.year
                            )
                            released_balance.total_used_days = max(0, released_balance.total_used_days - released_leave_request.leave_days)
                            released_balance.save()
                            released_leave_request.delete()

                    if status_code == 'on_leave' and not (existing_record and existing_record.status == 'on_leave'):
                        employee_leave_balance = self._validate_manual_leave_balance(
                            employee=employee,
                            leave_policy=leave_policy,
                            target_date=target_date,
                            requested_days=1
                        )

                        leave_request = LeaveRequest(
                            employee=employee,
                            leave_policy=leave_policy,
                            leave_start_date=target_date,
                            leave_end_date=target_date,
                            leave_days=1,
                            status='Approved',
                            balance_already_updated=True
                        )
                        leave_request.save(skip_custom_logic=True)
                        employee_leave_balance.total_used_days += 1
                        employee_leave_balance.save()

                    work_hours, overtime_hours = self._calculate_work_hours(
                        employee, target_date, check_in_time, check_out_time
                    )

                    created = existing_record is None
                    attendance_record = existing_record or AttendanceRecord(employee=employee, date=target_date)
                    # Captured before mutation, so the audit entry records what this
                    # upload replaced as well as what it wrote.
                    previous_values = None if created else attendance_snapshot(existing_record)
                    attendance_record.check_in_time = check_in_time
                    attendance_record.check_out_time = check_out_time
                    attendance_record.status = status_code
                    attendance_record.check_in_method = 'manual'
                    attendance_record.check_out_method = 'manual'
                    attendance_record.check_in_location = 'Manual Entry'
                    attendance_record.check_out_location = 'Manual Entry'
                    attendance_record.workhours = work_hours
                    attendance_record.overtime_hours = overtime_hours

                    if created:
                        attendance_record.manually_attendance_notes = remarks_value or 'Bulk Excel Upload'
                        attendance_record.created_by = self.request.user
                    else:
                        existing_remarks = attendance_record.manually_attendance_notes or ''
                        if remarks_value:
                            timestamp = localtime(n()).strftime('%Y-%m-%d %H:%M:%S')
                            if existing_remarks:
                                attendance_record.manually_attendance_notes = (
                                    f"{existing_remarks}\n"
                                    f"[{timestamp}] Bulk Excel Upload: {remarks_value}"
                                )
                            else:
                                attendance_record.manually_attendance_notes = (
                                    f"[{timestamp}] Bulk Excel Upload: {remarks_value}"
                                )
                        attendance_record.updated_by = self.request.user
                    attendance_record.is_regularized = True
                    attendance_record.save()
                    attendance_record.recompute_late_minutes()

                    serializer = AttendanceRecordSerializer(attendance_record)
                    if created:
                        created_records.append(serializer.data)
                    else:
                        updated_records.append(serializer.data)

                    pending_logs.append((
                        'CREATE' if created else 'UPDATE',
                        attendance_record.id,
                        {
                            'action': 'BULK_EXCEL_UPLOAD',
                            'employee_id': employee_id,
                            'date': str(target_date),
                            'new_values': attendance_snapshot(attendance_record),
                            'original_values': previous_values
                        }
                    ))

                except Exception as e:
                    errors.append(self._row_error(index, str(e), employee_id))

            if errors:
                # Fail the whole upload atomically: nothing gets persisted if
                # even one row is invalid, and the caller gets back exactly
                # which rows failed and why.
                raise ValidationError(errors)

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
                'summary': {
                    'total_created': len(created_records),
                    'total_updated': len(updated_records),
                    'holiday_overrides_count': len(holiday_overrides)
                },
                'created_records': created_records,
                'updated_records': updated_records,
                'holiday_overrides': holiday_overrides
            }
        except Exception:
            raise

