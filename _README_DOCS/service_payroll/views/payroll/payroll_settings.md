# Payroll Settings ViewSet Documentation

## Overview
ViewSet for managing company-specific payroll configurations including payroll frequency, currency, pay periods, overtime settings, tax settings, and various calculation rules. Supports CRUD operations, cloning settings between companies, and retrieving reference data.

---

## Base URL: `api/service_payroll/payroll-settings/`

---

### 1. GET /fetch-all/

**Purpose:** Fetch all payroll settings for user's accessible companies.

**Required Permissions:** 
- `payroll-run-management` (view)
- `payroll-settings` (view)

**Returns:**
```json
[
  {
    "id": "integer",
    "company": {
      "id": "integer",
      "name": "string",
      "short_name": "string"
    },
    "payroll_frequency": "string",
    "currency": "string",
    "pay_period_start_day": "integer",
    "pay_period_end_day": "integer",
    "default_payment_date": "integer",
    "overtime_calculation_enabled": "boolean",
    "standard_working_hours_per_day": "decimal",
    "overtime_multiplier": "decimal",
    "tax_calculation_enabled": "boolean",
    "auto_calculate_statutory_deductions": "boolean",
    "allow_negative_pay": "boolean",
    "round_to_nearest_cent": "boolean",
    "fiscal_start": "date",
    "fiscal_end": "date",
    "created_at": "datetime",
    "updated_at": "datetime"
  }
]
```

**Error Responses:**
- `500 INTERNAL_SERVER_ERROR`: Failed to fetch settings

**Notes:**
- Filtered by user's accessible companies
- Includes related company information
- Returns empty array if no settings configured

---

### 2. GET /<int:pk>/fetch-payroll-settings/

**Purpose:** Fetch detailed payroll settings by ID.

**Required Permissions:** 
- `restricted` (view)

**URL Parameters:**
- `pk`: Payroll Settings ID (integer)

**Returns:**
```json
{
  "id": "integer",
  "company": {
    "id": "integer",
    "name": "string",
    "short_name": "string",
    "logo": "string (url)"
  },
  "payroll_frequency": "string",
  "currency": "string",
  "pay_period_start_day": "integer (1-31)",
  "pay_period_end_day": "integer (1-31)",
  "default_payment_date": "integer (1-31)",
  "overtime_calculation_enabled": "boolean",
  "standard_working_hours_per_day": "decimal",
  "overtime_multiplier": "decimal",
  "tax_calculation_enabled": "boolean",
  "auto_calculate_statutory_deductions": "boolean",
  "allow_negative_pay": "boolean",
  "round_to_nearest_cent": "boolean",
  "minimum_wage": "decimal",
  "fiscal_start": "date",
  "fiscal_end": "date",
  "working_days_per_week": "integer",
  "probation_period_days": "integer",
  "notice_period_days": "integer",
  "created_at": "datetime",
  "updated_at": "datetime"
}
```

**Error Responses:**
- `404 NOT_FOUND`: Payroll settings not found

**Notes:**
- Returns complete settings with all fields
- Includes company details

---

### 3. GET /fetch-by-company/

**Purpose:** Fetch payroll settings for a specific company.

**Required Permissions:** 
- `tax-management` (view)

**Query Parameters:**
- `company_id`: Company ID (required)

**Returns:**
Complete payroll settings object (same as fetch_payroll_settings)

**Error Responses:**
- `400 BAD_REQUEST`: company_id parameter required
- `404 NOT_FOUND`: Payroll settings not found for this company

**Notes:**
- Each company should have only one payroll settings record
- Useful for tax and payroll calculations

---

### 4. POST /create/

**Purpose:** Create new payroll settings for a company.

**Required Permissions:** 
- `payroll-settings` (create)

**Body (application/json):**
```json
{
  "company": "integer (required)",
  "payroll_frequency": "string (required: WEEKLY, BI_WEEKLY, MONTHLY, SEMI_MONTHLY)",
  "currency": "string (required: USD, EUR, GBP, BDT, etc.)",
  "pay_period_start_day": "integer (1-31, optional)",
  "pay_period_end_day": "integer (1-31, optional)",
  "default_payment_date": "integer (1-31, optional)",
  "overtime_calculation_enabled": "boolean (default: false)",
  "standard_working_hours_per_day": "decimal (default: 8.0)",
  "overtime_multiplier": "decimal (default: 1.5)",
  "tax_calculation_enabled": "boolean (default: false)",
  "auto_calculate_statutory_deductions": "boolean (default: false)",
  "allow_negative_pay": "boolean (default: false)",
  "round_to_nearest_cent": "boolean (default: true)",
  "minimum_wage": "decimal (optional)",
  "fiscal_start": "date (required, format: YYYY-MM-DD)",
  "fiscal_end": "date (required, format: YYYY-MM-DD)",
  "working_days_per_week": "integer (default: 5)",
  "probation_period_days": "integer (optional)",
  "notice_period_days": "integer (optional)"
}
```

