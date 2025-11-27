# Tax Management ViewSet Documentation

## Overview
ViewSet for comprehensive tax management including fiscal year summaries, payroll run tax analysis, employee tax details, and export capabilities. Provides tax reporting, analysis, and compliance documentation with Excel and PDF export options. Handles tax deduction tracking across fiscal years, payroll runs, and individual employees.

---

## Base URL: `api/service_payroll/tax/`

---

### 1. GET /fetch-all/

**Purpose:** Fetch all payroll runs with optional fiscal year filtering for tax reporting purposes.

**Required Permissions:** 
- `tax-management` (view)

**Query Parameters:**
- `company_id`: Company ID (optional)
- `fiscal_start_year`: Fiscal year start date (optional, YYYY-MM-DD format)
- `fiscal_end_year`: Fiscal year end date (optional, YYYY-MM-DD format)

**Returns:**
```json
[
  {
    "id": "integer",
    "company": {
      "id": "integer",
      "name": "string"
    },
    "run_name": "string",
    "pay_period": {
      "id": "integer",
      "period_name": "string",
      "start_date": "date",
      "end_date": "date"
    },
    "fiscal_start_year": "date",
    "fiscal_end_year": "date",
    "status": "string",
    "created_at": "datetime",
    "updated_at": "datetime"
  }
]
```

**Filtering Logic:**

**By Company:**
```
If company_id provided: Filter by company
```

**By Fiscal Year:**
```sql
-- Returns payroll runs that overlap the fiscal year range
WHERE fiscal_start_year <= end_date 
  AND fiscal_end_year >= start_date
```

**Validation:**
- If fiscal_end_year provided, fiscal_start_year is mandatory
- Date format must be YYYY-MM-DD
- Dates validated using regex: `^\d{4}-\d{2}-\d{2}$`

**Error Responses:**
- `400 BAD_REQUEST`: 
  - fiscal_start_year required when fiscal_end_year provided
  - Invalid date format
- `500 INTERNAL_SERVER_ERROR`: Failed to fetch payroll runs

**Example Usage:**
```
GET /fetch-all/?company_id=5&fiscal_start_year=2024-07-01&fiscal_end_year=2025-06-30
```

**Notes:**
- Results filtered by user's accessible companies and locations
- Uses distinct() to avoid duplicates from overlapping ranges
- Useful for identifying payroll runs within fiscal reporting period

---

### 2. GET /fiscal-year-summary/

**Purpose:** Get comprehensive tax summary for a fiscal year including total net salary, total tax deducted, and breakdown by payroll run.

**Required Permissions:** 
- `tax-management` (view)

**Query Parameters:**
- `fiscal_start_year`: Fiscal year start date (required, YYYY-MM-DD)
- `fiscal_end_year`: Fiscal year end date (required, YYYY-MM-DD)

**Returns:**
```json
{
  "fiscal_year": {
    "start_date": "date (YYYY-MM-DD)",
    "end_date": "date (YYYY-MM-DD)"
  },
  "total_net_salary": "decimal",
  "total_tax_deducted": "decimal",
  "payroll_runs_count": "integer",
  "payroll_runs": [
    {
      "id": "integer",
      "run_name": "string",
      "pay_period": "string or null",
      "total_net_salary": "decimal",
      "total_tax_deducted": "decimal",
      "employees_count": "integer"
    }
  ]
}
```

**Calculation Logic:**

**For Each Payroll Run:**
1. Get all PayrollRecord entries for the run
2. Sum net_salary from all records
3. Extract tax_deductions JSON field from each record
4. Sum all tax amounts from tax_deductions dictionary

**Tax Deductions Extraction:**
```python
if record.tax_deductions:  # JSON field
    for key, value in record.tax_deductions.items():
        total_tax += Decimal(str(value))
```

**Aggregation:**
- total_net_salary: Sum of all employee net salaries across all runs
- total_tax_deducted: Sum of all tax deductions across all runs
- payroll_runs_count: Number of payroll runs in fiscal year
- Per-run summaries included in payroll_runs array

