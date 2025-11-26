# Loan Reporting ViewSet Documentation

## Overview
ViewSet for generating comprehensive loan reports including detailed loan reports with statistics and repayment schedule reports for active loans.

## Endpoints

## Base URL: `api/service_payroll/reports/`

### 1. GET /detailed-report/

**Purpose:** Generate detailed loan report with filtering options and summary statistics.

**Required Permissions:** 
- `loan-reports` (view)

**Query Parameters:**
- `company_id`: Filter by company ID (optional)
- `status`: Filter by loan status (optional)
- `loan_type_id`: Filter by loan type ID (optional)
- `date_from`: Filter loans from date (YYYY-MM-DD, optional)
- `date_to`: Filter loans to date (YYYY-MM-DD, optional)

**Returns:**
```json
{
  "filters_applied": {
    "company_id": "string or null",
    "status": "string or null",
    "loan_type_id": "string or null",
    "date_from": "YYYY-MM-DD or null",
    "date_to": "YYYY-MM-DD or null"
  },
  "summary": {
    "total_loans": "integer",
    "total_amount": "decimal",
    "total_outstanding": "decimal",
    "total_collected": "decimal",
    "collection_rate": "decimal"
  },
  "loans": [
    {
      "loan_id": "integer",
      "employee_id": "string",
      "employee_name": "string",
      "company": "string",
      "loan_type": "string",
      "loan_amount": "decimal",
      "interest_rate": "decimal",
      "loan_date": "YYYY-MM-DD",
      "repayment_start_date": "YYYY-MM-DD or null",
      "total_installments": "integer",
      "installment_amount": "decimal",
      "total_paid": "decimal",
      "remaining_balance": "decimal",
      "status": "string",
      "repayments_made": "integer",
      "last_payment_date": "YYYY-MM-DD or null",
      "progress_percentage": "decimal",
      "approved_by": "string or null",
      "approved_at": "datetime or null"
    }
  ]
}
```

**Error Responses:**
- `500 INTERNAL_SERVER_ERROR`: Server error

**Notes:**
- All filters are optional and can be combined
- Summary includes aggregated statistics for filtered loans
- collection_rate = (total_collected / total_amount × 100)
- progress_percentage = (total_paid / loan_amount × 100)
- Includes repayment tracking information (repayments_made, last_payment_date)
- Date filters apply to loan_date field

---

### 2. GET /schedule-report/

**Purpose:** Generate repayment schedule report for all active loans showing upcoming payment schedules.

**Required Permissions:** 
- `loan-reports` (view)

**Query Parameters:**
- `company_id`: Filter by company ID (optional)
- `months_ahead`: Number of months to project ahead (default: 6, optional)

**Returns:**
```json
{
  "months_ahead": "integer",
  "total_schedules": "integer",
  "monthly_summary": [
    {
      "month": "YYYY-MM",
      "total_collections": "decimal",
      "loan_count": "integer",
      "total_principal": "decimal",
      "total_interest": "decimal"
    }
  ],
  "schedule_details": [
    {
      "loan_id": "integer",
      "employee_id": "string",
      "employee_name": "string",
      "loan_type": "string",
      "due_date": "YYYY-MM-DD",
      "installment_number": "integer",
      "installment_amount": "decimal",
      "principal_amount": "decimal",
      "interest_amount": "decimal",
      "balance_before": "decimal",
      "balance_after": "decimal"
    }
  ]
}
```

**Error Responses:**
- `500 INTERNAL_SERVER_ERROR`: Server error

**Notes:**
- Only includes active loans with remaining_balance > 0
- Defaults to 6 months ahead if months_ahead not specified
- Schedule is calculated based on 30-day intervals
- Next due date calculated from last payment + 30 days, or from repayment_start_date if no payments made
- Monthly interest rate = (annual_interest_rate / 100 / 12)
- interest_amount = current_balance × monthly_interest_rate
- principal_amount = installment_amount - interest_amount
- Last installment adjusted to pay off remaining balance exactly
- schedule_details sorted by due_date chronologically
- monthly_summary aggregates collections, principal, and interest by month
- Useful for cash flow forecasting and collection planning

**Calculation Details:**
- **Monthly Installment**: remaining_balance / remaining_installments
- **Interest Component**: balance × (interest_rate / 100 / 12)
- **Principal Component**: installment_amount - interest_amount
- **Balance After**: balance_before - principal_amount