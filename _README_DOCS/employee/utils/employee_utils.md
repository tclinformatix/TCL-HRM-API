# Employee Utils Documentation

## Overview
The `EmployeeUtils` class provides utility functions for managing user account creation and updates for employees. It handles the automatic generation of usernames and passwords based on employee and company information, with support for both instance-based and static method calls.

## Dependencies
```python
from django.contrib.auth import get_user_model
from employee.models import EmployeeBasicInformation
from business_company.models import Company
from rest_framework import status
```

## Class: EmployeeUtils

### Constructor

#### `__init__(request)`
**Purpose:** Initialize the EmployeeUtils instance with a request object.

**Parameters:**
- `request`: HTTP request object containing employee and company data

---

### Methods Overview

#### 1. `create_user_account()`
**Purpose:** Create or verify user account for an employee using instance request data.

**Parameters:** None (uses `self.request`)

**Request Data Required:**

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `employee_id` | String | Yes | Employee ID to create user account for |
| `company_id` | Integer | Yes | Company ID associated with the employee |

**Returns:** Tuple of (response_dict, status_code)

**Response Structure:**

**Success Response:**
```python
(
    {'success': 'Created new user for employee: {username}'},
    status.HTTP_201_CREATED
)
# OR
(
    {'success': 'Already Exists'},
    status.HTTP_201_CREATED
)
```

**Error Response:**
```python
(
    {'error': 'Company Id or Employee Id must be provided'},
    status.HTTP_400_BAD_REQUEST
)
# OR
(
    {'error': 'Error creating user account for employee id: {employee_id}'},
    status.HTTP_500_INTERNAL_SERVER_ERROR
)
```

**Behavior:**
- Extracts `employee_id` and `company_id` from request data
- Validates that both parameters are provided
- Retrieves employee from database using company and employee ID
- Generates username from employee ID (stripped of whitespace)
- Generates password in format: `{company_prefix}@{employee_id}`
- Checks if user already exists by `employee_profile_id`
- If user exists: Returns "Already Exists" message
- If user doesn't exist: Creates new user with generated credentials
- Sets user as verified, active, and not blocked

**User Account Details:**
- **Username:** Employee ID (whitespace stripped)
- **Password:** `{company_employee_id_prefix}@{employee_id}`
- **is_verified:** True
- **is_active:** True
- **is_blocked:** False
- **employee_profile:** Linked to EmployeeBasicInformation object

---

#### 2. `create_user_account_static(employee_id, company_id)` (Static Method)
**Purpose:** Create or update user account for an employee using direct parameters. This is the recommended method for programmatic user creation.

**Decorator:** `@staticmethod`

**Parameters:**
- `employee_id`: String - Employee ID to create/update user account for
- `company_id`: Integer - Company ID associated with the employee

**Returns:** Tuple of (response_dict, status_code)

**Response Structure:**

**Success Response:**
```python
(
    {'success': 'Created new user for employee: {username}'},
    status.HTTP_201_CREATED
)
# OR
(
    {'success': 'Updated user for employee: {username}'},
    status.HTTP_201_CREATED
)
```

**Error Response:**
```python
(
    {'error': 'Company Id or Employee Id must be provided'},
    status.HTTP_400_BAD_REQUEST
)
# OR
(
    {'error': 'Error creating user account for employee id: {employee_id}'},
    status.HTTP_500_INTERNAL_SERVER_ERROR
)
```

**Behavior:**
- Validates that both `employee_id` and `company_id` are provided
- Retrieves company object from database
- Retrieves employee from database using company and employee ID filter
- Generates username from employee ID (stripped of whitespace)
- Generates password in format: `{company_prefix}@{employee_id}`
- Checks if user already exists by `employee_profile_id`
- **If user exists:**
  - Updates username to current employee ID
  - Resets password to generated format
  - Sets `is_verified=True`, `is_active=True`, `is_blocked=False`
  - Saves updated user
  - Returns "Updated user" message
- **If user doesn't exist:**
  - Creates new user with generated credentials
  - Sets `is_verified=True`, `is_active=True`, `is_blocked=False`
  - Saves new user
  - Returns "Created new user" message

**Key Differences from Instance Method:**
- Can be called without instantiating the class
- Updates existing users instead of just checking existence
- More suitable for batch operations and background tasks

**User Account Details:**
- **Username:** Employee ID (whitespace stripped)
- **Password:** `{company_employee_id_prefix}@{employee_id}`
- **is_verified:** True (always set)
- **is_active:** True (always set)
- **is_blocked:** False (always set)
- **employee_profile:** Linked to EmployeeBasicInformation object