**Validation:**
- Both fiscal_start_year and fiscal_end_year required
- Date format must be YYYY-MM-DD

**Error Responses:**
- `400 BAD_REQUEST`: Missing parameters or invalid date format
- `500 INTERNAL_SERVER_ERROR`: Failed to fetch summary

**Example Response:**
```json
{
  "fiscal_year": {
    "start_date": "2024-07-01",
    "end_date": "2025-06-30"
  },
  "total_net_salary": "2450000.00",
  "total_tax_deducted": "350000.00",
  "payroll_runs_count": 12,
  "payroll_runs": [
    {
      "id": 101,
      "run_name": "July 2024 Payroll",
      "pay_period": "July 2024",
      "total_net_salary": "204166.67",
      "total_tax_deducted": "29166.67",
      "employees_count": 25
    }
  ]
}
```

**Use Cases:**
1. **Annual Tax Reporting:** Fiscal year tax compliance
2. **Budget Planning:** Year-over-year comparisons
3. **Tax Authority Submissions:** Official reporting
4. **Financial Analysis:** Tax burden assessment

**Notes:**
- Handles overlapping fiscal years correctly
- Filters by user's accessible companies/locations
- Returns decimal values for precision
- Includes both aggregate and per-run breakdowns

---

### 3. GET /<int:pk>/payroll-run-summary/

**Purpose:** Get tax and net salary summary for a specific payroll run.

**Required Permissions:** 
- `tax-management` (view)

**URL Parameters:**
- `pk`: Payroll Run ID (integer)

**Returns:**
```json
{
  "payroll_run": {
    "id": "integer",
    "run_name": "string",
    "company": "string (company name)",
    "pay_period": "string or null",
    "fiscal_start_year": "date",
    "fiscal_end_year": "date"
  },
  "total_net_salary": "decimal",
  "total_tax_deducted": "decimal",
  "employees_count": "integer"
}
```

**Calculation:**
- Iterates through all PayrollRecord entries for the run
- Sums net_salary from each record
- Extracts and sums all tax amounts from tax_deductions JSON field
- Counts total employees in the run

**Error Responses:**
- `404 NOT_FOUND`: Payroll run not found
- `500 INTERNAL_SERVER_ERROR`: Failed to fetch summary

**Example Response:**
```json
{
  "payroll_run": {
    "id": 105,
    "run_name": "August 2024 Payroll",
    "company": "Tech Corp Inc.",
    "pay_period": "August 2024",
    "fiscal_start_year": "2024-07-01",
    "fiscal_end_year": "2025-06-30"
  },
  "total_net_salary": "185000.00",
  "total_tax_deducted": "27500.00",
  "employees_count": 22
}
```

**Notes:**
- Ordered by employee_id for consistent output
- Does NOT include individual employee details (use employees_with_tax for that)
- Useful for quick payroll run tax overview

---

### 4. GET /employee-with-tax/

**Purpose:** Get list of employees who have tax deductions in a specific payroll run with detailed tax breakdown.

**Required Permissions:** 
- `tax-management` (view)

**Query Parameters:**
- `payroll_run_id`: Payroll Run ID (required)

**Returns:**
```json
{
  "payroll_run": {
    "id": "integer",
    "run_name": "string",
    "pay_period": "string or null"
  },
  "total_employees_with_tax": "integer",
  "total_tax_deducted": "decimal",
  "employees": [
    {
      "employee_id": "string",
      "employee_name": "string",
      "net_salary": "decimal",
      "total_tax_deducted": "decimal",
      "tax_breakdown": {
        "Income Tax": "decimal",
        "Social Security": "decimal",
        "Health Insurance Tax": "decimal"
      }
    }
  ]
}
```

**Filtering Logic:**
- Only includes employees with tax_deductions > 0
- Skips employees with zero or null tax amounts
- Ordered by employee_id

