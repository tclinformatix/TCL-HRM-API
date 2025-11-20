# Employee Reporting Hierarchy Utilities Documentation

## Overview
Utility classes for validating, analyzing, and importing employee reporting hierarchy data. Provides comprehensive tools for managing organizational reporting structures, detecting circular dependencies, analyzing hierarchy metrics, and importing hierarchy data from external sources.

## Dependencies
```python
from django.db.models import Count, Avg, Max, Min
from employee.models import EmployeeReportingHierarchy, EmployeeBasicInformation
from typing import List, Dict
```

---

## Class: HierarchyValidator

### Purpose
Utility class for validating reporting hierarchy operations to ensure data integrity and prevent invalid relationships.

---

### Methods

#### 1. `validate_circular_reporting(employee_id, manager_id)` (Static)
**Purpose:** Detect if setting a reporting relationship would create a circular dependency in the hierarchy.

**Parameters:**
- `employee_id` (int): ID of the employee
- `manager_id` (int): ID of the proposed manager

**Returns:** `bool`
- `True`: Circular dependency would be created
- `False`: No circular dependency

**Validation Logic:**
1. Checks if employee and manager are the same person
2. Traverses up the management chain from the proposed manager
3. Detects if the manager (directly or indirectly) reports to the employee
4. Detects existing circular dependencies in the structure
5. Maintains a visited set to prevent infinite loops

**Algorithm:**
```python
# Direct self-reporting check
if employee_id == manager_id:
    return True

# Traverse management chain
current_manager_id = manager_id
visited = set()

while current_manager_id:
    if current_manager_id in visited:
        # Circular dependency in existing structure
        return True
    
    if current_manager_id == employee_id:
        # Manager reports to employee
        return True
    
    visited.add(current_manager_id)
    # Move to next level manager
    current_manager_id = get_next_manager(current_manager_id)
```

**Example Usage:**
```python
# Valid relationship
is_circular = HierarchyValidator.validate_circular_reporting(employee_id=5, manager_id=3)
# Returns False if employee 5 can report to manager 3

# Invalid relationship (circular)
is_circular = HierarchyValidator.validate_circular_reporting(employee_id=3, manager_id=5)
# Returns True if manager 3 already reports to employee 5
```

---

#### 2. `validate_hierarchy_level_basic(hierarchy_level)` (Static)
**Purpose:** Perform basic validation on hierarchy level values.

**Parameters:**
- `hierarchy_level` (int): Proposed hierarchy level for employee

**Returns:** `bool`
- `True`: Hierarchy level is valid (>= 1)
- `False`: Hierarchy level is invalid (< 1)

**Validation Rules:**
- Hierarchy level must be a positive integer (>= 1)
- Lower numbers typically indicate higher positions (e.g., 1 = CEO, 2 = VP, 3 = Manager)

**Example Usage:**
```python
HierarchyValidator.validate_hierarchy_level_basic(1)   # Returns True
HierarchyValidator.validate_hierarchy_level_basic(5)   # Returns True
HierarchyValidator.validate_hierarchy_level_basic(0)   # Returns False
HierarchyValidator.validate_hierarchy_level_basic(-1)  # Returns False
```

---

#### 3. `validate_bulk_hierarchy_update(hierarchy_updates)` (Static)
**Purpose:** Validate a list of hierarchy updates for potential issues before applying them.

**Parameters:**
- `hierarchy_updates` (List[Dict]): List of hierarchy update dictionaries

**Update Dictionary Structure:**
```python
{
    'employee_id': int,          # Required
    'manager_id': int,           # Optional (None for top-level)
    'hierarchy_level': int       # Optional (default: 1)
}
```

**Returns:** `List[str]` - List of validation error messages (empty if valid)

**Validation Checks:**
1. **Duplicate Detection:** Ensures no employee appears multiple times in the update list
2. **Circular Reporting:** Validates each update for circular dependencies
3. **Hierarchy Level:** Validates hierarchy level for each employee

