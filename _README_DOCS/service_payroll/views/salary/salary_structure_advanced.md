# Salary Structure Advanced ViewSet Documentation

## Overview
Advanced operations ViewSet for salary structures including copying/cloning, salary calculations, structure validation, bulk component updates, comparison analysis, and payslip preview generation. Provides sophisticated tools for salary structure management, analysis, and testing.

---

## Base URL: `api/service_payroll/salary-structures-advanced/`

---

### 1. POST /salary-structures/<int:pk>/copy/

**Purpose:** Copy/clone an existing salary structure with all its components (allowances and deductions).

**Required Permissions:** 
- `salary-structures` (create)

**URL Parameters:**
- `pk`: Source Salary Structure ID (integer)

**Body (application/json):**
```json
{
  "new_name": "string (required - name for copied structure)",
  "company_id": "integer (optional - target company, defaults to source company)",
  "copy_allowances": "boolean (optional, default: true)",
  "copy_deductions": "boolean (optional, default: true)"
}
```

**Returns:**
```json
{
  "id": "integer (new structure ID)",
  "company": {
    "id": "integer",
    "name": "string"
  },
  "structure_name": "string (new_name)",
  "salary_grade": "object or null",
  "base_salary": "decimal (copied from source)",
  "is_active": "boolean (copied from source)",
  "description": "string (auto-generated: 'Copied from {source_name}')",
  "allowances": [
    {
      "id": "integer",
      "allowance_name": "string",
      "calculation_type": "string",
      "default_amount": "decimal",
      "is_taxable": "boolean"
    }
  ],
  "deductions": [
    {
      "id": "integer",
      "deduction_name": "string",
      "calculation_type": "string",
      "category": "string",
      "default_amount": "decimal"
    }
  ],
  "created_at": "datetime",
  "updated_at": "datetime"
}
```

**Copy Behavior:**

**Same Company (company_id not provided):**
- Copies all allowances from source
- Copies all deductions from source
- Preserves salary_grade reference
- Uses source company

**Different Company (company_id provided):**
- Only copies allowances that exist in target company
- Only copies deductions that exist in target company
- Sets salary_grade to null (grades are company-specific)
- Uses target company

**Fields Copied:**
- structure_name (set to new_name)
- base_salary
- is_active
- allowances (filtered by company compatibility)
- deductions (filtered by company compatibility)

**Fields Not Copied:**
- id (new ID generated)
- salary_grade (null if different company)
- created_at (new timestamp)
- updated_at (new timestamp)

**Validation:**
- Source structure must exist
- new_name is required
- Target company must exist (if company_id provided)
- Structure with same name cannot exist in target company

**Error Responses:**
- `400 BAD_REQUEST`: new_name required, company not found, or duplicate structure name
- `404 NOT_FOUND`: Source structure not found
- `500 INTERNAL_SERVER_ERROR`: Copy operation failed

**Use Cases:**
1. **Template Duplication:** Create variations of standard structure
2. **Multi-company Deployment:** Copy structure to subsidiary
3. **Testing:** Create test structure from production template
4. **Grade-specific Structures:** Copy and adjust for different grades

**Example - Same Company:**
```json
{
  "new_name": "Senior Engineer - Modified",
  "copy_allowances": true,
  "copy_deductions": true
}
```

**Example - Different Company:**
```json
{
  "new_name": "Software Engineer L3",
  "company_id": 42,
  "copy_allowances": true,
  "copy_deductions": false
}
```

**Notes:**
- Transaction is atomic
- Logs creation with source structure reference
- Description auto-generated with source reference
- ManyToMany relationships handled properly
- Cross-company compatibility automatically validated

---

### 2. GET /salary-structures/<int:pk>/calculate-breakdown/

**Purpose:** Calculate detailed salary breakdown including base salary, allowances, deductions, gross salary, and net salary.

**Required Permissions:** 
- `salary-allowance-deduction` OR `salary-structures` (view, analysis)

**URL Parameters:**
- `pk`: Salary Structure ID (integer)

**Query Parameters:**
- `base_salary`: Custom base salary for calculation (optional, decimal)

