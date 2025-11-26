# Employee Loan ViewSet Documentation

## Overview
ViewSet for managing employee loans with reviewer/admin functionality. Handles loan requests, approvals, rejections, and bulk operations through Excel file upload.

## Endpoints

### Base URL: `api/service_payroll/employee-loans/`

---

## 1. GET /fetch-all/
**Purpose:** Fetch all employee loans within reviewer's scope with optional filtering.

**Permissions Required:** 
- `loan-calculator`, `loan-repayments`, or `employee-loans` with `view` permission

**Query Parameters:**
- `status` (optional): Filter by loan status (default: 'PENDING')
  - Valid values: `PENDING`, `APPROVED`, `ACTIVE`, `COMPLETED`, `REJECTED`
- `employee_id` (optional): Filter by specific employee ID
- `loan_type_id` (optional): Filter by specific loan type ID

**Returns:**
```json
[
  {
    "id": 1,
    "employee": "EMP001",
    "loan_type": 1,
    "loan_amount": "50000.00",
    "interest_rate": "5.00",
    "status": "PENDING",
    "created_at": "2025-01-15T10:30:00Z",
    ...
  }
]
```

**Error Responses:**
- `401 UNAUTHORIZED`: Authentication required
- `403 FORBIDDEN`: Insufficient permissions

---

## 2. GET /pending-for-review/
**Purpose:** Fetch all pending loan requests for review, ordered by creation date.

**Permissions Required:**
- `restricted` with `view` permission

**Returns:**
```json
[
  {
    "id": 1,
    "employee": "EMP001",
    "loan_type": 1,
    "loan_amount": "50000.00",
    "status": "PENDING",
    ...
  }
]
```

---

## 3. GET /{pk}/fetch-loan/
**Purpose:** Fetch details of a single employee loan.

**Permissions Required:**
- `restricted` with `view` permission

**URL Parameters:**
- `pk`: Loan ID (required)

**Returns:**
```json
{
  "id": 1,
  "employee": "EMP001",
  "loan_type": 1,
  "loan_amount": "50000.00",
  "interest_rate": "5.00",
  "status": "PENDING",
  ...
}
```

**Error Responses:**
- `404 NOT_FOUND`: Loan not found

---

## 4. GET /{pk}/fetch-loan-detail/
**Purpose:** Fetch detailed employee loan information including repayment history.

**Permissions Required:**
- `employee-loans` with `view` permission

**URL Parameters:**
- `pk`: Loan ID (required)

**Returns:**
```json
{
  "id": 1,
  "employee": "EMP001",
  "loan_type": 1,
  "loan_amount": "50000.00",
  "repayments": [
    {
      "id": 1,
      "repayment_date": "2025-02-01",
      "amount": "4166.67",
      ...
    }
  ],
  ...
}
```

---

## 5. POST /{pk}/approve/
**Purpose:** Approve a pending loan request with optional custom parameters.

**Permissions Required:**
- `employee-loans` with `approve` permission

**URL Parameters:**
- `pk`: Loan ID (required)

**Request Body:**
```json
{
  "remarks": "Approved as requested",
  "repayment_start_date": "2025-02-01",
  "custom_interest_rate": "4.5",
  "custom_installments": 12
}
```

**Body Parameters:**
- `remarks` (optional): Approval notes
- `repayment_start_date` (optional): Date when repayment starts (YYYY-MM-DD)
- `custom_interest_rate` (optional): Custom interest rate (0-100), overrides loan type default
- `custom_installments` (optional): Custom number of installments (must be ≤ max_repayment_period_months)

**Process:**
1. Validates loan is in PENDING status
2. Sets approver information
3. Applies custom interest rate or uses loan type default
4. Validates and applies custom installments if provided
5. Recalculates installment amount based on interest and installments
6. Updates loan status to APPROVED
7. Sends notification to employee

