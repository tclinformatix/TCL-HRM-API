# Salary Structure Allowance & Deduction Management ViewSet Documentation

## Overview
ViewSet for managing Many-to-Many relationships between salary structures and their component types (allowances and deductions). Provides individual and bulk operations for adding, removing, and querying allowances and deductions associated with salary structures. Uses direct M2M relationship management without through models.

---

## Base URL: `api/service_payroll/`

---

## Allowance Management Endpoints

### 1. GET /structure-allowances/fetch/

**Purpose:** Fetch all allowances associated with a specific salary structure.

**Required Permissions:** 
- `salary-allowance-deduction` (view)

**Query Parameters:**
- `structure_id`: Salary Structure ID (required)

**Returns:**
```json
{
  "structure_id": "integer",
  "structure_name": "string",
  "allowances": [
    {
      "id": "integer",
      "allowance_name": "string",
      "allowance_code": "string",
      "calculation_type": "string (FIXED or PERCENTAGE)",
      "default_amount": "decimal",
      "is_taxable": "boolean",
      "is_mandatory": "boolean",
      "is_active": "boolean"
    }
  ],
  "allowances_count": "integer"
}
```

**Error Responses:**
- `400 BAD_REQUEST`: structure_id parameter required
- `404 NOT_FOUND`: Salary structure not found

**Notes:**
- Returns all allowances in M2M relationship
- Includes count for quick reference
- Uses AllowanceTypeBasicSerializer

---

### 2. POST /structure-allowances/add/

**Purpose:** Add a single allowance to a salary structure.

**Required Permissions:** 
- `salary-allowance-deduction` (update)

**Body (application/json):**
```json
{
  "structure_id": "integer (required)",
  "allowance_id": "integer (required)"
}
```

**Returns:**
```json
{
  "message": "Allowance \"[name]\" added to structure \"[structure_name]\"",
  "structure_id": "integer",
  "allowance_id": "integer"
}
```

**Status Code:** `201 CREATED`

**Validation:**
- Both structure_id and allowance_id required
- Allowance must belong to same company as structure
- Allowance cannot already exist in structure (no duplicates)
- Both structure and allowance must exist

**Error Responses:**
- `400 BAD_REQUEST`: 
  - Missing required parameters
  - Company mismatch
  - Allowance already exists in structure
- `404 NOT_FOUND`: Structure or allowance not found

**Notes:**
- Transaction is atomic
- Uses Django M2M `.add()` method
- Logs action with allowance details
- Idempotent validation (prevents duplicates)

---

### 3. DELETE /structure-allowances/remove/

**Purpose:** Remove a single allowance from a salary structure.

**Required Permissions:** 
- `salary-allowance-deduction` (delete)

**Body (application/json):**
```json
{
  "structure_id": "integer (required)",
  "allowance_id": "integer (required)"
}
```

**Returns:**
```json
{
  "message": "Allowance \"[name]\" removed from structure \"[structure_name]\""
}
```

**Status Code:** `200 OK`

**Validation:**
- Both structure_id and allowance_id required
- Allowance must currently exist in structure
- Both structure and allowance must exist

**Error Responses:**
- `400 BAD_REQUEST`: 
  - Missing required parameters
  - Allowance not in structure
- `404 NOT_FOUND`: Structure or allowance not found

**Notes:**
- Transaction is atomic
- Uses Django M2M `.remove()` method
- Logs action with allowance details
- Does not delete allowance type itself (only removes association)

---

### 4. POST /structure-allowances/bulk-update/

**Purpose:** Replace all allowances for a salary structure with a new set.

**Required Permissions:** 
- `salary-allowance-deduction` (update)

**Body (application/json):**
```json
{
  "structure_id": "integer (required)",
  "allowance_ids": [1, 3, 5, 8, 12]
}
```

**Returns:**
```json
{
  "message": "Allowances updated for structure \"[structure_name]\"",
  "structure_id": "integer",
  "allowances_count": "integer"
}
```

**Status Code:** `200 OK`

**Behavior:**
- Clears all existing allowances
- Sets new allowances from provided IDs
- Empty array allowed (removes all allowances)

**Validation:**
- structure_id is required
- All allowance IDs must exist
- All allowances must belong to structure's company
- No duplicate IDs in array

