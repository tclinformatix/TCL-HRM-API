# Salary Grade ViewSet Documentation

## Overview
ViewSet for managing salary grades (compensation levels) in the payroll system. Handles company-specific salary grade structures including grade definitions, salary ranges, status management, cloning, and statistics. Salary grades are used to standardize compensation levels across organizations.

---

## Base URL: `api/service_payroll/salary-grades/`

---

### 1. GET /fetch-all/

**Purpose:** Fetch all salary grades accessible to the user.

**Required Permissions:** 
- `salary-grades` (view)

**Query Parameters:** None

**Returns:**
```json
[
  {
    "id": "integer",
    "company_pk": "integer",
    "company_name": "string",
    "grade_name": "string",
    "grade_code": "string",
    "min_salary": "decimal",
    "max_salary": "decimal",
    "salary_range": "string (formatted: min - max)",
    "description": "string",
    "is_active": "boolean",
    "created_at": "datetime",
    "updated_at": "datetime"
  }
]
```

**Error Responses:**
- `500 INTERNAL_SERVER_ERROR`: Failed to fetch salary grades

**Notes:**
- Results filtered by user's accessible companies
- Includes select_related optimization for company
- Returns custom formatted data with salary_range field
- All grades returned regardless of active status

---

### 2. GET /<int:pk>/fetch-salary-grade/

**Purpose:** Fetch detailed information for a single salary grade.

**Required Permissions:** 
- `restricted` (view)

**URL Parameters:**
- `pk`: Salary Grade ID (integer)

**Returns:**
```json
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
  "description": "string",
  "is_active": "boolean",
  "created_at": "datetime",
  "updated_at": "datetime"
}
```

**Error Responses:**
- `404 NOT_FOUND`: Salary grade not found

**Notes:**
- Returns full salary grade details using serializer
- Includes related company information

---

### 3. GET /fetch-by-company/

**Purpose:** Fetch all salary grades for a specific company.

**Required Permissions:** 
- `restricted` (view)

**Query Parameters:**
- `company_id`: Company ID (required)

**Returns:**
```json
[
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
    "description": "string",
    "is_active": "boolean",
    "created_at": "datetime",
    "updated_at": "datetime"
  }
]
```

**Error Responses:**
- `400 BAD_REQUEST`: company_id parameter required
- `500 INTERNAL_SERVER_ERROR`: Failed to fetch salary grades

**Notes:**
- Filters grades by company_id
- Uses SalaryGradeListSerializer for consistent format
- Includes select_related optimization

---

### 4. GET /fetch-active-grades/

**Purpose:** Fetch only active salary grades, optionally filtered by company.

**Required Permissions:** 
- `restricted` (view)

**Query Parameters:**
- `company_id`: Company ID (optional)

**Returns:**
Array of salary grade objects (same structure as fetch_by_company)

**Error Responses:**
- `500 INTERNAL_SERVER_ERROR`: Failed to fetch active grades

**Notes:**
- Filters grades where is_active = True
- If company_id provided, additionally filters by company
- Useful for dropdown/selection lists in UI
- Excludes inactive/archived grades

---

### 5. GET /fetch-by-salary-range/

**Purpose:** Fetch salary grades within specified salary range boundaries.

**Required Permissions:** 
- `restricted` (view)

**Query Parameters:**
- `company_id`: Company ID (optional)
- `min_salary`: Minimum salary threshold (optional, decimal)
- `max_salary`: Maximum salary threshold (optional, decimal)

**Returns:**
Array of salary grade objects (same structure as fetch_by_company)

**Filtering Logic:**
- If `min_salary` provided: Returns grades where grade.min_salary >= min_salary
- If `max_salary` provided: Returns grades where grade.max_salary <= max_salary
- Both can be combined for range filtering

**Error Responses:**
- `400 BAD_REQUEST`: Invalid min_salary or max_salary value (not numeric)
- `500 INTERNAL_SERVER_ERROR`: Failed to fetch salary grades

**Notes:**
- Converts string parameters to float for comparison
- Validates numeric format before filtering
- Useful for finding grades within budget constraints

---

### 6. POST /create/

**Purpose:** Create a new salary grade.

**Required Permissions:** 
- `salary-grades` (create)

**Body (application/json):**
```json
{
  "company": "integer (company ID, required)",
  "grade_name": "string (required)",
  "grade_code": "string (required, unique per company)",
  "min_salary": "decimal (required, positive)",
  "max_salary": "decimal (required, must be >= min_salary)",
  "description": "string (optional)",
  "is_active": "boolean (optional, default: true)"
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
  "grade_name": "string",
  "grade_code": "string",
  "min_salary": "decimal",
  "max_salary": "decimal",
  "description": "string",
  "is_active": "boolean",
  "created_at": "datetime",
  "updated_at": "datetime"
}
```