**Returns:**
```json
{
  "structure_id": "integer",
  "structure_name": "string",
  "calculation_base": "string ('custom' or 'default')",
  "breakdown": {
    "base_salary": "decimal",
    "total_allowances": "decimal",
    "gross_salary": "decimal (base_salary + total_allowances)",
    "total_deductions": "decimal",
    "net_salary": "decimal (gross_salary - total_deductions)",
    "allowance_details": [
      {
        "id": "integer",
        "name": "string",
        "type": "string (FIXED or PERCENTAGE)",
        "amount": "decimal (calculated)",
        "is_taxable": "boolean"
      }
    ],
    "deduction_details": [
      {
        "id": "integer",
        "name": "string",
        "type": "string (FIXED or PERCENTAGE)",
        "category": "string",
        "amount": "decimal (calculated, respects max_deduction_amount)"
      }
    ]
  }
}
```

**Calculation Logic:**

**Allowances:**
```python
if calculation_type == 'FIXED':
    amount = default_amount
elif calculation_type == 'PERCENTAGE':
    amount = (base_salary × default_amount) / 100
```

**Gross Salary:**
```python
gross_salary = base_salary + sum(all_allowances)
```

**Deductions:**
```python
if calculation_type == 'FIXED':
    amount = default_amount
elif calculation_type == 'PERCENTAGE':
    amount = (gross_salary × default_amount) / 100

# Apply cap if defined
if max_deduction_amount and amount > max_deduction_amount:
    amount = max_deduction_amount
```

**Net Salary:**
```python
net_salary = gross_salary - sum(all_deductions)
```

**Validation:**
- base_salary parameter must be valid decimal if provided
- base_salary must be greater than zero

**Error Responses:**
- `400 BAD_REQUEST`: Invalid base_salary value or base_salary ≤ 0
- `404 NOT_FOUND`: Salary structure not found
- `500 INTERNAL_SERVER_ERROR`: Calculation failed

**Use Cases:**
1. **What-if Analysis:** Test different base salaries
2. **Salary Negotiation:** Calculate offer scenarios
3. **Budget Planning:** Estimate total compensation
4. **Grade Comparison:** Compare same structure across salary ranges

**Example Usage:**
```
GET /salary-structures/15/calculate-breakdown/?base_salary=75000
```

**Notes:**
- Uses structure's default base_salary if custom not provided
- All calculations use Decimal for precision
- Respects max_deduction_amount limits
- Logs read action for audit
- Returns calculation_base indicator

---

### 3. GET /salary-structures/<int:pk>/validate/

**Purpose:** Validate if a salary structure is complete, properly configured, and ready for employee assignment.

**Required Permissions:** 
- `salary-structures` (analysis)

**URL Parameters:**
- `pk`: Salary Structure ID (integer)

**Returns:**
```json
{
  "structure_id": "integer",
  "structure_name": "string",
  "validation": {
    "is_valid": "boolean",
    "warnings": [
      "string (non-critical issues)"
    ],
    "errors": [
      "string (critical issues preventing use)"
    ],
    "recommendations": [
      "string (suggestions for improvement)"
    ]
  }
}
```

**Validation Checks:**

**Critical Errors (is_valid = false):**
- Structure name is empty or whitespace only
- Base salary ≤ 0
- Net salary ≤ 0 (deductions exceed gross)

**Warnings (informational):**
- No allowances defined
- No deductions defined
- Missing mandatory allowances
- Missing mandatory deductions
- Base salary below salary grade minimum
- Base salary above salary grade maximum

**Recommendations:**
- Structure looks complete and ready (if all checks pass)

**Example Response - Valid Structure:**
```json
{
  "structure_id": 42,
  "structure_name": "Senior Software Engineer",
  "validation": {
    "is_valid": true,
    "warnings": [],
    "errors": [],
    "recommendations": [
      "Structure looks complete and ready for use"
    ]
  }
}
```

**Example Response - Invalid Structure:**
```json
{
  "structure_id": 15,
  "structure_name": "Test Structure",
  "validation": {
    "is_valid": false,
    "warnings": [
      "No allowances defined for this structure",
      "Base salary is below grade minimum (50000)"
    ],
    "errors": [
      "Net salary is zero or negative - check deductions"
    ],
    "recommendations": []
  }
}
```

