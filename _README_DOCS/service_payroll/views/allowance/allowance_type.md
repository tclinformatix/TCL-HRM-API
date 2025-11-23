# Allowance Type ViewSet Documentation

## Overview
ViewSet for managing allowance types with comprehensive CRUD operations, bulk operations, and audit logging capabilities. Provides endpoints for creating, reading, updating, and deleting allowance types with permission-based access control.

## Endpoints

## Base URL: `api/service_payroll/allowance-types/`

---

### 1. GET /fetch-all/
**Purpose:** Fetch all allowance types accessible to the authenticated user based on their company access.

**Authentication:** Required

**Permissions:** `['salary-allowance-type','salary-structures']` with `['view']` access

**Query Parameters:** None

**Process:**
- Retrieves user's accessible companies and locations
- Fetches all allowance types belonging to those companies
- Includes company relationship data via `select_related`
- Logs read action in audit trail

**Returns:**
```json
[
  {
    "id": 1,
    "company": 1,
    "allowance_code": "HRA",
    "allowance_name": "House Rent Allowance",
    "description": "Monthly house rent allowance",
    "is_active": true,
    "created_at": "2024-01-15T10:30:00Z",
    "updated_at": "2024-01-15T10:30:00Z"
  }
]
```

**Success Response:**
- **Status Code:** `200 OK`
- **Body:** Array of allowance type objects

**Error Responses:**
- `500 INTERNAL_SERVER_ERROR`: Failed to fetch allowance types

---

### 2. GET /<int:pk>/fetch-allowance-type/
**Purpose:** Fetch a single allowance type by ID.

**Authentication:** Required

**Permissions:** `['salary-allowance-type']` with `['view']` access

**URL Parameters:**
- `pk`: Allowance type ID (required)

**Process:**
- Retrieves specific allowance type by primary key
- Returns 404 if not found
- Logs read action in audit trail

**Returns:**
```json
{
  "id": 1,
  "company": 1,
  "allowance_code": "HRA",
  "allowance_name": "House Rent Allowance",
  "description": "Monthly house rent allowance",
  "is_active": true,
  "created_at": "2024-01-15T10:30:00Z",
  "updated_at": "2024-01-15T10:30:00Z"
}
```

**Success Response:**
- **Status Code:** `200 OK`
- **Body:** Single allowance type object

**Error Responses:**
- `404 NOT_FOUND`: Allowance type not found

---

### 3. GET /fetch-by-company/
**Purpose:** Fetch allowance types filtered by company.

**Authentication:** Required

**Permissions:** `['salary-allowance-type']` with `['view']` access

**Query Parameters:**
- `company_id`: Company ID (required)

**Process:**
- Validates company_id parameter is provided
- Filters allowance types by specified company
- Restricts results to user's accessible companies
- Logs read action with company identifier

**Returns:**
```json
[
  {
    "id": 1,
    "company": 1,
    "allowance_code": "HRA",
    "allowance_name": "House Rent Allowance",
    "description": "Monthly house rent allowance",
    "is_active": true,
    "created_at": "2024-01-15T10:30:00Z",
    "updated_at": "2024-01-15T10:30:00Z"
  }
]
```

**Success Response:**
- **Status Code:** `200 OK`
- **Body:** Array of allowance type objects for specified company

**Error Responses:**
- `400 BAD_REQUEST`: Missing company_id parameter
- `500 INTERNAL_SERVER_ERROR`: Failed to fetch allowance types for company

---

### 4. GET /fetch-active/
**Purpose:** Fetch only active allowance types.

**Authentication:** Required

**Permissions:** `['salary-allowance-type']` with `['view']` access

**Query Parameters:** None

**Process:**
- Filters allowance types where `is_active=True`
- Restricts to user's accessible companies
- Logs read action in audit trail

**Returns:**
```json
[
  {
    "id": 1,
    "company": 1,
    "allowance_code": "HRA",
    "allowance_name": "House Rent Allowance",
    "description": "Monthly house rent allowance",
    "is_active": true,
    "created_at": "2024-01-15T10:30:00Z",
    "updated_at": "2024-01-15T10:30:00Z"
  }
]
```

