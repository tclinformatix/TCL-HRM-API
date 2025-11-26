# Payroll Record ViewSet Documentation

## Overview
ViewSet for managing individual payroll records with CRUD operations, bulk updates from Excel, and comprehensive export functionality with hierarchical data structure.

## Endpoints

## Base URL: `api/service_payroll/payroll-records/`

### 1. GET /fetch-all/

**Purpose:** Fetch all payroll records with optional filtering by payroll run or employee.

**Required Permissions:** 
- `payroll-record-management` (view)
- `payroll-run-management` (view)

**Query Parameters:**
- `payroll_run_id`: Filter by payroll run ID (optional)
- `employee_id`: Filter by employee ID (optional)

**Returns:**
```json
[
  {
    "id": "integer",
    "payroll_run": "object",
    "employee": "object",
    "base_salary": "decimal",
    "gross_salary": "decimal",
    "total_allowances": "decimal",
    "total_deductions": "decimal",
    "net_salary": "decimal",
    "status": "string",
    "line_items": ["array"],
    "created_at": "datetime"
  }
]
```

**Error Responses:**
- `500 INTERNAL_SERVER_ERROR`: Failed to fetch payroll records

**Notes:**
- Results filtered by user's accessible companies
- Ordered by employee_id
- Includes related payroll run and employee information
- Prefetches line items for performance

---

### 2. GET /<int:pk>/fetch-payroll-record/

**Purpose:** Fetch a single payroll record with complete details including all line items.

**Required Permissions:** 
- `payroll-record-management` (view)

**URL Parameters:**
- `pk`: Payroll Record ID (integer)

**Returns:**
```json
{
  "id": "integer",
  "payroll_run": "object",
  "employee": "object",
  "base_salary": "decimal",
  "gross_salary": "decimal",
  "total_allowances": "decimal",
  "allowances": "object",
  "bonuses": "object",
  "overtime": "object",
  "overtime_hours": "decimal",
  "total_deductions": "decimal",
  "regular_deductions": "object",
  "tax_deductions": "object",
  "loan_deductions": "object",
  "advance_deductions": "object",
  "attendance_deductions": "object",
  "outstanding_deductions": "object",
  "outstanding_deductions_for_current_month": "object",
  "net_salary": "decimal",
  "total_days_in_the_month": "integer",
  "total_working_days": "integer",
  "days_worked": "integer",
  "days_present": "integer",
  "days_absent": "integer",
  "days_on_leave": "integer",
  "days_late": "integer",
  "days_half_day": "integer",
  "weekly_holidays": "integer",
  "special_holidays": "integer",
  "remarks": "string",
  "line_items": ["array of line items"]
}
```

**Error Responses:**
- `404 NOT_FOUND`: Payroll record not found

---

### 3. PUT /update/

**Purpose:** Update multiple payroll records with recalculations (bulk update via API).

**Required Permissions:** 
- `payroll-run-management` (update)

**Body (application/json):**
```json
{
  "payroll_records": [
    {
      "id": "integer (required)",
      "allowances": "object (optional)",
      "bonuses": "object (optional)",
      "overtime": "object (optional)",
      "regular_deductions": "object (optional)",
      "tax_deductions": "object (optional)",
      "loan_deductions": "object (optional)",
      "advance_deductions": "object (optional)",
      "attendance_deductions": "object (optional)",
      "outstanding_deductions_for_current_month": "object (optional)",
      "total_working_days": "integer (optional)",
      "days_present": "integer (optional)",
      "days_absent": "integer (optional)",
      "days_late": "integer (optional)",
      "days_half_day": "integer (optional)",
      "remarks": "string (optional)"
    }
  ]
}
```

**Returns:**
```json
[
  {
    "id": "integer",
    "employee": "object",
    "gross_salary": "decimal",
    "total_deductions": "decimal",
    "net_salary": "decimal",
    "updated_at": "datetime"
  }
]
```

**Validation:**
- Cannot update payroll records with status 'APPROVED' or 'PAID'
- Validates calculation: Gross - Deductions = Net Salary
- Recalculates payroll run totals after updates

**Error Responses:**
- `400 BAD_REQUEST`: Payroll already approved/paid, validation errors, or calculation mismatches
- `500 INTERNAL_SERVER_ERROR`: Update failed

**Notes:**
- Transaction is atomic
- Uses PayrollUtils.update_payroll_record_calculation for each record
- Automatically recalculates payroll run totals
- Returns details of failed updates if any occur
- Validates net salary calculation accuracy

---

### 4. POST /bulk-update/

**Purpose:** Bulk update payroll records from Excel file upload.

**Required Permissions:** 
- `payroll-run-management` (update)

**Body (multipart/form-data):**
- `file`: Excel file (.xlsx or .xls, required)

**Excel File Requirements:**
- Must contain column: `Payroll Record ID (!Do Not Delete This Column!)`
- Can update: allowances, deductions, bonuses, overtime, attendance fields, remarks
- Cannot update: read-only calculated fields (Gross Pay, Net Wages, Total Deductions, etc.)

