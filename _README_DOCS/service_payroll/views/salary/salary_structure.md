# Salary Structure ViewSet Documentation

## Overview
Core ViewSet for managing salary structures including CRUD operations, employee assignment, bulk operations, and related data fetching. Handles the main salary structure entity with company and salary grade relationships, and manages employee-structure assignments through EmployeeSalaryStructure model.

---

## Base URL: `api/service_payroll/salary-structures/`

---

### 1. GET /fetch-employees/

**Purpose:** Fetch all employees accessible to the user, optionally filtered by company.

**Required Permissions:** 
- `salary-structures` (view)

**Query Parameters:**
- `company_id`: Company ID (optional - filters employees by company)

**Returns:**
```json
[
  {
    "employee_id": "string",
    "employee_full_name": "string",
    "employee_email": "string",
    "employee_phone": "string",
    "employee_status": "string",
    "employee_company": {
      "id": "integer",
      "name": "string"
    },
    "employee_working_location": {
      "id": "integer",
      "name": "string"
    },
    "employee_department": {
      "id": "integer",
      "name": "string"
    },
    "employee_designation": {
      "id": "integer",
      "title": "string"
    },
    "employee_joining_date": "date",
    "employee_termination_date": "date or null"
  }
]
```

**Filtering:**
- Results filtered by user's accessible companies and locations
- If company_id provided, further filters by that company
- Ordered by employee_id

**Error Responses:**
- `500 INTERNAL_SERVER_ERROR`: Failed to fetch employees

**Notes:**
- Uses EmployeeBasicInformationSerializer
- Select_related optimization for company and location
- Useful for populating employee selection dropdowns
- Logs read action for audit

---

### 2. GET /fetch-all/

**Purpose:** Fetch all salary structures accessible to the user.

**Required Permissions:** 
- `salary-allowance-deduction` OR `salary-structures` OR `employee-salary-management` OR `salary-increment-approval` (view)

**Query Parameters:** None

**Returns:**
```json
[
  {
    "id": "integer",
    "company": {
      "id": "integer",
      "name": "string"
    },
    "structure_name": "string",
    "salary_grade": {
      "id": "integer",
      "grade_name": "string",
      "grade_code": "string"
    },
    "base_salary": "decimal",
    "is_active": "boolean",
    "description": "string",
    "created_at": "datetime",
    "updated_at": "datetime"
  }
]
```

**Error Responses:**
- `500 INTERNAL_SERVER_ERROR`: Failed to fetch salary structures

**Notes:**
- Results filtered by user's accessible companies
- Uses select_related for company and salary_grade optimization
- Multiple permission options for flexibility across modules
- Uses SalaryStructureSerializer (basic fields)

---

### 3. GET /<int:pk>/fetch-salary-structure/

**Purpose:** Fetch detailed information for a single salary structure including allowances and deductions.

**Required Permissions:** 
- `salary-allowance-deduction` OR `salary-structures` (view)

**URL Parameters:**
- `pk`: Salary Structure ID (integer)

**Returns:**
```json
{
  "id": "integer",
  "company": {
    "id": "integer",
    "name": "string"
  },
  "structure_name": "string",
  "salary_grade": {
    "id": "integer",
    "grade_name": "string",
    "grade_code": "string",
    "min_salary": "decimal",
    "max_salary": "decimal"
  },
  "base_salary": "decimal",
  "is_active": "boolean",
  "description": "string",
  "allowances": [
    {
      "id": "integer",
      "allowance_name": "string",
      "allowance_code": "string",
      "calculation_type": "string",
      "default_amount": "decimal",
      "is_taxable": "boolean",
      "is_mandatory": "boolean"
    }
  ],
  "deductions": [
    {
      "id": "integer",
      "deduction_name": "string",
      "deduction_code": "string",
      "calculation_type": "string",
      "category": "string",
      "default_amount": "decimal",
      "max_deduction_amount": "decimal"
    }
  ],
  "created_at": "datetime",
  "updated_at": "datetime"
}
```

**Error Responses:**
- `404 NOT_FOUND`: Salary structure not found

**Notes:**
- Uses SalaryStructureDetailSerializer (includes M2M relationships)
- Provides complete structure information
- Useful for detail/edit pages

---

### 4. POST /create/

**Purpose:** Create a new salary structure.

**Required Permissions:** 
- `salary-structures` (create)

