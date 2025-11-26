# Loan Analytics ViewSet Documentation

## Overview
ViewSet for comprehensive loan analytics and reporting including portfolio summaries, disbursement trends, repayment performance, and employee-specific loan analytics.

## Endpoints

## Base URL: `api/service_payroll/analytics/`

### 1. GET /portfolio-summary/

**Purpose:** Get comprehensive loan portfolio summary including total loans, disbursements, outstanding amounts, and status breakdowns.

**Required Permissions:** 
- `loan-analytics` (view)

**Query Parameters:**
- `company_id`: Filter by company ID (optional)

**Returns:**
```json
{
  "total_loans": "integer",
  "total_disbursed": "decimal",
  "total_outstanding": "decimal",
  "total_collected": "decimal",
  "active_loans": "integer",
  "completed_loans": "integer",
  "pending_loans": "integer",
  "rejected_loans": "integer",
  "average_loan_amount": "decimal",
  "average_interest_rate": "decimal"
}
```

**Error Responses:**
- `500 INTERNAL_SERVER_ERROR`: Server error

**Notes:**
- Uses LoanAnalytics utility class for calculations
- Can be filtered by company_id for company-specific data

---

### 2. GET /disbursement-trend/

**Purpose:** Get monthly loan disbursement trend data for the specified number of months.

**Required Permissions:** 
- `loan-analytics` (view)

**Query Parameters:**
- `months`: Number of months to include (default: 12, optional)
- `company_id`: Filter by company ID (optional)

**Returns:**
```json
{
  "period_months": "integer",
  "trend_data": [
    {
      "month": "YYYY-MM",
      "total_disbursed": "decimal",
      "loan_count": "integer",
      "average_loan_amount": "decimal"
    }
  ]
}
```

**Error Responses:**
- `500 INTERNAL_SERVER_ERROR`: Server error

**Notes:**
- Defaults to 12 months if months parameter not provided
- Trend data ordered chronologically

---

### 3. GET /repayment-performance/

**Purpose:** Get repayment performance analytics including on-time payments, late payments, and overall collection rates.

**Required Permissions:** 
- `loan-analytics` (view)

**Query Parameters:**
- `company_id`: Filter by company ID (optional)

**Returns:**
```json
{
  "total_repayments": "integer",
  "total_collected": "decimal",
  "on_time_payments": "integer",
  "late_payments": "integer",
  "missed_payments": "integer",
  "average_repayment_amount": "decimal",
  "collection_rate": "decimal",
  "on_time_percentage": "decimal"
}
```

**Error Responses:**
- `500 INTERNAL_SERVER_ERROR`: Server error

**Notes:**
- Collection rate calculated as (total_collected / total_disbursed)
- Uses LoanAnalytics utility class for calculations

---

### 4. GET /loan-type-analysis/

**Purpose:** Get performance analysis grouped by loan type including disbursement amounts, repayment rates, and status distribution.

**Required Permissions:** 
- `loan-analytics` (view)

**Query Parameters:**
- `company_id`: Filter by company ID (optional)

**Returns:**
```json
[
  {
    "loan_type_id": "integer",
    "loan_type_name": "string",
    "loan_type_code": "string",
    "total_loans": "integer",
    "total_disbursed": "decimal",
    "total_outstanding": "decimal",
    "total_collected": "decimal",
    "active_loans": "integer",
    "completed_loans": "integer",
    "average_loan_amount": "decimal",
    "average_interest_rate": "decimal",
    "collection_rate": "decimal"
  }
]
```

**Error Responses:**
- `500 INTERNAL_SERVER_ERROR`: Server error

**Notes:**
- Analyzes performance metrics for each loan type
- Useful for identifying which loan types perform best

---

### 5. GET /overdue-payments/

**Purpose:** Identify loans with overdue payments based on specified days threshold.

**Required Permissions:** 
- `loan-analytics` (view)

**Query Parameters:**
- `days_overdue`: Number of days to consider as overdue threshold (default: 30, optional)

