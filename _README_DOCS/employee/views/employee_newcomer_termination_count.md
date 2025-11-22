# Employee Newcomer and Termination Count ViewSet Documentation

## Overview
ViewSet for tracking and analyzing employee movements (newcomers and separations) within specified time periods. Provides comprehensive filtering and counting capabilities for new hires, resignations, and terminations with detailed employee information.

## Base URL
`api/employee/employee-newcomer/`

## Authentication & Permissions
- **Authentication:** Required (inherited from viewsets.ModelViewSet)
- **Permissions:** Endpoint-specific (detailed per endpoint below)

---

## Endpoints

### 1. GET /count/
**Purpose:** Retrieve count and detailed list of newcomers and separated employees (resignations/terminations) for a specified date range with flexible filtering.

**Required Permission:** `['employee-list']` with `['analysis']` action

**Authentication:** Required

**Query Parameters:**
- `start_date` (required): Start date in YYYY-MM-DD format
- `end_date` (required): End date in YYYY-MM-DD format
- `company_id` (optional): Filter by company ID
- `location_id` (optional): Filter by working location ID
- `status_filter` (optional): Comma-separated employment statuses (e.g., 'resigned,terminated,active')
- `include_newcomers` (optional): Include newcomer data (default: 'true')
- `include_separations` (optional): Include separation data (default: 'true')

**Request Example:**
```http
GET /api/employee/employee-newcomer/count/?start_date=2024-01-01&end_date=2024-01-31&company_id=1&include_newcomers=true&include_separations=true
Authorization: Bearer <token>
```

**Request Example (With Status Filter):**
```http
GET /api/employee/employee-newcomer/count/?start_date=2024-01-01&end_date=2024-01-31&status_filter=resigned,terminated
Authorization: Bearer <token>
```

**Request Example (Only Newcomers):**
```http
GET /api/employee/employee-newcomer/count/?start_date=2024-01-01&end_date=2024-01-31&include_separations=false
Authorization: Bearer <token>
```

**Process:**
1. Validates required parameters (start_date, end_date)
2. Parses and validates date format (YYYY-MM-DD)
3. Validates date range (start_date ≤ end_date)
4. Parses optional filters (company, location, status)
5. **If include_newcomers is true:**
   - Queries employees with joining_date in date range
   - Applies company, location, and status filters
   - Extracts employee details with related data
   - Aggregates status counts
6. **If include_separations is true:**
   - Queries employees with 'resigned' status
   - Attempts to match with EmployeeResignation records
   - Queries employees with 'terminated' status
   - Attempts to match with CompanyTermination records
   - Applies status filter if provided
7. Compiles summary statistics and detailed lists
8. Returns comprehensive response

**Filtering Logic:**

**Newcomers Filtering:**
- Base: `employee_joining_date` between start_date and end_date
- Optional: Company ID match
- Optional: Working location match
- Optional: Employment status filter

**Separations Filtering:**
- Resigned: `employee_status = 'resigned'`
- Terminated: `employee_status = 'terminated'`
- Matches with resignation/termination records for additional details
- Optional: Company ID, location, status filters applied

**Success Response:**
- **Status Code:** 200 OK
- **Content:**
```json
{
  "date_range": {
    "start_date": "2024-01-01",
    "end_date": "2024-01-31"
  },
  "filters": {
    "company_id": "1",
    "location_id": null,
    "status_filter": [],
    "include_newcomers": true,
    "include_separations": true
  },
  "summary": {
    "total_employees": 25,
    "total_newcomers": 15,
    "total_separations": 10,
    "status_breakdown": {
      "active": 15,
      "resigned": 7,
      "terminated": 3
    }
  },
  "all_employees": [
    {
      "employee_id": "EMP001",
      "name": "John Doe",
      "department": "Engineering",
      "designation": "Software Engineer",
      "company": "Company A",
      "location": "New York",
      "joining_date": "2024-01-15",
      "employment_status": "active"
    },
    {
      "employee_id": "EMP002",
      "name": "Jane Smith",
      "department": "HR",
      "designation": "HR Manager",
      "company": "Company A",
      "location": "Boston",
      "resignation_reason": "Better opportunity",
      "submission_date": "2024-01-20",
      "status": "Approved",
      "employment_status": "resigned"
    },
    ...
  ],
  "newcomers": {
    "count": 15,
    "employees": [
      {
        "employee_id": "EMP001",
        "name": "John Doe",
        "department": "Engineering",
        "designation": "Software Engineer",
        "company": "Company A",
        "location": "New York",
        "joining_date": "2024-01-15",
        "employment_status": "active"
      },
      ...
    ]
  },
  "separations": {
    "count": 10,
    "employees": [
      {
        "employee_id": "EMP002",
        "name": "Jane Smith",
        "department": "HR",
        "designation": "HR Manager",
        "company": "Company A",
        "location": "Boston",
        "resignation_reason": "Better opportunity",
        "submission_date": "2024-01-20",
        "status": "Approved",
        "employment_status": "resigned"
      },
      {
        "employee_id": "EMP003",
        "name": "Bob Johnson",
        "department": "Sales",
        "designation": "Sales Rep",
        "company": "Company A",
        "location": "Chicago",
        "termination_type": "Performance",
        "termination_reason": "Poor performance",
        "initiation_date": "2024-01-10",
        "effective_date": "2024-01-25",
        "status": "Completed",
        "employment_status": "terminated"
      },
      ...
    ]
  }
}
```

