# Employee Reporting Hierarchy ViewSet Documentation

## Overview
ViewSet for managing employee reporting hierarchy with comprehensive CRUD operations, hierarchical tree visualization, analytics, and bulk operations. Supports multi-level organizational structure management with audit logging.

## Base URL
`api/employee/employee-hierarchy/`

## Authentication & Permissions
- **Authentication:** Required for all endpoints (`IsAuthenticated`)
- **Permissions:** Endpoint-specific (detailed per endpoint below)

---

## Endpoints

### 1. GET /fetch_all/
**Purpose:** Retrieve all employee reporting hierarchies with optional filtering.

**Required Permission:** `['employee-hierarchy']` with `['view']` action

**Authentication:** Required

**Query Parameters:**
- `is_active` (optional): Filter by active status ('true'/'false')
- `hierarchy_level` (optional): Filter by specific hierarchy level (integer)

**Request Example:**
```http
GET /api/employee/employee-reporting-hierarchy/fetch_all/?is_active=true&hierarchy_level=2
Authorization: Bearer <token>
```

**Process:**
1. Retrieves all hierarchies with employee and manager relationships
2. Applies is_active filter if provided
3. Applies hierarchy_level filter if provided
4. Serializes data using list serializer
5. Logs READ action to audit trail

**Success Response:**
- **Status Code:** 200 OK
- **Content:**
```json
[
  {
    "id": 1,
    "employee": "EMP001",
    "employee_name": "John Doe",
    "manager": "EMP002",
    "manager_name": "Jane Smith",
    "hierarchy_level": 2,
    "is_active": true,
    "created_at": "2024-01-15T10:30:00Z",
    ...
  }
]
```

**Audit Log:**
- **Action:** READ
- **Model:** EmployeeReportingHierarchy
- **Record ID:** all

---

### 2. GET /{pk}/fetch_hierarchy/
**Purpose:** Retrieve detailed information for a specific hierarchy record.

**Required Permission:** `['restricted']` with `['view']` action

**Authentication:** Required

**Path Parameters:**
- `pk` (integer): Hierarchy record ID

**Request Example:**
```http
GET /api/employee/employee-reporting-hierarchy/123/fetch_hierarchy/
Authorization: Bearer <token>
```

**Process:**
1. Fetches hierarchy record by primary key
2. Returns 404 if record not found
3. Serializes hierarchy data
4. Logs READ action to audit trail

**Success Response:**
- **Status Code:** 200 OK
- **Content:**
```json
{
  "id": 123,
  "employee": "EMP001",
  "employee_name": "John Doe",
  "manager": "EMP002",
  "manager_name": "Jane Smith",
  "hierarchy_level": 2,
  "is_active": true,
  "created_at": "2024-01-15T10:30:00Z",
  "updated_at": "2024-01-15T10:30:00Z",
  ...
}
```

**Error Responses:**
- **404 Not Found:** Hierarchy record not found
```json
  {
    "error": "Error message"
  }
```

**Audit Log:**
- **Action:** READ
- **Model:** EmployeeReportingHierarchy
- **Record ID:** {pk}

---

### 3. GET /fetch_by_employee/
**Purpose:** Retrieve all hierarchy records for a specific employee.

**Required Permission:** `['restricted']` with `['view']` action

**Authentication:** Required

**Query Parameters:**
- `employee_id` (required): Employee ID

**Request Example:**
```http
GET /api/employee/employee-reporting-hierarchy/fetch_by_employee/?employee_id=EMP001
Authorization: Bearer <token>
```

**Process:**
1. Validates employee_id parameter
2. Fetches employee record
3. Retrieves all hierarchy records for the employee
4. Serializes data
5. Logs READ action to audit trail

**Success Response:**
- **Status Code:** 200 OK
- **Content:**
```json
[
  {
    "id": 1,
    "employee": "EMP001",
    "manager": "EMP002",
    "hierarchy_level": 2,
    "is_active": true,
    ...
  }
]
```

**Error Responses:**
- **400 Bad Request:** Missing employee_id
```json
  {
    "error": "employee_id parameter is required"
  }
```
- **404 Not Found:** Employee or hierarchy not found
```json
  {
    "error": "Error message"
  }
```

**Audit Log:**
- **Action:** READ
- **Model:** EmployeeReportingHierarchy
- **Record ID:** employee_{employee_id}

---

### 4. GET /fetch_subordinates/
**Purpose:** Retrieve all active subordinates for a specific manager.