**Success Response:**
- **Status Code:** `200 OK`
- **Body:** Array of active allowance type objects

**Error Responses:**
- `500 INTERNAL_SERVER_ERROR`: Failed to fetch active allowance types

---

### 5. POST /create/
**Purpose:** Create a new allowance type.

**Authentication:** Required

**Permissions:** `['salary-allowance-type']` with `['create']` access

**Body (application/json):**
```json
{
  "company": 1,
  "allowance_code": "HRA",
  "allowance_name": "House Rent Allowance",
  "description": "Monthly house rent allowance",
  "is_active": true
}
```

**Required Fields:**
- `company`: Company ID
- `allowance_code`: Unique code for the allowance type
- `allowance_name`: Display name for the allowance type

**Optional Fields:**
- `description`: Description of the allowance type
- `is_active`: Active status (defaults to true)

**Process:**
- Validates JSON data format
- Validates all required fields
- Creates allowance type within database transaction
- Logs create action with complete record data
- Enforces unique constraint on (company, allowance_code)

**Returns:**
```json
{
  "id": 1,
  "company": 1,
  "allowance_code": "HRA",
  "allowance_name": "House Rent Allowance",
  "description": "Monthly house rent allowance",
  "is_active": true,
  "created_at": "2024-01-15T10:30:00Z",
  "updated_at": "2024-01-15T10:30:00Z"
}
```

**Success Response:**
- **Status Code:** `201 CREATED`
- **Body:** Created allowance type object

**Error Responses:**
- `400 BAD_REQUEST`: Invalid JSON data / Validation errors / Duplicate allowance code
- `500 INTERNAL_SERVER_ERROR`: Failed to create allowance type

---

### 6. PUT /<int:pk>/update/
**Purpose:** Update an existing allowance type (full update).

**Authentication:** Required

**Permissions:** `['salary-allowance-type']` with `['update']` access

**URL Parameters:**
- `pk`: Allowance type ID (required)

**Body (application/json):**
```json
{
  "company": 1,
  "allowance_code": "HRA",
  "allowance_name": "House Rent Allowance - Updated",
  "description": "Updated description",
  "is_active": true
}
```

**Process:**
- Validates allowance type exists
- Captures old data for change tracking
- Validates all required fields in request
- Updates allowance type within database transaction
- Compares old and new data to log specific changes
- Logs update action with change details

**Returns:**
```json
{
  "id": 1,
  "company": 1,
  "allowance_code": "HRA",
  "allowance_name": "House Rent Allowance - Updated",
  "description": "Updated description",
  "is_active": true,
  "created_at": "2024-01-15T10:30:00Z",
  "updated_at": "2024-01-20T14:45:00Z"
}
```

**Success Response:**
- **Status Code:** `200 OK`
- **Body:** Updated allowance type object

**Error Responses:**
- `400 BAD_REQUEST`: Invalid data format / Validation errors / Duplicate allowance code
- `404 NOT_FOUND`: Allowance type not found / Update failed

---

### 7. PATCH /<int:pk>/partial-update/
**Purpose:** Partially update an allowance type (update specific fields).

**Authentication:** Required

**Permissions:** `['salary-allowance-type']` with `['update']` access

**URL Parameters:**
- `pk`: Allowance type ID (required)

**Body (application/json):**
```json
{
  "allowance_name": "House Rent Allowance - Modified",
  "description": "Partially updated description"
}
```

**Process:**
- Validates allowance type exists
- Captures old data for change tracking
- Validates only provided fields
- Updates specified fields within database transaction
- Compares old and new data to log specific changes
- Logs update action with change details

**Returns:**
```json
{
  "id": 1,
  "company": 1,
  "allowance_code": "HRA",
  "allowance_name": "House Rent Allowance - Modified",
  "description": "Partially updated description",
  "is_active": true,
  "created_at": "2024-01-15T10:30:00Z",
  "updated_at": "2024-01-21T09:15:00Z"
}
```