**Example Usage:**
```python
updates = [
    {'employee_id': 1, 'manager_id': 2, 'hierarchy_level': 2},
    {'employee_id': 3, 'manager_id': 1, 'hierarchy_level': 3},
    {'employee_id': 2, 'manager_id': None, 'hierarchy_level': 1}
]

errors = HierarchyValidator.validate_bulk_hierarchy_update(updates)

if errors:
    # Handle validation errors
    for error in errors:
        print(error)
else:
    # Proceed with bulk update
    apply_bulk_update(updates)
```

**Error Message Format:**
```python
[
    "Duplicate employee IDs found in bulk update",
    "Update 2: Circular reporting detected for employee 5",
    "Update 3: Invalid hierarchy level for employee 7"
]
```

---

## Class: HierarchyAnalyzer

### Purpose
Utility class for analyzing and extracting insights from reporting hierarchy data.

---

### Methods

#### 1. `get_employee_reporting_chain(employee_id)` (Static)
**Purpose:** Retrieve the complete reporting chain from an employee to the top-level manager.

**Parameters:**
- `employee_id` (int): ID of the employee

**Returns:** `List[Dict]` - Ordered list of dictionaries representing the reporting chain

**Return Structure:**
```python
[
    {
        'employee_id': 'EMP001',
        'employee_name': 'John Doe',
        'hierarchy_level': 3,
        'manager_id': 'MGR001',
        'manager_name': 'Jane Smith'
    },
    {
        'employee_id': 'MGR001',
        'employee_name': 'Jane Smith',
        'hierarchy_level': 2,
        'manager_id': 'CEO001',
        'manager_name': 'Bob Johnson'
    },
    {
        'employee_id': 'CEO001',
        'employee_name': 'Bob Johnson',
        'hierarchy_level': 1,
        'manager_id': None,
        'manager_name': None
    }
]
```

**Features:**
- Traverses hierarchy from employee upward to top-level
- Uses `select_related()` for optimized database queries
- Prevents infinite loops with visited set
- Returns empty list if employee has no hierarchy record

**Example Usage:**
```python
chain = HierarchyAnalyzer.get_employee_reporting_chain(employee_id=5)

# Print reporting chain
for level in chain:
    print(f"{level['employee_name']} (Level {level['hierarchy_level']}) reports to {level['manager_name']}")
```

---

#### 2. `get_all_subordinates(manager_id, include_indirect=True)` (Static)
**Purpose:** Retrieve all subordinates (direct and optionally indirect) for a manager.

**Parameters:**
- `manager_id` (int): ID of the manager
- `include_indirect` (bool): Whether to include indirect subordinates (default: True)

**Returns:** `List[Dict]` - List of subordinate information

**Return Structure:**
```python
[
    {
        'employee_id': 'EMP001',
        'employee_full_name': 'John Doe',
        'hierarchy_level': 3,
        'is_direct': True
    },
    {
        'employee_id': 'EMP002',
        'employee_full_name': 'Jane Smith',
        'hierarchy_level': 4,
        'is_direct': False  # Reports to EMP001, who reports to manager
    }
]
```

**Behavior:**
- **Direct Subordinates:** Employees who report directly to the manager
- **Indirect Subordinates:** Employees who report to direct subordinates (recursive)
- Uses recursion to traverse the hierarchy tree
- Marks each subordinate as direct or indirect

**Example Usage:**
```python
# Get only direct reports
direct_reports = HierarchyAnalyzer.get_all_subordinates(manager_id=3, include_indirect=False)
print(f"Direct reports: {len(direct_reports)}")

# Get all subordinates (direct + indirect)
all_subordinates = HierarchyAnalyzer.get_all_subordinates(manager_id=3, include_indirect=True)
print(f"Total subordinates: {len(all_subordinates)}")

# Separate direct and indirect
direct = [s for s in all_subordinates if s['is_direct']]
indirect = [s for s in all_subordinates if not s['is_direct']]
```

---

#### 3. `get_hierarchy_metrics()` (Static)
**Purpose:** Calculate comprehensive metrics about the organizational reporting hierarchy.

**Parameters:** None

**Returns:** `Dict` - Dictionary containing various hierarchy metrics

**Return Structure:**
```python
{
    'total_employees': 150,
    'total_managers': 25,
    'top_level_employees': 1,
    'leaf_employees': 100,
    'average_subordinates_per_manager': 4.5,
    'max_subordinates_per_manager': 12,
    'min_subordinates_per_manager': 1,
    'hierarchy_depth': 5,
    'max_hierarchy_level': 5,
    'min_hierarchy_level': 1
}
```

