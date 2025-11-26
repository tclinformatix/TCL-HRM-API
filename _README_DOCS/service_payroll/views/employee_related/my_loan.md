# My Loan ViewSet Documentation

## Overview
ViewSet for employee self-service loan management including requesting loans, viewing eligibility, checking loan status, and managing pending loan requests.

## Endpoints

## Base URL: `api/service_payroll/employee-loans/`

### 1. GET /loan-type-eligibility/

**Purpose:** Check employee eligibility for a specific loan type including maximum loan amount they can apply for.

**Required Permissions:** 
- `my-loan-requests` (view)

**Query Parameters:**
- `loan_type_id`: Loan Type ID (required)

**Returns:**
```json
{
  "loan_type_id": "integer",
  "loan_type_name": "string",
  "loan_type_code": "string",
  "calculation_type": "string",
  "max_eligible_amount": "decimal",
  "interest_rate": "decimal",
  "max_repayment_months": "integer",
  "has_active_loan": "boolean",
  "can_apply": "boolean"
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Missing loan_type_id parameter or no employee found
- `404 NOT_FOUND`: Invalid or inactive loan type
- `500 INTERNAL_SERVER_ERROR`: Server error

**Notes:**
- Checks if employee already has active loans of the same type
- Calculates maximum eligible amount based on loan type rules
- `can_apply` is true only if no active loan exists and max_eligible_amount > 0

---

### 2. GET /my-loans/

**Purpose:** Fetch all loans for the currently logged-in employee.

**Required Permissions:** 
- `my-loan-requests` (view)

**Query Parameters:** None

**Returns:**
```json
[
  {
    "id": "integer",
    "employee": "string",
    "loan_type": "object",
    "loan_amount": "decimal",
    "interest_rate": "decimal",
    "repayment_period_months": "integer",
    "installment_amount": "decimal",
    "total_installments": "integer",
    "loan_date": "YYYY-MM-DD",
    "repayment_start_date": "YYYY-MM-DD",
    "status": "string",
    "approved_by": "object or null",
    "approved_at": "datetime or null",
    "total_paid": "decimal",
    "remaining_balance": "decimal"
  }
]
```

**Error Responses:**
- `500 INTERNAL_SERVER_ERROR`: Server error

**Notes:**
- Returns only loans for the logged-in employee
- Uses employee's username to identify their loans

---

### 3. GET /my-pending-requests/

**Purpose:** Fetch all pending loan requests for the currently logged-in employee.

**Required Permissions:** 
- `my-loan-requests` (view)

**Query Parameters:** None

**Returns:**
```json
[
  {
    "id": "integer",
    "employee": "string",
    "loan_type": "object",
    "loan_amount": "decimal",
    "interest_rate": "decimal",
    "repayment_period_months": "integer",
    "status": "PENDING",
    "loan_date": "YYYY-MM-DD"
  }
]
```

**Error Responses:**
- `500 INTERNAL_SERVER_ERROR`: Server error

---

### 4. GET /available-loan-types/

**Purpose:** Get all active loan types available for the employee's company.

**Required Permissions:** 
- `my-loan-requests` (view)

**Query Parameters:** None

**Returns:**
```json
[
  {
    "id": "integer",
    "loan_name": "string",
    "loan_code": "string",
    "company": "object",
    "max_loan_calculation_type": "string",
    "interest_rate": "decimal",
    "max_repayment_period_months": "integer",
    "is_active": "boolean"
  }
]
```

**Error Responses:**
- `500 INTERNAL_SERVER_ERROR`: Server error

**Notes:**
- Filters loan types by employee's company
- Returns only active loan types

---

### 5. POST /request-loan/

**Purpose:** Create a new loan request for the logged-in employee or any employee (if admin).

**Required Permissions:** 
- `my-loan-requests` (create)

**Body (application/json):**
```json
{
  "employee": "string (required for admin, auto-set for regular users)",
  "loan_type": "integer",
  "loan_amount": "decimal",
  "repayment_period_months": "integer",
  "loan_date": "YYYY-MM-DD",
  "repayment_start_date": "YYYY-MM-DD",
  "reason": "string (optional)"
}
```

**Returns:**
```json
{
  "id": "integer",
  "employee": "string",
  "loan_type": "object",
  "loan_amount": "decimal",
  "interest_rate": "decimal",
  "repayment_period_months": "integer",
  "status": "PENDING",
  "loan_date": "YYYY-MM-DD",
  "repayment_start_date": "YYYY-MM-DD"
}
```

**Validation:**
- Employee cannot have more than 3 pending loan requests
- Loan amount cannot exceed maximum limit for the loan type
- Employee cannot have active loans of the same type
- Interest rate is automatically set from loan type

**Error Responses:**
- `400 BAD_REQUEST`: Missing employee ID (for admin), employee not found, too many pending requests, loan amount exceeds limit, or active loan exists
- `201 CREATED`: Successfully created

**Notes:**
- Regular employees can only create loans for themselves
- Admin users can create loans for any employee
- Sends notifications to users with loan approval permissions
- Status is automatically set to 'PENDING'

---

### 6. PUT /<int:pk>/update-loan-request/

**Purpose:** Update a pending loan request (only pending loans can be updated).

**Required Permissions:** 
- `my-loan-requests` (update)

**URL Parameters:**
- `pk`: Loan ID (integer)

**Body (application/json):**
```json
{
  "loan_type": "integer (optional)",
  "loan_amount": "decimal (optional)",
  "repayment_period_months": "integer (optional)",
  "loan_date": "YYYY-MM-DD (optional)",
  "repayment_start_date": "YYYY-MM-DD (optional)",
  "reason": "string (optional)"
}
```

**Returns:**
```json
{
  "id": "integer",
  "employee": "string",
  "loan_type": "object",
  "loan_amount": "decimal",
  "interest_rate": "decimal",
  "repayment_period_months": "integer",
  "status": "PENDING",
  "loan_date": "YYYY-MM-DD",
  "repayment_start_date": "YYYY-MM-DD"
}
```

**Restricted Fields (Cannot be updated):**
- `employee`
- `status`
- `approved_by`
- `approved_at`
- `total_paid`
- `remaining_balance`

**Validation:**
- Only pending loans can be updated
- If loan_type is changed, interest_rate is automatically updated
- Loan amount is validated against maximum limit for the loan type
- Regular employees can only update their own loans
- Admin can update any loan in their scope

**Error Responses:**
- `400 BAD_REQUEST`: Employee not found, invalid loan type, or loan amount exceeds limit
- `404 NOT_FOUND`: Loan request not found or cannot be modified (not pending)
- `500 INTERNAL_SERVER_ERROR`: Server error

---

### 7. DELETE /<int:pk>/cancel-loan-request/

**Purpose:** Cancel/delete a pending loan request (only pending loans can be cancelled).

**Required Permissions:** 
- `my-loan-requests` (delete)

**URL Parameters:**
- `pk`: Loan ID (integer)

**Returns:**
```json
{
  "message": "Loan request cancelled successfully"
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Employee not found
- `404 NOT_FOUND`: Loan request not found or cannot be cancelled (not pending)
- `204 NO_CONTENT`: Successfully cancelled
- `500 INTERNAL_SERVER_ERROR`: Server error

**Notes:**
- Only pending loans can be cancelled
- Regular employees can only cancel their own pending loans
- Admin can cancel any pending loan in their scope

---

### 8. GET /my-loan-summary/

**Purpose:** Get loan summary statistics for the currently logged-in employee.

**Required Permissions:** 
- `restricted` (view)

**Query Parameters:** None

**Returns:**
```json
{
  "total_loans": "integer",
  "pending_loans": "integer",
  "approved_loans": "integer",
  "active_loans": "integer",
  "completed_loans": "integer",
  "rejected_loans": "integer",
  "total_loan_amount": "decimal",
  "total_outstanding": "decimal",
  "total_paid": "decimal"
}
```

**Error Responses:**
- `500 INTERNAL_SERVER_ERROR`: Server error

**Notes:**
- `total_outstanding` includes only APPROVED and ACTIVE loans
- All amounts are aggregated from employee's loans

---

### 9. GET /loan-details-table/

**Purpose:** Get comprehensive loan details for the logged-in employee including repayment information and progress tracking.

**Required Permissions:** 
- `my-loan-requests` (view)

**Query Parameters:** None

**Returns:**
```json
{
  "employee_id": "string",
  "employee_name": "string",
  "total_loans": "integer",
  "active_loans_count": "integer",
  "completed_loans_count": "integer",
  "loans": [
    {
      "loan_id": "integer",
      "loan_type_name": "string",
      "loan_type_code": "string",
      "loan_amount": "decimal",
      "remaining_balance": "decimal",
      "monthly_installment": "decimal",
      "next_deduction_date": "YYYY-MM-DD or null",
      "loan_date": "YYYY-MM-DD",
      "repayment_start_date": "YYYY-MM-DD or null",
      "status": "string",
      "status_display": "string",
      "total_installments": "integer",
      "repayments_made": "integer",
      "remaining_installments": "integer",
      "total_paid": "decimal",
      "interest_rate": "decimal",
      "approved_at": "datetime or null",
      "approved_by": "string or null",
      "progress_percentage": "float"
    }
  ]
}
```

**Error Responses:**
- `400 BAD_REQUEST`: No employee found
- `500 INTERNAL_SERVER_ERROR`: Server error

**Notes:**
- Loans are ordered by created_at in descending order (most recent first)
- Next deduction date is calculated as 30 days from last repayment or repayment_start_date
- Progress percentage is calculated as (total_paid / loan_amount * 100)
- Includes all loans (current and past) for the employee