**Returns:**
```json
{
  "message": "Loan approved successfully",
  "loan": {
    "id": 1,
    "status": "APPROVED",
    "approved_by": 123,
    "approved_at": "2025-01-15T10:30:00Z",
    ...
  }
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Invalid custom interest rate or installments
- `404 NOT_FOUND`: Pending loan request not found
- `500 INTERNAL_SERVER_ERROR`: Server error

---

## 6. POST /{pk}/reject/
**Purpose:** Reject a pending loan request with mandatory rejection reason.

**Permissions Required:**
- `employee-loans` with `reject` permission

**URL Parameters:**
- `pk`: Loan ID (required)

**Request Body:**
```json
{
  "rejection_reason": "Insufficient documentation provided"
}
```

**Body Parameters:**
- `rejection_reason` (required): Reason for rejection

**Process:**
1. Validates loan is in PENDING status
2. Validates rejection reason is provided
3. Updates loan status to REJECTED
4. Appends rejection reason to remarks with timestamp
5. Sends notification to employee

**Returns:**
```json
{
  "message": "Loan rejected successfully",
  "loan": {
    "id": 1,
    "status": "REJECTED",
    "remarks": "[2025-01-15 10:30] Rejected by John Doe: Insufficient documentation provided",
    ...
  }
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Rejection reason is required
- `404 NOT_FOUND`: Pending loan request not found

---

## 7. POST /create/
**Purpose:** Create a new employee loan request.

**Permissions Required:**
- `employee-loans` with `create` permission

**Request Body:**
```json
{
  "employee": "EMP001",
  "loan_type": 1,
  "loan_amount": "50000.00",
  "loan_date": "2025-01-15",
  "total_installments": 12,
  "repayment_start_date": "2025-02-01",
  "remarks": "Emergency loan request"
}
```

**Body Parameters:**
- `employee` (required): Employee ID
- `loan_type` (required): Loan Type ID
- `loan_amount` (required): Loan amount
- `loan_date` (required): Date of loan (YYYY-MM-DD)
- `total_installments` (required): Number of installments
- `repayment_start_date` (optional): Repayment start date (YYYY-MM-DD)
- `remarks` (optional): Additional notes

**Validation Rules:**
- Employee must exist in reviewer's scope
- Cannot have more than 3 pending loan requests
- Loan type must be active and in company scope
- Loan amount must not exceed maximum limit for loan type
- Employee cannot have existing active loan of same type
- Total installments must be ≤ loan type's max_repayment_period_months

**Returns:**
```json
{
  "id": 1,
  "employee": "EMP001",
  "loan_type": 1,
  "status": "PENDING",
  ...
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors (missing fields, invalid amounts, duplicate loans, etc.)

---

## 8. PUT/PATCH /{pk}/update/
**Purpose:** Update a pending loan request. Only PENDING loans can be modified.

**Permissions Required:**
- `employee-loans` with `update` permission

**URL Parameters:**
- `pk`: Loan ID (required)

**Request Body:**
```json
{
  "loan_amount": "55000.00",
  "total_installments": 15,
  "remarks": "Updated loan amount"
}
```

**Updateable Fields:**
- `loan_type`: Loan Type ID (auto-updates interest_rate)
- `loan_amount`: Loan amount
- `loan_date`: Date of loan
- `total_installments`: Number of installments
- `repayment_start_date`: Repayment start date
- `remarks`: Additional notes

**Restricted Fields (Cannot be updated):**
- `employee`, `status`, `approved_by`, `approved_at`, `total_paid`, `remaining_balance`

**Validation Rules:**
- Loan must be in PENDING status
- If loan_type changes, interest_rate is automatically updated
- Loan amount must not exceed maximum limit for the loan type
- All numeric fields are converted to Decimal for precision

**Returns:**
```json
{
  "id": 1,
  "loan_amount": "55000.00",
  "total_installments": 15,
  ...
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors
- `404 NOT_FOUND`: Loan not found or cannot be modified

---

## 9. DELETE /{pk}/delete/
**Purpose:** Delete a pending loan request. Only PENDING loans can be deleted.

**Permissions Required:**
- `employee-loans` with `delete` permission

**URL Parameters:**
- `pk`: Loan ID (required)

**Returns:**
```json
{
  "message": "Loan request cancelled successfully"
}
```

**Error Responses:**
- `404 NOT_FOUND`: Loan not found or cannot be cancelled (only PENDING loans can be deleted)

---

## 10. GET /summary/
**Purpose:** Get comprehensive loan statistics for reviewer's scope.

**Permissions Required:**
- `employee-loans` with `view` permission

**Returns:**
```json
{
  "total_loans": 150,
  "pending_loans": 25,
  "approved_loans": 50,
  "active_loans": 40,
  "completed_loans": 30,
  "rejected_loans": 5,
  "total_loan_amount": "7500000.00",
  "total_outstanding": "3200000.00",
  "total_paid": "4300000.00"
}
```

---

## 11. GET /download-template/
**Purpose:** Download Excel template for bulk loan creation (FIXED loan types only).

**Permissions Required:**
- `employee-loans` with `bulk_upload` permission

**Process:**
- Generates Excel workbook with 3 sheets:
  1. **Instructions**: Detailed upload instructions and field descriptions
  2. **Loan Types**: List of available FIXED loan types with codes and limits
  3. **Employee Loan Data**: Template sheet for data entry with sample row

**Template Structure:**

**Sheet 1: Instructions**
- Complete guidelines for bulk upload
- Field descriptions and validation rules
- Date format requirements (YYYY-MM-DD)
- Important notes about auto-approval

**Sheet 2: Loan Types** (FIXED types only)
- Loan Code
- Loan Name
- Max Loan Amount
- Interest Rate (%)
- Max Repayment Period (Months)
- Description

**Sheet 3: Employee Loan Data**

**Columns:**
- `employee_id` (required): Employee ID
- `loan_type_code` (required): Loan type code from Loan Types sheet
- `loan_amount` (required): Amount to be loaned
- `loan_date` (required): Date when loan is given (YYYY-MM-DD)
- `total_installments` (required): Number of installments
- `repayment_start_date` (optional): Repayment start date (YYYY-MM-DD)
- `remarks` (optional): Additional notes

**Validation Rules:**
- All required fields must be filled
- Employee must exist in system
- Loan type must be FIXED type
- Loan amount ≤ max_loan_amount for loan type
- Total installments ≤ max_repayment_period_months
- Date format: YYYY-MM-DD

**Returns:**
- Excel file download with filename: `Employee_Loan_Template_YYYYMMDD_HHMMSS.xlsx`
- Content-Type: `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`

---

## 12. POST /upload-bulk-loans/
**Purpose:** Upload and create employee loans in bulk with auto-approval from Excel file.

**Permissions Required:**
- `employee-loans` with `bulk_upload` permission

**Body (multipart/form-data):**
- `file`: Excel file (.xlsx or .xls) (required)

**Process:**

1. **File Validation:**
   - Validates file format (.xlsx or .xls)
   - Loads workbook and finds 'Employee Loan Data' sheet
   - Validates required headers exist

2. **Row Processing:**
   - Skips empty rows and sample data
   - Validates each row against business rules
   - Creates loans with auto-approval status

3. **Per-Row Validation:**
   - Employee exists and in reviewer's scope
   - Loan type exists, is active, and is FIXED type
   - Loan amount is valid and within limits
   - No existing active loans of same type for employee
   - Date formats are correct (YYYY-MM-DD)
   - Total installments within allowed range

4. **Loan Creation:**
   - Status automatically set to APPROVED
   - Approver set to current user
   - Interest rate applied from loan type
   - Installment amount calculated based on interest
   - Upload timestamp and approver added to remarks

**Required Headers:**
- `employee_id`, `loan_type_code`, `loan_amount`, `loan_date`, `total_installments`

**Returns:**
```json
{
  "message": "Bulk upload completed. 45 loans created, 5 failed.",
  "summary": {
    "total_processed": 50,
    "successful": 45,
    "failed": 5
  },
  "created_loans": [
    {
      "row": 2,
      "loan_id": 101,
      "employee_id": "EMP001",
      "loan_amount": 50000.0,
      "loan_type": "LOAN001"
    }
  ],
  "failed_rows": [
    {
      "row": 3,
      "employee_id": "EMP002",
      "error": "Employee not found or not in your scope"
    }
  ]
}
```

**Common Failure Reasons:**
- Employee ID is required
- Employee not found or not in scope
- Loan type not found or not a FIXED type
- Invalid loan amount format
- Loan amount must be greater than 0
- Loan amount exceeds maximum limit
- Employee already has active loan of this type
- Invalid date format (must be YYYY-MM-DD)
- Invalid total_installments format
- Installments must be between 1 and max_repayment_period

**Error Responses:**
- `400 BAD_REQUEST`: No file provided, invalid file format, missing required columns
- `500 INTERNAL_SERVER_ERROR`: Server error during processing

**Notes:**
- All successfully uploaded loans are automatically approved
- Uploader is recorded as approver
- Upload timestamp is added to loan remarks
- Notifications are NOT sent for bulk uploaded loans
- Only FIXED loan types are supported for bulk upload

---

## Audit Logging

All endpoints implement audit logging through `AuditLogMixin`:

**Logged Actions:**
- `READ`: Fetching loan data
- `CREATE`: Creating new loans
- `UPDATE`: Updating loan information
- `DELETE`: Deleting loans
- `APPROVE`: Approving loans
- `REJECT`: Rejecting loans
- `DOWNLOAD`: Downloading templates
- `BULK_UPLOAD`: Bulk loan uploads

**Log Information:**
- User who performed the action
- Action type
- Model name (EmployeeLoan)
- Record ID
- Changes made (before/after for updates)
- Timestamp

---

## Notifications

Notifications are sent to employees for:

**Loan Approval:**
- Title: "Loan Approved"
- Description: "Your requested loan amount - {amount} has been approved"
- Link: `employees/my-loan-requests`

**Loan Rejection:**
- Title: "Loan Rejected"
- Description: "Your requested loan amount - {amount} has been rejected"
- Link: `employees/my-loan-requests`

**Note:** Bulk uploaded loans do NOT trigger notifications.

---

## Business Rules

### Loan Request Limits:
- Maximum 3 pending loan requests per employee
- Only one active loan per loan type per employee

### Loan Amount Validation:
- Must be greater than 0
- Cannot exceed loan type's maximum limit
- For percentage-based loan types, calculated based on employee's salary

### Interest Calculation:
- Simple interest formula: `total_with_interest = loan_amount × (1 + interest_rate/100)`
- If interest_rate = 0, no interest is applied
- Installment amount = `total_with_interest / total_installments`

### Status Workflow:
```
PENDING → APPROVED → ACTIVE → COMPLETED
         ↓
      REJECTED
```

### Modification Rules:
- Only PENDING loans can be updated or deleted
- Once APPROVED, loans cannot be modified through standard endpoints
- REJECTED loans cannot be modified

### Bulk Upload Rules:
- Only FIXED loan types supported
- All uploaded loans are auto-approved
- Skips duplicate employee/loan type combinations
- Validates against current active loans

---

## Common Error Codes

- `400 BAD_REQUEST`: Validation errors, invalid data, business rule violations
- `401 UNAUTHORIZED`: Missing authentication
- `403 FORBIDDEN`: Insufficient permissions
- `404 NOT_FOUND`: Loan not found or not in scope
- `500 INTERNAL_SERVER_ERROR`: Server-side errors

---

## Scope Filtering

All operations are filtered by:
- **Company**: User's associated companies
- **Location**: User's associated locations

This ensures users can only view/modify loans for employees within their authorized scope.