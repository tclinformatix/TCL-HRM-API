# Loan Approval ViewSet Documentation

## Overview
ViewSet for loan approval and rejection management by managers/HR including bulk operations, delegation, and approval tracking.

## Endpoints

## Base URL: `api/service_payroll/loan-approvals/`

### 1. GET /pending-requests/

**Purpose:** Get all pending loan requests that require approval/review.

**Required Permissions:** 
- `restricted` (view)

**Query Parameters:**
- `department_id`: Filter by department ID (optional)
- `location_id`: Filter by location ID (optional)

**Returns:**
```json
[
  {
    "id": "integer",
    "employee": "object",
    "loan_type": "object",
    "loan_amount": "decimal",
    "interest_rate": "decimal",
    "repayment_period_months": "integer",
    "installment_amount": "decimal",
    "total_installments": "integer",
    "loan_date": "YYYY-MM-DD",
    "repayment_start_date": "YYYY-MM-DD",
    "status": "PENDING",
    "remarks": "string or null",
    "created_at": "datetime"
  }
]
```

**Error Responses:**
- `500 INTERNAL_SERVER_ERROR`: Server error

**Notes:**
- Results filtered by user's accessible companies and locations
- Ordered by created_at (oldest first)
- Can be filtered by department or location

---

### 2. POST /<int:pk>/approve-loan/

**Purpose:** Approve a pending loan request with optional custom terms.

**Required Permissions:** 
- `restricted` (view)

**URL Parameters:**
- `pk`: Loan ID (integer)

**Body (application/json):**
```json
{
  "remarks": "string (optional)",
  "approved_by": "employee_id (optional)",
  "custom_terms": {
    "custom_interest_rate": "decimal (optional)",
    "custom_installments": "integer (optional)"
  }
}
```

**Returns:**
```json
{
  "message": "Loan approved successfully",
  "loan": {
    "id": "integer",
    "employee": "object",
    "loan_type": "object",
    "loan_amount": "decimal",
    "interest_rate": "decimal",
    "status": "APPROVED",
    "approved_by": "object",
    "approved_at": "datetime",
    "remarks": "string",
    "installment_amount": "decimal",
    "total_installments": "integer"
  }
}
```

**Error Responses:**
- `404 NOT_FOUND`: Pending loan request not found
- `500 INTERNAL_SERVER_ERROR`: Server error

**Notes:**
- Only pending loans can be approved
- Approver is automatically set from logged-in user's employee profile
- Custom terms can override interest rate and installment count
- If custom_installments provided, installment_amount is recalculated
- approved_at timestamp is automatically set
- Logs approval action with change tracking

---

### 3. POST /<int:pk>/reject-loan/

**Purpose:** Reject a pending loan request with a mandatory reason.

**Required Permissions:** 
- `restricted` (view)

**URL Parameters:**
- `pk`: Loan ID (integer)

**Body (application/json):**
```json
{
  "rejection_reason": "string (required)"
}
```

