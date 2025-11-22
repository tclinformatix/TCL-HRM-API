# Investment Signatory Layer ViewSet Documentation

## Overview
ViewSet for managing investment approval signatory layers with multi-level hierarchy configuration. Handles creation, retrieval, updates, and deletion of signatory layer records that define the approval workflow for employee investments.

## Base URL
`api/employee/investments/`

## Authentication & Permissions
- **Authentication:** Required for all endpoints (`IsAuthenticated`)
- **Permissions:** Endpoint-specific (detailed per endpoint below)

---

## Endpoints

### 1. GET /fetch_all/
**Purpose:** Retrieve all investment signatory layers for user's accessible companies.

**Required Permission:** `['investment-signatory']` with `['view']` action

**Authentication:** Required

**Query Parameters:** None

**Request Example:**
```http
GET /api/employee/investment-signatory-layer/fetch_all/
Authorization: Bearer <token>
```

**Process:**
1. Retrieves user's company and location scope
2. Filters signatory layers by accessible companies
3. Orders results by signatory_layer (descending)
4. Serializes data
5. Logs READ action to audit trail

**Success Response:**
- **Status Code:** 200 OK
- **Content:**
```json
[
  {
    "id": 1,
    "company": 1,
    "signatory_layer": 3,
    "signatory_employee": ["EMP001", "EMP002"],
    "created_at": "2024-01-15T10:30:00Z",
    ...
  },
  {
    "id": 2,
    "company": 1,
    "signatory_layer": 2,
    "signatory_employee": ["EMP003", "EMP004"],
    "created_at": "2024-01-14T09:20:00Z",
    ...
  }
]
```

**Audit Log:**
- **Action:** READ
- **Model:** InvestmentSignatoryLayer
- **Record ID:** all

---

### 2. GET /{pk}/fetch_signatory_layer/
**Purpose:** Retrieve detailed information for a specific signatory layer.

**Required Permission:** `['restricted']` with `['view']` action

**Authentication:** Required

**Path Parameters:**
- `pk` (integer): Signatory layer record ID

**Request Example:**
```http
GET /api/employee/investment-signatory-layer/123/fetch_signatory_layer/
Authorization: Bearer <token>
```

**Process:**
1. Fetches signatory layer record by primary key
2. Returns 404 if record not found
3. Serializes signatory layer data
4. Logs READ action to audit trail

**Success Response:**
- **Status Code:** 200 OK
- **Content:**
```json
{
  "id": 123,
  "company": 1,
  "signatory_layer": 2,
  "signatory_employee": ["EMP001", "EMP002", "EMP003"],
  "created_at": "2024-01-15T10:30:00Z",
  "updated_at": "2024-01-15T10:30:00Z",
  ...
}
```

**Error Responses:**
- **404 Not Found:** Signatory layer record not found
- **500 Internal Server Error:** Server error
```json
  {
    "error": "Error message"
  }
```

**Audit Log:**
- **Action:** READ
- **Model:** InvestmentSignatoryLayer
- **Record ID:** {pk}

---

### 3. POST /create_investment_signatory_layer/
**Purpose:** Create a new investment signatory layer with assigned employees.

**Required Permission:** `['investment-signatory']` with `['create']` action

**Authentication:** Required

**Request Body:**
```json
{
  "company_id": 1,
  "signatory_layer": 2,
  "employee_ids": ["EMP001", "EMP002", "EMP003"]
}
```

**Required Fields:**
- `company_id` (integer): Company ID
- `signatory_layer` (integer): Layer number in approval hierarchy
- `employee_ids` (array): List of employee IDs for this layer

**Request Example:**
```http
POST /api/employee/investment-signatory-layer/create_investment_signatory_layer/
Authorization: Bearer <token>
Content-Type: application/json

{
  "company_id": 1,
  "signatory_layer": 2,
  "employee_ids": ["EMP001", "EMP002"]
}
```

**Process:**
1. Validates required fields (company_id, signatory_layer, employee_ids)
2. Fetches employee records matching provided employee IDs
3. Retrieves company object
4. Prepares serializer data with company ID and employee list
5. Validates and saves signatory layer
6. Logs CREATE action to audit trail

**Success Response:**
- **Status Code:** 201 Created
- **Content:**
```json
{
  "id": 124,
  "company": 1,
  "signatory_layer": 2,
  "signatory_employee": ["EMP001", "EMP002"],
  "created_at": "2024-01-15T10:30:00Z",
  ...
}
```

**Error Responses:**
- **400 Bad Request:** Missing company_id
```json
  {
    "error": "Company id is required"
  }
```
- **400 Bad Request:** Missing signatory_layer
```json
  {
    "error": "Signatory layer number is required"
  }
```
- **400 Bad Request:** Missing employee_ids
```json
  {
    "error": "Employee list for signatory layer is required"
  }
```
- **500 Internal Server Error:** Server error
```json
  {
    "error": "Error message"
  }
```

