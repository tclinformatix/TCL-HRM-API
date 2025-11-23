# Deduction Type ViewSet Documentation

## Overview
ViewSet for managing deduction types with comprehensive CRUD operations, bulk operations, and audit logging capabilities. Provides endpoints for creating, reading, updating, and deleting deduction types with permission-based access control and category-based filtering.

## Endpoints

## Base URL: `api/service_payroll/deduction-types/`

---

### 1. GET /fetch-all/
**Purpose:** Fetch all deduction types accessible to the authenticated user based on their company access.

**Authentication:** Required

**Permissions:** `['salary-deduction-type','salary-structures']` with `['view']` access

**Query Parameters:** None

**Process:**
- Retrieves user's accessible companies and locations
- Fetches all deduction types belonging to those companies
- Includes company relationship data via `select_related`
- Logs read action in audit trail

**Returns:**
```json
[
  {
    "id": 1,
    "company": 1,
    "deduction_code": "TAX",
    "deduction_name": "Income Tax",
    "description": "Monthly income tax deduction",
    "category": "TAX",
    "is_active": true,
    "is_mandatory": true,
    "created_at": "2024-01-15T10:30:00Z",
    "updated_at": "2024-01-15T10:30:00Z"
  }
]
```

**Success Response:**
- **Status Code:** `200 OK`
- **Body:** Array of deduction type objects

**Error Responses:**
- `500 INTERNAL_SERVER_ERROR`: Failed to fetch deduction types

---

### 2. GET /<int:pk>/fetch-deduction-type/
**Purpose:** Fetch a single deduction type by ID.

**Authentication:** Required

**Permissions:** `['restricted']` with `['view']` access

**URL Parameters:**
- `pk`: Deduction type ID (required)

**Process:**
- Retrieves specific deduction type by primary key
- Returns 404 if not found
- Logs read action in audit trail

**Returns:**
```json
{
  "id": 1,
  "company": 1,
  "deduction_code": "TAX",
  "deduction_name": "Income Tax",
  "description": "Monthly income tax deduction",
  "category": "TAX",
  "is_active": true,
  "is_mandatory": true,
  "created_at": "2024-01-15T10:30:00Z",
  "updated_at": "2024-01-15T10:30:00Z"
}
```

**Success Response:**
- **Status Code:** `200 OK`
- **Body:** Single deduction type object

**Error Responses:**
- `404 NOT_FOUND`: Deduction type not found
```json
  {
    "error": "Deduction type not found: error details"
  }
```

---

### 3. GET /fetch-by-company/
**Purpose:** Fetch deduction types filtered by company.

**Authentication:** Required

**Permissions:** `['salary-deduction-type']` with `['view']` access

**Query Parameters:**
- `company_id`: Company ID (required)

**Process:**
- Validates company_id parameter is provided
- Filters deduction types by specified company
- Restricts results to user's accessible companies
- Logs read action with company identifier

**Returns:**
```json
[
  {
    "id": 1,
    "company": 1,
    "deduction_code": "TAX",
    "deduction_name": "Income Tax",
    "description": "Monthly income tax deduction",
    "category": "TAX",
    "is_active": true,
    "is_mandatory": true,
    "created_at": "2024-01-15T10:30:00Z",
    "updated_at": "2024-01-15T10:30:00Z"
  }
]
```

**Success Response:**
- **Status Code:** `200 OK`
- **Body:** Array of deduction type objects for specified company

**Error Responses:**
- `400 BAD_REQUEST`: Missing company_id parameter
```json
  {
    "error": "company_id parameter is required"
  }
```
- `500 INTERNAL_SERVER_ERROR`: Failed to fetch deduction types for company

---

### 4. GET /fetch-active/
**Purpose:** Fetch only active deduction types.

**Authentication:** Required

**Permissions:** `['salary-deduction-type']` with `['view']` access

**Query Parameters:** None

**Process:**
- Filters deduction types where `is_active=True`
- Restricts to user's accessible companies
- Logs read action in audit trail

**Returns:**
```json
[
  {
    "id": 1,
    "company": 1,
    "deduction_code": "TAX",
    "deduction_name": "Income Tax",
    "description": "Monthly income tax deduction",
    "category": "TAX",
    "is_active": true,
    "is_mandatory": true,
    "created_at": "2024-01-15T10:30:00Z",
    "updated_at": "2024-01-15T10:30:00Z"
  }
]
```