**Validation:**
- Company must exist
- grade_code must be unique within company
- grade_name is required
- min_salary > 0
- max_salary >= min_salary
- All salary values must be positive decimals

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors (duplicate grade_code, invalid salary range, etc.)
- `500 INTERNAL_SERVER_ERROR`: Creation failed

**Notes:**
- Transaction is atomic
- Logs creation action for audit
- grade_code typically follows company naming convention (e.g., "G1", "L5", "M3")

---

### 7. PUT /<int:pk>/update/

**Purpose:** Update an existing salary grade (full update).

**Required Permissions:** 
- `salary-grades` (update)

**URL Parameters:**
- `pk`: Salary Grade ID (integer)

**Body (application/json):**
All fields required (same as create endpoint)

**Returns:**
Updated salary grade object (same structure as create response)

**Validation:**
Same validation rules as create endpoint

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors
- `404 NOT_FOUND`: Salary grade not found

**Notes:**
- Transaction is atomic
- Tracks changes for audit log (old vs new values)
- Full update - all fields must be provided
- Cannot change to duplicate grade_code within same company

---

### 8. PATCH /<int:pk>/partial-update/

**Purpose:** Partially update a salary grade (update specific fields only).

**Required Permissions:** 
- `restricted` (view)

**URL Parameters:**
- `pk`: Salary Grade ID (integer)

**Body (application/json):**
Any subset of salary grade fields (all optional)

**Example:**
```json
{
  "is_active": false
}
```

or
```json
{
  "min_salary": 50000,
  "max_salary": 75000,
  "description": "Updated salary range for market adjustment"
}
```

**Returns:**
Updated salary grade object

**Validation:**
Same validation rules apply to provided fields

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors on provided fields
- `404 NOT_FOUND`: Salary grade not found

**Notes:**
- Transaction is atomic
- Tracks only changed fields for audit log
- More flexible than PUT for targeted updates
- Validates salary range if either min_salary or max_salary updated

---

### 9. DELETE /<int:pk>/delete/

**Purpose:** Delete a salary grade.

**Required Permissions:** 
- `salary-grades` (delete)

**URL Parameters:**
- `pk`: Salary Grade ID (integer)

**Returns:**
```json
{
  "message": "Salary grade deleted successfully"
}
```

**Status Code:** `204 NO_CONTENT`

**Error Responses:**
- `404 NOT_FOUND`: Salary grade not found
- `500 INTERNAL_SERVER_ERROR`: Deletion failed (possibly due to foreign key constraints)

**Notes:**
- Transaction is atomic
- Logs deletion with grade data before removing
- **Warning:** Permanent deletion - may fail if grade is referenced by:
  - Employee salary structures
  - Salary structure templates
  - Historical payroll records
- Consider using toggle_status instead for soft deletion

---

### 10. POST /<int:pk>/toggle-status/

**Purpose:** Toggle the active/inactive status of a salary grade.

**Required Permissions:** 
- `salary-grades` (update)

**URL Parameters:**
- `pk`: Salary Grade ID (integer)

**Body:** None required

**Returns:**
```json
{
  "id": "integer",
  "company": "object",
  "grade_name": "string",
  "grade_code": "string",
  "min_salary": "decimal",
  "max_salary": "decimal",
  "description": "string",
  "is_active": "boolean (toggled value)",
  "created_at": "datetime",
  "updated_at": "datetime"
}
```

**Behavior:**
- If is_active = True, changes to False
- If is_active = False, changes to True

**Error Responses:**
- `404 NOT_FOUND`: Salary grade not found

**Notes:**
- Transaction is atomic
- Tracks status change for audit log
- Soft deletion alternative - preserves data
- Inactive grades typically hidden from active selection lists
- Does not affect existing employee assignments

---

### 11. POST /bulk-status-update/

**Purpose:** Update the active status of multiple salary grades simultaneously.

**Required Permissions:** 
- `salary-grades` (update)

**Body (application/json):**
```json
{
  "grade_ids": [1, 2, 3, 5, 8],
  "is_active": true
}
```

**Fields:**
- `grade_ids`: Array of salary grade IDs (required)
- `is_active`: Boolean status to set (required)

