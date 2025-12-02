# Payment Method ViewSet Documentation

## Overview
ViewSet for managing employee payment methods including bank account details, payment preferences, and primary payment method designation with full CRUD operations and audit logging.

## Endpoints

## Base URL: `api/service_payroll/payment-methods/`

### 1. GET /fetch-all/

**Purpose:** Fetch all payment methods with optional employee filtering.

**Required Permissions:** 
- `payment-method-management` (view)

**Query Parameters:**
- `employee_id`: Filter by employee ID (optional)

**Returns:**
```json
[
  {
    "id": "integer",
    "employee": "object",
    "payment_type": "string",
    "bank_name": "string or null",
    "account_number": "string or null",
    "account_holder_name": "string or null",
    "routing_number": "string or null",
    "is_primary": "boolean",
    "is_active": "boolean",
    "created_at": "datetime",
    "updated_at": "datetime"
  }
]
```

**Error Responses:**
- `500 INTERNAL_SERVER_ERROR`: Failed to fetch payment methods

**Notes:**
- Results filtered by user's accessible companies and locations
- Can be filtered by employee_id to get payment methods for specific employee

---

### 2. GET /<int:pk>/fetch-payment-method/

**Purpose:** Fetch a single payment method by ID.

**Required Permissions:** 
- `restricted` (view)

**URL Parameters:**
- `pk`: Payment Method ID (integer)

**Returns:**
```json
{
  "id": "integer",
  "employee": "object",
  "payment_type": "string",
  "bank_name": "string or null",
  "account_number": "string or null",
  "account_holder_name": "string or null",
  "routing_number": "string or null",
  "swift_code": "string or null",
  "branch_name": "string or null",
  "is_primary": "boolean",
  "is_active": "boolean",
  "created_at": "datetime",
  "updated_at": "datetime"
}
```

**Error Responses:**
- `404 NOT_FOUND`: Payment method not found

---

### 3. POST /create/

**Purpose:** Create a new payment method for an employee.

**Required Permissions:** 
- `payment-method-management` (create)

**Body (application/json):**
```json
{
  "employee": "employee_id (required)",
  "payment_type": "string (required)",
  "bank_name": "string (optional)",
  "account_number": "string (optional)",
  "account_holder_name": "string (optional)",
  "routing_number": "string (optional)",
  "swift_code": "string (optional)",
  "branch_name": "string (optional)",
  "is_primary": "boolean (optional, default: false)",
  "is_active": "boolean (optional, default: true)"
}
```

**Returns:**
```json
{
  "id": "integer",
  "employee": "object",
  "payment_type": "string",
  "bank_name": "string or null",
  "account_number": "string or null",
  "account_holder_name": "string or null",
  "routing_number": "string or null",
  "swift_code": "string or null",
  "branch_name": "string or null",
  "is_primary": "boolean",
  "is_active": "boolean",
  "created_at": "datetime"
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors
- `500 INTERNAL_SERVER_ERROR`: Failed to create payment method
- `201 CREATED`: Successfully created

**Notes:**
- Transaction is atomic
- payment_type typically includes options like 'BANK_TRANSFER', 'CASH', 'CHECK', etc.
- Bank details required for BANK_TRANSFER type

---

### 4. PUT /<int:pk>/update/

**Purpose:** Update an existing payment method.

**Required Permissions:** 
- `payment-method-management` (update)

**URL Parameters:**
- `pk`: Payment Method ID (integer)

**Body (application/json):**
```json
{
  "employee": "employee_id (required)",
  "payment_type": "string (required)",
  "bank_name": "string (optional)",
  "account_number": "string (optional)",
  "account_holder_name": "string (optional)",
  "routing_number": "string (optional)",
  "swift_code": "string (optional)",
  "branch_name": "string (optional)",
  "is_primary": "boolean (optional)",
  "is_active": "boolean (optional)"
}
```

**Returns:**
```json
{
  "id": "integer",
  "employee": "object",
  "payment_type": "string",
  "bank_name": "string or null",
  "account_number": "string or null",
  "account_holder_name": "string or null",
  "routing_number": "string or null",
  "is_primary": "boolean",
  "is_active": "boolean",
  "updated_at": "datetime"
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors
- `404 NOT_FOUND`: Payment method not found (implicit in get_object_or_404)
- `500 INTERNAL_SERVER_ERROR`: Failed to update payment method

**Notes:**
- Tracks changes between old and new data
- Transaction is atomic
- Use set_as_primary endpoint for setting primary payment method

---

### 5. DELETE /<int:pk>/delete/

**Purpose:** Delete a payment method.

**Required Permissions:** 
- `payment-method-management` (delete)

**URL Parameters:**
- `pk`: Payment Method ID (integer)

**Returns:**
- `204 NO_CONTENT`: Successfully deleted

**Error Responses:**
- `404 NOT_FOUND`: Payment method not found (implicit in get_object_or_404)
- `500 INTERNAL_SERVER_ERROR`: Failed to delete payment method

**Notes:**
- Transaction is atomic
- Logs deletion action with payment method data before deletion
- Consider checking if it's the only payment method before deletion

---

### 6. POST /<int:pk>/set-primary/

**Purpose:** Set a payment method as the primary payment method for an employee.

**Required Permissions:** 
- `payment-method-management` (assign)

**URL Parameters:**
- `pk`: Payment Method ID (integer)

**Body:** None required

**Returns:**
```json
{
  "message": "Payment method set as primary successfully",
  "id": "integer",
  "is_primary": true
}
```

**Error Responses:**
- `404 NOT_FOUND`: Payment method not found (implicit in get_object_or_404)
- `500 INTERNAL_SERVER_ERROR`: Failed to set payment method as primary

**Notes:**
- Automatically removes primary status from other payment methods for the same employee
- Only one payment method can be primary per employee
- Transaction is atomic
- Logs action as 'SET_AS_PRIMARY'
- Primary payment method is typically used for salary payments