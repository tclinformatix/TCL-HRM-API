# Bonus Type ViewSet Documentation

## Overview
ViewSet for managing bonus types with CRUD operations and audit logging capabilities. Provides endpoints for creating, reading, updating, and deleting bonus types with permission-based access control and validation.

## Endpoints

## Base URL: `api/service_payroll/bonus-types/`

---

### 1. GET /fetch-all/
**Purpose:** Fetch all bonus types accessible to the authenticated user based on their company access.

**Authentication:** Required

**Permissions:** `['bonus-records','bonus-types']` with `['view']` access

**Query Parameters:** None

**Process:**
- Retrieves user's accessible companies and locations
- Fetches all bonus types belonging to those companies
- Logs read action in audit trail

**Returns:**
```json
[
  {
    "id": 1,
    "company": 1,
    "bonus_code": "PERF",
    "bonus_name": "Performance Bonus",
    "description": "Annual performance-based bonus",
    "is_active": true,
    "created_at": "2024-01-15T10:30:00Z",
    "updated_at": "2024-01-15T10:30:00Z"
  }
]
```

**Success Response:**
- **Status Code:** `200 OK`
- **Body:** Array of bonus type objects

**Error Responses:** None explicitly handled (returns empty array if no data)

---

### 2. GET /<int:pk>/fetch-bonus-type/
**Purpose:** Fetch a single bonus type by ID.

**Authentication:** Required

**Permissions:** `['restricted']` with `['view']` access

**URL Parameters:**
- `pk`: Bonus type ID (required)

**Process:**
- Retrieves specific bonus type by primary key
- Returns 404 if not found
- Logs read action in audit trail

**Returns:**
```json
{
  "id": 1,
  "company": 1,
  "bonus_code": "PERF",
  "bonus_name": "Performance Bonus",
  "description": "Annual performance-based bonus",
  "is_active": true,
  "created_at": "2024-01-15T10:30:00Z",
  "updated_at": "2024-01-15T10:30:00Z"
}
```

**Success Response:**
- **Status Code:** `200 OK`
- **Body:** Single bonus type object

**Error Responses:**
- `404 NOT_FOUND`: Bonus type not found
```json
  {
    "error": "Bonus type not found"
  }
```

---

### 3. GET /fetch-by-company/
**Purpose:** Fetch active bonus types filtered by company.

**Authentication:** Required

**Permissions:** `['restricted']` with `['view']` access

**Query Parameters:**
- `company_id`: Company ID (required)

**Process:**
- Validates company_id parameter is provided
- Filters bonus types by specified company and active status
- Logs read action with company identifier

**Returns:**
```json
[
  {
    "id": 1,
    "company": 1,
    "bonus_code": "PERF",
    "bonus_name": "Performance Bonus",
    "description": "Annual performance-based bonus",
    "is_active": true,
    "created_at": "2024-01-15T10:30:00Z",
    "updated_at": "2024-01-15T10:30:00Z"
  }
]
```

**Success Response:**
- **Status Code:** `200 OK`
- **Body:** Array of active bonus type objects for specified company

**Error Responses:**
- `400 BAD_REQUEST`: Missing company_id parameter
```json
  {
    "error": "company_id parameter is required"
  }
```
- `400 BAD_REQUEST`: Error fetching data
```json
  {
    "error": "Error message"
  }
```

---

### 4. POST /create/
**Purpose:** Create a new bonus type.

**Authentication:** Required

**Permissions:** `['bonus-types']` with `['create']` access

**Body (application/json):**
```json
{
  "company": 1,
  "bonus_code": "PERF",
  "bonus_name": "Performance Bonus",
  "description": "Annual performance-based bonus",
  "is_active": true
}
```

**Required Fields:**
- `company`: Company ID
- `bonus_code`: Unique code for the bonus type
- `bonus_name`: Display name for the bonus type

**Optional Fields:**
- `description`: Description of the bonus type
- `is_active`: Active status (defaults to true)

**Process:**
- Validates all required fields
- Creates bonus type within database transaction
- Logs create action with complete record data
- Handles model-level validation errors

**Returns:**
```json
{
  "id": 1,
  "company": 1,
  "bonus_code": "PERF",
  "bonus_name": "Performance Bonus",
  "description": "Annual performance-based bonus",
  "is_active": true,
  "created_at": "2024-01-15T10:30:00Z",
  "updated_at": "2024-01-15T10:30:00Z"
}
```

**Success Response:**
- **Status Code:** `201 CREATED`
- **Body:** Created bonus type object

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors
```json
  {
    "bonus_code": ["This field is required."]
  }
```
- `400 BAD_REQUEST`: Model-level validation errors
```json
  {
    "error": {
      "bonus_code": ["Bonus type with this code already exists for this company."]
    }
  }
```

---

### 5. PUT /<int:pk>/update/
**Purpose:** Update an existing bonus type (full update).

**Authentication:** Required

**Permissions:** `['bonus-types']` with `['update']` access

**URL Parameters:**
- `pk`: Bonus type ID (required)

**Body (application/json):**
```json
{
  "company": 1,
  "bonus_code": "PERF",
  "bonus_name": "Performance Bonus - Updated",
  "description": "Updated description",
  "is_active": true
}
```

**Process:**
- Validates bonus type exists
- Captures old data for change tracking
- Validates all required fields in request
- Updates bonus type within database transaction
- Compares old and new data to log specific changes
- Handles model-level validation errors
- Logs update action with change details

