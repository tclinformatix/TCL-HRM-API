# Employee Attendance Record ViewSet Documentation

## Overview
ViewSet for managing and retrieving employee attendance records with personal attendance tracking, summary statistics, and multi-format report downloads (Excel, CSV, PDF).

## Endpoints

## Base URL: api/attendance/employees/

### 1. GET /my-attendance/
**Purpose:** Retrieve attendance records for the currently logged-in employee with summary statistics.

**Query Parameters:**
- `period`: Time period for records (required)
  - Values: `daily`, `weekly`, `monthly`, `yearly`
- `date`: Reference date in YYYY-MM-DD format (optional, defaults to today)

**Authentication:**
- Requires authenticated user
- User must have linked employee profile
- Requires 'my-attendance-report' permission with 'view' action

**Process:**
1. Validates user authentication
2. Retrieves employee profile from logged-in user
3. Validates employee profile exists and is linked
4. Fetches company attendance settings for week start day
5. Calculates date range based on period and reference date
6. Filters attendance records for employee within date range
7. Generates summary statistics
8. Returns employee info, period details, summary, and attendance records

**Date Range Calculation:**
- **Daily**: Single day (reference date)
- **Weekly**: 7-day period starting from configured week start day (e.g., Saturday = 5)
- **Monthly**: First day to last day of the month
- **Yearly**: January 1 to December 31

**Summary Statistics:**
- `total_days`: Total attendance records
- `present_days`: Count of present status
- `absent_days`: Count of absent status
- `late_days`: Count of late status
- `half_days`: Count of half day status
- `leave_days`: Count of on leave status
- `total_work_hours`: Sum of all work hours
- `total_overtime_hours`: Sum of all overtime hours
- `average_work_hours`: Average work hours per record
- `regularized_days`: Count of regularized records

**Returns:**
```json
{
  "employee": {
    "employee_id": "EMP001",
    "name": "John Michael Doe",
    "department": "Engineering",
    "designation": "Software Developer"
  },
  "period": {
    "type": "weekly",
    "start_date": "2024-11-18",
    "end_date": "2024-11-24",
    "reference_date": "2024-11-20"
  },
  "summary": {
    "total_days": 5,
    "present_days": 4,
    "absent_days": 0,
    "late_days": 1,
    "half_days": 0,
    "leave_days": 0,
    "total_work_hours": 38.5,
    "total_overtime_hours": 2.0,
    "average_work_hours": 7.7,
    "regularized_days": 1
  },
  "records": [
    {
      "id": 123,
      "date": "2024-11-18",
      "status": "present",
      "check_in_time": "09:00:00",
      "check_out_time": "18:00:00",
      "check_in_location": "Main Office",
      "check_out_location": "Main Office",
      "workhours": 8.0,
      "overtime_hours": 0.0,
      "check_in_method": "biometric",
      "check_out_method": "biometric",
      "is_regularized": false,
      "notes": ""
    }
  ]
}
```

**Error Responses:**
- `401 UNAUTHORIZED`: User not authenticated
- `403 FORBIDDEN`: No employee profile linked to user account
- `404 NOT_FOUND`: Employee record not found
- `400 BAD_REQUEST`: Missing or invalid period parameter
- `500 INTERNAL_SERVER_ERROR`: Unexpected error occurred

---

### 2. GET /attendance-report-download/
**Purpose:** Download attendance report in Excel, CSV, or PDF format with comprehensive employee and attendance data.

**Query Parameters:**
- `period`: Time period for report (required)
  - Values: `daily`, `weekly`, `monthly`, `yearly`
- `date`: Reference date in YYYY-MM-DD format (optional, defaults to today)
- `file_format`: Export format (required)
  - Values: `excel`, `csv`, `pdf`

**Authentication:**
- Requires authenticated user
- User must have linked employee profile
- Requires 'my-attendance-report' permission with 'view' action

**Process:**
1. Validates user authentication and employee profile
2. Validates required parameters (period and file_format)
3. Fetches company attendance settings
4. Calculates date range based on period
5. Retrieves attendance records for employee
6. Generates summary statistics
7. Creates filename: `Attendance_Report_{employee_id}_{period}_{start_date}_to_{end_date}`
8. Generates file in requested format

**Excel Format (.xlsx):**
- **Multiple Sheets:**
  - **Summary Sheet**: Summary statistics in single row
  - **Employee Info Sheet**: Employee details, period info, generation timestamp
  - **Attendance Records Sheet**: Detailed attendance records with columns:
    - Date, Status, Check In Time, Check Out Time
    - Check In Location, Check Out Location
    - Work Hours, Overtime Hours
    - Check In Method, Check Out Method
    - Regularized (Yes/No), Notes
- **Features:**
  - Uses xlsxwriter engine
  - Human-readable status and method labels (converts codes to display names)
  - Formatted dates and times
  - Zero values displayed for null hours

**CSV Format (.csv):**
- **Single File Structure:**
  - **Section 1**: Employee Information (8 rows)
  - **Section 2**: Summary Statistics (key-value pairs)
  - **Section 3**: Attendance Records (tabular format)