**Success Response:**
- **Status Code:** `200 OK`
- **Body:** Updated allowance type object

**Error Responses:**
- `400 BAD_REQUEST`: Invalid data format / Validation errors / Duplicate allowance code
- `404 NOT_FOUND`: Allowance type not found / Update failed

---

### 8. PATCH /<int:pk>/toggle-status/
**Purpose:** Toggle the active status of an allowance type.

**Authentication:** Required

**Permissions:** `['salary-allowance-type']` with `['update']` access

**URL Parameters:**
- `pk`: Allowance type ID (required)

**Body:** None required

**Process:**
- Validates allowance type exists
- Captures old data for change tracking
- Toggles `is_active` field (True ↔ False)
- Saves within database transaction
- Logs update action with status change

**Returns:**
```json
{
  "message": "Allowance type activated successfully",
  "is_active": true
}
```

**Success Response:**
- **Status Code:** `200 OK`
- **Body:** Success message with new status

**Error Responses:**
- `404 NOT_FOUND`: Allowance type not found / Toggle failed

---

### 9. DELETE /<int:pk>/delete/
**Purpose:** Delete an allowance type.

**Authentication:** Required

**Permissions:** `['salary-allowance-type']` with `['delete']` access

**URL Parameters:**
- `pk`: Allowance type ID (required)

**Process:**
- Validates allowance type exists
- Captures complete record data for audit log
- Deletes record within database transaction
- Logs delete action with deleted record data

**Returns:**
```json
{
  "message": "Allowance type deleted successfully"
}
```

**Success Response:**
- **Status Code:** `204 NO_CONTENT`
- **Body:** Success message

**Error Responses:**
- `404 NOT_FOUND`: Allowance type not found / Delete failed

---

### 10. POST /bulk-create/
**Purpose:** Create multiple allowance types in a single request.

**Authentication:** Required

**Permissions:** `['salary-allowance-type']` with `['create']` access

**Body (application/json):**
```json
[
  {
    "company": 1,
    "allowance_code": "HRA",
    "allowance_name": "House Rent Allowance",
    "description": "Monthly house rent allowance",
    "is_active": true
  },
  {
    "company": 1,
    "allowance_code": "TA",
    "allowance_name": "Travel Allowance",
    "description": "Travel expenses allowance",
    "is_active": true
  }
]
```

**Process:**
- Validates request data is a list
- Iterates through each allowance type data
- Validates each item individually
- Creates valid records within database transaction
- Logs individual create actions for each record
- Collects validation errors for failed items
- Rolls back transaction if any errors occur

**Returns (Success):**
```json
{
  "message": "Successfully created 2 allowance types",
  "created": [
    {
      "id": 1,
      "company": 1,
      "allowance_code": "HRA",
      "allowance_name": "House Rent Allowance",
      "description": "Monthly house rent allowance",
      "is_active": true
    },
    {
      "id": 2,
      "company": 1,
      "allowance_code": "TA",
      "allowance_name": "Travel Allowance",
      "description": "Travel expenses allowance",
      "is_active": true
    }
  ]
}
```

**Returns (Partial Failure):**
```json
{
  "error": "Some allowance types could not be created",
  "created": [
    {
      "id": 1,
      "company": 1,
      "allowance_code": "HRA",
      "allowance_name": "House Rent Allowance",
      "is_active": true
    }
  ],
  "errors": [
    {
      "index": 1,
      "errors": {
        "allowance_code": ["This field is required."]
      }
    }
  ]
}
```

**Success Response:**
- **Status Code:** `201 CREATED`
- **Body:** Summary with created records

**Error Responses:**
- `400 BAD_REQUEST`: Invalid data format / Expected a list / Validation errors
- `500 INTERNAL_SERVER_ERROR`: Failed to bulk create allowance types

---

### 11. PATCH /bulk-update-status/
**Purpose:** Update the active status of multiple allowance types.