**Validation Rules:**

**Completeness:**
- Checks for presence of allowances and deductions
- Compares against company mandatory components

**Grade Alignment:**
- Validates base_salary within salary_grade.min_salary and max_salary
- Only if salary_grade is assigned

**Financial Integrity:**
- Ensures net_salary > 0
- Calculates full breakdown to verify

**Error Responses:**
- `404 NOT_FOUND`: Salary structure not found

**Use Cases:**
1. **Pre-assignment Check:** Validate before assigning to employee
2. **Quality Control:** Audit structure configuration
3. **Bulk Validation:** Check multiple structures
4. **Onboarding:** Guide new structures to completion

**Notes:**
- Non-destructive validation (read-only)
- Performs full salary calculation for net salary check
- Logs validation action for audit
- Returns detailed feedback for each issue

---

### 4. PUT /salary-structures/<int:pk>/bulk-update-allowances/

**Purpose:** Replace all allowances for a salary structure in a single operation.

**Required Permissions:** 
- `salary-structures` (update)

**URL Parameters:**
- `pk`: Salary Structure ID (integer)

**Body (application/json):**
```json
{
  "allowance_ids": [1, 3, 5, 8, 12]
}
```

**Returns:**
Complete updated salary structure with new allowances (uses SalaryStructureDetailSerializer)

**Behavior:**
- Clears existing allowances
- Sets new allowances from provided IDs
- Validates all allowances exist
- Validates all allowances belong to structure's company

**Validation:**
- allowance_ids must be an array
- All IDs must reference existing allowances
- All allowances must belong to same company as structure
- Empty array allowed (removes all allowances)

**Error Responses:**
- `400 BAD_REQUEST`: 
  - allowance_ids not a list
  - Some allowance IDs invalid
  - Allowances from different company
- `404 NOT_FOUND`: Salary structure not found

**Example:**
```json
{
  "allowance_ids": [1, 3, 5]
}
```

**Notes:**
- Transaction is atomic (all or nothing)
- Logs old and new allowance IDs for audit
- Replaces entire allowance set (not additive)
- Use empty array to clear all: `{"allowance_ids": []}`
- More efficient than multiple add/remove operations

---

### 5. PUT /salary-structures/<int:pk>/bulk-update-deductions/

**Purpose:** Replace all deductions for a salary structure in a single operation.

**Required Permissions:** 
- `salary-structures` (update)

**URL Parameters:**
- `pk`: Salary Structure ID (integer)

**Body (application/json):**
```json
{
  "deduction_ids": [2, 4, 7, 9]
}
```

**Returns:**
Complete updated salary structure with new deductions (uses SalaryStructureDetailSerializer)

**Behavior:**
- Clears existing deductions
- Sets new deductions from provided IDs
- Validates all deductions exist
- Validates all deductions belong to structure's company

**Validation:**
- deduction_ids must be an array
- All IDs must reference existing deductions
- All deductions must belong to same company as structure
- Empty array allowed (removes all deductions)

**Error Responses:**
- `400 BAD_REQUEST`: 
  - deduction_ids not a list
  - Some deduction IDs invalid
  - Deductions from different company
- `404 NOT_FOUND`: Salary structure not found

**Example:**
```json
{
  "deduction_ids": [2, 4, 7]
}
```

**Notes:**
- Transaction is atomic (all or nothing)
- Logs old and new deduction IDs for audit
- Replaces entire deduction set (not additive)
- Use empty array to clear all: `{"deduction_ids": []}`
- More efficient than multiple add/remove operations
- Consider validating mandatory deductions before clearing

---

### 6. POST /salary-structures/compare/

**Purpose:** Compare multiple salary structures side-by-side with detailed breakdown and statistical summary.

**Required Permissions:** 
- `salary-structures` (analysis)

**Body (application/json):**
```json
{
  "structure_ids": [5, 12, 18, 23],
  "base_salary": "75000 (optional - use same base for all structures)"
}
```