**Tax Breakdown Structure:**
```python
tax_breakdown = {
    "Tax Type 1": amount1,
    "Tax Type 2": amount2,
    ...
}
```

**Validation:**
- payroll_run_id is required
- Payroll run must exist and be accessible

**Error Responses:**
- `400 BAD_REQUEST`: payroll_run_id required
- `404 NOT_FOUND`: Payroll run not found
- `500 INTERNAL_SERVER_ERROR`: Failed to fetch employees

**Example Response:**
```json
{
  "payroll_run": {
    "id": 105,
    "run_name": "August 2024 Payroll",
    "pay_period": "August 2024"
  },
  "total_employees_with_tax": 18,
  "total_tax_deducted": "27500.00",
  "employees": [
    {
      "employee_id": "EMP001",
      "employee_name": "John Doe",
      "net_salary": "8500.00",
      "total_tax_deducted": "1500.00",
      "tax_breakdown": {
        "Income Tax": "1200.00",
        "Social Security": "200.00",
        "Health Insurance Tax": "100.00"
      }
    }
  ]
}
```

**Use Cases:**
1. **Tax Compliance:** Identify taxable employees
2. **Verification:** Review tax calculations per employee
3. **Reporting:** Employee-level tax reports
4. **Audit Trail:** Tax deduction documentation

**Notes:**
- Only includes employees with actual tax deductions
- Provides both summary and detailed breakdown
- total_tax_deducted aggregates across all employees
- Useful for detailed tax analysis

---

### 5. GET /employee-tax-details/

**Purpose:** Get comprehensive tax details for a specific employee in a specific payroll run, including detailed tax calculation information.

**Required Permissions:** 
- `tax-management` (view)

**Query Parameters:**
- `payroll_run_id`: Payroll Run ID (required)
- `employee_id`: Employee ID (required)

**Returns:**
```json
{
  "payroll_run": {
    "id": "integer",
    "run_name": "string",
    "pay_period": "string or null"
  },
  "employee": {
    "employee_id": "string",
    "name": "string"
  },
  "net_salary": "decimal",
  "tax_summary": {
    "total_tax_deducted": "decimal",
    "tax_breakdown": {
      "Tax Type 1": "decimal",
      "Tax Type 2": "decimal"
    }
  },
  "detailed_tax_information": [
    {
      "description": "string",
      "calculation": "string",
      "amount": "decimal"
    }
  ]
}
```

**Data Sources:**

**From PayrollRecord:**
- net_salary
- tax_deductions (JSON field for tax_breakdown)

**From TaxDetails Model:**
- tax_details (JSON array with calculation steps)

**Tax Details Structure:**
```json
[
  {
    "description": "Taxable Income",
    "calculation": "Gross Salary - Exemptions",
    "amount": 50000
  },
  {
    "description": "Tax Bracket 1 (0-25000 @ 10%)",
    "calculation": "25000 × 10%",
    "amount": 2500
  },
  {
    "description": "Tax Bracket 2 (25001-50000 @ 15%)",
    "calculation": "25000 × 15%",
    "amount": 3750
  }
]
```

**Validation:**
- Both payroll_run_id and employee_id required
- Employee must exist
- PayrollRecord must exist for employee in that payroll run

**Error Responses:**
- `400 BAD_REQUEST`: Missing required parameters
- `404 NOT_FOUND`: 
  - Employee not found
  - Payroll run not found
  - Payroll record not found for employee in run
- `500 INTERNAL_SERVER_ERROR`: Failed to fetch details

