# Employee Allowance ViewSet Documentation

## Overview
ViewSet for managing employee allowances with support for CRUD operations, bulk operations, and Excel-based bulk import/export functionality.

## Endpoints

## Base URL: `api/service_payroll/employee-allowances/`

### 1. GET /fetch-all/
**Purpose:** Fetch all employee allowances for the authenticated user's companies and locations.

**Permission Required:** `employee-allowances` (view)

**Query Parameters:** None

**Filters:**
- Filtered by user's accessible companies and locations
- Includes related employee, allowance type, and company data

**Returns:**
```json
[
  {
    "id": 1,
    "employee": {...},
    "allowance_type": {...},
    "amount": 5000.00,
    "effective_from": "2024-01-01",
    "effective_to": "2024-12-31",
    "is_active": true,
    "remarks": "Monthly housing allowance"
  }
]
```

**Audit Log:** Records READ action for all allowances

---

### 2. GET /<int:pk>/fetch-allowance/
**Purpose:** Fetch a single employee allowance by ID.

**Permission Required:** `restricted` (view)

**URL Parameters:**
- `pk`: Allowance ID (required)

**Returns:**
```json
{
  "id": 1,
  "employee": {...},
  "allowance_type": {...},
  "amount": 5000.00,
  "effective_from": "2024-01-01",
  "effective_to": "2024-12-31",
  "is_active": true,
  "remarks": "Monthly housing allowance"
}
```

**Error Responses:**
- `404 NOT_FOUND`: Allowance not found

**Audit Log:** Records READ action for specific allowance

---

### 3. GET /fetch-by-employee/
**Purpose:** Fetch all allowances for a specific employee with optional active-only filter.

**Permission Required:** `restricted` (view)

**Query Parameters:**
- `employee_id`: Employee ID (required)
- `active_only`: Filter active allowances only - `true`/`false` (optional, default: `false`)

**Active Filter Logic (when `active_only=true`):**
- `effective_from` <= today
- `is_active` = true
- `effective_to` is NULL OR `effective_to` >= today

**Returns:**
```json
[
  {
    "id": 1,
    "employee": {...},
    "allowance_type": {...},
    "amount": 5000.00,
    "effective_from": "2024-01-01",
    "effective_to": null,
    "is_active": true,
    "remarks": "Active allowance"
  }
]
```

**Error Responses:**
- `400 BAD_REQUEST`: Missing employee_id parameter
- `404 NOT_FOUND`: Employee not found or query error

**Audit Log:** Records READ action for employee allowances

---

### 4. POST /create/
**Purpose:** Create a new employee allowance.

**Permission Required:** `employee-allowances` (create)

**Request Body:**
```json
{
  "employee": 1,
  "allowance_type": 2,
  "amount": 5000.00,
  "effective_from": "2024-01-01",
  "effective_to": "2024-12-31",
  "is_active": true,
  "remarks": "Housing allowance"
}
```

**Returns:**
```json
{
  "id": 1,
  "employee": 1,
  "allowance_type": 2,
  "amount": 5000.00,
  "effective_from": "2024-01-01",
  "effective_to": "2024-12-31",
  "is_active": true,
  "remarks": "Housing allowance"
}
```

**Status Codes:**
- `201 CREATED`: Allowance created successfully
- `400 BAD_REQUEST`: Validation errors

**Transaction:** All operations wrapped in database transaction

**Audit Log:** Records CREATE action with full allowance data

---

### 5. PUT /<int:pk>/update/
**Purpose:** Update an existing employee allowance.

**Permission Required:** `employee-allowances` (update)

**URL Parameters:**
- `pk`: Allowance ID (required)

**Request Body:**
```json
{
  "employee": 1,
  "allowance_type": 2,
  "amount": 6000.00,
  "effective_from": "2024-01-01",
  "effective_to": "2024-12-31",
  "is_active": true,
  "remarks": "Updated housing allowance"
}
```

**Returns:**
```json
{
  "id": 1,
  "employee": 1,
  "allowance_type": 2,
  "amount": 6000.00,
  "effective_from": "2024-01-01",
  "effective_to": "2024-12-31",
  "is_active": true,
  "remarks": "Updated housing allowance"
}
```

**Status Codes:**
- `200 OK`: Allowance updated successfully
- `400 BAD_REQUEST`: Validation errors
- `404 NOT_FOUND`: Allowance not found

**Transaction:** All operations wrapped in database transaction

**Audit Log:** Records UPDATE action with change tracking (old vs new values)

---

### 6. DELETE /<int:pk>/delete/
**Purpose:** Delete an employee allowance.