**Error Responses:**
- `400 BAD_REQUEST`: 
  - Missing structure_id
  - Invalid allowance IDs
  - Company mismatch
- `404 NOT_FOUND`: Structure not found

**Example - Clear All Allowances:**
```json
{
  "structure_id": 42,
  "allowance_ids": []
}
```

**Notes:**
- Transaction is atomic (all or nothing)
- Uses Django M2M `.set()` method
- Logs old and new allowance IDs
- More efficient than multiple add/remove operations
- Replaces entire allowance set

---

### 5. GET /structure-allowances/available/

**Purpose:** Get list of allowances available to add to a structure (excludes already-added allowances).

**Required Permissions:** 
- `salary-allowance-deduction` (view)

**Query Parameters:**
- `company_id`: Company ID (required)
- `structure_id`: Salary Structure ID (optional - if provided, excludes allowances already in structure)

**Returns:**
```json
[
  {
    "id": "integer",
    "company": "object",
    "allowance_name": "string",
    "allowance_code": "string",
    "calculation_type": "string",
    "default_amount": "decimal",
    "is_taxable": "boolean",
    "is_mandatory": "boolean",
    "is_active": "boolean",
    "description": "string"
  }
]
```

**Filtering Logic:**
1. Gets all active allowances for company
2. If structure_id provided, excludes allowances already in that structure
3. Returns remaining available allowances

**Error Responses:**
- `400 BAD_REQUEST`: company_id parameter required
- `500 INTERNAL_SERVER_ERROR`: Query failed

**Use Cases:**
1. **Dropdown Population:** Show allowances user can add
2. **Structure Builder:** Display available components
3. **Smart UI:** Hide already-added items

**Example Usage:**
```
GET /structure-allowances/available/?company_id=5&structure_id=42
```

**Notes:**
- Only returns active allowances (is_active=True)
- Filters by company for data isolation
- Optional structure_id makes it flexible for different UI contexts

---

## Deduction Management Endpoints

### 6. GET /structure-deductions/fetch/

**Purpose:** Fetch all deductions associated with a specific salary structure.

**Required Permissions:** 
- `salary-allowance-deduction` (view)

**Query Parameters:**
- `structure_id`: Salary Structure ID (required)

**Returns:**
```json
{
  "structure_id": "integer",
  "structure_name": "string",
  "deductions": [
    {
      "id": "integer",
      "deduction_name": "string",
      "deduction_code": "string",
      "calculation_type": "string (FIXED or PERCENTAGE)",
      "category": "string",
      "default_amount": "decimal",
      "max_deduction_amount": "decimal or null",
      "is_mandatory": "boolean",
      "is_active": "boolean"
    }
  ],
  "deductions_count": "integer"
}
```

**Error Responses:**
- `400 BAD_REQUEST`: structure_id parameter required
- `404 NOT_FOUND`: Salary structure not found

**Notes:**
- Returns all deductions in M2M relationship
- Includes count for quick reference
- Uses DeductionTypeBasicSerializer

---

### 7. POST /structure-deductions/add/

**Purpose:** Add a single deduction to a salary structure.

**Required Permissions:** 
- `salary-allowance-deduction` (update)

**Body (application/json):**
```json
{
  "structure_id": "integer (required)",
  "deduction_id": "integer (required)"
}
```

**Returns:**
```json
{
  "message": "Deduction \"[name]\" added to structure \"[structure_name]\"",
  "structure_id": "integer",
  "deduction_id": "integer"
}
```

**Status Code:** `201 CREATED`

**Validation:**
- Both structure_id and deduction_id required
- Deduction must belong to same company as structure
- Deduction cannot already exist in structure (no duplicates)
- Both structure and deduction must exist

**Error Responses:**
- `400 BAD_REQUEST`: 
  - Missing required parameters
  - Company mismatch
  - Deduction already exists in structure
- `404 NOT_FOUND`: Structure or deduction not found

**Notes:**
- Transaction is atomic
- Uses Django M2M `.add()` method
- Logs action with deduction details
- Idempotent validation (prevents duplicates)

---

### 8. DELETE /structure-deductions/remove/

**Purpose:** Remove a single deduction from a salary structure.

