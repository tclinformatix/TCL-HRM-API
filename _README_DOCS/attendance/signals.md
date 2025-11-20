# Attendance Signals Documentation

## Overview
Django signals for automatic Celery Beat schedule management when attendance settings or work shifts change.

## Signals

### 1. attendance_settings_saved
**Trigger:** After AttendanceSettings model is saved (create or update)

**Parameters:**
- `instance`: AttendanceSettings object
- `created`: Boolean (True if new record)

**Process:**
- Logs creation or update action
- Updates company auto-lock schedule via `update_company_auto_lock_schedule()`

**Purpose:** Sync auto-lock task schedules when settings change

---

### 2. attendance_settings_deleted
**Trigger:** After AttendanceSettings model is deleted

**Parameters:**
- `instance`: Deleted AttendanceSettings object

**Process:**
- Disables auto-lock schedule for company
- Gets all work shifts for company
- Disables attendance schedule for each work shift

**Purpose:** Clean up all related schedules when settings removed

---

### 3. workshift_saved
**Trigger:** After WorkShift model is saved (create or update)

**Parameters:**
- `instance`: WorkShift object
- `created`: Boolean (True if new record)

**Process:**
- Logs creation or update action
- Iterates through all companies assigned to workshift
- Updates attendance schedule for each company

**Purpose:** Sync attendance processing schedules when shift times change

---

### 4. workshift_deleted
**Trigger:** After WorkShift model is deleted

**Parameters:**
- `instance`: Deleted WorkShift object

**Process:**
- Logs deletion action
- Iterates through associated companies
- Disables attendance schedule for each company

**Purpose:** Remove obsolete schedules when shift deleted

---

### 5. workshift_company_changed
**Trigger:** After ManyToMany relationship changes between WorkShift and Company

**Parameters:**
- `instance`: WorkShift object
- `action`: Type of M2M change (post_add/post_remove/post_clear)
- `pk_set`: Set of company IDs affected

**Actions Handled:**

#### post_add
- Companies added to workshift
- Updates attendance schedule for each added company

#### post_remove
- Companies removed from workshift
- Disables attendance schedule for each removed company

#### post_clear
- All companies cleared from workshift
- Logs action (cleanup handled automatically)

**Purpose:** Sync schedules when workshift-company associations change

---

## Key Functions Called

### update_company_attendance_schedule(company_id, workshift_id)
Updates Celery Beat schedule for company's workshift attendance processing

### disable_company_attendance_schedule(company_id, workshift_id)
Removes Celery Beat schedule for company's workshift attendance processing

### update_company_auto_lock_schedule(company_id)
Updates Celery Beat schedule for company's auto-lock task

### disable_company_auto_lock_schedule(company_id)
Removes Celery Beat schedule for company's auto-lock task

---

## Signal Flow Examples

### Example 1: Creating New WorkShift
1. WorkShift saved → `workshift_saved` triggered
2. For each assigned company → updates attendance schedule

### Example 2: Deleting AttendanceSettings
1. AttendanceSettings deleted → `attendance_settings_deleted` triggered
2. Disables auto-lock schedule
3. Gets all company workshifts
4. Disables attendance schedule for each workshift

### Example 3: Adding Company to WorkShift
1. M2M relationship changed → `workshift_company_changed` triggered
2. Action is 'post_add'
3. For each company in pk_set → updates attendance schedule