**Required Permission:** `['restricted']` with `['view']` action

**Authentication:** Required

**Query Parameters:**
- `manager_id` (required): Manager's employee ID

**Request Example:**
```http
GET /api/employee/employee-reporting-hierarchy/fetch_subordinates/?manager_id=EMP002
Authorization: Bearer <token>
```

**Process:**
1. Validates manager_id parameter
2. Filters hierarchies by manager and active status
3. Serializes subordinate data
4. Logs READ action to audit trail

**Success Response:**
- **Status Code:** 200 OK
- **Content:**
```json
[
  {
    "id": 1,
    "employee": "EMP001",
    "employee_name": "John Doe",
    "manager": "EMP002",
    "hierarchy_level": 2,
    "is_active": true,
    ...
  }
]
```

**Error Responses:**
- **400 Bad Request:** Missing manager_id
```json
  {
    "error": "manager_id parameter is required"
  }
```

**Audit Log:**
- **Action:** READ
- **Model:** EmployeeReportingHierarchy
- **Record ID:** subordinates_{manager_id}

---

### 5. GET /hierarchy_tree/
**Purpose:** Retrieve complete hierarchical tree structure of all active employees with detailed information.

**Required Permission:** `['employee-hierarchy']` with `['view']` action

**Authentication:** Required

**Query Parameters:** None

**Request Example:**
```http
GET /api/employee/employee-reporting-hierarchy/hierarchy_tree/
Authorization: Bearer <token>
```

**Process:**
1. Retrieves all active hierarchies
2. Identifies top-level employees (no manager or manager not in hierarchy)
3. Recursively builds tree structure for each top-level employee
4. Includes employee details, subordinate counts, and organizational info
5. Logs READ action to audit trail

**Success Response:**
- **Status Code:** 200 OK
- **Content:**
```json
{
  "filters_applied": {
    "company_id": null,
    "location_id": null,
    "department_id": null,
    "employee_id": null
  },
  "total_employees_in_tree": 150,
  "tree_data": [
    {
      "employee_id": "EMP001",
      "employee_name": "John Doe",
      "employee_photo": "http://example.com/media/photos/emp001.jpg",
      "hierarchy_level": 1,
      "is_active": true,
      "company_name": "Company A",
      "department_name": "Engineering",
      "appointment_location": "New York",
      "working_location": "New York",
      "designation": "VP Engineering",
      "subordinates": [
        {
          "employee_id": "EMP002",
          "employee_name": "Jane Smith",
          "hierarchy_level": 2,
          "subordinates": [],
          "direct_subordinates_count": 0,
          "total_subordinates_count": 0,
          ...
        }
      ],
      "direct_subordinates_count": 1,
      "total_subordinates_count": 1
    }
  ]
}
```

**Error Responses:**
- **500 Internal Server Error:** Error building tree
```json
  {
    "error": "Error building hierarchy tree: {error_message}"
  }
```

**Audit Log:**
- **Action:** READ
- **Model:** EmployeeReportingHierarchy
- **Record ID:** hierarchy_tree

---

### 6. GET /filtered_hierarchy_tree/
**Purpose:** Retrieve hierarchical tree structure filtered by company, location, department, or specific employee.

**Required Permission:** `['employee-hierarchy']` with `['view']` action

**Authentication:** Required

**Query Parameters:**
- `company` (required): Company ID
- `location` (optional): Location ID (filters by appointment or working location)
- `department` (optional): Department ID
- `employee` (optional): Employee ID (shows employee and all subordinates)

**Request Example:**
```http
GET /api/employee/employee-reporting-hierarchy/filtered_hierarchy_tree/?company=1&location=2&department=3
Authorization: Bearer <token>
```

**Process:**
1. Validates required company parameter
2. Builds filter query based on parameters
3. If employee specified: retrieves employee and all subordinates recursively
4. Otherwise: filters by company/location/department
5. Identifies top-level employees in filtered set
6. Recursively builds tree structure
7. Logs READ action to audit trail

**Special Employee Filtering:**
- When `employee` parameter provided, returns:
  - Upward chain (all managers above the employee)
  - Employee details
  - Downward tree (all subordinates below the employee)

