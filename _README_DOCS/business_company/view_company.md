# Business Company ViewSets - Quick Reference

## Overview
Collection of ViewSets for managing company structure: industries, companies, locations, departments, department types, designations, and employee ID settings.

---

## Table of Contents
1. [IndustryViewSet](#industryviewset)
2. [CompanyViewSet](#companyviewset)
3. [CompanyLocationViewSet](#companylocationviewset)
4. [CompanyDepartmentTypeViewSet](#companydepartmenttypeviewset)
5. [CompanyDepartmentViewSet](#companydepartmentviewset)
6. [DesignationViewSet](#designationviewset)
7. [EmployeeIDSettings](#employeeidsettings)

---

## IndustryViewSet

### Endpoints

| Endpoint | Method | Permission | Description |
|----------|--------|------------|-------------|
| `/fetch-all` | GET | `company.view` OR `industry.view` | Get all industries |
| `/{pk}/fetch-industry` | GET | `restricted.view` | Get single industry |
| `/create` | POST | `industry.create` | Create industry |
| `/{pk}/update` | PUT | `industry.update` | Update industry |
| `/{pk}/delete` | DELETE | `industry.delete` | Delete industry |

### Quick Example
```python
# Create industry
POST /industries/create
{
    "name": "Technology",
    "description": "Tech industry"
}
```

---

## CompanyViewSet

### Endpoints

| Endpoint | Method | Permission | Description |
|----------|--------|------------|-------------|
| `/fetch-all` | GET | Multiple | Get all companies (filtered by user) |
| `/{pk}/fetch-company` | GET | - | Get single company |
| `/create` | POST | `company.create` | Create company |
| `/{pk}/update` | PUT | `company.update` | Update company |
| `/{pk}/delete` | DELETE | `company.delete` | Delete company |

### Features
- Automatic file cleanup on delete (logos, favicon)
- Auto-sets status to 'ACTIVE' if not provided
- User permission-based filtering

### Example
```python
# Create company
POST /companies/create
{
    "name": "Acme Corp",
    "short_name": "ACME",
    "company_type": "PRIVATE",
    "industry": "industry_id"
}
```

---

## CompanyLocationViewSet

### Endpoints

| Endpoint | Method | Permission | Description |
|----------|--------|------------|-------------|
| `/fetch-all` | GET | Multiple | Get all locations (filtered by user) |
| `/{pk}/fetch-location` | GET | - | Get single location |
| `/create` | POST | `company-location.create` | Create location |
| `/{pk}/update` | PUT | `company-location.update` | Update location |
| `/{pk}/delete` | DELETE | `company-location.delete` | Delete location |

### Example
```python
# Create location
POST /locations/create
{
    "company": "company_id",
    "name": "Main Office",
    "location_type": "HEAD_OFFICE",
    "address": "123 Main St"
}
```

---

## CompanyDepartmentTypeViewSet

### Endpoints

| Endpoint | Method | Permission | Description |
|----------|--------|------------|-------------|
| `/fetch-all` | GET | `company-department.view` OR `company-department-type.view` | Get all department types |
| `/{pk}/fetch-department-type` | GET | `restricted.view` | Get single type |
| `/create` | POST | `company-department-type.create` | Create type |
| `/{pk}/update` | PUT | `company-department-type.update` | Update type |
| `/{pk}/delete` | DELETE | `company-department-type.delete` | Delete type |

### Example
```python
# Create department type
POST /department-types/create
{
    "company": "company_id",
    "department_type": "Engineering"
}
```

---

## CompanyDepartmentViewSet

### Basic CRUD Endpoints

| Endpoint | Method | Permission | Description |
|----------|--------|------------|-------------|
| `/fetch-all` | GET | Multiple | Get all departments |
| `/{pk}/fetch-department` | GET | - | Get single department |
| `/create` | POST | `company-department.create` | Create department |
| `/{pk}/update` | PUT | `company-department.update` | Update department |
| `/{pk}/delete` | DELETE | `company-department.delete` | Delete department |

### Employee Management Endpoints

#### 1. Get Department Employees
**Endpoint:** `GET /{pk}/get-department-employees`

**Query Parameters:**
- `status` - Filter by status (default: 'Active')
- `search` - Search by name or employee ID

**Response:**
```json
{
    "department": {...},
    "total_employees": 15,
    "employees": [...]
}
```

---

#### 2. Get All Designations for Department
**Endpoint:** `GET /{pk}/all-designations`

Returns department-specific and general designations.

---

#### 3. Assign Employee to Department
**Endpoint:** `POST /assign-employee-department`

**Request:**
```json
{
    "employee_id": "emp_id",
    "department_id": "dept_id",
    "designation_id": "desig_id",  // Optional
    "company_id": "company_id"     // Optional validation
}
```

**Features:**
- Validates employee and department belong to same company
- Optional designation assignment
- Company-level validation if company_id provided

---

#### 4. Remove Employee from Department
**Endpoint:** `POST /remove-employee-from-department`

**Request:**
```json
{
    "employee_id": "emp_id",
    "department_id": "dept_id"
}
```

Removes department and optionally designation assignment.

---

#### 5. Bulk Assign Employees
**Endpoint:** `POST /bulk-assign-employees-department`

**Request:**
```json
{
    "employee_ids": ["emp1", "emp2", "emp3"],
    "department_id": "dept_id",
    "designation_id": "desig_id",  // Optional
    "company_id": "company_id"     // Optional
}
```

**Response:**
```json
{
    "message": "Bulk assignment completed",
    "summary": {
        "total_requested": 10,
        "successfully_assigned": 8,
        "skipped_different_companies": 2,
        "designation_assigned": true
    },
    "updated_employees": [...],
    "skipped_employees": [...]
}
```

---

#### 6. Bulk Create Departments
**Endpoint:** `POST /bulk-create`

**Request:**
```json
{
    "company": 9,
    "company_location": 14,
    "departments": [
        {
            "name": "Engineering",
            "department_type": ["Software", "Hardware"],
            "description": "Tech department",
            "parent_department": null,
            "department_id_prefix": "ENG"
        }
    ]
}
```

---

### Analysis Endpoints

#### 7. Department Analysis
**Endpoint:** `GET /department-analysis?company_id=X`

**Response:**
```json
{
    "company": {...},
    "summary": {
        "total_departments": 25,
        "root_departments": 5,
        "total_company_employees": 150,
        "employees_with_departments": 140
    },
    "location_distribution": {...},
    "departments": [...]
}
```

---

#### 8. Hierarchy Structure
**Endpoint:** `GET /hierarchy-structure?company_id=X`

Returns tree structure of departments with parent-child relationships.

**Response:**
```json
{
    "company": {...},
    "statistics": {
        "total_departments": 25,
        "max_hierarchy_depth": 3
    },
    "hierarchy": [
        {
            "id": "dept1",
            "name": "Engineering",
            "children": [
                {
                    "id": "dept2",
                    "name": "Software",
                    "children": []
                }
            ]
        }
    ]
}
```

---

#### 9. Department Hierarchy Position
**Endpoint:** `GET /{pk}/hierarchy-position`

Shows specific department's position in hierarchy with ancestors, children, and siblings.

---

## DesignationViewSet

### Basic CRUD Endpoints

| Endpoint | Method | Permission | Description |
|----------|--------|------------|-------------|
| `/fetch-all` | GET | Multiple | Get all designations |
| `/{pk}/fetch-designation` | GET | - | Get single designation |
| `/create` | POST | `designation.create` | Create designation |
| `/{pk}/update` | PUT | `designation.update` | Update designation |
| `/{pk}/delete` | DELETE | `designation.delete` | Delete designation |

### Employee Management Endpoints

#### 1. Assign Employee Designation
**Endpoint:** `POST /assign-employee-designation`

**Request:**
```json
{
    "employee_id": "emp_id",
    "designation_id": "desig_id"
}
```

---

#### 2. Remove Employee Designation
**Endpoint:** `POST /remove-employee-designation`

Sets employee designation to null.

---

#### 3. Get Employees with Designation
**Endpoint:** `GET /{pk}/get-employees-designation`

Returns all active employees with specific designation.

---

#### 4. Get by Department
**Endpoint:** `GET /by-department/{department_id}`

Returns designations for specific department (including general ones).

---

#### 5. Bulk Assign Designations
**Endpoint:** `POST /bulk-assign-employees`

**Request:**
```json
{
    "employee_ids": ["emp1", "emp2"],
    "designation_id": "desig_id"
}
```

---

#### 6. Bulk Create Designations
**Endpoint:** `POST /bulk-create`

**Request:**
```json
{
    "designations": [
        {
            "company": 1,
            "department": 2,
            "title": "Senior Developer",
            "designation_weight": 10,
            "is_management": false,
            "is_executive": false
        }
    ]
}
```

**Features:**
- Validates all before creating any
- Transaction safety (all or nothing)
- Detailed error reporting

---

## EmployeeIDSettings

### Core Endpoints

#### 1. Create Settings
**Endpoint:** `POST /`

**Request:**
```json
{
    "company": "company_id",
    "id_format": "{LOCATION}-{DEPARTMENT}-{NUMBER}",
    "starting_number": 1001,
    "number_digits": 4
}
```

---

#### 2. Update Settings
**Endpoint:** `PUT /{pk}`

---

#### 3. Generate Employee ID
**Endpoint:** `POST /generate-employee-id`

**Request:**
```json
{
    "location_id": "loc_id",
    "department_id": "dept_id",  // Optional
    "company_id": "company_id"   // Optional
}
```

**Response:**
```json
{
    "employee_id": "NYC-ENG-1001",
    "location": "New York Office",
    "department": "Engineering",
    "company": "Acme Corp"
}
```

---

#### 4. Preview Format
**Endpoint:** `POST /preview`

**Request:**
```json
{
    "location_id": "loc_id",
    "department_id": "dept_id"  // Optional
}
```

Shows what next ID would be without generating it.

---

### Analysis Endpoints

#### 5. Analyze Existing IDs
**Endpoint:** `GET /{pk}/analyze-existing-ids`

Analyzes all existing employee IDs for location/department combinations.

---

#### 6. Analyze Specific Combination
**Endpoint:** `POST /analyze-specific-combination`

**Request:**
```json
{
    "location_id": "loc_id",
    "department_id": "dept_id"  // Optional
}
```

---

#### 7. Validate Settings
**Endpoint:** `POST /{pk}/validate-settings`

Tests settings configuration with sample data.

---

### Utility Endpoints

#### 8. Get Company Locations
**Endpoint:** `GET /company-locations/{company_id}`

Returns all locations for a company.

---

#### 9. Get Company Departments
**Endpoint:** `GET /company-departments/{company_id}`

Returns all departments for a company.

---

#### 10. Sync with Existing Data
**Endpoint:** `POST /{pk}/sync-with-existing-data`

Synchronizes settings with existing employee records.

---

## Common Features

### All ViewSets Include:
✅ Audit logging for all operations  
✅ Transaction safety with `transaction.atomic()`  
✅ Permission-based access control  
✅ User-based data filtering (where applicable)  
✅ Comprehensive error handling  

### Audit Actions Logged:
- `CREATE` - New records
- `READ` - View operations
- `UPDATE` - Modifications
- `DELETE` - Deletions

---

## Error Responses

### 400 Bad Request
```json
{
    "error": "Error message",
    "details": {...}
}
```

### 404 Not Found
```json
{
    "error": "Resource not found"
}
```

### 500 Internal Server Error
```json
{
    "error": "An error occurred",
    "details": "Error details"
}
```

---

## Best Practices

### 1. Department Hierarchy
```python
# ✅ CORRECT - Build hierarchy bottom-up
# Create parent first
POST /departments/create {"name": "Engineering"}

# Then create children
POST /departments/create {
    "name": "Software",
    "parent_department": "engineering_id"
}
```

### 2. Bulk Operations
```python
# ✅ CORRECT - Handle partial success
result = bulk_assign_employees(...)
if result['failed'] > 0:
    # Handle failed assignments
    process_errors(result['skipped_employees'])
```

### 3. Employee ID Generation
```python
# ✅ CORRECT - Preview before generating
preview = POST /employee-id-settings/preview
# Review format
id = POST /employee-id-settings/generate-employee-id
```

### 4. Company Validation
```python
# ✅ CORRECT - Include company_id for strict validation
POST /assign-employee-department
{
    "employee_id": "emp1",
    "department_id": "dept1",
    "company_id": "company1"  // Validates all belong to same company
}
```

---

## Notes

- All operations use `transaction.atomic()` for data consistency
- File uploads (logos) automatically cleaned on delete
- Hierarchy depth limited to 20 levels for safety
- Bulk operations may have partial success - check response details
- Employee ID settings are company-specific
- Department types can have multiple types per department