**Success Response:**
- **Status Code:** `200 OK`
- **Body:** Array of active deduction type objects

**Error Responses:**
- `500 INTERNAL_SERVER_ERROR`: Failed to fetch active deduction types

---

### 5. GET /fetch-by-category/
**Purpose:** Fetch deduction types filtered by category.

**Authentication:** Required

**Permissions:** `['salary-deduction-type']` with `['view']` access

**Query Parameters:**
- `category`: Deduction category (required) - e.g., TAX, INSURANCE, LOAN, OTHER

**Process:**
- Validates category parameter is provided
- Filters deduction types by specified category
- Restricts to user's accessible companies
- Logs read action with category identifier

**Returns:**
```json
[
  {
    "id": 1,
    "company": 1,
    "deduction_code": "TAX",
    "deduction_name": "Income Tax",
    "description": "Monthly income tax deduction",
    "category": "TAX",
    "is_active": true,
    "is_mandatory": true,
    "created_at": "2024-01-15T10:30:00Z",
    "updated_at": "2024-01-15T10:30:00Z"
  }
]
```

**Success Response:**
- **Status Code:** `200 OK`
- **Body:** Array of deduction type objects for specified category

**Error Responses:**
- `400 BAD_REQUEST`: Missing category parameter
```json
  {
    "error": "category parameter is required"
  }
```
- `500 INTERNAL_SERVER_ERROR`: Failed to fetch deduction types for category

---

### 6. GET /fetch-mandatory/
**Purpose:** Fetch only mandatory deduction types.

**Authentication:** Required

**Permissions:** `['salary-deduction-type']` with `['view']` access

**Query Parameters:** None

**Process:**
- Filters deduction types where `is_mandatory=True`
- Restricts to user's accessible companies
- Logs read action in audit trail

**Returns:**
```json
[
  {
    "id": 1,
    "company": 1,
    "deduction_code": "TAX",
    "deduction_name": "Income Tax",
    "description": "Monthly income tax deduction",
    "category": "TAX",
    "is_active": true,
    "is_mandatory": true,
    "created_at": "2024-01-15T10:30:00Z",
    "updated_at": "2024-01-15T10:30:00Z"
  }
]
```

**Success Response:**
- **Status Code:** `200 OK`
- **Body:** Array of mandatory deduction type objects

**Error Responses:**
- `500 INTERNAL_SERVER_ERROR`: Failed to fetch mandatory deduction types

---

### 7. POST /create/
**Purpose:** Create a new deduction type.

**Authentication:** Required

**Permissions:** `['salary-deduction-type']` with `['create']` access

**Body (application/json):**
```json
{
  "company": 1,
  "deduction_code": "TAX",
  "deduction_name": "Income Tax",
  "description": "Monthly income tax deduction",
  "category": "TAX",
  "is_active": true,
  "is_mandatory": true
}
```

**Required Fields:**
- `company`: Company ID
- `deduction_code`: Unique code for the deduction type
- `deduction_name`: Display name for the deduction type
- `category`: Deduction category

**Optional Fields:**
- `description`: Description of the deduction type
- `is_active`: Active status (defaults to true)
- `is_mandatory`: Mandatory status (defaults to false)

**Process:**
- Validates JSON data format
- Validates all required fields
- Creates deduction type within database transaction
- Logs create action with complete record data
- Enforces unique constraint on (company, deduction_code)

**Returns:**
```json
{
  "id": 1,
  "company": 1,
  "deduction_code": "TAX",
  "deduction_name": "Income Tax",
  "description": "Monthly income tax deduction",
  "category": "TAX",
  "is_active": true,
  "is_mandatory": true,
  "created_at": "2024-01-15T10:30:00Z",
  "updated_at": "2024-01-15T10:30:00Z"
}
```

**Success Response:**
- **Status Code:** `201 CREATED`
- **Body:** Created deduction type object

**Error Responses:**
- `400 BAD_REQUEST`: Invalid JSON data / Validation errors / Duplicate deduction code
```json
  {
    "error": "Invalid JSON data"
  }
```
```json
  {
    "error": "Duplicate deduction code for this company"
  }
```
- `500 INTERNAL_SERVER_ERROR`: Failed to create deduction type

---

### 8. PUT /<int:pk>/update/
**Purpose:** Update an existing deduction type (full update).

**Authentication:** Required

**Permissions:** `['salary-deduction-type']` with `['update']` access

**URL Parameters:**
- `pk`: Deduction type ID (required)