**Example Response:**
```json
{
  "payroll_run": {
    "id": 105,
    "run_name": "August 2024 Payroll",
    "pay_period": "August 2024"
  },
  "employee": {
    "employee_id": "EMP001",
    "name": "John Doe"
  },
  "net_salary": "8500.00",
  "tax_summary": {
    "total_tax_deducted": "1500.00",
    "tax_breakdown": {
      "Income Tax": "1200.00",
      "Social Security": "200.00",
      "Health Insurance Tax": "100.00"
    }
  },
  "detailed_tax_information": [
    {
      "description": "Gross Salary",
      "calculation": "Base + Allowances",
      "amount": 10000
    },
    {
      "description": "Taxable Income",
      "calculation": "10000 - 0 (no exemptions)",
      "amount": 10000
    },
    {
      "description": "Income Tax Calculation",
      "calculation": "Progressive tax brackets applied",
      "amount": 1200
    }
  ]
}
```

**Use Cases:**
1. **Employee Inquiries:** Explain tax deductions
2. **Dispute Resolution:** Show calculation breakdown
3. **Tax Planning:** Understand tax impact
4. **Compliance:** Document tax calculations

**Notes:**
- Combines data from PayrollRecord and TaxDetails models
- detailed_tax_information may be empty if TaxDetails not available
- Useful for transparency and employee communication

---

### 6. GET /export-fiscal-year-summary/

**Purpose:** Export fiscal year tax summary to Excel or PDF format.

**Required Permissions:** 
- `tax-management` (view, excel_export)

**Query Parameters:**
- `fiscal_start_year`: Fiscal year start date (required, YYYY-MM-DD)
- `fiscal_end_year`: Fiscal year end date (required, YYYY-MM-DD)
- `company_id`: Company ID (required)
- `export_format`: Export format - "excel" or "pdf" (optional, default: "excel")

**Returns:**
File download with appropriate content type:
- Excel: `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`
- PDF: `application/pdf`

**Export Data Structure:**

**Excel/PDF Contains:**
1. **Summary Section:**
   - Fiscal period
   - Total payroll runs
   - Total net salary
   - Total tax deducted
   - Export date
   - Company information

2. **Payroll Runs Table:**
   - Payroll Run ID
   - Payroll Run Name
   - Pay Period
   - Employee Count
   - Total Net Salary
   - Total Tax Deducted

**Filename Format:**
```
Tax_Summary_FY_{start_date}_to_{end_date}_{timestamp}.{extension}
```

**Example:**
```
Tax_Summary_FY_2024-07-01_to_2025-06-30_20251126_143022.xlsx
```

**Validation:**
- fiscal_start_year and fiscal_end_year required
- company_id required
- export_format must be 'excel' or 'pdf'
- Company must exist

**Error Responses:**
- `400 BAD_REQUEST`: 
  - Missing required parameters
  - Invalid export format
  - Company not found
- `500 INTERNAL_SERVER_ERROR`: Export failed

**Export Process:**
1. Calls fiscal_year_summary endpoint internally
2. Formats data for export
3. Calls TaxDataExportService._export_tax_excel or _export_tax_pdf
4. Returns file download response

**Notes:**
- Uses TaxDataExportService utility class
- Includes company logo in exports
- Professional formatting with totals
- export_type='fiscal_year' for proper template

---

### 7. GET /<int:pk>/export-payroll-run-summary/

**Purpose:** Export payroll run tax summary to Excel or PDF with optional employee details.

**Required Permissions:** 
- `tax-management` (view, excel_export)

**URL Parameters:**
- `pk`: Payroll Run ID (integer)

**Query Parameters:**
- `company_id`: Company ID (required)
- `export_format`: Export format - "excel" or "pdf" (optional, default: "excel")
- `include_employees`: Include employee details - "true" or "false" (optional, default: "false")

**Returns:**
File download with appropriate content type

**Export Modes:**

**Summary Only (include_employees=false):**
```
- Payroll Run
- Company
- Pay Period
- Employee Count
- Total Net Salary
- Total Tax Deducted
```

**With Employee Details (include_employees=true):**
```
- Employee ID
- Employee Name
- Net Salary
- Total Tax Deducted
- Tax Breakdown (formatted string)
```

**Tax Breakdown Format:**
```
"Income Tax: 1200.00, Social Security: 200.00, Health Insurance Tax: 100.00"
```