**Returns:**
```json
{
  "comparison": [
    {
      "structure_id": "integer",
      "structure_name": "string",
      "company_name": "string",
      "is_active": "boolean",
      "breakdown": {
        "base_salary": "decimal",
        "total_allowances": "decimal",
        "gross_salary": "decimal",
        "total_deductions": "decimal",
        "net_salary": "decimal",
        "allowance_details": [],
        "deduction_details": []
      }
    }
  ],
  "summary": {
    "highest_net_salary": "decimal",
    "lowest_net_salary": "decimal",
    "average_net_salary": "decimal",
    "difference_highest_lowest": "decimal"
  },
  "base_salary_used": "string (custom amount or 'structure_default')"
}
```

**Validation:**
- Minimum 2 structure IDs required for comparison
- All structure IDs must exist
- base_salary must be positive decimal if provided

**Comparison Modes:**

**Default Mode (no base_salary):**
- Uses each structure's own base_salary
- Shows differences in structure configuration and base pay

**Custom Base Mode (base_salary provided):**
- Applies same base_salary to all structures
- Isolates impact of allowances/deductions
- Fair comparison of component structure

**Summary Statistics:**
- highest_net_salary: Maximum net across all structures
- lowest_net_salary: Minimum net across all structures
- average_net_salary: Mean of all net salaries
- difference_highest_lowest: Spread between highest and lowest

**Error Responses:**
- `400 BAD_REQUEST`: 
  - Less than 2 structure IDs provided
  - Invalid base_salary value
- `404 NOT_FOUND`: One or more structure IDs not found (returns specific ID)
- `500 INTERNAL_SERVER_ERROR`: Comparison failed

**Use Cases:**
1. **Grade Comparison:** Compare structures across different grades
2. **Location Analysis:** Compare same role across locations
3. **Cost Analysis:** Identify most cost-effective structure
4. **Standardization:** Align structures across company
5. **What-if Testing:** Test same components with different bases

**Example - Compare 3 Structures:**
```json
{
  "structure_ids": [15, 16, 17],
  "base_salary": 80000
}
```

**Response Interpretation:**
```json
{
  "comparison": [
    {
      "structure_id": 15,
      "structure_name": "Engineer L3 - US",
      "company_name": "Tech Corp",
      "is_active": true,
      "breakdown": {
        "base_salary": 80000,
        "total_allowances": 12000,
        "gross_salary": 92000,
        "total_deductions": 18400,
        "net_salary": 73600
      }
    },
    {
      "structure_id": 16,
      "structure_name": "Engineer L3 - EU",
      "company_name": "Tech Corp EU",
      "is_active": true,
      "breakdown": {
        "base_salary": 80000,
        "total_allowances": 15000,
        "gross_salary": 95000,
        "total_deductions": 22800,
        "net_salary": 72200
      }
    }
  ],
  "summary": {
    "highest_net_salary": 73600,
    "lowest_net_salary": 72200,
    "average_net_salary": 72900,
    "difference_highest_lowest": 1400
  },
  "base_salary_used": "80000"
}
```

**Notes:**
- Can compare structures across different companies
- All calculations use Decimal precision
- Logs comparison action with all structure IDs
- Useful for HR analytics and decision-making

---

### 7. GET /salary-structures/company-summary/

**Purpose:** Get comprehensive summary of all salary structures for a company including statistics and aggregate calculations.

**Required Permissions:** 
- `salary-structures` (analysis)

**Query Parameters:**
- `company_id`: Company ID (required)
- `include_inactive`: Include inactive structures (optional, boolean, default: false)

**Returns:**
```json
{
  "company_id": "integer",
  "structures": [
    {
      "id": "integer",
      "structure_name": "string",
      "salary_grade": "string or null (grade_name)",
      "base_salary": "decimal",
      "gross_salary": "decimal",
      "net_salary": "decimal",
      "allowances_count": "integer",
      "deductions_count": "integer",
      "is_active": "boolean",
      "created_at": "string (ISO datetime)"
    }
  ],
  "statistics": {
    "total_structures": "integer",
    "active_structures": "integer",
    "inactive_structures": "integer",
    "average_gross_salary": "decimal (active only)",
    "average_net_salary": "decimal (active only)",
    "total_gross_payroll": "decimal (active only, sum)",
    "total_net_payroll": "decimal (active only, sum)"
  }
}
```

