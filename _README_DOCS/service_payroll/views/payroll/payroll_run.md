# Payroll Run ViewSet Documentation

## Overview
ViewSet for managing payroll runs with comprehensive CRUD operations, payroll calculation, approval workflows, multiple export formats, and detailed reporting capabilities including location-wise analysis, tax reports, and comparison analytics.

---

## Base URL: `api/service_payroll/payroll-runs/`

---

### 1. GET /fetch-all/

**Purpose:** Fetch all payroll runs with optional filtering.

**Required Permissions:** 
- `analytics` (view)
- `employee-list` (view)
- `payroll-record-management` (view)
- `payroll-run-management` (view)

**Query Parameters:**
- `company_id`: Filter by company ID (optional)
- `location_id`: Filter by location ID (optional)
- `status`: Filter by payroll run status (optional)
- `month`: Month number (1-12) for filtering (optional)
- `year`: Year for filtering (optional)
- `is_approved`: Filter for approved/paid/finalized runs when used with month/year (optional, default: false)

**Returns:**
```json
[
  {
    "id": "integer",
    "company": "object",
    "run_name": "string",
    "pay_period": "object",
    "location": ["array"],
    "status": "string",
    "total_employees": "integer",
    "total_gross_pay": "decimal",
    "total_deductions": "decimal",
    "total_net_pay": "decimal",
    "include_overtime": "boolean",
    "include_bonuses": "boolean",
    "include_loans": "boolean",
    "include_advances": "boolean",
    "created_at": "datetime",
    "calculation_started_at": "datetime",
    "calculation_completed_at": "datetime",
    "finalized_at": "datetime",
    "approved_at": "datetime",
    "approved_by": "object"
  }
]
```

**Error Responses:**
- `500 INTERNAL_SERVER_ERROR`: Failed to fetch payroll runs

**Notes:**
- Results ordered by company and filtered by user's accessible companies
- When `month`, `year`, and `is_approved=true` are provided, returns only APPROVED/PAID/FINALIZED runs for that period
- Includes prefetched payroll records and locations for performance

---

### 2. GET /fetch-payroll-employees/

**Purpose:** Fetch employees included in a specific payroll run with payment status.

**Required Permissions:** 
- `payroll-run-management` (view, mark-as-pay)

**Query Parameters:**
- `id`: Payroll run ID (required)

