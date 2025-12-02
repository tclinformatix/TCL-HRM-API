# Loan Calculator ViewSet Documentation

## Overview
ViewSet for loan calculations and utilities including installment calculations, amortization schedules, early settlement calculations, and eligibility checks.

## Endpoints

## Base URL: `api/service_payroll/calculator/`

### 1. POST /calculate-installment/

**Purpose:** Calculate loan installment amount based on loan parameters including interest and total installments.

**Required Permissions:** 
- `loan-calculator` (calculate)

**Body (application/json):**
```json
{
  "loan_amount": "decimal (required)",
  "interest_rate": "decimal (required)",
  "total_installments": "integer (required)",
  "calculation_method": "string (optional, default: 'simple')"
}
```

**Returns:**
```json
{
  "loan_amount": "decimal",
  "interest_rate": "decimal",
  "total_installments": "integer",
  "calculation_method": "string",
  "installment_amount": "decimal",
  "total_interest": "decimal",
  "total_payable": "decimal",
  "effective_rate": "decimal"
}
```

**Validation:**
- loan_amount must be greater than 0
- total_installments must be greater than 0

**Error Responses:**
- `400 BAD_REQUEST`: Invalid loan amount, installments, or input data
- `500 INTERNAL_SERVER_ERROR`: Server error

**Notes:**
- Uses LoanCalculator utility class for calculations
- total_interest = (installment_amount × total_installments) - loan_amount
- total_payable = loan_amount + total_interest
- effective_rate = (total_interest / loan_amount × 100)

---

### 2. POST /generate-schedule/

**Purpose:** Generate complete amortization schedule showing payment breakdown for each installment.

**Required Permissions:** 
- `loan-calculator` (calculate)

**Body (application/json):**
```json
{
  "loan_amount": "decimal (required)",
  "interest_rate": "decimal (required)",
  "total_installments": "integer (required)",
  "start_date": "YYYY-MM-DD (optional, default: today)",
  "calculation_method": "string (optional, default: 'simple')"
}
```

**Returns:**
```json
{
  "loan_details": {
    "loan_amount": "decimal",
    "interest_rate": "decimal",
    "total_installments": "integer",
    "start_date": "YYYY-MM-DD",
    "calculation_method": "string"
  },
  "summary": {
    "total_interest": "decimal",
    "total_payable": "decimal",
    "monthly_installment": "decimal"
  },
  "schedule": [
    {
      "installment_number": "integer",
      "payment_date": "YYYY-MM-DD",
      "installment_amount": "decimal",
      "principal_amount": "decimal",
      "interest_amount": "decimal",
      "remaining_balance": "decimal"
    }
  ]
}
```

**Validation:**
- loan_amount must be greater than 0
- total_installments must be greater than 0
- start_date must be valid ISO format date

**Error Responses:**
- `400 BAD_REQUEST`: Invalid loan amount, installments, or input data
- `500 INTERNAL_SERVER_ERROR`: Server error

**Notes:**
- Uses LoanCalculator utility class to generate schedule
- If start_date not provided, uses today's date
- Schedule shows detailed breakdown for each payment period
- Summary includes total interest and total payable amount

---

### 3. POST /<int:pk>/early-settlement/

**Purpose:** Calculate early settlement amount for an existing loan including penalties.

**Required Permissions:** 
- `loan-calculator` (calculate)

**URL Parameters:**
- `pk`: Loan ID (integer)

**Body (application/json):**
```json
{
  "settlement_date": "YYYY-MM-DD (optional, default: today)",
  "penalty_rate": "decimal (optional, default: 0)"
}
```

**Returns:**
```json
{
  "loan_id": "integer",
  "current_outstanding": "decimal",
  "settlement_date": "YYYY-MM-DD",
  "penalty_amount": "decimal",
  "total_settlement_amount": "decimal",
  "savings": "decimal",
  "remaining_installments": "integer"
}
```

**Error Responses:**
- `404 NOT_FOUND`: Loan not found
- `400 BAD_REQUEST`: Invalid input data
- `500 INTERNAL_SERVER_ERROR`: Server error

**Notes:**
- Uses LoanCalculator utility class for calculations
- penalty_rate is optional (default: 0)
- If settlement_date not provided, uses today's date
- Calculates potential savings from early settlement
- Shows remaining installments that would be waived

---

### 4. POST /check-eligibility/

**Purpose:** Check loan eligibility for an employee including maximum eligible amount and eligibility criteria.

**Required Permissions:** 
- `loan-calculator` (calculate)
- `employee-loans` (approve, reject)

**Body (application/json):**
```json
{
  "employee_id": "string (required)",
  "loan_type_id": "integer (required)",
  "requested_amount": "decimal (required)"
}
```

**Returns:**
```json
{
  "employee_id": "string",
  "employee_name": "string",
  "loan_type_id": "integer",
  "loan_type_name": "string",
  "requested_amount": "decimal",
  "is_eligible": "boolean",
  "max_eligible_amount": "decimal",
  "eligibility_checks": {
    "employment_duration_met": "boolean",
    "no_active_loans": "boolean",
    "amount_within_limit": "boolean",
    "other_criteria": "boolean"
  },
  "ineligibility_reasons": ["array of strings"],
  "recommendations": "string or null"
}
```

**Validation:**
- employee_id is required
- loan_type_id is required
- requested_amount must be greater than 0

**Error Responses:**
- `400 BAD_REQUEST`: Missing required fields or invalid input data
- `500 INTERNAL_SERVER_ERROR`: Server error

**Notes:**
- Uses LoanEligibilityChecker utility class
- Checks multiple eligibility criteria
- Returns specific reasons if ineligible
- Shows maximum eligible amount based on loan type rules
- Provides recommendations for eligible amount if requested amount exceeds limit