**Body (application/json):**
```json
{
  "company": 1,
  "deduction_code": "TAX",
  "deduction_name": "Income Tax - Updated",
  "description": "Updated description",
  "category": "TAX",
  "is_active": true,
  "is_mandatory": true
}
```

**Process:**
- Validates deduction type exists
- Captures old data for change tracking
- Validates all required fields in request
- Updates deduction type within database transaction
- Compares old and new data to log specific changes
- Logs update action with change details

**Returns:**
```json
{
  "id": 1,
  "company": 1,
  "deduction_code": "TAX",
  "deduction_name": "Income Tax - Updated",
  "description": "Updated description",
  "category": "TAX",
  "is_active": true,
  "is_mandatory": true,
  "created_at": "2024-01-15T10:30:00Z",
  "updated_at": "2024-01-20T14:45:00Z"
}
```

**Success Response:**
- **Status Code:** `200 OK`
- **Body:** Updated deduction type object

**Error Responses:**
- `400 BAD_REQUEST`: Invalid data format / Validation errors / Duplicate deduction code
```json
  {
    "error": "Invalid data format"
  }
```
```json
  {
    "error": "Duplicate deduction code for this company"
  }
```
- `404 NOT_FOUND`: Deduction type not found / Update failed

---

### 9. PATCH /<int:pk>/partial-update/
**Purpose:** Partially update a deduction type (update specific fields).

**Authentication:** Required

**Permissions:** `['salary-deduction-type']` with `['update']` access

**URL Parameters:**
- `pk`: Deduction type ID (required)

**Body (application/json):**
```json
{
  "deduction_name": "Income Tax - Modified",
  "description": "Partially updated description"
}
```

**Process:**
- Validates deduction type exists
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
  "deduction_code": "TAX",
  "deduction_name": "Income Tax - Modified",
  "description": "Partially updated description",
  "category": "TAX",
  "is_active": true,
  "is_mandatory": true,
  "created_at": "2024-01-15T10:30:00Z",
  "updated_at": "2024-01-21T09:15:00Z"
}
```

**Success Response:**
- **Status Code:** `200 OK`
- **Body:** Updated deduction type object

**Error Responses:**
- `400 BAD_REQUEST`: Invalid data format / Validation errors / Duplicate deduction code
```json
  {
    "error": "Invalid data format"
  }
```
```json
  {
    "error": "Duplicate deduction code for this company"
  }