**Returns:**
```json
{
  "employee_id_1": {
    "payroll_run": "string",
    "pay_period": "string",
    "employee_full_name": "string",
    "is_paid": "boolean"
  },
  "employee_id_2": {...}
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Payroll run ID required
- `500 INTERNAL_SERVER_ERROR`: Failed to fetch employees

**Notes:**
- Returns dictionary keyed by employee_id
- Shows payment status for each employee
- Useful for mark-as-paid operations

---

### 3. GET /fetch-employees-with-loans/

**Purpose:** Fetch all employees with active or approved loans having remaining balance.

**Required Permissions:** 
- `payroll-run-management` (generate, calculate)

**Returns:**
```json
{
  "0": {
    "employee_id": "string",
    "employee_full_name": "string",
    "employee_company_name": "string",
    "employee_designation_name": "string",
    "employee_department_name": "string",
    "employee_working_location_name": "string"
  }
}
```

**Error Responses:**
- `500 INTERNAL_SERVER_ERROR`: Failed to fetch employees with loans

**Notes:**
- Returns employees with loans in APPROVED or ACTIVE status
- Filters loans with remaining_balance > 0
- Useful for loan deduction planning in payroll runs

---

### 4. GET /<int:pk>/fetch-payroll-run/

**Purpose:** Fetch detailed information for a single payroll run.

**Required Permissions:** 
- `payroll-approval` (view)
- `payroll-run-management` (view)

**URL Parameters:**
- `pk`: Payroll Run ID (integer)

**Returns:**
```json
{
  "id": "integer",
  "company": "object",
  "run_name": "string",
  "pay_period": "object",
  "location": ["array"],
  "status": "string",
  "total_employees": "integer",
  "total_gross_pay": "decimal",
  "total_deductions": "decimal",
  "total_net_pay": "decimal",
  "include_overtime": "boolean",
  "include_bonuses": "boolean",
  "include_loans": "boolean",
  "include_advances": "boolean",
  "override_rebate_requirement": "boolean",
  "apply_rebate_for_employees": ["array"],
  "skip_loan_for_employee": "boolean",
  "skip_loan_for_employees": ["array"],
  "fiscal_start_year": "date",
  "fiscal_end_year": "date",
  "notes": "string",
  "payroll_records": ["array"],
  "created_at": "datetime",
  "approved_by": "object",
  "approved_at": "datetime"
}
```

**Error Responses:**
- `404 NOT_FOUND`: Payroll run not found

---

### 5. POST /verify/

**Purpose:** Verify payroll run parameters before creation, checking which employees have salary structures.

**Required Permissions:** 
- `payroll-run-management` (create, update)

**Body (application/json):**
```json
{
  "company_id": "integer (required)",
  "pay_period_id": "integer (required)",
  "run_name": "string (required)",
  "notes": "string (optional)",
  "location_ids": ["array (required)"]
}
```

**Returns:**
```json
{
  "successful_employees": [
    {
      "employee_id": "string",
      "employee_full_name": "string",
      "department": "string",
      "designation": "string",
      "working_location": "string"
    }
  ],
  "unsuccessful_employees": [
    {
      "employee_id": "string",
      "employee_full_name": "string",
      "department": "string",
      "designation": "string",
      "working_location": "string"
    }
  ]
}
```

**Validation:**
- Company, pay period, and locations must exist
- Checks for active salary structure assignments effective on verification date
- Considers employee_salary_location or employee_working_location
- Employees must be in Active status
- Salary assignments must be active and within effective dates

**Error Responses:**
- `400 BAD_REQUEST`: Invalid data provided
- `500 INTERNAL_SERVER_ERROR`: Verification failed

**Notes:**
- Returns two lists: employees ready for payroll vs those missing salary structures
- Helps prevent payroll calculation errors
- Logs verification attempt for audit

---

### 6. POST /create/

**Purpose:** Create a new payroll run.

**Required Permissions:** 
- `payroll-run-management` (create)

**Body (application/json):**
```json
{
  "company": "integer (required)",
  "run_name": "string (required)",
  "pay_period": "integer (required)",
  "location": ["array of integers (required)"],
  "notes": "string (optional)",
  "status": "string (default: DRAFT)"
}
```

**Returns:**
```json
{
  "id": "integer",
  "company": "object",
  "run_name": "string",
  "pay_period": "object",
  "location": ["array"],
  "status": "DRAFT",
  "created_at": "datetime"
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors
- `500 INTERNAL_SERVER_ERROR`: Failed to create

**Notes:**
- Transaction is atomic
- Sets ManyToMany location relationship
- Initial status is DRAFT
- Logs creation action for audit

---

### 7. PUT /<int:pk>/update/

**Purpose:** Update an existing payroll run (DRAFT, CALCULATED, or FINALIZED status only).

**Required Permissions:** 
- `payroll-run-management` (update)

**URL Parameters:**
- `pk`: Payroll Run ID (integer)

**Body (application/json):**
```json
{
  "run_name": "string (optional)",
  "pay_period": "integer (optional)",
  "location": ["array of integers (optional)"],
  "notes": "string (optional)"
}
```

**Returns:**
Updated payroll run object

**Validation:**
- Cannot update if status is APPROVED or PAID

**Error Responses:**
- `400 BAD_REQUEST`: Cannot update approved/paid payroll run, or validation errors
- `404 NOT_FOUND`: Payroll run not found
- `500 INTERNAL_SERVER_ERROR`: Update failed

**Notes:**
- Transaction is atomic
- Tracks changes for audit log
- Handles ManyToMany location field manually

---

### 8. DELETE /<int:pk>/delete/

**Purpose:** Delete a payroll run (DRAFT, CALCULATED, or FINALIZED status only).

**Required Permissions:** 
- `payroll-run-management` (delete)

**URL Parameters:**
- `pk`: Payroll Run ID (integer)

**Validation:**
- Cannot delete if status is APPROVED or PAID

**Error Responses:**
- `400 BAD_REQUEST`: Cannot delete approved/paid payroll run
- `404 NOT_FOUND`: Payroll run not found
- `500 INTERNAL_SERVER_ERROR`: Deletion failed

**Returns:**
- `204 NO_CONTENT`: Successfully deleted

**Notes:**
- Transaction is atomic
- Logs deletion action with payroll run data

---

### 9. POST /<int:pk>/calculate/

**Purpose:** Calculate payroll for all employees in the payroll run, including salary, allowances, deductions, loans, advances, overtime, and tax.

**Required Permissions:** 
- `payroll-run-management` (generate, calculate)

**URL Parameters:**
- `pk`: Payroll Run ID (integer)

**Body (application/json):**
```json
{
  "include_overtime": "boolean (default: true)",
  "include_bonuses": "boolean (default: true)",
  "include_loans": "boolean (default: true)",
  "include_advances": "boolean (default: true)",
  "allowance_taxable": "boolean (default: true)",
  "overtime_taxable": "boolean (default: true)",
  "bonus_taxable": "boolean (default: true)",
  "employee_ids": ["array (optional) - specific employees only"],
  "override_rebate_requirement": "boolean (default: false)",
  "apply_rebate_for_employees": ["array (optional) - employee IDs for rebate"],
  "skip_loan_for_employee": "boolean (default: false)",
  "skip_loans_for_employees": ["array (optional) - employee IDs to skip loans"]
}
```

**Returns:**
```json
{
  "message": "Payroll calculated successfully",
  "errors": ["array of error messages"],
  "total_employees": "integer",
  "total_gross_pay": "decimal",
  "total_deductions": "decimal",
  "total_net_pay": "decimal",
  "calculation_errors": ["array"]
}
```

**Calculation Process:**
1. Resets any existing loan repayments and advance recoveries for the pay period
2. Deletes existing payroll records and signatory approval layers
3. Filters employees by:
   - Active/Resigned/On Leave/Retired/Terminated status
   - Joining date <= pay period end date
   - Termination/resignation/retirement date validation
   - Location matches payroll run locations (uses employee_salary_location or employee_working_location)
4. For each employee, calculates:
   - Base salary from active salary structure
   - Allowances (taxable/non-taxable based on settings)
   - Overtime (if enabled and taxable setting applied)
   - Bonuses (if enabled and taxable setting applied)
   - Regular deductions
   - Tax deductions (if tax calculation enabled)
   - Loan deductions (if enabled and not skipped)
   - Advance deductions (if enabled)
   - Attendance deductions
   - Outstanding deductions
5. Updates payroll run totals and status to CALCULATED
6. Stores system-generated copy for comparison

**Validation:**
- Payroll run must be in DRAFT or CALCULATED status
- Employees must have active salary structure assignments

**Error Responses:**
- `400 BAD_REQUEST`: Invalid status or validation errors
- `500 INTERNAL_SERVER_ERROR`: Calculation failed (status reverts to DRAFT)

**Notes:**
- Transaction is atomic
- Sets calculation_started_at and calculation_completed_at timestamps
- Stores calculation parameters (include_overtime, include_bonuses, etc.)
- Stores fiscal year information from payroll settings
- Creates both editable and system-generated (read-only) records
- Logs calculation action with summary

---

### 10. POST /<int:pk>/finalize/

**Purpose:** Finalize payroll run and create signatory approval layers for approval workflow.

**Required Permissions:** 
- `payroll-run-management` (finalize)

**URL Parameters:**
- `pk`: Payroll Run ID (integer)

**Validation:**
- Payroll run must be in CALCULATED status
- Company must have PayrollSignatoryLayer configured

**Returns:**
```json
{
  "message": "Payroll run finalized successfully",
  "status": "FINALIZED",
  "finalized_at": "datetime"
}
```

**Process:**
1. Changes status from CALCULATED to FINALIZED
2. Creates PayrollSignatoryApprovalLayer records for each signatory layer
3. Sets all layers to 'Pending' status
4. Sends notifications to employees in the lowest signatory layer

**Error Responses:**
- `400 BAD_REQUEST`: Must be calculated before finalization, or no signatory records found
- `500 INTERNAL_SERVER_ERROR`: Finalization failed

**Notes:**
- Transaction is atomic
- Sets finalized_at timestamp
- Triggers notification workflow
- Logs finalization action

---

### 11. POST /<int:pk>/mark-paid/

**Purpose:** Mark payroll run or specific employees as paid and optionally send payslip emails.

**Required Permissions:** 
- `payroll-run-management` (mark-as-pay)

**URL Parameters:**
- `pk`: Payroll Run ID (integer)

**Body (application/json):**
```json
{
  "employee_ids": ["array (optional) - specific employees, empty = all"],
  "payment_date": "date (optional, default: today)",
  "send_emails": "boolean (default: true)"
}
```

**Returns:**
```json
{
  "message": "Payroll run marked as paid successfully",
  "payment_date": "date",
  "email_results": {
    "employee_id_1": {
      "status": "sent/failed",
      "message": "string"
    }
  }
}
```

**Validation:**
- Payroll run must be in APPROVED status

**Error Responses:**
- `400 BAD_REQUEST`: Payroll must be approved first
- `500 INTERNAL_SERVER_ERROR`: Failed to mark as paid

**Notes:**
- Transaction is atomic
- Uses PayrollUtils.mark_as_paid method
- Updates individual employee payment records
- Sends payslip emails if requested
- Returns email sending results per employee

---

### 12. GET /<int:pk>/summary/

**Purpose:** Get aggregate summary statistics for a payroll run.

**Required Permissions:** 
- `restricted` (view)

**URL Parameters:**
- `pk`: Payroll Run ID (integer)

**Returns:**
```json
{
  "total_employees": "integer",
  "total_gross_pay": "decimal",
  "total_deductions": "decimal",
  "total_net_pay": "decimal",
  "total_allowances": "decimal",
  "total_overtime": "decimal",
  "total_bonuses": "decimal",
  "total_loan_deductions": "decimal",
  "total_advance_deductions": "decimal",
  "total_tax_deductions": "decimal"
}
```

**Error Responses:**
- `404 NOT_FOUND`: Payroll run not found
- `500 INTERNAL_SERVER_ERROR`: Failed to get summary

**Notes:**
- Aggregates data from all payroll records using Django ORM Sum
- Returns 0 for null aggregations

---

### 13. POST /bulk-action/

**Purpose:** Perform bulk actions (APPROVE, FINALIZE, CANCEL) on multiple payroll runs.

**Required Permissions:** 
- `restricted` (view)

**Body (application/json):**
```json
{
  "payroll_run_ids": ["array of integers (required)"],
  "action": "string (required: APPROVE, FINALIZE, or CANCEL)",
  "notes": "string (optional)",
  "approved_by": "string (required for APPROVE - employee_id)"
}
```

**Returns:**
```json
{
  "message": "Bulk {action} completed",
  "updated_count": "integer",
  "errors": ["array of error messages"]
}
```

**Validation Rules:**
- **APPROVE**: Payroll run must be in CALCULATED status
- **FINALIZE**: Payroll run must be in APPROVED status
- **CANCEL**: Payroll run must not be in FINALIZED or PAID status

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors
- `500 INTERNAL_SERVER_ERROR`: Bulk action failed

**Notes:**
- Transaction is atomic
- Processes each payroll run individually
- Continues on individual errors, collecting error messages
- Sets appropriate timestamps (approved_at, finalized_at)
- Logs bulk action with results

---

### 14. GET /export-payroll/

**Purpose:** Export payroll run data in Excel or PDF format with comprehensive salary breakdown.

**Required Permissions:** 
- `payroll-record-management` (export, export-system-generated, excel_export)
- `payroll-run-management` (export, export-system-generated, excel_export)

**Query Parameters:**
- `type`: Export format - 'excel' or 'pdf' (default: 'excel')
- `company`: Company ID (required)
- `locations`: Comma-separated location IDs (optional)
- `payroll_run`: Payroll run ID (optional)
- `employee_id`: Specific employee ID (optional)
- `start_date`: Start date (YYYY-MM-DD, optional)
- `end_date`: End date (YYYY-MM-DD, optional)
- `system_generated`: Use system-generated records (default: false)

**Returns:**
Excel or PDF file download with columns:
- Employee information (ID, Name, Company, Location, Department, Designation)
- Pay period and payroll run details
- Base salary and allowances breakdown
- Overtime details (if enabled)
- Bonuses (if enabled)
- Tax refunds/rebates
- Gross salary
- All deduction categories (regular, tax, loan, advance, outstanding, attendance)
- Net salary
- Attendance data (working days, present, late, half-day, absent, on leave)
- Payment information (is_paid, payment_date, bank details)
- Leave categories breakdown

**PDF Additional Features:**
- Location-wise summary tables
- Deduction totals by type
- Company totals section
- Professional formatting with headers and footers

**Error Responses:**
- `400 BAD_REQUEST`: Invalid format, company required, or invalid parameters
- `403 FORBIDDEN`: Access denied to company/location
- `404 NOT_FOUND`: Company, location, payroll run, or employee not found; no records found
- `500 INTERNAL_SERVER_ERROR`: Export failed

**Notes:**
- Filters by user's accessible companies and locations
- Respects payroll settings (include_overtime, include_bonuses, include_loans, include_advances, tax_enabled)
- Calculates location-wise deduction totals
- Generated filename includes company name, payroll period, and timestamp
- Logs export attempt and success/failure

---

### 15. GET /export-main-report/

**Purpose:** Generate comprehensive disbursement report with employee-level details, salary breakdown, and line items.

**Required Permissions:** 
- `payroll-run-management` (export, export-system-generated, excel_export)

**Query Parameters:**
- `type`: Export format - 'excel' or 'pdf' (default: 'excel')
- `company`: Company ID (required)
- `locations`: Comma-separated location IDs (optional)
- `payroll_run`: Payroll run ID (optional)
- `start_date`: Start date (YYYY-MM-DD, optional)
- `end_date`: End date (YYYY-MM-DD, optional)
- `status`: Payroll run status filter (optional)
- `employee_id`: Specific employee ID (optional)
- `department`: Department ID filter (optional)
- `designation`: Designation ID filter (optional)
- `system_generated`: Use system-generated records (default: false)

**Returns:**
Excel or PDF file with:

**Employee Records Section:**
- Complete employee information
- Detailed salary breakdown with line items
- Allowances, overtime, bonuses breakdown
- All deduction categories with descriptions
- Attendance information
- Bank account details
- Payment status

**Summary Totals Section:**
- Total employees
- Total gross salary, base salary, allowances
- Total deductions by category
- Total net payable
- Attendance totals (days worked, absent, on leave)
- Overtime hours and amounts (if applicable)
- Deduction totals by specific type

**Location Analysis Section:**
- Location-wise employee counts
- Location-wise salary totals
- Location-wise deduction breakdowns

**Error Responses:**
- `400 BAD_REQUEST`: Invalid format or parameters
- `403 FORBIDDEN`: Access denied
- `404 NOT_FOUND`: Company, location, department, or no records found
- `500 INTERNAL_SERVER_ERROR`: Report generation failed

**Notes:**
- Most comprehensive report with maximum detail
- Includes line item breakdown for each employee
- Sums JSON field values (allowances, deductions, etc.)
- Groups data by location for analysis
- Respects export settings from payroll run
- Generated filename: `{Company}_Payroll_Run_Disbursement_Report_{Period}_{timestamp}`

---

### 16. GET /export-location-reports/

**Purpose:** Generate location-wise payroll summary reports showing aggregated data per location.

**Required Permissions:** 
- `payroll-run-management` (export, export-system-generated, excel_export)

**Query Parameters:**
- `type`: Export format - 'excel' or 'pdf' (default: 'excel')
- `company`: Company ID (required)
- `locations`: Comma-separated location IDs (optional - all accessible if empty)
- `payroll_run`: Payroll run ID (required for export)
- `start_date`: Start date (YYYY-MM-DD, optional)
- `end_date`: End date (YYYY-MM-DD, optional)
- `status`: Payroll run status filter (optional)
- `include_inactive_locations`: Include locations with no data (default: false)
- `system_generated`: Use system-generated records (default: false)

**Returns:**

**JSON Response (if no export format specified):**
```json
{
  "success": true,
  "metadata": {
    "company": "object",
    "filters_applied": "object",
    "generated_at": "datetime",
    "total_locations_processed": "integer"
  },
  "company_totals": {
    "total_employees": "integer",
    "total_gross_salary": "decimal",
    "total_deductions": "decimal",
    "net_payable_salary": "decimal"
  },
  "location_summaries": [
    {
      "location_id": "integer",
      "location_name": "string",
      "location_type": "string",
      "has_payroll_data": "boolean",
      "payroll_summary": {
        "total_employees": "integer",
        "total_gross_salary": "decimal",
        "total_base_salary": "decimal",
        "total_allowances": "decimal",
        "total_bonuses": "decimal (if enabled)",
        "total_overtime": "decimal (if enabled)",
        "total_deductions": "decimal",
        "total_tax_deductions": "decimal (if enabled)",
        "total_loan_deductions": "decimal (if enabled)",
        "total_advance_deductions": "decimal (if enabled)",
        "net_payable_salary": "decimal",
        "total_days_worked": "integer",
        "total_days_absent": "integer",
        "total_days_on_leave": "integer",
        "total_overtime_hours": "decimal (if enabled)",
        "total_payroll_records": "integer"
      }
    }
  ]
}
```

**Excel/PDF Export:**
- Location-wise summary table
- Allowance breakdown by location
- Deduction breakdown by location
- Company-wide totals
- Professional formatting

**Error Responses:**
- `400 BAD_REQUEST`: Company required, payroll_run required for export, invalid format, or invalid parameters
- `403 FORBIDDEN`: Access denied to company/locations
- `404 NOT_FOUND`: Company, payroll run not found, or no data found
- `500 INTERNAL_SERVER_ERROR`: Report generation failed

**Notes:**
- Aggregates JSON field values (allowances, deductions) per location
- Uses employee_salary_location or employee_working_location for grouping
- Collects all unique allowance and deduction types across locations
- Calculates distinct employee count per location
- Generated filename: `{Company}_Location_Wise_Report_{Period}_{timestamp}`
- Useful for location-based payroll cost analysis

---

### 17. GET /get-tax-report-by-location/

**Purpose:** Generate comprehensive tax deduction report grouped by location and payroll run with employee-level details.

**Required Permissions:** 
- `payroll-run-management` (export, export-system-generated, excel_export)

**Query Parameters:**
- `company`: Company ID (required)
- `locations`: Comma-separated location IDs (optional)
- `payroll_run`: Payroll run ID (optional)
- `start_date`: Start date (YYYY-MM-DD, optional)
- `end_date`: End date (YYYY-MM-DD, optional)
- `status`: Payroll run status filter (optional)
- `employee_id`: Specific employee ID (optional)
- `department`: Department ID filter (optional)
- `min_tax_amount`: Minimum tax amount threshold (optional)
- `export_format`: 'excel' or 'pdf' (default: 'excel')
- `include_zero_tax`: Include employees with zero tax (default: false)
- `system_generated`: Use system-generated records (default: false)

**Returns:**

**JSON Response:**
```json
{
  "success": true,
  "metadata": {
    "company": "object",
    "filters_applied": "object",
    "generated_at": "datetime",
    "report_type": "Tax Deduction Report by Location and Payroll Run"
  },
  "company_totals": {
    "total_employees_with_tax": "integer",
    "total_tax_deducted": "decimal",
    "total_payroll_runs": "integer",
    "total_locations": "integer",
    "total_records": "integer"
  },
  "locations": [
    {
      "location_info": {
        "id": "integer",
        "name": "string",
        "type": "string",
        "address": "string"
      },
      "payroll_runs": [
        {
          "payroll_run_info": {
            "id": "integer",
            "name": "string",
            "status": "string",
            "pay_period": "object"
          },
          "employees": [
            {
              "employee_id": "string",
              "employee_name": "string",
              "bank_name": "string",
              "account_number": "string",
              "department": "object",
              "designation": "object",
              "tax_details": {
                "total_tax_deducted": "decimal",
                "tax_breakdown": [
                  {
                    "description": "string",
                    "amount": "decimal",
                    "deduction_type": "string"
                  }
                ]
              },
              "payment_info": {
                "is_paid": "boolean",
                "payment_date": "date"
              }
            }
          ],
          "payroll_run_totals": {
            "total_employees_with_tax": "integer",
            "total_tax_deducted": "decimal",
            "total_records": "integer"
          }
        }
      ],
      "location_totals": {
        "total_employees_with_tax": "integer",
        "total_tax_deducted": "decimal",
        "total_payroll_runs": "integer",
        "total_records": "integer"
      }
    }
  ]
}
```

**Excel/PDF Export Features:**
- Hierarchical structure: Company → Location → Payroll Run → Employee
- Tax breakdown by deduction type
- Location-wise tax summaries
- Payroll run-wise tax summaries
- Company-wide tax totals
- Bank account details for each employee

**Error Responses:**
- `400 BAD_REQUEST`: Company required, invalid format, or invalid parameters
- `403 FORBIDDEN`: Access denied to company/locations
- `404 NOT_FOUND`: Company, location, payroll run, department not found, or no tax records found
- `500 INTERNAL_SERVER_ERROR`: Report generation failed

**Notes:**
- Filters records by employee_working_location
- Extracts detailed tax breakdown from line items (MONTHLY-TAX pattern)
- Groups by location, then by payroll run
- Excludes employees with zero tax unless include_zero_tax=true
- Useful for tax filing and compliance reporting
- Generated filename: `{Company}_Tax_Report_{Locations}_{timestamp}`

---

### 18. GET /compare-payroll-runs/

**Purpose:** Compare multiple payroll runs against a base run to show salary changes, employee movements, and financial trends.

**Required Permissions:** 
- `payroll-run-management` (export, export-system-generated, excel_export)

**Query Parameters:**
- `base_payroll_run`: Base payroll run ID for comparison (required)
- `comparison_runs`: Comma-separated comparison run IDs (required, at least one)
- `export_format`: 'excel' or 'pdf' (optional)
- `system_generated`: Use system-generated records (default: false)

**Returns:**

**JSON Response:**
```json
{
  "success": true,
  "metadata": {
    "company": "object",
    "analysis_parameters": "object",
    "generated_at": "datetime",
    "total_comparisons": "integer"
  },
  "export_settings": {
    "include_overtime": "boolean",
    "include_bonuses": "boolean",
    "include_loans": "boolean",
    "include_advances": "boolean",
    "tax_calculation_enabled": "boolean"
  },
  "comparison_analysis": {
    "base_run": {
      "id": "integer",
      "name": "string",
      "pay_period": "string",
      "status": "string",
      "totals": "object"
    },
    "comparisons": [
      {
        "comparison_run": {
          "id": "integer",
          "name": "string",
          "pay_period": "string",
          "status": "string",
          "totals": "object"
        },
        "changes_from_base": {
          "employee_count_change": "integer",
          "gross_salary_change": "decimal",
          "net_salary_change": "decimal",
          "gross_salary_pct_change": "decimal",
          "net_salary_pct_change": "decimal",
          "allowances_change": "decimal",
          "deductions_change": "decimal",
          "overtime_change": "decimal (if enabled)",
          "bonuses_change": "decimal (if enabled)",
          "tax_deductions_change": "decimal (if enabled)"
        },
        "employee_movements": {
          "summary": {
            "employees_left_count": "integer",
            "employees_joined_count": "integer",
            "employees_retained_count": "integer",
            "turnover_rate": "decimal",
            "employees_left_cost": "decimal",
            "employees_joined_cost": "decimal",
            "net_movement_cost_impact": "decimal"
          },
          "employees_left": [
            {
              "employee_id": "string",
              "employee_name": "string",
              "department": "string",
              "designation": "string",
              "location": "string",
              "bank_name": "string",
              "account_number": "string",
              "base_run_salary": "object",
              "salary_breakdown": "object"
            }
          ],
          "employees_joined": [
            {
              "employee_id": "string",
              "employee_name": "string",
              "department": "string",
              "designation": "string",
              "location": "string",
              "bank_name": "string",
              "account_number": "string",
              "comparison_run_salary": "object",
              "salary_breakdown": "object"
            }
          ]
        },
        "salary_changes": {
          "summary": {
            "employees_with_increases": "integer",
            "employees_with_decreases": "integer",
            "employees_no_change": "integer",
            "average_increase_amount": "decimal",
            "average_decrease_amount": "decimal",
            "total_increase_amount": "decimal",
            "total_decrease_amount": "decimal"
          },
          "employee_details": [
            {
              "employee_id": "string",
              "employee_name": "string",
              "department": "string",
              "designation": "string",
              "location": "string",
              "base_run_salary": "object",
              "comparison_run_salary": "object",
              "changes": {
                "net_salary_change": "decimal",
                "net_salary_pct_change": "decimal",
                "gross_salary_change": "decimal",
                "allowances_change": "decimal",
                "deductions_change": "decimal"
              }
            }
          ]
        }
      }
    ]
  }
}
```

**Excel/PDF Export Features:**
- Base run vs comparison run side-by-side analysis
- Employee movement analysis (left, joined, retained)
- Salary change analysis with percentage changes
- Turnover rate calculations
- Cost impact analysis
- Detailed breakdown by employee with salary components

**Comparison Methodology:**
- Base run is the reference point
- All changes shown as: FROM base TO comparison
- Employees in base but not in comparison = "left"
- Employees in comparison but not in base = "joined"
- Employees in both = "retained" (with salary change analysis)

**Error Responses:**
- `400 BAD_REQUEST`: Missing required parameters
- `403 FORBIDDEN`: Access denied to payroll runs
- `404 NOT_FOUND`: Base or comparison runs not found
- `500 INTERNAL_SERVER_ERROR`: Comparison analysis failed

**Notes:**
- Supports multiple comparison runs against single base
- Handles JSON field values properly (allowances, deductions)
- Calculates percentage changes for trends
- Analyzes both financial and headcount changes
- Generated filename: `{Company}_Payroll_Comparison_Analysis_{timestamp}`
- Useful for budget analysis and workforce cost trends

---

### 19. GET /export-payroll-doc/

**Purpose:** Export individual employee payroll statements as PDF or Excel files (admin use).

**Required Permissions:** 
- `employee-list` (export, excel_export)

**Query Parameters:**
- `month`: Month number 1-12 (required)
- `year`: Year (required)
- `company`: Company ID (required)
- `location`: Location ID (optional)
- `department`: Department ID (optional)
- `employee_id`: Specific employee ID (optional)
- `payroll_run_id`: Specific payroll run ID (optional)
- `file_format`: 'pdf' or 'excel' (default: 'pdf')

**Returns:**
- Single file: Individual payroll statement (PDF or Excel)
- Multiple employees: ZIP file containing all statements

**Statement Contents:**
- Company header with logo
- Employee information (ID, name, designation, department, bank details)
- Attendance summary (present, late, half-day, absent, leave days)
- Salary components breakdown:
  - Base salary
  - All allowances
  - Overtime (if applicable)
  - Bonuses (if applicable)
  - Tax refunds/rebates
  - Gross salary
- Deductions breakdown:
  - Regular deductions
  - Tax deductions
  - Loan deductions
  - Advance deductions
  - Attendance deductions
  - Outstanding deductions
  - Total deductions
- Net payment
- HR signature section

**PDF Features:**
- Professional A4 layout
- Company and Nexora logos
- Formatted tables with borders
- Clean typography
- Page numbering
- Auto-generated footer with timestamp

**Excel Features:**
- Structured spreadsheet format
- Color-coded headers
- Formatted currency cells
- Border styling
- Multiple sheets if needed

**Error Responses:**
- `400 BAD_REQUEST`: Missing required parameters, invalid month/year, or invalid file format
- `403 FORBIDDEN`: Access denied to company/location
- `404 NOT_FOUND`: Company, location, department, or no records found
- `500 INTERNAL_SERVER_ERROR`: Export generation failed

**Notes:**
- Filters by payroll runs with status PAID
- Can export for specific month/year or specific payroll run
- Generated filename: `payroll_statement_{employee_id}_{month}_{year}.{format}`
- ZIP filename: `payroll_statements_{company}_{month}_{year}_{format}.zip`
- Continues processing on individual errors in batch mode

---

### 20. GET /export-my-payroll-doc/

**Purpose:** Export logged-in employee's own payroll statement (employee self-service).

**Required Permissions:** 
- `analytics` (view)

**Query Parameters:**
- `month`: Month number 1-12 (required)
- `year`: Year (required)
- `payroll_run_id`: Specific payroll run ID (optional)
- `file_format`: 'pdf' or 'excel' (default: 'pdf')

**Returns:**
Individual payroll statement (PDF or Excel) for the logged-in employee only

**Statement Contents:**
Same as export-payroll-doc endpoint

**Error Responses:**
- `400 BAD_REQUEST`: Missing required parameters or invalid format
- `404 NOT_FOUND`: No payroll record found for employee
- `500 INTERNAL_SERVER_ERROR`: Export failed

**Notes:**
- Automatically uses logged-in user's employee_id, company, location, and department
- Cannot access other employees' statements
- Only shows own payroll information
- Generated filename: `payroll_statement_{employee_id}_{month}_{year}.{format}`

---

### 21. GET /export-payroll-batch-doc/

**Purpose:** Export all employee payroll statements for a payroll run into a single combined PDF document.

**Required Permissions:** 
- `payroll-record-management` (export)

**Query Parameters:**
- `company`: Company ID (required)
- `payroll_run_id`: Payroll run ID (required)
- `location`: Location ID (optional)
- `department`: Department ID (optional)

**Returns:**
Single PDF file containing payroll statements for all employees in the payroll run, with page breaks between employees

**Document Features:**
- Each employee's statement on separate pages
- Consistent formatting throughout
- Ordered by employee_id
- Company and Nexora logos on each statement
- Professional layout suitable for printing/distribution
- Page numbering across entire document
- Auto-generated footer on every page

**Error Responses:**
- `400 BAD_REQUEST`: Missing required parameters (company and payroll_run_id)
- `403 FORBIDDEN`: Access denied to company/location
- `404 NOT_FOUND`: Company, payroll run, location, department, or no records found
- `500 INTERNAL_SERVER_ERROR`: Batch export failed

**Notes:**
- Generates one PDF with all statements (not ZIP)
- Useful for printing all statements at once
- Respects location and department filters
- Generated filename: `Payroll_Batch_{Company}_{PayrollRunName}.pdf`
- Continues processing even if individual statements fail

---

## Additional Notes

### Status Workflow:

DRAFT → CALCULATED → FINALIZED → APPROVED → PAID
↑____________↓

- **DRAFT**: Initial creation, editable
- **CALCULATED**: Payroll calculated, editable
- **FINALIZED**: Ready for approval, editable
- **APPROVED**: Approved by signatories, read-only (except mark-as-paid)
- **PAID**: Payment completed, read-only

### Calculation Settings:
Stored with each payroll run to ensure consistency:
- `include_overtime`: Whether overtime is included
- `include_bonuses`: Whether bonuses are included  
- `include_loans`: Whether loan deductions are applied
- `include_advances`: Whether advance deductions are applied
- `allowance_taxable`: Tax treatment for allowances
- `overtime_taxable`: Tax treatment for overtime
- `bonus_taxable`: Tax treatment for bonuses

### System-Generated Records:
- PayrollRecordSystemGenerated: Read-only copy created during calculation
- Used for comparison and audit purposes
- Never modified after creation
- Allows tracking changes between system calculation and manual adjustments

### Export Features:
- Multiple format support (Excel, PDF)
- Hierarchical data organization
- Location-wise analysis
- Tax compliance reporting
- Comparison analytics
- Individual payslips
- Batch printing capability

### Performance Optimizations:
- select_related for foreign keys
- prefetch_related for many-to-many and reverse foreign keys
- Efficient JSON field aggregation
- Database-level filtering before processing
- Cached column category mapping for Excel imports

### Audit Logging:
All operations logged with:
- User performing action
- Action type (CREATE, READ, UPDATE, DELETE, EXPORT)
- Timestamp
- Changes made (before/after values)
- Filters and parameters used