- **Features:**
  - Comma-separated values
  - Header rows for each section
  - Human-readable labels
  - Empty rows between sections

**PDF Format (.pdf):**
- **A4 Page Size**
- **Content Sections:**
  - **Title**: "Attendance Report - {Period}" (centered, large font)
  - **Employee Information Table**: 
    - Grey header column
    - Beige data column
    - Includes: ID, Name, Department, Designation, Period, Generation timestamp
  - **Summary Table**:
    - Grey header row
    - Beige data rows
    - All metrics from summary statistics
  - **Attendance Records Table**:
    - Condensed format with 6 columns
    - Grey header row
    - Includes: Date, Status, Check In, Check Out, Work Hrs, OT Hrs
- **Features:**
  - Uses ReportLab library
  - Professional table styling with borders
  - Automatic page breaks
  - Formatted timestamps (HH:MM format)

**Returns:**
- **Excel**: `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`
- **CSV**: `text/csv`
- **PDF**: `application/pdf`
- **Content-Disposition**: `attachment; filename="{filename}.{extension}"`

**Error Responses:**
- `401 UNAUTHORIZED`: User not authenticated
- `403 FORBIDDEN`: No employee profile linked to user account
- `404 NOT_FOUND`: Employee record not found
- `400 BAD_REQUEST`: Missing period parameter or invalid file_format parameter
- `500 INTERNAL_SERVER_ERROR`: Error generating report

---

## Helper Methods

### get_employee_from_user()
**Purpose:** Retrieve employee record linked to the authenticated user's profile.

**Returns:** 
- `EmployeeBasicInformation` object if found
- `None` if user not authenticated, no profile linked, or error occurs

**Error Handling:**
- Catches AttributeError for missing employee_profile
- Logs exceptions for debugging

---

### get_date_range(period, reference_date, start_weekday)
**Purpose:** Calculate start and end dates based on period type.

**Parameters:**
- `period`: Period type string (daily, weekly, monthly, yearly)
- `reference_date`: Base date for calculation (default: today)
- `start_weekday`: Week start day (0=Monday, 5=Saturday, 6=Sunday)

**Returns:** 
- `tuple`: (start_date, end_date)

**Logic:**
- **Daily**: Returns same date for start and end
- **Weekly**: Calculates week based on start_weekday offset
- **Monthly**: First day to last day of month (handles year transitions)
- **Yearly**: January 1 to December 31

**Raises:** 
- `ValidationError` if period is invalid

---

### get_attendance_summary(records)
**Purpose:** Generate comprehensive statistics from attendance records list.

**Parameters:**
- `records`: List/QuerySet of AttendanceRecord objects

**Returns:** Dictionary with summary statistics (see Summary Statistics above)

**Calculation Logic:**
- Counts records by status using dictionary accumulation
- Sums work hours and overtime hours (converts to float)
- Counts regularized records
- Handles empty record sets (returns zeros)
- Rounds decimal values to 2 places

---

### _generate_excel_report(records, summary, employee, period, start_date, end_date, filename)
**Purpose:** Create Excel file with multiple sheets containing attendance data.

**Uses:** pandas, xlsxwriter

**Returns:** HttpResponse with Excel file

---

### _generate_csv_report(records, summary, employee, period, start_date, end_date, filename)
**Purpose:** Create CSV file with sectioned attendance data.

**Uses:** Python csv module

**Returns:** HttpResponse with CSV file

---

### _generate_pdf_report(records, summary, employee, period, start_date, end_date, filename)
**Purpose:** Create professionally formatted PDF report.

**Uses:** ReportLab (SimpleDocTemplate, Table, Paragraph, Spacer)

**Returns:** HttpResponse with PDF file

---

## Data Models

### AttendanceRecord
**Fields:**
- employee (ForeignKey to EmployeeBasicInformation)
- date (DateField)
- status (CharField with choices: present, absent, late, half day, on leave)
- check_in_time, check_out_time (TimeField)
- check_in_location, check_out_location (CharField)
- workhours, overtime_hours (DecimalField/FloatField)
- check_in_method, check_out_method (CharField with choices)
- is_regularized (BooleanField)
- notes (TextField)

**Choices:**
- ATTENDANCE_STATUS: Status display mappings
- ATTENDANCE_METHOD_CHOICES: Method display mappings

### AttendanceSettings
**Fields:**
- company (ForeignKey)
- week_start_date (IntegerField: 0-6 representing Monday-Sunday)

---

## Permissions
- Requires authentication (IsAuthenticated)
- Requires 'my-attendance-report' permission with 'view' action
- User must have linked employee profile via OneToOneField relationship

---

## Notes
- Records are ordered by date (descending for API, ascending for reports)
- Week start day is configurable per company via AttendanceSettings
- Status and method codes are converted to human-readable labels in reports
- Empty record sets return zero values for all summary statistics
- PDF reports use condensed format for space efficiency
- Excel reports use multiple sheets for better data organization
- All date formats use YYYY-MM-DD standard
- Time formats use HH:MM:SS (API/Excel/CSV) or HH:MM (PDF)
- Filenames include employee ID, period, and date range for easy identification