**Authentication:** Required

**Permissions:** `['salary-allowance-type']` with `['update']` access

**Body (application/json):**
```json
{
  "allowance_type_ids": [1, 2, 3],
  "is_active": false
}
```

**Required Fields:**
- `allowance_type_ids`: Array of allowance type IDs
- `is_active`: Boolean status to set (defaults to true if not provided)

**Process:**
- Validates allowance_type_ids is provided
- Iterates through each ID
- Captures old data for change tracking
- Updates is_active status
- Logs individual update actions
- Silently skips non-existent IDs
- All updates within database transaction

**Returns:**
```json
{
  "message": "Successfully updated 3 allowance types",
  "updated_count": 3,
  "is_active": false
}
```

**Success Response:**
- **Status Code:** `200 OK`
- **Body:** Summary with update count and new status

**Error Responses:**
- `400 BAD_REQUEST`: Invalid data format / Missing allowance_type_ids
- `500 INTERNAL_SERVER_ERROR`: Failed to bulk update allowance types

---

## Data Models

### AllowanceType Object
```json
{
  "id": "integer (read-only)",
  "company": "integer (foreign key to Company)",
  "allowance_code": "string (unique per company)",
  "allowance_name": "string",
  "description": "string (optional)",
  "is_active": "boolean (default: true)",
  "created_at": "datetime (read-only)",
  "updated_at": "datetime (read-only)"
}
```

---

## Features

### Audit Logging
All operations (CREATE, READ, UPDATE, DELETE) are logged with:
- User who performed the action
- Action type
- Model name
- Record ID
- Changes made (for updates)
- Timestamp

### Permission System
All endpoints require specific permissions:
- **View operations:** `['salary-allowance-type', 'salary-structures']` with `['view']`
- **Create operations:** `['salary-allowance-type']` with `['create']`
- **Update operations:** `['salary-allowance-type']` with `['update']`
- **Delete operations:** `['salary-allowance-type']` with `['delete']`

### Data Access Control
- Users can only access allowance types from companies they have access to
- Implemented through `PrivateUserData._get_user_company_and_location()`

### Transaction Safety
- All write operations wrapped in database transactions
- Ensures data consistency and atomicity
- Automatic rollback on errors

### Validation
- Enforces unique constraint on (company, allowance_code)
- Validates JSON data format
- Field-level validation through serializers
- IntegrityError handling for duplicate entries

---

## Error Handling

All endpoints return consistent error response format:
```json
{
  "error": "Error message describing what went wrong"
}
```

Common error scenarios:
- Invalid JSON data → `400 BAD_REQUEST`
- Missing required parameters → `400 BAD_REQUEST`
- Duplicate allowance code → `400 BAD_REQUEST`
- Record not found → `404 NOT_FOUND`
- Server errors → `500 INTERNAL_SERVER_ERROR`

---

## Usage Examples

### Create Allowance Type
```bash
POST /api/service_payroll/allowance-types/create/
Content-Type: application/json

{
  "company": 1,
  "allowance_code": "HRA",
  "allowance_name": "House Rent Allowance",
  "description": "Monthly house rent allowance",
  "is_active": true
}
```

### Fetch Active Allowance Types
```bash
GET /api/service_payroll/allowance-types/fetch-active/
```

### Toggle Status
```bash
PATCH /api/service_payroll/allowance-types/5/toggle-status/
```

### Bulk Create
```bash
POST /api/service_payroll/allowance-types/bulk-create/
Content-Type: application/json

[
  {
    "company": 1,
    "allowance_code": "HRA",
    "allowance_name": "House Rent Allowance"
  },
  {
    "company": 1,
    "allowance_code": "TA",
    "allowance_name": "Travel Allowance"
  }
]
```

### Bulk Update Status
```bash
PATCH /api/service_payroll/allowance-types/bulk-update-status/
Content-Type: application/json

{
  "allowance_type_ids": [1, 2, 3],
  "is_active": false
}
```