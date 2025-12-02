# Bonus Record ViewSet Documentation

## Overview
ViewSet for managing bonus records with comprehensive CRUD operations, approval workflows, bulk operations, and audit logging capabilities. Provides endpoints for creating, reading, updating, deleting, approving, and bulk importing bonus records with permission-based access control.

## Endpoints

## Base URL: `api/service_payroll/bonus-records/`

---

### 1. GET /fetch-all/
**Purpose:** Fetch all bonus records accessible to the authenticated user based on their company and location access.

**Authentication:** Required

**Permissions:** `['bonus-records']` with `['view']` access

**Query Parameters:** None

**Process:**
- Retrieves user's accessible companies and locations
- Fetches all bonus records for employees in those companies and locations
- Includes related employee, bonus_type, and company data via `select_related`
- Logs read action in audit trail

**Returns:**
```json
[
  {
    "id": 1,
    "employee": {
      "employee_id": "EMP001",
      "employee_first_name": "John",
      "employee_last_name": "Doe"
    },
    "bonus_type": {
      "id": 1,
      "bonus_code": "PERF",
      "bonus_name": "Performance Bonus"
    },
    "bonus_amount": "5000.00",
    "bonus_date": "2024-12-15",
    "pay_period": 5,
    "status": "APPROVED",
    "remarks": "Q4 Performance Bonus",
    "approved_by": "MGR001",
    "approved_at": "2024-12-10T14:30:00Z",
    "created_at": "2024-12-01T10:00:00Z",
    "updated_at": "2024-12-10T14:30:00Z"
  }
]
```

**Success Response:**
- **Status Code:** `200 OK`
- **Body:** Array of bonus record objects with list serializer

**Error Responses:** None explicitly handled (returns empty array if no data)

---

### 2. GET /<int:pk>/fetch-bonus-record/
**Purpose:** Fetch a single bonus record by ID.

**Authentication:** Required

**Permissions:** `['restricted']` with `['view']` access

**URL Parameters:**
- `pk`: Bonus record ID (required)

**Process:**
- Retrieves specific bonus record by primary key
- Returns 404 if not found
- Logs read action in audit trail

**Returns:**
```json
{
  "id": 1,
  "employee": 1,
  "bonus_type": 1,
  "bonus_amount": "5000.00",
  "bonus_date": "2024-12-15",
  "pay_period": 5,
  "status": "APPROVED",
  "remarks": "Q4 Performance Bonus",
  "approved_by": 10,
  "approved_at": "2024-12-10T14:30:00Z",
  "created_at": "2024-12-01T10:00:00Z",
  "updated_at": "2024-12-10T14:30:00Z"
}
```

**Success Response:**
- **Status Code:** `200 OK`
- **Body:** Single bonus record object

**Error Responses:**
- `404 NOT_FOUND`: Bonus record not found
```json
  {
    "error": "Bonus record not found"
  }
```

---

### 3. GET /fetch-bonus-amount/
**Purpose:** Calculate and fetch the bonus amount for a specific employee and bonus type combination.

**Authentication:** Required

**Permissions:** `['bonus-records']` with `['view']` access

**Query Parameters:**
- `employee_id`: Employee ID (required)
- `bonus_type_id`: Bonus type ID (required)

**Process:**
- Validates both parameters are provided
- Fetches employee and bonus type records
- Validates they belong to the same company
- Creates temporary bonus record to calculate amount
- Returns calculated amount or error if calculation fails

**Returns (Success):**
```json
{
  "employee_id": "EMP001",
  "bonus_type_id": 1,
  "bonus_type_name": "Performance Bonus",
  "calculation_type": "PERCENTAGE",
  "calculated_amount": "5000.00",
  "message": "This amount can be overridden in the bonus record"
}
```

**Returns (Calculation Error):**
```json
{
  "employee_id": "EMP001",
  "bonus_type_id": 1,
  "bonus_type_name": "Performance Bonus",
  "calculation_type": "PERCENTAGE",
  "calculated_amount": "0.00",
  "error": "Employee has no active salary structure",
  "message": "Please set bonus amount manually"
}
```