**Calculation Details:**

**Per Structure:**
- Calculates full salary breakdown
- Includes component counts
- Shows active status

**Company Statistics:**
- Counts: All structures, active, inactive
- Averages: Mean gross and net for active structures
- Totals: Sum of gross and net for active structures

**Filtering:**
- Default: Active structures only
- `include_inactive=true`: All structures

**Error Responses:**
- `400 BAD_REQUEST`: company_id parameter required
- `500 INTERNAL_SERVER_ERROR`: Summary generation failed

**Example Request:**
```
GET /salary-structures/company-summary/?company_id=5&include_inactive=true
```

**Example Response:**
```json
{
  "company_id": 5,
  "structures": [
    {
      "id": 101,
      "structure_name": "Junior Engineer",
      "salary_grade": "L1",
      "base_salary": 50000,
      "gross_salary": 58000,
      "net_salary": 47000,
      "allowances_count": 3,
      "deductions_count": 4,
      "is_active": true,
      "created_at": "2024-01-15T10:30:00Z"
    },
    {
      "id": 102,
      "structure_name": "Senior Engineer",
      "salary_grade": "L3",
      "base_salary": 85000,
      "gross_salary": 102000,
      "net_salary": 79000,
      "allowances_count": 5,
      "deductions_count": 5,
      "is_active": true,
      "created_at": "2024-01-15T10:35:00Z"
    }
  ],
  "statistics": {
    "total_structures": 2,
    "active_structures": 2,
    "inactive_structures": 0,
    "average_gross_salary": 80000,
    "average_net_salary": 63000,
    "total_gross_payroll": 160000,
    "total_net_payroll": 126000
  }
}
```

**Use Cases:**
1. **Company Overview:** Dashboard showing all structures
2. **Budget Planning:** Estimate total compensation costs
3. **Structure Audit:** Review all configured structures
4. **Compliance Check:** Verify structure completeness
5. **Analytics:** Salary distribution analysis

**Notes:**
- Optimized with select_related for performance
- Calculates breakdowns for each structure
- Statistics only include active structures
- Useful for company-wide payroll planning
- Logs read action for audit

---

### 8. POST /salary-structures/<int:pk>/payslip-preview/

**Purpose:** Generate a preview payslip showing how salary structure would appear on an actual payslip.

**Required Permissions:** 
- `salary-structures` (preview)

**URL Parameters:**
- `pk`: Salary Structure ID (integer)

**Body (application/json):**
```json
{
  "base_salary": "decimal (optional - custom base for preview)",
  "employee_name": "string (optional, default: 'Sample Employee')"
}
```

**Returns:**
```json
{
  "header": {
    "company_name": "string",
    "employee_name": "string",
    "structure_name": "string",
    "generated_date": "string (YYYY-MM-DD)"
  },
  "earnings": {
    "base_salary": "decimal",
    "allowances": [
      {
        "id": "integer",
        "name": "string",
        "type": "string",
        "amount": "decimal",
        "is_taxable": "boolean"
      }
    ],
    "total_allowances": "decimal",
    "gross_salary": "decimal"
  },
  "deductions": {
    "deduction_details": [
      {
        "id": "integer",
        "name": "string",
        "type": "string",
        "category": "string",
        "amount": "decimal"
      }
    ],
    "total_deductions": "decimal"
  },
  "summary": {
    "gross_salary": "decimal",
    "total_deductions": "decimal",
    "net_salary": "decimal"
  }
}
```

**Validation:**
- base_salary must be positive decimal if provided
- Structure must exist

**Error Responses:**
- `400 BAD_REQUEST`: Invalid base_salary value or base_salary ≤ 0
- `404 NOT_FOUND`: Salary structure not found

**Example Request:**
```json
{
  "base_salary": 75000,
  "employee_name": "John Smith"
}
```