**Body (application/json):**
```json
{
  "company": "integer (company ID, required)",
  "structure_name": "string (required, max 200 chars)",
  "salary_grade": "integer (salary grade ID, optional)",
  "base_salary": "decimal (required, positive)",
  "is_active": "boolean (optional, default: true)",
  "description": "string (optional)"
}
```

**Returns:**
```json
{
  "id": "integer",
  "company": {
    "id": "integer",
    "name": "string"
  },
  "structure_name": "string",
  "salary_grade": "object or null",
  "base_salary": "decimal",
  "is_active": "boolean",
  "description": "string",
  "created_at": "datetime",
  "updated_at": "datetime"
}
```

**Validation:**
- Company must exist
- structure_name is required and must be unique within company
- base_salary must be positive
- If salary_grade provided, must exist and belong to same company
- If salary_grade provided, base_salary should be within grade's min/max range

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors (missing fields, invalid values, duplicate name)
- `500 INTERNAL_SERVER_ERROR`: Creation failed

**Notes:**
- Transaction is atomic
- Logs creation action for audit
- Allowances and deductions added separately after creation
- Structure created with base configuration only

---

### 5. PUT /<int:pk>/update/

**Purpose:** Update an existing salary structure.

**Required Permissions:** 
- `salary-structures` (update)

**URL Parameters:**
- `pk`: Salary Structure ID (integer)

**Body (application/json):**
All fields from create endpoint (all required for PUT)

**Returns:**
Updated salary structure object (same structure as create response)

**Validation:**
Same validation rules as create endpoint

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors
- `404 NOT_FOUND`: Salary structure not found

**Notes:**
- Transaction is atomic
- Tracks changes for audit log (old vs new values)
- Full update - all fields must be provided
- Does not modify allowances/deductions (use separate endpoints)

---

### 6. DELETE /<int:pk>/delete/

**Purpose:** Delete a salary structure.

**Required Permissions:** 
- `salary-structures` (delete)

**URL Parameters:**
- `pk`: Salary Structure ID (integer)

**Returns:**
- `204 NO_CONTENT`: Successfully deleted

**Error Responses:**
- `404 NOT_FOUND`: Salary structure not found
- `500 INTERNAL_SERVER_ERROR`: Deletion failed (possibly due to foreign key constraints)

**Constraints:**
- Cannot delete if assigned to active employees
- Cannot delete if referenced in payroll records
- M2M relationships (allowances, deductions) automatically cleared

**Notes:**
- Transaction is atomic
- Logs deletion with structure data before removing
- **Warning:** Permanent deletion - consider deactivating instead
- Check for employee assignments before deletion

---

### 7. GET /get-related-data/

**Purpose:** Get reference data needed for salary structure creation/editing (companies and salary grades).

**Required Permissions:** 
- `salary-structures` (view)

**Query Parameters:** None

**Returns:**
```json
{
  "companies": [
    {
      "id": "integer",
      "name": "string",
      "code": "string",
      "status": "string"
    }
  ],
  "salary_grades": [
    {
      "id": "integer",
      "company": {
        "id": "integer",
        "name": "string"
      },
      "grade_name": "string",
      "grade_code": "string",
      "min_salary": "decimal",
      "max_salary": "decimal",
      "is_active": "boolean"
    }
  ]
}
```

**Filtering:**
- Companies: Only ACTIVE companies accessible to user
- Salary Grades: Only active grades (is_active=True)

**Error Responses:**
- `500 INTERNAL_SERVER_ERROR`: Failed to fetch related data

**Use Cases:**
1. **Form Initialization:** Populate company and grade dropdowns
2. **Validation:** Client-side validation of selections
3. **UI Enhancement:** Show available options

**Notes:**
- Filtered by user's accessible companies
- Used during structure creation/editing UI
- Returns minimal required data for form dropdowns

---

### 8. GET /<int:pk>/get-employees/

**Purpose:** Get all employees currently assigned to a specific salary structure.

**Required Permissions:** 
- `salary-structures` (view)

**URL Parameters:**
- `pk`: Salary Structure ID (integer)

**Returns:**
```json
{
  "salary_structure": {
    "id": "integer",
    "structure_name": "string",
    "company": "string (company name)"
  },
  "total_employees": "integer",
  "employees": [
    {
      "assignment_id": "integer (EmployeeSalaryStructure ID)",
      "employee_id": "string",
      "full_name": "string",
      "department": "string or null",
      "status": "string (employee status)",
      "effective_from": "date",
      "effective_to": "date or null",
      "salary_amount": "string (decimal)"
    }
  ]
}
```