**Success Response:**
- **Status Code:** `200 OK`
- **Body:** Calculated bonus amount details

**Error Responses:**
- `400 BAD_REQUEST`: Missing required parameters
```json
  {
    "error": "employee_id and bonus_type_id parameters are required"
  }
```
- `400 BAD_REQUEST`: Cross-company validation error
```json
  {
    "error": "Employee and bonus type must belong to the same company"
  }
```
- `404 NOT_FOUND`: Employee not found
```json
  {
    "error": "Employee with ID EMP001 not found"
  }
```
- `404 NOT_FOUND`: Bonus type not found or inactive
```json
  {
    "error": "Bonus type with ID 1 not found or inactive"
  }
```

---

### 4. GET /fetch-by-employee/
**Purpose:** Fetch bonus records filtered by employee.

**Authentication:** Required

**Permissions:** `['restricted']` with `['view']` access

**Query Parameters:**
- `employee_id`: Employee ID (required)

**Process:**
- Validates employee_id parameter is provided
- Filters bonus records by employee ID
- Includes related employee, bonus_type, and company data
- Logs read action with employee identifier

**Returns:**
```json
[
  {
    "id": 1,
    "employee": {
      "employee_id": "EMP001",
      "employee_first_name": "John",
      "employee_last_name": "Doe"
    },
    "bonus_type": {
      "id": 1,
      "bonus_code": "PERF",
      "bonus_name": "Performance Bonus"
    },
    "bonus_amount": "5000.00",
    "bonus_date": "2024-12-15",
    "status": "APPROVED"
  }
]
```

**Success Response:**
- **Status Code:** `200 OK`
- **Body:** Array of bonus record objects for specified employee

**Error Responses:**
- `400 BAD_REQUEST`: Missing employee_id parameter
```json
  {
    "error": "employee_id parameter is required"
  }
```
- `400 BAD_REQUEST`: Error fetching data
```json
  {
    "error": "Error message"
  }
```

---

### 5. GET /fetch-by-status/
**Purpose:** Fetch bonus records filtered by status.

**Authentication:** Required

**Permissions:** `['restricted']` with `['view']` access

**Query Parameters:**
- `status`: Bonus record status (required) - Valid values: `PENDING`, `APPROVED`, `REJECTED`, `PAID`

**Process:**
- Validates status parameter is provided
- Filters bonus records by specified status
- Includes related employee, bonus_type, and company data
- Logs read action with status identifier

**Returns:**
```json
[
  {
    "id": 1,
    "employee": {
      "employee_id": "EMP001",
      "employee_first_name": "John",
      "employee_last_name": "Doe"
    },
    "bonus_type": {
      "id": 1,
      "bonus_code": "PERF",
      "bonus_name": "Performance Bonus"
    },
    "bonus_amount": "5000.00",
    "status": "APPROVED"
  }
]
```

**Success Response:**
- **Status Code:** `200 OK`
- **Body:** Array of bonus record objects with specified status

**Error Responses:**
- `400 BAD_REQUEST`: Missing status parameter
```json
  {
    "error": "status parameter is required"
  }
```
- `400 BAD_REQUEST`: Error fetching data
```json
  {
    "error": "Error message"
  }
```

---

### 6. GET /fetch-pending-approvals/
**Purpose:** Fetch all bonus records with pending approval status.

**Authentication:** Required

**Permissions:** `['restricted']` with `['view']` access

**Query Parameters:** None

**Process:**
- Filters bonus records where status is `PENDING`
- Includes related employee, bonus_type, and company data
- Logs read action in audit trail

**Returns:**
```json
[
  {
    "id": 1,
    "employee": {
      "employee_id": "EMP001",
      "employee_first_name": "John",
      "employee_last_name": "Doe"
    },
    "bonus_type": {
      "id": 1,
      "bonus_code": "PERF",
      "bonus_name": "Performance Bonus"
    },
    "bonus_amount": "5000.00",
    "status": "PENDING"
  }
]
```