**Metrics Explained:**

| Metric | Description |
|--------|-------------|
| `total_employees` | Total number of active employees in hierarchy |
| `total_managers` | Number of employees who have subordinates |
| `top_level_employees` | Employees with no manager (typically CEO/executives) |
| `leaf_employees` | Employees with no subordinates |
| `average_subordinates_per_manager` | Average number of direct reports per manager |
| `max_subordinates_per_manager` | Highest number of direct reports for any manager |
| `min_subordinates_per_manager` | Lowest number of direct reports for any manager |
| `hierarchy_depth` | Total levels in the organization (max - min + 1) |
| `max_hierarchy_level` | Deepest level in the hierarchy |
| `min_hierarchy_level` | Highest level in the hierarchy (usually 1) |

**Use Cases:**
- Organizational structure analysis
- Identifying span of control issues
- Detecting flat vs. tall organizational structures
- Management reporting and dashboards

**Example Usage:**
```python
metrics = HierarchyAnalyzer.get_hierarchy_metrics()

print(f"Organization has {metrics['total_employees']} employees")
print(f"Average manager oversees {metrics['average_subordinates_per_manager']} employees")
print(f"Organization has {metrics['hierarchy_depth']} levels")

# Identify potential span of control issues
if metrics['max_subordinates_per_manager'] > 15:
    print("Warning: Some managers have excessive direct reports")
```

---

#### 4. `find_potential_hierarchy_issues()` (Static)
**Purpose:** Identify data integrity issues and anomalies in the hierarchy structure.

**Parameters:** None

**Returns:** `Dict` - Dictionary containing lists of identified issues

**Return Structure:**
```python
{
    'circular_dependencies': [],
    'orphaned_employees': [
        {
            'employee_id': 'EMP001',
            'manager_id': 'MGR001',
            'issue': 'Manager has no hierarchy record'
        }
    ],
    'multiple_active_hierarchies': [
        {
            'employee_id': 'EMP002',
            'count': 2
        }
    ]
}
```

**Issue Types:**

**1. Circular Dependencies:**
- Employees who are part of circular reporting chains
- Should theoretically be prevented by validation, but checked here as safety measure

**2. Orphaned Employees:**
- Employees whose manager exists but has no hierarchy record
- Indicates incomplete hierarchy data
- Manager should also have a hierarchy record (even if they report to no one)

**3. Multiple Active Hierarchies:**
- Employees with more than one active hierarchy record
- Violates data integrity constraint
- Each employee should have exactly one active hierarchy

**Example Usage:**
```python
issues = HierarchyAnalyzer.find_potential_hierarchy_issues()

# Report issues
if issues['multiple_active_hierarchies']:
    print("Data Integrity Issue: Multiple active hierarchies found")
    for issue in issues['multiple_active_hierarchies']:
        print(f"  Employee {issue['employee_id']} has {issue['count']} active records")

if issues['orphaned_employees']:
    print("\nWarning: Orphaned employees detected")
    for issue in issues['orphaned_employees']:
        print(f"  {issue['employee_id']}'s manager {issue['manager_id']} has no hierarchy record")

# Automated cleanup
if not any(issues.values()):
    print("No hierarchy issues detected - structure is healthy")
```

---

## Class: HierarchyImporter

### Purpose
Utility class for importing hierarchy data from external sources (CSV, Excel, etc.).

---

### Methods

#### 1. `import_from_csv_data(csv_data)` (Static)
**Purpose:** Import and validate hierarchy data from CSV format.

**Parameters:**
- `csv_data` (List[Dict]): List of dictionaries containing hierarchy data

**CSV Data Structure:**
```python
[
    {
        'employee_id': 'EMP001',        # Required
        'manager_id': 'MGR001',         # Optional (None for top-level)
        'hierarchy_level': 3,           # Required
        'is_active': 'true'             # Optional (default: true)
    },
    {
        'employee_id': 'MGR001',
        'manager_id': None,
        'hierarchy_level': 1,
        'is_active': 'true'
    }
]
```

**Returns:** `Dict` - Import results with statistics and errors