**Example Response:**
```json
{
  "header": {
    "company_name": "Tech Corp Inc.",
    "employee_name": "John Smith",
    "structure_name": "Senior Software Engineer",
    "generated_date": "2025-11-26"
  },
  "earnings": {
    "base_salary": 75000.00,
    "allowances": [
      {
        "id": 1,
        "name": "Housing Allowance",
        "type": "PERCENTAGE",
        "amount": 15000.00,
        "is_taxable": true
      },
      {
        "id": 2,
        "name": "Transport Allowance",
        "type": "FIXED",
        "amount": 3000.00,
        "is_taxable": false
      }
    ],
    "total_allowances": 18000.00,
    "gross_salary": 93000.00
  },
  "deductions": {
    "deduction_details": [
      {
        "id": 1,
        "name": "Income Tax",
        "type": "PERCENTAGE",
        "category": "TAX",
        "amount": 18600.00
      },
      {
        "id": 2,
        "name": "Health Insurance",
        "type": "FIXED",
        "category": "INSURANCE",
        "amount": 500.00
      }
    ],
    "total_deductions": 19100.00
  },
  "summary": {
    "gross_salary": 93000.00,
    "total_deductions": 19100.00,
    "net_salary": 73900.00
  }
}
```

**Use Cases:**
1. **Candidate Offers:** Show compensation breakdown to candidates
2. **Salary Negotiation:** Preview different salary scenarios
3. **Employee Communication:** Explain salary components
4. **Structure Testing:** Verify calculations before production use
5. **What-if Analysis:** Model different base salaries

**Notes:**
- Uses structure's base_salary if custom not provided
- Performs full salary calculation
- Returns structured data ready for payslip rendering
- Generated date is current date
- Logs preview action for audit
- Does not create actual payroll records

---

## Additional Notes

### Helper Methods:

The ViewSet includes three private helper methods used across multiple endpoints:

**1. _copy_salary_structure()**
```python
def _copy_salary_structure(source_structure, new_name, company=None, 
                          copy_allowances=True, copy_deductions=True)
```
- Creates new structure with base fields
- Handles cross-company allowance/deduction filtering
- Sets description automatically
- Returns new structure object

**2. _calculate_salary_breakdown()**
```python
def _calculate_salary_breakdown(structure, custom_base_salary=None)
```
- Calculates allowances (FIXED or PERCENTAGE)
- Calculates gross_salary
- Calculates deductions with max_deduction_amount caps
- Calculates net_salary
- Returns complete breakdown dictionary

**3. _validate_structure_completeness()**
```python
def _validate_structure_completeness(structure)
```
- Checks basic requirements
- Validates component presence
- Checks mandatory components
- Validates salary grade alignment
- Verifies net_salary > 0
- Returns validation result dictionary

### Calculation Types:

**FIXED:**
```python
amount = default_amount
```
- Absolute amount
- Does not vary with salary
- Example: $500 transport allowance

**PERCENTAGE:**
```python
# For allowances
amount = (base_salary × default_amount) / 100

# For deductions
amount = (gross_salary × default_amount) / 100
```
- Proportional to base/gross
- Scales with salary changes
- Example: 20% housing allowance

### Validation Hierarchy:

**Critical (Prevents Use):**
1. Empty structure name
2. Base salary ≤ 0
3. Net salary ≤ 0

**Warning (Recommended Fix):**
1. No allowances defined
2. No deductions defined
3. Missing mandatory components
4. Salary outside grade range

**Recommendation (Informational):**
1. Structure complete and ready

### Cross-Company Copying:

**Compatibility Rules:**
- Allowances: Only copy if exist in target company
- Deductions: Only copy if exist in target company
- Salary Grade: Set to null (company-specific)
- Base Salary: Copied as-is
- Structure Name: User-specified (must be unique)

**Example Scenario:**
```
Source Company: 5 allowances, 4 deductions
Target Company: 3 matching allowances, 2 matching deductions
Result: New structure with 3 allowances, 2 deductions
```

### Comparison Analysis Use Cases:

**1. Grade Progression:**
```json
{
  "structure_ids": [10, 11, 12, 13],  // L1, L2, L3, L4
  "base_salary": 50000
}
```
Shows how components change across career levels

**2. Location Variance:**
```json
{
  "structure_ids": [20, 21, 22],  // US, EU, APAC
  "base_salary": 80000
}
```
Compares regional differences in same role

