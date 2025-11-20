# Attendance Record ViewSet API Documentation



## Overview
RESTful API endpoints for managing employee attendance records with manual and automated tracking capabilities.

## Base Configuration
- **Permission Classes**: `IsAuthenticated`
- **Model**: `AttendanceRecord`
- **Serializer**: `AttendanceRecordSerializer`

---

## Endpoints

## Base URl: api/service_attendance/attendance-records/

### 1. List by Date
**GET** `/list-by-date/`

**Required Permissions**: `record-attendance` OR `attendance-regularization-request` (view)

**Query Parameters**:
- `date` (required): YYYY-MM-DD
- `company_id` (required)
- `employee_id` (optional)
- `department_id` (optional)
- `status` (optional)
- `location_id` (optional)

**Returns**: Attendance records for specified date with filters, holiday info, and summary statistics

---

### 2. List Employees
**GET** `/list-employees/`

**Required Permissions**: `manual-attendance` (view)

**Query Parameters**:
- `company_id` (required)
- `location_id` (required)
- `department_id` (optional)
- `date` (required): YYYY-MM-DD

**Returns**: Active employees list with attendance records and holiday status for specified date

---

### 3. Check Attendance Lock Status
**GET** `/check-lock-attendance/`

**Required Permissions**: `record-attendance` (administer)

**Query Parameters**:
- `company_id` (required)
- `start_date` (required): YYYY-MM-DD
- `end_date` (required): YYYY-MM-DD

**Returns**: Lock status for specified date range

---

### 4. Lock Attendance
**POST** `/lock-attendance/`

**Required Permissions**: `record-attendance` (administer)

**Body Parameters**:
- `company_id` (required)
- `start_date` (required): YYYY-MM-DD
- `end_date` (required): YYYY-MM-DD

**Returns**: Number of records locked

---

### 5. Unlock Attendance
**POST** `/unlock-attendance/`

**Required Permissions**: `record-attendance` (administer)

**Body Parameters**:
- `company_id` (required)
- `start_date` (required): YYYY-MM-DD
- `end_date` (required): YYYY-MM-DD

**Returns**: Number of records unlocked

---

### 6. Create Manual Attendance
**POST** `/create-manual-attendance/`

**Required Permissions**: `manual-attendance` (create)

**Body Parameters**:
- `date` (required): YYYY-MM-DD
- `company_id` (required)
- `location_id` (required)
- `department_id` (optional)
- `employees` (required): Array of employee attendance data

**Returns**: Created records with success/error details per employee

---

### 7. Edit Manual Attendance
**PATCH** `/edit-manual-attendance/`

**Required Permissions**: `manual-attendance` (update)

**Body Parameters**:
- `employee_id` (required)
- `date` (required): YYYY-MM-DD
- `check_in_time` (optional): HH:MM:SS
- `check_out_time` (optional): HH:MM:SS
- `status` (optional)
- `notes` (optional)

**Returns**: Updated attendance record with changes summary

---

### 8. Sync from BioTime
**POST** `/sync-biotime/`

**Required Permissions**: `record-attendance` (update)

**Body Parameters**:
- `start_date` (required): YYYY-MM-DD
- `end_date` (required): YYYY-MM-DD
- `company_id` (optional)
- `location_id` (optional)

**Returns**: Sync task status message

---

### 9. Update Attendance Status
**PATCH** `/{id}/update-status/`

**Required Permissions**: `record-attendance` (update)

**Body Parameters**:
- `status` (required)
- `notes` (optional)

**Returns**: Updated attendance record

---

## Report Endpoints

### 10. Employee Monthly Report
**GET** `/employee-monthly-report/`

**Required Permissions**: `record-attendance` OR `hr-dashboard` OR `employee-list` (view/export)

**Query Parameters**:
- `employee_id` (required)
- `month` (required): YYYY-MM
- `company_id` (required)

**Returns**: Detailed monthly attendance with daily breakdown, summary statistics, and punch details (if strict attendance enabled)

---

### 11. My Monthly Report
**GET** `/my-monthly-report/`

**Required Permissions**: `analytics` (view)

**Query Parameters**:
- `month` (required): YYYY-MM

**Returns**: Current user's monthly attendance report

---

### 12. Employee Weekly Report
**GET** `/employee-weekly-report/`

**Required Permissions**: `record-attendance` OR `hr-dashboard` OR `employee-list` (view/export)

**Query Parameters**:
- `employee_id` (required)
- `date` (required): YYYY-MM-DD (end date)
- `company_id` (required)

**Returns**: 7-day attendance report ending on specified date

---

### 13. My Weekly Report
**GET** `/my-weekly-report/`

**Required Permissions**: `analytics` (view)