**Returns:**
```json
{
  "days_overdue_threshold": "integer",
  "overdue_count": "integer",
  "overdue_loans": [
    {
      "loan_id": "integer",
      "employee_id": "string",
      "employee_name": "string",
      "loan_type": "string",
      "loan_amount": "decimal",
      "remaining_balance": "decimal",
      "last_payment_date": "YYYY-MM-DD or null",
      "days_overdue": "integer",
      "expected_payment_date": "YYYY-MM-DD",
      "status": "string"
    }
  ]
}
```

**Error Responses:**
- `500 INTERNAL_SERVER_ERROR`: Server error

**Notes:**
- Defaults to 30 days overdue threshold
- Identifies loans requiring follow-up action
- Uses LoanAnalytics utility class

---

### 6. GET /monthly-collections/

**Purpose:** Get monthly collection summary showing total collections, repayment counts, and averages for specified period.

**Required Permissions:** 
- `loan-analytics` (view)

**Query Parameters:**
- `months`: Number of months to include (default: 12, optional)
- `company_id`: Filter by company ID (optional)

**Returns:**
```json
{
  "period_months": "integer",
  "collections_data": [
    {
      "month": "YYYY-MM",
      "total_collections": "decimal",
      "repayment_count": "integer",
      "avg_repayment": "decimal"
    }
  ]
}
```

**Error Responses:**
- `500 INTERNAL_SERVER_ERROR`: Server error

**Notes:**
- Database-agnostic implementation using Django's TruncMonth
- Defaults to 12 months if not specified
- Data ordered chronologically by month

---

### 7. GET /employee-summary/

**Purpose:** Get comprehensive loan summary for employees with optional filtering by specific employee or company.

**Required Permissions:** 
- `loan-analytics` (view)

**Query Parameters:**
- `company_id`: Company ID (required)
- `employee_id`: Filter by specific employee ID (optional)

**Returns (when employee_id provided):**
```json
{
  "employee_id": "string",
  "employee_name": "string",
  "department": "string or null",
  "location": "string or null",
  "total_loans": "integer",
  "total_borrowed": "decimal",
  "total_outstanding": "decimal",
  "total_paid": "decimal",
  "active_loans": "integer",
  "completed_loans": "integer",
  "loans": [
    {
      "id": "integer",
      "loan_type": "string",
      "loan_amount": "decimal",
      "remaining_balance": "decimal",
      "total_paid": "decimal",
      "status": "string",
      "loan_date": "YYYY-MM-DD",
      "installment_amount": "decimal",
      "repayments_made": "integer",
      "total_installments": "integer"
    }
  ]
}
```

**Returns (when employee_id NOT provided - all employees):**
```json
{
  "summary": {
    "total_employees_in_scope": "integer",
    "employees_with_loans": "integer",
    "total_loans": "integer",
    "total_borrowed": "decimal",
    "total_outstanding": "decimal",
    "total_paid": "decimal",
    "total_active_loans": "integer",
    "total_completed_loans": "integer",
    "total_pending_loans": "integer"
  },
  "employee_details": [
    {
      "employee_id": "string",
      "employee_name": "string",
      "department": "string or null",
      "location": "string or null",
      "total_loans": "integer",
      "total_borrowed": "decimal",
      "total_outstanding": "decimal",
      "total_paid": "decimal",
      "active_loans": "integer",
      "completed_loans": "integer",
      "pending_loans": "integer"
    }
  ],
  "filters_applied": {
    "employee_id": "string or null",
    "company_id": "string"
  }
}
```

**Error Responses:**
- `404 NOT_FOUND`: Company not found or employee not found in scope
- `500 INTERNAL_SERVER_ERROR`: Server error

**Notes:**
- company_id is required
- If employee_id provided, returns detailed individual summary with loan list
- If employee_id not provided, returns aggregated summary for all employees
- Employee details sorted by total_borrowed in descending order (when showing all employees)
- Includes department and location information for each employee
- Shows repayment progress for individual loans