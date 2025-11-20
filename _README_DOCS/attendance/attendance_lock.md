# Attendance Lock Service Documentation

## Overview
The `AttendanceLock` class manages locking and unlocking of attendance data.

When attendance is **locked**, it becomes **read-only** and cannot be edited until it is unlocked.  
The system supports:
- Automatic monthly locking
- Manual locking for any date range
- Unlocking selected periods
- Checking lock status
- Viewing a summary of locked months

---

## Table of Contents
- Class Overview
- Auto-Lock Configuration
- Core Methods
- Automatic Locking Logic
- Manual Locking & Unlocking
- Record & Period Lock Checks
- Locked Period Summary
- Usage Examples

---

## Class Overview
**Class:** `AttendanceLock`  
**File:** `attendance/services/attendance_lock.py`  

Used to:
- Auto-lock attendance based on company rules  
- Manually lock/unlock attendance  
- Check if dates are locked  
- Provide summary of locked periods  

---

## Auto-Lock Configuration

Based on fields from `AttendanceSettings`:

### `auto_lock_enabled`
- If **True** → auto-lock works  
- If **False** → system will never auto-lock  

### `lock_day_of_month`
Defines the date each month when AUTO LOCK runs.

Example:
- If today is **5th**
- And a company has `lock_day_of_month = 5`
- Then the system locks the **previous month’s** attendance  
  (e.g., running on 5 March → locks February)

### Auto-lock targets:
- Only companies with auto-lock enabled
- Only when today matches their lock day

---

## Core Methods

### 1. `check_and_lock_attendance(company_id=None)`
Runs the **auto-locking** process.

#### What it does:
- Gets all companies with auto-lock enabled  
- Checks if today is their lock day  
- Locks previous month's attendance  
- Creates lock records in `AttendanceLockRecord`  
- Avoids double-locking (checks if already locked)  

#### Parameters:
- `company_id` (optional): lock only one company

#### Returns:
- Number of companies whose attendance was locked

---

### 2. `lock_specific_period(company, start_date, end_date, locked_by=None)`
Manual lock for any date range.

#### What it does:
- Finds attendance within the date range  
- Sets `is_locked = True`  
- Creates or updates lock records  
- Marks who locked the data (`locked_by`)

#### Returns:
- Number of attendance records locked

---

### 3. `unlock_period(company, start_date, end_date)`
Manual unlock for any date range.

#### What it does:
- Finds attendance within date range  
- Sets `is_locked = False`  
- Removes lock records from `AttendanceLockRecord`

#### Returns:
- Number of records unlocked

---

### 4. `is_record_locked(attendance_record)`
Checks if a **single attendance record** is locked.

#### Returns:
- `True` → record is locked  
- `False` → record is editable  

---

### 5. `is_period_locked(company, start_date, end_date)`
Checks whether **any date** in the given period is locked.

#### What it does:
- Searches `AttendanceLockRecord`  
- If ANY locked day exists → whole period considered locked

#### Returns:
- `True` or `False`

---

## Locked Period Summary

### 6. `get_locked_periods_summary(company)`
Returns grouped lock information by **year and month**.

Each entry contains:
- Year (e.g., 2025)
- Month (1–12)
- Formatted period name (e.g., "Mar 2025")
- Total locked attendance count
- Locked at timestamp (most recent lock time)

Example output item:
- Year: 2025  
- Month: 3  
- Period Display: Mar 2025  
- Record Count: 410  
- Locked At: 2025-04-05T10:00:00Z  

---

## Usage Examples

### Auto-lock all companies
```python
AttendanceLock.check_and_lock_attendance()
