# WorkShift ViewSet Documentation

## Overview
ViewSet for managing work shifts with CRUD operations, time settings, and bulk employee assignment.

## Endpoints

## Base URl: api/service_attendance/workshifts/

### 1. GET /get-workshifts/
**Purpose:** List all work shifts with optional filtering.

**Query Parameters:**
- `company`: Filter by company ID
- `department`: Filter by department ID
- `location`: Filter by location ID
- `is_night_shift`: Filter by night shift status (true/false)

**Returns:** List of work shifts matching filters

---

### 2. GET /{id}/detail/
**Purpose:** Get details of a specific work shift.

**Parameters:**
- `id`: Work shift ID (URL parameter)

**Returns:** Single work shift details

---

### 3. POST /create-workshift/
**Purpose:** Create a new work shift.

**Body:** Work shift data (validated by serializer)

**Process:**
- Validates input data
- Creates work shift in transaction
- Logs creation action

**Returns:** Created work shift data

---

### 4. PATCH /{id}/update-workshift/
**Purpose:** Partially update an existing work shift.

**Parameters:**
- `id`: Work shift ID (URL parameter)

**Body:** Fields to update (partial)

**Process:**
- Stores original data
- Validates changes
- Updates in transaction
- Logs before/after changes

**Returns:** Updated work shift data

---

### 5. DELETE /{id}/delete-workshift/
**Purpose:** Delete a work shift.

**Parameters:**
- `id`: Work shift ID (URL parameter)

**Process:**
- Disables attendance schedules for all associated companies
- Deletes work shift in transaction
- Logs deletion with original data

**Returns:** 204 No Content

---

### 6. PATCH /{id}/update-time-settings/
**Purpose:** Update time-related settings for work shift.

**Parameters:**
- `id`: Work shift ID (URL parameter)

**Body:**
- `start_time`: Shift start time
- `end_time`: Shift end time
- `break_duration_minutes`: Break duration
- `flexible_hours`: Flexible hours flag
- `grace_period_minutes`: Grace period
- `is_night_shift`: Night shift flag

**Validation:**
- Break duration and grace period must be integers
- End time must be after start time (for day shifts)
- 24-hour shifts allowed when start equals end

**Returns:** Updated time settings

---

### 7. PATCH /{id}/grace-period/
**Purpose:** Update grace period for a work shift.

**Parameters:**
- `id`: Work shift ID (URL parameter)

**Body:**
- `grace_period_minutes`: Integer (0-120)

**Validation:**
- Must be integer between 0 and 120 minutes

**Returns:** Updated grace period value

---

### 8. GET /fetch-employees-workschedule/
**Purpose:** Fetch employees and their work schedules.

**Query Parameters:**
- `company_id`: Company ID (required)
- `location_id`: Filter by location (optional)
- `department_id`: Filter by department (optional)

**Process:**
- Validates company, location, department
- Gets employees based on filters
- Fetches work schedule for each employee
- Collects errors for employees without schedules

**Returns:** Array of employee and work schedule pairs with errors list

---

### 9. PUT /bulk-employee-workshift/
**Purpose:** Bulk assign work shift to multiple employees.

**Body:**
- `workshift_id`: Work shift to assign (required)
- `employee_id_list`: Array of employee IDs (required)
- `effective_from`: Start date YYYY-MM-DD (required)
- `effective_to`: End date YYYY-MM-DD (required)
- `is_current`: Current schedule flag (default: false)

**Process:**
- Validates all required fields
- Converts dates to date objects
- For each employee:
  - Gets or creates work schedule
  - Updates with new shift and dates
  - Saves changes
- Collects success and error results

**Returns:** Updated work schedules and errors list

---

## Utility Methods

### get_client_info
**Purpose:** Extract client IP and user agent for logging.

**Returns:** Dictionary with ip_address and user_agent

---

### create_log
**Purpose:** Create CRUD audit log entry.

**Parameters:**
- `action`: CREATE/READ/UPDATE/DELETE
- `model_name`: Model being modified
- `record_id`: Record identifier
- `changes`: Change details dictionary

---

### get_queryset
**Purpose:** Filter work shifts based on user's company and location access.

**Returns:** Filtered queryset or empty queryset

---

## Features
- Permission-based access control on all endpoints
- Transaction support for data integrity
- Comprehensive CRUD logging
- Client information tracking
- Error handling with detailed messages
- Bulk operations support