**Returns:**
```json
{
  "message": "Updated 5 salary grades",
  "updated_grades": [
    {
      "id": "integer",
      "company": "object",
      "grade_name": "string",
      "grade_code": "string",
      "min_salary": "decimal",
      "max_salary": "decimal",
      "is_active": "boolean (updated value)",
      "description": "string",
      "created_at": "datetime",
      "updated_at": "datetime"
    }
  ]
}
```

**Validation:**
- grade_ids array cannot be empty
- is_active must be boolean (true/false)
- All grade_ids must exist

**Error Responses:**
- `400 BAD_REQUEST`: grade_ids list required, or is_active status required
- `404 NOT_FOUND`: One or more grade IDs not found (with specific ID in error)
- `500 INTERNAL_SERVER_ERROR`: Bulk update failed

**Notes:**
- Transaction is atomic (all or nothing)
- Each grade update logged individually for audit
- If any grade_id invalid, entire operation rolls back
- Useful for:
  - Deactivating outdated grade structures
  - Activating new grade system
  - Bulk archive operations

---

### 12. GET /grade-statistics/

**Purpose:** Get aggregate statistics for salary grades within a company.

**Required Permissions:** 
- `salary-grades` (view)

**Query Parameters:**
- `company_id`: Company ID (required)

**Returns:**
```json
{
  "total_grades": "integer",
  "active_grades": "integer",
  "inactive_grades": "integer",
  "min_salary_range": {
    "min_salary": "decimal (lowest min_salary across all grades)",
    "max_salary": "decimal (highest max_salary across all grades)"
  }
}
```

**Example Response:**
```json
{
  "total_grades": 8,
  "active_grades": 6,
  "inactive_grades": 2,
  "min_salary_range": {
    "min_salary": 30000.00,
    "max_salary": 150000.00
  }
}
```

**Error Responses:**
- `400 BAD_REQUEST`: company_id parameter required
- `500 INTERNAL_SERVER_ERROR`: Failed to fetch statistics

**Notes:**
- Uses Django aggregation (Min, Max) for efficient calculation
- min_salary_range shows overall compensation range across all grades
- Useful for:
  - Dashboard widgets
  - Compensation planning
  - Budget analysis
  - HR reporting

---

### 13. POST /clone-grade/

**Purpose:** Clone/duplicate a salary grade to another company or within the same company.

**Required Permissions:** 
- `salary-grades` (create)

**Body (application/json):**
```json
{
  "source_grade_id": "integer (required)",
  "target_company_id": "integer (required)",
  "new_grade_code": "string (required, must be unique in target company)",
  "new_grade_name": "string (optional - defaults to source grade name)"
}
```

**Returns:**
```json
{
  "id": "integer (new grade ID)",
  "company": {
    "id": "integer (target company)",
    "name": "string"
  },
  "grade_name": "string",
  "grade_code": "string (new_grade_code)",
  "min_salary": "decimal (copied from source)",
  "max_salary": "decimal (copied from source)",
  "description": "string (copied from source)",
  "is_active": "boolean (copied from source)",
  "created_at": "datetime",
  "updated_at": "datetime"
}
```

**Fields Cloned:**
- grade_name (or use new_grade_name if provided)
- min_salary
- max_salary
- description
- is_active

**Fields Not Cloned:**
- id (new ID generated)
- company (set to target_company_id)
- grade_code (set to new_grade_code)
- created_at (new timestamp)
- updated_at (new timestamp)

**Validation:**
- source_grade_id must exist
- target_company_id must exist
- new_grade_code is required
- new_grade_code must not exist in target company

**Error Responses:**
- `400 BAD_REQUEST`: Missing required parameters, or duplicate grade_code in target company
- `404 NOT_FOUND`: Source grade or target company not found
- `500 INTERNAL_SERVER_ERROR`: Clone operation failed

**Use Cases:**
1. **Multi-company deployment:** Clone standard grade structure to new company
2. **Grade restructuring:** Create modified version of existing grade within same company
3. **Subsidiary setup:** Copy parent company grades to subsidiary
4. **Standardization:** Replicate proven grade structure across organization

**Notes:**
- Transaction is atomic
- Logs creation with special 'CLONE' action identifier
- Audit log includes source and target company information
- Does not clone associated:
  - Employee assignments
  - Salary structures using the grade
  - Historical data

---

### 14. GET /search-grades/

**Purpose:** Search salary grades by grade name or grade code using case-insensitive partial matching.

**Required Permissions:** 
- `restricted` (view)

**Query Parameters:**
- `search`: Search term (required, searches in both grade_name and grade_code)
- `company_id`: Company ID (optional - filters results to specific company)