---

## Usage Examples

### Instance Method Usage
```python
from rest_framework.views import APIView
from employee.utils import EmployeeUtils

class CreateUserAccountView(APIView):
    def post(self, request):
        utils = EmployeeUtils(request)
        response, status_code = utils.create_user_account()
        return Response(response, status=status_code)
```

**Request Example:**
```json
{
    "employee_id": "EMP001",
    "company_id": 1
}
```

**Success Response:**
```json
{
    "success": "Created new user for employee: EMP001"
}
```

---

### Static Method Usage
```python
from employee.utils import EmployeeUtils

# Create user account programmatically
response, status_code = EmployeeUtils.create_user_account_static(
    employee_id="EMP001",
    company_id=1
)

if status_code == status.HTTP_201_CREATED:
    print(response['success'])
else:
    print(response['error'])
```

---

### Batch User Creation
```python
from employee.utils import EmployeeUtils
from employee.models import EmployeeBasicInformation

# Create user accounts for all employees in a company
company_id = 1
employees = EmployeeBasicInformation.objects.filter(employee_company_id=company_id)

for employee in employees:
    response, status_code = EmployeeUtils.create_user_account_static(
        employee_id=employee.employee_id,
        company_id=company_id
    )
    print(f"{employee.employee_id}: {response}")
```

---

## Password Format

### Password Generation Logic
The password is automatically generated using the following format:
```
{company_employee_id_prefix}@{employee_id}
```

**Example:**
- Company prefix: `ABC`
- Employee ID: `EMP001`
- Generated password: `ABC@EMP001`

**Security Notes:**
- Password is set using `user.set_password()` which properly hashes the password
- Initial password follows a predictable pattern for first-time login
- Users should be prompted to change password on first login (implementation required separately)

---

## Error Handling

### Validation Errors
```python
# Missing parameters
{
    'error': 'Company Id or Employee Id must be provided'
}
# Status: 400 BAD REQUEST
```

### Database Errors
```python
# Employee or Company not found, or other exceptions
{
    'error': 'Error creating user account for employee id: EMP001'
}
# Status: 500 INTERNAL SERVER ERROR
```

**Exception Handling:**
- All exceptions are caught in try-except blocks
- Generic error message returned without exposing internal details
- Employee ID included in error message for debugging
- Original exception details are suppressed (not logged or returned)

---

## Best Practices

### When to Use Instance Method
- API endpoints receiving HTTP requests
- When request data is already available
- Single user creation from web interface

### When to Use Static Method
- Batch processing operations
- Background tasks and cron jobs
- Management commands
- Programmatic user creation
- User account updates/synchronization

### Recommendations
1. **Use static method for most cases** - It provides update functionality
2. **Implement password change prompt** - Force users to change default password
3. **Add logging** - Track user creation/update operations
4. **Validate employee exists** - Check employee record before calling
5. **Handle edge cases** - Check for duplicate usernames across companies

---

## Database Relationships

### User Model Fields Used
- `username`: Set to employee ID
- `employee_profile`: Foreign key to EmployeeBasicInformation
- `employee_profile_id`: Used for existence check
- `is_verified`: Set to True
- `is_active`: Set to True
- `is_blocked`: Set to False
- `password`: Hashed password

### Related Models
- **User**: Django custom user model (from `get_user_model()`)
- **EmployeeBasicInformation**: Employee model with basic information
- **Company**: Company model with `employee_id_prefix` field

---

## Security Considerations

1. **Password Security:**
   - Passwords are properly hashed using Django's `set_password()`
   - Default passwords follow predictable pattern - should be changed on first login

2. **Account Status:**
   - All created accounts are automatically verified and active
   - No email verification required
   - No approval workflow

3. **Username Uniqueness:**
   - Username is based on employee ID
   - Potential conflicts if employee IDs are not unique across companies
   - Consider adding company prefix to username for multi-tenant systems

4. **Data Validation:**
   - Limited validation on input parameters
   - No checks for employee status (active/inactive)
   - No duplicate username prevention across different companies

---

## Limitations and Known Issues

1. **No duplicate username handling:** If employee ID is reused across companies, username conflicts may occur
2. **No transaction management:** User creation is not wrapped in database transaction
3. **Limited error details:** Generic error messages don't specify exact failure reason
4. **No logging:** No audit trail of user creation/update operations
5. **No email notifications:** Users are not notified of account creation
6. **Hardcoded account status:** All accounts are created as verified and active
7. **No password complexity:** Generated passwords may not meet custom complexity requirements