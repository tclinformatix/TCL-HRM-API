# Overtime Record ViewSet Documentation

## Overview
ViewSet for managing overtime records including creation, approval, rejection, and summary reporting with comprehensive filtering options.

## Endpoints

## Base URL: `api/service_payroll/overtime-records/`

### 1. GET /fetch-all/

**Purpose:** Fetch all overtime records with extensive filtering options.

**Required Permissions:** 
- `overtime-records` (view)

**Query Parameters:**
- `employee_id`: Filter by employee ID (optional)
- `company_id`: Filter by company ID (optional)
- `overtime_type_id`: Filter by overtime type ID (optional)
- `status`: Filter by status (PENDING/APPROVED/REJECTED/PAID, optional)
- `pay_period_id`: Filter by pay period ID (optional)
- `start_date`: Filter from date (YYYY-MM-DD, optional)
- `end_date`: Filter to date (YYYY-MM-DD, optional)
- `detailed`: Return detailed serialization (true/false, default: false, optional)

**Returns (when detailed=false):**
```json
[
  {
    "id": "integer",
    "employee": "object",
    "overtime_type": "object",
    "overtime_date": "YYYY-MM-DD",
    "hours_worked": "decimal",
    "total_amount": "decimal",
    "status": "string"
  }
]
```

**Returns (when detailed=true):**
```json
[
  {
    "id": "integer",
    "employee": "object",
    "overtime_type": "object",
    "pay_period": "object or null",
    "overtime_date": "YYYY-MM-DD",
    "start_time": "HH:MM:SS or null",
    "end_time": "HH:MM:SS or null",
    "hours_worked": "decimal",
    "hourly_rate": "decimal",
    "total_amount": "decimal",
    "status": "string",
    "approved_by": "object or null",
    "approved_at": "datetime or null",
    "remarks": "string or null",
    "created_at": "datetime"
  }
]
```

**Error Responses:**
- None specified (returns empty array if no records)

**Notes:**
- Results filtered by user's accessible companies and locations
- All filters are optional and can be combined
- Use detailed=true for complete information including approval details
- Date range filters apply to overtime_date field

---

### 2. GET /<int:pk>/fetch-overtime-record/

**Purpose:** Fetch a single overtime record by ID with complete details.

**Required Permissions:** 
- `overtime-records` (view)

**URL Parameters:**
- `pk`: Overtime Record ID (integer)

**Returns:**
```json
{
  "id": "integer",
  "employee": "object",
  "overtime_type": "object",
  "pay_period": "object or null",
  "overtime_date": "YYYY-MM-DD",
  "start_time": "HH:MM:SS or null",
  "end_time": "HH:MM:SS or null",
  "hours_worked": "decimal",
  "hourly_rate": "decimal",
  "total_amount": "decimal",
  "status": "string",
  "approved_by": "object or null",
  "approved_at": "datetime or null",
  "remarks": "string or null",
  "created_at": "datetime",
  "updated_at": "datetime"
}
```

**Error Responses:**
- `404 NOT_FOUND`: Overtime record not found

---

### 3. POST /create/

**Purpose:** Create a new overtime record.

**Required Permissions:** 
- `overtime-records` (create)

**Body (application/json):**
```json
{
  "employee": "employee_id (required)",
  "overtime_type": "integer (overtime type ID, required)",
  "pay_period": "integer (pay period ID, optional)",
  "overtime_date": "YYYY-MM-DD (required)",
  "start_time": "HH:MM:SS (optional)",
  "end_time": "HH:MM:SS (optional)",
  "hours_worked": "decimal (required)",
  "hourly_rate": "decimal (required)",
  "remarks": "string (optional)"
}
```