**Audit Log:**
- **Action:** CREATE
- **Model:** InvestmentSignatoryLayer
- **Record ID:** {new_layer_id}

---

### 4. PUT /{pk}/update_investment_signatory_layer/
**Purpose:** Update an existing investment signatory layer (partial update supported).

**Required Permission:** `['investment-signatory']` with `['update']` action

**Authentication:** Required

**Path Parameters:**
- `pk` (integer): Signatory layer record ID

**Request Body:** (All fields optional for partial update)
```json
{
  "company_id": 1,
  "signatory_layer": 3,
  "employee_ids": ["EMP001", "EMP004", "EMP005"]
}
```

**Request Example:**
```http
PUT /api/employee/investment-signatory-layer/123/update_investment_signatory_layer/
Authorization: Bearer <token>
Content-Type: application/json

{
  "signatory_layer": 3,
  "employee_ids": ["EMP001", "EMP004"]
}
```

**Process:**
1. Fetches signatory layer record by primary key
2. Returns 404 if record not found
3. Updates company if company_id provided
4. Updates signatory_layer number if provided
5. Updates signatory employees if employee_ids provided (uses `set_signatories()` method)
6. Saves updated record
7. Serializes updated data
8. Logs UPDATE action to audit trail

**Business Rules:**
- Supports partial updates (only provided fields are updated)
- Employee list replaces existing signatories when provided

**Success Response:**
- **Status Code:** 200 OK
- **Content:**
```json
{
  "id": 123,
  "company": 1,
  "signatory_layer": 3,
  "signatory_employee": ["EMP001", "EMP004"],
  "updated_at": "2024-01-16T09:15:00Z",
  ...
}
```

**Error Responses:**
- **404 Not Found:** Signatory layer record not found
- **500 Internal Server Error:** Server error
```json
  {
    "error": "Error message"
  }
```

**Audit Log:**
- **Action:** UPDATE
- **Model:** InvestmentSignatoryLayer
- **Record ID:** {pk}

---

### 5. DELETE /{pk}/delete_investment_signatory_layer/
**Purpose:** Delete an investment signatory layer.

**Required Permission:** `['investment-signatory']` with `['delete']` action

**Authentication:** Required

**Path Parameters:**
- `pk` (integer): Signatory layer record ID

**Request Example:**
```http
DELETE /api/employee/investment-signatory-layer/123/delete_investment_signatory_layer/
Authorization: Bearer <token>
```

**Process:**
1. Fetches signatory layer record by primary key
2. Returns 404 if record not found
3. Logs DELETE action to audit trail
4. Deletes signatory layer record

**Success Response:**
- **Status Code:** 200 OK
- **Content:**
```json
{
  "message": "Investment signatory Layer deleted"
}
```

**Error Responses:**
- **404 Not Found:** Signatory layer record not found
- **500 Internal Server Error:** Server error
```json
  {
    "error": "Error message"
  }
```

**Audit Log:**
- **Action:** DELETE
- **Model:** InvestmentSignatoryLayer
- **Record ID:** {pk}

---

## Security & Access Control

### Company-Based Filtering
- Users can only access signatory layers from their assigned companies
- Filtering applied via `PrivateUserData` utility

### Permission Matrix

| Action | Permission Required | Scope |
|--------|-------------------|-------|
| View all layers | `investment-signatory:view` | Company scope |
| View specific layer | `restricted:view` | No additional filtering |
| Create layer | `investment-signatory:create` | No restrictions |
| Update layer | `investment-signatory:update` | No restrictions |
| Delete layer | `investment-signatory:delete` | No restrictions |

---

## Audit Logging

All operations are logged via `AuditLogMixin` with:
- **User:** Request user
- **Action:** CREATE/READ/UPDATE/DELETE
- **Model:** InvestmentSignatoryLayer
- **Record ID:** Affected record identifier
- **Timestamp:** Automatic

---

## Integration Points

### Audit Trail
- **Mixin:** `AuditLogMixin`
- **Method:** `log_action()`
- **Records:** User, action type, model, record ID, timestamp

### Permission Management
- **Decorator:** `@require_permission`
- **Validates:** User has required permission for action

---

## Usage Notes

### Signatory Layer Hierarchy
- Layer numbers define approval order (lower numbers = earlier in approval flow)
- Multiple employees can be assigned to a single layer
- Any signatory within a layer can approve/reject

### Update Behavior
- `set_signatories()` method replaces all existing signatories
- Partial updates supported for all fields
- Only provided fields are modified

---

## Notes

- All endpoints return JSON responses
- Employee IDs must exist in EmployeeBasicInformation table
- Company ID must exist in Company table
- Signatory layer numbers should be unique per company
- Debug information printed to console on errors