**Success Response:**
- **Status Code:** `200 OK`
- **Body:** Array of pending bonus record objects

**Error Responses:** None explicitly handled (returns empty array if no data)

---

### 7. POST /create/
**Purpose:** Create a new bonus record.

**Authentication:** Required

**Permissions:** `['restricted']` with `['view']` AND `['bonus-records']` with `['create']` access

**Body (application/json):**
```json
{
  "employee": 1,
  "bonus_type": 1,
  "bonus_amount": "5000.00",
  "bonus_date": "2024-12-15",
  "pay_period": 5,
  "status": "PENDING",
  "remarks": "Q4 Performance Bonus"
}
```

**Required Fields:**
- `employee`: Employee ID (foreign key)
- `bonus_type`: Bonus type ID (foreign key)
- `bonus_date`: Date of bonus (YYYY-MM-DD format)

**Optional Fields:**
- `bonus_amount`: Bonus amount (if not provided, will be calculated based on bonus type)
- `pay_period`: Pay period ID (foreign key)
- `status`: Status of bonus record (defaults to PENDING)
- `remarks`: Additional notes or comments

**Process:**
- Validates all required fields
- Creates bonus record within database transaction
- Logs create action with complete record data
- Bonus amount can be auto-calculated if not provided

**Returns:**
```json
{
  "id": 1,
  "employee": 1,
  "bonus_type": 1,
  "bonus_amount": "5000.00",
  "bonus_date": "2024-12-15",
  "pay_period": 5,
  "status": "PENDING",
  "remarks": "Q4 Performance Bonus",
  "approved_by": null,
  "approved_at": null,
  "created_at": "2024-12-01T10:00:00Z",
  "updated_at": "2024-12-01T10:00:00Z"
}
```

**Success Response:**
- **Status Code:** `201 CREATED`
- **Body:** Created bonus record object

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors
```json
  {
    "employee": ["This field is required."]
  }
```
- `400 BAD_REQUEST`: General error
```json
  {
    "error": "Error message"
  }
```

---

### 8. PUT /<int:pk>/update/
**Purpose:** Update an existing bonus record (full update).

**Authentication:** Required

**Permissions:** `['bonus-records']` with `['update']` access

**URL Parameters:**
- `pk`: Bonus record ID (required)

**Body (application/json):**
```json
{
  "employee": 1,
  "bonus_type": 1,
  "bonus_amount": "6000.00",
  "bonus_date": "2024-12-15",
  "pay_period": 5,
  "status": "PENDING",
  "remarks": "Updated Q4 Performance Bonus"
}
```

**Process:**
- Validates bonus record exists
- Checks if record status allows updates (cannot update PAID, APPROVED, or REJECTED records)
- Captures old data for change tracking
- Validates all required fields in request
- Updates bonus record within database transaction
- Compares old and new data to log specific changes

**Returns:**
```json
{
  "id": 1,
  "employee": 1,
  "bonus_type": 1,
  "bonus_amount": "6000.00",
  "bonus_date": "2024-12-15",
  "pay_period": 5,
  "status": "PENDING",
  "remarks": "Updated Q4 Performance Bonus",
  "created_at": "2024-12-01T10:00:00Z",
  "updated_at": "2024-12-05T15:20:00Z"
}
```

**Success Response:**
- **Status Code:** `200 OK`
- **Body:** Updated bonus record object

**Error Responses:**
- `400 BAD_REQUEST`: Status restriction
```json
  {
    "error": "Cannot update bonus record that has been paid, approved, or rejected"
  }
```
- `400 BAD_REQUEST`: Validation errors
```json
  {
    "bonus_amount": ["Ensure this value is greater than 0."]
  }
```
- `404 NOT_FOUND`: Bonus record not found
```json
  {
    "error": "Bonus record not found"
  }
```

---

### 9. PATCH /<int:pk>/approve/
**Purpose:** Approve a pending bonus record.