**Required Permissions:** 
- `salary-allowance-deduction` (delete)

**Body (application/json):**
```json
{
  "structure_id": "integer (required)",
  "deduction_id": "integer (required)"
}
```

**Returns:**
```json
{
  "message": "Deduction \"[name]\" removed from structure \"[structure_name]\""
}
```

**Status Code:** `200 OK`

**Validation:**
- Both structure_id and deduction_id required
- Deduction must currently exist in structure
- Both structure and deduction must exist

**Error Responses:**
- `400 BAD_REQUEST`: 
  - Missing required parameters
  - Deduction not in structure
- `404 NOT_FOUND`: Structure or deduction not found

**Notes:**
- Transaction is atomic
- Uses Django M2M `.remove()` method
- Logs action with deduction details
- Does not delete deduction type itself (only removes association)

---

### 9. POST /structure-deductions/bulk-update/

**Purpose:** Replace all deductions for a salary structure with a new set.

**Required Permissions:** 
- `salary-allowance-deduction` (update)

**Body (application/json):**
```json
{
  "structure_id": "integer (required)",
  "deduction_ids": [2, 4, 7, 9]
}
```

**Returns:**
```json
{
  "message": "Deductions updated for structure \"[structure_name]\"",
  "structure_id": "integer",
  "deductions_count": "integer"
}
```

**Status Code:** `200 OK`

**Behavior:**
- Clears all existing deductions
- Sets new deductions from provided IDs
- Empty array allowed (removes all deductions)

**Validation:**
- structure_id is required
- All deduction IDs must exist
- All deductions must belong to structure's company
- No duplicate IDs in array

**Error Responses:**
- `400 BAD_REQUEST`: 
  - Missing structure_id
  - Invalid deduction IDs
  - Company mismatch
- `404 NOT_FOUND`: Structure not found

**Example - Clear All Deductions:**
```json
{
  "structure_id": 42,
  "deduction_ids": []
}
```

**Notes:**
- Transaction is atomic (all or nothing)
- Uses Django M2M `.set()` method
- Logs old and new deduction IDs
- More efficient than multiple add/remove operations
- Replaces entire deduction set

---

### 10. GET /structure-deductions/available/

**Purpose:** Get list of deductions available to add to a structure (excludes already-added deductions).

**Required Permissions:** 
- `salary-allowance-deduction` (view)

**Query Parameters:**
- `company_id`: Company ID (required)
- `structure_id`: Salary Structure ID (optional - if provided, excludes deductions already in structure)

**Returns:**
```json
[
  {
    "id": "integer",
    "company": "object",
    "deduction_name": "string",
    "deduction_code": "string",
    "calculation_type": "string",
    "category": "string",
    "default_amount": "decimal",
    "max_deduction_amount": "decimal or null",
    "is_mandatory": "boolean",
    "is_active": "boolean",
    "description": "string"
  }
]
```

**Filtering Logic:**
1. Gets all active deductions for company
2. If structure_id provided, excludes deductions already in that structure
3. Returns remaining available deductions

**Error Responses:**
- `400 BAD_REQUEST`: company_id parameter required
- `500 INTERNAL_SERVER_ERROR`: Query failed

**Use Cases:**
1. **Dropdown Population:** Show deductions user can add
2. **Structure Builder:** Display available components
3. **Smart UI:** Hide already-added items

**Example Usage:**
```
GET /structure-deductions/available/?company_id=5&structure_id=42
```

**Notes:**
- Only returns active deductions (is_active=True)
- Filters by company for data isolation
- Optional structure_id makes it flexible for different UI contexts

---

## Summary and Utility Endpoints

### 11. GET /structure-summary/

**Purpose:** Get complete summary of a salary structure including all associated allowances and deductions.

**Required Permissions:** 
- `salary-allowance-deduction` (view)