**3. Department Comparison:**
```json
{
  "structure_ids": [30, 31, 32],  // Engineering, Sales, Operations
  "base_salary": 70000
}
```
Shows inter-department compensation differences

### Decimal Precision:

All monetary calculations use Python's `Decimal` type:
```python
from decimal import Decimal

# Initialization
base_salary = Decimal('50000.00')
percentage = Decimal('20')
amount = (base_salary * percentage) / 100
# Result: Decimal('10000.00')
```

**Benefits:**
- Exact decimal arithmetic
- No floating-point errors
- Financial accuracy
- Proper rounding

### Performance Considerations:

**Optimization Strategies:**
1. Use select_related for foreign keys:
```python
   structures = SalaryStructure.objects.select_related(
       'company', 'salary_grade'
   )
```

2. Prefetch ManyToMany relationships:
```python
   structures = structures.prefetch_related(
       'allowances', 'deductions'
   )
```

3. Calculate breakdowns only when needed
4. Cache structure summaries for dashboard

### Audit Logging:

All operations logged with action-specific details:

**Copy Structure:**
```json
{
  "action": "copy_structure",
  "source_structure_id": 15,
  "new_name": "Copied Structure",
  "target_company_id": 5,
  "copy_allowances": true,
  "copy_deductions": true
}
```

**Compare Structures:**
```json
{
  "action": "compare_structures",
  "structure_ids": [5, 12, 18],
  "custom_base_salary": "75000"
}
```

**Calculate Breakdown:**
```json
{
  "action": "calculate_salary_breakdown"
}
```

### Best Practices:

**Structure Design:**
1. Validate structure before employee assignment
2. Test with different base salaries
3. Ensure net salary always positive
4. Include mandatory components
5. Align base with salary grade

**Component Management:**
1. Use bulk updates for efficiency
2. Validate company compatibility
3. Document component purposes
4. Review calculations regularly

**Analysis:**
1. Compare similar structures periodically
2. Monitor average salaries
3. Identify cost outliers
4. Standardize where possible

**Testing:**
1. Use payslip preview before production
2. Test edge cases (zero allowances, high deductions)
3. Validate across salary ranges
4. Check percentage calculations

### Security Considerations:

**Access Control:**
- Restrict copy operations to HR/Payroll
- Analysis features for management
- Preview requires appropriate permissions
- Validate user's company access

**Data Integrity:**
- Transaction atomicity for all operations
- Validate company compatibility
- Check structure completeness
- Prevent negative net salaries

**Audit Trail:**
- Log all copy operations
- Track bulk updates
- Record comparison queries
- Monitor preview generation

### Error Handling:

**Common Issues:**

1. **Negative Net Salary:**
```json
{
  "validation": {
    "errors": ["Net salary is zero or negative - check deductions"]
  }
}
```
Solution: Reduce deductions or increase allowances

2. **Cross-company Copy Conflict:**
```json
{
  "error": "All allowances must belong to the same company as the structure"
}
```
Solution: Filter compatible components first

3. **Duplicate Structure Name:**
```json
{
  "error": "A salary structure with this name already exists"
}
```
Solution: Use unique name for target company

4. **Invalid Comparison:**
```json
{
  "error": "At least 2 structure IDs are required for comparison"
}
```
Solution: Provide 2+ structure IDs

### Integration Points:

**Employee Salary Management:**
- Structures assigned to employees
- Used in salary history
- Referenced in promotions

**Payroll Processing:**
- Breakdown used for payroll calculation
- Components extracted for payslips
- Net salary for payment processing

**Reporting:**
- Company summaries for dashboards
- Comparison data for analytics
- Validation results for compliance

**Budgeting:**
- Total payroll estimates
- Average salary calculations
- Cost impact analysis

### Future Enhancements:

**Potential Features:**
1. Batch validation of multiple structures
2. Historical comparison (structure changes over time)
3. Template marketplace (industry-standard structures)
4. AI-powered salary recommendations
5. Market benchmarking integration
6. Component usage analytics
7. Structure versioning
8. Approval workflows for structure changes