**Query Parameters**:
- `date` (required): YYYY-MM-DD (end date)

**Returns**: Current user's weekly attendance report

---

### 14. Employee Daily Report
**GET** `/employee-daily-report/`

**Required Permissions**: `record-attendance` OR `hr-dashboard` OR `employee-list` (view/export)

**Query Parameters**:
- `employee_id` (required)
- `date` (required): YYYY-MM-DD
- `company_id` (required)

**Returns**: Single day attendance with all punch details

---

### 15. My Daily Report
**GET** `/my-daily-report/`

**Required Permissions**: `analytics` (view)

**Query Parameters**:
- `date` (required): YYYY-MM-DD

**Returns**: Current user's daily attendance report

---

### 16. Company Daily Excel
**GET** `/company-daily-excel/`

**Required Permissions**: `record-attendance` OR `hr-dashboard` (excel_export)

**Query Parameters**:
- `date` (required): YYYY-MM-DD
- `company_id` (required)
- `location_id` (optional)
- `department_id` (optional)
- `status` (optional): Filter by attendance status

**Returns**: Excel file with all employees' daily attendance

---

### 17. Company Daily PDF
**GET** `/company-daily-pdf/`

**Required Permissions**: `record-attendance` OR `hr-dashboard` (view/export)

**Query Parameters**:
- `date` (required): YYYY-MM-DD
- `company_id` (required)
- `location_id` (optional)
- `department_id` (optional)
- `status` (optional)

**Returns**: PDF report with all employees' daily attendance

---

### 18. Company Monthly Excel
**GET** `/company-monthly-excel/`

**Required Permissions**: `record-attendance` OR `hr-dashboard` (excel_export)

**Query Parameters**:
- `date` (required): YYYY-MM-DD
- `company_id` (required)
- `location_id` (optional)
- `department_id` (optional)

**Returns**: Excel file with monthly summary for all employees

---

### 19. Company Monthly PDF
**GET** `/company-monthly-pdf/`

**Required Permissions**: `record-attendance` OR `hr-dashboard` (view/export)

**Query Parameters**:
- `date` (required): YYYY-MM-DD
- `company_id` (required)
- `location_id` (optional)
- `department_id` (optional)

**Returns**: PDF report with monthly summary for all employees

---

### 20. Employee Daily PDF
**GET** `/employee-daily-pdf/`

**Required Permissions**: `record-attendance` OR `hr-dashboard` OR `employee-list` (view/export)

**Query Parameters**:
- `employee_id` (required)
- `date` (required): YYYY-MM-DD
- `company_id` (required)

**Returns**: PDF report for employee's daily attendance

---

### 21. Employee Daily Excel
**GET** `/employee-daily-excel/`

**Required Permissions**: `record-attendance` OR `hr-dashboard` OR `employee-list` (excel_export)

**Query Parameters**:
- `employee_id` (required)
- `date` (required): YYYY-MM-DD
- `company_id` (required)

**Returns**: Excel file for employee's daily attendance

---

### 22. Employee Weekly Excel
**GET** `/employee-weekly-excel/`

**Required Permissions**: `record-attendance` OR `hr-dashboard` OR `employee-list` (excel_export)

**Query Parameters**:
- `employee_id` (required)
- `date` (required): YYYY-MM-DD
- `company_id` (required)

**Returns**: Excel file for employee's weekly attendance

---

### 23. Employee Weekly PDF
**GET** `/employee-weekly-pdf/`

**Required Permissions**: `record-attendance` OR `hr-dashboard` OR `employee-list` (view/export)

**Query Parameters**:
- `employee_id` (required)
- `date` (required): YYYY-MM-DD
- `company_id` (required)

**Returns**: PDF report for employee's weekly attendance

---

### 24. Employee Monthly PDF
**GET** `/employee-monthly-pdf/`

**Required Permissions**: `record-attendance` OR `hr-dashboard` OR `employee-list` (view/export)

**Query Parameters**:
- `employee_id` (required)
- `date` (required): YYYY-MM-DD
- `company_id` (required)

**Returns**: PDF report for employee's monthly attendance (single page layout)

---

### 25. Employee Monthly Excel
**GET** `/employee-monthly-excel/`

**Required Permissions**: `record-attendance` OR `hr-dashboard` OR `employee-list` (excel_export)

**Query Parameters**:
- `employee_id` (required)
- `date` (required): YYYY-MM-DD
- `company_id` (required)

**Returns**: Excel file for employee's monthly attendance

---

### 26. Company Custom Range Report
**GET** `/company-custom-range-report/`

**Required Permissions**: `restricted` (view)

**Query Parameters**:
- `start_date` (required): YYYY-MM-DD
- `end_date` (required): YYYY-MM-DD
- `company_id` (required)
- `location_id` (optional)
- `department_id` (optional)