**Query Parameters:**
- `structure_id`: Salary Structure ID (required)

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
      "is_mandatory": "boolean",
      "is_active": "boolean"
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
      "max_deduction_amount": "decimal",
      "is_mandatory": "boolean",
      "is_active": "boolean"
    }
  ],
  "created_at": "datetime",
  "updated_at": "datetime"
}
```

**Error Responses:**
- `400 BAD_REQUEST`: structure_id parameter required
- `404 NOT_FOUND`: Salary structure not found

**Notes:**
- Uses SalaryStructureDetailSerializer for complete data
- Single endpoint for full structure details
- Includes related objects (company, grade)
- Logs read action for audit
- Useful for structure detail pages

---

## Additional Notes

### M2M Relationship Model:

**SalaryStructure Model:**
```python
class SalaryStructure(models.Model):
    company = ForeignKey(Company)
    structure_name = CharField(max_length=200)
    salary_grade = ForeignKey(SalaryGrade, null=True)
    base_salary = DecimalField(max_digits=15, decimal_places=2)
    
    # M2M relationships (no through models)
    allowances = ManyToManyField(AllowanceType, related_name='structures')
    deductions = ManyToManyField(DeductionType, related_name='structures')
    
    is_active = BooleanField(default=True)
```

### Django M2M Methods Used:

**add()** - Add relationships:
```python
salary_structure.allowances.add(allowance_type)
# Adds single item, does not remove existing
```

**remove()** - Remove relationships:
```python
salary_structure.allowances.remove(allowance_type)
# Removes single item, keeps others
```

**set()** - Replace all relationships:
```python
salary_structure.allowances.set([1, 3, 5])
# Clears existing, sets to new list
```

**filter()** - Check existence:
```python
salary_structure.allowances.filter(id=allowance_id).exists()
# Returns True if relationship exists
```

### Company Validation:

**Why Company Check is Critical:**
```python
# Prevent cross-company component assignment
if allowance_type.company != salary_structure.company:
    raise ValidationError("Company mismatch")
```

**Scenarios Prevented:**
- Company A structure cannot use Company B allowances
- Ensures data isolation
- Maintains multi-tenant security
- Prevents configuration errors

### Bulk vs Individual Operations:

**Individual Operations (add/remove):**
- **Use When:** Making single changes
- **Advantages:** Precise control, clear audit trail
- **Database:** One operation per call

**Bulk Operations (bulk_update):**
- **Use When:** Replacing entire set
- **Advantages:** Efficient, atomic, fewer API calls
- **Database:** Single operation for all changes

**Example Workflow:**
```javascript
// Initial setup - use bulk
POST /structure-allowances/bulk-update/
{
  "structure_id": 42,
  "allowance_ids": [1, 2, 3, 4, 5]
}

// Later adjustment - use individual
POST /structure-allowances/add/
{
  "structure_id": 42,
  "allowance_id": 6
}

// Complete redesign - use bulk again
POST /structure-allowances/bulk-update/
{
  "structure_id": 42,
  "allowance_ids": [7, 8, 9]
}
```

### Validation Rules Summary:

**Add Operations:**
1. Both IDs required
2. Both objects must exist
3. Same company validation
4. No duplicates allowed

**Remove Operations:**
1. Both IDs required
2. Both objects must exist
3. Relationship must exist

**Bulk Operations:**
1. Structure ID required
2. All component IDs must be valid
3. All components same company
4. Empty array permitted

### Available Components Logic:

**Purpose:** Show only relevant options in UI

**Without structure_id:**
```sql
SELECT * FROM allowance_types 
WHERE company_id = ? AND is_active = true
```
Returns: All active allowances for company

**With structure_id:**
```sql
SELECT * FROM allowance_types 
WHERE company_id = ? 
  AND is_active = true
  AND id NOT IN (
    SELECT allowance_id FROM structure_allowances 
    WHERE structure_id = ?
  )
```
Returns: Active allowances NOT already in structure

### Transaction Atomicity:

All operations wrapped in `transaction.atomic()`:
```python
with transaction.atomic():
    salary_structure.allowances.add(allowance_type)
    self.log_action(...)
