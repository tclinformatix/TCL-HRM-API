# Employee Work Schedule ViewSet Documentation

## Overview
The `EmployeeWorkScheduleViewSet` is a custom Django REST Framework ViewSet that manages employee work schedules with CRUD operations, permission controls, and comprehensive audit logging.

## Dependencies
```python
from audit.models import CRUDLog
from rest_framework import viewsets, serializers, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import AllowAny, IsAuthenticated
from django.db import transaction
from django.utils import timezone
import uuid
from .serializers import EmployeeWorkScheduleSerializer
from .models import EmployeeWorkSchedule, EmployeeBasicInformation
from manage_permissions.manage_permission_decorators import require_permission
```

## Class: EmployeeWorkScheduleViewSet

### Configuration
- **Base Class:** `viewsets.ModelViewSet`
- **Queryset:** `EmployeeWorkSchedule.objects.all()`
- **Serializer:** `EmployeeWorkScheduleSerializer`
- **Permission Classes:** `[IsAuthenticated]`

---

## Helper Methods

#### 1. `get_client_info(request)`
**Purpose:** Extract client IP address and user agent from request for logging.

**Returns:** Dictionary with `ip_address` and `user_agent`

---

#### 2. `create_log(request, action, model_name, record_id=None, changes=None)`
**Purpose:** Create audit log entry for CRUD operations.

**Parameters:**
- `request`: HTTP request object
- `action`: String - CRUD action type (CREATE, READ, UPDATE, DELETE)
- `model_name`: String - Name of the model
- `record_id`: Optional - Record identifier
- `changes`: Optional - Dictionary of changes made

---

## API Endpoints

#### 1. `create_employee_schedule(request, employee_code)`
**Endpoint:** `POST /api/employee/employee-work-schedule/{employee_code}/create`

**Permissions:** `['employee-list', 'add-employee']` with `['create', 'update']`

**Purpose:** Create a new work schedule for a specific employee.

**URL Parameters:**
- `employee_code`: Employee ID

**Request Body:** Schedule data (effective_from, effective_to, workshift, etc.)

**Returns:**
- **201 Created:** Schedule created successfully
- **404 Not Found:** Employee not found
- **400 Bad Request:** Validation errors

---

#### 2. `update_employee_schedule(request, employee_code)`
**Endpoint:** `PUT /api/employee/employee-work-schedule/{employee_code}/update`

**Permissions:** `['employee-list']` with `['update']`

**Purpose:** Update existing work schedule for an employee.

**URL Parameters:**
- `employee_code`: Employee ID

**Request Body:** Partial schedule data to update

**Returns:**
- **200 OK:** Schedule updated successfully
- **404 Not Found:** No schedule found
- **400 Bad Request:** Validation errors

**Logging:** Includes before/after changes and updated fields

---

#### 3. `delete_employee_schedule(request, employee_code)`
**Endpoint:** `DELETE /api/employee/employee-work-schedule/{employee_code}/delete`

**Permissions:** `['restricted']` with `['view']`

**Purpose:** Delete an employee's work schedule.

**URL Parameters:**
- `employee_code`: Employee ID

**Returns:**
- **204 No Content:** Schedule deleted successfully
- **404 Not Found:** No schedule found
- **400 Bad Request:** Error occurred

---

#### 4. `get_current_schedule(request, employee_code)`
**Endpoint:** `GET /api/employee/employee-work-schedule/{employee_code}/current`

**Permissions:** `['analytics', 'employee-list']` with `['view']`

**Purpose:** Retrieve current work schedule for a specific employee.

**URL Parameters:**
- `employee_code`: Employee ID

**Returns:**
- **200 OK:** Schedule data
- **404 Not Found:** No current schedule found
- **400 Bad Request:** Error occurred

---

#### 5. `get_all_employees_schedules(request)`
**Endpoint:** `GET /api/employee/employee-work-schedule/all-employees-schedules`

**Permissions:** `['restricted']` with `['view']`

**Purpose:** Retrieve all work schedules across all employees with filtering options.

**Query Parameters:**

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `current_only` | Boolean | No | Filter for current schedules only (default: false) |
| `start_date` | Date (YYYY-MM-DD) | No | Filter schedules starting from this date |
| `end_date` | Date (YYYY-MM-DD) | No | Filter schedules ending by this date |
| `workshift_id` | Integer | No | Filter by specific workshift |
| `employee_code` | String | No | Filter by specific employee |
| `company_id` | Integer | No | Filter by company |

**Returns:**
- **200 OK:** Schedules with summary data
- **400 Bad Request:** Error occurred

**Response Structure:**
```python
{
    'summary': {
        'total_schedules': int,
        'total_employees': int,
        'filters_applied': {...}
    },
    'schedules': [...]  # or paginated results
}
```

---

## Usage Examples

### Create Schedule
```python
POST /api/employee/employee-work-schedule/EMP001/create
{
    "workshift": 1,
    "effective_from": "2025-01-01",
    "effective_to": "2025-12-31",
    "is_current": true
}
```

### Update Schedule
```python
PUT /api/employee/employee-work-schedule/EMP001/update
{
    "workshift": 2,
    "effective_to": "2025-06-30"
}
```

### Get Current Schedule
```python
GET /api/employee/employee-work-schedule/EMP001/current
```

### Get All Schedules with Filters
```python
GET /api/emoployee/employee-work-schedule/all-employees-schedules?current_only=true&company_id=1
```

---

## Features

### Audit Logging
All CRUD operations are automatically logged with:
- User information
- IP address and user agent
- Timestamp
- Action type (CREATE, READ, UPDATE, DELETE)
- Changes made (before/after for updates)

### Transaction Management
Create, update, and delete operations use database transactions for data integrity.

### Permission Control
All endpoints require specific permissions defined by `@require_permission` decorator.

### Error Handling
All endpoints include try-except blocks with appropriate error responses.

---

## Notes

**Overlapping Schedule Check:** Currently commented out in `create_employee_schedule` method. Uncomment if validation is needed.

**Current Schedule Logic:** The `update` and `delete` methods use `.first()` to get the schedule, not filtered by current date.