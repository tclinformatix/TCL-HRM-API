# Employee Salary Structure ViewSet Documentation

## Overview
ViewSet for managing employee salary structure assignments including creating, updating, deactivating assignments, and fetching assignment history.

## Endpoints

## Base URL: `api/service_payroll/employee-salary-structures/`

### 1. GET /fetch-all/

**Purpose:** Fetch all employee salary structure assignments with related employee and salary structure details.

**Required Permissions:** 
- `employee-salary-structures` (view)

**Query Parameters:** None

**Returns:**
```json
[
  {
    "id": "integer",
    "employee": "object",
    "salary_structure": "object",
    "effective_from": "YYYY-MM-DD",
    "effective_to": "YYYY-MM-DD or null",
    "custom_base_salary": "decimal or null",
    "is_active": "boolean"
  }
]
```

**Notes:**
- Results are filtered by user's accessible companies and locations
- Ordered by employee_id

---

### 2. GET /<int:pk>/fetch-assignment/

**Purpose:** Fetch a single employee salary structure assignment by ID.

**Required Permissions:** 
- `restricted` (view)

**URL Parameters:**
- `pk`: Assignment ID (integer)

**Returns:**
```json
{
  "id": "integer",
  "employee": "object",
  "salary_structure": "object",
  "effective_from": "YYYY-MM-DD",
  "effective_to": "YYYY-MM-DD or null",
  "custom_base_salary": "decimal or null",
  "is_active": "boolean"
}
```

**Error Responses:**
- `404 NOT_FOUND`: Assignment not found

---

### 3. GET /fetch-by-employee/

**Purpose:** Fetch all salary structure assignments for a specific employee.

**Required Permissions:** 
- `restricted` (view)

**Query Parameters:**
- `employee_id`: Employee ID (required)

**Returns:**
```json
[
  {
    "id": "integer",
    "employee": "object",
    "salary_structure": "object",
    "effective_from": "YYYY-MM-DD",
    "effective_to": "YYYY-MM-DD or null",
    "custom_base_salary": "decimal or null",
    "is_active": "boolean"
  }
]
```

**Error Responses:**
- `400 BAD_REQUEST`: Missing employee_id parameter
- `404 NOT_FOUND`: Error fetching assignments

---

### 4. GET /fetch-current-assignment/

**Purpose:** Fetch the current active salary structure assignment for an employee.

**Required Permissions:** 
- `employee-list` (view)
- `employee-salary-increment-request` (view)
- `salary-increment-approval` (view)

**Query Parameters:**
- `employee_id`: Employee ID (required)

