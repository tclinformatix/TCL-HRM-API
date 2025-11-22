# Attendance Lock Service Documentation

## Overview
Service class for managing attendance record locking to prevent modifications of historical data.

---

## Class: `AttendanceLock`

Static utility class for attendance lock/unlock operations using existing `AttendanceRecord` fields.

---

## Methods

### 1. `check_and_lock_attendance(company_id=None)`

**Description**: Automatically locks previous month's attendance based on company settings

**Parameters**:
- `company_id` (optional): Specific company ID to check, otherwise checks all companies

**Logic**:
1. Gets current date
2. Finds companies with `auto_lock_enabled=True` and matching `lock_day_of_month`
3. Calculates previous month (handles year rollover)
4. Locks all unlocked records for previous month
5. Updates `is_locked=True` and `locked_at=now()`

**Returns**: `int` - Count of companies that had records locked

**Used By**: Scheduled tasks/cron jobs for automatic monthly locking

---

### 2. `lock_specific_period(company, start_date, end_date, locked_by=None)`

**Description**: Manually locks attendance for a custom date range

**Parameters**:
- `company`: Company object
- `start_date`: Start date of period (date object)
- `end_date`: End date of period (date object)
- `locked_by` (optional): User who performed the lock

**Updates**:
- `is_locked=True`
- `locked_at=now()`
- `locked_by=user`

**Returns**: `int` - Number of records locked

**Used By**: Manual lock API endpoints

---

### 3. `unlock_period(company, start_date, end_date)`

**Description**: Unlocks attendance for a custom date range

**Parameters**:
- `company`: Company object
- `start_date`: Start date of period (date object)
- `end_date`: End date of period (date object)

**Updates**:
- `is_locked=False`
- `locked_at=None`
- `locked_by=None`

**Returns**: `int` - Number of records unlocked

**Used By**: Manual unlock API endpoints

---

### 4. `is_record_locked(attendance_record)`

**Description**: Checks if a single attendance record is locked

**Parameters**:
- `attendance_record`: AttendanceRecord object

**Returns**: `bool` - Lock status

**Used By**: Pre-save validation, edit operations

---

### 5. `get_locked_periods_summary(company)`

**Description**: Retrieves summary of all locked periods for a company

**Parameters**:
- `company`: Company object

**Query Logic**:
1. Groups locked records by year/month
2. Counts records per period
3. Gets first lock timestamp per period
4. Orders by most recent first

**Returns**: `list` of dictionaries containing:
```python