**Limits**: Max 365 days range

**Returns**: JSON report with daily breakdown for all employees in date range

---

### 27. Employee Custom Range Report
**GET** `/employee-custom-range-report/`

**Required Permissions**: `restricted` (view)

**Query Parameters**:
- `employee_id` (required)
- `start_date` (required): YYYY-MM-DD
- `end_date` (required): YYYY-MM-DD
- `company_id` (required)

**Limits**: Max 365 days range

**Returns**: JSON report with daily breakdown for single employee

---

### 28. Company Custom Range Excel
**GET** `/company-custom-range-excel/`

**Required Permissions**: `record-attendance` OR `hr-dashboard` (excel_report)

**Query Parameters**:
- `start_date` (required): YYYY-MM-DD
- `end_date` (required): YYYY-MM-DD
- `company_id` (required)
- `location_id` (optional)
- `department_id` (optional)

**Limits**: Max 90 days for Excel

**Returns**: Excel file with summary and detailed sheets for all employees

---

### 29. Company Custom Range PDF
**GET** `/company-custom-range-pdf/`

**Required Permissions**: `record-attendance` OR `hr-dashboard` (view/export)

**Query Parameters**:
- `start_date` (required): YYYY-MM-DD
- `end_date` (required): YYYY-MM-DD
- `company_id` (required)
- `location_id` (optional)
- `department_id` (optional)

**Limits**: Max 60 days for PDF

**Returns**: PDF report with summary for all employees

---

### 30. Employee Custom Range Excel
**GET** `/employee-custom-range-excel/`

**Required Permissions**: `record-attendance` OR `hr-dashboard` OR `employee-list` (excel_export)

**Query Parameters**:
- `employee_id` (required)
- `start_date` (required): YYYY-MM-DD
- `end_date` (required): YYYY-MM-DD
- `company_id` (required)

**Limits**: Max 365 days

**Returns**: Excel file for employee's custom date range

---

### 31. Employee Custom Range PDF
**GET** `/employee-custom-range-pdf/`

**Required Permissions**: `record-attendance` OR `hr-dashboard` OR `employee-list` (view/export)

**Query Parameters**:
- `employee_id` (required)
- `start_date` (required): YYYY-MM-DD
- `end_date` (required): YYYY-MM-DD
- `company_id` (required)

**Limits**: Max 365 days

**Returns**: PDF report for employee's custom date range

---

### 32. Employee Bulk Attendance Report PDF
**GET** `/employee-bulk-attendance-report-pdf/`

**Required Permissions**: `record-attendance` OR `hr-dashboard` OR `employee-list` (view/export)

**Query Parameters**:
- `employee_ids` (required): Comma-separated employee IDs
- `month` (required): 1-12
- `year` (required)
- `company_id` (required)
- `location_id` (optional)

**Returns**: Single PDF with monthly reports for multiple employees

---

## Features

### Attendance Lock/Unlock
- Prevents modification of historical attendance records
- Date range based locking
- Admin-only functionality

### Manual Attendance
- Bulk creation for multiple employees
- Automatic leave balance management
- Work hours calculation
- Overtime calculation

### BioTime Integration
- Async sync via Celery tasks
- Punch data retrieval
- Strict attendance mode with detailed punch records

### Holiday & Weekend Detection
- Company-specific non-working days
- Location-specific holidays
- Recurring holiday support (weekly/monthly/yearly)

### Reports
- Support for PDF and Excel formats
- Summary statistics
- Daily breakdown
- Status color coding
- Punch details (strict mode)
- Custom date ranges
- Bulk reporting

### Audit Logging
- All actions logged to CRUDLog
- Client IP tracking
- User agent tracking
- Change tracking

### Notifications
- Auto-generated on attendance creation/update
- Deep links to user dashboard

---

## Status Types
- `present`
- `absent`
- `late`
- `half day`
- `on leave`
- `exchanged leave`
- `holiday`
- `weekend`
- `no record`

---

## Helper Methods

### `format_hours_minutes(decimal_hours)`
Converts decimal hours to "X hrs Y mints" format

### `format_attendance_notes(obj)`
Formats attendance notes including manual updates, regularizations, and punch info

### `get_week_day_number(day_name)`
Returns weekday number (0-6) for day name

### `get_company_non_working_days(company)`
Returns list of weekly non-working days for company

---

## Notes
- All dates in YYYY-MM-DD format
- All times in HH:MM:SS format
- Timezone handling via company attendance settings
- PDF reports use landscape A4 for company-wide reports
- Excel reports include multiple sheets for detailed data
- Strict attendance mode requires BioTime authentication