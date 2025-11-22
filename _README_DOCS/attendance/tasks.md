# Attendance Tasks Documentation

## Overview
Celery tasks for automated attendance processing, synchronization, and reporting.

## Tasks

### 1. sync_biotime
**Purpose:** Synchronize attendance data from Biotime device for a date range.

**Parameters:**
- `company_id`: Company identifier
- `start_date`: Start date (YYYY-MM-DD)
- `end_date`: End date (YYYY-MM-DD)
- `location_id`: Specific location (optional)
- `sync_by`: Username initiating sync

**Process:**
- Validates user location permissions
- Fetches attendance data from Biotime for each date
- Sends success/error notification to user

---

### 2. process_company_attendance
**Purpose:** Process daily attendance for a company across all locations.

**Parameters:**
- `company_id`: Company identifier
- `date`: Processing date (optional, defaults to today)

**Process:**
- Validates company and attendance settings
- Checks if date is working day
- Verifies biometric tracking is enabled
- Processes each location separately:
  - Skips if holiday for that location
  - Fetches and processes employee attendance records
- Returns results per location

**Returns:** Location-wise processing status and statistics

---

### 3. mark_absent_employees
**Purpose:** Mark employees as absent if no attendance record exists.

**Parameters:**
- `company_id`: Company identifier
- `date`: Date to mark absents (YYYY-MM-DD)

**Process:**
- Skips if date is a holiday
- Gets all active employees
- Checks for existing attendance records
- Creates absent records for employees without punches
- Only marks employees with valid work schedules

**Returns:** Count of absent employees marked

---

### 4. process_all_companies_attendance
**Purpose:** Daily batch processing for all companies with attendance settings.

**Process:**
- Finds all companies with attendance settings
- Filters companies with biometric tracking enabled
- Queues `process_company_attendance` task for each company

**Returns:** List of queued companies and task IDs

---

### 5. check_late_arrivals
**Purpose:** Identify and mark late arrivals after grace period expires.

**Parameters:**
- `company_id`: Company identifier
- `date`: Check date (optional, defaults to today)
- `workshift_id`: Specific workshift (optional)

**Process:**
- Queries present employees for the date
- Filters by workshift if specified
- Compares check-in time against grace period
- Handles 24-hour shifts differently
- Updates status to 'late' and adds notes

**Returns:** Count of late arrivals marked

---

### 6. generate_daily_attendance_report
**Purpose:** Generate comprehensive daily attendance statistics.

**Parameters:**
- `company_id`: Company identifier
- `date`: Report date (optional, defaults to today)

**Process:**
- Checks if date is a holiday
- Calculates attendance statistics:
  - Present, absent, late, half-day, on leave counts
  - Attendance rate percentage
- Generates department-wise breakdown

**Returns:** Detailed report with summary and department statistics

---

### 7. auto_lock_attendance
**Purpose:** Automatically lock attendance records based on company settings.

**Parameters:**
- `company_id`: Specific company (optional, processes all if not provided)

**Process:**
- Calls `AttendanceLock.check_and_lock_attendance()`
- Locks records based on company lock settings

**Returns:** Count of locked companies/records

---

## Utility Functions

### get_next_attendance_run_time
**Purpose:** Calculate next valid attendance processing time.

**Parameters:**
- `company_id`: Company identifier

**Process:**
- Gets company working days
- Skips holidays and non-working days
- Calculates run time based on earliest shift start + grace period
- Defaults to 9 AM if no shifts found

**Returns:** Next scheduled run datetime or None

---

## Key Dependencies
- `BiotimeService`: Biotime device integration
- `AttendanceLock`: Attendance locking mechanism
- `Holiday`: Holiday management
- `EmployeeWorkSchedule`: Employee shift assignments
- `notification_service`: User notifications

## Error Handling
All tasks include try-catch blocks with error logging and return error status in response.