**Returns:**
```json
{
  "total_rows": "integer",
  "successful": "integer",
  "failed": "integer",
  "errors": ["array of error messages"],
  "updated_records": [
    {
      "payroll_record_id": "integer",
      "employee_id": "string",
      "employee_name": "string",
      "updated_fields": [
        {
          "field": "string",
          "old_value": "any",
          "new_value": "any"
        }
      ]
    }
  ]
}
```

**Validation:**
- Validates Excel file format
- Checks payroll record status (cannot update PAID or APPROVED)
- Validates attendance: Present + Late + Half-day = Total Working Days
- Validates numeric values for financial fields
- Skips read-only columns automatically

**Error Responses:**
- `400 BAD_REQUEST`: No file provided, invalid file format, invalid Excel data, or payroll already paid/approved
- `500 INTERNAL_SERVER_ERROR`: Processing failed

**Notes:**
- Transaction is atomic
- Automatically maps columns to appropriate categories (allowances, deductions, etc.)
- Uses column category cache for performance
- Tracks all field changes with old/new values
- Ignores read-only fields (calculated totals, employee info, etc.)
- Handles dynamic columns from different payroll structures
- Logs each update action individually

---

### 5. GET /export-template/

**Purpose:** Export payroll records in Excel format with hierarchical structure and dynamic columns.

**Required Permissions:** 
- `payroll-run-management` (update)

**Query Parameters:**
- `type`: Export format - 'excel', 'csv', or 'pdf' (default: 'excel', currently only excel supported)
- `company`: Company ID (optional)
- `locations`: Comma-separated location IDs (optional)
- `payroll_run`: Payroll run ID (optional)
- `employee_id`: Employee ID (optional)
- `start_date`: Filter from date (YYYY-MM-DD, optional)
- `end_date`: Filter to date (YYYY-MM-DD, optional)

**Returns:**
Excel file download with hierarchical structure including:

**Column Groups:**
1. **General Information**: S/N, Employee ID, Name, Designation, Joining Date
2. **Base Salary**: Gross Salary
3. **Attendance**: Total Days, Work Days, Present, Half Day, Late, Absent, Holiday, Overtime Hours (if enabled)
4. **Leave**: Dynamic leave type columns + Total Leave
5. **Allowances/Benefits**: Dynamic allowance columns + Total Benefits
6. **Gross Pay**: Calculated gross
7. **Attendance Deductions**: Dynamic attendance deduction columns
8. **Total Income**: Gross minus attendance deductions
9. **Other Deductions**: Dynamic deduction columns (regular, tax, loan, advance)
10. **Paid Outstanding**: Dynamic paid outstanding columns
11. **Adjust**: Sum of paid outstanding
12. **Total Deductions**: Sum of all deductions
13. **Net Wages**: Final net salary
14. **Outstanding This Month**: Dynamic outstanding columns + Total Outstanding
15. **Remarks**: Comments/notes
16. **Payroll Record ID**: Hidden identifier (must not be deleted)

**Error Responses:**
- `400 BAD_REQUEST`: Invalid format or date format
- `403 FORBIDDEN`: No access to specified company/location
- `404 NOT_FOUND`: Company, location, payroll run, employee, or no records found
- `500 INTERNAL_SERVER_ERROR`: Export failed

**Notes:**
- Dynamically includes/excludes columns based on payroll settings (overtime, bonuses, loans, advances, tax)
- Collects all unique column names across all records
- Exports with proper formatting for Excel import
- Includes leave data from leave requests
- Calculates totals and subtotals
- Generated filename: `Payroll_{run_name}_hierarchical_export_{timestamp}.xlsx`
- File is ready for bulk update after editing
- Logs export action with filter details

---

## Additional Notes

### Data Structure:
- Payroll records contain multiple JSON fields for different categories:
  - `allowances`: Base allowances and benefits
  - `bonuses`: Performance bonuses
  - `overtime`: Overtime payments
  - `regular_deductions`: Standard deductions
  - `tax_deductions`: Tax-related deductions
  - `loan_deductions`: Loan repayments
  - `advance_deductions`: Salary advance deductions
  - `attendance_deductions`: Attendance-based deductions
  - `outstanding_deductions`: Previously unpaid amounts
  - `outstanding_deductions_for_current_month`: Current month outstanding

### Calculation Flow:
1. Base Salary (from salary structure)
2. + Total Allowances (allowances + bonuses + overtime)
3. = Gross Salary
4. - Attendance Deductions
5. = Total Income
6. - Other Deductions (regular + tax + loan + advance)
7. + Paid Outstanding (adjustments)
8. = Net Salary
9. Track Outstanding for next month

### Status Restrictions:
- **DRAFT**: Can update freely
- **CALCULATED**: Can update freely
- **FINALIZED**: Can update freely
- **APPROVED**: Cannot update (read-only)
- **PAID**: Cannot update (read-only)

### Excel Import/Export Features:
- Dynamic columns adapt to each company's structure
- Preserves all custom allowances and deductions
- Supports bulk editing in Excel
- Validates data integrity on import
- Tracks all changes for audit
- Color coding in export (if implemented)
- Protection of calculated fields