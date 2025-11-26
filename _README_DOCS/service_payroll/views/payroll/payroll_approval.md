# Payroll Approval ViewSet Documentation

## Overview
ViewSet for managing payroll approval workflows through multi-layer signatory approval system including approval, rejection, and status tracking.

## Endpoints

## Base URL: `api/service_payroll/payroll-approval/`

### 1. GET /fetch-all-approval-status/

**Purpose:** Fetch all approval layer statuses for a specific payroll run.

**Required Permissions:** 
- `payroll-approval` (view)
- `payroll-run-management` (view, finalize)

**Query Parameters:**
- `payroll_run_id`: Payroll Run ID (required)

**Returns:**
```json
[
  {
    "id": "integer",
    "payroll_run": "object",
    "signatory": "object",
    "status": "string",
    "action_by": "object or null",
    "comments": "object or null",
    "created_at": "datetime",
    "updated_at": "datetime"
  }
]
```

**Error Responses:**
- `400 BAD_REQUEST`: Missing payroll_run_id parameter
- `404 NOT_FOUND`: Payroll run not found
- `500 INTERNAL_SERVER_ERROR`: Server error

**Notes:**
- Returns all approval layers (Pending, Approved, Rejected) for the specified payroll run
- Results filtered by user's accessible companies

---

### 2. GET /fetch-all/

**Purpose:** Fetch all payroll approvals accessible to the current user based on their signatory role.

**Required Permissions:** 
- `payroll-approval` (view)

**Query Parameters:** None

**Returns:**
```json
[
  {
    "id": "integer",
    "payroll_run": "object",
    "signatory": "object",
    "status": "string",
    "action_by": "object or null",
    "comments": "object or null",
    "created_at": "datetime",
    "updated_at": "datetime"
  }
]
```

**Error Responses:**
- `400 BAD_REQUEST`: Employee profile not found
- `500 INTERNAL_SERVER_ERROR`: Server error

**Notes:**
- Returns approvals where current user is a signatory
- Superusers can see all approvals
- Regular users only see approvals for layers they are part of
- Automatically determines user's employee profile from username

---

### 3. GET /<int:pk>/fetch-approval/

**Purpose:** Fetch a single payroll approval record by ID.

**Required Permissions:** 
- `payroll-approval` (view)

**URL Parameters:**
- `pk`: Payroll Approval Layer ID (integer)

**Returns:**
```json
{
  "id": "integer",
  "payroll_run": "object",
  "signatory": "object",
  "status": "string",
  "action_by": "object or null",
  "comments": "object or null",
  "created_at": "datetime",
  "updated_at": "datetime"
}
```

**Error Responses:**
- `404 NOT_FOUND`: Approval record not found
- `500 INTERNAL_SERVER_ERROR`: Server error

---

### 4. POST /<int:pk>/approve/

**Purpose:** Approve a pending payroll approval layer.

**Required Permissions:** 
- `payroll-approval` (approve)

**URL Parameters:**
- `pk`: Payroll Approval Layer ID (integer)

**Body (application/json):**
```json
{
  "comment": "string (optional)"
}
```

**Returns:**
```json
{
  "message": "Approval granted successfully",
  "data": {
    "id": "integer",
    "payroll_run": "object",
    "signatory": "object",
    "status": "Approved",
    "action_by": "object",
    "comments": "object",
    "updated_at": "datetime"
  }
}
```

**Validation:**
- Approval status must be 'Pending'
- Payroll run status must be 'FINALIZED'
- User must be a signatory for this specific approval layer
- Previous layer must be approved (unless user is in highest layer)
- Top-most layer cannot be already approved

**Workflow:**
- If this is the **final/highest layer**:
  - Payroll run status changes to 'APPROVED'
  - All other layers marked as 'Approved' (override logic)
  - Financial updates processed (via PayrollApprovalUtil)
- If this is **not the final layer**:
  - Next approval layer is notified

**Error Responses:**
- `400 BAD_REQUEST`: Not in Pending status, payroll run not finalized, employee profile not found, previous layer not approved, or top layer already approved
- `403 FORBIDDEN`: User not authorized to approve this layer
- `500 INTERNAL_SERVER_ERROR`: Server error

**Notes:**
- Transaction is atomic with select_for_update lock
- Comments stored with timestamp
- action_by set to current employee
- Logs approval action with employee name and month

---

### 5. POST /<int:pk>/reject/

**Purpose:** Reject a pending payroll approval layer.

**Required Permissions:** 
- `payroll-approval` (reject)

**URL Parameters:**
- `pk`: Payroll Approval Layer ID (integer)

**Body (application/json):**
```json
{
  "comment": "string (optional)"
}
```

**Returns:**
```json
{
  "message": "Payroll rejected successfully",
  "data": {
    "id": "integer",
    "payroll_run": "object",
    "signatory": "object",
    "status": "Rejected",
    "action_by": "object",
    "comments": "object",
    "updated_at": "datetime"
  }
}
```

**Validation:**
- Approval status must be 'Pending'
- Payroll run status must be 'FINALIZED'
- User must be a signatory for this specific approval layer
- Previous layer must be approved (unless user is in highest layer)
- Top-most layer cannot be already rejected

**Workflow:**
- Approval layer status changes to 'Rejected'
- Payroll run status reverts to 'CALCULATED'
- Notification sent to users with payroll-run-management permissions (calculate, finalize)
- Allows payroll to be recalculated and resubmitted

**Error Responses:**
- `400 BAD_REQUEST`: Not in Pending status, payroll run not finalized, employee profile not found, previous layer not approved, or top layer already rejected
- `403 FORBIDDEN`: User not authorized to reject this layer
- `500 INTERNAL_SERVER_ERROR`: Server error

**Notes:**
- Transaction is atomic with select_for_update lock
- Comments stored with timestamp
- action_by set to current employee
- Sends notification with link to payroll run
- Logs rejection action with employee name and month
- Rejection resets the approval workflow

---

## Additional Notes

### Approval Flow Logic:
1. Payroll must be in 'FINALIZED' status before approval can begin
2. Approvals must proceed sequentially through layers (unless user is in highest layer)
3. Each layer can only be approved/rejected once
4. Final layer approval triggers:
   - Status change to 'APPROVED'
   - Financial processing
   - Override of all pending layers to 'Approved'
5. Rejection at any layer resets payroll to 'CALCULATED' status

### Authorization:
- Users can only approve/reject layers where they are signatories
- Highest layer signatories have special permissions
- Previous layer must be approved before current layer can act (hierarchical approval)

### Comments System:
- Comments stored as JSON object with timestamps
- Format: `{"YYYY-MM-DD HH:MM AM/PM": "comment text"}`
- Allows tracking of multiple comments over time

### Concurrency Control:
- Uses `select_for_update()` to prevent race conditions
- Double-checks status after lock acquisition
- Atomic transactions ensure consistency