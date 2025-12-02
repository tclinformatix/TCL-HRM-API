# Overtime Type ViewSet Documentation

## Overview
ViewSet for managing overtime types including creating, updating, deleting, and toggling active status with search and filtering capabilities.

## Endpoints

## Base URL: `api/service_payroll/overtime-types/`

### 1. GET /fetch-all/

**Purpose:** Fetch all overtime types with filtering and search options.

**Required Permissions:** 
- `overtime-records` (view)
- `overtime-types` (view)

**Query Parameters:**
- `company_id`: Filter by company ID (optional)
- `is_active`: Filter by active status (true/false, optional)
- `search`: Search in overtime_name, overtime_code, or description (optional)

**Returns:**
```json
[
  {
    "id": "integer",
    "overtime_name": "string",
    "overtime_code": "string",
    "company": "object",
    "description": "string or null",
    "rate_multiplier": "decimal",
    "calculation_method": "string",
    "is_active": "boolean",
    "created_at": "datetime",
    "updated_at": "datetime"
  }
]
```

**Error Responses:**
- None specified (returns empty array if no overtime types)

**Notes:**
- Results filtered by user's accessible companies
- All filters are optional and can be combined
- Search performs case-insensitive partial matching across name, code, and description

---

### 2. GET /<int:pk>/fetch-overtime-type/

**Purpose:** Fetch a single overtime type by ID.

**Required Permissions:** 
- `restricted` (view)

**URL Parameters:**
- `pk`: Overtime Type ID (integer)

**Returns:**
```json
{
  "id": "integer",
  "overtime_name": "string",
  "overtime_code": "string",
  "company": "object",
  "description": "string or null",
  "rate_multiplier": "decimal",
  "calculation_method": "string",
  "is_active": "boolean",
  "created_at": "datetime",
  "updated_at": "datetime"
}
```

**Error Responses:**
- `404 NOT_FOUND`: Overtime type not found

---

### 3. POST /create/

**Purpose:** Create a new overtime type.

**Required Permissions:** 
- `overtime-types` (create)

**Body (application/json):**
```json
{
  "overtime_name": "string (required)",
  "overtime_code": "string (required)",
  "company": "integer (company ID, required)",
  "description": "string (optional)",
  "rate_multiplier": "decimal (required)",
  "calculation_method": "string (required)",
  "is_active": "boolean (optional, default: true)"
}
```

**Returns:**
```json
{
  "id": "integer",
  "overtime_name": "string",
  "overtime_code": "string",
  "company": "object",
  "description": "string or null",
  "rate_multiplier": "decimal",
  "calculation_method": "string",
  "is_active": "boolean",
  "created_at": "datetime"
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors
- `201 CREATED`: Successfully created

**Notes:**
- overtime_code should be unique within the company
- rate_multiplier defines how overtime is calculated (e.g., 1.5 for time-and-a-half)
- Transaction is atomic

---

### 4. PUT /<int:pk>/update/

**Purpose:** Update an existing overtime type.

**Required Permissions:** 
- `overtime-types` (update)

**URL Parameters:**
- `pk`: Overtime Type ID (integer)

**Body (application/json):**
```json
{
  "overtime_name": "string (required)",
  "overtime_code": "string (required)",
  "company": "integer (company ID, required)",
  "description": "string (optional)",
  "rate_multiplier": "decimal (required)",
  "calculation_method": "string (required)",
  "is_active": "boolean (optional)"
}
```

**Returns:**
```json
{
  "id": "integer",
  "overtime_name": "string",
  "overtime_code": "string",
  "company": "object",
  "description": "string or null",
  "rate_multiplier": "decimal",
  "calculation_method": "string",
  "is_active": "boolean",
  "updated_at": "datetime"
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors
- `404 NOT_FOUND`: Overtime type not found

**Notes:**
- Tracks changes between old and new data
- Updates to overtime type do not affect existing overtime records
- Transaction is atomic

---

### 5. DELETE /<int:pk>/delete/

**Purpose:** Delete an overtime type (only if not used in overtime records).

**Required Permissions:** 
- `overtime-types` (delete)

**URL Parameters:**
- `pk`: Overtime Type ID (integer)

**Returns:**
- `204 NO_CONTENT`: Successfully deleted

**Validation:**
- Cannot delete overtime type if it has associated overtime records
- Checks for usage before deletion

**Error Responses:**
- `400 BAD_REQUEST`: Cannot delete overtime type that is being used in overtime records
- `404 NOT_FOUND`: Overtime type not found

**Notes:**
- Protection against deleting overtime types in use
- Transaction is atomic
- Logs deletion action with overtime type data before deletion

---

### 6. PATCH /<int:pk>/toggle-active/

**Purpose:** Toggle the active status of an overtime type (activate/deactivate).

**Required Permissions:** 
- `overtime-types` (update)

**URL Parameters:**
- `pk`: Overtime Type ID (integer)

**Body:** None required

**Returns:**
```json
{
  "id": "integer",
  "overtime_name": "string",
  "overtime_code": "string",
  "company": "object",
  "description": "string or null",
  "rate_multiplier": "decimal",
  "calculation_method": "string",
  "is_active": "boolean",
  "updated_at": "datetime"
}
```

**Error Responses:**
- `404 NOT_FOUND`: Overtime type not found

**Notes:**
- Toggles is_active field from true to false or false to true
- Logs the status change with old and new values
- Useful for temporarily disabling overtime types without deletion
- Inactive overtime types may be hidden from selection in overtime record creation