**Filtering:**
- Only active assignments (is_active=True)
- Ordered by employee information

**Error Responses:**
- `404 NOT_FOUND`: Salary structure not found

**Notes:**
- Uses select_related for optimization
- Shows current assignments only
- Includes assignment dates for tracking
- salary_amount is the effective salary (custom_base_salary or structure base_salary)
- Useful for structure management and review

---

### 9. POST /bulk-assign-employees/

**Purpose:** Assign a salary structure to multiple employees simultaneously with optional custom salary values.

**Required Permissions:** 
- `salary-structures` (assign)

**Body (application/json):**
```json
{
  "employee_ids": ["EMP001", "EMP002", "EMP003"],
  "salary_structure_id": "integer (required)",
  "effective_from": "string (YYYY-MM-DD, required)",
  "custom_base_salary": "decimal (optional - overrides structure base_salary)",
  "custom_hourly_rate": "decimal (optional - custom hourly rate)"
}
```

**Returns:**
```json
{
  "message": "Successfully assigned [structure_name] to [count] employees",
  "assigned_employees": [
    {
      "employee_id": "string",
      "name": "string",
      "salary_structure": "string (structure_name)",
      "effective_from": "string (date)",
      "salary_amount": "string (decimal)"
    }
  ]
}
```

**Status Code:** `201 CREATED`

**Behavior:**
1. **Deletes ALL existing salary structure assignments** for each employee
2. Creates new assignment with provided structure
3. Sets effective_from date
4. Applies custom salary values if provided
5. Skips employees from different company than structure

**Custom Salary Handling:**
- `custom_base_salary`: If provided, overrides structure's base_salary
- `custom_hourly_rate`: If provided, sets custom hourly rate
- Both values cleaned (handles null, empty string, 'null', 'undefined')
- Invalid values silently ignored (converted to None)

**Validation:**
- employee_ids, salary_structure_id, and effective_from required
- All employee IDs must exist
- effective_from must be valid date (YYYY-MM-DD format)
- Structure and employees must belong to same company

**Error Responses:**
- `400 BAD_REQUEST`: Missing parameters, invalid date format, or operation failed
- `404 NOT_FOUND`: Structure or some employees not found

**Important Notes:**
- **⚠️ CRITICAL:** Deletes ALL existing assignments before creating new one
- Transaction is atomic (all or nothing)
- Bypasses EmployeeSalaryStructure custom save/clean validation using `models.Model.save()`
- Only assigns to employees in same company as structure
- Logs all assignments in single audit entry

**Use Cases:**
1. **Initial Structure Assignment:** Assign structure to new hires
2. **Structure Migration:** Move employees to new structure
3. **Bulk Salary Updates:** Apply new structure with custom amounts
4. **Restructuring:** Replace old assignments with new ones

---

### 10. POST /bulk-remove-employees/

**Purpose:** Remove multiple employees from their salary structure assignments (deactivate or delete).

**Required Permissions:** 
- `salary-structures` (delete)

**Body (application/json):**
```json
{
  "assignment_ids": [15, 23, 42, 58],
  "effective_to": "string (YYYY-MM-DD, optional)"
}
```

**Returns:**
```json
{
  "message": "Successfully removed [count] employees from salary structures",
  "removed_employees": [
    {
      "employee_id": "string",
      "name": "string",
      "salary_structure": "string (structure_name)",
      "action": "string (deactivated or deleted)"
    }
  ]
}
```

**Status Code:** `200 OK`

**Behavior:**

**With effective_to (Soft Delete):**
1. Sets assignment.effective_to to provided date
2. Sets assignment.is_active to False
3. Preserves assignment record for history
4. Skips if effective_to < effective_from

**Without effective_to (Hard Delete):**
1. Permanently deletes assignment records
2. No historical record preserved

**Validation:**
- assignment_ids required (array of EmployeeSalaryStructure IDs)
- All assignment IDs must exist and be active
- effective_to must be valid date if provided (YYYY-MM-DD format)
- effective_to cannot be before effective_from

**Error Responses:**
- `400 BAD_REQUEST`: 
  - Missing assignment_ids
  - Invalid date format
  - Operation failed
- `404 NOT_FOUND`: Some assignments not found or already inactive

