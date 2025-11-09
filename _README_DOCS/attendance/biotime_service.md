# BioTime Service Documentation

## Overview

The `BiotimeService` class provides comprehensive integration with the BioTime biometric attendance system API. It handles authentication, data retrieval, attendance processing, and automatic overtime calculation for employee attendance management.

## Table of Contents

- [Class Overview](#class-overview)
- [Configuration](#configuration)
- [Core Methods](#core-methods)
- [Attendance Processing](#attendance-processing)
- [Work Shift Logic](#work-shift-logic)
- [Overtime Management](#overtime-management)
- [Error Handling](#error-handling)
- [Usage Examples](#usage-examples)

---

## Class Overview

**Class Name:** `BiotimeService`

**Location:** `attendance/biotime_service.py`

**Purpose:** Integrate with BioTime API to fetch, process, and manage employee attendance records with support for various shift types, overtime calculation, and regularization.

---

## Configuration

### Initialization

```python
service = BiotimeService(company_id)
```

**Parameters:**
- `company_id` (int/str): The company ID for which to process attendance

**Configured Attributes:**
- `company`: Company instance
- `bio_time`: BioTime configuration for the company
- `attendance_settings`: Attendance settings for the company
- `base_url`: BioTime API base URL
- `username`: BioTime API username
- `password`: BioTime API password
- `token`: Authentication token (set after authentication)
- `headers`: HTTP headers for API requests

---

## Core Methods

### 1. Authentication

#### `authenticate()`

Authenticates with the BioTime API and retrieves an access token.

**Returns:**
- `bool`: `True` if authentication successful, `False` otherwise

**Usage:**
```python
if service.authenticate():
    print("Authentication successful")
else:
    print("Authentication failed")
```

**Process:**
1. Sends POST request to BioTime auth endpoint
2. Extracts token from response
3. Updates headers with authorization token
4. Logs authentication status

---

### 2. Data Retrieval

#### `get_attendance_records(start_time, end_time, page_size=100, page=1, terminal_alias=None)`

Fetches attendance records from BioTime API with pagination support.

**Parameters:**
- `start_time` (str): Start datetime in format `YYYY-MM-DD HH:MM:SS`
- `end_time` (str): End datetime in format `YYYY-MM-DD HH:MM:SS`
- `page_size` (int): Number of records per page (default: 100)
- `page` (int): Page number (default: 1)
- `terminal_alias` (str, optional): Specific terminal to fetch from

**Returns:**
- `tuple`: `(records_list, has_next_page)`
  - `records_list` (list): List of attendance record dictionaries
  - `has_next_page` (bool): Whether more pages are available

**Features:**
- Automatic retry with exponential backoff (up to 3 attempts)
- Handles 204 No Content responses
- Logs detailed information about fetched records

**Usage:**
```python
records, has_next = service.get_attendance_records(
    start_time="2025-11-01 00:00:00",
    end_time="2025-11-01 23:59:59",
    page_size=100,
    page=1
)
```

---

#### `fetch_all_records(date, page_size=100)`

Fetches all attendance records for a specific date with automatic pagination and shift-aware time range selection.

**Parameters:**
- `date` (str): Date in format `YYYY-MM-DD`
- `page_size` (int): Records per page (default: 100)

**Returns:**
- `list`: Deduplicated list of attendance records

**Smart Features:**
- **Shift-Aware Fetching:**
  - Standard shifts: Fetches 00:00:00 to 23:59:59
  - Night shifts: Extends to next day 12:00:00
  - 24-hour shifts: Extends to next day 23:59:59
- **Automatic Pagination:** Continues fetching until all pages retrieved
- **Terminal Fallback:** Tries specific terminals if few records found
- **Deduplication:** Removes duplicate records based on `emp_code` and `punch_time`

**Usage:**
```python
all_records = service.fetch_all_records(date="2025-11-01")
print(f"Fetched {len(all_records)} unique records")
```

---

## Attendance Processing

### 3. Main Processing Method

#### `process_employee_attendance(biotime_records, date, company_id=None, strict_attendance=False, location=None)`

Processes BioTime records and creates/updates attendance records with sophisticated shift logic.

**Parameters:**
- `biotime_records` (list): List of raw BioTime punch records
- `date` (str): Attendance date in format `YYYY-MM-DD`
- `company_id` (str, optional): Filter by specific company
- `strict_attendance` (bool): Enable strict mode with session tracking for every punch in and punch out
- `location` (str, optional): Filter by employee location

**Returns:**
- `dict`: Processing results containing:
  ```python
  {
      'processed_count': int,
      'error_count': int,
      'errors': list,
      'attendance_record_serilizer': dict
  }
  ```

**Processing Modes:**

#### **Strict Attendance Mode** (`strict_attendance=True`)

Tracks multiple check-in/check-out sessions throughout the day.

**Features:**
- Session-based tracking (IN-OUT pairs)
- Duplicate punch filtering (minimum 60-second gap)
- Smart pairing logic:
  - Pairs check-ins with checkouts between consecutive check-ins
  - Uses last available checkout for final check-in
  - Handles live sessions (still working)
- Break time calculation between sessions
- Detailed session notes

**Session Pairing Algorithm:**
```python
# For each check-in (except last):
#   Find checkouts between this and next check-in
#   Use latest valid checkout
# For last check-in:
#   Find checkouts after this check-in
#   Use last available checkout
#   If none: use current time (if today) or assumed end
```

**Example Output:**
```
Sessions: 09:00-12:30, 13:30-18:00
Total punches: 4 (IN: 2, OUT: 2)
Break time: 60 minutes
```

---

#### **Non-Strict Attendance Mode** (`strict_attendance=False`)

Simple first-IN, last-OUT logic.

**Features:**
- Uses first punch as check-in
- Uses last punch as check-out (if valid)
- Automatic break time deduction
- Simpler processing, better for standard shifts

**Validation:**
- Minimum 5-minute gap between first and last punch
- Filters punches within shift time window
- Night shift and 24-hour shift awareness

**Example Output:**
```
Total punches: 6 (IN: 09:00:00 AM, OUT: 06:00:00 PM)
Shift Starts - 2025-11-01 09:00 AM, Shift Ends - 2025-11-01 06:00 PM
ALL punches: ['09:00:00 AM', '12:30:00 PM', '01:00:00 PM', '06:00:00 PM']
```

---

### 4. Status Determination

#### `determine_attendance_status_with_shift(employee, date, check_in_time, shift_start_datetime, grace_time, is_holiday, workshift=None)`

Determines attendance status based on shift rules and check-in time.

**Parameters:**
- `employee`: Employee instance
- `date`: Attendance date
- `check_in_time`: Check-in datetime
- `shift_start_datetime`: Expected shift start
- `grace_time`: Grace period end time
- `is_holiday`: Whether date is a holiday
- `workshift`: WorkShift instance (optional)

**Returns:**
- `str`: Status value from:
  - `'present'`: Checked in within grace period or flexible hours
  - `'late'`: Checked in after grace period
  - `'absent'`: No check-in
  - `'holiday'`: Holiday
  - `'on leave'`: On approved leave

**Logic:**
```python
if is_holiday:
    return 'holiday'
if not check_in_time:
    return 'absent'
if check_in_time <= grace_time:
    return 'present'
if workshift.flexible_hours:
    return 'present'
else:
    return 'late'
```

---

### 5. Missing Checkout Handling

#### `determine_missing_checkout_time(attendance_date, current_date, current_time, shift_end_datetime, check_in_time)`

Intelligently handles cases where employees forget to check out.

**Parameters:**
- `attendance_date`: Date of attendance
- `current_date`: Today's date
- `current_time`: Current datetime
- `shift_end_datetime`: Expected shift end
- `check_in_time`: Actual check-in time

**Returns:**
- `tuple`: `(checkout_time, make_workhour_zero)`
  - `checkout_time` (datetime/None): Determined checkout time
  - `make_workhour_zero` (bool): Whether to zero out work hours

**Logic:**
```python
if attendance_date == current_date:
    if current_time < shift_end_time:
        return None, False  # Still working
    else:
        return shift_end_datetime, True  # Assume left at shift end
else:
    return shift_end_datetime, True  # Past date, assume shift end
```

---

### 6. Late Minutes Calculation

#### `calculate_late_minutes(employee, check_in_time, attendance_date)`

Calculates how many minutes late an employee is beyond the workshift grace period.

**Parameters:**
- `employee`: Employee instance
- `check_in_time`: Check-in datetime
- `attendance_date`: Date of attendance

**Returns:**
- `int`: Number of late minutes (0 if not late)

**Process:**
1. Retrieves employee's work schedule for the date
2. Gets workshift grace period
3. Calculates grace end time
4. Returns minutes past grace period (if any)

**Special Handling:**
- **24-hour shifts:** Validates check-in within 24-hour window
- **Night shifts:** Accounts for shifts crossing midnight
- **Standard shifts:** Direct calculation from grace period

**Usage:**
```python
late_minutes = service.calculate_late_minutes(
    employee=employee,
    check_in_time=check_in_time,
    attendance_date=attendance_date
)
# Returns: 15 (if 15 minutes late)
```

---

## Work Shift Logic

### 7. Work Hours Calculation

#### `calculate_work_hours_with_shift(employee, check_out_time, total_working_minutes, work_sessions, shift_start_datetime, shift_end_datetime, break_duration_minutes, attendance_date, current_date, is_holiday=False)`

Calculates working hours and overtime with shift-aware logic.

**Parameters:**
- `employee`: Employee instance
- `check_out_time`: Checkout datetime (or None)
- `total_working_minutes`: Total minutes worked
- `work_sessions`: List of session dictionaries (strict mode)
- `shift_start_datetime`: Shift start
- `shift_end_datetime`: Shift end
- `break_duration_minutes`: Scheduled break duration
- `attendance_date`: Date of attendance
- `current_date`: Today's date
- `is_holiday`: Whether it's a holiday

**Returns:**
- `tuple`: `(working_hours, overtime_hours, break_minutes)`

**Calculation Logic:**

**Non-Holiday:**
```python
# Calculate break time
if work_sessions (strict mode):
    break_minutes = sum of gaps between sessions
else:
    break_minutes = scheduled break (if total time > break)

# Net working hours
net_working_minutes = total_working_minutes - break_minutes
working_hours = net_working_minutes / 60

# Overtime (if enabled and checkout exists)
if checkout > shift_end:
    overtime_hours = (checkout - shift_end) / 3600
```

**Holiday:**
```python
working_hours = total_working_minutes / 60
break_minutes = 0
if overtime_enabled:
    overtime_hours = total_working_minutes / 60
```

**Features:**
- Automatic break detection between sessions
- Holiday overtime calculation
- Live calculation exclusion
- Overtime record creation
- 24-hour shift support

---

### Shift Type Support

#### **Standard Shift**
- Start and end times are different
- Example: 09:00 AM - 06:00 PM
- Fetch window: 00:00:00 - 23:59:59 on attendance date

#### **Night Shift**
- `is_night_shift = True`
- Crosses midnight
- Example: 10:00 PM - 06:00 AM
- Fetch window: Extended to next day 12:00:00 PM
- Shift end adjusted: `shift_end_datetime + 1 day`

#### **24-Hour Shift**
- `start_time == end_time`
- Example: 09:00 AM - 09:00 AM (next day)
- Fetch window: Extended to next day 23:59:59
- Shift duration: 24 hours from start time
- Accepts punches within 24-hour window

---

## Overtime Management

### 8. Overtime Record Creation

#### `create_overtime_record(employee, overtime_hours, attendance_date, pay_period, overtime_name=None, overtime_code=None)`

Creates or updates overtime records for employees.

**Parameters:**
- `employee`: Employee instance
- `overtime_hours`: Hours of overtime worked
- `attendance_date`: Date of overtime
- `pay_period`: PayPeriod instance
- `overtime_name` (optional): Custom overtime type name
- `overtime_code` (optional): Custom overtime type code

**Defaults:**
- `overtime_name`: "Non-Paid Overtime"
- `overtime_code`: "NP-OT"

**Process:**
1. Gets or creates OvertimeType
2. Uses transaction with select_for_update for race condition handling
3. Updates existing record or creates new one
4. Sets hourly_rate to 0 (non-paid by default)
5. Notifies users with overtime approval permissions

**Features:**
- Automatic overtime type management
- Race condition protection
- Approval workflow integration
- Notification system integration

**Usage:**
```python
service.create_overtime_record(
    employee=employee,
    overtime_hours=2.5,
    attendance_date=date.today(),
    pay_period=pay_period
)
```

---

## Error Handling

### Race Condition Protection

The service uses distributed locks (Django cache) to prevent race conditions:

```python
lock_key = f"att-processing-{employee_id}-{attendance_date}"
if not cache.add(lock_key, True, timeout=300):
    # Skip - already being processed
    continue

try:
    # Process attendance
    pass
finally:
    cache.delete(lock_key)
```

### Database Transaction Management

Uses atomic transactions with select_for_update:

```python
with transaction.atomic():
    try:
        record = AttendanceRecord.objects.select_for_update().get(...)
        # Update record
    except AttendanceRecord.DoesNotExist:
        # Create new record
        pass
```

### Retry Logic

API requests include automatic retry with exponential backoff:

```python
retry_count = 0
max_retries = 3

while retry_count < max_retries:
    try:
        # Make API request
        break
    except RequestException:
        retry_count += 1
        wait_time = 2 ** retry_count
        time.sleep(wait_time)
```

### Error Tracking

Returns detailed error information:

```python
{
    'processed_count': 150,
    'error_count': 5,
    'errors': [
        {
            'employee_id': 'EMP001',
            'error': 'Employee not found in database'
        },
        {
            'employee_id': 'EMP002',
            'error': 'Attendance Date: 2025-11-01 is locked. Cannot change now'
        }
    ]
}
```

---

## Usage Examples

### Basic Usage

#### Process Single Day Attendance

```python
from attendance.biotime_service import BiotimeService

# Initialize service
service = BiotimeService(company_id=1)

# Process attendance for a specific date
result = service.process_attendance_for_date(
    date="2025-11-01",
    company_id=1
)

if result['success']:
    print(f"Processed {result['processed_count']} records")
    print(f"Errors: {result['error_count']}")
else:
    print(f"Error: {result['error']}")
```

#### Process with Location Filter

```python
# Process attendance for specific location
result = service.process_attendance_for_date(
    date="2025-11-01",
    company_id=1,
    location="Head Office"
)
```

### Advanced Usage

#### Custom Date Range Processing

```python
from datetime import datetime, timedelta

# Process last 7 days
start_date = datetime.now() - timedelta(days=7)
for i in range(7):
    current_date = (start_date + timedelta(days=i)).strftime('%Y-%m-%d')
    result = service.process_attendance_for_date(date=current_date)
    print(f"{current_date}: {result['processed_count']} processed")
```

#### Fetch Raw Records

```python
# Fetch raw BioTime records without processing
records = service.fetch_all_records(date="2025-11-01", page_size=200)

# Process manually
for record in records:
    emp_code = record.get('emp_code')
    punch_time = record.get('punch_time')
    print(f"Employee {emp_code} punched at {punch_time}")
```

#### Strict Mode Processing

```python
# Initialize with company
service = BiotimeService(company_id=1)

# Fetch records
biotime_records = service.fetch_all_records("2025-11-01")

# Process with strict attendance (session tracking)
result = service.process_employee_attendance(
    biotime_records=biotime_records,
    date="2025-11-01",
    company_id=1,
    strict_attendance=True  # Enable session tracking
)

print(f"Sessions tracked for {result['processed_count']} employees")
```

---

## Integration Points

### Models Used

- **AttendanceRecord**: Stores processed attendance data
- **AttendanceSettings**: Configuration for attendance processing
- **WorkShift**: Shift definitions and rules
- **BioTime**: API connection configuration
- **EmployeeBasicInformation**: Employee details
- **EmployeeWorkSchedule**: Employee shift assignments
- **LeaveRequest**: Leave management
- **OvertimeRecord**: Overtime tracking
- **OvertimeType**: Overtime type definitions
- **PayPeriod**: Payroll period management
- **Holiday**: Holiday calendar
- **Company**: Organization details

### External Services

- **BioTime API**: Biometric device data source
- **Django Cache**: Distributed locking
- **Notification Service**: User notifications
- **Permission Service**: Access control

---

## Configuration Requirements

### Environment Settings

Required in `settings.py`:

```python
# BioTime Configuration (stored in BioTime model per company)
# - bio_time_base_url
# - bio_time_auth_url
# - bio_time_transaction_url
# - bio_time_username
# - bio_time_password
# - terminals (list)

# Attendance Settings (stored in AttendanceSettings model per company)
# - time_zone
# - strict_attendance
# - overtime_enabled

# Cache Backend (for distributed locks)
CACHES = {
    'default': {
        'BACKEND': 'django.core.cache.backends.redis.RedisCache',
        'LOCATION': 'redis://127.0.0.1:6379/1',
    }
}
```

### Database Requirements

- PostgreSQL recommended for robust transaction handling
- Proper indexes on:
  - `employee_id` and `date` in AttendanceRecord
  - `employee`, `effective_from`, `effective_to` in EmployeeWorkSchedule
  - `company` and `punch_time` in raw BioTime data

---

## Best Practices

### Performance Optimization

1. **Batch Processing**: Process multiple employees in single transaction
2. **Pagination**: Use appropriate page_size (100-200 records)
3. **Caching**: Leverage distributed locks to prevent duplicate processing
4. **Indexing**: Ensure database indexes on frequently queried fields

### Data Integrity

1. **Atomic Transactions**: Always use database transactions
2. **Lock Records**: Use select_for_update for updates
3. **Validation**: Validate employee existence and schedule before processing
4. **Deduplication**: Remove duplicate punches before processing

### Error Handling

1. **Logging**: Comprehensive logging at all stages
2. **Error Collection**: Track and return detailed errors
3. **Graceful Degradation**: Continue processing other employees on individual errors
4. **Retry Logic**: Implement retry for transient failures

### Monitoring

1. **Log Review**: Regularly review logs for patterns
2. **Error Rates**: Monitor error_count vs processed_count ratio
3. **Processing Time**: Track time taken for date processing
4. **API Health**: Monitor BioTime API response times

---

## Troubleshooting

### Common Issues

#### Issue: Authentication Failed
**Solution:**
- Verify BioTime credentials in BioTime model
- Check network connectivity to BioTime API
- Verify API endpoint URLs

#### Issue: No Records Retrieved
**Solution:**
- Check date format (YYYY-MM-DD)
- Verify terminal aliases in BioTime configuration
- Check if employees have punched on that date
- Review BioTime API pagination settings

#### Issue: Incorrect Working Hours
**Solution:**
- Verify WorkShift configuration (start_time, end_time, break_duration)
- Check if shift type is correctly set (is_night_shift, 24-hour)
- Review AttendanceSettings.strict_attendance setting
- Validate punch times are within shift window

#### Issue: Race Condition Errors
**Solution:**
- Ensure Redis/cache backend is running
- Increase cache timeout if needed
- Check for multiple concurrent processes

#### Issue: Missing Overtime Records
**Solution:**
- Verify AttendanceSettings.overtime_enabled is True
- Ensure PayPeriod is OPEN for the date
- Check if checkout time exceeds shift end time
- Review overtime calculation in logs

---

## API Response Examples

### BioTime API Response

```json
{
    "count": 1250,
    "next": "https://biotime.example.com/api/transactions/?page=2",
    "previous": null,
    "data": [
        {
            "emp_code": "EMP001",
            "punch_time": "2025-11-01 09:15:00",
            "punch_state": 0,
            "area_alias": "Main Gate",
            "terminal_alias": "HO-Terminal-1"
        },
        {
            "emp_code": "EMP001",
            "punch_time": "2025-11-01 18:05:00",
            "punch_state": 1,
            "area_alias": "Main Gate",
            "terminal_alias": "HO-Terminal-1"
        }
    ]
}
```

### Service Response

```json
{
    "success": true,
    "date": "2025-11-01",
    "total_biotime_records": 1250,
    "unique_employees": 450,
    "processed_count": 445,
    "error_count": 5,
    "errors": [
        {
            "employee_id": "EMP999",
            "error": "Employee not found in database"
        }
    ],
    "attendance_record_serilizer": {
        "id": 12345,
        "employee": "EMP001",
        "date": "2025-11-01",
        "check_in_time": "2025-11-01T09:15:00Z",
        "check_out_time": "2025-11-01T18:05:00Z",
        "status": "present",
        "workhours": 8.0,
        "overtime_hours": 0.08,
        "late_minutes": 0
    }
}
```

---

## Version History

| Version | Date | Changes |
|---------|------|---------|
| 1.0 | 2025-11-01 | Initial implementation with basic features |
| 1.5 | 2025-11-05 | Added strict attendance mode with session tracking |
| 2.0 | 2025-11-09 | Enhanced shift support (night shift, 24-hour shift) |

---

## Support

For issues or questions regarding the BioTime Service:

1. Check logs in Django admin or log files
2. Review this documentation
3. Contact the development team
4. File an issue in the project repository

---

**Last Updated:** November 9, 2025