**Response Structure Details:**

**date_range:** Applied date filter range

**filters:** All filters applied to the query

**summary:**
- `total_employees`: Combined count of newcomers and separations
- `total_newcomers`: Count of employees who joined in date range
- `total_separations`: Count of resigned/terminated employees
- `status_breakdown`: Count by employment status

**all_employees:** Combined list of all employees (newcomers + separations)

**newcomers:**
- `count`: Number of newcomers
- `employees`: Array of newcomer details
  - Common fields: employee_id, name, department, designation, company, location, joining_date, employment_status

**separations:**
- `count`: Number of separations
- `employees`: Array of separation details
  - **Resigned employees:**
    - Additional fields: resignation_reason, submission_date, status
  - **Terminated employees:**
    - Additional fields: termination_type, termination_reason, initiation_date, effective_date, status

**Error Responses:**
- **400 Bad Request:** Missing required parameters
```json
  {
    "error": "start_date and end_date are required parameters",
    "format": "Use YYYY-MM-DD format"
  }
```
- **400 Bad Request:** Invalid date format
```json
  {
    "error": "Invalid date format. Use YYYY-MM-DD format"
  }
```
- **400 Bad Request:** Invalid date range
```json
  {
    "error": "start_date cannot be greater than end_date"
  }
```
- **500 Internal Server Error:** Server error
```json
  {
    "error": "An error occurred while processing the request",
    "detail": "Error message"
  }
```

---

## Data Models Integration

### EmployeeBasicInformation
Primary model for employee data.

**Key Fields Used:**
- `employee_id`: Unique employee identifier
- `employee_joining_date`: Date employee joined company
- `employee_status`: Current employment status
- `employee_company`: Foreign key to company
- `employee_working_location`: Foreign key to location
- `employee_department`: Foreign key to department
- `employee_designation`: Foreign key to designation

### EmployeeResignation
Model for resignation records (optional).

**Key Fields Used:**
- `employee`: Foreign key to EmployeeBasicInformation
- `resignation_reason`: Reason for resignation
- `submission_date`: Date resignation was submitted
- `status`: Resignation status (Pending/Approved/Rejected)

### CompanyTermination
Model for termination records (optional).

**Key Fields Used:**
- `employee`: Foreign key to EmployeeBasicInformation
- `termination_type`: Type of termination
- `termination_reason`: Reason for termination
- `initiation_date`: Date termination was initiated
- `effective_date`: Date termination became effective
- `status`: Termination status

---

## Filtering Behavior

### Include/Exclude Controls

**include_newcomers (default: true)**
- `true`: Includes employees who joined during date range
- `false`: Excludes newcomer data from response

**include_separations (default: true)**
- `true`: Includes resigned and terminated employees
- `false`: Excludes separation data from response

### Status Filter Logic
- Applied to both newcomers and separations
- Case-insensitive matching
- Comma-separated list (e.g., 'active,resigned,terminated')
- Empty or omitted: No status filtering applied

### Resignation/Termination Record Matching
- System attempts to match employee status with formal records
- If formal record found: Includes detailed information
- If no formal record found: Shows status as 'Manual' with limited details
- This handles cases where status changed without formal process

---

## Use Cases

### Example 1: Monthly Newcomer Report
```http
GET /count/?start_date=2024-01-01&end_date=2024-01-31&include_separations=false
```
Returns only new hires for January 2024.

### Example 2: Attrition Analysis
```http
GET /count/?start_date=2024-01-01&end_date=2024-12-31&include_newcomers=false&status_filter=resigned,terminated
```
Returns only separations (resigned and terminated) for 2024.

### Example 3: Department-Specific Report
```http
GET /count/?start_date=2024-01-01&end_date=2024-03-31&company_id=1&location_id=5
```
Returns all movements for specific company and location in Q1 2024.

### Example 4: Active Newcomers Only
```http
GET /count/?start_date=2024-01-01&end_date=2024-01-31&status_filter=active&include_separations=false
```
Returns only new hires who are currently active.

---

## Security & Access Control

### Permission Requirements
- **Permission:** `employee-list:analysis`
- **Access Level:** Typically requires HR or management role
- **Scope:** No automatic filtering applied; all employees in company/location scope returned

---

## Data Optimization

### Query Optimization
- Uses `select_related()` for related models (department, designation, company)
- Reduces N+1 query problems
- Loads related data in single query

### Related Models Loaded
- employee_department
- employee_designation
- employee_company
- employee_working_location

---

## Response Data Notes

### Null Handling
- Related fields return `None` if not set
- Date fields return `None` if not available
- Uses `getattr()` for optional fields to prevent AttributeError

### Date Formatting
- All dates formatted as YYYY-MM-DD strings
- Consistent format across newcomers and separations

### Status Field
- `employment_status`: Current status from EmployeeBasicInformation
- `status`: Process status from resignation/termination record
  - Values: 'Pending', 'Approved', 'Rejected', 'Completed', 'Manual'
  - 'Manual' indicates no formal record exists

---

## Notes

- All endpoints return JSON responses
- Date range is inclusive (includes both start_date and end_date)
- Separation data includes all employees with resigned/terminated status, regardless of date range
- Newcomer filtering based on `employee_joining_date` field
- Status matching is case-insensitive
- Combined employee list (`all_employees`) may contain duplicates if an employee appears in multiple categories
- Location field uses `employee_working_location` (adjust if using appointment location)
- System handles missing resignation/termination records gracefully