**Action Types:**
- `"deactivated"`: effective_to provided (soft delete)
- `"deleted"`: effective_to not provided (hard delete)

**Notes:**
- Transaction is atomic
- Logs action as DELETE (hard) or UPDATE (soft)
- Recommended to use soft delete (with effective_to) for audit trail
- Hard delete should be used cautiously

**Example - Soft Delete:**
```json
{
  "assignment_ids": [15, 23, 42],
  "effective_to": "2025-12-31"
}
```

**Example - Hard Delete:**
```json
{
  "assignment_ids": [15, 23, 42]
}
```

---

## Additional Notes

### Salary Structure Model:
```python
class SalaryStructure(models.Model):
    company = ForeignKey(Company, on_delete=CASCADE)
    structure_name = CharField(max_length=200, unique_together_with='company')
    salary_grade = ForeignKey(SalaryGrade, null=True, on_delete=SET_NULL)
    base_salary = DecimalField(max_digits=15, decimal_places=2)
    
    # M2M relationships
    allowances = ManyToManyField(AllowanceType)
    deductions = ManyToManyField(DeductionType)
    
    is_active = BooleanField(default=True)
    description = TextField(blank=True, null=True)
    
    created_at = DateTimeField(auto_now_add=True)
    updated_at = DateTimeField(auto_now=True)
```

### EmployeeSalaryStructure Model:
```python
class EmployeeSalaryStructure(models.Model):
    employee = ForeignKey(EmployeeBasicInformation, on_delete=CASCADE)
    salary_structure = ForeignKey(SalaryStructure, on_delete=CASCADE)
    
    effective_from = DateField()
    effective_to = DateField(null=True, blank=True)
    
    custom_base_salary = DecimalField(max_digits=15, decimal_places=2, null=True)
    custom_hourly_rate = DecimalField(max_digits=10, decimal_places=2, null=True)
    
    is_active = BooleanField(default=True)
    
    @property
    def salary_amount(self):
        """Returns custom_base_salary if set, otherwise structure's base_salary"""
        return self.custom_base_salary or self.salary_structure.base_salary
```

### Employee Assignment Logic:

**Salary Amount Calculation:**
```python
# Priority order
if assignment.custom_base_salary:
    salary = assignment.custom_base_salary
else:
    salary = assignment.salary_structure.base_salary
```

**Assignment Rules:**
1. Employee can have only ONE active assignment at a time
2. Employee and structure must belong to same company
3. effective_from is mandatory
4. effective_to is optional (null means current/ongoing)

### Bulk Assignment Strategy:

**Complete Replacement:**
```python
# Deletes ALL existing assignments
EmployeeSalaryStructure.objects.filter(employee=employee).delete()

# Creates new assignment
assignment = EmployeeSalaryStructure(
    employee=employee,
    salary_structure=new_structure,
    effective_from=date,
    is_active=True
)
assignment.save()
```

**Why Complete Replacement:**
- Ensures clean state
- Prevents multiple active assignments
- Simplifies assignment history
- Avoids complex conflict resolution

### Custom Salary Handling:

**Input Cleaning:**
```python
# Values to treat as null
null_values = [None, '', 'null', 'undefined']

# Cleaning logic
if custom_base_salary not in null_values:
    cleaned_value = Decimal(str(custom_base_salary))
else:
    cleaned_value = None
```

**Use Cases:**
1. **Individual Negotiation:** Employee-specific salary
2. **Market Adjustment:** Custom amount without changing structure
3. **Temporary Increase:** Special allowance period
4. **Probation Period:** Lower salary until confirmation

### Validation Bypass:

**Normal Save (with validation):**
```python
assignment.save()  # Calls custom clean() and validation
```

**Bypass Save (no validation):**
```python
models.Model.save(assignment)  # Skips custom validation
```

**Why Bypass in Bulk Assign:**
- Performance optimization
- Bulk operations pre-validated
- Avoids complex validation scenarios
- Trust in bulk operation logic

### Assignment History:

**Tracking Changes:**
```python
# Current assignment
{
  "effective_from": "2024-01-01",
  "effective_to": null,
  "is_active": true
}

# After removal with effective_to
{
  "effective_from": "2024-01-01",
  "effective_to": "2024-12-31",
  "is_active": false
}

# Historical record preserved
```

**Benefits:**
- Audit trail maintained
- Salary history available
- Reporting on past assignments
- Compliance documentation

### Company Isolation:

