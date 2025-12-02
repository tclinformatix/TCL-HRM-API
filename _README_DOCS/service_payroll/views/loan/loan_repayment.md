# Loan Repayment ViewSet Documentation

## Overview
ViewSet for managing loan repayments including creating, updating, and deleting repayment records with automatic loan balance updates.

## Endpoints

## Base URL: `api/service_payroll/loan-repayments/`

### 1. GET /fetch-all/

**Purpose:** Fetch all loan repayments with related loan and employee information.

**Required Permissions:** 
- `loan-repayments` (view)

**Query Parameters:** None

**Returns:**
```json
[
  {
    "id": "integer",
    "loan": "object",
    "repayment_date": "YYYY-MM-DD",
    "amount_paid": "decimal",
    "payment_method": "string",
    "transaction_reference": "string or null",
    "remarks": "string or null",
    "created_at": "datetime"
  }
]
```

**Error Responses:**
- None specified (returns empty array if no repayments)

**Notes:**
- Results filtered by user's accessible companies and locations
- Includes related loan, employee, and loan type information

---

### 2. GET /<int:pk>/fetch-repayment/

**Purpose:** Fetch a single loan repayment by ID.

**Required Permissions:** 
- `restricted` (view)

**URL Parameters:**
- `pk`: Repayment ID (integer)

**Returns:**
```json
{
  "id": "integer",
  "loan": "object",
  "repayment_date": "YYYY-MM-DD",
  "amount_paid": "decimal",
  "payment_method": "string",
  "transaction_reference": "string or null",
  "remarks": "string or null",
  "created_at": "datetime"
}
```

**Error Responses:**
- `404 NOT_FOUND`: Repayment not found

---

### 3. GET /fetch-by-loan/

**Purpose:** Fetch all repayments for a specific loan.

**Required Permissions:** 
- `restricted` (view)

**Query Parameters:**
- `loan_id`: Loan ID (required)

**Returns:**
```json
[
  {
    "id": "integer",
    "loan": "object",
    "repayment_date": "YYYY-MM-DD",
    "amount_paid": "decimal",
    "payment_method": "string",
    "transaction_reference": "string or null",
    "remarks": "string or null",
    "created_at": "datetime"
  }
]
```

**Error Responses:**
- `400 BAD_REQUEST`: Missing loan_id parameter
- `404 NOT_FOUND`: Error fetching repayments

---

### 4. POST /create/

**Purpose:** Create a new loan repayment and automatically update loan balance.

**Required Permissions:** 
- `loan-repayments` (create)

**Body (application/json):**
```json
{
  "loan": "integer (loan ID, required)",
  "repayment_date": "YYYY-MM-DD (required)",
  "amount_paid": "decimal (required)",
  "payment_method": "string (required)",
  "transaction_reference": "string (optional)",
  "remarks": "string (optional)"
}
```

**Returns:**
```json
{
  "id": "integer",
  "loan": "object",
  "repayment_date": "YYYY-MM-DD",
  "amount_paid": "decimal",
  "payment_method": "string",
  "transaction_reference": "string or null",
  "remarks": "string or null",
  "created_at": "datetime"
}
```

**Automatic Updates:**
- Loan's `total_paid` is increased by `amount_paid`
- Loan's `remaining_balance` is recalculated as (loan_amount - total_paid)
- If `remaining_balance` <= 0, loan status is changed to 'COMPLETED' and balance set to 0

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors
- `201 CREATED`: Successfully created

**Notes:**
- Transaction is atomic - repayment and loan updates succeed or fail together
- Logs creation action with repayment details

---

### 5. PUT /<int:pk>/update/

**Purpose:** Update an existing loan repayment and recalculate loan balance.

**Required Permissions:** 
- `restricted` (view)

**URL Parameters:**
- `pk`: Repayment ID (integer)

**Body (application/json):**
```json
{
  "loan": "integer (loan ID, required)",
  "repayment_date": "YYYY-MM-DD (required)",
  "amount_paid": "decimal (required)",
  "payment_method": "string (required)",
  "transaction_reference": "string (optional)",
  "remarks": "string (optional)"
}
```

**Returns:**
```json
{
  "id": "integer",
  "loan": "object",
  "repayment_date": "YYYY-MM-DD",
  "amount_paid": "decimal",
  "payment_method": "string",
  "transaction_reference": "string or null",
  "remarks": "string or null",
  "created_at": "datetime"
}
```

**Automatic Updates:**
- Calculates difference between new and old amount_paid
- Loan's `total_paid` is adjusted by the difference
- Loan's `remaining_balance` is recalculated
- If `remaining_balance` <= 0, loan status changes to 'COMPLETED'
- If loan was 'COMPLETED' but now has `remaining_balance` > 0, status changes back to 'ACTIVE'

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors
- `404 NOT_FOUND`: Repayment not found

**Notes:**
- Transaction is atomic
- Tracks changes between old and new data
- Handles status transitions in both directions (ACTIVE ↔ COMPLETED)

---

### 6. DELETE /<int:pk>/delete/

**Purpose:** Delete a loan repayment and reverse its effect on loan balance.

**Required Permissions:** 
- `restricted` (view)

**URL Parameters:**
- `pk`: Repayment ID (integer)

**Returns:**
- `204 NO_CONTENT`: Successfully deleted

**Automatic Updates:**
- Loan's `total_paid` is decreased by the repayment's `amount_paid`
- Loan's `remaining_balance` is recalculated as (loan_amount - total_paid)
- If loan was 'COMPLETED' and now has `remaining_balance` > 0, status changes to 'ACTIVE'

**Error Responses:**
- `404 NOT_FOUND`: Repayment not found

**Notes:**
- Transaction is atomic - deletion and loan updates succeed or fail together
- Reverses the effect of the repayment on loan balance
- Can change loan status from 'COMPLETED' back to 'ACTIVE' if needed
- Logs deletion action with repayment data before deletion