**Filename Format:**
```
Tax_Payroll_Run_{payroll_run_id}_{timestamp}.{extension}
```

**Example:**
```
Tax_Payroll_Run_105_20251126_143545.xlsx
```

**Totals Data Included:**
- Payroll run name
- Company
- Pay period
- Fiscal start/end dates
- Employee count
- Total net salary
- Total tax deducted
- Export date

**Validation:**
- company_id required
- export_format must be 'excel' or 'pdf'
- Payroll run must exist
- Company must exist

**Error Responses:**
- `400 BAD_REQUEST`: Invalid export format or company not found
- `404 NOT_FOUND`: Payroll run not found
- `500 INTERNAL_SERVER_ERROR`: Export failed

**Example Usage:**

**Summary Only:**
```
GET /<pk>/export-payroll-run-summary/?company_id=5&export_format=pdf
```

**With Employee Details:**
```
GET /<pk>/export-payroll-run-summary/?company_id=5&export_format=excel&include_employees=true
```

**Notes:**
- Uses internal endpoint calls (payroll_run_summary, employees_with_tax)
- Creates ModifiedRequest class to pass parameters between methods
- Falls back to summary if employee details fetch fails
- export_type='payroll_run' for proper template

---

### 8. GET /export-employee-tax-details/

**Purpose:** Export detailed employee tax information including calculation breakdown to Excel or PDF.

**Required Permissions:** 
- `tax-management` (view, excel_export)

**Query Parameters:**
- `payroll_run_id`: Payroll Run ID (required)
- `employee_id`: Employee ID (required)
- `company_id`: Company ID (required)
- `export_format`: Export format - "excel" or "pdf" (optional, default: "excel")

**Returns:**
File download with appropriate content type

**Export Sections:**

**1. Tax Breakdown Table:**
```
- Tax Type
- Amount
```

**2. Detailed Tax Calculation Table (if available):**
```
- Step (sequential number)
- Description
- Calculation (formula/explanation)
- Amount
```

**Totals Data Included:**
- Employee ID and name
- Payroll run name
- Pay period
- Net salary
- Total tax deducted
- Tax breakdown dictionary
- Has detailed info flag
- Export date
- Company information

**Filename Format:**
```
Tax_Employee_{employee_id}_PayrollRun_{payroll_run_id}_{timestamp}.{extension}
```

**Example:**
```
Tax_Employee_EMP001_PayrollRun_105_20251126_144022.xlsx
```

**Export Data Structure:**
```python
export_data = {
    'tax_breakdown': [
        {'Tax Type': 'Income Tax', 'Amount': 1200.00},
        {'Tax Type': 'Social Security', 'Amount': 200.00}
    ],
    'detailed_tax': [
        {
            'Step': 1,
            'Description': 'Gross Salary',
            'Calculation': 'Base + Allowances',
            'Amount': 10000
        }
    ]
}
```

**Validation:**
- payroll_run_id, employee_id, and company_id required
- export_format must be 'excel' or 'pdf'
- All entities must exist
- PayrollRecord must exist for employee in run

**Error Responses:**
- `400 BAD_REQUEST`: Missing parameters, invalid format, or company not found
- `404 NOT_FOUND`: Employee, payroll run, or payroll record not found
- `500 INTERNAL_SERVER_ERROR`: Export failed

**Example Usage:**
```
GET /export-employee-tax-details/?payroll_run_id=105&employee_id=EMP001&company_id=5&export_format=pdf
```

**Notes:**
- Calls employee_tax_details endpoint internally
- Includes both summary and detailed calculations
- detailed_tax array may be empty if TaxDetails not available
- export_type='employee_details' for proper template
- Most detailed export option available

---

## Additional Notes

### Tax Data Model Structure:

