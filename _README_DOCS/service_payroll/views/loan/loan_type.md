# Loan Type ViewSet Documentation

## Overview
ViewSet for managing loan types including creating, updating, deleting, and retrieving loan type configurations.

## Endpoints

## Base URL: `api/service_payroll/loan-types/`

### 1. GET /fetch-all/

**Purpose:** Fetch all loan types accessible to the user.

**Required Permissions:** 
- `loan-calculator` (view)
- `loan-reports` (view)
- `loan-types` (view)
- `employee-loans` (view)

**Query Parameters:** None

**Returns:**
```json
[
  {
    "id": "integer",
    "loan_name": "string",
    "loan_code": "string",
    "company": "object",
    "description": "string or null",
    "max_loan_calculation_type": "string",
    "max_loan_amount": "decimal or null",
    "max_loan_percentage": "decimal or null",
    "interest_rate": "decimal",
    "max_repayment_period_months": "integer",
    "min_employment_months": "integer or null",
    "is_active": "boolean",
    "created_at": "datetime",
    "updated_at": "datetime"
  }
]
```

**Error Responses:**
- None specified (returns empty array if no loan types)

**Notes:**
- Results filtered by user's accessible companies

---

### 2. GET /<int:pk>/fetch-loan-type/

**Purpose:** Fetch a single loan type by ID.

**Required Permissions:** 
- `restricted` (view)

**URL Parameters:**
- `pk`: Loan Type ID (integer)

**Returns:**
```json
{
  "id": "integer",
  "loan_name": "string",
  "loan_code": "string",
  "company": "object",
  "description": "string or null",
  "max_loan_calculation_type": "string",
  "max_loan_amount": "decimal or null",
  "max_loan_percentage": "decimal or null",
  "interest_rate": "decimal",
  "max_repayment_period_months": "integer",
  "min_employment_months": "integer or null",
  "is_active": "boolean",
  "created_at": "datetime",
  "updated_at": "datetime"
}
```

**Error Responses:**
- `404 NOT_FOUND`: Loan type not found

---

### 3. GET /fetch-by-company/

**Purpose:** Fetch all active loan types for a specific company.

**Required Permissions:** 
- `restricted` (view)

**Query Parameters:**
- `company_id`: Company ID (required)

**Returns:**
```json
[
  {
    "id": "integer",
    "loan_name": "string",
    "loan_code": "string",
    "company": "object",
    "description": "string or null",
    "max_loan_calculation_type": "string",
    "max_loan_amount": "decimal or null",
    "max_loan_percentage": "decimal or null",
    "interest_rate": "decimal",
    "max_repayment_period_months": "integer",
    "min_employment_months": "integer or null",
    "is_active": "boolean"
  }
]
```

**Error Responses:**
- `400 BAD_REQUEST`: Missing company_id parameter
- `404 NOT_FOUND`: Error fetching loan types

**Notes:**
- Returns only active loan types (is_active=True)
- Filtered by company_id

---

### 4. POST /create/

**Purpose:** Create a new loan type.

**Required Permissions:** 
- `loan-types` (create)

**Body (application/json):**
```json
{
  "loan_name": "string (required)",
  "loan_code": "string (required)",
  "company": "integer (company ID, required)",
  "description": "string (optional)",
  "max_loan_calculation_type": "string (required)",
  "max_loan_amount": "decimal (optional)",
  "max_loan_percentage": "decimal (optional)",
  "interest_rate": "decimal (required)",
  "max_repayment_period_months": "integer (required)",
  "min_employment_months": "integer (optional)",
  "is_active": "boolean (optional, default: true)"
}
```

**Returns:**
```json
{
  "id": "integer",
  "loan_name": "string",
  "loan_code": "string",
  "company": "object",
  "description": "string or null",
  "max_loan_calculation_type": "string",
  "max_loan_amount": "decimal or null",
  "max_loan_percentage": "decimal or null",
  "interest_rate": "decimal",
  "max_repayment_period_months": "integer",
  "min_employment_months": "integer or null",
  "is_active": "boolean",
  "created_at": "datetime"
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors
- `201 CREATED`: Successfully created

**Notes:**
- loan_code should be unique within the company
- max_loan_calculation_type determines how maximum loan amount is calculated
- Either max_loan_amount or max_loan_percentage should be set based on calculation_type

---

### 5. PUT /<int:pk>/update/

**Purpose:** Update an existing loan type.

**Required Permissions:** 
- `loan-types` (update)

**URL Parameters:**
- `pk`: Loan Type ID (integer)

**Body (application/json):**
```json
{
  "loan_name": "string (required)",
  "loan_code": "string (required)",
  "company": "integer (company ID, required)",
  "description": "string (optional)",
  "max_loan_calculation_type": "string (required)",
  "max_loan_amount": "decimal (optional)",
  "max_loan_percentage": "decimal (optional)",
  "interest_rate": "decimal (required)",
  "max_repayment_period_months": "integer (required)",
  "min_employment_months": "integer (optional)",
  "is_active": "boolean (optional)"
}
```

**Returns:**
```json
{
  "id": "integer",
  "loan_name": "string",
  "loan_code": "string",
  "company": "object",
  "description": "string or null",
  "max_loan_calculation_type": "string",
  "max_loan_amount": "decimal or null",
  "max_loan_percentage": "decimal or null",
  "interest_rate": "decimal",
  "max_repayment_period_months": "integer",
  "min_employment_months": "integer or null",
  "is_active": "boolean",
  "updated_at": "datetime"
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors
- `404 NOT_FOUND`: Loan type not found

**Notes:**
- Tracks changes between old and new data
- Updates to loan type do not affect existing loans

---

### 6. DELETE /<int:pk>/delete/

**Purpose:** Delete a loan type (only if not used in active loans).

**Required Permissions:** 
- `loan-types` (delete)

**URL Parameters:**
- `pk`: Loan Type ID (integer)

**Returns:**
- `204 NO_CONTENT`: Successfully deleted

**Validation:**
- Cannot delete loan type if it has active loans (status: PENDING, APPROVED, or ACTIVE)
- Checks for loan usage before deletion

**Error Responses:**
- `400 BAD_REQUEST`: Cannot delete loan type that has active loans
- `404 NOT_FOUND`: Loan type not found

**Notes:**
- Protection against deleting loan types in use
- Completed or rejected loans do not prevent deletion
- Logs deletion action with loan type data before deletion