**Returns:**
```json
{
  "id": "integer",
  "company": "object",
  "payroll_frequency": "string",
  "currency": "string",
  ...
  "created_at": "datetime"
}
```

**Validation:**
- Company must exist
- One payroll settings per company (enforced by database constraint)
- Fiscal year dates must be valid
- pay_period_start_day, pay_period_end_day, default_payment_date must be 1-31
- standard_working_hours_per_day must be positive
- overtime_multiplier must be >= 1.0

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors or company already has settings
- `500 INTERNAL_SERVER_ERROR`: Failed to create settings

**Notes:**
- Transaction is atomic
- Logs creation action for audit
- Automatically creates periodic tasks for fiscal year updates

---

### 5. PUT /<int:pk>/update/

**Purpose:** Update existing payroll settings.

**Required Permissions:** 
- `payroll-settings` (update)

**URL Parameters:**
- `pk`: Payroll Settings ID (integer)

**Body (application/json):**
Same fields as create endpoint (all optional for updates)

**Returns:**
Updated payroll settings object

**Validation:**
- Same validation rules as create
- Cannot change company (primary key constraint)

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors
- `404 NOT_FOUND`: Payroll settings not found
- `500 INTERNAL_SERVER_ERROR`: Update failed

**Notes:**
- Transaction is atomic
- Tracks changes for audit log
- May trigger updates to existing payroll runs if critical fields changed

---

### 6. DELETE /<int:pk>/delete/

**Purpose:** Delete payroll settings and associated periodic tasks.

**Required Permissions:** 
- `payroll-settings` (delete)

**URL Parameters:**
- `pk`: Payroll Settings ID (integer)

**Returns:**
```json
{
  "message": "Payroll settings deleted successfully"
}
```

**Error Responses:**
- `404 NOT_FOUND`: Payroll settings not found
- `500 INTERNAL_SERVER_ERROR`: Deletion failed

**Notes:**
- Transaction is atomic
- Deletes associated fiscal year periodic tasks
- Logs deletion action with settings data
- **Warning**: Deleting payroll settings may affect existing payroll runs

---

### 7. GET /frequency-choices/

**Purpose:** Get available payroll frequency options.

**Required Permissions:** 
- `payroll-settings` (view)

**Returns:**
```json
{
  "choices": [
    {
      "value": "WEEKLY",
      "label": "Weekly"
    },
    {
      "value": "BI_WEEKLY",
      "label": "Bi-Weekly"
    },
    {
      "value": "SEMI_MONTHLY",
      "label": "Semi-Monthly"
    },
    {
      "value": "MONTHLY",
      "label": "Monthly"
    }
  ]
}
```

**Notes:**
- Reference data for dropdown/select fields
- Static choices from model definition

---

### 8. GET /currency-choices/

**Purpose:** Get available currency options.

**Required Permissions:** 
- `payroll-settings` (view)

**Returns:**
```json
{
  "choices": [
    {
      "value": "USD",
      "label": "US Dollar"
    },
    {
      "value": "EUR",
      "label": "Euro"
    },
    {
      "value": "GBP",
      "label": "British Pound"
    },
    {
      "value": "BDT",
      "label": "Bangladeshi Taka"
    },
    {
      "value": "INR",
      "label": "Indian Rupee"
    }
    // ... more currencies
  ]
}
```

**Notes:**
- Reference data for dropdown/select fields
- Static choices from model definition
- May include additional currencies based on model configuration

---

### 9. GET /companies-without-settings/

**Purpose:** Get list of companies that don't have payroll settings configured yet.

**Required Permissions:** 
- `payroll-settings` (view)

**Returns:**
```json
[
  {
    "id": "integer",
    "name": "string",
    "short_name": "string"
  }
]
```

**Behavior:**
- **Superuser**: Returns all companies without payroll settings
- **Regular User**: Returns only user's accessible companies (regardless of settings status)

**Error Responses:**
- `500 INTERNAL_SERVER_ERROR`: Failed to fetch companies

**Notes:**
- Useful for setup wizards or onboarding flows
- Helps identify companies needing configuration
- Filters out companies that already have settings (superuser only)

---

### 10. POST /<int:pk>/clone/

**Purpose:** Clone payroll settings from one company to another.

**Required Permissions:** 
- `payroll-settings` (create)

**URL Parameters:**
- `pk`: Source Payroll Settings ID (integer)

**Body (application/json):**
```json
{
  "target_company_id": "integer (required)"
}
```

