# Pay Period ViewSet Documentation

## Overview
ViewSet for managing pay periods including creation, status updates, bulk generation, and period tracking for payroll processing.

## Endpoints

## Base URL: `api/service_payroll/pay-periods/`

### 1. GET /fetch-all/

**Purpose:** Fetch all pay periods accessible to the user.

**Required Permissions:** 
- `overtime-records` (view)
- `bonus-records` (view)
- `salary-advance-management` (view)
- `loan-repayments` (view)
- `pay-period` (view)
- `payroll-run-management` (view)

**Query Parameters:** None

**Returns:**
```json
[
  {
    "id": "integer",
    "company": "object",
    "period_name": "string",
    "start_date": "YYYY-MM-DD",
    "end_date": "YYYY-MM-DD",
    "payment_date": "YYYY-MM-DD",
    "status": "string",
    "created_at": "datetime"
  }
]
```

**Error Responses:**
- None specified (returns empty array if no pay periods)

**Notes:**
- Results filtered by user's accessible companies

---

### 2. GET /<int:pk>/fetch-pay-period/

**Purpose:** Fetch a single pay period by ID with complete details.

**Required Permissions:** 
- `pay-period` (view)

**URL Parameters:**
- `pk`: Pay Period ID (integer)

**Returns:**
```json
{
  "id": "integer",
  "company": "object",
  "period_name": "string",
  "start_date": "YYYY-MM-DD",
  "end_date": "YYYY-MM-DD",
  "payment_date": "YYYY-MM-DD",
  "status": "string",
  "created_at": "datetime",
  "updated_at": "datetime"
}
```

**Error Responses:**
- `404 NOT_FOUND`: Pay period not found

---

### 3. GET /fetch-by-company/

**Purpose:** Fetch all pay periods for a specific company.

**Required Permissions:** 
- `restricted` (view)

**Query Parameters:**
- `company_id`: Company ID (required)

**Returns:**
```json
[
  {
    "id": "integer",
    "company": "object",
    "period_name": "string",
    "start_date": "YYYY-MM-DD",
    "end_date": "YYYY-MM-DD",
    "payment_date": "YYYY-MM-DD",
    "status": "string"
  }
]
```

**Error Responses:**
- `400 BAD_REQUEST`: Missing company_id parameter
- `500 INTERNAL_SERVER_ERROR`: Failed to fetch pay periods

---

### 4. GET /fetch-by-status/

**Purpose:** Fetch pay periods filtered by status with optional company filter.

**Required Permissions:** 
- `restricted` (view)

**Query Parameters:**
- `status`: Pay period status (required)
- `company_id`: Company ID (optional)

**Returns:**
```json
[
  {
    "id": "integer",
    "company": "object",
    "period_name": "string",
    "start_date": "YYYY-MM-DD",
    "end_date": "YYYY-MM-DD",
    "payment_date": "YYYY-MM-DD",
    "status": "string"
  }
]
```

**Error Responses:**
- `400 BAD_REQUEST`: Missing status parameter
- `500 INTERNAL_SERVER_ERROR`: Failed to fetch pay periods

---

### 5. POST /create/

**Purpose:** Create a new pay period.

**Required Permissions:** 
- `pay-period` (create)

**Body (application/json):**
```json
{
  "company": "integer (company ID, required)",
  "period_name": "string (required)",
  "start_date": "YYYY-MM-DD (required)",
  "end_date": "YYYY-MM-DD (required)",
  "payment_date": "YYYY-MM-DD (required)",
  "status": "string (optional, default: 'OPEN')"
}
```