```

**Guarantees:**
- All-or-nothing execution
- No partial updates
- Rollback on errors
- Data consistency

### Audit Logging:

**Add Operation:**
```json
{
  "action": "CREATE",
  "model_name": "SalaryStructure",
  "record_id": "allowance_added_42_5",
  "changes": {
    "structure_id": 42,
    "allowance_id": 5,
    "allowance_name": "Housing Allowance",
    "action": "allowance_added"
  }
}
```

**Remove Operation:**
```json
{
  "action": "DELETE",
  "model_name": "SalaryStructure",
  "record_id": "allowance_removed_42_5",
  "changes": {
    "structure_id": 42,
    "allowance_id": 5,
    "allowance_name": "Housing Allowance",
    "action": "allowance_removed"
  }
}
```

**Bulk Update:**
```json
{
  "action": "UPDATE",
  "model_name": "SalaryStructure",
  "record_id": "bulk_allowances_update_42",
  "changes": {
    "structure_id": 42,
    "old_allowances": [1, 2, 3],
    "new_allowances": [1, 4, 5, 6],
    "action": "bulk_allowances_update"
  }
}
```

### Use Case Examples:

**1. Structure Builder Workflow:**
```javascript
// Step 1: Get available components
GET /structure-allowances/available/?company_id=5&structure_id=42
GET /structure-deductions/available/?company_id=5&structure_id=42

// Step 2: Add selected components
POST /structure-allowances/add/
{
  "structure_id": 42,
  "allowance_id": 3
}

POST /structure-deductions/add/
{
  "structure_id": 42,
  "deduction_id": 7
}

// Step 3: View complete structure
GET /structure-summary/?structure_id=42
```

**2. Bulk Import/Migration:**
```javascript
// Import structure with all components at once
POST /structure-allowances/bulk-update/
{
  "structure_id": 42,
  "allowance_ids": [1, 2, 3, 4, 5]
}

POST /structure-deductions/bulk-update/
{
  "structure_id": 42,
  "deduction_ids": [1, 2, 3]
}
```

**3. Component Adjustment:**
```javascript
// Remove outdated allowance
DELETE /structure-allowances/remove/
{
  "structure_id": 42,
  "allowance_id": 2
}

// Add new allowance
POST /structure-allowances/add/
{
  "structure_id": 42,
  "allowance_id": 8
}
```

### Performance Considerations:

**Optimizations:**
1. Use bulk operations when possible
2. Cache available components for UI
3. Prefetch related objects in queries
4. Index on structure_id and component_id

**Query Optimization:**
```python
# Efficient - single query with prefetch
structure = SalaryStructure.objects.prefetch_related(
    'allowances', 'deductions'
).get(pk=structure_id)

# Inefficient - multiple queries
structure = SalaryStructure.objects.get(pk=structure_id)
for allowance in structure.allowances.all():  # N+1 query
    process(allowance)
```

### Error Prevention:

**Common Mistakes and Solutions:**

1. **Adding component from wrong company:**
```python
# Error: Company mismatch
Solution: Always validate company_id matches
```

2. **Adding duplicate component:**
```python
# Error: Already exists
Solution: Check .exists() before .add()
```

3. **Removing non-existent component:**
```python
# Error: Not in structure
Solution: Verify relationship before .remove()
```

4. **Empty bulk update accidentally:**
```python
# Removes all components
POST /bulk-update/ {"structure_id": 42, "allowance_ids": []}

# Add confirmation for empty arrays in UI
```

### Best Practices:

**Component Management:**
1. Always validate company match
2. Check for duplicates before adding
3. Use bulk operations for initial setup
4. Use individual operations for adjustments
5. Log all changes for audit

**UI/UX Recommendations:**
1. Show available components only (use available endpoints)
2. Disable already-added items in lists
3. Confirm before bulk operations
4. Show component count after operations
5. Refresh summary after changes

**Security:**
1. Validate user has access to company
2. Check permissions for each operation
3. Log all M2M changes
4. Prevent cross-company assignments
5. Validate structure ownership

**Data Integrity:**
1. Use transactions for all operations
2. Validate before modifying
3. Check mandatory components
4. Maintain audit trail
5. Handle errors gracefully

### Integration with Other Modules:

**Salary Calculation:**
- Structure components used in payroll calculation
- Allowances added to base salary
- Deductions subtracted from gross

**Employee Assignment:**
- Employees assigned to structures
- Inherit all allowances and deductions
- Can have overrides at employee level

**Payroll Processing:**
- Structure defines template
- Components evaluated during calculation
- Custom amounts applied per employee

**Reporting:**
- Structure summary for analysis
- Component usage reports
- Cost breakdown by component type