**Returns:**
Array of salary grade objects matching search criteria

**Search Logic:**
- Searches in `grade_name` field (case-insensitive, partial match)
- Searches in `grade_code` field (case-insensitive, partial match)
- Returns results matching either field (OR logic)

**Examples:**

Search for "senior":
```
GET /search-grades/?search=senior
```
Returns grades with names like "Senior Engineer", "Senior Manager", etc.

Search for "L" in specific company:
```
GET /search-grades/?search=L&company_id=5
```
Returns grades with codes like "L1", "L2", "L3" in company 5

**Error Responses:**
- `400 BAD_REQUEST`: search parameter required
- `500 INTERNAL_SERVER_ERROR`: Search failed

**Notes:**
- Uses Django Q objects for OR logic
- Case-insensitive search (icontains)
- Partial matching supported (e.g., "eng" matches "Engineer")
- Useful for:
  - Autocomplete/typeahead features
  - Grade lookup during salary structure creation
  - Quick filtering in UI

---

## Additional Notes

### Salary Grade Model Structure:
```python
class SalaryGrade(models.Model):
    company = ForeignKey(Company)
    grade_name = CharField(max_length=100)
    grade_code = CharField(max_length=50, unique_together_with='company')
    min_salary = DecimalField(max_digits=15, decimal_places=2)
    max_salary = DecimalField(max_digits=15, decimal_places=2)
    description = TextField(optional)
    is_active = BooleanField(default=True)
    created_at = DateTimeField(auto_now_add=True)
    updated_at = DateTimeField(auto_now=True)
```

### Grade Naming Conventions:

**Common Patterns:**
- **Level-based:** L1, L2, L3, L4, L5 (typical in tech companies)
- **Grade-based:** G1, G2, G3, G4 (government/public sector)
- **Band-based:** A, B, C, D, E (consulting firms)
- **Title-based:** Junior, Mid, Senior, Principal, Director
- **Numeric:** 1, 2, 3, 4, 5, 6, 7

**Best Practices:**
- Keep codes short (2-5 characters)
- Use consistent pattern across company
- Make codes sortable (use numbers or alphabetical)
- Avoid special characters

### Salary Range Design:

**Key Principles:**
1. **Non-overlapping ranges** (optional but recommended):
   - Grade A: 30k-50k
   - Grade B: 50k-70k
   - Grade C: 70k-100k

2. **Overlapping ranges** (allows flexibility):
   - Grade A: 30k-60k
   - Grade B: 50k-80k
   - Grade C: 70k-110k

3. **Range spread:**
   - Narrow: 20-30% spread (entry-level)
   - Medium: 40-60% spread (mid-level)
   - Wide: 70-100% spread (senior/executive)

**Formula:**
```
Range Spread = ((max_salary - min_salary) / min_salary) × 100
```

### Integration with Other Modules:

**Salary Structure:**
- Salary grades linked to salary structures
- Structure defines base_salary within grade's min/max range
- Validates salary against grade boundaries

**Employee Management:**
- Employee's salary structure references salary grade
- Grade determines compensation band
- Used for promotion and salary review workflows

**Compensation Planning:**
- Grades used for budget allocation
- Market analysis by grade level
- Salary benchmarking within grade ranges

### Validation Rules:

**Create/Update Validations:**
```python
# Grade code uniqueness within company
unique_together = ('company', 'grade_code')

# Salary range validation
if max_salary < min_salary:
    raise ValidationError("max_salary must be >= min_salary")

if min_salary <= 0:
    raise ValidationError("min_salary must be positive")

# Grade code format (example)
if not re.match(r'^[A-Z0-9]{1,10}$', grade_code):
    raise ValidationError("Invalid grade code format")
```

### Status Management:

**Active vs Inactive:**
- **Active (is_active=True):**
  - Appears in selection lists
  - Can be assigned to new employees
  - Used in salary structure creation
  - Included in standard reports

- **Inactive (is_active=False):**
  - Hidden from selection lists
  - Cannot be assigned to new employees
  - Existing assignments remain valid
  - Preserved for historical data
  - Can be reactivated if needed

**When to Deactivate:**
- Grade structure reorganization
- Outdated compensation levels
- Company policy changes
- Mergers/acquisitions
- Temporary suspension

### Cloning Use Cases:

**Scenario 1 - New Subsidiary:**
```json
{
  "source_grade_id": 5,
  "target_company_id": 12,
  "new_grade_code": "L3",
  "new_grade_name": "Level 3 Engineer"
}
```