**Success Response:**
- **Status Code:** 200 OK
- **Content (General Filter):**
```json
{
  "filters_applied": {
    "company_id": "1",
    "location_id": "2",
    "department_id": "3",
    "employee_id": null
  },
  "total_employees_in_tree": 45,
  "tree_data": [
    {
      "employee_id": "EMP001",
      "employee_name": "John Doe",
      "employee_photo": "http://example.com/media/photos/emp001.jpg",
      "hierarchy_level": 1,
      "subordinates": [...],
      "direct_subordinates_count": 5,
      "total_subordinates_count": 44,
      ...
    }
  ]
}
```

**Success Response (Employee-Specific):**
```json
{
  "filters_applied": {
    "company_id": "1",
    "location_id": null,
    "department_id": null,
    "employee_id": "EMP003"
  },
  "total_employees_in_tree": 15,
  "tree_data": {
    "employee_id": "EMP003",
    "upward_chain": [
      {
        "employee_id": "EMP001",
        "employee_name": "CEO Name",
        "hierarchy_level": 1,
        "designation": "CEO",
        ...
      },
      {
        "employee_id": "EMP002",
        "employee_name": "Manager Name",
        "hierarchy_level": 2,
        "designation": "Manager",
        ...
      }
    ],
    "employee_details": {
      "employee_id": "EMP003",
      "employee_name": "Employee Name",
      "hierarchy_level": 3,
      "designation": "Team Lead",
      ...
    },
    "downward_tree": [
      {
        "employee_id": "EMP004",
        "employee_name": "Subordinate Name",
        "subordinates": [...],
        ...
      }
    ]
  }
}
```

**Error Responses:**
- **400 Bad Request:** Missing company parameter
```json
  {
    "error": "company parameter is required"
  }
```
- **500 Internal Server Error:** Error building tree
```json
  {
    "error": "Error building hierarchy tree: {error_message}"
  }
```

**Audit Log:**
- **Action:** READ
- **Model:** EmployeeReportingHierarchy
- **Record ID:** filtered_hierarchy_tree_company_{id}_location_{id}_department_{id}_employee_{id}

---

### 7. POST /create_hierarchy/
**Purpose:** Create a new employee reporting hierarchy record with validation.

**Required Permission:** `['employee-hierarchy']` with `['create']` action

**Authentication:** Required

**Request Body:**
```json
{
  "employee": "EMP001",
  "manager": "EMP002",
  "hierarchy_level": 2,
  "is_active": true
}
```

**Required Fields:**
- `employee` (string): Employee ID
- `manager` (string): Manager's employee ID
- `hierarchy_level` (integer): Hierarchy level number

**Request Example:**
```http
POST /api/employee/employee-reporting-hierarchy/create_hierarchy/
Authorization: Bearer <token>
Content-Type: application/json

{
  "employee": "EMP001",
  "manager": "EMP002",
  "hierarchy_level": 2,
  "is_active": true
}
```

**Process:**
1. Validates request data
2. **Atomic Transaction:**
   - Checks for existing hierarchy on same level
   - Checks for existing hierarchy with same manager
   - Returns error if conflicts found
   - Creates new hierarchy record
3. Logs CREATE action to audit trail

**Validation Rules:**
- Cannot create hierarchy if employee already has active hierarchy on same level with same manager
- Cannot create hierarchy if employee already has active hierarchy on same level (different manager)
- Cannot create hierarchy if employee already has active hierarchy with same manager (different level)

**Success Response:**
- **Status Code:** 201 Created
- **Content:**
```json
{
  "id": 124,
  "employee": "EMP001",
  "manager": "EMP002",
  "hierarchy_level": 2,
  "is_active": true,
  "created_at": "2024-01-15T10:30:00Z",
  ...
}
```

**Error Responses:**
- **400 Bad Request:** Hierarchy already exists (same level and manager)
```json
  {
    "error": "Can not create Employee Hierarchy. Employee reporting hierarchy already exists on level - 2 with - Jane Smith - EMP002. Please enter a different manager or hierarchy level."
  }
```
- **400 Bad Request:** Hierarchy exists on same level
```json
  {
    "error": "Employee Reporting hierarchy already exists on level - 2 with - Jane Smith - EMP002. Please choose a different level"
  }
```
- **400 Bad Request:** Hierarchy exists with same manager
```json
  {
    "error": "Employee Reporting hierarchy already exists with Jane Smith - EMP002 on level - 2. Please choose a different Employee to add as a manager."
  }
```
- **400 Bad Request:** Validation errors
```json
  {
    "error": {
      "field_name": ["Error message"]
    }
  }
```

**Audit Log:**
- **Action:** CREATE
- **Model:** EmployeeReportingHierarchy
- **Record ID:** {new_hierarchy_id}
- **Changes:** Full hierarchy data

