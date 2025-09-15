# attendance/biotime_service.py
import requests
import datetime
import logging
from typing import List, Dict, Tuple, Optional
from django.conf import settings
from django.db import transaction, IntegrityError
from django.utils import timezone
import time
from .models import AttendanceRecord, AttendanceSettings, WorkShift,BioTime
from employee.models import EmployeeBasicInformation, EmployeeWorkSchedule
from business_company.models import Company,Holiday
import os,pytz
from .serializers import AttendanceRecordSerializer
from service_leave_management.models import LeaveRequest
from service_payroll.models import OvertimeRecord,OvertimeType,PayPeriod
from django.core.cache import cache
import warnings
warnings.filterwarnings('ignore', message='.*naive datetime.*')
from collections import defaultdict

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
        
        attendance_date = datetime.datetime.strptime(date_part, '%Y-%m-%d').date()
    
        # Check if any employees have night shifts for this date
        has_night_shift = EmployeeWorkSchedule.objects.filter(
            employee__employee_company=self.company,
            workshift__is_night_shift=True,
            is_current=True,
            effective_from__lte=attendance_date,
            effective_to__gte=attendance_date
        ).exists()
        
        start_time = f"{date_part} 00:00:00"
        
        if has_night_shift:
            # For night shifts, fetch until next day to capture checkout punches
            next_date = attendance_date + datetime.timedelta(days=1)
            end_time = f"{next_date.strftime('%Y-%m-%d')} 23:59:59"
            self.logger.info(f"Night shift detected - fetching records until {end_time}")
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
    
    def process_employee_attendance(self, biotime_records: List[Dict], date: str, company_id: Optional[str] = None, strict_attendance=False):
        """Process BioTime records and create/update AttendanceRecord entries with work shift logic."""
        processed_count = 0
        error_count = 0
        errors = []
        
        # Parse attendance date
        attendance_date = datetime.datetime.strptime(date, '%Y-%m-%d').date()
        current_date = datetime.datetime.now().date()
        current_time = timezone.now()
        # Check if the date is a holiday
        is_holiday = Holiday.is_date_off(self.company, attendance_date)
        
        # Group records by employee
        employee_punches = defaultdict(list)
        seen_punches = set()
        for record in biotime_records:
            emp_code = record.get('emp_code')
            if emp_code:
                try:
                    employee = self._find_employee_by_numeric_id(emp_code)
                    if employee:
                        # Get work schedule to check if night shift
                        work_schedule = EmployeeWorkSchedule.objects.filter(
                            employee=employee,
                            is_current=True,
                            effective_from__lte=attendance_date,
                            effective_to__gte=attendance_date
                        ).first()
                        
                        # Filter punches based on shift type
                        punch_time = datetime.datetime.strptime(record['punch_time'], '%Y-%m-%d %H:%M:%S')
                        if timezone.is_naive(punch_time):
                            punch_time = timezone.make_aware(punch_time)
                        
                        should_include = False
                        
                        if work_schedule and work_schedule.workshift and work_schedule.workshift.is_night_shift:
                            # Night shift logic: include punches within the shift period
                            shift_start_datetime = timezone.make_aware(
                                datetime.datetime.combine(attendance_date, work_schedule.workshift.start_time)
                            )
                            if work_schedule.workshift.end_time <= work_schedule.workshift.start_time:
                                # Night shift crosses midnight
                                next_day = attendance_date + datetime.timedelta(days=1)
                                shift_end_datetime = timezone.make_aware(
                                    datetime.datetime.combine(next_day, work_schedule.workshift.end_time)
                                )
                            else:
                                # Same day shift
                                shift_end_datetime = timezone.make_aware(
                                    datetime.datetime.combine(attendance_date, work_schedule.workshift.end_time)
                                )
                            
                            # Include if punch is within night shift period
                            if shift_start_datetime <= punch_time <= shift_end_datetime:
                                should_include = True
                        else:
                            # Regular day shift: include if punch is on the same date
                            if punch_time.date() == attendance_date:
                                should_include = True
                        
                        if should_include:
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
                                
                except Exception as e:
                    # If employee lookup fails, include the record for error handling
                    punch_identifier = (
                        emp_code,
                        record.get('punch_time'),
                        record.get('punch_state'),
                        record.get('area_alias', '')
                    )
                    
                    if punch_identifier not in seen_punches:
                        seen_punches.add(punch_identifier)
                        employee_punches[emp_code].append(record)
        print("PRINTING PUNCH IDENTIFIERS")
        print(seen_punches)
        all_company_employees = EmployeeBasicInformation.objects.filter(employee_company__pk=company_id,employee_status='Active')
        processed_employee_ids = set()
        # Process each employee's punches
        with transaction.atomic():
            for emp_code, punches in employee_punches.items():
                employee = None
                try:
                    try:
                        employee = self._find_employee_by_numeric_id(emp_code)
                        if not employee:
                            raise EmployeeBasicInformation.DoesNotExist()
                        processed_employee_ids.add(employee.employee_id)
                    except EmployeeBasicInformation.DoesNotExist:
                        self.logger.warning(f"Employee {emp_code} not found in database")
                        errors.append({
                            'employee_id': emp_code,
                            'error': 'Employee not found in database'
                        })
                        error_count += 1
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
                        print(f'Attendance Date: {attendance_date} is locked. Cannot change now')
                        error_count += 1
                        continue
                    
                    # Filter by company if specified
                    if company_id and str(employee.employee_company.pk) != str(company_id):
                        processed_employee_ids.discard(employee.employee_id)
                        continue

                    lock_key = f"att-processing-{employee.employee_id}-{attendance_date}"
                    lock_acquired = False
                    if not cache.add(lock_key, True, timeout=300):  # 5-minute lock
                        self.logger.warning(f"Skipping {emp_code} on {attendance_date} - already being processed")
                        continue
                    
                    lock_acquired = True
                    # Sort punches by time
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
                        grace_period_minutes = work_shift.grace_period_minutes
                        break_duration_minutes = work_shift.break_duration_minutes
                    else:
                        # Default work shift (10AM - 6PM)
                        shift_start_time = datetime.time(10, 0)
                        shift_end_time = datetime.time(18, 0)
                        is_night_shift = False
                        grace_period_minutes = 15  # Default grace period
                        break_duration_minutes = 60  # Default break duration

                    # Create shift datetime objects for the attendance date
                    shift_start_datetime = timezone.make_aware(datetime.datetime.combine(attendance_date, shift_start_time))
                    
                    
                    # Handle night shifts that cross midnight
                    if is_night_shift and shift_end_time <= shift_start_time:
                        # Night shift crosses midnight - end time is on next day
                        next_day = attendance_date + datetime.timedelta(days=1)
                        shift_end_datetime = timezone.make_aware(datetime.datetime.combine(next_day, shift_end_time))
                    else:
                        # Same day shift (or night shift that doesn't cross midnight)
                        shift_end_datetime = timezone.make_aware(datetime.datetime.combine(attendance_date, shift_end_time))
                    
                    # Calculate grace time
                    grace_time = shift_start_datetime + datetime.timedelta(minutes=grace_period_minutes)
                    
                    
                    if strict_attendance:
                        # STRICT ATTENDANCE MODE - Handle multiple check-ins/outs with sessions
                        check_ins = []
                        check_outs = []

                        # Assume odd punches are IN, even punches are OUT
                        for i, punch in enumerate(sorted_punches):
                            punch_time = datetime.datetime.strptime(punch['punch_time'], '%Y-%m-%d %H:%M:%S')
                            print(punch_time)
                            if timezone.is_naive(punch_time):
                                punch_time = timezone.make_aware(punch_time)

                            punch_state = int(punch.get('punch_state', None))
                            print(punch_state)
    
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

                        print(check_ins)
                        print(check_outs)
                        
                        check_in_time = check_ins[0] if check_ins else None
                        if check_in_time:
                            late_minutes = self.calculate_late_minutes(employee, check_in_time, attendance_date)
                        else:
                            late_minutes = 0
                                                
                        # Determine attendance status based on work shift
                        status = self.determine_attendance_status_with_shift(
                            employee, attendance_date, check_in_time, shift_start_datetime, 
                            grace_time, is_holiday, work_schedule.workshift if work_schedule else None
                        ) if check_in_time else ('holiday' if is_holiday else 'absent')

                        on_leave = LeaveRequest.objects.filter(employee=employee,leave_start_date__lte=attendance_date, leave_end_date__gte=attendance_date, status='Approved').exists()
                        if on_leave:
                            status = 'on leave'

                        check_out_time = None
                        if check_in_time:
                            # Determine the final checkout time
                            if len(check_outs) > 0:
                                check_out_time = check_outs[-1]  # Use the last checkout
                            else:
                                # No checkout punches found - handle missing checkout
                                check_out_time = self.determine_missing_checkout_time(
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
                                
                                if session_out:
                                    if session_out <= session_in:
                                        # Night shift adjustment: checkout happened next day
                                        session_out = session_out + datetime.timedelta(days=1)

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

                        print(f"Final total working minutes: {total_working_minutes}")
                        print(f"Total sessions created: {len(work_sessions)}")

                        # Calculate working hours and overtime
                        working_hours, overtime_hours, break_minutes = self.calculate_work_hours_with_shift(
                            employee,total_working_minutes, work_sessions, shift_start_datetime, 
                            shift_end_datetime, break_duration_minutes, attendance_date, current_date,
                            is_holiday
                        )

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
                        for punch in sorted_punches:
                            punch_time = datetime.datetime.strptime(punch['punch_time'], '%Y-%m-%d %H:%M:%S')
                            if timezone.is_naive(punch_time):
                                punch_time = timezone.make_aware(punch_time)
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
                        ) if check_in_time else ('holiday' if is_holiday else 'absent')

                        on_leave = LeaveRequest.objects.filter(employee=employee,leave_start_date__lte=attendance_date, leave_end_date__gte=attendance_date, status='Approved').exists()
                        if on_leave:
                            status = 'on leave'

                        check_out_time = None
                        total_working_minutes = 0
                        working_hours = 0
                        overtime_hours = 0
                        notes = ''
                        
                        if check_in_time:
                            # Determine if we have a valid checkout
                            if (len(punches_datetime) > 1 and punches_datetime[0] != punches_datetime[-1] and (punches_datetime[-1] - punches_datetime[0]).total_seconds() >= 300): #must be 5min gap
                                check_out_time = punches_datetime[-1]
                            else:
                                check_out_time = self.determine_missing_checkout_time(
                                    attendance_date, current_date, current_time, 
                                    shift_end_datetime, check_in_time
                                )
                            
                            # Calculate total working time
                            if check_out_time:
                                if check_out_time <= check_in_time:
                                    # Night shift adjustment: checkout happened next day
                                    check_out_time = check_out_time + datetime.timedelta(days=1)

                                total_working_minutes = ((check_out_time - check_in_time).total_seconds() / 60)
                            elif attendance_date == current_date:
                                # Still working today - calculate up to current time
                                total_working_minutes = ((current_time - check_in_time).total_seconds() / 60)
                                check_out_time = None  # Keep as None to indicate still working
                            
                            # Calculate working hours and overtime
                            if total_working_minutes > 0:
                                working_hours, overtime_hours, _ = self.calculate_work_hours_with_shift(
                                    employee,total_working_minutes, [], shift_start_datetime, 
                                    shift_end_datetime, break_duration_minutes, attendance_date, current_date,
                                    is_holiday
                                )

                            if attendance_date == current_date and check_out_time is None:
                                checkout_status = 'Still working'
                            elif len(punches_datetime) <= 1:
                                checkout_status = 'Missing - assumed shift end'
                            else:
                                checkout_status = check_out_time.strftime('%I:%M:%S %p')
                            notes = f"Auto-imported from BioTime. Total punches: {len(sorted_punches)} (IN: {check_in_time.strftime('%I:%M:%S %p')}, OUT: {checkout_status}).\nALL punches: {[punch.strftime('%I:%M:%S %p') for punch in punches_datetime]}"
                            print(notes)

                    # Handle half-day detection
                    if working_hours > 0:
                        standard_work_duration = (shift_end_datetime - shift_start_datetime).total_seconds() / 3600
                        standard_work_hours = max(0, standard_work_duration - (break_duration_minutes / 60))
                        half_day_threshold = standard_work_hours / 2
                        tolerance = 0.5
                        
                        if abs(working_hours - half_day_threshold) <= tolerance:
                            status = "half day"
                            if is_holiday:
                                status = "present"

                    # Create or update attendance record
                    try:
                        with transaction.atomic():
                            try:
                                attendance_record = AttendanceRecord.objects.select_for_update().get(
                                    employee=employee,
                                    date=attendance_date
                                )
                                if attendance_record.status != 'exchanged leave':
                                    attendance_record.status = status
                                else:
                                    attendance_record.status ='exchanged leave'
                                # Update fields
                                attendance_record.check_in_time = check_in_time
                                attendance_record.check_out_time = check_out_time
                                attendance_record.check_in_method = 'biometric'
                                attendance_record.check_out_method = 'biometric' if check_out_time else ''
                                attendance_record.check_in_location = sorted_punches[0].get('area_alias','Unknown') 
                                attendance_record.check_out_location = sorted_punches[-1].get('area_alias','Unknown')
                                attendance_record.is_regularized = False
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
                                    check_in_location=sorted_punches[0].get('area_alias','Unknown'),
                                    check_out_location=sorted_punches[-1].get('area_alias','Unknown'),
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
                        # You can log it here or raise to be caught by Celery for retry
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

            #marking others as absent for the company employees if not holiday
            if not is_holiday:
                remaining_employees = all_company_employees.exclude(employee_id__in=processed_employee_ids)
                print("length of employees to be marked absent as not present")
                print(len(remaining_employees))
                print(remaining_employees)
                for employee in remaining_employees:
                    work_schedule = EmployeeWorkSchedule.objects.filter(
                        employee=employee,
                        effective_from__lte=attendance_date,
                        effective_to__gte=attendance_date,
                        is_current=True
                    ).first()
                    if not work_schedule:
                        continue

                    on_leave = LeaveRequest.objects.filter(
                        employee=employee,
                        leave_start_date__lte=attendance_date, 
                        leave_end_date__gte=attendance_date, 
                        status='Approved'
                    ).exists()

                    if on_leave:
                        status = 'on leave'
                        notes = 'Employee on approved leave'
                    else:
                        status = 'absent'
                        notes = 'Auto-marked absent - No punch records found'

                    attendance_exists = AttendanceRecord.objects.filter(
                        employee=employee,
                        date=attendance_date
                    ).exists()
                    if not attendance_exists:
                        # Create absent record
                        AttendanceRecord.objects.create(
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
                            notes=notes
                        )
                        print(f"absent record created for {employee.employee_id}")
                    else:
                        AttendanceRecord.objects.filter(
                            employee=employee,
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
                            is_regularized=False,
                            notes=notes
                        )
                        print(f"absent record updated for {employee.employee_id}")
                    
        return {
            'processed_count': processed_count,
            'error_count': error_count,
            'errors': errors,
            'attendance_record_serilizer': attendance_record_serilizer
        }
    
    def determine_attendance_status_with_shift(self, employee, date, check_in_time, shift_start_datetime, grace_time, is_holiday, workshift=None):
        """Determine attendance status based on work shift and check-in time."""
        try:
            if is_holiday:
                return 'holiday'
            
            if not check_in_time:
                return 'absent'
            
            # Compare actual check-in with grace time
            if check_in_time <= grace_time:
                return 'present'
            else:
                if workshift and workshift.flexible_hours:
                    return 'present'
                else:
                    return 'late'
                    
        except Exception as e:
            self.logger.error(f"Error determining attendance status: {str(e)}")
            return 'present'  # Default to present on error

    def determine_missing_checkout_time(self, attendance_date, current_date, current_time, shift_end_datetime, check_in_time):
        """Determine checkout time when no checkout punch is found."""
        try:
            if attendance_date == current_date:
                # Today's attendance - employee hasn't checked out yet
                if current_time.time() < shift_end_datetime.time():
                    # Still within shift - return None for live calculation
                    return None
                else:
                    # Past shift end - assume they left at shift end
                    return shift_end_datetime
            else:
                # Past date - assume they forgot to checkout, set to shift end
                return shift_end_datetime
        except Exception as e:
            self.logger.error(f"Error determining missing checkout time: {str(e)}")
            return shift_end_datetime

    def calculate_work_hours_with_shift(self,employee,total_working_minutes, work_sessions, shift_start_datetime, shift_end_datetime, break_duration_minutes, attendance_date, current_date,is_holiday = False):
        """Calculate working hours and overtime based on work shift."""
        try:
            # Calculate standard shift duration in hours
            standard_shift_duration = (shift_end_datetime - shift_start_datetime).total_seconds() / 3600
            standard_work_hours = max(0, standard_shift_duration - (break_duration_minutes / 60))
            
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
                        overtime_hours = max(0, working_hours - standard_work_hours)

                    if overtime_hours > 0:
                        overtime_type,created = OvertimeType.objects.get_or_create(
                            company = employee_company,
                            overtime_name = "Non-Paid Overtime",
                            overtime_code = "NP-OT"
                        )
                        try:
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
                                    overtime_record.save()
                                    created=False
                                except OvertimeRecord.DoesNotExist:
                                    overtime_record = OvertimeRecord.objects.create(
                                        employee = employee,
                                        overtime_type = overtime_type,
                                        pay_period = pay_period,
                                        overtime_date = attendance_date,
                                        hours_worked = overtime_hours,
                                        hourly_rate = 0
                                    )
                                    created=True
                        except IntegrityError:
                            self.logger.error(f"Race condition could not be resolved")
                            raise
            else:
                break_minutes = 0
                working_hours = total_working_minutes / 60
                overtime_hours = 0
                if attendance_settings.overtime_enabled:
                    overtime_hours = total_working_minutes / 60
                    overtime_type,created = OvertimeType.objects.get_or_create(
                            company = employee_company,
                            overtime_name = "Non-Paid Overtime",
                            overtime_code = "NP-OT"
                    )
                    try:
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
                                overtime_record.save()
                                created=False
                            except OvertimeRecord.DoesNotExist:
                                overtime_record = OvertimeRecord.objects.create(
                                    employee = employee,
                                    overtime_type = overtime_type,
                                    pay_period = pay_period,
                                    overtime_date = attendance_date,
                                    hours_worked = overtime_hours,
                                    hourly_rate = 0
                                )
                                created=True
                    except IntegrityError:
                        # You can log it here or raise to be caught by Celery for retry
                        self.logger.error(f"Race condition could not be resolved")
                        raise
            
            return round(working_hours, 2), round(overtime_hours, 2), break_minutes
            
        except Exception as e:
            self.logger.error(f"Error calculating work hours: {str(e)}")
            working_hours = total_working_minutes / 60
            return round(working_hours, 2), 0, 0

    def handle_overnight_attendance(self, employee, punches, attendance_date, next_work_day_start):
        """Handle attendance that extends past midnight into the next work day."""
        try:
            # Filter punches that are within the current work period
            current_day_start = datetime.datetime.combine(attendance_date, datetime.time(0, 0))
            next_day_start = current_day_start + datetime.timedelta(days=1)
            
            # Separate punches by day
            current_day_punches = []
            next_day_punches = []
            
            for punch in punches:
                punch_time = datetime.datetime.strptime(punch['punch_time'], '%Y-%m-%d %H:%M:%S')
                if punch_time.date() == attendance_date:
                    current_day_punches.append(punch)
                elif punch_time.date() == attendance_date + datetime.timedelta(days=1):
                    # Check if punch is before next work day starts
                    if punch_time < next_work_day_start:
                        current_day_punches.append(punch)  # Include in current day's work
                    else:
                        next_day_punches.append(punch)  # Part of next day's work
            
            return current_day_punches, next_day_punches
            
        except Exception as e:
            self.logger.error(f"Error handling overnight attendance: {str(e)}")
            return punches, []

    def determine_attendance_status(self, employee: EmployeeBasicInformation, date: datetime.date, check_in_time: datetime.datetime) -> str:
        """Determine attendance status based on employee's work schedule and check-in time."""
        try:
            # Get employee's work schedule for the date
            work_schedule = EmployeeWorkSchedule.objects.filter(
                employee=employee,
                effective_from__lte=date,
                effective_to__gte=date,
                is_current=True
            ).first()
            
            if not work_schedule:
                self.logger.warning(f"No work schedule found for employee {employee.employee_id} on {date}")
                return 'present'  # Default to present if no schedule found
            
            workshift = work_schedule.workshift
            
            # Get grace period from workshift
            grace_period_minutes = workshift.grace_period_minutes
            
            # Calculate expected check-in time with grace period
            expected_time = datetime.datetime.combine(date, workshift.start_time)
            grace_time = expected_time + datetime.timedelta(minutes=grace_period_minutes)
            
            # Compare actual check-in with grace time
            if check_in_time <= grace_time:
                return 'present'
            else:
                if workshift.flexible_hours:
                    return 'present'
                else:
                    return 'late'
                    
        except Exception as e:
            self.logger.error(f"Error determining attendance status: {str(e)}")
            return 'present'  # Default to present on error
    
    def process_attendance_for_date(self, date: str, company_id: Optional[str] = None) -> Dict:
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
            result = self.process_employee_attendance(biotime_records, date, company_id,self.attendance_settings.strict_attendance)
            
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
    
    def store_employee_first_punch_ho(self, date: str) -> List[Dict]:
        """Get first punch in HO for all employees on a specific date."""
        try:
            records = self.fetch_all_records(date)
            
            # Filter HO punches only
            ho_records = [
                r for r in records
                if r.get("area_alias") and r.get("area_alias").strip() == "HO"
            ]

            self.logger.info(f"Filtered {len(ho_records)} HO records from {len(records)} total records")
            
            # Group by employee and get first punch
            emp_ho_punches = {}
            for rec in ho_records:
                emp_code = rec.get("emp_code")
                if emp_code:
                    emp_ho_punches.setdefault(emp_code, []).append(rec)
            
            # Get earliest HO punch for each employee
            first_ho_punches = []
            for emp_code, punches in emp_ho_punches.items():
                sorted_punches = sorted(punches, key=lambda x: x["punch_time"])
                first_punch = sorted_punches[0]
                first_ho_punches.append(first_punch)
            
            # Sort by punch time
            first_ho_punches.sort(key=lambda x: x["punch_time"])
            
            return first_ho_punches
            
        except Exception as e:
            self.logger.error(f"Error getting first HO punches: {str(e)}")
            return []
        
    def _find_employee_by_numeric_id(self, emp_code: str):
        
        # DEBUG: Always log what we're trying to find
        print(f"🔍 LOOKUP: Searching for emp_code: '{emp_code}'")
        
        # STEP 1: Try direct lookup first (in case it's already a full employee ID)
        try:
            employee = EmployeeBasicInformation.objects.get(
                employee_id=emp_code,
                employee_company=self.company
            )
            print(f"✅ DIRECT MATCH: emp_code '{emp_code}' -> {employee.employee_id}")
            return employee
        except EmployeeBasicInformation.DoesNotExist:
            print(f"❌ NO DIRECT MATCH for '{emp_code}'")
        
        # STEP 2: Try with company prefix
        try:
            full_id = f"{self.company.employee_id_prefix}{emp_code}"
            print(f"🔍 TRYING PREFIX: '{emp_code}' -> '{full_id}'")
            employee = EmployeeBasicInformation.objects.get(
                employee_id=full_id,
                employee_company=self.company
            )
            print(f"✅ PREFIX MATCH: emp_code '{emp_code}' -> {employee.employee_id}")
            return employee
        except EmployeeBasicInformation.DoesNotExist:
            print(f"❌ NO PREFIX MATCH for '{emp_code}' (tried '{full_id}')")
        
        print(f"❌ NO EMPLOYEE FOUND for emp_code: '{emp_code}'")
        return None
        
        # # STEP 2: Check if it's just a number (no letters/prefixes)
        # if re.match(r'^\d+$', emp_code):
        #     # It's just a number - try to build full ID using settings
        #     try:
        #         id_settings = self.company.employee_id_settings
        #         if id_settings and id_settings.is_active:
        #             return self._find_with_id_settings(emp_code, id_settings)
        #     except:
        #         pass
            
        #     # Fallback to old method for numeric IDs
        #     return self._find_employee_fallback(emp_code)
        
        # # STEP 3: It contains letters/prefixes but wasn't found directly
        # # Try to extract the numeric part and rebuild using settings
        # numbers = re.findall(r'\d+', emp_code)
        # if numbers:
        #     # Try with the extracted number
        #     extracted_number = numbers[-1]  # Usually the last/longest number
        #     try:
        #         id_settings = self.company.employee_id_settings
        #         if id_settings and id_settings.is_active:
        #             found_employee = self._find_with_id_settings(extracted_number, id_settings)
        #             if found_employee:
        #                 return found_employee
        #     except:
        #         pass
        
        # # STEP 4: Final fallback - try old prefix method with original emp_code
        # return self._find_employee_fallback(emp_code)

    # def _find_with_id_settings(self, numeric_id: str, id_settings):
    #     """Find employee using EmployeeIDCreationSettings"""
    #     from employee.models import EmployeeBasicInformation
    #     from business_company.models import CompanyLocation, CompanyDepartment
        
    #     # Get possible locations and departments
    #     locations = list(CompanyLocation.objects.filter(company=self.company))
    #     departments = list(CompanyDepartment.objects.filter(company=self.company))
        
    #     # Add None for cases where prefixes aren't used
    #     if not id_settings.use_location_prefix:
    #         locations = [None]
    #     if not id_settings.use_department_prefix:
    #         departments = [None]
        
    #     # Try all combinations
    #     for location in locations:
    #         for department in departments:
    #             full_id = self._build_full_employee_id(id_settings, numeric_id, location, department)
    #             try:
    #                 return EmployeeBasicInformation.objects.get(
    #                     employee_id=full_id,
    #                     employee_company=self.company
    #                 )
    #             except EmployeeBasicInformation.DoesNotExist:
    #                 continue
        
    #     return None

    # def _build_full_employee_id(self, id_settings, numeric_id: str, location=None, department=None):
    #     """Build full employee ID using settings"""
    #     company_prefix = id_settings.get_company_prefix()
    #     location_prefix = id_settings.get_location_prefix(location)
    #     department_prefix = id_settings.get_department_prefix(department)
        
    #     # Format numeric part according to settings
    #     formatted_number = id_settings.format_number(int(numeric_id))
        
    #     # Apply format template
    #     try:
    #         return id_settings.id_format.format(
    #             company_prefix=company_prefix,
    #             location_prefix=location_prefix,
    #             department_prefix=department_prefix,
    #             id_number=formatted_number
    #         )
    #     except (KeyError, ValueError):
    #         # Fallback: simple concatenation
    #         parts = [p for p in [company_prefix, location_prefix, department_prefix, formatted_number] if p]
    #         separator = id_settings.separator or ''
    #         return separator.join(parts)

    # def _find_employee_fallback(self, emp_code: str):
    #     """Fallback to old prefix method - handles both numeric and full IDs"""
    #     from employee.models import EmployeeBasicInformation
    #     import re
        
    #     # If it's just numbers, try with old company prefix
    #     if re.match(r'^\d+$', emp_code):
    #         if hasattr(self.company, 'employee_id_prefix') and self.company.employee_id_prefix:
    #             full_id = f"{self.company.employee_id_prefix}{emp_code}"
    #             try:
    #                 return EmployeeBasicInformation.objects.get(
    #                     employee_id=full_id,
    #                     employee_company=self.company
    #                 )
    #             except EmployeeBasicInformation.DoesNotExist:
    #                 pass
        
    #     # Try the emp_code as-is (works for both numeric and full IDs)
    #     try:
    #         return EmployeeBasicInformation.objects.get(
    #             employee_id=emp_code,
    #             employee_company=self.company
    #         )
    #     except EmployeeBasicInformation.DoesNotExist:
    #         pass
        
    #     return None