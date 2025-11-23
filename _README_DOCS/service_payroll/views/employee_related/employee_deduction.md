# Employee Deduction ViewSet Documentation

## Overview
ViewSet for managing employee deductions with support for CRUD operations, bulk operations, and Excel-based bulk import/export functionality.

## Endpoints

## Base URL: `api/service_payroll/employee-deductions/`

### 1. GET /fetch-all/
**Purpose:** Fetch all employee deductions for the authenticated user's companies and locations.

**Permission Required:** `employee-deductions` (view)

**Query Parameters:** None

**Filters:**
- Filtered by user's accessible companies and locations
- Includes related employee, deduction type, and company data

**Returns:**
```json
[
  {
    "id": 1,
    "employee": {...},
    "deduction_type": {...},
    "amount": 2000.00,
    "max_deduction_amount": 5000.00,
    "effective_from": "2024-01-01",
    "effective_to": "2024-12-31",
    "is_active": true,
    "remarks": "Monthly tax deduction"
  }
]
```

**Audit Log:** Records READ action for all deductions

---

### 2. GET /<int:pk>/fetch-deduction/
**Purpose:** Fetch a single employee deduction by ID.

**Permission Required:** `restricted` (view)

**URL Parameters:**
- `pk`: Deduction ID (required)

**Returns:**
```json
{
  "id": 1,
  "employee": {...},
  "deduction_type": {...},
  "amount": 2000.00,
  "max_deduction_amount": 5000.00,
  "effective_from": "2024-01-01",
  "effective_to": "2024-12-31",
  "is_active": true,
  "remarks": "Monthly tax deduction"
}
```

**Error Responses:**
- `404 NOT_FOUND`: Deduction not found

**Audit Log:** Records READ action for specific deduction

---

### 3. GET /fetch-by-employee/
**Purpose:** Fetch all deductions for a specific employee with optional active-only filter.

**Permission Required:** `restricted` (view)

