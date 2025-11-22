# Employee Investments ViewSet Documentation

## Overview
ViewSet for managing employee investment declarations with multi-layer approval workflow, including creation, retrieval, updates, and deletion of investment records. Supports both employee self-service and administrative operations with comprehensive audit logging.

## Base URL
`api/employee/employee-investments/`

## Authentication & Permissions
- **Authentication:** Required for all endpoints (`IsAuthenticated`)
- **Permissions:** Endpoint-specific (detailed per endpoint below)

---

## Endpoints

### 1. GET /get_my_investments/
**Purpose:** Retrieve all investment declarations for the currently logged-in employee.

**Required Permission:** `['employee-investment']` with `['view']` action

**Authentication:** Required

**Query Parameters:** None

**Request Example:**
```http
GET /api/employee/employee-investments/get_my_investments/
Authorization: Bearer <token>
```

**Process:**
1. Identifies current user from authentication token
2. Retrieves associated employee profile using `username` (employee_id)
3. Returns 404 if no employee profile exists
4. Fetches all investments for the employee ordered by declaration date (descending)
5. Serializes investment data with request context
6. Logs READ action to audit trail

**Success Response:**
- **Status Code:** 200 OK
- **Content:**
```json
[
  {
    "id": 1,
    "employee": "EMP001",
    "investment_type": "PPF",
    "declaration_date": "2024-01-15",
    "amount": 50000,
    "declaration_status": "Pending",
    "proof_document": "http://example.com/media/investments/proof.pdf",
    ...
  }
]
```

**Error Responses:**
- **404 Not Found:** Employee profile not found
```json
  {
    "error": "Employee profile not found for current user"
  }
```
- **500 Internal Server Error:** Server error
```json
  {
    "error": "Error message"
  }
```

**Audit Log:**
- **Action:** READ
- **Model:** EmployeeInvestments
- **Record ID:** `my_investments_{employee_id}`

---

### 2. GET /fetch_all/
**Purpose:** Retrieve all employee investments (admin view) or only current user's investments (non-admin).

**Required Permission:** `['employee-investment']` with `['admin']` action

**Authentication:** Required

**Query Parameters:** None

**Request Example:**
```http
GET /api/employee/employee-investments/fetch_all/
Authorization: Bearer <token>
```

**Process:**
1. Retrieves base queryset filtered by user's company and location
2. Orders results by declaration date (descending)
3. For non-superuser accounts: filters to show only their own investments
4. For superuser accounts: returns all investments within company scope
5. Serializes data with request context
6. Logs READ action to audit trail

**Success Response:**
- **Status Code:** 200 OK
- **Content:**
```json
[
  {
    "id": 1,
    "employee": "EMP001",
    "investment_type": "PPF",
    "declaration_date": "2024-01-15",
    "amount": 50000,
    "declaration_status": "Pending",
    ...
  },
  {
    "id": 2,
    "employee": "EMP002",
    "investment_type": "ELSS",
    "declaration_date": "2024-01-14",
    "amount": 75000,
    "declaration_status": "Approved",
    ...
  }
]
```

**Access Control:**
- Superusers: View all investments in their company scope
- Regular users: View only their own investments

**Audit Log:**
- **Action:** READ
- **Model:** EmployeeInvestments
- **Record ID:** all

---

### 3. GET /{pk}/fetch_investment/
**Purpose:** Retrieve detailed information for a specific investment declaration.

**Required Permission:** `['restricted']` with `['view']` action

**Authentication:** Required

**Path Parameters:**
- `pk` (integer): Investment record ID

**Request Example:**
```http
GET /api/employee/employee-investments/123/fetch_investment/
Authorization: Bearer <token>
```

**Process:**
1. Fetches investment record by primary key
2. Returns 404 if investment not found
3. Serializes investment data with request context
4. Logs READ action to audit trail

**Success Response:**
- **Status Code:** 200 OK
- **Content:**
```json
{
  "id": 123,
  "employee": "EMP001",
  "investment_type": "PPF",
  "declaration_date": "2024-01-15",
  "amount": 50000,
  "declaration_status": "Pending",
  "proof_document": "http://example.com/media/investments/proof.pdf",
  "created_at": "2024-01-15T10:30:00Z",
  "updated_at": "2024-01-15T10:30:00Z",
  ...
}
```