**PayrollRecord (tax_deductions field):**
```python
class PayrollRecord(models.Model):
    payroll_run = ForeignKey(PayrollRun)
    employee = ForeignKey(EmployeeBasicInformation)
    net_salary = DecimalField(max_digits=15, decimal_places=2)
    
    # JSON field storing tax breakdown
    tax_deductions = JSONField(null=True, blank=True)
    # Example: {
    #   "Income Tax": 1200.00,
    #   "Social Security": 200.00,
    #   "Health Insurance Tax": 100.00
    # }
```

**TaxDetails Model:**
```python
class TaxDetails(models.Model):
    payroll_run = ForeignKey(PayrollRun)
    employee = ForeignKey(EmployeeBasicInformation)
    
    # JSON field storing calculation steps
    tax_details = JSONField(null=True, blank=True)
    # Example: [
    #   {
    #     "description": "Taxable Income",
    #     "calculation": "Gross - Exemptions",
    #     "amount": 50000
    #   }
    # ]
```

### Tax Calculation Extraction:

**From JSON Field:**
```python
total_tax = Decimal('0.00')
if record.tax_deductions:
    for key, value in record.tax_deductions.items():
        try:
            tax_amount = Decimal(str(value))
            total_tax += tax_amount
        except (ValueError, TypeError):
            continue  # Skip invalid values
```

**Error Handling:**
- Converts all values to Decimal for precision
- Skips invalid/non-numeric values
- Accumulates safely without failing

### Fiscal Year Overlap Logic:

**Query:**
```python
queryset = queryset.filter(
    Q(fiscal_start_year__lte=end_date) & 
    Q(fiscal_end_year__gte=start_date)
).distinct()
```

**Overlap Scenarios:**
```
Fiscal Year: [2024-07-01 to 2025-06-30]
Payroll Run: [2024-07-15 to 2024-07-31]
Result: Included ✓

Fiscal Year: [2024-07-01 to 2025-06-30]
Payroll Run: [2024-06-15 to 2024-07-15]
Result: Included ✓ (partial overlap)

Fiscal Year: [2024-07-01 to 2025-06-30]
Payroll Run: [2025-07-01 to 2025-07-31]
Result: Excluded ✗ (no overlap)
```

### Export Service Integration:

**TaxDataExportService Methods:**

**Excel Export:**
```python
_export_tax_excel(export_data, filename_base, totals_data, export_type)
```

**PDF Export:**
```python
_export_tax_pdf(export_data, filename_base, totals_data, export_type)
```

**Export Types:**
- `'fiscal_year'`: Fiscal year summary format
- `'payroll_run'`: Payroll run summary format (with/without employees)
- `'employee_details'`: Employee tax details format

### Export Filename Conventions:

**Fiscal Year:**
```
Tax_Summary_FY_2024-07-01_to_2025-06-30_20251126_143022.xlsx
```

**Payroll Run:**
```
Tax_Payroll_Run_105_20251126_143545.pdf
```

**Employee Details:**
```
Tax_Employee_EMP001_PayrollRun_105_20251126_144022.xlsx
```

**Pattern:**
```
Tax_{Type}_{Identifiers}_{Timestamp}.{Extension}
```

### ModifiedRequest Pattern:

**Purpose:** Pass parameters between internal method calls

**Implementation:**
```python
class ModifiedRequest:
    def __init__(self, original_request, new_params):
        self.query_params = new_params
        for attr in ['user', 'method', 'META']:
            if hasattr(original_request, attr):
                setattr(self, attr, getattr(original_request, attr))

# Usage
modified_params = request.GET.copy()
modified_params['payroll_run_id'] = str(pk)
modified_request = ModifiedRequest(request, modified_params)
response = self.employees_with_tax(modified_request)
```

**Why Used:**
- Reuse existing endpoint logic
- Maintain permission checks
- Avoid code duplication
- Preserve request context

### Validation Patterns:

**Date Validation:**
```python
date_pattern = r"^\d{4}-\d{2}-\d{2}$"
if not re.match(date_pattern, fiscal_start_year):
    return error_response
```

