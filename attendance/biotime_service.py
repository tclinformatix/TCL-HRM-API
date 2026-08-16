# attendance/biotime_service.py
import requests
import datetime
import logging
from typing import List, Dict, Tuple, Optional
from django.conf import settings
from django.db import transaction, IntegrityError
from django.utils import timezone
import time
from .models import AttendanceRecord, AttendanceSettings, WorkShift,BioTime,AttendanceStatus
from employee.models import EmployeeBasicInformation, EmployeeWorkSchedule
from business_company.models import Company,Holiday
import os,pytz
from .serializers.attendance_record_serializer import AttendanceRecordSerializer
from service_leave_management.models import LeaveRequest
from service_payroll.models import OvertimeRecord,OvertimeType,PayPeriod
from django.core.cache import cache
import warnings
warnings.filterwarnings('ignore', message='.*naive datetime.*')
from collections import defaultdict
from django.db.models import F,Q
from django.db.models.functions import Least
from manage_permissions.models import Permission
from manage_permissions.utils.util_manage_permission import ManagePermission
from attendance.utils.utils_holiday.utils_employee_specific_holiday import EmployeeSpecificHolidayUtil
from audit.utils import log_system_action

class BiotimeService:
    """Service class to integrate with BioTime API and process attendance data."""
    
    def __init__(self,company_id):
        # Get configuration from Django settings
        self.company = Company.objects.get(id=company_id)
        self.bio_time = BioTime.objects.get(company=self.company)
        self.attendance_settings = AttendanceSettings.objects.filter(company=self.company).first()
        self.base_url = self.bio_time.bio_time_base_url
        self.username = self.bio_time.bio_time_username
        self.password = self.bio_time.bio_time_password
        self.token = None
        self.headers = {"Content-Type": "application/json"}
        
        # Set up logging
        self.logger = logging.getLogger("BiotimeService")
    
    def authenticate(self) -> bool:
        """Authenticate with BioTime API."""
        auth_url = f"{self.base_url}{self.bio_time.bio_time_auth_url}"
        payload = {
            "username": self.username,
            "password": self.password
        }
        
        try:
            self.logger.info(f"Authenticating to BioTime API")
            response = requests.post(auth_url, json=payload, headers=self.headers, timeout=30)
            response.raise_for_status()
            data = response.json()
            self.token = data.get("token")
            if self.token:
                self.headers["Authorization"] = f"Token {self.token}"
                self.logger.info("Authentication successful")
                return True
            self.logger.error("Authentication failed: No token received")
            return False
        except requests.exceptions.RequestException as e:
            self.logger.error(f"Authentication error: {e}")
            return False
    
    def get_attendance_records(self, start_time: str, end_time: str, page_size=100, page=1, terminal_alias=None):
        """Get attendance records from BioTime API."""
        if not self.token:
            self.logger.info("No token found, attempting to authenticate")
            if not self.authenticate():
                return [], False
        
        url = f"{self.base_url}{self.bio_time.bio_time_transaction_url}"
        
        params = {
            "start_time": start_time,
            "end_time": end_time,
            "page": page,
            "page_size": page_size
        }
        
        if terminal_alias:
            params["terminal_alias"] = terminal_alias

        retry_count = 0
        max_retries = 3
        
        while retry_count < max_retries:
            try:
                self.logger.info(f"Fetching records from {start_time} to {end_time}, page: {page}, page_size: {page_size}")
                response = requests.get(url, headers=self.headers, params=params, timeout=60)
                
                # Handle response
                if response.status_code == 204:  # No content
                    self.logger.info("No content returned (204)")
                    return []
                
                response.raise_for_status()
                data = response.json()
                
                # Check response structure
                records = []
                has_next_page = False
                
                if "data" in data:
                    records = data.get("data", [])
                    has_next_page = data.get("next") is not None
                    
                    # Log additional info if available
                    if "count" in data:
                        self.logger.info(f"Total records in API: {data.get('count', 0)}")
                
                self.logger.info(f"Fetched {len(records)} records from page {page}")
                return records, has_next_page
            
            except requests.exceptions.RequestException as e:
                retry_count += 1
                self.logger.error(f"Error fetching attendance records (try {retry_count}/{max_retries}): {e}")
                
                if retry_count >= max_retries:
                    return [], False
                
                # Add exponential backoff
                wait_time = 2 ** retry_count
                self.logger.info(f"Retrying in {wait_time} seconds...")
                time.sleep(wait_time)
        
        return [], False
       
    def calculate_late_minutes(self, employee, check_in_time, attendance_date):
        """Calculate how many minutes late an employee is beyond workshift grace period."""
        if not check_in_time:
            return 0
        
        try:
            # Get employee's work schedule for this date
            work_schedule = EmployeeWorkSchedule.objects.filter(
                employee=employee,
                is_current=True,
                effective_from__lte=attendance_date,
                effective_to__gte=attendance_date
            ).first()
            
            if not work_schedule or not work_schedule.workshift:
                return 0
            
            workshift = work_schedule.workshift
            
            # Get expected start time
            expected_start_time = datetime.datetime.combine(attendance_date, workshift.start_time)
            expected_start_time = timezone.make_aware(
                expected_start_time, 
                pytz.timezone(self.attendance_settings.time_zone)
            )
            
            # Add grace period from workshift
            grace_end_time = expected_start_time + datetime.timedelta(minutes=workshift.grace_period_minutes)
            
            if workshift.start_time == workshift.end_time:
                # For 24-hour shifts, check if within grace period or within 24-hour window
                hours_diff = (check_in_time - expected_start_time).total_seconds() / 3600
                
                if check_in_time > grace_end_time:
                    # Check if it's within 24 hours
                    if 0 <= hours_diff <= 24:
                        late_duration = check_in_time - grace_end_time
                        return max(0, int(late_duration.total_seconds() / 60))
                return 0
            
            
            # If check-in is after grace period, calculate late minutes
            if check_in_time > grace_end_time:
                late_duration = check_in_time - grace_end_time
                late_minutes = int(late_duration.total_seconds() / 60)
                return max(0, late_minutes)  # Ensure non-negative
            
            return 0
            
        except Exception as e:
            self.logger.error(f"Error calculating late minutes: {str(e)}")
            return 0
    
    def fetch_all_records(self, date: str,page_size=100) -> List[Dict]:
        """Fetch all attendance records for a specific date."""
        try:
            if " " in date:
                date_part = date.split(" ")[0]
            else:
                date_part = date
        except:
            date_part = date

        has_night_shifts = WorkShift.objects.filter(
            company=self.company,
            is_night_shift=True
        ).exists()
        
        has_24_hour_shifts = WorkShift.objects.filter(
            company=self.company,
            start_time=F('end_time')
        ).exists()
        
        start_time = f"{date_part} 00:00:00"
    
        if has_24_hour_shifts or has_night_shifts:
            # For 24-hour or night shifts, extend to next day to capture complete shift data
            next_date = (datetime.datetime.strptime(date_part, '%Y-%m-%d') + datetime.timedelta(days=1)).strftime('%Y-%m-%d')
            if has_24_hour_shifts:
                end_time = f"{next_date} 23:59:59"
                self.logger.info(f"24-hour shift detected - extending fetch range to {end_time}")
            else:
                end_time = f"{next_date} 12:00:00"
                self.logger.info(f"Night shift detected - extending fetch range to {end_time}")
        else:
            end_time = f"{date_part} 23:59:59"
        
        self.logger.info(f"Fetching all records for date: {date_part}")
        
        all_records = []
        page = 1
        has_more_pages = True
        
        while has_more_pages:
            records, has_next = self.get_attendance_records(start_time, end_time, page_size, page)
            
            if not records:
                self.logger.info(f"No records found for page {page}")
                if page > 3:  # If we've already fetched several pages and suddenly get no records
                    break
            else:
                all_records.extend(records)
                self.logger.info(f"Total records fetched so far: {len(all_records)}")
            
            if not has_next:
                has_more_pages = False
                self.logger.info("No more pages available")
            else:
                page += 1
                # Small delay to avoid overwhelming the server
                time.sleep(0.5)

        # Try using different terminal aliases if we didn't get many records
        if len(all_records) < 50:
            self.logger.info("Few records found, trying with HO terminal aliases...")
            
            # Try fetching from known HO terminals
            ho_terminals = self.bio_time.terminals
            
            for terminal in ho_terminals:
                self.logger.info(f"Fetching records for terminal: {terminal}")
                
                page = 1
                has_more_pages = True
                
                while has_more_pages:
                    records, has_next = self.get_attendance_records(start_time, end_time, page_size, page, terminal)
                    
                    if not records:
                        self.logger.info(f"No records found for terminal {terminal}, page {page}")
                        break
                    else:
                        all_records.extend(records)
                        self.logger.info(f"Total records fetched so far: {len(all_records)}")
                    
                    if not has_next:
                        has_more_pages = False
                    else:
                        page += 1
                        time.sleep(0.5)
        
        # Remove duplicates
        self.logger.info(f"Deduplicating {len(all_records)} total records...")
        unique_records = {}
        for record in all_records:
            key = f"{record.get('emp_code')}_{record.get('punch_time')}"
            unique_records[key] = record
        
        deduped_records = list(unique_records.values())
        self.logger.info(f"Total records after deduplication: {len(deduped_records)}")
        
        return deduped_records
    
    def process_employee_attendance(self, biotime_records: List[Dict], date: str, company_id: Optional[str] = None, strict_attendance=False,location=None):
        """Process BioTime records and create/update AttendanceRecord entries with work shift logic."""
        processed_count = 0
        error_count = 0
        attendance_record_serilizer = None
        errors = []
        
        # Parse attendance date
        attendance_date = datetime.datetime.strptime(date, '%Y-%m-%d').date()
        current_date = datetime.datetime.now().date()
        current_time = timezone.now()
        # Check if the date is a holiday
        is_holiday = Holiday.is_date_off(self.company,attendance_date,location)
        
        # Group records by employee
        employee_punches = defaultdict(list)
        seen_punches = set()
        for record in biotime_records:
            emp_code = record.get('emp_code')
            if emp_code:
                # Create a unique identifier for this punch record
                punch_identifier = (
                    emp_code,
                    record.get('punch_time'),
                    record.get('punch_state'),
                    record.get('area_alias', '')
                )
                
                # Skip if we've already seen this exact punch
                if punch_identifier not in seen_punches:
                    seen_punches.add(punch_identifier)
                    employee_punches[emp_code].append(record)

        queryset = EmployeeBasicInformation.objects.filter(
            employee_company_id=company_id,
            employee_joining_date__isnull=False,
            employee_joining_date__lte=attendance_date,
        )

        if location:
            queryset = queryset.filter(employee_working_location=location)
            
        queryset = queryset.annotate(
            employment_end_date=Least(
                "employee_termination_date",
                "employee_resigned_date",
                "employee_retired_date",
            )
        ).filter(
            Q(employment_end_date__isnull=True) |
            Q(employment_end_date__gte=attendance_date)
        )

        all_company_employees = queryset
        all_company_employees_list = list(all_company_employees)

        # Seed every company employee with a bare "Absent" record upfront (regardless of
        # whether they punched in BioTime), so every later step only ever UPDATEs an
        # existing row instead of branching on create-vs-update.
        existing_employee_ids = set(AttendanceRecord.objects.filter(
            employee__in=all_company_employees_list,
            date=attendance_date
        ).values_list('employee_id', flat=True))

        seed_records = [
            AttendanceRecord(
                employee=employee,
                date=attendance_date,
                check_in_time=None,
                check_out_time=None,
                status=AttendanceStatus.ABSENT,
                check_in_method='',
                check_out_method='',
                check_in_location='N/A',
                check_out_location='N/A',
                workhours=0,
                overtime_hours=0,
                late_minutes=0,
                is_regularized=False,
                notes='Auto-marked absent - No punch records found'
            )
            for employee in all_company_employees_list if employee.pk not in existing_employee_ids
        ]

        if seed_records:
            AttendanceRecord.objects.bulk_create(seed_records)

        # Resolve employees for all punched emp_codes upfront so we know which company
        # employees will be updated from BioTime data and which ones need their seeded
        # absent record refined into on-leave/holiday.
        employee_lookup = {emp_code: self._find_employee_by_numeric_id(emp_code) for emp_code in employee_punches.keys()}

        processed_employee_ids = set()
        for emp_code, employee in employee_lookup.items():
            if not employee:
                continue
            if company_id and str(employee.employee_company.pk) != str(company_id):
                continue
            processed_employee_ids.add(employee.employee_id)

        # Refine the seeded absent record into on-leave/holiday (where applicable) for the
        # remaining (non-punched) company employees, BEFORE processing individual punches.
        remaining_employees = list(all_company_employees.exclude(employee_id__in=processed_employee_ids))

        existing_map = {
            record.employee_id: record
            for record in AttendanceRecord.objects.filter(
                employee__in=remaining_employees,
                date=attendance_date
            )
        }

        with transaction.atomic():
            if not is_holiday:
                on_leave_ids = set(LeaveRequest.objects.filter(
                    employee__in=remaining_employees,
                    leave_start_date__lte=attendance_date,
                    leave_end_date__gte=attendance_date,
                    status='Approved'
                ).values_list('employee_id', flat=True))

                to_create = []
                update_ids_by_status = {
                    AttendanceStatus.ON_LEAVE: [],
                    AttendanceStatus.ABSENT: [],
                    AttendanceStatus.HOLIDAY: [],
                }
                notes_by_status = {
                    AttendanceStatus.ON_LEAVE: 'Employee on approved leave',
                    AttendanceStatus.ABSENT: 'Auto-marked absent - No punch records found',
                    AttendanceStatus.HOLIDAY: ''
                }

                for employee in remaining_employees:
                    existing = existing_map.get(employee.pk)

                    if existing and existing.status == AttendanceStatus.ON_LEAVE:
                        continue

                    if employee.pk in on_leave_ids:
                        status = AttendanceStatus.ON_LEAVE
                    else:
                        status = AttendanceStatus.ABSENT
                        if EmployeeSpecificHolidayUtil.employee_has_specific_holiday(employee, attendance_date):
                            status = AttendanceStatus.HOLIDAY

                    if not existing:
                        to_create.append(AttendanceRecord(
                            employee=employee,
                            date=attendance_date,
                            check_in_time=None,
                            check_out_time=None,
                            status=status,
                            check_in_method='',
                            check_out_method='',
                            check_in_location='N/A',
                            check_out_location='N/A',
                            workhours=0,
                            overtime_hours=0,
                            late_minutes=0,
                            is_regularized=False,
                            notes=notes_by_status[status]
                        ))
                    elif existing.is_protected:
                        errors.append({
                            'employee_id': employee.employee_id,
                            'error': f'Cannot mark absent/on leave as Attendance Date: {attendance_date} is locked/regularized. Cannot change now'
                        })
                        error_count += 1
                    else:
                        update_ids_by_status[status].append(employee.pk)

                if to_create:
                    AttendanceRecord.objects.bulk_create(to_create)

                for status, ids in update_ids_by_status.items():
                    if not ids:
                        continue
                    # .mutable() is the last line of defence: even if the branch above
                    # regresses, the SQL itself cannot touch a locked/regularized row.
                    # Note this deliberately does NOT write is_regularized - an
                    # automated sync must never clear a human's regularization.
                    AttendanceRecord.objects.mutable().filter(
                        employee_id__in=ids,
                        date=attendance_date
                    ).update(
                        status=status,
                        check_in_method='',
                        check_out_method='',
                        check_in_location='N/A',
                        check_out_location='N/A',
                        workhours=0,
                        overtime_hours=0,
                        late_minutes=0,
                        notes=notes_by_status[status]
                    )
            else:
                to_create = []
                update_ids = []

                for employee in remaining_employees:
                    existing = existing_map.get(employee.pk)

                    if not existing:
                        to_create.append(AttendanceRecord(
                            employee=employee,
                            date=attendance_date,
                            check_in_method='',
                            check_out_method='',
                            check_in_location='N/A',
                            check_out_location='N/A',
                            workhours=0,
                            overtime_hours=0,
                            late_minutes=0,
                            is_locked=False,
                            notes='',
                            status=AttendanceStatus.HOLIDAY
                        ))
                    elif existing.is_protected:
                        errors.append({
                            'employee_id': employee.employee_id,
                            'error': f'Cannot mark Attendance Date as holiday: {attendance_date} is locked/regularized. Cannot change now'
                        })
                        error_count += 1
                    else:
                        update_ids.append(employee.pk)

                if to_create:
                    AttendanceRecord.objects.bulk_create(to_create)

                if update_ids:
                    # Same guard as the non-holiday branch. Previously this filtered on
                    # nothing at all and wrote is_locked=False, so a holiday sync could
                    # silently unlock a closed payroll period.
                    AttendanceRecord.objects.mutable().filter(
                        employee_id__in=update_ids,
                        date=attendance_date
                    ).update(
                        check_in_method='',
                        check_out_method='',
                        check_in_location='N/A',
                        check_out_location='N/A',
                        workhours=0,
                        overtime_hours=0,
                        late_minutes=0,
                        notes='',
                        status=AttendanceStatus.HOLIDAY
                    )

        # Process each employee's punches - records already exist (bulk-created above as
        # absent/on leave/holiday) so this loop updates them with actual BioTime data.
        for emp_code, punches in employee_punches.items():
            with transaction.atomic():
                employee = None
                lock_acquired = False
                try:
                    try:
                        employee = employee_lookup.get(emp_code)
                        if not employee:
                            raise EmployeeBasicInformation.DoesNotExist()
                    except EmployeeBasicInformation.DoesNotExist:
                        self.logger.warning(f"Employee {emp_code} not found in database")
                        errors.append({
                            'employee_id': emp_code,
                            'error': 'Employee not found in database'
                        })
                        error_count += 1
                        continue

                    if not all_company_employees.filter(pk=employee.pk).exists():
                        continue

                    existing_record = AttendanceRecord.objects.filter(
                        employee=employee,
                        date=attendance_date,
                        is_locked=True
                    ).first()

                    if existing_record:
                        self.logger.warning(f"Attendance Date: {attendance_date} is locked. Cannot change now")
                        errors.append({
                            'employee_id': emp_code,
                            'error': f'Attendance Date: {attendance_date} is locked. Cannot change now'
                        })
                        error_count += 1
                        continue

                    regularized_record = AttendanceRecord.objects.filter(
                        employee=employee,
                        date=attendance_date,
                        is_regularized = True
                    ).first()

                    if regularized_record:
                        self.logger.warning(f"Attendance Date: {attendance_date} is regularized. Cannot change now")
                        errors.append({
                            'employee_id': emp_code,
                            'error': f'Attendance Date: {attendance_date} is regularized. Cannot change now'
                        })
                        error_count += 1
                        continue
                    
                    # Filter by company if specified
                    if company_id and str(employee.employee_company.pk) != str(company_id):
                        continue

                    lock_key = f"att-processing-{employee.employee_id}-{attendance_date}"
                    if not cache.add(lock_key, True, timeout=300):  # 5-minute lock
                        self.logger.warning(f"Skipping {emp_code} on {attendance_date} - already being processed")
                        continue
                    
                    lock_acquired = True
                    sorted_punches = sorted(punches, key=lambda x: x['punch_time'])
                    
                    # Get work schedule and shift information
                    work_schedule = EmployeeWorkSchedule.objects.filter(
                        employee=employee,
                        is_current=True,
                        effective_from__lte=attendance_date,
                        effective_to__gte=attendance_date
                    ).first()

                    # Determine work shift times
                    if work_schedule and work_schedule.workshift:
                        work_shift = work_schedule.workshift
                        shift_start_time = work_shift.start_time
                        shift_end_time = work_shift.end_time
                        is_night_shift = work_shift.is_night_shift
                        is_24_hour_shift = (shift_start_time == shift_end_time)
                        grace_period_minutes = work_shift.grace_period_minutes
                        break_duration_minutes = work_shift.break_duration_minutes
                    else:
                        # Default work shift (10AM - 6PM)
                        shift_start_time = datetime.time(10, 0)
                        shift_end_time = datetime.time(18, 0)
                        is_night_shift = False
                        is_24_hour_shift = False
                        grace_period_minutes = 15  # Default grace period
                        break_duration_minutes = 60  # Default break duration

                    # Create shift datetime objects for the attendance date
                    shift_start_datetime = timezone.make_aware(datetime.datetime.combine(attendance_date, shift_start_time))
                    shift_end_datetime = timezone.make_aware(datetime.datetime.combine(attendance_date, shift_end_time))
                    
                    
                    if is_24_hour_shift:
                        shift_end_datetime = shift_start_datetime + datetime.timedelta(hours=24)
                        self.logger.info(f"24-hour shift detected: {shift_start_datetime} to {shift_end_datetime}")
                    elif is_night_shift and shift_end_time <= shift_start_time:
                        shift_end_datetime = shift_end_datetime + datetime.timedelta(days=1)
                    
                    # Calculate grace time
                    grace_time = shift_start_datetime + datetime.timedelta(minutes=grace_period_minutes)

                    filtered_punches = []
                    
                    if is_24_hour_shift:
                        flexible_start = shift_start_datetime  # Oct 8, 9:00 AM
                        flexible_end = shift_end_datetime      # Oct 9, 9:00 AM
                        
                        for punch in sorted_punches:
                            punch_time = datetime.datetime.strptime(punch['punch_time'], '%Y-%m-%d %H:%M:%S')
                            if timezone.is_naive(punch_time):
                                punch_time = timezone.make_aware(punch_time)
                            
                            # Accept punches from shift start to just before next shift start
                            if flexible_start <= punch_time < flexible_end:
                                filtered_punches.append(punch)
                        
                        nightshift_punches = filtered_punches
                        self.logger.info(f"24-hour shift: Window {flexible_start} to {flexible_end}, captured {len(filtered_punches)} punches")

                    elif is_night_shift:
                        nightshift_punches = []
                        for punch in sorted_punches:
                            punch_time = datetime.datetime.strptime(punch['punch_time'], '%Y-%m-%d %H:%M:%S')
                            if timezone.is_naive(punch_time):
                                punch_time = timezone.make_aware(punch_time)
                            
                            if shift_start_datetime <= punch_time <= shift_end_datetime:
                                nightshift_punches.append(punch)
                            elif punch_time >= shift_start_datetime - datetime.timedelta(hours=2) and punch_time <= shift_end_datetime:
                                nightshift_punches.append(punch)   
                    else:
                        nightshift_punches = []
                    
                    if strict_attendance:
                        # STRICT ATTENDANCE MODE - Handle multiple check-ins/outs with sessions
                        check_ins = []
                        check_outs = []

                        # Assume odd punches are IN, even punches are OUT
                        for i, punch in enumerate(sorted_punches):
                            punch_time = datetime.datetime.strptime(punch['punch_time'], '%Y-%m-%d %H:%M:%S')
                            if timezone.is_naive(punch_time):
                                punch_time = timezone.make_aware(punch_time)

                            punch_state = int(punch.get('punch_state', None))
    
                            if punch_state == 0:  #CHECK IN
                                if not check_ins or (punch_time - check_ins[-1]).total_seconds() >= 60:
                                    check_ins.append(punch_time)
                                else:
                                    print(f"Skipping duplicate check-in at {punch_time.strftime('%H:%M:%S')} - too close to previous check-in")
                                    
                            elif punch_state == 1:  # Check OUT
                                if not check_outs or (punch_time - check_outs[-1]).total_seconds() >= 60:
                                    check_outs.append(punch_time)
                                else:
                                    print(f"Skipping duplicate check-out at {punch_time.strftime('%H:%M:%S')} - too close to previous check-out")
                        
                        check_in_time = check_ins[0] if check_ins else None
                        if check_in_time:
                            late_minutes = self.calculate_late_minutes(employee, check_in_time, attendance_date)
                        else:
                            late_minutes = 0
                                                
                        # Determine attendance status based on work shift
                        status = self.determine_attendance_status_with_shift(
                            employee, attendance_date, check_in_time, shift_start_datetime, 
                            grace_time, is_holiday, work_schedule.workshift if work_schedule else None
                        )

                        on_leave = LeaveRequest.objects.filter(employee=employee,leave_start_date__lte=attendance_date, leave_end_date__gte=attendance_date, status='Approved').exists()
                        if on_leave:
                            status = AttendanceStatus.ON_LEAVE

                        check_out_time = None
                        make_workhour_zero = False
                        if check_in_time:
                            # Determine the final checkout time
                            if len(check_outs) > 0:
                                check_out_time = check_outs[-1]  # Use the last checkout
                            else:
                                # No checkout punches found - handle missing checkout
                                check_out_time,make_workhour_zero = self.determine_missing_checkout_time(
                                    attendance_date, current_date, current_time, 
                                    shift_end_datetime, check_in_time
                                )

                        total_working_minutes = 0
                        work_sessions = []

                        # Calculate work sessions with new pairing logic
                        if check_out_time is not None or (attendance_date == current_date and check_in_time):
                            for i in range(len(check_ins)):
                                session_in = check_ins[i]
                                session_out = None
                                
                                if i < len(check_ins) - 1:  # Not the last check-in
                                    # Find checkout times between this check-in and the next check-in
                                    next_checkin = check_ins[i + 1]
                                    valid_checkouts = [co for co in check_outs if session_in < co < next_checkin]
                                    
                                    if valid_checkouts:
                                        # Use the latest checkout between the two check-ins
                                        session_out = min(valid_checkouts)
                                        print(f"Session {i+1}: CheckIn {session_in.strftime('%H:%M:%S')} -> CheckOut {session_out.strftime('%H:%M:%S')} (latest among {len(valid_checkouts)} checkouts)")
                                    else:
                                        # No checkout found between check-ins, skip this session
                                        print(f"Session {i+1}: CheckIn {session_in.strftime('%H:%M:%S')} -> No valid checkout found between check-ins, skipping session")
                                        continue
                                        
                                else:
                                    # This is the last check-in
                                    # Find checkouts after this check-in
                                    valid_checkouts = [co for co in check_outs if co > session_in]
                                    
                                    if valid_checkouts:
                                        # Use the last checkout available
                                        session_out = max(valid_checkouts)
                                        print(f"Last Session: CheckIn {session_in.strftime('%H:%M:%S')} -> CheckOut {session_out.strftime('%H:%M:%S')} (last available checkout)")
                                    else:
                                        # No checkout found, handle based on attendance date
                                        if attendance_date == current_date:
                                            # Still working today - use current time
                                            session_out = current_time
                                            print(f"Last Session: CheckIn {session_in.strftime('%H:%M:%S')} -> Still working (using current time {session_out.strftime('%H:%M:%S')})")
                                        else:
                                            # Past date with no checkout - use the determined checkout time or skip
                                            if check_out_time:
                                                session_out = check_out_time
                                                print(f"Last Session: CheckIn {session_in.strftime('%H:%M:%S')} -> Using determined checkout {session_out.strftime('%H:%M:%S')}")
                                            else:
                                                print(f"Last Session: CheckIn {session_in.strftime('%H:%M:%S')} -> No checkout available, skipping session")
                                                continue
                                
                                if session_out and session_out > session_in:
                                    session_minutes = ((session_out - session_in).total_seconds() / 60)
                                    total_working_minutes += session_minutes
                                    work_sessions.append({
                                        'in': session_in,
                                        'out': session_out,
                                        'minutes': session_minutes
                                    })
                                    print(f"Session working minutes: {session_minutes:.2f}, Total so far: {total_working_minutes:.2f}")
                                else:
                                    print(f"Invalid session: checkout time not greater than check-in time")


                        # Calculate working hours and overtime
                        working_hours, overtime_hours, break_minutes = self.calculate_work_hours_with_shift(
                            employee,check_out_time,total_working_minutes, work_sessions, shift_start_datetime, 
                            shift_end_datetime, break_duration_minutes, attendance_date, current_date,
                            is_holiday
                        )

                        if make_workhour_zero:
                            working_hours = 0
                            overtime_hours = 0
                        # Build session details for notes
                        session_details = []
                        for session in work_sessions:
                            if (attendance_date == current_date and 
                                session == work_sessions[-1] and 
                                check_out_time is None):
                                # Live session - show as ongoing
                                session_details.append(f"{session['in'].strftime('%H:%M')}-ongoing")
                            else:
                                session_details.append(f"{session['in'].strftime('%H:%M')}-{session['out'].strftime('%H:%M')}")

                        notes = f"Auto-imported from BioTime. Sessions: {', '.join(session_details) if session_details else 'None'}. "
                        notes += f"Total punches: {len(sorted_punches)} (IN: {len(check_ins)}, OUT: {len(check_outs)}). "

                        if attendance_date == current_date and check_out_time is None:
                            notes += f"Still working (live calculation)"
                        elif len(check_outs) == 0:
                            notes += f"Missing checkout - assumed shift end"
                        else:
                            notes += f"Break time: {break_minutes} minutes"

                        print(notes)

                    else:
                        # NON-STRICT ATTENDANCE MODE - Simple first IN, last OUT logic
                        punches_datetime = []
                        if is_night_shift or is_24_hour_shift:
                            for punch in nightshift_punches:
                                punch_time = datetime.datetime.strptime(punch['punch_time'], '%Y-%m-%d %H:%M:%S')
                                if timezone.is_naive(punch_time):
                                    punch_time = timezone.make_aware(punch_time)
                                punches_datetime.append(punch_time)
                        else:
                            for punch in sorted_punches:
                                punch_time = datetime.datetime.strptime(punch['punch_time'], '%Y-%m-%d %H:%M:%S')
                                if timezone.is_naive(punch_time):
                                    punch_time = timezone.make_aware(punch_time)
                                if punch_time.date() == attendance_date:
                                    punches_datetime.append(punch_time)
                                
                        check_in_time = punches_datetime[0] if len(punches_datetime) > 0 else None

                        if check_in_time:
                            late_minutes = self.calculate_late_minutes(employee, check_in_time, attendance_date)
                        else:
                            late_minutes = 0

                        # Determine attendance status based on work shift
                        status = self.determine_attendance_status_with_shift(
                            employee, attendance_date, check_in_time, shift_start_datetime, 
                            grace_time, is_holiday, work_schedule.workshift if work_schedule else None
                        )

                        on_leave = LeaveRequest.objects.filter(employee=employee,leave_start_date__lte=attendance_date, leave_end_date__gte=attendance_date, status='Approved').exists()
                        if on_leave:
                            status = AttendanceStatus.ON_LEAVE

                        check_out_time = None
                        make_workhour_zero = False
                        total_working_minutes = 0
                        working_hours = 0
                        overtime_hours = 0
                        notes = ''
                        
                        if check_in_time:
                            # Determine if we have a valid checkout
                            if (len(punches_datetime) > 1 and punches_datetime[0] != punches_datetime[-1] and (punches_datetime[-1] - punches_datetime[0]).total_seconds() >= 300): #must be 5min gap
                                check_out_time = punches_datetime[-1]
                            else:
                                check_out_time,make_workhour_zero = self.determine_missing_checkout_time(
                                    attendance_date, current_date, current_time, 
                                    shift_end_datetime, check_in_time
                                )
                            
                            # Calculate total working time
                            if check_out_time:
                                total_working_minutes = ((check_out_time - check_in_time).total_seconds() / 60)
                            elif attendance_date == current_date:
                                # Still working today - calculate up to current time
                                total_working_minutes = ((current_time - check_in_time).total_seconds() / 60)
                                check_out_time = None  # Keep as None to indicate still working
                            
                            # Calculate working hours and overtime
                            if total_working_minutes > 0:
                                working_hours, overtime_hours, _ = self.calculate_work_hours_with_shift(
                                    employee,check_out_time,total_working_minutes, [], shift_start_datetime, 
                                    shift_end_datetime, break_duration_minutes, attendance_date, current_date,
                                    is_holiday
                                )

                                if make_workhour_zero:
                                    working_hours = 0
                                    overtime_hours = 0
                                    

                            if attendance_date == current_date and check_out_time is None:
                                checkout_status = 'Still working'
                            elif len(punches_datetime) <= 1:
                                checkout_status = 'Missing - assumed shift end'
                            else:
                                checkout_status = check_out_time.strftime('%I:%M:%S %p')
                            notes = f"Auto-imported from BioTime. Total punches: {len(sorted_punches)} (IN: {check_in_time.strftime('%I:%M:%S %p')}, OUT: {checkout_status}).\n\nShift Starts - {shift_start_datetime.strftime('%Y-%m-%d %I:%M %p %Z')}, Shift Ends - {shift_end_datetime.strftime('%Y-%m-%d %I:%M %p %Z')}.\nALL punches: {[punch.strftime('%I:%M:%S %p') for punch in punches_datetime]}"

                    #no punch record according to shift time. So just populating notes with all records found from biotime
                    if len(punches_datetime) == 0 and (is_night_shift or is_24_hour_shift):
                        for punch in sorted_punches:
                            punch_time = datetime.datetime.strptime(punch['punch_time'], '%Y-%m-%d %H:%M:%S')
                            if timezone.is_naive(punch_time):
                                punch_time = timezone.make_aware(punch_time)
                            punches_datetime.append(punch_time)
                        notes = f"Auto-imported from BioTime. Total punches: {len(sorted_punches)}. No CheckIN and CheckOUT record as no punches found according to shift time.\n\nShift Starts - {shift_start_datetime.strftime('%Y-%m-%d %I:%M %p %Z')}, Shift Ends - {shift_end_datetime.strftime('%Y-%m-%d %I:%M %p %Z')}.\nALL punches: {[punch.strftime('%I:%M:%S %p') for punch in punches_datetime]}."

                    # Create or update attendance record
                    try:
                        with transaction.atomic():
                            try:
                                attendance_record = AttendanceRecord.objects.select_for_update().get(
                                    employee=employee,
                                    date=attendance_date
                                )
                                # Re-check under the row lock: the pre-flight guards above
                                # run outside this transaction, so a manual edit landing in
                                # between would otherwise be overwritten here.
                                if attendance_record.is_protected:
                                    continue
                                if attendance_record.status == AttendanceStatus.ON_LEAVE:
                                    continue
                                if attendance_record.status != AttendanceStatus.EXCHANGED_LEAVE:
                                    attendance_record.status = status
                                else:
                                    attendance_record.status = AttendanceStatus.EXCHANGED_LEAVE
                                
                                # Update fields
                                attendance_record.check_in_time = check_in_time
                                attendance_record.check_out_time = check_out_time
                                attendance_record.check_in_method = 'biometric'
                                attendance_record.check_out_method = 'biometric' if check_out_time else ''
                                attendance_record.check_in_location = sorted_punches[0].get('area_alias','Unknown') if len(sorted_punches) > 0 else 'Unknown'
                                attendance_record.check_out_location = sorted_punches[-1].get('area_alias','Unknown') if check_out_time and len(sorted_punches) > 0 else ''
                                attendance_record.workhours = working_hours
                                attendance_record.overtime_hours = overtime_hours
                                attendance_record.late_minutes = late_minutes
                                attendance_record.notes = notes
                                attendance_record.save()
                                created = False
                            except AttendanceRecord.DoesNotExist:
                                attendance_record = AttendanceRecord.objects.create(
                                    employee=employee,
                                    date=attendance_date,
                                    check_in_time=check_in_time,
                                    check_out_time=check_out_time,
                                    status=status,
                                    check_in_method='biometric',
                                    check_out_method='biometric' if check_out_time else '',
                                    check_in_location=sorted_punches[0].get('area_alias','Unknown') if len(sorted_punches) > 0 else 'Unknown',
                                    check_out_location=sorted_punches[-1].get('area_alias','Unknown') if check_out_time and len(sorted_punches) > 0 else '',
                                    is_regularized=False,
                                    workhours=working_hours,
                                    overtime_hours=overtime_hours,
                                    late_minutes=late_minutes, 
                                    notes=notes
                                )
                                created = True

                        attendance_record_serilizer = AttendanceRecordSerializer(attendance_record).data
                        processed_count += 1
                        self.logger.info(f"{'Created' if created else 'Updated'} attendance for {emp_code}")

                    except IntegrityError:
                        #can log it here or raise to be caught by Celery for retry
                        self.logger.error(f"Race condition could not be resolved for {emp_code} on {attendance_date}")
                        raise

                except Exception as e:
                    self.logger.error(f"Error processing attendance for {emp_code}: {str(e)}")
                    errors.append({
                        'employee_id': emp_code,
                        'error': str(e)
                    })
                    error_count += 1
                finally:
                    if lock_acquired:
                        cache.delete(lock_key)

        # One summary row per sync run, not one per record - the per-record volume
        # would swamp the audit table. This is deliberately compact but it is what
        # makes a bad run diagnosable after the fact: which date and location ran,
        # how many rows it touched, and every record it declined to touch because it
        # was locked or regularized.
        log_system_action(
            action='SYNC',
            model_name='AttendanceRecord',
            record_id=f'sync-{company_id}-{attendance_date}',
            operation=f'BioTime sync for {attendance_date}',
            actor_label='BioTime Sync',
            changes={
                'action': 'BIOTIME_SYNC',
                'company_id': str(company_id),
                'location': str(location) if location else None,
                'date': str(attendance_date),
                'is_holiday': is_holiday,
                'punched_employees': len(employee_punches),
                'processed_count': processed_count,
                'error_count': error_count,
                'errors': errors[:100],
            },
        )

        return {
            'processed_count': processed_count,
            'error_count': error_count,
            'errors': errors,
            'attendance_record_serilizer': attendance_record_serilizer
        }
    
    def determine_attendance_status_with_shift(self, employee, date, check_in_time, shift_start_datetime, grace_time, is_holiday, workshift=None):
        """Determine attendance status based on work shift and check-in time."""
        try:
            if is_holiday or EmployeeSpecificHolidayUtil.employee_has_specific_holiday(employee,date):
                if check_in_time:
                    check_in_normalized = check_in_time.replace(second=0, microsecond=0)
                    grace_time_normalized = grace_time.replace(second=0, microsecond=0)
                    if check_in_normalized <= grace_time_normalized:
                        return AttendanceStatus.PRESENT
                    else:
                        if workshift and workshift.flexible_hours:
                            return AttendanceStatus.PRESENT
                        else:
                            return AttendanceStatus.LATE
                else:
                    return AttendanceStatus.HOLIDAY
            
            if not check_in_time:
                return AttendanceStatus.ABSENT
            
            check_in_normalized = check_in_time.replace(second=0, microsecond=0)
            grace_time_normalized = grace_time.replace(second=0, microsecond=0)
            if check_in_normalized <= grace_time_normalized:
                return AttendanceStatus.PRESENT
            else:
                if workshift and workshift.flexible_hours:
                    return AttendanceStatus.PRESENT
                else:
                    return AttendanceStatus.LATE
                    
        except Exception as e:
            self.logger.error(f"Error determining attendance status: {str(e)}")
            return AttendanceStatus.PRESENT  # Default to present on error

    def determine_missing_checkout_time(self, attendance_date, current_date, current_time, shift_end_datetime, check_in_time):
        """Determine checkout time when no checkout punch is found."""
        try:
            if attendance_date == current_date:
                # Today's attendance - employee hasn't checked out yet
                if current_time.time() < shift_end_datetime.time():
                    # Still within shift - return None for live calculation
                    return None,False
                else:
                    # Past shift end - assume they left at shift end
                    return shift_end_datetime,True
            else:
                # Past date - assume they forgot to checkout, set to shift end
                end_of_day = timezone.make_aware(
                    datetime.datetime.combine(attendance_date, datetime.time(23, 59, 59))
                )
                if check_in_time and check_in_time > shift_end_datetime and check_in_time <= end_of_day:
                    return end_of_day, True
                return shift_end_datetime,True
        except Exception as e:
            self.logger.error(f"Error determining missing checkout time: {str(e)}")
            return shift_end_datetime,True

    def calculate_work_hours_with_shift(self,employee,check_out_time,total_working_minutes, work_sessions, shift_start_datetime, shift_end_datetime, break_duration_minutes, attendance_date, current_date,is_holiday = False):
        """Calculate working hours and overtime based on work shift."""
        try:
            # Calculate standard shift duration in hours
            standard_shift_duration = (shift_end_datetime - shift_start_datetime).total_seconds() / 3600
            if standard_shift_duration >= 23.5:
                self.logger.info(f"24-hour shift recognized. Duration: {standard_shift_duration} hours")
            
            #type of overtime
            employee_company = employee.employee_company
            attendance_settings = AttendanceSettings.objects.get(company = employee_company)
            pay_period = PayPeriod.objects.filter(company=employee_company,start_date__lte=attendance_date,end_date__gte=attendance_date,
                                               status='OPEN').first()

            # Calculate break time taken (for strict mode with sessions)
            if not is_holiday:
                break_minutes = 0
                if len(work_sessions) > 1:
                    for i in range(len(work_sessions) - 1):
                        break_start = work_sessions[i]['out']
                        break_end = work_sessions[i + 1]['in']
                        break_minutes += int((break_end - break_start).total_seconds() / 60)
                else:
                    # For non-strict mode, use scheduled break if work time exceeds break duration
                    if total_working_minutes > break_duration_minutes:
                        break_minutes = break_duration_minutes
                # Calculate net working hours
                net_working_minutes = max(0, total_working_minutes - break_minutes)
                working_hours = net_working_minutes / 60

                # Calculate overtime (only if not live calculation for current date)
                overtime_hours = 0
                if attendance_settings.overtime_enabled:
                    if attendance_date != current_date or any(session.get('out') for session in work_sessions if session.get('out') != timezone.now()):
                        if check_out_time and check_out_time > shift_end_datetime:
                            overtime_hours = (check_out_time - shift_end_datetime).total_seconds() / 3600
                        else:
                            overtime_hours = 0
                    if overtime_hours > 0:
                        self.create_overtime_record(employee,overtime_hours,attendance_date,pay_period)
            else:
                break_minutes = 0
                working_hours = total_working_minutes / 60
                overtime_hours = 0
                if attendance_settings.overtime_enabled:
                    overtime_hours = total_working_minutes / 60
                    self.create_overtime_record(employee,overtime_hours,attendance_date,pay_period)
            
            return round(working_hours, 2), round(overtime_hours, 2), break_minutes
            
        except Exception as e:
            self.logger.error(f"Error calculating work hours: {str(e)}")
            working_hours = total_working_minutes / 60
            return round(working_hours, 2), 0, 0
 
    def process_attendance_for_date(self, date: str, company_id: Optional[str] = None,location=None) -> Dict:
        """Main method to process attendance for a specific date."""
        try:
            # Authenticate if needed
            if not self.token:
                if not self.authenticate():
                    return {
                        'success': False,
                        'error': 'Failed to authenticate with BioTime API'
                    }
            
            # Fetch all records for the date
            biotime_records = self.fetch_all_records(date)
            
            if not biotime_records:
                return {
                    'success': True,
                    'message': f'No attendance records found for {date}',
                    'processed_count': 0,
                    'error_count': 0
                }
            
            # Process the records
            result = self.process_employee_attendance(biotime_records, date, company_id,self.attendance_settings.strict_attendance,location)
            
            return {
                'success': True,
                'date': date,
                'total_biotime_records': len(biotime_records),
                'unique_employees': len(set(r.get('emp_code') for r in biotime_records if r.get('emp_code'))),
                **result
            }
            
        except Exception as e:
            self.logger.error(f"Error processing attendance for date {date}: {str(e)}")
            return {
                'success': False,
                'error': str(e)
            }

    def create_overtime_record(self, employee, overtime_hours,attendance_date,pay_period,overtime_name=None,overtime_code=None):

        overtime_type,created = OvertimeType.objects.get_or_create(
            company = employee.employee_company,
            overtime_name = overtime_name if  overtime_name else "Non-Paid Overtime",
            overtime_code = overtime_code if overtime_code else "NP-OT"
        )
        try:
            permissions = Permission.objects.filter(
                feature__name='overtime-records',
                action__name__in=['approve']
            )
            users = ManagePermission.get_users_with_permission(permissions)

            with transaction.atomic():
                try:
                    overtime_record = OvertimeRecord.objects.select_for_update().get(
                        employee = employee,
                        overtime_type = overtime_type,
                        pay_period = pay_period,
                        overtime_date = attendance_date,
                    )
                    overtime_record.hours_worked = overtime_hours
                    overtime_record.hourly_rate = 0
                    overtime_record.approved_at = None
                    overtime_record.approved_by = None
                    overtime_record.save()
                except OvertimeRecord.DoesNotExist:
                    overtime_record = OvertimeRecord.objects.create(
                        employee = employee,
                        overtime_type = overtime_type,
                        pay_period = pay_period,
                        overtime_date = attendance_date,
                        hours_worked = overtime_hours,
                        hourly_rate = 0
                    )
                    
        except IntegrityError:
            self.logger.error(f"Race condition could not be resolved")
            raise 
     
    def _find_employee_by_numeric_id(self, emp_code: str):
        
        try:
            employee = EmployeeBasicInformation.objects.get(
                employee_id=emp_code,
                employee_company=self.company
            )
            return employee
        except EmployeeBasicInformation.DoesNotExist:
            pass
        
        try:
            full_id = f"{self.company.employee_id_prefix}{emp_code}"
            employee = EmployeeBasicInformation.objects.get(
                employee_id=full_id,
                employee_company=self.company
            )
            return employee
        except EmployeeBasicInformation.DoesNotExist:
            pass
        
        return None
    