---

### 8. PUT /{pk}/update_hierarchy/
**Purpose:** Update an existing employee reporting hierarchy record.

**Required Permission:** `['employee-hierarchy']` with `['update']` action

**Authentication:** Required

**Path Parameters:**
- `pk` (integer): Hierarchy record ID

**Request Body:**
```json
{
  "employee": "EMP001",
  "manager": "EMP003",
  "hierarchy_level": 3,
  "is_active": true
}
```

**Request Example:**
```http
PUT /api/employee/employee-reporting-hierarchy/123/update_hierarchy/
Authorization: Bearer <token>
Content-Type: application/json

{
  "manager": "EMP003",
  "hierarchy_level": 3
}
```

**Process:**
1. Fetches hierarchy record by primary key
2. Captures old data for change tracking
3. Validates update data
4. **Atomic Transaction:**
   - Checks for conflicts with existing hierarchies
   - Excludes current manager when checking for same manager conflicts
   - Updates hierarchy record
   - Compares old and new data for changes
5. Logs UPDATE action to audit trail

**Validation Rules:**
- Cannot update if new combination creates conflicts (same level + same manager, same level with different manager, same manager with different level)
- Excludes current hierarchy's manager from conflict checks

**Success Response:**
- **Status Code:** 200 OK
- **Content:**
```json
{
  "id": 123,
  "employee": "EMP001",
  "manager": "EMP003",
  "hierarchy_level": 3,
  "is_active": true,
  "updated_at": "2024-01-16T09:15:00Z",
  ...
}
```

**Error Responses:**
- **400 Bad Request:** Hierarchy conflict
```json
  {
    "error": "Can not update Employee Hierarchy. Employee reporting hierarchy already exists..."
  }
```
- **400 Bad Request:** Validation errors
```json
  {
    "field_name": ["Error message"]
  }
```
- **404 Not Found:** Hierarchy record not found
```json
  {
    "error": "Error message"
  }
```

**Audit Log:**
- **Action:** UPDATE
- **Model:** EmployeeReportingHierarchy
- **Record ID:** {pk}
- **Changes:** Dictionary of changed fields

---

### 9. DELETE /{pk}/delete_hierarchy/
**Purpose:** Delete an employee reporting hierarchy record.

**Required Permission:** `['employee-hierarchy']` with `['delete']` action

**Authentication:** Required

**Path Parameters:**
- `pk` (integer): Hierarchy record ID

**Request Example:**
```http
DELETE /api/employee/employee-reporting-hierarchy/123/delete_hierarchy/
Authorization: Bearer <token>
```

**Process:**
1. Fetches hierarchy record by primary key
2. Captures data for audit logging
3. **Atomic Transaction:**
   - Deletes hierarchy record
4. Logs DELETE action to audit trail

**Success Response:**
- **Status Code:** 204 No Content

**Error Responses:**
- **404 Not Found:** Hierarchy record not found
```json
  {
    "error": "Error message"
  }
```

**Audit Log:**
- **Action:** DELETE
- **Model:** EmployeeReportingHierarchy
- **Record ID:** {pk}
- **Changes:** Full hierarchy data before deletion

---

### 10. POST /bulk_update_hierarchy/
**Purpose:** Bulk create or update multiple employee reporting hierarchies in a single transaction.

**Required Permission:** `['employee-hierarchy']` with `['update']` action

**Authentication:** Required

**Request Body:**
```json
{
  "hierarchy_updates": [
    {
      "employee_id": "EMP001",
      "manager_id": "EMP002",
      "hierarchy_level": 2
    },
    {
      "employee_id": "EMP003",
      "manager_id": "EMP001",
      "hierarchy_level": 3
    }
  ]
}
```

**Required Fields:**
- `hierarchy_updates` (array): List of hierarchy update objects
  - `employee_id` (string): Employee ID
  - `manager_id` (string, optional): Manager's employee ID
  - `hierarchy_level` (integer, optional): Hierarchy level (default: 1)

**Request Example:**
```http
POST /api/employee/employee-reporting-hierarchy/bulk_update_hierarchy/
Authorization: Bearer <token>
Content-Type: application/json

{
  "hierarchy_updates": [...]
}
```

**Process:**
1. Validates request data structure
2. **Atomic Transaction:**
   - Iterates through each hierarchy update
   - Gets or creates hierarchy record for employee
   - If exists: updates manager and hierarchy level
   - If new: creates with provided data
   - Logs individual CREATE or UPDATE actions
   - Collects successes and errors
