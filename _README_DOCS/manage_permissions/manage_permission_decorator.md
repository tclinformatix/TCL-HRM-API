# Manage Permission Decorators Documentation

## Overview
Decorator-based permission checking system for Django REST Framework views. Provides feature and action-based access control with support for user roles, direct permissions, and DENY override logic.

## Dependencies
```python
from manage_permissions.models import (UserRole, RoleExtentededPermission,
                                       UserExtentededPermission, RolePermission, UserPermission)
from django.utils import timezone
from functools import wraps
from rest_framework.response import Response
from rest_framework import status
from django.db.models import Q, Exists, OuterRef
```

---

## Decorator

### `require_permission(feature_name, action_name=None)`

**Purpose:** Decorator to enforce permission requirements on view methods.

**Parameters:**
- `feature_name`: String or List of feature names to check
- `action_name`: String or List of action names (default: `['view']`)

**Returns:** Decorator function

---

## Usage

### Basic Usage
```python
@require_permission('employee-list', 'view')
def my_view(self, request):
    # View logic
    pass
```

### Multiple Features
```python
@require_permission(['employee-list', 'add-employee'], 'create')
def create_employee(self, request):
    # Create logic
    pass
```

### Multiple Actions
```python
@require_permission('employee-list', ['view', 'update'])
def employee_action(self, request):
    # Action logic
    pass
```

### Multiple Features and Actions
```python
@require_permission(['analytics', 'employee-list'], ['view', 'export'])
def export_analytics(self, request):
    # Export logic
    pass
```

---

## Permission Logic

### Priority Order
1. **Superuser Check** - Superusers bypass all permission checks
2. **DENY Permissions** - Direct DENY permissions override everything
3. **GRANT Permissions** - Direct GRANT permissions
4. **Role Permissions** - Permissions from assigned roles

### Permission Check Flow
```
┌─────────────────┐
│  Is Superuser?  │──Yes──> Allow
└────────┬────────┘
         No
         │
┌────────▼────────┐
│  Has DENY perm? │──Yes──> Deny
└────────┬────────┘
         No
         │
┌────────▼────────┐
│  Has GRANT perm?│──Yes──> Allow
└────────┬────────┘
         No
         │
┌────────▼────────┐
│ Has Role perm?  │──Yes──> Allow
└────────┬────────┘
         No
         │
       Deny
```

---

## Helper Functions

### `check_user_permission(user, feature_name, action_name, company_id=None)`

**Purpose:** Check if user has specific permission with company scoping.

**Parameters:**
- `user`: User object
- `feature_name`: String - Feature to check
- `action_name`: String - Action to check
- `company_id`: UUID - Optional company filter

**Returns:** Boolean - `True` if permission granted

**Logic:**
1. Check for DENY permissions (returns `False` if found)
2. Check for GRANT permissions (returns `True` if found)
3. Check for role-based permissions (returns `True` if found)
4. Return `False` if no permissions found

**Filters Applied:**
- `is_active=True`
- `effective_from <= current_time`
- `effective_to IS NULL OR effective_to >= current_time`
- Company filter (if provided)

---

## Response

### Success
View executes normally.

### Failure (403 Forbidden)
```json
{
  "error": "Permission denied",
  "detail": "You do not have permission or access to perform this action."
}
```

---

## Examples

### ViewSet Method
```python
from manage_permissions.manage_permission_decorators import require_permission

class EmployeeViewSet(viewsets.ViewSet):
    
    @require_permission(['employee-list'], ['view'])
    @action(detail=False, methods=['GET'])
    def list_employees(self, request):
        # List employees
        return Response(employees_data)
    
    @require_permission(['employee-list', 'add-employee'], ['create'])
    @action(detail=False, methods=['POST'])
    def create_employee(self, request):
        # Create employee
        return Response(created_data)
```

### API View
```python
from rest_framework.views import APIView

class EmployeeDetailView(APIView):
    
    @require_permission('employee-list', 'view')
    def get(self, request, pk):
        # Get employee detail
        return Response(employee_data)
    
    @require_permission('employee-list', 'update')
    def put(self, request, pk):
        # Update employee
        return Response(updated_data)
```

---

## Features

### Automatic Context Detection
The decorator automatically finds the request object from:
1. Function arguments (`args[0]`)
2. Self instance (`self.request`)

### Company Scoping
Automatically extracts company and location from user's employee profile:
- `user.employee_profile.employee_company.id`
- `user.employee_profile.employee_working_location.id`

### Superuser Bypass
Superusers automatically pass all permission checks.

### Multiple Permission Support
Check against multiple features and actions with OR logic - user needs permission for ANY combination.

---

## Database Queries

### Optimized Queries
Uses Django ORM optimization:
- `Exists()` subqueries for role permissions
- `OuterRef()` for correlated subqueries
- Efficient filtering with Q objects

### Query Example
```python
# DENY check
UserPermission.objects.filter(
    user=user,
    is_active=True,
    permission_type='DENY',
    effective_from__lte=current_time,
    permission__feature__name=feature_name,
    permission__actions__name=action_name
).filter(
    Q(effective_to__isnull=True) | Q(effective_to__gte=current_time)
).exists()
```

---

## Notes

### Extended Permissions (Commented Out)
The `check_extended_permission()` function is currently commented out. This function checks company and location access scope but is not actively used.

### Time-Based Permissions
All permission checks respect:
- `effective_from`: Permission start date
- `effective_to`: Permission end date (optional)
- Current time comparison

### Error Handling
Raises `AttributeError` if request object cannot be found.

---

## Best Practices

1. **Use appropriate feature names** - Match feature names in database
2. **Specify actions explicitly** - Don't rely on default 'view'
3. **Combine with DRF permissions** - Use with `permission_classes`
4. **Test permission logic** - Verify DENY overrides work correctly
5. **Document required permissions** - Note permissions in docstrings

### Example Documentation
```python
@require_permission(['employee-list'], ['view'])
def get_employees(self, request):
    """
    Get list of employees.
    
    Required Permissions:
    - Feature: employee-list
    - Action: view
    """
    pass
```