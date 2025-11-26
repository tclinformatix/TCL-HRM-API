# Salary Advance ViewSet Documentation

## Overview
ViewSet for managing salary advances with comprehensive CRUD operations, approval workflows, recovery tracking, statistics, and export capabilities. Handles employee salary advance requests, multi-step approval process, payment tracking, and installment-based recovery management.

---

## Base URL: `api/service_payroll/salary-advances/`

---

### 1. GET /fetch-all/

**Purpose:** Fetch all salary advances with optional filtering.

**Required Permissions:** 
- `salary-advance-management` (view)

**Query Parameters:**
- `status`: Filter by status (default: 'Pending')
- `employee_id`: Filter by employee ID (optional)
- `start_date`: Filter from date (YYYY-MM-DD, optional)
- `end_date`: Filter to date (YYYY-MM-DD, optional)

**Returns:**
```json
[
  {
    "id": "integer",
    "employee": {
      "employee_id": "string",
      "employee_full_name": "string",
      "employee_department": "string",
      "employee_designation": "string"
    },
    "advance_amount": "decimal",
    "advance_date": "date",
    "reason": "string",
    "status": "string",
    "status_display": "string",
    "recovery_installments": "integer",
    "installment_amount": "decimal",
    "total_recovered": "decimal",
    "remaining_balance": "decimal",
    "recovery_start_period": {
      "id": "integer",
      "period_name": "string"
    },
    "approved_by": {
      "employee_id": "string",
      "employee_full_name": "string"
    },
    "approved_at": "datetime",
    "created_at": "datetime",
    "updated_at": "datetime"
  }
]
```

**Error Responses:**
- `500 INTERNAL_SERVER_ERROR`: Failed to fetch advances

**Notes:**
- Results filtered by user's accessible companies and locations
- Ordered by advance_date (most recent first), then created_at
- Default status filter is 'Pending'
- Includes related employee, recovery period, and approver information

---

### 2. GET /<int:pk>/fetch-advance/

**Purpose:** Fetch detailed information for a single salary advance.

**Required Permissions:** 
- `salary-advance-management` (view)

**URL Parameters:**
- `pk`: Salary Advance ID (integer)

**Returns:**
```json
{
  "id": "integer",
  "employee": {
    "employee_id": "string",
    "employee_full_name": "string",
    "employee_email": "string",
    "employee_phone": "string",
    "employee_department": {
      "id": "integer",
      "name": "string"
    },
    "employee_designation": {
      "id": "integer",
      "title": "string"
    },
    "employee_company": {
      "id": "integer",
      "name": "string"
    }
  },
  "advance_amount": "decimal",
  "advance_date": "date",
  "reason": "string",
  "status": "string",
  "status_display": "string",
  "recovery_installments": "integer",
  "installment_amount": "decimal",
  "total_recovered": "decimal",
  "remaining_balance": "decimal",
  "recovery_start_period": {
    "id": "integer",
    "period_name": "string",
    "start_date": "date",
    "end_date": "date"
  },
  "approved_by": {
    "employee_id": "string",
    "employee_full_name": "string"
  },
  "approved_at": "datetime",
  "approval_remarks": "string",
  "created_at": "datetime",
  "updated_at": "datetime"
}
```

**Error Responses:**
- `404 NOT_FOUND`: Salary advance not found

**Notes:**
- Returns complete advance details including recovery schedule
- Includes full employee and approver information

---

### 3. GET /fetch-by-employee/

**Purpose:** Fetch all salary advances for a specific employee.

**Required Permissions:** 
- `restricted` (view)

**Query Parameters:**
- `employee_id`: Employee ID (required)

**Returns:**
Array of salary advance objects (same structure as fetch_all)

**Error Responses:**
- `400 BAD_REQUEST`: employee_id parameter required
- `404 NOT_FOUND`: Employee not found

**Notes:**
- Useful for employee salary advance history
- Filtered by user's accessible companies and locations
- Includes all statuses for the employee

---

### 4. POST /create/

**Purpose:** Create a new salary advance request.

**Required Permissions:** 
- `salary-advance-management` (create)

**Body (application/json):**
```json
{
  "employee": "integer (employee ID, required)",
  "advance_amount": "decimal (required)",
  "advance_date": "date (YYYY-MM-DD, required)",
  "reason": "string (required)",
  "recovery_installments": "integer (required)",
  "installment_amount": "decimal (calculated automatically if not provided)",
  "recovery_start_period": "integer (pay period ID, optional)",
  "status": "string (default: PENDING)"
}
```