```
- `404 NOT_FOUND`: Deduction type not found / Update failed

---

### 10. PATCH /<int:pk>/toggle-status/
**Purpose:** Toggle the active status of a deduction type.

**Authentication:** Required

**Permissions:** `['salary-deduction-type']` with `['update']` access

**URL Parameters:**
- `pk`: Deduction type ID (required)

**Body:** None required

**Process:**
- Validates deduction type exists
- Captures old data for change tracking
- Toggles `is_active` field (True ↔ False)
- Saves within database transaction
- Logs update action with status change

**Returns:**
```json
{
  "message": "Deduction type activated successfully",
  "is_active": true
}
```

**Success Response:**
- **Status Code:** `200 OK`
- **Body:** Success message with new status

**Error Responses:**
- `404 NOT_FOUND`: Deduction type not found / Toggle failed

---

### 11. PATCH /<int:pk>/toggle-mandatory-status/
**Purpose:** Toggle the mandatory status of a deduction type.

**Authentication:** Required

**Permissions:** `['salary-deduction-type']` with `['update']` access

**URL Parameters:**
- `pk`: Deduction type ID (required)

**Body:** None required

**Process:**
- Validates deduction type exists
- Captures old data for change tracking
- Toggles `is_mandatory` field (True ↔ False)
- Saves within database transaction
- Logs update action with mandatory status change

**Returns:**
```json
{
  "message": "Deduction type marked as mandatory successfully",
  "is_mandatory": true
}
```

**Success Response:**
- **Status Code:** `200 OK`
- **Body:** Success message with new mandatory status

**Error Responses:**
- `404 NOT_FOUND`: Deduction type not found / Toggle failed

---

### 12. DELETE /<int:pk>/delete/
**Purpose:** Delete a deduction type.

**Authentication:** Required

**Permissions:** `['salary-deduction-type']` with `['delete']` access

**URL Parameters:**
- `pk`: Deduction type ID (required)

**Process:**
- Validates deduction type exists
- Captures complete record data for audit log
- Deletes record within database transaction
- Logs delete action with deleted record data

**Returns:**
```json
{
  "message": "Deduction type deleted successfully"
}
```

**Success Response:**
- **Status Code:** `204 NO_CONTENT`
- **Body:** Success message

**Error Responses:**
- `404 NOT_FOUND`: Deduction type not found / Delete failed

---

### 13. POST /bulk-create/
**Purpose:** Create multiple deduction types in a single request.

**Authentication:** Required

**Permissions:** `['salary-deduction-type']` with `['create']` access

**Body (application/json):**
```json
[
  {
    "company": 1,
    "deduction_code": "TAX",
    "deduction_name": "Income Tax",
    "description": "Monthly income tax deduction",
    "category": "TAX",
    "is_active": true,
    "is_mandatory": true
  },
  {
    "company": 1,
    "deduction_code": "INS",
    "deduction_name": "Health Insurance",
    "description": "Monthly health insurance premium",
    "category": "INSURANCE",
    "is_active": true,
    "is_mandatory": false
  }
]
```

**Process:**
- Validates request data is a list
- Iterates through each deduction type data
- Validates each item individually
- Creates valid records within database transaction
- Logs individual create actions for each record
- Collects validation errors for failed items
- Rolls back transaction if any errors occur

**Returns (Success):**
```json
{
  "message": "Successfully created 2 deduction types",
  "created": [
    {
      "id": 1,
      "company": 1,
      "deduction_code": "TAX",
      "deduction_name": "Income Tax",
      "category": "TAX",
      "is_active": true,
      "is_mandatory": true
    },
    {
      "id": 2,
      "company": 1,
      "deduction_code": "INS",
      "deduction_name": "Health Insurance",
      "category": "INSURANCE",
      "is_active": true,
      "is_mandatory": false
    }
  ]
}
```

**Returns (Partial Failure):**
```json
{
  "error": "Some deduction types could not be created",
  "created": [
    {
      "id": 1,
      "company": 1,
      "deduction_code": "TAX",
      "deduction_name": "Income Tax",
      "is_active": true
    }
  ],
  "errors": [
    {
      "index": 1,
      "errors": {
        "deduction_code": ["This field is required."]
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
- `500 INTERNAL_SERVER_ERROR`: Failed to bulk create deduction types

---

### 14. PATCH /bulk-update-status/
**Purpose:** Update the active status of multiple deduction types.

**Authentication:** Required

**Permissions:** `['salary-deduction-type']` with `['update']` access

**Body (application/json):**
```json
{
  "deduction_type_ids": [1, 2, 3],
  "is_active": false
}
```

**Required Fields:**
- `deduction_type_ids`: Array of deduction type IDs
- `is_active`: Boolean status to set (defaults to true if not provided)

**Process:**
- Validates deduction_type_ids is provided
- Iterates through each ID
- Captures old data for change tracking
- Updates is_active status
- Logs individual update actions
- Silently skips non-existent IDs
- All updates within database transaction

**Returns:**
```json
{
  "message": "Successfully updated 3 deduction types",
  "updated_count": 3,
  "is_active": false
}
```

**Success Response:**
- **Status Code:** `200 OK`
- **Body:** Summary with update count and new status

**Error Responses:**
- `400 BAD_REQUEST`: Invalid data format / Missing deduction_type_ids
- `500 INTERNAL_SERVER_ERROR`: Failed to bulk update deduction types

---

### 15. PATCH /bulk-update-mandatory-status/
**Purpose:** Update the mandatory status of multiple deduction types.

**Authentication:** Required

**Permissions:** `['salary-deduction-type']` with `['update']` access

**Body (application/json):**
```json
{
  "deduction_type_ids": [1, 2, 3],
  "is_mandatory": true
}
```

**Required Fields:**
- `deduction_type_ids`: Array of deduction type IDs
- `is_mandatory`: Boolean status to set (defaults to true if not provided)

**Process:**
- Validates deduction_type_ids is provided
- Iterates through each ID
- Captures old data for change tracking
- Updates is_mandatory status
- Logs individual update actions
- Silently skips non-existent IDs
- All updates within database transaction

**Returns:**
```json
{
  "message": "Successfully updated 3 deduction types",
  "updated_count": 3,
  "is_mandatory": true
}
```

**Success Response:**
- **Status Code:** `200 OK`
- **Body:** Summary with update count and new mandatory status

**Error Responses:**
- `400 BAD_REQUEST`: Invalid data format / Missing deduction_type_ids
- `500 INTERNAL_SERVER_ERROR`: Failed to bulk update deduction types

---

## Data Models

### DeductionType Object
```json
{
  "id": "integer (read-only)",
  "company": "integer (foreign key to Company)",
  "deduction_code": "string (unique per company)",
  "deduction_name": "string",
  "description": "string (optional)",
  "category": "string (e.g., TAX, INSURANCE, LOAN, OTHER)",
  "is_active": "boolean (default: true)",
  "is_mandatory": "boolean (default: false)",
  "created_at": "datetime (read-only)",
  "updated_at": "datetime (read-only)"
}
```

### Deduction Categories
Common category values (may vary by implementation):
- `TAX`: Tax-related deductions
- `INSURANCE`: Insurance premium deductions
- `LOAN`: Loan repayment deductions
- `PROVIDENT_FUND`: Provident fund contributions
- `PENSION`: Pension fund contributions
- `OTHER`: Other deduction types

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
- **View all operations:** `['salary-deduction-type', 'salary-structures']` with `['view']`
- **View single/by company/category:** `['salary-deduction-type']` or `['restricted']` with `['view']`
- **Create operations:** `['salary-deduction-type']` with `['create']`
- **Update operations:** `['salary-deduction-type']` with `['update']`
- **Delete operations:** `['salary-deduction-type']` with `['delete']`

### Data Access Control
- Users can only access deduction types from companies they have access to
- Implemented through `PrivateUserData._get_user_company_and_location()`

### Transaction Safety
- All write operations wrapped in database transactions
- Ensures data consistency and atomicity
- Automatic rollback on errors

### Validation
- Enforces unique constraint on (company, deduction_code)
- Field-level validation through serializers
- JSON data format validation
- IntegrityError handling for duplicate entries

### Filtering Capabilities
- By company
- By active status
- By category
- By mandatory status
- Supports multiple filter combinations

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
- Duplicate deduction code → `400 BAD_REQUEST`
- Record not found → `404 NOT_FOUND`
- Server errors → `500 INTERNAL_SERVER_ERROR`

---

## Usage Examples

### Create Deduction Type
```bash
POST /api/service_payroll/deduction-types/create/
Content-Type: application/json

{
  "company": 1,
  "deduction_code": "TAX",
  "deduction_name": "Income Tax",
  "description": "Monthly income tax deduction",
  "category": "TAX",
  "is_active": true,
  "is_mandatory": true
}
```

### Fetch Active Deduction Types
```bash
GET /api/service_payroll/deduction-types/fetch-active/
```

### Fetch Mandatory Deduction Types
```bash
GET /api/service_payroll/deduction-types/fetch-mandatory/
```

### Fetch by Category
```bash
GET /api/service_payroll/deduction-types/fetch-by-category/?category=TAX
```

### Toggle Active Status
```bash
PATCH /api/service_payroll/deduction-types/5/toggle-status/
```

### Toggle Mandatory Status
```bash
PATCH /api/service_payroll/deduction-types/5/toggle-mandatory-status/
```

### Bulk Create
```bash
POST /api/service_payroll/deduction-types/bulk-create/
Content-Type: application/json

[
  {
    "company": 1,
    "deduction_code": "TAX",
    "deduction_name": "Income Tax",
    "category": "TAX",
    "is_mandatory": true
  },
  {
    "company": 1,
    "deduction_code": "INS",
    "deduction_name": "Health Insurance",
    "category": "INSURANCE",
    "is_mandatory": false
  }
]
```

### Bulk Update Active Status
```bash
PATCH /api/service_payroll/deduction-types/bulk-update-status/
Content-Type: application/json

{
  "deduction_type_ids": [1, 2, 3],
  "is_active": false
}
```

### Bulk Update Mandatory Status
```bash
PATCH /api/service_payroll/deduction-types/bulk-update-mandatory-status/
Content-Type: application/json

{
  "deduction_type_ids": [1, 2, 3],
  "is_mandatory": true
}
```

---

## Notes

- Deduction types support categorization for better organization (TAX, INSURANCE, LOAN, etc.)
- The `is_mandatory` flag indicates whether a deduction must be applied to all employees
- Mandatory deductions are typically used for statutory requirements like taxes and social security
- The toggle endpoints provide convenient ways to change status without full updates
- Both active and mandatory statuses can be bulk updated independently
- Unique constraint on (company, deduction_code) ensures no duplicate codes within a company