**Format Validation:**
```python
if export_format not in ['excel', 'pdf']:
    return error_response
```

**Required Parameters:**
```python
if not param1 or not param2:
    return error_response
```

### Use Case Scenarios:

**1. Annual Tax Filing:**
```javascript
// Get fiscal year summary
GET /fiscal-year-summary/?fiscal_start_year=2024-07-01&fiscal_end_year=2025-06-30

// Export for tax authority
GET /export-fiscal-year-summary/?fiscal_start_year=2024-07-01&fiscal_end_year=2025-06-30&company_id=5&export_format=pdf
```

**2. Monthly Tax Reconciliation:**
```javascript
// Get payroll run summary
GET /<pk>/payroll-run-summary/

// Get employees with tax
GET /employee-with-tax/?payroll_run_id=105

// Export details
GET /<pk>/export-payroll-run-summary/?company_id=5&include_employees=true&export_format=excel
```

**3. Employee Tax Inquiry:**
```javascript
// Get employee tax details
GET /employee-tax-details/?payroll_run_id=105&employee_id=EMP001

// Export for employee
GET /export-employee-tax-details/?payroll_run_id=105&employee_id=EMP001&company_id=5&export_format=pdf
```

**4. Tax Audit Preparation:**
```javascript
// Get all payroll runs in fiscal year
GET /fetch-all/?fiscal_start_year=2024-07-01&fiscal_end_year=2025-06-30

// Export each run with employee details
GET /<pk>/export-payroll-run-summary/?company_id=5&include_employees=true&export_format=excel
```

### Performance Considerations:

**Optimization:**
1. Filter by user's accessible companies/locations early
2. Use select_related for foreign keys
3. Order by employee_id for consistent processing
4. Cache company objects for exports

**Large Dataset Handling:**
- Fiscal year summaries may process 12+ payroll runs
- Each run may have 100+ employees
- Tax calculations iterate through all records
- Consider pagination for very large datasets

### Security and Access Control:

**Data Isolation:**
- Results filtered by user's companies/locations
- Permission checks on all endpoints
- Company validation in exports
- Payroll run access verification

**Audit Trail:**
- All operations logged via AuditLogMixin
- Export actions tracked
- Query parameters logged
- User actions documented

### Error Handling Best Practices:

**Common Errors:**

1. **Missing Company:**
```json
{
  "error": "No company found with the given company ID"
}
```

2. **Invalid Date:**
```json
{
  "error": "Invalid date format. Use YYYY-MM-DD"
}
```

3. **Missing Parameters:**
```json
{
  "error": "Both fiscal_start_year and fiscal_end_year are required"
}
```

4. **Payroll Record Not Found:**
```json
{
  "error": "Payroll record not found for this employee in the specified payroll run"
}
```

### Integration Points:

**Payroll Processing:**
- Tax deductions calculated during payroll run
- Stored in PayrollRecord.tax_deductions (JSON)
- TaxDetails created for detailed calculations
- Referenced by tax management endpoints

**Compliance Reporting:**
- Fiscal year summaries for annual filing
- Payroll run reports for monthly reconciliation
- Employee details for inquiries/disputes
- Export formats for submission

**Employee Self-Service:**
- Employee tax details for transparency
- Export individual tax statements
- View tax breakdown
- Historical tax information

### Best Practices:

**Tax Reporting:**
1. Use fiscal year endpoints for annual reports
2. Export with employee details for detailed records
3. Verify totals before submission
4. Keep exported files for audit trail

**Data Accuracy:**
1. Validate tax calculations before finalization
2. Review tax breakdown for correctness
3. Cross-check with statutory requirements
4. Document tax policy changes

**Export Management:**
1. Use PDF for official submissions
2. Use Excel for internal analysis
3. Include company_id for proper branding
4. Store exported files securely

**Performance:**
1. Filter by specific date ranges when possible
2. Use company_id to limit scope
3. Export employee details only when needed
4. Consider data volume for large organizations