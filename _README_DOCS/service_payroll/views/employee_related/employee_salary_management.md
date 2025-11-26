# Employee Salary Management ViewSet Documentation

## Overview
ViewSet for managing employee salary operations including salary calculations, breakdowns, and bulk salary structure assignments.

## Endpoints

## Base URL: `api/service_payroll/employee-salary-management/`

### 1. GET /salary-breakdown/

**Purpose:** Get complete salary breakdown for a specific employee including base salary, allowances, deductions, and net salary calculations.

**Required Permissions:** 
- `employee-salary-management` (view)

**Query Parameters:**
- `employee_id`: Employee ID (required)
- `date`: Calculation date in YYYY-MM-DD format (optional, defaults to current date)

**Returns:**
```json
{
  "employee_id": "string",
  "calculation_date": "2024-01-15",
  "salary_structure": {
    "id": "integer",
    "name": "string",
    "effective_from": "2024-01-01",
    "effective_to": "2024-12-31 or null"
  },
  "base_salary": "float",
  "allowances": [
    {
      "id": "integer",
      "type": "string",
      "amount": "float"
    }
  ],
  "deductions": [
    {
      "id": "integer",
      "type": "string",
      "amount": "float"
    }
  ],
  "totals": {
    "total_allowances": "float",
    "total_deductions": "float",
    "gross_salary": "float",
    "net_salary": "float"
  }
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Missing employee_id parameter
- `404 NOT_FOUND`: No active salary structure found for employee
- `500 INTERNAL_SERVER_ERROR`: Server error

---

### 2. GET /employees-without-structure/

**Purpose:** Get list of active employees who don't have any active salary structure assignments.

**Required Permissions:**
- `employee-salary-management` (view)
- `employee-salary-structures` (view)

**Query Parameters:**
- `company_id`: Filter by company ID (optional)

**Returns:**
```json
{
  "employees": [
    {
      "employee_id": "string",
      "employee_name": "string",
      "employee_company_id": "integer",
      // ... other employee fields
    }
  ],
  "count": "integer"
}
```

**Error Responses:**
- `500 INTERNAL_SERVER_ERROR`: Server error

---

### 3. POST /bulk-assign-structure/

**Purpose:** Bulk assign a salary structure to multiple employees at once.

**Required Permissions:**
- `employee-salary-management` (create)
- `employee-salary-structures` (create)

**Body (application/json):**
```json
{
  "employee_ids": ["array of employee IDs"],
  "salary_structure_id": "integer",
  "effective_from": "YYYY-MM-DD",
  "custom_base_salary": "decimal (optional)"
}
```

**Returns:**
```json
{
  "message": "Successfully created X assignments",
  "assignments": [
    {
      "id": "integer",
      "employee_id": "string",
      "salary_structure_id": "integer",
      "effective_from": "YYYY-MM-DD"
    }
  ],
  "errors": [
    {
      "employee_id": "string",
      "error": "error message"
    }
  ]
}
```

**Validation:**
- Checks for overlapping salary structure assignments for each employee
- Validates employee existence
- Prevents duplicate active assignments for the same effective period

**Error Responses:**
- `400 BAD_REQUEST`: Missing required fields (employee_ids, salary_structure_id, effective_from)
- `400 BAD_REQUEST`: No assignments could be created (all employees had errors)
- `400 BAD_REQUEST`: General validation error

**Notes:**
- Transaction is atomic - partial success is allowed (some assignments created, some failed)
- If all assignments fail, transaction is rolled back
- Returns both successful assignments and errors in response