**Validation:**
```python
if salary_structure.company != employee.employee_company:
    # Skip this employee
    continue
```

**Security:**
- Prevents cross-company assignments
- Maintains data isolation
- Multi-tenant safety
- Configuration integrity

### Best Practices:

**Structure Creation:**
1. Create structure with basic info
2. Add allowances via allowance management endpoints
3. Add deductions via deduction management endpoints
4. Validate structure completeness
5. Assign to employees

**Employee Assignment:**
1. Use bulk assign for multiple employees
2. Provide custom_base_salary for individual cases
3. Set effective_from to start date
4. Review assignments after bulk operation

**Structure Removal:**
1. Check for active assignments first
2. Remove employee assignments before deleting structure
3. Use soft delete (deactivate) instead of hard delete
4. Document reason for removal

**Salary Changes:**
1. For structure-wide changes: Update structure
2. For individual changes: Use custom_base_salary
3. For grade changes: Create new assignment with different structure
4. Always set effective_from for tracking

### Integration Points:

**Payroll Processing:**
- Employee salary fetched from active assignment
- custom_base_salary takes precedence
- Allowances/deductions from structure applied
- Calculation uses salary_amount property

**Employee Management:**
- Structure assigned during onboarding
- Changes tracked in assignment history
- Termination updates effective_to
- Promotions create new assignments

**Reporting:**
- Current structure per employee
- Salary distribution by structure
- Structure utilization metrics
- Historical assignment reports

### Performance Optimization:

**Queryset Optimization:**
```python
# Fetch structures with related data
structures = SalaryStructure.objects.select_related(
    'company', 'salary_grade'
).prefetch_related(
    'allowances', 'deductions'
)

# Fetch assignments with employee data
assignments = EmployeeSalaryStructure.objects.select_related(
    'employee',
    'employee__employee_department',
    'employee__employee_company',
    'salary_structure'
)
```

**Bulk Operations:**
- Use bulk_assign for multiple employees
- Single transaction for atomicity
- Reduces API calls
- Improved performance

### Error Handling:

**Common Errors:**

1. **Company Mismatch:**
```json
{
  "error": "Employee must belong to same company as structure"
}
```

2. **Invalid Date:**
```json
{
  "error": "Invalid date format. Use YYYY-MM-DD"
}
```

3. **Missing Employees:**
```json
{
  "error": "Some employees were not found"
}
```

4. **Inactive Assignments:**
```json
{
  "error": "Some assignments were not found or already inactive"
}
```

### Audit Trail:

**Assignment Logging:**
```json
{
  "action": "CREATE",
  "model_name": "EmployeeSalaryStructure",
  "record_id": "Multiple",
  "changes": {
    "assigned_employees": [
      {
        "employee_id": "EMP001",
        "name": "John Doe",
        "salary_structure": "Senior Engineer",
        "effective_from": "2025-01-01",
        "salary_amount": "75000.00"
      }
    ]
  }
}
```

**Removal Logging:**
```json
{
  "action": "DELETE",
  "model_name": "EmployeeSalaryStructure",
  "record_id": "Multiple",
  "changes": {
    "removed_employees": [
      {
        "employee_id": "EMP001",
        "name": "John Doe",
        "salary_structure": "Senior Engineer",
        "action": "deactivated"
      }
    ]
  }
}
```

### Migration Scenarios:

**Scenario 1 - Grade Promotion:**
```javascript
// Remove from old structure (with end date)
POST /bulk-remove-employees/
{
  "assignment_ids": [42],
  "effective_to": "2025-06-30"
}

// Assign to new structure (from next day)
POST /bulk-assign-employees/
{
  "employee_ids": ["EMP001"],
  "salary_structure_id": 15,
  "effective_from": "2025-07-01"
}
```

**Scenario 2 - Structure Redesign:**
```javascript
// Get current employees
GET /<old_structure_id>/get-employees/

// Bulk reassign to new structure
POST /bulk-assign-employees/
{
  "employee_ids": [...all_employee_ids],
  "salary_structure_id": new_structure_id,
  "effective_from": "2025-01-01"
}
```

**Scenario 3 - Salary Adjustment:**
```javascript
// Reassign with custom salary
POST /bulk-assign-employees/
{
  "employee_ids": ["EMP001"],
  "salary_structure_id": 10,
  "effective_from": "2025-01-01",
  "custom_base_salary": 82000
}
```