3. Rolls back if all updates fail
4. Returns summary of results

**Success Response:**
- **Status Code:** 200 OK
- **Content:**
```json
{
  "message": "Successfully updated 2 hierarchies",
  "updated_hierarchies": [
    {
      "id": 1,
      "employee_id": "EMP001",
      "manager_id": "EMP002",
      "hierarchy_level": 2,
      "created": false
    },
    {
      "id": 2,
      "employee_id": "EMP003",
      "manager_id": "EMP001",
      "hierarchy_level": 3,
      "created": true
    }
  ],
  "errors": []
}
```

**Partial Success Response:**
```json
{
  "message": "Successfully updated 1 hierarchies",
  "updated_hierarchies": [...],
  "errors": [
    {
      "employee_id": "EMP999",
      "error": "Employee not found"
    }
  ]
}
```

**Error Responses:**
- **400 Bad Request:** Validation errors
```json
  {
    "field_name": ["Error message"]
  }
```
- **400 Bad Request:** All updates failed
```json
  {
    "error": "No hierarchies could be updated",
    "details": [...]
  }
```

**Audit Log:**
- **Action:** CREATE or UPDATE (per record)
- **Model:** EmployeeReportingHierarchy
- **Record ID:** {hierarchy_id}
- **Changes:** Includes 'BULK_CREATE' or 'BULK_UPDATE' action flag

---

### 11. POST /deactivate_hierarchy/
**Purpose:** Deactivate an active employee reporting hierarchy.

**Required Permission:** `['employee-hierarchy']` with `['update']` action

**Authentication:** Required

**Request Body:**
```json
{
  "pk": 123
}
```

**Required Fields:**
- `pk` (integer): Hierarchy record ID

**Request Example:**
```http
POST /api/employee/employee-reporting-hierarchy/deactivate_hierarchy/
Authorization: Bearer <token>
Content-Type: application/json

{
  "pk": 123
}
```

**Process:**
1. Validates pk parameter
2. Fetches active hierarchy record
3. **Atomic Transaction:**
   - Captures old data
   - Sets is_active to False
   - Saves record
   - Compares old and new data
4. Logs UPDATE action with DEACTIVATE flag

**Success Response:**
- **Status Code:** 200 OK
- **Content:**
```json
{
  "message": "Hierarchy deactivated successfully",
  "hierarchy_id": 123
}
```

**Error Responses:**
- **400 Bad Request:** Missing pk
```json
  {
    "error": "pk is required"
  }
```
- **404 Not Found:** Hierarchy not found or already inactive
```json
  {
    "error": "Error message"
  }
```

**Audit Log:**
- **Action:** UPDATE
- **Model:** EmployeeReportingHierarchy
- **Record ID:** {hierarchy_id}
- **Changes:** Includes 'DEACTIVATE' action flag and field changes

---

### 12. GET /hierarchy_analytics/
**Purpose:** Retrieve analytics and statistics about reporting hierarchy.

**Required Permission:** `['employee-hierarchy']` with `['analysis']` action

**Authentication:** Required

**Query Parameters:** None

**Request Example:**
```http
GET /api/employee/employee-reporting-hierarchy/hierarchy_analytics/
Authorization: Bearer <token>
```

**Process:**
1. Calculates total active employees in hierarchy
2. Counts total unique managers
3. Aggregates hierarchy level distribution
4. Counts employees without managers
5. Identifies top 5 managers with most subordinates
6. Calculates average span of control
7. Logs READ action to audit trail

**Success Response:**
- **Status Code:** 200 OK
- **Content:**
```json
{
  "total_employees": 150,
  "total_managers": 25,
  "hierarchy_levels": {
    "1": 5,
    "2": 15,
    "3": 50,
    "4": 80
  },
  "employees_without_manager": 5,
  "managers_with_most_subordinates": [
    {
      "manager__employee_id": "EMP001",
      "subordinate_count": 15
    },
    {
      "manager__employee_id": "EMP002",
      "subordinate_count": 12
    }
  ],
  "average_span_of_control": 6.5
}
```

**Audit Log:**
- **Action:** READ
- **Model:** EmployeeReportingHierarchy
- **Record ID:** analytics

---

### 13. GET /employees_by_level/
**Purpose:** Retrieve employees grouped by hierarchy level.

**Required Permission:** `['restricted']` with `['view']` action

