# Investment Signatory Approval ViewSet Documentation

## Overview
ViewSet for managing investment approval workflow across multiple signatory layers. Handles approval/rejection actions, authorization checks, layer-by-layer progression, and automated notifications throughout the approval process.

## Base URL
`api/employee/investments/`

## Authentication & Permissions
- **Authentication:** Required for all endpoints (`IsAuthenticated`)
- **Permissions:** Endpoint-specific (detailed per endpoint below)

---

## Endpoints

### 1. GET /fetch_all_investment_approval_status/
**Purpose:** Retrieve all approval records for a specific employee investment.

**Required Permission:** `['investment-approval']` with `['view']` action

**Authentication:** Required

**Query Parameters:**
- `employee_investment_id` (required): Investment record ID

**Request Example:**
```http
GET /api/employee/investment-signatory-approval/fetch_all_investment_approval_status/?employee_investment_id=123
Authorization: Bearer <token>
```

**Process:**
1. Validates employee_investment_id parameter
2. Fetches investment record
3. Retrieves all approval records for the investment
4. Filters by company scope and status (Pending/Approved/Rejected)
5. Serializes approval data
6. Logs READ action to audit trail

**Success Response:**
- **Status Code:** 200 OK
- **Content:**
```json
[
  {
    "id": 1,
    "investment": 123,
    "signatory_layer": 1,
    "approval_status": "Approved",
    "action_by": "EMP001",
    "comments": "Approved",
    "created_at": "2024-01-15T10:30:00Z",
    ...
  },
  {
    "id": 2,
    "investment": 123,
    "signatory_layer": 2,
    "approval_status": "Pending",
    "action_by": null,
    "comments": "",
    "created_at": "2024-01-15T10:30:00Z",
    ...
  }
]
```

**Error Responses:**
- **400 Bad Request:** Missing employee_investment_id
```json
  {
    "error": "employee_investment_id is required"
  }
```
- **404 Not Found:** Investment record not found
- **500 Internal Server Error:** Server error
```json
  {
    "error": "Error message"
  }
```

**Audit Log:**
- **Action:** READ
- **Model:** InvestmentSignatoryApprovalLayer
- **Record ID:** all

---

### 2. GET /fetch_all/
**Purpose:** Retrieve all investment approval records accessible to the current user based on their signatory role.

**Required Permission:** `['investment-approval']` with `['view']` action

**Authentication:** Required

**Query Parameters:** None

**Request Example:**
```http
GET /api/employee/investment-signatory-approval/fetch_all/
Authorization: Bearer <token>
```

**Process:**
1. Identifies current user's employee profile
2. Returns error if employee profile not found
3. Checks if employee is in any signatory layers
4. Filters approvals to show only those where user is a signatory
5. If superuser: returns all approvals in company scope
6. Serializes approval data
7. Logs READ action to audit trail

**Success Response:**
- **Status Code:** 200 OK
- **Content:**
```json
[
  {
    "id": 1,
    "investment": 123,
    "signatory_layer": 2,
    "approval_status": "Pending",
    "action_by": null,
    "comments": "",
    "created_at": "2024-01-15T10:30:00Z",
    ...
  },
  {
    "id": 2,
    "investment": 124,
    "signatory_layer": 2,
    "approval_status": "Approved",
    "action_by": "EMP001",
    "comments": "Looks good",
    "created_at": "2024-01-14T09:20:00Z",
    ...
  }
]
```

**Error Responses:**
- **400 Bad Request:** Employee profile not found
```json
  {
    "error": "Employee profile not found"
  }
```

**Access Control:**
- Regular users: View only approvals where they are signatories
- Superusers: View all approvals in company scope

**Audit Log:**
- **Action:** READ
- **Model:** InvestmentSignatoryApprovalLayer
- **Record ID:** all

---

### 3. GET /{pk}/fetch_approval/
**Purpose:** Retrieve detailed information for a specific approval record.

**Required Permission:** `['investment-approval']` with `['view']` action

**Authentication:** Required

**Path Parameters:**
- `pk` (integer): Approval record ID

**Request Example:**
```http
GET /api/employee/investment-signatory-approval/123/fetch_approval/
Authorization: Bearer <token>
```

**Process:**
1. Fetches approval record by primary key
2. Returns 404 if record not found
3. Serializes approval data
4. Logs READ action to audit trail

**Success Response:**
- **Status Code:** 200 OK
- **Content:**
```json
{
  "id": 123,
  "investment": 456,
  "signatory_layer": 2,
  "approval_status": "Pending",
  "action_by": null,
  "comments": "",
  "created_at": "2024-01-15T10:30:00Z",
  "updated_at": "2024-01-15T10:30:00Z",
  ...
}
```

**Error Responses:**
- **404 Not Found:** Approval record not found
- **500 Internal Server Error:** Server error
```json
  {
    "error": "Error message"
  }
```