**Authentication:** Required

**Permissions:** `['bonus-records']` with `['approve']` access

**URL Parameters:**
- `pk`: Bonus record ID (required)

**Body (application/json):**
```json
{
  "remarks": "Approved based on Q4 performance metrics"
}
```

**Optional Fields:**
- `remarks`: Additional approval remarks

**Process:**
- Validates bonus record exists
- Checks status is `PENDING` (only pending records can be approved)
- Validates user has employee profile
- Updates status to `APPROVED`
- Records approver and approval timestamp
- Logs approval action in audit trail

**Returns:**
```json
{
  "id": 1,
  "status": "APPROVED",
  "approved_by": "MGR001",
  "approved_at": "2024-12-10T14:30:00Z",
  "message": "Bonus record approved successfully"
}
```

**Success Response:**
- **Status Code:** `200 OK`
- **Body:** Approval confirmation with details

**Error Responses:**
- `400 BAD_REQUEST`: Invalid status for approval
```json
  {
    "error": "Cannot approve bonus record with status 'APPROVED'"
  }
```
- `400 BAD_REQUEST`: User without employee profile
```json
  {
    "error": "User must have an employee profile to approve bonuses"
  }
```
- `404 NOT_FOUND`: Bonus record not found
```json
  {
    "error": "Bonus record not found"
  }
```

---

### 10. PATCH /<int:pk>/reject/
**Purpose:** Reject a pending bonus record.

**Authentication:** Required

**Permissions:** `['restricted']` with `['view']` access

**URL Parameters:**
- `pk`: Bonus record ID (required)

**Body (application/json):**
```json
{
  "remarks": "Does not meet performance criteria"
}
```

**Optional Fields:**
- `remarks`: Reason for rejection

**Process:**
- Validates bonus record exists
- Checks status is `PENDING` (only pending records can be rejected)
- Validates user has employee profile
- Updates status to `REJECTED`
- Records approver (rejector) and timestamp
- Logs rejection action in audit trail

**Returns:**
```json
{
  "id": 1,
  "status": "REJECTED",
  "approved_by": "MGR001",
  "approved_at": "2024-12-10T14:30:00Z",
  "message": "Bonus record rejected successfully"
}
```

**Success Response:**
- **Status Code:** `200 OK`
- **Body:** Rejection confirmation with details

**Error Responses:**
- `400 BAD_REQUEST`: Invalid status for rejection
```json
  {
    "error": "Cannot reject bonus record with status 'APPROVED'"
  }
```
- `400 BAD_REQUEST`: User without employee profile
```json
  {
    "error": "User must have an employee profile to reject bonuses"
  }
```
- `404 NOT_FOUND`: Bonus record not found
```json
  {
    "error": "Bonus record not found"
  }
```

---

### 11. PATCH /<int:pk>/mark-as-paid/
**Purpose:** Mark an approved bonus record as paid.

**Authentication:** Required

**Permissions:** `['bonus-records']` with `['update']` access

**URL Parameters:**
- `pk`: Bonus record ID (required)

**Body:** None required

**Process:**
- Validates bonus record exists
- Checks status is `APPROVED` (only approved records can be marked as paid)
- Updates status to `PAID`
- Logs status change in audit trail

**Returns:**
```json
{
  "id": 1,
  "status": "PAID",
  "message": "Bonus record marked as paid successfully"
}
```

**Success Response:**
- **Status Code:** `200 OK`
- **Body:** Confirmation with new status

**Error Responses:**
- `400 BAD_REQUEST`: Invalid status for payment
```json
  {
    "error": "Cannot mark bonus record as paid with status 'PENDING'. Must be approved first."
  }
```
- `404 NOT_FOUND`: Bonus record not found
```json
  {
    "error": "Bonus record not found"
  }
```

---

### 12. DELETE /<int:pk>/delete/
**Purpose:** Delete a bonus record.

**Authentication:** Required

**Permissions:** `['bonus-records']` with `['delete']` access