**Returns:**
```json
{
  "id": "integer",
  "company": "object",
  "period_name": "string",
  "start_date": "YYYY-MM-DD",
  "end_date": "YYYY-MM-DD",
  "payment_date": "YYYY-MM-DD",
  "status": "string",
  "created_at": "datetime"
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors
- `201 CREATED`: Successfully created

**Notes:**
- Transaction is atomic
- end_date should be after start_date
- payment_date typically after end_date

---

### 6. PUT /<int:pk>/update/

**Purpose:** Update an existing pay period (full update).

**Required Permissions:** 
- `pay-period` (update)

**URL Parameters:**
- `pk`: Pay Period ID (integer)

**Body (application/json):**
```json
{
  "company": "integer (company ID, required)",
  "period_name": "string (required)",
  "start_date": "YYYY-MM-DD (required)",
  "end_date": "YYYY-MM-DD (required)",
  "payment_date": "YYYY-MM-DD (required)",
  "status": "string (required)"
}
```

**Returns:**
```json
{
  "id": "integer",
  "company": "object",
  "period_name": "string",
  "start_date": "YYYY-MM-DD",
  "end_date": "YYYY-MM-DD",
  "payment_date": "YYYY-MM-DD",
  "status": "string",
  "updated_at": "datetime"
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors
- `404 NOT_FOUND`: Pay period not found

**Notes:**
- Tracks changes between old and new data
- Transaction is atomic

---

### 7. PATCH /<int:pk>/partial-update/

**Purpose:** Partially update a pay period (only specified fields).

**Required Permissions:** 
- `pay-period` (update)

**URL Parameters:**
- `pk`: Pay Period ID (integer)

**Body (application/json):**
```json
{
  "period_name": "string (optional)",
  "start_date": "YYYY-MM-DD (optional)",
  "end_date": "YYYY-MM-DD (optional)",
  "payment_date": "YYYY-MM-DD (optional)",
  "status": "string (optional)"
}
```

**Returns:**
```json
{
  "id": "integer",
  "company": "object",
  "period_name": "string",
  "start_date": "YYYY-MM-DD",
  "end_date": "YYYY-MM-DD",
  "payment_date": "YYYY-MM-DD",
  "status": "string",
  "updated_at": "datetime"
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors
- `404 NOT_FOUND`: Pay period not found

---

### 8. DELETE /<int:pk>/delete/

**Purpose:** Delete a pay period (cannot delete PROCESSING, CLOSED, or FINALIZED periods).

**Required Permissions:** 
- `pay-period` (delete)

**URL Parameters:**
- `pk`: Pay Period ID (integer)

**Returns:**
```json
{
  "message": "Pay period deleted successfully"
}
```

**Validation:**
- Cannot delete pay periods with status 'PROCESSING', 'CLOSED', or 'FINALIZED'
- Only OPEN or DRAFT periods can be deleted

**Error Responses:**
- `400 BAD_REQUEST`: Cannot delete pay period with status 'PROCESSING/CLOSED/FINALIZED'
- `404 NOT_FOUND`: Pay period not found
- `204 NO_CONTENT`: Successfully deleted

**Notes:**
- Protection against deleting periods in use
- Transaction is atomic

---

### 9. POST /<int:pk>/update-status/

**Purpose:** Update pay period status with validation (dedicated status update endpoint).

**Required Permissions:** 
- `pay-period` (update)

**URL Parameters:**
- `pk`: Pay Period ID (integer)

**Body (application/json):**
```json
{
  "status": "string (required)"
}
```

**Returns:**
```json
{
  "id": "integer",
  "company": "object",
  "period_name": "string",
  "start_date": "YYYY-MM-DD",
  "end_date": "YYYY-MM-DD",
  "payment_date": "YYYY-MM-DD",
  "status": "string",
  "updated_at": "datetime"
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors
- `404 NOT_FOUND`: Pay period not found

**Notes:**
- Uses PayPeriodStatusUpdateSerializer for validation
- Logs action as 'STATUS_UPDATE'
- Transaction is atomic

---

### 10. GET /status-choices/

**Purpose:** Get available status choices for pay periods.

**Required Permissions:** 
- `pay-period` (view)

**Query Parameters:** None

**Returns:**
```json
{
  "choices": [
    {
      "value": "string",
      "label": "string"
    }
  ]
}
```

**Notes:**
- Returns all available status choices from PayPeriod.STATUS_CHOICES
- Useful for populating dropdown menus

---

### 11. GET /active-periods/

**Purpose:** Get all active (OPEN) pay periods for accessible companies.

**Required Permissions:** 
- `pay-period` (view)

**Query Parameters:** None

**Returns:**
```json
[
  {
    "id": "integer",
    "company": "object",
    "period_name": "string",
    "start_date": "YYYY-MM-DD",
    "end_date": "YYYY-MM-DD",
    "payment_date": "YYYY-MM-DD",
    "status": "OPEN"
  }
]
```

**Notes:**
- Returns only periods with status 'OPEN'
- Filtered by user's accessible companies

---

### 12. GET /current-period/

**Purpose:** Get the current pay period for a company based on today's date.

**Required Permissions:** 
- `pay-period` (view)

**Query Parameters:**
- `company_id`: Company ID (required)

**Returns:**
```json
{
  "id": "integer",
  "company": "object",
  "period_name": "string",
  "start_date": "YYYY-MM-DD",
  "end_date": "YYYY-MM-DD",
  "payment_date": "YYYY-MM-DD",
  "status": "string"
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Missing company_id parameter
- `404 NOT_FOUND`: No current pay period found for this company
- `500 INTERNAL_SERVER_ERROR`: Failed to fetch current pay period

**Notes:**
- Finds pay period where current date falls between start_date and end_date
- Returns the first matching period if multiple exist

---

### 13. POST /generate-periods/

**Purpose:** Automatically generate multiple pay periods for a company based on payroll settings.

**Required Permissions:** 
- `pay-period` (create)

**Body (application/json):**
```json
{
  "company_id": "integer (required)",
  "start_date": "YYYY-MM-DD (required)",
  "periods_count": "integer (optional, default: 12)"
}
```

**Returns:**
```json
{
  "message": "Generated X pay periods",
  "periods": [
    {
      "id": "integer",
      "company": "object",
      "period_name": "string",
      "start_date": "YYYY-MM-DD",
      "end_date": "YYYY-MM-DD",
      "payment_date": "YYYY-MM-DD",
      "status": "OPEN"
    }
  ]
}
```

**Validation:**
- Company must have PayrollSettings configured
- start_date must be in YYYY-MM-DD format

**Error Responses:**
- `400 BAD_REQUEST`: Missing required fields, invalid date format, or company has no payroll settings
- `500 INTERNAL_SERVER_ERROR`: Generation failed
- `201 CREATED`: Successfully generated periods

**Notes:**
- Generates periods based on company's payroll_frequency (WEEKLY, BI_WEEKLY, MONTHLY, SEMI_MONTHLY)
- Skips periods that already exist (checks by period_name)
- Automatically calculates payment_date based on settings
- Period naming varies by frequency (e.g., "Week 1 - 2024", "January 2024")
- Transaction is atomic
- Continues generation even if individual periods fail

---

### 14. POST /bulk-status-update/

**Purpose:** Update status of multiple pay periods at once.

**Required Permissions:** 
- `pay-period` (update)

**Body (application/json):**
```json
{
  "period_ids": ["array of integers (required)"],
  "status": "string (required)"
}
```

**Returns:**
```json
{
  "message": "Updated X pay periods",
  "updated_periods": [
    {
      "id": "integer",
      "company": "object",
      "period_name": "string",
      "start_date": "YYYY-MM-DD",
      "end_date": "YYYY-MM-DD",
      "payment_date": "YYYY-MM-DD",
      "status": "string",
      "updated_at": "datetime"
    }
  ]
}
```

**Validation:**
- All period_ids must exist
- Status must be valid according to PayPeriodStatusUpdateSerializer
- If any validation fails, entire transaction is rolled back

**Error Responses:**
- `400 BAD_REQUEST`: Missing required fields, validation failed for a period, or empty period_ids
- `404 NOT_FOUND`: One or more pay periods not found
- `500 INTERNAL_SERVER_ERROR`: Update failed

**Notes:**
- Transaction is atomic - all updates succeed or all fail
- Each update is logged individually
- Tracks changes for each period
- Useful for closing multiple periods at once