**Returns:**
```json
{
  "id": 1,
  "company": 1,
  "bonus_code": "PERF",
  "bonus_name": "Performance Bonus - Updated",
  "description": "Updated description",
  "is_active": true,
  "created_at": "2024-01-15T10:30:00Z",
  "updated_at": "2024-01-20T14:45:00Z"
}
```

**Success Response:**
- **Status Code:** `200 OK`
- **Body:** Updated bonus type object

**Error Responses:**
- `400 BAD_REQUEST`: Model-level validation errors
```json
  {
    "error": {
      "bonus_code": ["Bonus type with this code already exists for this company."]
    }
  }
```
- `404 NOT_FOUND`: Bonus type not found
```json
  {
    "error": "Bonus type not found"
  }
```

---

### 6. DELETE /<int:pk>/delete/
**Purpose:** Delete a bonus type.

**Authentication:** Required

**Permissions:** `['bonus-types']` with `['delete']` access

**URL Parameters:**
- `pk`: Bonus type ID (required)

**Process:**
- Validates bonus type exists
- Checks if bonus type is being used in any bonus records
- Prevents deletion if associated records exist
- Captures complete record data for audit log
- Deletes record within database transaction
- Logs delete action with deleted record data

**Returns:**
```json
{}
```

**Success Response:**
- **Status Code:** `204 NO_CONTENT`
- **Body:** Empty response

**Error Responses:**
- `400 BAD_REQUEST`: Bonus type is in use
```json
  {
    "error": "Cannot delete bonus type that is being used in bonus records"
  }
```
- `404 NOT_FOUND`: Bonus type not found
```json
  {
    "error": "Bonus type not found"
  }
```

---

### 7. PATCH /<int:pk>/toggle-active/
**Purpose:** Toggle the active status of a bonus type.

**Authentication:** Required

**Permissions:** `['bonus-types']` with `['update']` access

**URL Parameters:**
- `pk`: Bonus type ID (required)

**Body:** None required

**Process:**
- Validates bonus type exists
- Captures old status value
- Toggles `is_active` field (True ↔ False)
- Saves the updated status
- Logs update action with status change details

**Returns:**
```json
{
  "id": 1,
  "is_active": true,
  "message": "Bonus type activated successfully"
}
```

**Success Response:**
- **Status Code:** `200 OK`
- **Body:** Object with ID, new status, and success message

**Error Responses:**
- `404 NOT_FOUND`: Bonus type not found
```json
  {
    "error": "Bonus type not found"
  }
```

---

## Data Models

### BonusType Object
```json
{
  "id": "integer (read-only)",
  "company": "integer (foreign key to Company)",
  "bonus_code": "string (unique per company)",
  "bonus_name": "string",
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
Endpoints require specific permissions:
- **View all operations:** `['bonus-records', 'bonus-types']` with `['view']`
- **View single/by company:** `['restricted']` with `['view']`
- **Create operations:** `['bonus-types']` with `['create']`
- **Update operations:** `['bonus-types']` with `['update']`
- **Delete operations:** `['bonus-types']` with `['delete']`

### Data Access Control
- Users can only access bonus types from companies they have access to
- Implemented through `PrivateUserData._get_user_company_and_location()`

### Transaction Safety
- All write operations wrapped in database transactions
- Ensures data consistency and atomicity
- Automatic rollback on errors

### Validation
- Enforces unique constraint on (company, bonus_code)
- Field-level validation through serializers
- Model-level validation with detailed error messages
- Deletion protection for bonus types in use

### Referential Integrity
- Prevents deletion of bonus types that are referenced in bonus records
- Ensures data consistency across related models

---

## Error Handling

All endpoints return consistent error response format:
```json
{
  "error": "Error message describing what went wrong"
}
```

For validation errors:
```json
{
  "error": {
    "field_name": ["Error message for this field"]
  }
}
```

Common error scenarios:
- Missing required parameters → `400 BAD_REQUEST`
- Validation errors → `400 BAD_REQUEST`
- Model-level validation errors → `400 BAD_REQUEST`
- Bonus type in use (delete attempt) → `400 BAD_REQUEST`
- Record not found → `404 NOT_FOUND`

---

## Usage Examples

### Create Bonus Type
```bash
POST /api/service_payroll/bonus-types/create/
Content-Type: application/json

{
  "company": 1,
  "bonus_code": "PERF",
  "bonus_name": "Performance Bonus",
  "description": "Annual performance-based bonus",
  "is_active": true
}
```

### Fetch All Bonus Types
```bash
GET /api/service_payroll/bonus-types/fetch-all/
```

### Fetch Active Bonus Types by Company
```bash
GET /api/service_payroll/bonus-types/fetch-by-company/?company_id=1
```

### Toggle Active Status
```bash
PATCH /api/service_payroll/bonus-types/5/toggle-active/
```

### Update Bonus Type
```bash
PUT /api/service_payroll/bonus-types/1/update/
Content-Type: application/json

{
  "company": 1,
  "bonus_code": "PERF",
  "bonus_name": "Performance Bonus - Updated",
  "description": "Updated annual performance bonus",
  "is_active": true
}
```

### Delete Bonus Type
```bash
DELETE /api/service_payroll/bonus-types/1/delete/
```

---

## Notes

- The `fetch_by_company` endpoint only returns **active** bonus types (`is_active=True`)
- Deletion is prevented if the bonus type is referenced in any bonus records
- The toggle status endpoint provides a convenient way to activate/deactivate bonus types without a full update
- Model-level validation errors are properly caught and returned with detailed error information
- All database operations are wrapped in transactions to ensure data integrity