**Permission Required:** `employee-allowances` (delete)

**URL Parameters:**
- `pk`: Allowance ID (required)

**Returns:** No content (status 204)

**Status Codes:**
- `204 NO_CONTENT`: Allowance deleted successfully
- `404 NOT_FOUND`: Allowance not found

**Transaction:** All operations wrapped in database transaction

**Audit Log:** Records DELETE action with deleted allowance data

---

### 7. POST /bulk-create/
**Purpose:** Bulk create multiple employee allowances in a single transaction.

**Permission Required:** `employee-allowances` (create)

**Request Body:**
```json
{
  "allowances": [
    {
      "employee": 1,
      "allowance_type": 2,
      "amount": 5000.00,
      "effective_from": "2024-01-01",
      "effective_to": "2024-12-31",
      "is_active": true,
      "remarks": "Allowance 1"
    },
    {
      "employee": 2,
      "allowance_type": 3,
      "amount": 3000.00,
      "effective_from": "2024-01-01",
      "is_active": true,
      "remarks": "Allowance 2"
    }
  ]
}
```

**Validation:**
- All allowances must be valid for transaction to commit
- Any validation error causes complete rollback
- Returns detailed error information for each failed record

**Returns (Success):**
```json
{
  "message": "Successfully created 2 allowances",
  "allowances": [
    {
      "id": 1,
      "employee": 1,
      "allowance_type": 2,
      "amount": 5000.00,
      ...
    },
    {
      "id": 2,
      "employee": 2,
      "allowance_type": 3,
      "amount": 3000.00,
      ...
    }
  ]
}
```

**Returns (Error):**
```json
{
  "error": "Validation errors",
  "details": [
    {
      "index": 0,
      "data": {...},
      "errors": {"amount": ["This field is required."]}
    }
  ]
}
```

**Status Codes:**
- `201 CREATED`: All allowances created successfully
- `400 BAD_REQUEST`: Validation errors or invalid input format

**Transaction:** All-or-nothing atomic transaction

**Audit Log:** Records bulk CREATE action with count and all created allowances

---

### 8. GET /allowance-types/
**Purpose:** Get all active allowance types for a specific company.

**Permission Required:** `employee-allowances` (view)

**Query Parameters:**
- `company_id`: Company ID (required)

**Filters:**
- Only active allowance types (`is_active=true`)
- Filtered by company

**Returns:**
```json
[
  {
    "id": 1,
    "allowance_code": "HRA",
    "allowance_name": "House Rent Allowance",
    "calculation_type": "fixed",
    "default_amount": 5000.00
  },
  {
    "id": 2,
    "allowance_code": "TA",
    "allowance_name": "Transport Allowance",
    "calculation_type": "percentage",
    "default_amount": 10.00
  }
]
```

**Error Responses:**
- `400 BAD_REQUEST`: Missing company_id parameter
- `500 INTERNAL_SERVER_ERROR`: Server error

---

### 9. GET /download-template/
**Purpose:** Download an Excel template file for bulk employee allowance data entry.

**Permission Required:** `employee-allowances` (create)

**Query Parameters:**
- `company_pk`: Company ID (required)

**Process:**
- Fetches company information
- Retrieves all employees for user's accessible companies and locations
- Retrieves all active allowance types for the company
- Generates Excel workbook with multiple sheets

**Template Structure:**

**Sheet 1: Template - Bulk Allowance Add**
- Main data entry sheet with headers:
  - Employee ID (required)
  - Allowance Type Code (required)
  - Amount (optional)
  - Effective From Date (required, format: YYYY-MM-DD)
  - Effective To Date (optional, format: YYYY-MM-DD)
  - Is Active (optional, default: true)
  - Remarks (optional)

**Sheet 2: Employees**
- Reference sheet with columns:
  - Employee ID
  - First Name
  - Last Name
- Lists all employees from user's accessible companies/locations

**Sheet 3: Allowance Types**
- Reference sheet with columns:
  - Allowance Code
  - Allowance Name
  - Calculation Type
  - Default Amount
- Lists all active allowance types for the company

**Returns:**
- Excel file download with filename: `{company_name}_bulk_allowance_add_template.xlsx`
- Content-Type: `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`

**Error Responses:**
- `400 BAD_REQUEST`: Missing company_pk parameter or error generating template

**Audit Log:** Records CREATE action for template download

---

### 10. POST /bulk-create-from-excel/
**Purpose:** Process uploaded Excel file to create multiple employee allowances.

**Permission Required:** `employee-allowances` (create)