**Returns:**
```json
{
  "message": "Loan rejected successfully",
  "loan": {
    "id": "integer",
    "employee": "object",
    "loan_type": "object",
    "loan_amount": "decimal",
    "status": "REJECTED",
    "remarks": "string"
  }
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Rejection reason is required
- `404 NOT_FOUND`: Pending loan request not found
- `500 INTERNAL_SERVER_ERROR`: Server error

**Notes:**
- Only pending loans can be rejected
- rejection_reason is mandatory
- Reviewer information is appended to remarks
- Logs rejection action with change tracking

---

### 4. POST /<int:pk>/request-more-info/

**Purpose:** Request additional information from employee for a pending loan.

**Required Permissions:** 
- `restricted` (view)

**URL Parameters:**
- `pk`: Loan ID (integer)

**Body (application/json):**
```json
{
  "info_request": "string (required)"
}
```

**Returns:**
```json
{
  "message": "Information request sent to employee",
  "loan": {
    "id": "integer",
    "employee": "object",
    "loan_type": "object",
    "status": "PENDING",
    "remarks": "string"
  }
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Information request message is required
- `404 NOT_FOUND`: Pending loan request not found
- `500 INTERNAL_SERVER_ERROR`: Server error

**Notes:**
- Only pending loans can have info requested
- Info request is appended to remarks with timestamp and reviewer name
- Loan status remains PENDING
- Multiple info requests can be added

---

### 5. POST /bulk-approve/

**Purpose:** Approve multiple loan requests at once.

**Required Permissions:** 
- `restricted` (view)

**Body (application/json):**
```json
{
  "loan_ids": ["array of integers (required)"],
  "remarks": "string (optional, default: 'Bulk approved')"
}
```

**Returns:**
```json
{
  "message": "Bulk approval completed",
  "approved_count": "integer",
  "approved_loans": ["array of approved loan IDs"],
  "failed_count": "integer",
  "failed_loans": [
    {
      "loan_id": "integer",
      "error": "string"
    }
  ]
}
```

**Error Responses:**
- `400 BAD_REQUEST`: loan_ids list is required or some loans not found/not pending
- `500 INTERNAL_SERVER_ERROR`: Server error

**Notes:**
- All specified loans must be pending and accessible to user
- Transaction is atomic - if validation fails, none are approved
- Approver automatically set from logged-in user
- approved_at timestamp set for all loans
- Each approval is logged individually

---

### 6. POST /bulk-reject/

**Purpose:** Reject multiple loan requests at once.

**Required Permissions:** 
- `restricted` (view)

**Body (application/json):**
```json
{
  "loan_ids": ["array of integers (required)"],
  "rejection_reason": "string (required)"
}
```

**Returns:**
```json
{
  "message": "Bulk rejection completed",
  "rejected_count": "integer",
  "rejected_loans": ["array of rejected loan IDs"],
  "failed_count": "integer",
  "failed_loans": [
    {
      "loan_id": "integer",
      "error": "string"
    }
  ]
}
```

**Error Responses:**
- `400 BAD_REQUEST`: loan_ids list is required, rejection_reason is required, or some loans not found/not pending
- `500 INTERNAL_SERVER_ERROR`: Server error

**Notes:**
- All specified loans must be pending and accessible to user
- Transaction is atomic - if validation fails, none are rejected
- rejection_reason is mandatory for bulk rejection
- Same rejection reason applies to all loans
- Each rejection is logged individually

---

### 7. GET /approval-dashboard/

**Purpose:** Get comprehensive dashboard data for loan approvals including statistics and recent activities.

**Required Permissions:** 
- `restricted` (view)

**Query Parameters:** None

**Returns:**
```json
{
  "stats": {
    "total_requests": "integer",
    "pending_requests": "integer",
    "approved_today": "integer",
    "rejected_today": "integer",
    "pending_by_type": [
      {
        "loan_type__loan_name": "string",
        "count": "integer"
      }
    ],
    "pending_by_amount": "decimal",
    "oldest_pending": "object or null"
  },
  "recent_activities": [
    {
      "id": "integer",
      "employee": "object",
      "loan_type": "object",
      "loan_amount": "decimal",
      "status": "string",
      "updated_at": "datetime"
    }
  ]
}
```

**Error Responses:**
- `500 INTERNAL_SERVER_ERROR`: Server error

**Notes:**
- Stats filtered by user's accessible companies and locations
- recent_activities includes approved/rejected loans from last 7 days
- Maximum 10 recent activities returned
- oldest_pending shows the longest-waiting pending request
- pending_by_amount is total amount of all pending loans

---

### 8. GET /my-approvals/

**Purpose:** Get loans approved or rejected by the currently logged-in user.

**Required Permissions:** 
- `restricted` (view)

**Query Parameters:**
- `date_from`: Filter by approved date from (YYYY-MM-DD, optional)
- `date_to`: Filter by approved date to (YYYY-MM-DD, optional)

**Returns:**
```json
[
  {
    "id": "integer",
    "employee": "object",
    "loan_type": "object",
    "loan_amount": "decimal",
    "status": "string",
    "approved_by": "object",
    "approved_at": "datetime",
    "remarks": "string"
  }
]
```

**Error Responses:**
- `400 BAD_REQUEST`: User does not have an employee profile
- `500 INTERNAL_SERVER_ERROR`: Server error

**Notes:**
- Requires user to have an employee profile
- Results ordered by approved_at in descending order (most recent first)
- Can be filtered by date range
- Shows only loans approved/rejected by current user

---

### 9. POST /<int:pk>/delegate-approval/

**Purpose:** Delegate loan approval responsibility to another employee.

**Required Permissions:** 
- `restricted` (view)

**URL Parameters:**
- `pk`: Loan ID (integer)

**Body (application/json):**
```json
{
  "delegate_to": "employee_id (required)",
  "reason": "string (optional)"
}
```

**Returns:**
```json
{
  "message": "Loan delegated to [Employee Name]",
  "loan": {
    "id": "integer",
    "employee": "object",
    "loan_type": "object",
    "status": "PENDING",
    "remarks": "string"
  }
}
```

**Error Responses:**
- `400 BAD_REQUEST`: delegate_to employee ID is required
- `404 NOT_FOUND`: Pending loan request not found or delegate employee not found
- `500 INTERNAL_SERVER_ERROR`: Server error

**Notes:**
- Only pending loans can be delegated
- delegate_to must be a valid employee ID
- Delegation information is appended to remarks with timestamp
- Includes delegator name, delegate name, and optional reason
- Loan status remains PENDING
- Logs delegation action with change tracking