**Return Structure:**
```python
{
    'imported': 5,      # Number of new records created
    'updated': 3,       # Number of existing records updated
    'errors': [         # List of error messages
        "Row 2: Employee EMP999 does not exist",
        "Row 5: Circular reporting detected"
    ],
    'warnings': []      # Reserved for future use
}
```

**Validation Process:**

**1. Field Validation:**
- Checks for required fields: `employee_id`, `hierarchy_level`
- Validates optional fields: `manager_id`, `is_active`

**2. Data Integrity:**
- Validates employee exists in database
- Validates manager exists (if provided)
- Checks for circular reporting relationships
- Validates hierarchy level (>= 1)

**3. Import Strategy:**
- Uses `update_or_create()` for idempotent imports
- Creates new records for employees without hierarchy
- Updates existing records with new data

**Error Messages:**

| Error Type | Example Message |
|------------|----------------|
| Missing Fields | "Row 2: Missing required fields: ['employee_id', 'hierarchy_level']" |
| Invalid Employee | "Row 3: Employee EMP999 does not exist" |
| Invalid Manager | "Row 4: Manager MGR999 does not exist" |
| Circular Reporting | "Row 5: Circular reporting detected" |
| Invalid Level | "Row 6: Invalid hierarchy level" |
| Data Format | "Row 7: Invalid data format - invalid literal for int()" |
| Unexpected Error | "Row 8: Unexpected error - database connection failed" |

**Example Usage:**
```python
# Prepare CSV data
csv_data = [
    {
        'employee_id': 'EMP001',
        'manager_id': 'MGR001',
        'hierarchy_level': '3',
        'is_active': 'true'
    },
    {
        'employee_id': 'MGR001',
        'manager_id': None,
        'hierarchy_level': '1',
        'is_active': 'true'
    }
]

# Import data
results = HierarchyImporter.import_from_csv_data(csv_data)

# Report results
print(f"Successfully imported: {results['imported']}")
print(f"Successfully updated: {results['updated']}")

if results['errors']:
    print("\nErrors encountered:")
    for error in results['errors']:
        print(f"  - {error}")
```

**Integration Example:**
```python
import csv

def import_hierarchy_from_file(file_path):
    """Import hierarchy from CSV file"""
    csv_data = []
    
    with open(file_path, 'r') as file:
        reader = csv.DictReader(file)
        for row in reader:
            csv_data.append(row)
    
    results = HierarchyImporter.import_from_csv_data(csv_data)
    
    # Log results
    total_processed = results['imported'] + results['updated']
    error_count = len(results['errors'])
    
    print(f"Import complete: {total_processed} records processed, {error_count} errors")
    
    return results
```

---

## Usage Examples

### Complete Workflow Example
```python
# 1. Validate before creating/updating hierarchy
employee_id = 5
manager_id = 3

if HierarchyValidator.validate_circular_reporting(employee_id, manager_id):
    print("Error: This would create circular reporting")
else:
    # Safe to proceed
    hierarchy = EmployeeReportingHierarchy.objects.create(
        employee_id=employee_id,
        manager_id=manager_id,
        hierarchy_level=2
    )

# 2. Analyze reporting structure
chain = HierarchyAnalyzer.get_employee_reporting_chain(employee_id)
print(f"Employee reports through {len(chain)} levels")

# 3. Get team structure
subordinates = HierarchyAnalyzer.get_all_subordinates(manager_id)
print(f"Manager oversees {len(subordinates)} employees")

# 4. Check organizational health
metrics = HierarchyAnalyzer.get_hierarchy_metrics()
issues = HierarchyAnalyzer.find_potential_hierarchy_issues()

if issues['orphaned_employees']:
    print(f"Warning: {len(issues['orphaned_employees'])} orphaned employees detected")

# 5. Bulk import
csv_data = load_hierarchy_csv()
results = HierarchyImporter.import_from_csv_data(csv_data)
print(f"Import: {results['imported']} created, {results['updated']} updated")
```

---

## Data Flow Diagrams

### Circular Dependency Detection
```
Employee A → Manager B
Manager B → Manager C
Manager C → Employee A (circular!)

validate_circular_reporting(A, B):
  current = B
  visited = {}
  
  while current exists:
    if current == A:
      return True (circular)
    visited.add(current)
    current = get_manager_of(current)
  
  return False (valid)
```