**Error Responses:**
- **404 Not Found:** Investment record not found
- **500 Internal Server Error:** Server error
```json
  {
    "error": "Error message"
  }
```

**Audit Log:**
- **Action:** READ
- **Model:** EmployeeInvestments
- **Record ID:** {pk}

---

### 4. POST /create_employee_investment/
**Purpose:** Create a new employee investment declaration with automatic signatory approval workflow initialization.

**Required Permission:** `['employee-investment']` with `['create']` action

**Authentication:** Required

**Request Body:**
```json
{
  "employee_id": "EMP001",
  "investment_type": "PPF",
  "amount": 50000,
  "declaration_date": "2024-01-15",
  "proof_document": "<file>",
  "remarks": "Annual investment declaration"
}
```

**Required Fields:**
- `employee_id` (string): Employee ID

**Request Example:**
```http
POST /api/employee/employee-investments/create_employee_investment/
Authorization: Bearer <token>
Content-Type: application/json

{
  "employee_id": "EMP001",
  "investment_type": "PPF",
  "amount": 50000,
  "declaration_date": "2024-01-15"
}
```

**Process:**
1. Validates employee_id presence in request
2. Retrieves user's company and location scope
3. Verifies employee exists and user has authorization
4. Checks for configured signatory layers for employee's company
5. Validates investment data using serializer
6. Creates investment record
7. **Atomic Transaction:**
   - Creates approval records for each signatory layer with 'Pending' status
   - Identifies lowest signatory layer
   - Sends notifications to all signatories in lowest layer
8. Logs CREATE action to audit trail

**Signatory Workflow:**
- Automatically creates approval records for all configured layers
- Notifies signatories in the first (lowest) layer
- Generates notification with link to approval interface
- Notification includes employee name and investment type

**Success Response:**
- **Status Code:** 201 Created
- **Content:**
```json
{
  "id": 124,
  "employee": "EMP001",
  "investment_type": "PPF",
  "amount": 50000,
  "declaration_date": "2024-01-15",
  "declaration_status": "Pending",
  "created_at": "2024-01-15T10:30:00Z",
  ...
}
```

**Error Responses:**
- **400 Bad Request:** Missing employee_id
```json
  {
    "error": "Employee ID is required"
  }
```
- **400 Bad Request:** No signatory layers configured
```json
  {
    "error": "No Investment signatory records found."
  }
```
- **400 Bad Request:** Validation errors
```json
  {
    "field_name": ["Error message"]
  }
```
- **404 Not Found:** Employee not found or unauthorized
```json
  {
    "error": "Employee not found or not authorized"
  }
```
- **500 Internal Server Error:** Server error
```json
  {
    "error": "Error message"
  }
```

**Notification Details:**
- **Title:** "Investment Approval Required - Employee: {employee_name}"
- **Description:** "Investment Approval required for employee {employee_name} for investment type - {investment_type}"
- **Link:** `/investment/investment-approval?id={approval_layer_id}`
- **Recipients:** All signatories in the lowest approval layer

**Audit Log:**
- **Action:** CREATE
- **Model:** EmployeeInvestments
- **Record ID:** {new_investment_id}

---

### 5. PUT /{pk}/update_employee_investment/
**Purpose:** Update an existing employee investment declaration (only if not yet approved/rejected).

**Required Permission:** `['employee-investment']` with `['update']` action

**Authentication:** Required

**Path Parameters:**
- `pk` (integer): Investment record ID

**Request Body:** (Partial update supported)
```json
{
  "amount": 55000,
  "remarks": "Updated investment amount",
  "proof_document": "<new_file>"
}
```

**Request Example:**
```http
PUT /api/employee/employee-investments/123/update_employee_investment/
Authorization: Bearer <token>
Content-Type: application/json

{
  "amount": 55000,
  "remarks": "Updated investment amount"
}
```