**Returns:**
```json
{
  "id": "integer",
  "employee": "object",
  "overtime_type": "object",
  "pay_period": "object or null",
  "overtime_date": "YYYY-MM-DD",
  "start_time": "HH:MM:SS or null",
  "end_time": "HH:MM:SS or null",
  "hours_worked": "decimal",
  "hourly_rate": "decimal",
  "total_amount": "decimal",
  "status": "PENDING",
  "created_at": "datetime"
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors
- `201 CREATED`: Successfully created

**Notes:**
- Status is automatically set to 'PENDING' on creation
- total_amount is calculated as (hours_worked × hourly_rate)
- Transaction is atomic

---

### 4. PUT /<int:pk>/update/

**Purpose:** Update an existing overtime record (cannot update paid records).

**Required Permissions:** 
- `overtime-records` (update)

**URL Parameters:**
- `pk`: Overtime Record ID (integer)

**Body (application/json):**
```json
{
  "employee": "employee_id (required)",
  "overtime_type": "integer (required)",
  "pay_period": "integer (optional)",
  "overtime_date": "YYYY-MM-DD (required)",
  "start_time": "HH:MM:SS (optional)",
  "end_time": "HH:MM:SS (optional)",
  "hours_worked": "decimal (required)",
  "hourly_rate": "decimal (required)",
  "status": "string (required)",
  "remarks": "string (optional)"
}
```

**Returns:**
```json
{
  "id": "integer",
  "employee": "object",
  "overtime_type": "object",
  "pay_period": "object or null",
  "overtime_date": "YYYY-MM-DD",
  "hours_worked": "decimal",
  "hourly_rate": "decimal",
  "total_amount": "decimal",
  "status": "string",
  "updated_at": "datetime"
}
```

**Validation:**
- Cannot update records with status 'PAID'

**Error Responses:**
- `400 BAD_REQUEST`: Cannot update paid overtime records or validation errors
- `404 NOT_FOUND`: Overtime record not found

**Notes:**
- Tracks changes between old and new data
- Transaction is atomic

---

### 5. DELETE /<int:pk>/delete/

**Purpose:** Delete an overtime record (cannot delete approved or paid records).

**Required Permissions:** 
- `overtime-records` (delete)

**URL Parameters:**
- `pk`: Overtime Record ID (integer)

**Returns:**
- `204 NO_CONTENT`: Successfully deleted

**Validation:**
- Cannot delete records with status 'APPROVED' or 'PAID'
- Only PENDING or REJECTED records can be deleted

**Error Responses:**
- `400 BAD_REQUEST`: Cannot delete approved or paid overtime records
- `404 NOT_FOUND`: Overtime record not found

**Notes:**
- Protection against deleting approved/paid records
- Transaction is atomic
- Logs deletion action with record data before deletion

---

### 6. PATCH /<int:pk>/approve/

**Purpose:** Approve or reject a pending overtime record.

**Required Permissions:** 
- `overtime-records` (approve)

**URL Parameters:**
- `pk`: Overtime Record ID (integer)

**Body (application/json):**
```json
{
  "status": "APPROVED or REJECTED (required)",
  "remarks": "string (optional)"
}
```

**Returns:**
```json
{
  "id": "integer",
  "employee": "object",
  "overtime_type": "object",
  "overtime_date": "YYYY-MM-DD",
  "hours_worked": "decimal",
  "total_amount": "decimal",
  "status": "APPROVED or REJECTED",
  "approved_by": "object",
  "approved_at": "datetime",
  "remarks": "string or null"
}
```

**Validation:**
- Only records with status 'PENDING' can be approved/rejected

**Error Responses:**
- `400 BAD_REQUEST`: Only pending overtime records can be approved/rejected or validation errors
- `404 NOT_FOUND`: Overtime record not found

**Notes:**
- approved_by is automatically set from logged-in user's employee profile
- approved_at timestamp is automatically set
- Tracks changes between old and new data
- Transaction is atomic

---

### 7. GET /pending-approvals/

**Purpose:** Get all overtime records pending approval.

**Required Permissions:** 
- `restricted` (view)

**Query Parameters:**
- `company_id`: Filter by company ID (optional)

**Returns:**
```json
[
  {
    "id": "integer",
    "employee": "object",
    "overtime_type": "object",
    "overtime_date": "YYYY-MM-DD",
    "hours_worked": "decimal",
    "total_amount": "decimal",
    "status": "PENDING",
    "created_at": "datetime"
  }
]
```

**Error Responses:**
- None specified (returns empty array if no pending records)

**Notes:**
- Returns only records with status 'PENDING'
- Results filtered by user's accessible companies and locations
- Can be further filtered by company_id

---

### 8. GET /employee-summary/

**Purpose:** Get overtime summary statistics for a specific employee.

**Required Permissions:** 
- `restricted` (view)

**Query Parameters:**
- `employee_id`: Employee ID (required)
- `start_date`: Filter from date (YYYY-MM-DD, optional)
- `end_date`: Filter to date (YYYY-MM-DD, optional)

**Returns:**
```json
{
  "employee_id": "string",
  "total_records": "integer",
  "total_hours": "decimal",
  "total_amount": "decimal",
  "status_breakdown": {
    "pending": "integer",
    "approved": "integer",
    "rejected": "integer",
    "paid": "integer"
  }
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Missing employee_id parameter

**Notes:**
- Aggregates all overtime records for the employee
- Can be filtered by date range using start_date and end_date
- Provides breakdown by status (pending, approved, rejected, paid)
- total_hours is sum of all hours_worked
- total_amount is sum of all total_amount values