**Returns:**
```json
{
  "id": "integer",
  "employee": "object",
  "advance_amount": "decimal",
  "advance_date": "date",
  "reason": "string",
  "status": "PENDING",
  "recovery_installments": "integer",
  "installment_amount": "decimal",
  "total_recovered": "0.00",
  "remaining_balance": "decimal (equals advance_amount)",
  "created_at": "datetime"
}
```

**Validation:**
- Employee must exist
- Advance amount must be positive
- Recovery installments must be positive integer
- Employee cannot have pending advances (status: PENDING, APPROVED, or PAID)
- installment_amount = advance_amount / recovery_installments (auto-calculated)

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors or employee has pending advances
- `500 INTERNAL_SERVER_ERROR`: Creation failed

**Notes:**
- Transaction is atomic
- Initial status always PENDING
- remaining_balance initialized to advance_amount
- total_recovered initialized to 0.00
- Logs creation action for audit

---

### 5. PUT /<int:pk>/update/

**Purpose:** Update a salary advance (PENDING status only).

**Required Permissions:** 
- `salary-advance-management` (update)

**URL Parameters:**
- `pk`: Salary Advance ID (integer)

**Body (application/json):**
Same fields as create (all optional for partial updates)

**Returns:**
Updated salary advance object

**Validation:**
- Can only update advances with status PENDING
- Same validation rules as create

**Error Responses:**
- `400 BAD_REQUEST`: Cannot update non-pending advance, or validation errors
- `404 NOT_FOUND`: Salary advance not found

**Notes:**
- Partial updates supported
- Transaction is atomic
- Tracks changes for audit log
- Cannot update after approval/payment

---

### 6. DELETE /<int:pk>/delete/

**Purpose:** Delete a salary advance (PENDING status only).

**Required Permissions:** 
- `salary-advance-management` (delete)

**URL Parameters:**
- `pk`: Salary Advance ID (integer)

**Validation:**
- Can only delete advances with status PENDING

**Error Responses:**
- `400 BAD_REQUEST`: Cannot delete non-pending advance
- `404 NOT_FOUND`: Salary advance not found

**Returns:**
- `204 NO_CONTENT`: Successfully deleted

**Notes:**
- Transaction is atomic
- Logs deletion with advance data before removing
- **Permanent deletion** - consider status change instead for audit trail

---

### 7. POST /<int:pk>/approve/

**Purpose:** Approve a salary advance request.

**Required Permissions:** 
- `salary-advance-management` (approve)

**URL Parameters:**
- `pk`: Salary Advance ID (integer)

**Body (application/json):**
```json
{
  "approved_by": "integer (employee ID, required)",
  "recovery_start_period": "integer (pay period ID, optional)",
  "recovery_installments": "integer (optional - can adjust)",
  "installment_amount": "decimal (optional - can adjust)",
  "approval_remarks": "string (optional)"
}
```

**Returns:**
```json
{
  "id": "integer",
  "employee": "object",
  "advance_amount": "decimal",
  "status": "APPROVED",
  "approved_by": "object",
  "approved_at": "datetime",
  "recovery_start_period": "object",
  "recovery_installments": "integer",
  "installment_amount": "decimal",
  "approval_remarks": "string"
}
```

**Validation:**
- Advance must be in PENDING status
- approved_by employee must exist
- If recovery parameters adjusted, must recalculate installment_amount

**Error Responses:**
- `400 BAD_REQUEST`: Cannot approve non-pending advance, or validation errors
- `404 NOT_FOUND`: Salary advance or approver not found

**Notes:**
- Transaction is atomic
- Status changes from PENDING to APPROVED
- Sets approved_at timestamp automatically
- Approver can adjust recovery terms during approval
- Tracks changes for audit log

---

### 8. POST /<int:pk>/reject/

**Purpose:** Reject a salary advance request.

**Required Permissions:** 
- `salary-advance-management` (reject)

**URL Parameters:**
- `pk`: Salary Advance ID (integer)

**Body (application/json):**
```json
{
  "approved_by": "integer (employee ID, required)",
  "approval_remarks": "string (rejection reason, required)"
}
```

**Returns:**
```json
{
  "id": "integer",
  "employee": "object",
  "advance_amount": "decimal",
  "status": "REJECTED",
  "approved_by": "object",
  "approved_at": "datetime",
  "approval_remarks": "string"
}
```