**URL Parameters:**
- `pk`: Bonus record ID (required)

**Process:**
- Validates bonus record exists
- Checks if record can be deleted (cannot delete APPROVED or PAID records)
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
- `400 BAD_REQUEST`: Status restriction
```json
  {
    "error": "Cannot delete bonus record that has been approved or paid"
  }
```
- `404 NOT_FOUND`: Bonus record not found
```json
  {
    "error": "Bonus record not found"
  }
```

---

### 13. GET /download-template/
**Purpose:** Download an Excel template file for bulk bonus record creation.

**Authentication:** Required

**Permissions:** `['bonus-records']` with `['create']` access

**Query Parameters:**
- `company_pk`: Company ID (required)

**Process:**
- Validates company_pk parameter is provided
- Fetches company information
- Retrieves active employees of the company
- Retrieves active bonus types of the company
- Retrieves pay periods of the company
- Generates Excel workbook with multiple sheets:
  - **Template - Bulk Bonus Record**: Main data entry sheet with example rows
  - **Bonus Types**: Reference list of available bonus types with calculation details

**Template Structure:**

**Main Template Sheet Headers:**
1. **Employee ID** (Required)
2. **Bonus Type Code** (Required)
3. **Bonus Amount (Optional)** - Leave blank for auto-calculation based on bonus type
4. **Bonus Date (YYYY-MM-DD)** (Required)
5. **Pay Period Name (Optional)**
6. **Remarks (Optional)**

**Example Rows:**
- Fixed amount bonus example
- Percentage-based bonus example (auto-calculated)
- Variable bonus with base amount example

**Bonus Types Reference Sheet:**
- Lists all active bonus types with their codes, names, calculation types, default amounts, and percentages
- Helps users understand which bonus codes are available and how they calculate

**Returns:** 
- Excel file download with filename: `{company_name}_bulk_bonus_record_template.xlsx`
- Content-Type: `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`

**Success Response:**
- **Status Code:** `200 OK`
- **Body:** Excel file stream
- **Headers:** Content-Disposition with filename

**Error Responses:**
- `400 BAD_REQUEST`: Missing company_pk parameter
```json
  {
    "error": "Company information is missing in the request!"
  }
```
- `400 BAD_REQUEST`: Error generating template
```json
  {
    "error": "Error message"
  }
```

---

### 14. POST /bulk-add-bonus-records/
**Purpose:** Process uploaded Excel file to create multiple bonus records.

**Authentication:** Required

**Permissions:** `['bonus-records']` with `['create']` access

**Body (multipart/form-data):**
- `company_pk`: Company ID (required)
- `file`: Excel file (.xlsx) (required)

**Process:**

1. **File Validation:**
   - Validates company exists
   - Loads Excel workbook
   - Verifies 'Template - Bulk Bonus Record' sheet exists

2. **Row Processing:**
   - Skips header row
   - Extracts and validates all field data from each row
   - Validates required fields are present

3. **Data Validation:**
   - **Required Fields**: Employee ID, Bonus Type Code, Bonus Date
   - **Lookup Validation**: Verifies employee, bonus type, and pay period exist
   - **Date Parsing**: Converts bonus date to proper format (YYYY-MM-DD)
   - **Amount Validation**: Validates bonus amount is positive decimal if provided
   - **Cross-company Validation**: Ensures employee and bonus type belong to same company
   - **Status**: All bulk-created records are set to `APPROVED` status

4. **Bulk Creation:**
   - Creates all valid bonus records using `bulk_create`
   - Logs creation action with all created record IDs
   - Returns success count and any validation errors

**Validation Rules:**
- **Employee ID**: Must exist in the company
- **Bonus Type Code**: Must exist and be active in the company
- **Bonus Date**: Must be in YYYY-MM-DD format
- **Bonus Amount**: If provided, must be positive decimal; if not provided, will be auto-calculated
- **Pay Period**: If provided, must exist in the company
- **Cross-company**: Employee, bonus type, and pay period must all belong to the same company