**Authentication:** Required

**Query Parameters:**
- `level` (optional): Specific hierarchy level to filter

**Request Example:**
```http
GET /api/employee/employee-reporting-hierarchy/employees_by_level/?level=2
Authorization: Bearer <token>
```

**Process:**
1. Filters by level if provided, otherwise all levels
2. Filters active hierarchies only
3. Groups employees by hierarchy level
4. Includes employee and manager details
5. Logs READ action to audit trail

**Success Response:**
- **Status Code:** 200 OK
- **Content:**
```json
{
  "1": [
    {
      "employee_id": "EMP001",
      "employee_full_name": "John Doe",
      "manager_id": null,
      "manager_full_name": null
    }
  ],
  "2": [
    {
      "employee_id": "EMP002",
      "employee_full_name": "Jane Smith",
      "manager_id": "EMP001",
      "manager_full_name": "John Doe"
    }
  ]
}
```

**Audit Log:**
- **Action:** READ
- **Model:** EmployeeReportingHierarchy
- **Record ID:** by_level_{level} or by_level_all

---

## Helper Methods

### `_build_detailed_tree_node(request, employee_hierarchy, all_hierarchies, all_employee_ids)`
**Purpose:** Recursively build detailed tree node with complete employee information.

**Returns:** Dictionary with employee details, subordinates array, and counts.

### `_build_filtered_tree_node(request, employee_hierarchy, all_filtered_hierarchies, filtered_employee_ids)`
**Purpose:** Build tree node for filtered employees only.

**Returns:** Dictionary with employee details and subordinates within filtered set.

### `_build_employee_hierarchy_chain(request, employee_id, filtered_hierarchies)`
**Purpose:** Build complete hierarchy chain for specific employee (upward managers and downward subordinates).

**Returns:** Dictionary with upward_chain, employee_details, and downward_tree.

### `_get_employee_and_subordinates_hierarchy(employee_id, company_id, location_id, department_id)`
**Purpose:** Get hierarchy records for employee and all subordinates recursively with filters.

**Returns:** QuerySet of filtered hierarchies.

### `_get_all_subordinate_ids(manager_employee_id, all_hierarchies)`
**Purpose:** Recursively retrieve all subordinate employee IDs for a manager.

**Returns:** Set of subordinate employee IDs.

### `_get_changes(old_data, new_data)`
**Purpose:** Compare old and new data to identify changes for audit logging.

**Returns:** Dictionary of changed fields.

---

## Security & Access Control

### Permission Matrix

| Action | Permission Required | Scope |
|--------|-------------------|-------|
| View all hierarchies | `employee-hierarchy:view` | No filtering |
| View specific hierarchy | `restricted:view` | No filtering |
| View by employee | `restricted:view` | No filtering |
| View subordinates | `restricted:view` | No filtering |
| View hierarchy tree | `employee-hierarchy:view` | No filtering |
| View filtered tree | `employee-hierarchy:view` | No filtering |
| Create hierarchy | `employee-hierarchy:create` | No filtering |
| Update hierarchy | `employee-hierarchy:update` | No filtering |
| Delete hierarchy | `employee-hierarchy:delete` | No filtering |
| Bulk update | `employee-hierarchy:update` | No filtering |
| Deactivate hierarchy | `employee-hierarchy:update` | No filtering |
| View analytics | `employee-hierarchy:analysis` | Active records only |
| View by level | `restricted:view` | Active records only |

### Business Rule Enforcement
- No duplicate hierarchies (same employee + level + manager combination)
- Cannot have same manager on multiple levels for same employee
- Cannot have multiple managers on same level for same employee
- Transaction atomicity ensures data consistency

---

## Audit Logging

All operations are logged via `AuditLogMixin` with:
- **User:** Request user
- **Action:** CREATE/READ/UPDATE/DELETE
- **Model:** EmployeeReportingHierarchy
- **Record ID:** Affected record identifier or description
- **Changes:** Data changes for create/update/delete operations
- **Timestamp:** Automatic

---

## Notes

- All endpoints return JSON responses
- Query optimization uses `select_related()` for employee and manager relationships
- Recursive methods handle circular reference prevention
- Tree building includes comprehensive employee information (photo, designation, department, locations)
- Employee photos return absolute URLs via `request.build_absolute_uri()`
- Bulk operations support partial success with error collection
- Analytics calculations exclude inactive hierarchies
- Transaction rollback occurs if all bulk updates fail