**Validation:**
- Advance must be in PENDING status
- approval_remarks (rejection reason) is required
- approved_by employee must exist

**Error Responses:**
- `400 BAD_REQUEST`: Cannot reject non-pending advance, missing rejection reason, or validation errors
- `404 NOT_FOUND`: Salary advance or approver not found

**Notes:**
- Transaction is atomic
- Status changes from PENDING to REJECTED
- Sets approved_at timestamp (rejection timestamp)
- Rejection reason mandatory for transparency
- Employee can submit new advance request after rejection

---

### 9. POST /<int:pk>/mark-paid/

**Purpose:** Mark an approved salary advance as paid (disbursed).

**Required Permissions:** 
- `salary-advance-management` (update)

**URL Parameters:**
- `pk`: Salary Advance ID (integer)

**Validation:**
- Advance must be in APPROVED status

**Returns:**
```json
{
  "id": "integer",
  "employee": "object",
  "advance_amount": "decimal",
  "status": "PAID",
  "approved_by": "object",
  "approved_at": "datetime",
  "updated_at": "datetime"
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Cannot mark non-approved advance as paid
- `404 NOT_FOUND`: Salary advance not found

**Notes:**
- Transaction is atomic
- Status changes from APPROVED to PAID
- Indicates funds have been disbursed to employee
- Recovery can begin after marking as paid
- Tracks status change for audit

---

### 10. POST /<int:pk>/record-recovery/

**Purpose:** Record recovery/repayment of salary advance installment.

**Required Permissions:** 
- `restricted` (view)

**URL Parameters:**
- `pk`: Salary Advance ID (integer)

**Body (application/json):**
```json
{
  "recovery_amount": "decimal (required)",
  "recovery_date": "date (YYYY-MM-DD, optional - defaults to today)",
  "recovery_remarks": "string (optional)"
}
```

**Returns:**
```json
{
  "id": "integer",
  "employee": "object",
  "advance_amount": "decimal",
  "status": "PAID or RECOVERED",
  "total_recovered": "decimal (updated)",
  "remaining_balance": "decimal (updated)",
  "recovery_installments": "integer",
  "installment_amount": "decimal"
}
```

**Validation:**
- Advance must be in PAID status
- recovery_amount must be positive
- recovery_amount cannot exceed remaining_balance

**Status Transition:**
- If remaining_balance becomes 0 after recovery: status changes to RECOVERED
- Otherwise: status remains PAID

**Error Responses:**
- `400 BAD_REQUEST`: Cannot record recovery for non-paid advance, or validation errors
- `404 NOT_FOUND`: Salary advance not found

**Notes:**
- Transaction is atomic
- Updates total_recovered (adds recovery_amount)
- Updates remaining_balance (subtracts recovery_amount)
- Automatic status transition when fully recovered
- Tracks recovery for audit log
- Typically called during payroll processing

---

### 11. GET /statistics/

**Purpose:** Get aggregate statistics for salary advances with optional filtering.

**Required Permissions:** 
- `salary-advance-management` (view)

**Query Parameters:**
- `employee_id`: Filter by employee (optional)
- `start_date`: Filter from date (YYYY-MM-DD, optional)
- `end_date`: Filter to date (YYYY-MM-DD, optional)

**Returns:**
```json
{
  "total_advances": "integer",
  "status_breakdown": {
    "pending": "integer",
    "approved": "integer",
    "paid": "integer",
    "recovered": "integer",
    "rejected": "integer"
  },
  "financial_summary": {
    "total_advance_amount": "decimal",
    "total_recovered_amount": "decimal",
    "total_outstanding": "decimal"
  }
}
```

**Error Responses:**
- `500 INTERNAL_SERVER_ERROR`: Failed to calculate statistics

**Notes:**
- Aggregates data using Django ORM Sum
- total_outstanding includes only PAID advances
- Returns 0 for empty aggregations
- Useful for dashboard and reporting

---

### 12. GET /pending-recoveries/

**Purpose:** Get all salary advances with pending recoveries (paid but not fully recovered).

**Required Permissions:** 
- `restricted` (view)

**Query Parameters:**
- `employee_id`: Filter by employee (optional)

**Returns:**
```json
[
  {
    "id": "integer",
    "employee": "object",
    "advance_amount": "decimal",
    "status": "PAID",
    "total_recovered": "decimal",
    "remaining_balance": "decimal (> 0)",
    "recovery_installments": "integer",
    "installment_amount": "decimal",
    "recovery_start_period": "object"
  }
]
```

**Error Responses:**
- `500 INTERNAL_SERVER_ERROR`: Failed to fetch pending recoveries

**Notes:**
- Filters: status = PAID AND remaining_balance > 0
- Useful for payroll processing to identify advances requiring deduction
- Includes recovery period information for scheduling

---

### 13. GET /salary-table/

**Purpose:** Get comprehensive tabular data of salary advances with detailed repayment status.

**Required Permissions:** 
- `salary-advance-management` (view)

**Query Parameters:**
- `company_id`: Company ID (required)
- `employee_id`: Filter by employee (optional)

**Returns:**
```json
{
  "filters": {
    "company_id": "integer",
    "company_name": "string",
    "employee_id": "string",
    "employee_name": "string"
  },
  "summary": {
    "total_advances": "integer",
    "total_amount_taken": "decimal",
    "total_recovered": "decimal",
    "total_outstanding": "decimal",
    "recovery_rate": "decimal (percentage)",
    "status_breakdown": {
      "PENDING": {
        "name": "Pending",
        "count": "integer"
      },
      "APPROVED": {
        "name": "Approved",
        "count": "integer"
      },
      "PAID": {
        "name": "Paid",
        "count": "integer"
      },
      "RECOVERED": {
        "name": "Recovered",
        "count": "integer"
      },
      "REJECTED": {
        "name": "Rejected",
        "count": "integer"
      },
      "CANCELLED": {
        "name": "Cancelled",
        "count": "integer"
      }
    }
  },
  "advance_data": [
    {
      "advance_id": "integer",
      "employee_id": "string",
      "employee_name": "string",
      "department": "string",
      "amount_taken": "decimal",
      "advance_date": "date",
      "repayment_status": "string (detailed status)",
      "status": "string (code)",
      "status_display": "string",
      "total_recovered": "decimal",
      "remaining_balance": "decimal",
      "recovery_percentage": "decimal",
      "recovery_installments": "integer",
      "installment_amount": "decimal",
      "recovery_start_period": "string",
      "approved_by": "string",
      "approved_at": "datetime",
      "reason": "string"
    }
  ]
}
```

**Repayment Status Values:**
- "Fully Recovered" - status = RECOVERED
- "Partially Recovered (X/Y)" - status = PAID with remaining balance
- "Approved - Not Paid" - status = APPROVED
- "Pending Approval" - status = PENDING
- "Rejected" - status = REJECTED
- "Cancelled" - status = CANCELLED

**Error Responses:**
- `400 BAD_REQUEST`: company_id parameter required
- `500 INTERNAL_SERVER_ERROR`: Failed to generate table data

**Notes:**
- Comprehensive data structure for UI tables/grids
- Includes calculated fields (recovery_percentage, repayment_status)
- Summary statistics at top level
- Ordered by advance_date (most recent first)
- Returns empty array with message if no data found

---

### 14. GET /export-pdf/

**Purpose:** Export salary advances as a formatted PDF report.

**Required Permissions:** 
- `salary-advance-management` (export)

**Query Parameters:**
- `company_id`: Company ID (required)
- `employee_id`: Filter by employee (optional)
- `status`: Filter by status (optional)
- `start_date`: Filter from date (YYYY-MM-DD, optional)
- `end_date`: Filter to date (YYYY-MM-DD, optional)
- `location_id`: Filter by location (optional)

**Returns:**
PDF file download with:

**Document Structure:**
1. **Header Section:**
   - Company logo (left)
   - Company name and report title (center)
   - Nexora logo (right)

2. **Filter Information:**
   - Generation date/time
   - Applied filters (employee, status, date range)

3. **Summary Statistics:**
   - Total advances count
   - Total amount disbursed
   - Total recovered amount
   - Total outstanding balance

4. **Data Table (Landscape A4):**
   - S/N
   - Employee ID
   - Employee Name
   - Department
   - Designation
   - Location
   - Advance Date
   - Amount
   - Recovered
   - Balance
   - Installments
   - Status
   - Approved By

5. **Totals Row:**
   - Bold formatting
   - Sum of Amount, Recovered, and Balance columns

6. **Footer:**
   - Page numbers
   - Auto-generated timestamp
   - "Developed by TCL Informatix" branding

**PDF Features:**
- Landscape A4 orientation
- Professional formatting with borders
- Color-coded headers (sea green)
- Proper alignment (amounts right-aligned, S/N centered)
- Repeat headers on each page
- Custom NumberedCanvas with page numbers

**Error Responses:**
- `400 BAD_REQUEST`: company_id required
- `404 NOT_FOUND`: Company or no data found
- `500 INTERNAL_SERVER_ERROR`: Export failed

**Notes:**
- Generated filename: `{CompanyName}_Salary_advances_{timestamp}.pdf`
- Uses ReportLab for PDF generation
- Logs export action for audit
- Optimized column widths for landscape format

---

### 15. GET /export-excel/

**Purpose:** Export salary advances as an Excel spreadsheet.

**Required Permissions:** 
- `salary-advance-management` (excel_export)

**Query Parameters:**
Same as export-pdf endpoint

**Returns:**
Excel file download (.xlsx) with:

**Spreadsheet Structure:**

1. **Title Section (Rows 1-2):**
   - Row 1: Company name and report title (merged cells A1:N1)
   - Row 2: Filter information and generation timestamp (merged cells A2:N2)

2. **Summary Section (Row 4):**
   - Total advances, total amount, total recovered, outstanding balance (merged cells A4:N4)

3. **Data Table (Starting Row 6):**
   - **Headers (Row 6):**
     - S/N
     - Employee ID
     - Employee Name
     - Department
     - Designation
     - Location
     - Advance Date
     - Amount
     - Recovery Start
     - Installments
     - Installment Amount
     - Recovered
     - Balance
     - Status
     - Approved By
     - Approved Date
     - Reason

   - **Data Rows (Row 7+):**
     - All advance records with formatting

   - **Totals Row:**
     - Light blue background
     - Bold formatting
     - Sum formulas for Amount, Recovered, Balance

**Excel Features:**
- **Styling:**
  - Green header row (color: 00B050)
  - White text on headers
  - Bold fonts for headers and totals
  - Borders on all cells
  - Currency formatting (#,##0.00) for amount columns
  - Light blue fill for totals row

- **Layout:**
  - Auto-adjusted column widths
  - Frozen panes at B7 (freeze headers and first column)
  - Center alignment for S/N, dates, installments, status
  - Right alignment for amount columns
  - Left alignment for text columns

- **Data Validation:**
  - Date formatting (YYYY-MM-DD)
  - Number formatting with thousands separator
  - Decimal precision (2 places)

**Error Responses:**
- `400 BAD_REQUEST`: company_id required
- `404 NOT_FOUND`: Company or no data found
- `500 INTERNAL_SERVER_ERROR`: Export failed

**Notes:**
- Generated filename: `{CompanyName}_Salary_Advances_{timestamp}.xlsx`
- Uses openpyxl for Excel generation
- Logs export action for audit
- Includes all columns including Reason (not in PDF)
- Suitable for data analysis and record-keeping

---

## Additional Notes

### Status Workflow:
```
PENDING → APPROVED → PAID → RECOVERED
    ↓         ↓