**Process:**
1. Fetches investment record by primary key
2. Returns 404 if investment not found
3. Checks if any signatory has approved or rejected
4. Returns error if approval/rejection exists (cannot edit)
5. Validates update data using serializer (partial update supported)
6. Updates investment record
7. Logs UPDATE action to audit trail

**Business Rules:**
- Cannot update investments that have been approved by any signatory layer
- Cannot update investments that have been rejected by any signatory layer
- Supports partial updates (only provided fields are updated)

**Success Response:**
- **Status Code:** 200 OK
- **Content:**
```json
{
  "id": 123,
  "employee": "EMP001",
  "investment_type": "PPF",
  "amount": 55000,
  "declaration_date": "2024-01-15",
  "declaration_status": "Pending",
  "remarks": "Updated investment amount",
  "updated_at": "2024-01-16T09:15:00Z",
  ...
}
```

**Error Responses:**
- **400 Bad Request:** Investment already approved/rejected
```json
  {
    "error": "Cannot edit as already approved/rejected by signatory layers"
  }
```
- **400 Bad Request:** Validation errors
```json
  {
    "field_name": ["Error message"]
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
- **Action:** UPDATE
- **Model:** EmployeeInvestments
- **Record ID:** {pk}

---

### 6. DELETE /{pk}/delete_employee_investment/
**Purpose:** Delete an employee investment declaration (only if not approved/rejected).

**Required Permission:** `['employee-investment']` with `['delete']` action

**Authentication:** Required

**Path Parameters:**
- `pk` (integer): Investment record ID

**Request Example:**
```http
DELETE /api/employee/employee-investments/123/delete_employee_investment/
Authorization: Bearer <token>
```

**Process:**
1. Fetches investment record by primary key
2. Returns 404 if investment not found
3. Validates declaration_status is not 'Approved' or 'Rejected'
4. Logs DELETE action to audit trail
5. Deletes investment record (cascades to related approval records)

**Business Rules:**
- Cannot delete investments with status 'Approved'
- Cannot delete investments with status 'Rejected'
- Only pending or draft investments can be deleted

**Success Response:**
- **Status Code:** 200 OK
- **Content:**
```json
{
  "message": "Employee investment deleted successfully"
}
```

**Error Responses:**
- **400 Bad Request:** Investment already approved/rejected
```json
  {
    "error": "Cannot delete approved/rejected investments"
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
- **Action:** DELETE
- **Model:** EmployeeInvestments
- **Record ID:** {pk}

---

## Security & Access Control

### Company-Based Filtering
- Users can only access investments from their assigned companies
- Location-based filtering applied via `PrivateUserData` utility

### Permission Matrix

| Action | Permission Required | Scope |
|--------|-------------------|-------|
| View own investments | `employee-investment:view` | Current user only |
| View all investments | `employee-investment:admin` | Company scope (superuser: all, regular: own) |
| View specific investment | `restricted:view` | No additional filtering |
| Create investment | `employee-investment:create` | Company scope |
| Update investment | `employee-investment:update` | No restrictions |
| Delete investment | `employee-investment:delete` | No restrictions |

### Business Rule Enforcement
- Edits blocked after any approval/rejection
- Deletions blocked for approved/rejected investments
- Employee profile required for all operations

---

## Audit Logging

All operations are logged via `AuditLogMixin` with:
- **User:** Request user
- **Action:** CREATE/READ/UPDATE/DELETE
- **Model:** EmployeeInvestments
- **Record ID:** Affected record identifier
- **Timestamp:** Automatic

---

## Integration Points

### Notification Service
- **Service:** `notification_service`
- **Methods Used:**
  - `create_notification()`: Creates notification record
  - `send_to_user()`: Sends to specific employee
  - `generate_link()`: Creates frontend link

### Audit Trail
- **Mixin:** `AuditLogMixin`
- **Method:** `log_action()`
- **Records:** User, action type, model, record ID, timestamp

### Permission Management
- **Decorator:** `@require_permission`
- **Validates:** User has required permission for action

---

## Notes

- All endpoints return JSON responses
- Date fields use ISO 8601 format
- File uploads handled via multipart/form-data
- Transaction atomicity ensures data consistency for approval workflow
- Cascade deletion removes related approval records
- Serializer context includes request for URL generation