**Returns (Success):**
```json
{
  "msg": "Successfully created 25 bonus records.",
  "errors": []
}
```

**Returns (Partial Success):**
```json
{
  "msg": "Successfully created 20 bonus records.",
  "errors": [
    "Row 3: Employee 'EMP999' not found",
    "Row 5: Bonus type 'INVALID' not found",
    "Row 7: Invalid date format, the correct format is YYYY-MM-DD",
    "Row 10: Employee and bonus type must belong to the same company",
    "Row 12: Bonus amount must be greater than zero"
  ]
}
```

**Success Response:**
- **Status Code:** `201 CREATED` (all records created)
- **Status Code:** `207 MULTI_STATUS` (some records created, some errors)
- **Body:** Summary with created count and error list

**Error Responses:**
- `400 BAD_REQUEST`: Missing company_pk
```json
  {
    "error": "company_pk is required"
  }
```
- `400 BAD_REQUEST`: Missing file
```json
  {
    "error": "Excel file is required"
  }
```
- `404 NOT_FOUND`: Company not found
```json
  {
    "error": "Company not found"
  }
```
- `400 BAD_REQUEST`: Template sheet not found
```json
  {
    "error": "Template sheet not found in the uploaded file!"
  }
```
- `400 BAD_REQUEST`: General processing error
```json
  {
    "error": "Error message"
  }
```

**Row-Level Error Messages:**
- `"Row {index}: employee_id, bonus_type_code, and bonus_date are required."`
- `"Row {index}: Employee '{employee_id}' not found"`
- `"Row {index}: Bonus type '{bonus_type_code}' not found"`
- `"Row {index}: Pay period '{pay_period_name}' not found"`
- `"Row {index}: Invalid date format, the correct format is YYYY-MM-DD"`
- `"Row {index}: Invalid bonus amount format"`
- `"Row {index}: Bonus amount must be greater than zero"`
- `"Row {index}: Employee and bonus type must belong to the same company"`
- `"Row {index}: Pay period must belong to the same company as bonus type"`

---

## Data Models

### BonusRecord Object
```json
{
  "id": "integer (read-only)",
  "employee": "integer (foreign key to EmployeeBasicInformation)",
  "bonus_type": "integer (foreign key to BonusType)",
  "bonus_amount": "decimal (auto-calculated if not provided)",
  "bonus_date": "date (YYYY-MM-DD)",
  "pay_period": "integer (foreign key to PayPeriod, optional)",
  "status": "string (PENDING, APPROVED, REJECTED, PAID)",
  "remarks": "string (optional)",
  "approved_by": "integer (foreign key to EmployeeBasicInformation, optional)",
  "approved_at": "datetime (read-only)",
  "created_at": "datetime (read-only)",
  "updated_at": "datetime (read-only)"
}
```

### Status Values
- `PENDING`: Newly created, awaiting approval
- `APPROVED`: Approved by manager, ready for payment
- `REJECTED`: Rejected by manager
- `PAID`: Payment processed

---

## Features

### Audit Logging
All operations (CREATE, READ, UPDATE, DELETE, APPROVE, REJECT) are logged with:
- User who performed the action
- Action type
- Model name
- Record ID(s)
- Changes made (for updates)
- Timestamp

### Permission System
Endpoints require specific permissions:
- **View operations:** `['bonus-records']` or `['restricted']` with `['view']`
- **Create operations:** `['bonus-records']` with `['create']`
- **Update operations:** `['bonus-records']` with `['update']`
- **Approve operations:** `['bonus-records']` with `['approve']`
- **Delete operations:** `['bonus-records']` with `['delete']`

### Data Access Control
- Users can only access bonus records for employees in their accessible companies and locations
- Implemented through `PrivateUserData._get_user_company_and_location()`

### Transaction Safety
- All write operations wrapped in database transactions
- Ensures data consistency and atomicity
- Automatic rollback on errors