REJECTED  CANCELLED
```

**Status Definitions:**
- **PENDING**: Initial request, awaiting approval
- **APPROVED**: Approved but not yet paid
- **PAID**: Funds disbursed, recovery ongoing
- **RECOVERED**: Fully repaid
- **REJECTED**: Request denied
- **CANCELLED**: Request cancelled (before payment)

### Status Transitions:

| From Status | To Status | Action | Permitted |
|-------------|-----------|--------|-----------|
| PENDING | APPROVED | approve_advance | ✓ |
| PENDING | REJECTED | reject_advance | ✓ |
| PENDING | CANCELLED | update_advance | ✓ |
| APPROVED | PAID | mark_paid | ✓ |
| PAID | RECOVERED | record_recovery (full) | ✓ Auto |
| Any | PENDING | N/A | ✗ |

### Business Rules:

**Request Rules:**
- Employee can have only ONE active advance at a time
- Active = PENDING, APPROVED, or PAID status
- Must request new advance after current one is RECOVERED or REJECTED

**Approval Rules:**
- Only PENDING advances can be approved or rejected
- Approver can adjust recovery terms during approval
- Rejection reason is mandatory

**Payment Rules:**
- Only APPROVED advances can be marked as paid
- Payment marks the start of recovery period

**Recovery Rules:**
- Recovery can only be recorded for PAID advances
- Recovery amount cannot exceed remaining balance
- Auto-transitions to RECOVERED when balance reaches zero
- Typically processed during payroll runs

### Recovery Calculation:

**Installment Amount:**
```
installment_amount = advance_amount / recovery_installments
```

**Remaining Balance:**
```
remaining_balance = advance_amount - total_recovered
```

**Recovery Percentage:**
```
recovery_percentage = (total_recovered / advance_amount) × 100
```

### Integration with Payroll:

**During Payroll Calculation:**
1. Query pending recoveries (status = PAID, remaining_balance > 0)
2. For each employee with pending recovery:
   - Deduct installment_amount from net salary
   - Call record_recovery with deducted amount
   - Update advance status automatically
3. Create advance_deductions entry in payroll record

**Advance Deduction Line Item:**
```json
{
  "line_item_type": "MONTHLY-ADVANCE-{Month}-{Year}",
  "description": "Salary Advance Recovery",
  "amount": "installment_amount",
  "deduction_type": "ADVANCE"
}
```

### Validation Rules:

**Amount Validation:**
- advance_amount > 0
- recovery_amount > 0
- recovery_amount ≤ remaining_balance
- installment_amount > 0

**Date Validation:**
- advance_date cannot be future date
- recovery_date defaults to today

**Recovery Period:**
- Must be a valid PayPeriod
- Should be future period or current period
- Used for scheduling recovery start

### Security Considerations:

**Access Control:**
- Employees can view their own advances (restricted permission)
- Managers can view/approve advances for their team
- HR/Payroll can manage all advances
- Approvers should not approve their own advances

**Approval Workflow:**
- Track approver_id for accountability
- Store approval_remarks for transparency
- Rejection requires mandatory reason
- Cannot modify after payment

### Reporting Metrics:

**Key Performance Indicators:**
- Total advances disbursed
- Recovery rate (total_recovered / total_advance_amount)
- Average recovery period
- Pending recoveries amount
- Default rate (advances not fully recovered)

**Status Distribution:**
- Count by status
- Amount by status
- Trend over time

### Best Practices:

1. **Request Management:**
   - Verify employee eligibility before creating
   - Document advance reason clearly
   - Set realistic recovery installments

2. **Approval Process:**
   - Review employee salary before approval
   - Ensure installment doesn't exceed 30% of salary
   - Verify recovery start period

3. **Recovery Tracking:**
   - Automate recovery during payroll
   - Monitor overdue recoveries
   - Handle edge cases (termination during recovery)

4. **Record Keeping:**
   - Export reports regularly
   - Maintain audit trail
   - Archive completed advances

### Troubleshooting:

**Common Issues:**

1. **"Employee has pending salary advances"**
   - Solution: Wait for current advance to be recovered or rejected
   - Or: Cancel pending advance (if status = PENDING)

2. **Cannot approve advance**
   - Check: Advance status is PENDING
   - Check: Approver has proper permissions

3. **Recovery not deducting from salary**
   - Check: Advance status is PAID
   - Check: recovery_start_period is current or past period
   - Check: Payroll calculation includes advances

4. **Total not matching in exports**
   - Check: Filters applied correctly
   - Verify: Database aggregations are correct

### Audit Logging:

All operations logged with:
- User performing action
- Action type (CREATE, READ, UPDATE, DELETE, EXPORT)
- Timestamp
- Changes made (before/after values)
- Filters applied (for queries and exports)
- Advance ID and employee information

### Related Models:

**SalaryAdvance:**
- Main model for advance tracking
- Links to Employee, PayPeriod, and approver

**AdvanceRecovery:**
- Tracks individual recovery transactions
- Links to SalaryAdvance and PayPeriod
- Created during payroll processing

**PayrollRecord:**
- Contains advance_deductions JSON field
- Links recoveries to specific payroll runs

### Performance Considerations:

- Use select_related for foreign keys (employee, approved_by, recovery_start_period)
- Index on employee_id and status for fast filtering
- Paginate large result sets in UI
- Cache statistics for dashboard

### Data Integrity:

**Constraints:**
- remaining_balance >= 0
- total_recovered <= advance_amount
- recovery_installments > 0
- installment_amount > 0

**Triggers:**
- Auto-calculate installment_amount on save
- Auto-update remaining_balance on recovery
- Auto-transition status when fully recovered