**Returns:**
```json
{
  "id": "integer",
  "company": {
    "id": "integer (target company)",
    "name": "string",
    "short_name": "string"
  },
  "payroll_frequency": "string (cloned)",
  "currency": "string (cloned)",
  "pay_period_start_day": "integer (cloned)",
  "pay_period_end_day": "integer (cloned)",
  "default_payment_date": "integer (cloned)",
  "overtime_calculation_enabled": "boolean (cloned)",
  "standard_working_hours_per_day": "decimal (cloned)",
  "overtime_multiplier": "decimal (cloned)",
  "tax_calculation_enabled": "boolean (cloned)",
  "auto_calculate_statutory_deductions": "boolean (cloned)",
  "allow_negative_pay": "boolean (cloned)",
  "round_to_nearest_cent": "boolean (cloned)",
  "created_at": "datetime"
}
```

**Cloned Fields:**
- payroll_frequency
- currency
- pay_period_start_day
- pay_period_end_day
- default_payment_date
- overtime_calculation_enabled
- standard_working_hours_per_day
- overtime_multiplier
- tax_calculation_enabled
- auto_calculate_statutory_deductions
- allow_negative_pay
- round_to_nearest_cent

**Validation:**
- Source payroll settings must exist
- Target company must exist
- Target company must NOT already have payroll settings
- target_company_id is required

**Error Responses:**
- `400 BAD_REQUEST`: target_company_id required, or target company already has settings
- `404 NOT_FOUND`: Source settings or target company not found
- `500 INTERNAL_SERVER_ERROR`: Clone operation failed

**Notes:**
- Transaction is atomic
- Creates new settings record for target company
- Does not clone fiscal year dates (must be set separately)
- Logs clone action with source and target company information
- Useful for multi-company setups with similar payroll rules

---

## Additional Notes

### Payroll Frequency Details:

**WEEKLY**
- Pay period: 7 days
- Typical schedule: Every week
- ~52 pay periods per year

**BI_WEEKLY**
- Pay period: 14 days
- Typical schedule: Every 2 weeks
- 26 pay periods per year

**SEMI_MONTHLY**
- Pay period: Twice per month
- Typical schedule: 1st-15th, 16th-end of month
- 24 pay periods per year

**MONTHLY**
- Pay period: Full calendar month
- Typical schedule: 1st to last day of month
- 12 pay periods per year

### Configuration Fields:

**Pay Period Configuration:**
- `pay_period_start_day`: Day of month when pay period starts (1-31)
- `pay_period_end_day`: Day of month when pay period ends (1-31)
- `default_payment_date`: Day of month when payment is typically made (1-31)

**Overtime Settings:**
- `overtime_calculation_enabled`: Whether to calculate overtime automatically
- `standard_working_hours_per_day`: Standard hours per day (e.g., 8.0)
- `overtime_multiplier`: Multiplier for overtime pay (e.g., 1.5 for time-and-a-half)

**Tax & Deductions:**
- `tax_calculation_enabled`: Whether to calculate income tax automatically
- `auto_calculate_statutory_deductions`: Auto-calculate statutory deductions (social security, etc.)

**Calculation Rules:**
- `allow_negative_pay`: Whether to allow negative net pay
- `round_to_nearest_cent`: Whether to round calculations to nearest cent/paisa
- `minimum_wage`: Minimum wage enforcement (optional)

**Fiscal Year:**
- `fiscal_start`: Start date of fiscal year (YYYY-MM-DD)
- `fiscal_end`: End date of fiscal year (YYYY-MM-DD)
- Used for tax calculations and annual reporting

**Work Policy:**
- `working_days_per_week`: Standard working days per week (e.g., 5 or 6)
- `probation_period_days`: Standard probation period in days
- `notice_period_days`: Standard notice period for resignation/termination

### Impact on Payroll Calculations:

**Critical Fields** (changes affect existing payrolls):
- payroll_frequency
- overtime_calculation_enabled
- tax_calculation_enabled
- fiscal_start / fiscal_end

**Non-Critical Fields** (only affect future payrolls):
- currency
- pay_period_start_day / end_day
- default_payment_date
- overtime_multiplier
- standard_working_hours_per_day

### Best Practices:

1. **Initial Setup**: Configure payroll settings before creating first payroll run
2. **Fiscal Year**: Set fiscal year dates according to local tax regulations
3. **Testing**: Test settings with a draft payroll run before going live
4. **Changes**: Be cautious when updating settings that affect existing payrolls
5. **Cloning**: Use clone feature for multi-company setups with similar rules
6. **Backup**: Document settings before making changes

### Periodic Tasks:

When payroll settings are created with fiscal year dates, the system automatically creates periodic tasks for:
- Fiscal year updates
- Tax slab updates
- Annual reporting triggers

These tasks are deleted when payroll settings are deleted.

### Audit Logging:

All operations logged with:
- User performing action
- Action type (CREATE, READ, UPDATE, DELETE, CLONE)
- Timestamp
- Changes made (before/after values for updates)
- Source and target companies (for clone operations)