**Query Parameters:**
- `employee_id`: Employee ID (required)
- `active_only`: Filter active deductions only - `true`/`false` (optional, default: `false`)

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
    "deduction_type": {...},
    "amount": 2000.00,
    "max_deduction_amount": 5000.00,
    "effective_from": "2024-01-01",
    "effective_to": null,
    "is_active": true,
    "remarks": "Active deduction"
  }
]
```

**Error Responses:**
- `400 BAD_REQUEST`: Missing employee_id parameter
- `404 NOT_FOUND`: Employee not found or query error

**Audit Log:** Records READ action for employee deductions

---

### 4. POST /create/
**Purpose:** Create a new employee deduction.

**Permission Required:** `employee-deductions` (create)

**Request Body:**
```json
{
  "employee": 1,
  "deduction_type": 2,
  "amount": 2000.00,
  "max_deduction_amount": 5000.00,
  "effective_from": "2024-01-01",
  "effective_to": "2024-12-31",
  "is_active": true,
  "remarks": "Tax deduction"
}
```

**Returns:**
```json
{
  "id": 1,
  "employee": 1,
  "deduction_type": 2,
  "amount": 2000.00,
  "max_deduction_amount": 5000.00,
  "effective_from": "2024-01-01",
  "effective_to": "2024-12-31",
  "is_active": true,
  "remarks": "Tax deduction"
}
```

**Status Codes:**
- `201 CREATED`: Deduction created successfully
- `400 BAD_REQUEST`: Validation errors

**Transaction:** All operations wrapped in database transaction

**Audit Log:** Records CREATE action with full deduction data

---

### 5. PUT /<int:pk>/update/
**Purpose:** Update an existing employee deduction.

**Permission Required:** `employee-deductions` (update)

**URL Parameters:**
- `pk`: Deduction ID (required)

**Request Body:**
```json
{
  "employee": 1,
  "deduction_type": 2,
  "amount": 2500.00,
  "max_deduction_amount": 6000.00,
  "effective_from": "2024-01-01",
  "effective_to": "2024-12-31",
  "is_active": true,
  "remarks": "Updated tax deduction"
}
```

**Returns:**
```json
{
  "id": 1,
  "employee": 1,
  "deduction_type": 2,
  "amount": 2500.00,
  "max_deduction_amount": 6000.00,
  "effective_from": "2024-01-01",
  "effective_to": "2024-12-31",
  "is_active": true,
  "remarks": "Updated tax deduction"
}
```

**Status Codes:**
- `200 OK`: Deduction updated successfully
- `400 BAD_REQUEST`: Validation errors
- `404 NOT_FOUND`: Deduction not found

**Transaction:** All operations wrapped in database transaction

**Audit Log:** Records UPDATE action with change tracking (old vs new values)

---

### 6. DELETE /<int:pk>/delete/
**Purpose:** Delete an employee deduction.

**Permission Required:** `employee-deductions` (delete)

**URL Parameters:**
- `pk`: Deduction ID (required)

**Returns:** No content (status 204)

**Status Codes:**
- `204 NO_CONTENT`: Deduction deleted successfully
- `404 NOT_FOUND`: Deduction not found

**Transaction:** All operations wrapped in database transaction

**Audit Log:** Records DELETE action with deleted deduction data

---

### 7. POST /bulk-create/
**Purpose:** Bulk create multiple employee deductions in a single transaction.

**Permission Required:** `employee-deductions` (create)

**Request Body:**
```json
{
  "deductions": [
    {
      "employee": 1,
      "deduction_type": 2,
      "amount": 2000.00,
      "max_deduction_amount": 5000.00,
      "effective_from": "2024-01-01",
      "effective_to": "2024-12-31",
      "is_active": true,
      "remarks": "Deduction 1"
    },
    {
      "employee": 2,
      "deduction_type": 3,
      "amount": 1500.00,
      "max_deduction_amount": 3000.00,
      "effective_from": "2024-01-01",
      "is_active": true,
      "remarks": "Deduction 2"
    }
  ]
}
```

**Validation:**
- All deductions must be valid for transaction to commit
- Any validation error causes complete rollback
- Returns detailed error information for each failed record

**Returns (Success):**
```json
{
  "message": "Successfully created 2 deductions",
  "deductions": [
    {
      "id": 1,
      "employee": 1,
      "deduction_type": 2,
      "amount": 2000.00,
      ...
    },
    {
      "id": 2,
      "employee": 2,
      "deduction_type": 3,
      "amount": 1500.00,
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
- `201 CREATED`: All deductions created successfully
- `400 BAD_REQUEST`: Validation errors or invalid input format

**Transaction:** All-or-nothing atomic transaction

**Audit Log:** Records bulk CREATE action with count and all created deductions

---

### 8. GET /deduction-types/
**Purpose:** Get all active deduction types for a specific company.

**Permission Required:** `employee-deductions` (view)

**Query Parameters:**
- `company_id`: Company ID (required)

**Filters:**
- Only active deduction types (`is_active=true`)
- Filtered by company

**Returns:**
```json
[
  {
    "id": 1,
    "deduction_code": "TAX",
    "deduction_name": "Income Tax",
    "calculation_type": "fixed",
    "default_amount": 2000.00,
    "max_deduction_amount": 10000.00
  },
  {
    "id": 2,
    "deduction_code": "PF",
    "deduction_name": "Provident Fund",
    "calculation_type": "percentage",
    "default_amount": 10.00,
    "max_deduction_amount": 5000.00
  }
]
```

**Error Responses:**
- `400 BAD_REQUEST`: Missing company_id parameter
- `500 INTERNAL_SERVER_ERROR`: Server error

---

### 9. GET /download-template/
**Purpose:** Download an Excel template file for bulk employee deduction data entry.

**Permission Required:** `employee-deductions` (create)

**Query Parameters:**
- `company_pk`: Company ID (required)

**Process:**
- Fetches company information
- Retrieves all employees for user's accessible companies and locations
- Retrieves all active deduction types for the company
- Generates Excel workbook with multiple sheets

**Template Structure:**

**Sheet 1: Template - Bulk Deduction Add**
- Main data entry sheet with headers:
  - Employee ID (required)
  - Deduction Type Code (required)
  - Amount (optional)
  - Max Deduction Amount (optional)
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

**Sheet 3: Deduction Types**
- Reference sheet with columns:
  - Deduction Code
  - Deduction Name
  - Calculation Type
  - Default Amount
  - Max Deduction Amount
- Lists all active deduction types for the company

**Returns:**
- Excel file download with filename: `{company_name}_bulk_deduction_add_template.xlsx`
- Content-Type: `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`

**Error Responses:**
- `400 BAD_REQUEST`: Missing company_pk parameter or error generating template

**Audit Log:** Records CREATE action for template download

---

### 10. POST /bulk-create-from-excel/
**Purpose:** Process uploaded Excel file to create multiple employee deductions.

**Permission Required:** `employee-deductions` (create)

**Body (multipart/form-data):**
- `company_pk`: Company ID (required)
- `file`: Excel file (.xlsx) (required)

**Process:**

1. **File Validation:**
   - Validates company exists
   - Loads Excel workbook
   - Verifies 'Template - Bulk Deduction Add' sheet exists

2. **Row Processing:**
   - Skips header row (row 1)
   - Processes each data row starting from row 2
   - Extracts: employee_id, deduction_type_code, amount, max_deduction_amount, effective_from_date, effective_to_date, is_active, remarks

3. **Data Validation:**
   - **Required Fields**: employee_id, deduction_type_code, effective_from_date
   - **Employee Lookup**: Validates employee exists by employee_id
   - **Deduction Type Lookup**: Validates deduction type exists by deduction_code for the company
   - **Date Format**: YYYY-MM-DD (uses `DateConversion.convert_to_date()`)
   - **Amount**: Optional numeric value
   - **Max Deduction Amount**: Optional numeric value
   - **Is Active**: Boolean parsing (true/yes/1/active or false/no/0/inactive)
   - **Duplicate Check**: Prevents duplicate deductions for same employee, type, and effective date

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
- **Max Deduction Amount**: Must be valid numeric value if provided
- **Employee ID**: Must exist in system
- **Deduction Type Code**: Must be valid active code for the company
- **Duplicate Prevention**: Same employee + deduction type + effective date combination not allowed
- **Is Active Values**: Accepts boolean, string ('true', 'yes', '1', 'active'), or numeric (0/1)

**Returns (Success):**
```json
{
  "message": "Successfully created 10 deductions.",
  "errors": [],
  "created_count": 10
}
```

**Returns (Partial Success):**
```json
{
  "message": "Successfully created 8 deductions.",
  "errors": [
    "Row 3: Employee ID 'EMP999' not found",
    "Row 7: Deduction type code 'INVALID' not found"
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
- `201 CREATED`: All deductions created successfully (no errors)
- `207 MULTI_STATUS`: Some deductions created with errors
- `400 BAD_REQUEST`: Missing required parameters or file validation error
- `404 NOT_FOUND`: Company not found

**Error Messages:**
- "Row X: employee_id, deduction_type_code, effective_from_date are required."
- "Row X: Employee ID 'XXX' not found"
- "Row X: Deduction type code 'XXX' not found"
- "Row X: Invalid date format, the correct format is YYYY-MM-DD"
- "Row X: Invalid amount format"
- "Row X: Invalid max deduction amount format"
- "Row X: Deduction already exists for employee 'XXX' with type 'YYY' and same effective date"

**Transaction:** Atomic transaction for bulk creation

**Audit Log:** Records bulk CREATE action with count and created deductions info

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
  - `employee-deductions` (view): Read operations
  - `employee-deductions` (create): Create operations
  - `employee-deductions` (update): Update operations
  - `employee-deductions` (delete): Delete operations
  - `restricted` (view): Specific deduction fetch operations

## Data Filtering

All fetch operations automatically filter by:
- User's accessible companies
- User's accessible locations
- Applied via `PrivateUserData._get_user_company_and_location(request)`

## Audit Logging

All operations are logged with:
- Request details
- Action type (READ, CREATE, UPDATE, DELETE)
- Model name (EmployeeDeduction)
- Record ID
- Changes (for create/update/delete operations)
- Implemented via `AuditLogMixin`

## Notes

- All create/update/delete operations use database transactions for data integrity
- Bulk operations provide detailed error reporting without stopping entire process
- Excel template includes reference sheets for easy data entry
- Date format must be YYYY-MM-DD throughout the system
- Duplicate prevention checks employee + deduction type + effective date combination
- Max deduction amount field is optional and can be used to cap deduction limits