**Body (multipart/form-data):**
- `company_pk`: Company ID (required)
- `file`: Excel file (.xlsx) (required)

**Process:**

1. **File Validation:**
   - Validates company exists
   - Loads Excel workbook
   - Verifies 'Template - Bulk Allowance Add' sheet exists

2. **Row Processing:**
   - Skips header row (row 1)
   - Processes each data row starting from row 2
   - Extracts: employee_id, allowance_type_code, amount, effective_from_date, effective_to_date, is_active, remarks

3. **Data Validation:**
   - **Required Fields**: employee_id, allowance_type_code, effective_from_date
   - **Employee Lookup**: Validates employee exists by employee_id
   - **Allowance Type Lookup**: Validates allowance type exists by allowance_code for the company
   - **Date Format**: YYYY-MM-DD (uses `DateConversion.convert_to_date()`)
   - **Amount**: Optional numeric value
   - **Is Active**: Boolean parsing (true/yes/1/active or false/no/0/inactive)
   - **Duplicate Check**: Prevents duplicate allowances for same employee, type, and effective date

4. **Error Tracking:**
   - Collects all validation errors with row numbers
   - Continues processing all rows even if errors found
   - Returns comprehensive error report

5. **Bulk Creation:**
   - Uses `bulk_create()` for efficient database insertion
   - All successful records created in single atomic transaction
   - Errors do not prevent creation of valid records

**Validation Rules:**
- **Date Format**: Must be YYYY-MM-DD
- **Amount**: Must be valid numeric value if provided
- **Employee ID**: Must exist in system
- **Allowance Type Code**: Must be valid active code for the company
- **Duplicate Prevention**: Same employee + allowance type + effective date combination not allowed
- **Is Active Values**: Accepts boolean, string ('true', 'yes', '1', 'active'), or numeric (0/1)

**Returns (Success):**
```json
{
  "message": "Successfully created 10 allowances.",
  "errors": [],
  "created_count": 10
}
```

**Returns (Partial Success):**
```json
{
  "message": "Successfully created 8 allowances.",
  "errors": [
    "Row 3: Employee ID 'EMP999' not found",
    "Row 7: Allowance type code 'INVALID' not found"
  ],
  "created_count": 8
}
```

**Returns (Error):**
```json
{
  "error": "Template sheet not found in the uploaded file!"
}
```

**Status Codes:**
- `201 CREATED`: All allowances created successfully (no errors)
- `207 MULTI_STATUS`: Some allowances created with errors
- `400 BAD_REQUEST`: Missing required parameters or file validation error
- `404 NOT_FOUND`: Company not found

**Error Messages:**
- "Row X: employee_id, allowance_type_code, effective_from_date are required."
- "Row X: Employee ID 'XXX' not found"
- "Row X: Allowance type code 'XXX' not found"
- "Row X: Invalid date format, the correct format is YYYY-MM-DD"
- "Row X: Invalid amount format"
- "Row X: Allowance already exists for employee 'XXX' with type 'YYY' and same effective date"

**Transaction:** Atomic transaction for bulk creation

**Audit Log:** Records bulk CREATE action with count and created allowances info

---

## Common Response Codes

- `200 OK`: Request successful
- `201 CREATED`: Resource created successfully
- `204 NO_CONTENT`: Resource deleted successfully
- `207 MULTI_STATUS`: Partial success (bulk operations with some errors)
- `400 BAD_REQUEST`: Invalid request parameters or validation errors
- `404 NOT_FOUND`: Resource not found
- `500 INTERNAL_SERVER_ERROR`: Server error

## Authentication & Permissions

All endpoints require:
- User authentication (`IsAuthenticated`)
- Specific permission levels based on operation:
  - `employee-allowances` (view): Read operations
  - `employee-allowances` (create): Create operations
  - `employee-allowances` (update): Update operations
  - `employee-allowances` (delete): Delete operations
  - `restricted` (view): Specific allowance fetch operations

## Data Filtering

All fetch operations automatically filter by:
- User's accessible companies
- User's accessible locations
- Applied via `PrivateUserData._get_user_company_and_location(request)`

## Audit Logging

All operations are logged with:
- Request details
- Action type (READ, CREATE, UPDATE, DELETE)
- Model name (EmployeeAllowance)
- Record ID
- Changes (for create/update/delete operations)
- Implemented via `AuditLogMixin`

## Notes

- All create/update/delete operations use database transactions for data integrity
- Bulk operations provide detailed error reporting without stopping entire process
- Excel template includes reference sheets for easy data entry
- Date format must be YYYY-MM-DD throughout the system
- Duplicate prevention checks employee + allowance type + effective date combination