### Approval Workflow
- **Pending → Approved**: Requires approval permission, records approver and timestamp
- **Pending → Rejected**: Requires view permission, records rejector and timestamp
- **Approved → Paid**: Requires update permission, changes status only
- Status-based restrictions prevent unauthorized changes

### Validation
- Status-based update restrictions (cannot update PAID, APPROVED, or REJECTED records)
- Status-based delete restrictions (cannot delete APPROVED or PAID records)
- Cross-company relationship validation
- Auto-calculation of bonus amounts based on bonus type
- User must have employee profile to approve/reject

### Bulk Operations
- Excel-based bulk import with template generation
- Row-by-row validation with detailed error reporting
- Partial success handling (creates valid records, reports errors)
- Auto-calculation support for bonus amounts
- All bulk-created records set to APPROVED status

---

## Error Handling

All endpoints return consistent error response format:
```json
{
  "error": "Error message describing what went wrong"
}
```

For bulk operations with partial success:
```json
{
  "msg": "Successfully created X bonus records.",
  "errors": [
    "Row-specific error messages"
  ]
}
```

Common error scenarios:
- Missing required parameters → `400 BAD_REQUEST`
- Validation errors → `400 BAD_REQUEST`
- Status restrictions → `400 BAD_REQUEST`
- Record not found → `404 NOT_FOUND`
- Cross-company validation failures → `400 BAD_REQUEST`
- User without employee profile → `400 BAD_REQUEST`

---

## Usage Examples

### Create Bonus Record
```bash
POST /api/service_payroll/bonus-records/create/
Content-Type: application/json

{
  "employee": 1,
  "bonus_type": 1,
  "bonus_amount": "5000.00",
  "bonus_date": "2024-12-15",
  "pay_period": 5,
  "status": "PENDING",
  "remarks": "Q4 Performance Bonus"
}
```

### Calculate Bonus Amount
```bash
GET /api/service_payroll/bonus-records/fetch-bonus-amount/?employee_id=EMP001&bonus_type_id=1
```

### Approve Bonus Record
```bash
PATCH /api/service_payroll/bonus-records/5/approve/
Content-Type: application/json

{
  "remarks": "Approved based on Q4 performance"
}
```

### Mark as Paid
```bash
PATCH /api/service_payroll/bonus-records/5/mark-as-paid/
```

### Download Bulk Template
```bash
GET /api/service_payroll/bonus-records/download-template/?company_pk=1
```

### Bulk Upload
```bash
POST /api/service_payroll/bonus-records/bulk-add-bonus-records/
Content-Type: multipart/form-data

company_pk=1
file=<bonus_records.xlsx>
```

### Fetch Pending Approvals
```bash
GET /api/service_payroll/bonus-records/fetch-pending-approvals/
```

### Fetch by Employee
```bash
GET /api/service_payroll/bonus-records/fetch-by-employee/?employee_id=EMP001
```

### Fetch by Status
```bash
GET /api/service_payroll/bonus-records/fetch-by-status/?status=APPROVED
```

---

## Workflow

### Standard Bonus Record Lifecycle:
1. **Create** → Status: PENDING
2. **Approve/Reject** → Status: APPROVED or REJECTED
3. **Mark as Paid** (if approved) → Status: PAID

### Restrictions by Status:
- **PENDING**: Can be updated, deleted, approved, or rejected
- **APPROVED**: Can only be marked as paid, cannot be updated or deleted
- **REJECTED**: Cannot be updated, deleted, or changed
- **PAID**: Cannot be updated, deleted, or changed

---

## Notes

- Bonus amounts can be auto-calculated based on bonus type configuration if not provided
- The `fetch_bonus_amount` endpoint helps preview calculated amounts before creating records
- User must have an employee profile to approve or reject bonus records
- All bulk-imported bonus records are automatically set to `APPROVED` status
- The bulk import supports both fixed amounts and auto-calculated bonuses
- Pay period is optional but must belong to the same company if provided
- Cross-company relationships are strictly validated to maintain data integrity
- The approval workflow tracks who approved/rejected and when