**Audit Log:**
- **Action:** READ
- **Model:** InvestmentSignatoryApprovalLayer
- **Record ID:** {pk}

---

### 4. POST /{pk}/approve/
**Purpose:** Approve an investment at the current signatory layer with layer progression and notification logic.

**Required Permission:** `['investment-approval']` with `['approve']` action

**Authentication:** Required

**Path Parameters:**
- `pk` (integer): Approval record ID

**Request Body:**
```json
{
  "comments": "Approved - looks good"
}
```

**Optional Fields:**
- `comments` (string): Approver's comments

**Request Example:**
```http
POST /api/employee/investment-signatory-approval/123/approve/
Authorization: Bearer <token>
Content-Type: application/json

{
  "comments": "Approved"
}
```

**Process:**
1. Fetches approval record
2. Validates approval status is 'Pending'
3. Retrieves current employee profile
4. Verifies user is authorized signatory for this specific layer
5. Checks if previous layer has been approved (if not highest layer)
6. Validates top layer hasn't already approved
7. **Atomic Transaction:**
   - Locks approval record for update
   - Updates approval status to 'Approved'
   - Records comments and action_by employee
   - If final/highest layer:
     - Updates investment declaration_status to 'Approved'
     - Marks all other layers as 'Approved' (override logic)
     - Notifies employee of final approval
   - If not final layer:
     - Notifies next layer signatories
8. Logs APPROVE action to audit trail

**Authorization Checks:**
- User must be in signatory_employee list for the layer
- Previous layer must be approved (unless user is in highest layer)
- Approval status must be 'Pending'
- Top layer must not have already approved

**Success Response:**
- **Status Code:** 200 OK
- **Content:**
```json
{
  "message": "Approval granted successfully",
  "data": {
    "id": 123,
    "investment": 456,
    "signatory_layer": 2,
    "approval_status": "Approved",
    "action_by": "EMP001",
    "comments": "Approved",
    "updated_at": "2024-01-16T09:15:00Z",
    ...
  }
}
```

**Error Responses:**
- **400 Bad Request:** Not in Pending status
```json
  {
    "error": "Cannot approve as not in Pending status"
  }
```
- **400 Bad Request:** Employee profile not found
```json
  {
    "error": "Employee profile not found"
  }
```
- **400 Bad Request:** Previous layer not approved
```json
  {
    "error": "Previous layer approval is still pending. You cannot approve now."
  }
```
- **400 Bad Request:** Top layer already approved
```json
  {
    "error": "Cannot approve now, top layer has approved the request"
  }
```
- **400 Bad Request:** Already processed (race condition)
```json
  {
    "error": "This layer has already been processed"
  }
```
- **403 Forbidden:** Not authorized signatory
```json
  {
    "error": "You are not authorized to approve this investment layer."
  }
```
- **500 Internal Server Error:** Server error
```json
  {
    "error": "Error message"
  }
```

**Notification Logic:**
- **Final Approval:**
  - **Recipient:** Investment employee
  - **Title:** "Investments Approved"
  - **Description:** "Your declaration for the investment - {investment_type} has been approved."
  - **Link:** `/employees/employee-investment?id={investment_id}`

- **Non-Final Approval:**
  - **Recipients:** All signatories in next layer
  - **Title:** "Investment Approval Required - Employee: {employee_name}"
  - **Description:** "Investment Request of type- {investment_type} for employee - {employee_name}, requires your approval."
  - **Link:** `/investment/investment-approval?id={approval_layer_id}`

**Audit Log:**
- **Action:** APPROVE
- **Model:** InvestmentSignatoryApprovalLayer
- **Record ID:** {pk}
- **Changes:** Detailed action description with employee names and investment type

---

### 5. POST /{pk}/reject/
**Purpose:** Reject an investment at the current signatory layer with immediate notification to employee.

**Required Permission:** `['investment-approval']` with `['reject']` action

**Authentication:** Required

**Path Parameters:**
- `pk` (integer): Approval record ID

**Request Body:**
```json
{
  "comments": "Missing required documentation"
}
```

**Optional Fields:**
- `comments` (string): Rejection reason

**Request Example:**
```http
POST /api/employee/investment-signatory-approval/123/reject/
Authorization: Bearer <token>
Content-Type: application/json

{
  "comments": "Please provide proper proof documents"
}
```

**Process:**
1. Fetches approval record
2. Validates approval status is 'Pending'
3. Retrieves current employee profile
4. Verifies user is authorized signatory for this specific layer
5. Checks if previous layer has been approved (if not highest layer)
6. Validates top layer hasn't already rejected
7. **Atomic Transaction:**
   - Locks approval record for update
   - Updates approval status to 'Rejected'
   - Records comments and action_by employee
   - Updates investment declaration_status to 'Rejected'
   - Notifies employee of rejection
