# attendance/biotime_service.py
import requests
import datetime
import logging
from typing import List, Dict, Tuple, Optional
from django.conf import settings
from django.db import transaction
from django.utils import timezone
import time
from .models import AttendanceRecord, AttendanceSettings, WorkShift,BioTime
from employee.models import EmployeeBasicInformation, EmployeeWorkSchedule
from business_company.models import Company
import os
from .serializers import AttendanceRecordSerializer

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
    
    def fetch_all_records(self, date: str,page_size=100) -> List[Dict]:
        """Fetch all attendance records for a specific date."""
        try:
            if " " in date:
                date_part = date.split(" ")[0]
            else:
                date_part = date
        except:
            date_part = date
        
        start_time = f"{date_part} 00:00:00"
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

        """Process BioTime records and create/update AttendanceRecord entries."""
        processed_count = 0
        error_count = 0
        errors = []
        
        # Group records by employee
        employee_punches = {}
        for record in biotime_records:
            emp_code = record.get('emp_code')
            if emp_code:
                if emp_code not in employee_punches:
                    employee_punches[emp_code] = []
                employee_punches[emp_code].append(record)
        
        # Process each employee's punches
        with transaction.atomic():
            for emp_code, punches in employee_punches.items():
                try:
                    try:
                        employee = self._find_employee_by_numeric_id(emp_code)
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
                    
                    # Filter by company if specified
                    if company_id and str(employee.employee_company.pk) != str(company_id):
                        continue
                    
                    # Sort punches by time
                    sorted_punches = sorted(punches, key=lambda x: x['punch_time'])
                    
                    # Parse attendance date
                    attendance_date = datetime.datetime.strptime(date, '%Y-%m-%d').date()

                    # Get work schedule and shift end time
                    six_pm_datetime = datetime.datetime.combine(attendance_date, datetime.time(18, 0))
                    work_schedule = EmployeeWorkSchedule.objects.filter(
                        employee=employee,
                        is_current=True,
                        effective_from__lte=attendance_date,
                        effective_to__gte=attendance_date
                    ).first()

                    work_shift = None
                    employee_shift_end = six_pm_datetime
                    if work_schedule and work_schedule.workshift:
                        work_shift = work_schedule.workshift
                        employee_shift_end = datetime.datetime.combine(attendance_date, work_shift.end_time)

                    if strict_attendance:
                        # STRICT ATTENDANCE MODE - Handle multiple check-ins/outs with sessions
                        
                        check_ins = []
                        check_outs = []

                        # Assume odd punches are IN, even punches are OUT
                        for i, punch in enumerate(sorted_punches):
                            punch_time = datetime.datetime.strptime(punch['punch_time'], '%Y-%m-%d %H:%M:%S')
                            if i % 2 == 0:  # Even index (0, 2, 4...) = IN
                                check_ins.append(punch_time)
                            else:  # Odd index (1, 3, 5...) = OUT
                                check_outs.append(punch_time)

                        print("Printing check in array")
                        print(check_ins)
                        print("Printing checkout array")
                        print(check_outs)

                        check_in_time = check_ins[0] if check_ins else None
                        # Determine attendance status
                        status = self.determine_attendance_status(employee, attendance_date, check_in_time) if check_in_time else 'absent'

                        check_out_time = None
                        if check_in_time:
                            # Determine the final checkout time
                            if len(check_outs) > 0:
                                check_out_time = check_outs[-1]  # Use the last checkout
                            else:
                                # No checkout punches found - handle missing checkout
                                today = datetime.datetime.now().date()
                                current_time = timezone.now()
                                
                                if attendance_date == today:
                                    # Today's attendance - employee hasn't checked out yet
                                    if current_time.time() < employee_shift_end.time():
                                        # Still within shift - leave check_out_time as None for live calculation
                                        check_out_time = None
                                    else:
                                        # Past shift end - assume they left at shift end
                                        check_out_time = employee_shift_end
                                else:
                                    # Past date - assume they forgot to checkout, set to shift end
                                    check_out_time = employee_shift_end

                        total_working_minutes = 0
                        work_sessions = []

                        # Calculate work sessions only if we're not doing live calculation
                        if check_out_time is not None:
                            # Process all check-in/check-out pairs
                            for i in range(len(check_ins)):
                                session_in = check_ins[i]
                                session_out = None
                                
                                # Find corresponding OUT punch
                                if i < len(check_outs):
                                    session_out = check_outs[i]
                                else:
                                    # No matching checkout for this check-in
                                    if i == len(check_ins) - 1:  # This is the last check-in
                                        session_out = check_out_time  # Use the final checkout time we determined
                                    else:
                                        # This shouldn't happen in normal cases, but handle it gracefully
                                        continue
                                
                                if session_out and session_out > session_in:
                                    session_minutes = int((session_out - session_in).total_seconds() / 60)
                                    if session_minutes >= 5:
                                        total_working_minutes += session_minutes
                                        work_sessions.append({
                                            'in': session_in,
                                            'out': session_out,
                                            'minutes': session_minutes
                                        })

                        working_hours = 0
                        overtime_hours = 0
                        break_minutes = 0

                        # Handle live calculation for today when no checkout
                        if check_out_time is None and attendance_date == datetime.datetime.now().date():
                            # Employee is still working - calculate live hours with no overtime
                            current_time = timezone.now()
                            if current_time > check_in_time:
                                working_hours = (current_time - check_in_time).total_seconds() / 3600
                                overtime_hours = 0  # No overtime for live calculation
                                
                                work_sessions = [{
                                    'in': check_in_time,
                                    'out': current_time,
                                    'minutes': int((current_time - check_in_time).total_seconds() / 60)
                                }]
                        elif total_working_minutes > 0:
                            # Normal calculation when we have checkout time
                            try:
                                if work_schedule and work_schedule.workshift:
                                    work_shift = work_schedule.workshift
                                    
                                    # Calculate standard shift duration
                                    shift_start = datetime.datetime.combine(attendance_date, work_shift.start_time)
                                    shift_end = datetime.datetime.combine(attendance_date, work_shift.end_time)
                                    
                                    # Handle night shifts
                                    if work_shift.is_night_shift and work_shift.end_time <= work_shift.start_time:
                                        shift_end = shift_end + datetime.timedelta(days=1)
                                    
                                    # Standard work minutes (excluding scheduled break)
                                    standard_shift_duration = (shift_end - shift_start).total_seconds() / 60
                                    standard_work_minutes = int(standard_shift_duration - work_shift.break_duration_minutes)
                                    standard_work_hours = standard_work_minutes / 60
                                    
                                    # Calculate break time taken (time between sessions)
                                    if len(work_sessions) > 1:
                                        for i in range(len(work_sessions) - 1):
                                            break_start = work_sessions[i]['out']
                                            break_end = work_sessions[i + 1]['in']
                                            break_minutes += int((break_end - break_start).total_seconds() / 60)
                                    
                                    # Working hours
                                    working_hours = total_working_minutes / 60

                                    tolerance = 0.5
                                    if working_hours > 0:
                                        if abs(working_hours - (standard_work_hours/2)) <= tolerance:
                                            status = "half day"
                                    
                                    # Overtime calculation (only if not live calculation)
                                    if check_out_time is not None:
                                        overtime_minutes = max(0, total_working_minutes - standard_work_minutes)
                                        overtime_hours = overtime_minutes / 60
                                    else:
                                        overtime_hours = 0  # No overtime for live calculation
                                        
                                else:
                                    # No work schedule found
                                    working_hours = total_working_minutes / 60
                                    self.logger.warning(f"No work schedule found for employee {emp_code} on {attendance_date}")
                                    
                            except Exception as e:
                                working_hours = total_working_minutes / 60
                                self.logger.error(f"Error calculating work hours for {emp_code}: {str(e)}")

                        # Build session details for notes
                        session_details = []
                        for session in work_sessions:
                            if check_out_time is None and attendance_date == datetime.datetime.now().date() and session == work_sessions[-1]:
                                # Live session - show as ongoing
                                session_details.append(f"{session['in'].strftime('%H:%M')}-ongoing")
                            else:
                                session_details.append(f"{session['in'].strftime('%H:%M')}-{session['out'].strftime('%H:%M')}")

                        notes = f"Auto-imported from BioTime. Sessions: {', '.join(session_details) if session_details else 'None'}. "
                        notes += f"Total punches: {len(sorted_punches)} (IN: {len(check_ins)}, OUT: {len(check_outs)}). "

                        if check_out_time is None and attendance_date == datetime.datetime.now().date():
                            notes += f"Still working (live calculation)"
                        elif len(check_outs) == 0:
                            notes += f"Missing checkout - assumed shift end"
                        else:
                            notes += f"Break time: {break_minutes} minutes"

                        print(notes)

                    else:
                        # NON-STRICT ATTENDANCE MODE - Simple first IN, last OUT logic
                        
                        punches = []
                        for i, punch in enumerate(sorted_punches):
                            punch_time = datetime.datetime.strptime(punch['punch_time'], '%Y-%m-%d %H:%M:%S')
                            punches.append(punch_time)

                        check_in_time = punches[0] if len(punches) > 0 else None
                        # Determine attendance status
                        status = self.determine_attendance_status(employee, attendance_date, check_in_time) if check_in_time else 'absent'

                        check_out_time = None
                        total_working_minutes = 0
                        working_hours = 0
                        overtime_hours = 0
                        notes = ''
                        
                        if check_in_time:
                            # Determine if we have a valid checkout
                            if len(punches) > 1 and punches[0] != punches[-1]:
                                check_out_time = punches[-1]
                            else:
                                check_out_time = None
                            
                            # Handle missing checkout time
                            if check_out_time is None:
                                today = datetime.datetime.now().date()
                                current_time = timezone.now()
                                
                                if attendance_date == today:
                                    # Today's attendance - employee hasn't checked out yet
                                    if current_time.time() < employee_shift_end.time():
                                        # Still within shift - calculate hours up to now, no overtime
                                        working_hours = (current_time - check_in_time).total_seconds() / 3600
                                        overtime_hours = 0
                                        # Don't set check_out_time - they're still working
                                    else:
                                        # Past shift end - assume they left at shift end
                                        check_out_time = employee_shift_end
                                else:
                                    # Past date - assume they forgot to checkout, set to shift end
                                    check_out_time = employee_shift_end
                            
                            # Calculate total working time if we have checkout time
                            if check_out_time:
                                total_working_minutes = int((check_out_time - check_in_time).total_seconds() / 60)
                                
                                if total_working_minutes > 0:
                                    try:
                                        if work_schedule and work_schedule.workshift:
                                            work_shift = work_schedule.workshift
                                            
                                            # Calculate standard shift duration
                                            shift_start = datetime.datetime.combine(attendance_date, work_shift.start_time)
                                            shift_end = datetime.datetime.combine(attendance_date, work_shift.end_time)
                                            
                                            # Handle night shifts
                                            if work_shift.is_night_shift and work_shift.end_time <= work_shift.start_time:
                                                shift_end = shift_end + datetime.timedelta(days=1)
                                            
                                            # Standard work minutes (excluding scheduled break)
                                            standard_shift_duration = (shift_end - shift_start).total_seconds() / 60
                                            standard_work_minutes = int(standard_shift_duration - work_shift.break_duration_minutes)
                                            standard_work_hours = standard_work_minutes / 60
                                            
                                            working_hours = total_working_minutes / 60

                                            tolerance = 0.5
                                            if working_hours > 0:
                                                if abs(working_hours - (standard_work_hours/2)) <= tolerance:
                                                    status = "half day"
                                            
                                            # Calculate overtime (only if they actually checked out or it's a past date)
                                            if attendance_date != datetime.datetime.now().date() or check_out_time:
                                                overtime_minutes = max(0, total_working_minutes - standard_work_minutes)
                                                overtime_hours = overtime_minutes / 60
                                            else:
                                                # Still working today - no overtime calculation
                                                overtime_hours = 0
                                                
                                        else:
                                            # No work schedule found
                                            working_hours = total_working_minutes / 60
                                            self.logger.warning(f"No work schedule found for employee {emp_code} on {attendance_date}")
                                            
                                    except Exception as e:
                                        working_hours = total_working_minutes / 60
                                        self.logger.error(f"Error calculating work hours for {emp_code}: {str(e)}")

                            # Build notes
                            notes = f"Auto-imported from BioTime. "
                            notes += f"Total punches: {len(sorted_punches)} (IN: {check_in_time}, OUT: {check_out_time or 'Still working' if attendance_date == datetime.datetime.now().date() else 'Missing - assumed shift end'}). "
                            print(notes)

                    # Create or update attendance record
                    attendance_record, created = AttendanceRecord.objects.update_or_create(
                        employee=employee,
                        date=attendance_date,
                        defaults={
                            'check_in_time': check_in_time,
                            'check_out_time': check_out_time,
                            'status': status,
                            'check_in_method': 'biometric',
                            'check_out_method': 'biometric' if check_out_time else None,
                            'check_in_location': sorted_punches[0].get('area_alias', 'Unknown') if sorted_punches else 'Unknown',
                            'check_out_location': sorted_punches[-1].get('area_alias', 'Unknown') if len(sorted_punches) > 1 else 'Unknown',
                            'is_regularized': False,
                            'workhours': working_hours,
                            'overtime_hours': overtime_hours,
                            'notes': notes
                        }
                    )
                    attendance_record_serilizer = AttendanceRecordSerializer(attendance_record).data
                    processed_count += 1
                    self.logger.info(f"{'Created' if created else 'Updated'} attendance for {emp_code}")

                except Exception as e:
                    self.logger.error(f"Error processing attendance for {emp_code}: {str(e)}")
                    errors.append({
                        'employee_id': emp_code,
                        'error': str(e)
                    })
                    error_count += 1
        
        return {
            'processed_count': processed_count,
            'error_count': error_count,
            'errors': errors,
            'attendance_record_serilizer':attendance_record_serilizer
        }
    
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
        """
        Find employee by employee code - handles both numeric IDs and full formatted IDs.
        
        Args:
            emp_code: Can be either:
                    - Just numeric: "123", "001"
                    - Full format: "ABC-NYC-001", "ABCNYC123", etc.
        
        Returns:
            EmployeeBasicInformation instance or None
        """
        from employee.models import EmployeeBasicInformation
        import re
        
        # STEP 1: Try direct lookup first (in case it's already a full employee ID)
        try:
            employee = EmployeeBasicInformation.objects.get(
                employee_id=emp_code,
                employee_company=self.company
            )
            return employee
        except EmployeeBasicInformation.DoesNotExist:
            #looking up with companyprefix and ID only
            try:
                employee = EmployeeBasicInformation.objects.get(
                employee_id=f"{self.company.employee_id_prefix}{emp_code}",
                employee_company=self.company
                )
                return employee
            except EmployeeBasicInformation.DoesNotExist:
                pass
        
        # STEP 2: Check if it's just a number (no letters/prefixes)
        if re.match(r'^\d+$', emp_code):
            # It's just a number - try to build full ID using settings
            try:
                id_settings = self.company.employee_id_settings
                if id_settings and id_settings.is_active:
                    return self._find_with_id_settings(emp_code, id_settings)
            except:
                pass
            
            # Fallback to old method for numeric IDs
            return self._find_employee_fallback(emp_code)
        
        # STEP 3: It contains letters/prefixes but wasn't found directly
        # Try to extract the numeric part and rebuild using settings
        numbers = re.findall(r'\d+', emp_code)
        if numbers:
            # Try with the extracted number
            extracted_number = numbers[-1]  # Usually the last/longest number
            try:
                id_settings = self.company.employee_id_settings
                if id_settings and id_settings.is_active:
                    found_employee = self._find_with_id_settings(extracted_number, id_settings)
                    if found_employee:
                        return found_employee
            except:
                pass
        
        # STEP 4: Final fallback - try old prefix method with original emp_code
        return self._find_employee_fallback(emp_code)

    def _find_with_id_settings(self, numeric_id: str, id_settings):
        """Find employee using EmployeeIDCreationSettings"""
        from employee.models import EmployeeBasicInformation
        from business_company.models import CompanyLocation, CompanyDepartment
        
        # Get possible locations and departments
        locations = list(CompanyLocation.objects.filter(company=self.company))
        departments = list(CompanyDepartment.objects.filter(company=self.company))
        
        # Add None for cases where prefixes aren't used
        if not id_settings.use_location_prefix:
            locations = [None]
        if not id_settings.use_department_prefix:
            departments = [None]
        
        # Try all combinations
        for location in locations:
            for department in departments:
                full_id = self._build_full_employee_id(id_settings, numeric_id, location, department)
                try:
                    return EmployeeBasicInformation.objects.get(
                        employee_id=full_id,
                        employee_company=self.company
                    )
                except EmployeeBasicInformation.DoesNotExist:
                    continue
        
        return None

    def _build_full_employee_id(self, id_settings, numeric_id: str, location=None, department=None):
        """Build full employee ID using settings"""
        company_prefix = id_settings.get_company_prefix()
        location_prefix = id_settings.get_location_prefix(location)
        department_prefix = id_settings.get_department_prefix(department)
        
        # Format numeric part according to settings
        formatted_number = id_settings.format_number(int(numeric_id))
        
        # Apply format template
        try:
            return id_settings.id_format.format(
                company_prefix=company_prefix,
                location_prefix=location_prefix,
                department_prefix=department_prefix,
                id_number=formatted_number
            )
        except (KeyError, ValueError):
            # Fallback: simple concatenation
            parts = [p for p in [company_prefix, location_prefix, department_prefix, formatted_number] if p]
            separator = id_settings.separator or ''
            return separator.join(parts)

    def _find_employee_fallback(self, emp_code: str):
        """Fallback to old prefix method - handles both numeric and full IDs"""
        from employee.models import EmployeeBasicInformation
        import re
        
        # If it's just numbers, try with old company prefix
        if re.match(r'^\d+$', emp_code):
            if hasattr(self.company, 'employee_id_prefix') and self.company.employee_id_prefix:
                full_id = f"{self.company.employee_id_prefix}{emp_code}"
                try:
                    return EmployeeBasicInformation.objects.get(
                        employee_id=full_id,
                        employee_company=self.company
                    )
                except EmployeeBasicInformation.DoesNotExist:
                    pass
        
        # Try the emp_code as-is (works for both numeric and full IDs)
        try:
            return EmployeeBasicInformation.objects.get(
                employee_id=emp_code,
                employee_company=self.company
            )
        except EmployeeBasicInformation.DoesNotExist:
            pass
        
        return None