### Subordinate Traversal
```
Manager (Level 1)
  ├── Employee A (Level 2) [direct]
  │   ├── Employee A1 (Level 3) [indirect]
  │   └── Employee A2 (Level 3) [indirect]
  └── Employee B (Level 2) [direct]
      └── Employee B1 (Level 3) [indirect]

get_all_subordinates(manager_id, include_indirect=True):
  Returns: [A, A1, A2, B, B1]
  
get_all_subordinates(manager_id, include_indirect=False):
  Returns: [A, B]
```

---

## Best Practices

### 1. Always Validate Before Updating
```python
# Bad
hierarchy.manager_id = new_manager_id
hierarchy.save()

# Good
if not HierarchyValidator.validate_circular_reporting(
    hierarchy.employee_id, 
    new_manager_id
):
    hierarchy.manager_id = new_manager_id
    hierarchy.save()
else:
    raise ValidationError("Circular reporting detected")
```

### 2. Regular Integrity Checks
```python
# Run periodically (e.g., daily)
def check_hierarchy_health():
    issues = HierarchyAnalyzer.find_potential_hierarchy_issues()
    
    if any(issues.values()):
        send_alert_to_admin(issues)
        log_hierarchy_issues(issues)
```

### 3. Bulk Operations with Validation
```python
# Validate entire bulk update before applying
updates = prepare_bulk_updates()
errors = HierarchyValidator.validate_bulk_hierarchy_update(updates)

if errors:
    return {"success": False, "errors": errors}

# Apply all updates
apply_bulk_updates(updates)
```

---

## Performance Considerations

### Database Optimization
- Uses `select_related()` for foreign key relationships
- Uses `prefetch_related()` for reverse relationships
- Maintains visited sets to prevent infinite loops
- Aggregates queries for metrics calculation

### Circular Dependency Detection
- Time Complexity: O(n) where n is the depth of the hierarchy
- Space Complexity: O(n) for visited set
- Optimized with early termination

### Recursive Subordinate Retrieval
- Can be expensive for large organizations
- Consider caching results for frequently accessed managers
- Use `include_indirect=False` when only direct reports needed

---

## Error Handling

### Common Issues and Solutions

**Issue:** Circular dependency in existing data
```python
issues = HierarchyAnalyzer.find_potential_hierarchy_issues()
# Manual intervention required to break circular chain
```

**Issue:** Multiple active hierarchies
```python
# Deactivate duplicate records
duplicates = EmployeeReportingHierarchy.objects.filter(
    employee_id=employee_id,
    is_active=True
)
# Keep most recent, deactivate others
```

**Issue:** Orphaned employees
```python
# Create hierarchy records for managers
for issue in issues['orphaned_employees']:
    create_hierarchy_for_manager(issue['manager_id'])
```

---

## Integration Points

### Models Used
- `EmployeeReportingHierarchy`: Main hierarchy relationship model
- `EmployeeBasicInformation`: Employee master data

### Expected Fields

**EmployeeReportingHierarchy:**
- `employee` (ForeignKey)
- `manager` (ForeignKey, nullable)
- `hierarchy_level` (Integer)
- `is_active` (Boolean)

**EmployeeBasicInformation:**
- `id` (Primary Key)
- `employee_id` (String, unique identifier)
- `employee_full_name()` (Method returning full name)

---

## Testing Considerations

### Unit Tests
```python
def test_circular_reporting_direct():
    assert HierarchyValidator.validate_circular_reporting(1, 1) == True

def test_circular_reporting_indirect():
    # Setup: A → B → C
    # Test: C → A (should detect circular)
    assert HierarchyValidator.validate_circular_reporting(C.id, A.id) == True

def test_hierarchy_metrics():
    metrics = HierarchyAnalyzer.get_hierarchy_metrics()
    assert metrics['total_employees'] > 0
    assert metrics['hierarchy_depth'] >= 1
```

### Integration Tests
```python
def test_csv_import():
    csv_data = [...]
    results = HierarchyImporter.import_from_csv_data(csv_data)
    assert results['imported'] + results['updated'] == len(csv_data)
    assert len(results['errors']) == 0
```