8. Logs REJECT action to audit trail

**Authorization Checks:**
- User must be in signatory_employee list for the layer
- Previous layer must be approved (unless user is in highest layer)
- Approval status must be 'Pending'
- Top layer must not have already rejected

**Success Response:**
- **Status Code:** 200 OK
- **Content:**
```json
{
  "message": "Investment rejected successfully",
  "data": {
    "id": 123,
    "investment": 456,
    "signatory_layer": 2,
    "approval_status": "Rejected",
    "action_by": "EMP001",
    "comments": "Please provide proper proof documents",
    "updated_at": "2024-01-16T09:15:00Z",
    ...
  }
}
```

**Error Responses:**
- **400 Bad Request:** Not in Pending status
```json
  {
    "error": "Cannot reject as not in Pending status"
  }
```
- **400 Bad Request:** Employee profile not found
```json
  {
    "error": "Employee profile not found"
  }
```
- **400 Bad Request:** Previous layer not approved
```json
  {
    "error": "Previous layer approval is still pending. You cannot reject now."
  }
```
- **400 Bad Request:** Top layer already rejected
```json
  {
    "error": "Cannot approve now, top layer has rejected the request"
  }
```
- **400 Bad Request:** Already processed (race condition)
```json
  {
    "error": "This layer has already been processed"
  }
```
- **403 Forbidden:** Not authorized signatory
```json
  {
    "error": "You are not authorized to reject this investment layer."
  }
```
- **500 Internal Server Error:** Server error
```json
  {
    "error": "Error message"
  }
```

**Notification Details:**
- **Recipient:** Investment employee
- **Title:** "Your request for the investment has been rejected"
- **Description:** "Signatory layer - {approver_name} has rejected your investment request - {investment_type}."
- **Link:** `/employees/employee-investment?id={investment_id}`

**Audit Log:**
- **Action:** REJECT
- **Model:** InvestmentSignatoryApprovalLayer
- **Record ID:** {pk}
- **Changes:** Detailed action description with employee names and investment type

---

## Approval Workflow Logic

### Layer Progression Rules
1. **Sequential Approval:** Lower layers must approve before higher layers can act
2. **Highest Layer Override:** Users in highest layer can approve/reject without waiting for previous layers
3. **Final Approval:** When highest layer approves, all pending layers are automatically marked as approved
4. **Immediate Rejection:** Any layer rejection immediately marks investment as rejected

### Concurrency Protection
- Uses `select_for_update()` to lock approval records during transaction
- Prevents race conditions when multiple signatories act simultaneously
- Re-validates status after lock acquisition

### Authorization Hierarchy
1. Employee must have profile in system
2. Employee must be in signatory_employee list for specific layer
3. Previous layer must be approved (unless employee is in highest layer)
4. Approval status must be 'Pending'

---

## Security & Access Control

### Company-Based Filtering
- Users can only access approvals from their assigned companies
- Filtering applied via `PrivateUserData` utility

### Permission Matrix

| Action | Permission Required | Scope |
|--------|-------------------|-------|
| View all approvals (by investment) | `investment-approval:view` | Company scope |
| View user's approvals | `investment-approval:view` | Signatory-based filtering |
| View specific approval | `investment-approval:view` | No additional filtering |
| Approve investment | `investment-approval:approve` | Must be layer signatory |
| Reject investment | `investment-approval:reject` | Must be layer signatory |

### Business Rule Enforcement
- Only signatories of specific layer can approve/reject that layer
- Sequential layer approval enforced (except for highest layer)
- Race condition protection via database locks
- Status validation before any action

---

## Audit Logging

All operations are logged via `AuditLogMixin` with:
- **User:** Request user
- **Action:** READ/APPROVE/REJECT
- **Model:** InvestmentSignatoryApprovalLayer
- **Record ID:** Affected record identifier
- **Changes:** Detailed description (for approve/reject actions)
- **Timestamp:** Automatic

---

## Integration Points

### Notification Service
- **Service:** `notification_service`
- **Methods Used:**
  - `create_notification()`: Creates notification record
  - `send_to_user()`: Sends to specific employee
  - `generate_link()`: Creates frontend link
- **Notification Types:**
  - Next layer approval required
  - Final approval granted
  - Investment rejected

### Helper Methods

#### `_notify_next_approval_layer(investment)`
**Purpose:** Send notifications to all signatories in the next pending approval layer.

**Process:**
1. Gets current approval layer employees
2. Gets current approval layer record
3. Generates notification link
4. Sends notification to each signatory

---

## Notes

- All endpoints return JSON responses
- Transaction atomicity ensures data consistency
- Database locks prevent concurrent approval conflicts
- Approval override logic for final layer ensures all layers show as approved
- Comments are optional but recommended for audit trail
- Layer validation uses helper methods from models (`is_previous_layer_approved()`, `_get_highest_layer()`)