**Returns:**
```json
{
  "id": "integer",
  "employee": "object",
  "salary_structure": "object",
  "effective_from": "YYYY-MM-DD",
  "effective_to": "YYYY-MM-DD or null",
  "custom_base_salary": "decimal or null",
  "is_active": "boolean"
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Missing employee_id parameter
- `404 NOT_FOUND`: No active salary structure assignment found

**Notes:**
- Returns assignment that is currently active based on today's date
- Checks effective_from <= today and (effective_to is null OR effective_to >= today)

---

### 5. POST /create/

**Purpose:** Create a new employee salary structure assignment.

**Required Permissions:** 
- `employee-list` (create, update)
- `add-employee` (create, update)
- `employee-salary-structures` (create, update)

**Body (application/json):**
```json
{
  "employee": "employee_id",
  "salary_structure": "integer",
  "effective_from": "YYYY-MM-DD",
  "effective_to": "YYYY-MM-DD (optional)",
  "custom_base_salary": "decimal (optional)",
  "is_active": "boolean"
}
```

**Returns:**
```json
{
  "id": "integer",
  "employee": "object",
  "salary_structure": "object",
  "effective_from": "YYYY-MM-DD",
  "effective_to": "YYYY-MM-DD or null",
  "custom_base_salary": "decimal or null",
  "is_active": "boolean"
}
```

**Validation:**
- Checks for overlapping salary structure assignments
- Prevents creating duplicate active assignments for the same period

**Error Responses:**
- `400 BAD_REQUEST`: Overlapping salary structure assignment exists
- `400 BAD_REQUEST`: Validation errors
- `201 CREATED`: Successfully created

---

### 6. PUT /<int:pk>/update/

**Purpose:** Update an existing employee salary structure assignment.

**Required Permissions:** 
- `employee-list` (update)
- `employee-salary-structures` (update)

**URL Parameters:**
- `pk`: Assignment ID (integer)

**Body (application/json):**
```json
{
  "employee": "employee_id",
  "salary_structure": "integer",
  "effective_from": "YYYY-MM-DD",
  "effective_to": "YYYY-MM-DD (optional)",
  "custom_base_salary": "decimal (optional)",
  "is_active": "boolean"
}
```

**Returns:**
```json
{
  "id": "integer",
  "employee": "object",
  "salary_structure": "object",
  "effective_from": "YYYY-MM-DD",
  "effective_to": "YYYY-MM-DD or null",
  "custom_base_salary": "decimal or null",
  "is_active": "boolean"
}
```

**Validation:**
- Checks for overlapping assignments (excluding the current one being updated)
- Tracks changes between old and new data

**Error Responses:**
- `400 BAD_REQUEST`: Overlapping salary structure assignment exists
- `400 BAD_REQUEST`: Validation errors
- `404 NOT_FOUND`: Assignment not found

---

### 7. DELETE /<int:pk>/delete/

**Purpose:** Delete an employee salary structure assignment.

**Required Permissions:** 
- `employee-list` (update, delete)
- `employee-salary-structures` (update, delete)

**URL Parameters:**
- `pk`: Assignment ID (integer)

**Returns:**
- `204 NO_CONTENT`: Successfully deleted

**Error Responses:**
- `404 NOT_FOUND`: Assignment not found

---

### 8. POST /<int:pk>/deactivate/

**Purpose:** Deactivate an employee salary structure assignment by setting an end date.

**Required Permissions:** 
- `employee-salary-structures` (update)

**URL Parameters:**
- `pk`: Assignment ID (integer)

**Body (application/json):**
```json
{
  "effective_to": "YYYY-MM-DD"
}
```

**Returns:**
```json
{
  "id": "integer",
  "employee": "object",
  "salary_structure": "object",
  "effective_from": "YYYY-MM-DD",
  "effective_to": "YYYY-MM-DD",
  "custom_base_salary": "decimal or null",
  "is_active": false
}
```

**Validation:**
- effective_to date is required
- effective_to cannot be before effective_from
- Date format must be YYYY-MM-DD

**Error Responses:**
- `400 BAD_REQUEST`: Missing effective_to date
- `400 BAD_REQUEST`: Invalid date format
- `400 BAD_REQUEST`: effective_to before effective_from
- `404 NOT_FOUND`: Assignment not found

**Notes:**
- Sets is_active to false
- Sets effective_to date to provided date

---

### 9. GET /assignment-history/

**Purpose:** Get complete salary structure assignment history for an employee.

**Required Permissions:** 
- `employee-list` (view)
- `employee-salary-structures` (view)

**Query Parameters:**
- `employee_id`: Employee ID (required)

**Returns:**
```json
{
  "employee_id": "string",
  "assignments": [
    {
      "id": "integer",
      "employee": "object",
      "salary_structure": "object",
      "effective_from": "YYYY-MM-DD",
      "effective_to": "YYYY-MM-DD or null",
      "custom_base_salary": "decimal or null",
      "is_active": "boolean"
    }
  ],
  "total_assignments": "integer"
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Missing employee_id parameter
- `500 INTERNAL_SERVER_ERROR`: Server error

**Notes:**
- Results ordered by effective_from in descending order (most recent first)

---

### 10. GET /related-data/

**Purpose:** Get related data (active employees and salary structures) for creating or editing salary structure assignments.

**Required Permissions:** 
- `employee-list` (view)
- `add-employee` (view)
- `employee-salary-structures` (view)
- `generate-documents` (view)

**Query Parameters:**
- `company_id`: Filter by company ID (optional)

**Returns:**
```json
{
  "employees": [
    {
      "employee_id": "string",
      "employee_name": "string",
      // ... other employee fields
    }
  ],
  "salary_structures": [
    {
      "id": "integer",
      "structure_name": "string",
      "company": "object",
      "salary_grade": "object",
      // ... other salary structure fields
    }
  ]
}
```

**Error Responses:**
- `500 INTERNAL_SERVER_ERROR`: Server error

**Notes:**
- Returns only active employees (employee_status='Active')
- Returns only active salary structures (is_active=True)
- Can be filtered by company_id for both employees and salary structures