**Scenario 2 - Grade Restructure:**
```json
{
  "source_grade_id": 3,
  "target_company_id": 3,
  "new_grade_code": "G3-NEW",
  "new_grade_name": "Grade 3 (2025 Structure)"
}
```

**Scenario 3 - Regional Adaptation:**
```json
{
  "source_grade_id": 8,
  "target_company_id": 15,
  "new_grade_code": "R-M3",
  "new_grade_name": "Regional Manager Level 3"
}
```

### Reporting and Analytics:

**Common Reports:**
1. **Grade Distribution:**
   - Employee count per grade
   - Average salary per grade
   - Vacancy rate by grade

2. **Compensation Analysis:**
   - Salary spread within grades
   - Compa-ratio (actual salary / midpoint)
   - Range penetration

3. **Budget Planning:**
   - Total compensation by grade
   - Projected costs for new hires
   - Promotion budget requirements

### Best Practices:

**Grade Design:**
- Keep number of grades manageable (5-10 typically)
- Ensure clear differentiation between levels
- Document responsibilities for each grade
- Review and update ranges annually

**Salary Ranges:**
- Base on market data
- Consider geographic variations
- Factor in company size and stage
- Account for inflation

**Status Management:**
- Use soft deletion (is_active=False) instead of hard deletion
- Document reason for deactivation
- Regular audit of active grades
- Clean up unused inactive grades periodically

**Security:**
- Restrict grade creation to HR/Compensation teams
- Log all changes for audit compliance
- Control access to salary information
- Validate user permissions before modifications

### Performance Optimization:

**Query Optimization:**
```python
# Use select_related for foreign keys
queryset = SalaryGrade.objects.select_related('company')

# Filter early
queryset = queryset.filter(is_active=True, company_id=company_id)

# Use aggregation for statistics
stats = queryset.aggregate(
    min=Min('min_salary'),
    max=Max('max_salary'),
    avg=Avg('min_salary')
)
```

**Caching Strategy:**
```python
# Cache active grades per company (rarely change)
cache_key = f'active_grades_company_{company_id}'
active_grades = cache.get(cache_key)

if not active_grades:
    active_grades = SalaryGrade.objects.filter(
        company_id=company_id,
        is_active=True
    ).values('id', 'grade_name', 'grade_code')
    cache.set(cache_key, active_grades, timeout=3600)
```

### Error Handling:

**Common Errors:**

1. **Duplicate Grade Code:**
```json
{
  "error": "Grade code 'L3' already exists in target company"
}
```

2. **Invalid Salary Range:**
```json
{
  "error": "max_salary must be greater than or equal to min_salary"
}
```

3. **Grade In Use (Delete):**
```json
{
  "error": "Cannot delete grade: Referenced by 15 active salary structures"
}
```

4. **Foreign Key Violation:**
```json
{
  "error": "Cannot delete grade: Assigned to 23 employees"
}
```

### Audit Trail:

**Logged Actions:**
- CREATE: New grade creation with all fields
- READ: Queries and searches with filters
- UPDATE: Changes with old vs new values
- DELETE: Deleted grade data preserved
- TOGGLE_STATUS: Status changes
- BULK_STATUS_UPDATE: Multiple grade updates
- CLONE: Source and target information

**Audit Log Fields:**
```json
{
  "timestamp": "2025-11-26T10:30:00Z",
  "user": "hr.admin@company.com",
  "action": "UPDATE",
  "model": "SalaryGrade",
  "record_id": "42",
  "changes": {
    "min_salary": {"old": 50000, "new": 55000},
    "max_salary": {"old": 75000, "new": 82000}
  }
}
```

### Migration Considerations:

**Implementing New Grade Structure:**
1. Create new grades (is_active=True)
2. Map employees to new grades
3. Update salary structures
4. Deactivate old grades (is_active=False)
5. Verify all transitions
6. Archive old grades after validation period

**Data Migration Script:**
```python
# Example: Migrate from old to new grade structure
old_to_new_mapping = {
    'OLD-G1': 'NEW-L1',
    'OLD-G2': 'NEW-L2',
    'OLD-G3': 'NEW-L3'
}

for old_code, new_code in old_to_new_mapping.items():
    old_grade = SalaryGrade.objects.get(grade_code=old_code)
    new_grade = SalaryGrade.objects.get(grade_code=new_code)
    
    # Update all salary structures
    SalaryStructure.objects.filter(
        salary_grade=old_grade
    ).update(salary_grade=new_grade)
    
    # Deactivate old grade
    old_grade.is_active = False
    old_grade.save()
```