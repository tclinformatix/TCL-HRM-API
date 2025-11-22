# Celery Beat Schedule Management Documentation

## Overview
Manages Celery Beat periodic tasks for automated attendance processing, late checks, auto-locking, and daily reports.

---

## Core Functions

### 1. setup_attendance_schedules()
Sets up Celery Beat schedules for all companies with biometric tracking.

**Behavior:**
- Iterates through all companies with attendance settings
- Only processes companies with 'biometric' in tracking_methods
- Calls `setup_company_attendance_schedule()` for each

**Returns:** `True/False`

---

### 2. setup_company_attendance_schedule(attendance_settings, workshift)
Creates periodic tasks for a specific company's workshift.

**Parameters:**
- `attendance_settings`: Company attendance configuration
- `workshift`: Workshift to schedule

**Creates 3 Types of Tasks:**

#### a. Start-of-Day Attendance Processing
- Runs at: `shift_start_time + grace_period_minutes`
- Task: `process_company_attendance`
- Name format: `{workshift_pk}_attendance_{company_id}_{day_name}`

#### b. End-of-Day Attendance Processing
- Runs at: `23:59`
- Task: `process_company_attendance`
- Name format: `{workshift_pk}_end_of_the_day_attendance_{company_id}_{day_name}`

#### c. Night Shift Processing (if applicable)
- Runs at: `11:59 AM` next day
- Task: `process_company_attendance`
- Name format: `{workshift_pk}_end_of_the_day_attendance_night_shift_{company_id}_{day_name}`
- Passes previous day's date as argument

**Additional Setup:**
- Calls `setup_late_check_for_shift()` if `repeat_late_schedule > 0`

---

### 3. setup_late_check_for_shift(company, workshift, working_days)
Creates recurring late arrival check tasks.

**Calculation:**
- First check: `shift_start + grace_period + 30 minutes`
- Repeat every: `repeat_late_schedule` hours
- Until: `shift_end_time`

**Task Details:**
- Task: `process_company_attendance`
- Name format: `{workshift_pk}_late_check_{company_id}_{workshift_id}_{day_name}_{count}`

---

### 4. update_company_attendance_schedule(company_id, workshift_id)
Updates attendance schedules when settings or workshift changes.

**Process:**
1. Deletes old tasks:
   - `{workshift_id}_attendance_{company_id}_*`
   - `{workshift_id}_late_check_{company_id}_*`
2. Recreates schedules if biometric tracking enabled

**Returns:** `True/False`

---

### 5. disable_company_attendance_schedule(company_id, workshift_id)
Disables and deletes all attendance-related tasks for a workshift.

**Deletes:**
- Attendance tasks
- Late check tasks
- End-of-day tasks

**Returns:** `True/False`

---

### 6. setup_auto_lock_schedule(attendance_settings)
Creates monthly auto-lock task.

**Schedule:**
- Runs at: `2:00 AM` on specified day of month
- Task: `auto_lock_attendance`
- Name format: `auto_lock_{company_id}`

**Requirements:**
- `auto_lock_enabled` must be `True`
- `lock_day_of_month` specifies the day (1-31)

---

### 7. update_company_auto_lock_schedule(company_id)
Updates auto-lock schedule for a company.

**Process:**
1. Deletes old `auto_lock_{company_id}` task
2. Recreates if `auto_lock_enabled` is `True`

**Returns:** `True/False`

---

### 8. disable_company_auto_lock_schedule(company_id)
Disables auto-lock for a company.

**Returns:** `True/False`

---

### 9. create_daily_report_schedule()
Creates global daily report generation task.

**Schedule:**
- Runs at: `6:00 PM` daily
- Task: `generate_all_companies_daily_report`
- Name: `daily_attendance_report_all_companies`

---

### 10. cleanup_orphaned_schedules()
Removes unused CrontabSchedule entries.

**Finds and deletes:**
- CrontabSchedules not referenced by any PeriodicTask

**Returns:** `count` of deleted schedules

---

## Helper Functions

### get_weekday_number(day_name)
Converts day name to crontab day number.

**Mapping:**
```
Sunday: 0, Monday: 1, Tuesday: 2, Wednesday: 3
Thursday: 4, Friday: 5, Saturday: 6
```

---

## Task Naming Conventions

| Task Type | Format |
|-----------|--------|
| Attendance | `{workshift_pk}_attendance_{company_id}_{day_name}` |
| Late Check | `{workshift_pk}_late_check_{company_id}_{workshift_id}_{day_name}_{count}` |
| End of Day | `{workshift_pk}_end_of_the_day_attendance_{company_id}_{day_name}` |
| Night Shift | `{workshift_pk}_end_of_the_day_attendance_night_shift_{company_id}_{day_name}` |
| Auto Lock | `auto_lock_{company_id}` |
| Daily Report | `daily_attendance_report_all_companies` |

---

## Dependencies
- `django_celery_beat.models`: PeriodicTask, CrontabSchedule
- `attendance.models`: AttendanceSettings, WorkShift
- `attendance.tasks`: Celery task implementations

---

## Logging
All functions log operations using Python's logging module at INFO and ERROR levels.