# Manage Permissions ViewSet Documentation

## Overview
Comprehensive permission management system with ViewSets for features, actions, permissions, roles, and user access control. Supports hierarchical permissions, audit logging, and company/location scoping.

## Base URL
```
/api/service_permission/
```

## Dependencies
```python
from rest_framework import viewsets, status, permissions
from rest_framework.decorators import action
from rest_framework.response import Response
from django.db import transaction, IntegrityError
from django.db.models import Q, Exists, OuterRef
from django.utils import timezone
from manage_permissions.manage_permission_decorators import require_permission
```

---

## ViewSets

### 1. FeatureViewSet
**Base Path:** `/feature/`

**Purpose:** Manage system features/modules.

#### Endpoints

| Method | Endpoint | Permission | Description |
|--------|----------|------------|-------------|
| GET | `/fetch-all/` | `['employee-permissions','role-permissions']` | Get all features |
| GET | `/{id}/fetch-feature/` | `['restricted']` | Get single feature |
| POST | `/create/` | `['restricted']` | Create feature |
| POST | `/bulk-create/` | `AllowAny` | Bulk create features |
| PUT | `/{id}/update/` | `['restricted']` | Update feature |
| DELETE | `/{id}/delete/` | `['restricted']` | Delete feature |
| GET | `/hierarchy/` | `['restricted']` | Get feature hierarchy |

---

### 2. ActionViewSet
**Base Path:** `/action/`

**Purpose:** Manage actions that can be performed on features.

#### Endpoints

| Method | Endpoint | Permission | Description |
|--------|----------|------------|-------------|
| GET | `/fetch-all/` | `['employee-permissions','role-permissions']` | Get all actions |
| GET | `/{id}/fetch-action/` | `['restricted']` | Get single action |
| POST | `/create/` | `['restricted']` | Create action |
| PUT | `/{id}/update/` | `['restricted']` | Update action |
| DELETE | `/{id}/delete/` | `['restricted']` | Delete action |

---

### 3. PermissionViewSet
**Base Path:** `/permission/`

**Purpose:** Manage permissions (feature + actions combination).

#### Endpoints

| Method | Endpoint | Permission | Description |
|--------|----------|------------|-------------|
| GET | `/fetch-all/` | `['employee-permissions','role-permissions']` | Get all permissions |
| GET | `/{id}/fetch-permission/` | `['restricted']` | Get single permission |
| POST | `/create/` | `['restricted']` | Create permission |
| PUT | `/{id}/update/` | `['restricted']` | Update permission |
| DELETE | `/{id}/delete/` | `['restricted']` | Delete permission |
| GET | `/by-feature/{feature_id}/` | `['restricted']` | Get permissions by feature |
| GET | `/by-company/{company_id}/` | `['restricted']` | Get permissions by company |

---

### 4. RoleViewSet
**Base Path:** `/role/`

**Purpose:** Manage user roles.

#### Endpoints

| Method | Endpoint | Permission | Description |
|--------|----------|------------|-------------|
| GET | `/fetch-all/` | `['employee-role-assign','role-management','role-permissions']` | Get all roles |
| GET | `/{id}/fetch-role/` | `['restricted']` | Get single role |
| POST | `/create/` | `['role-management']` create | Create role |
| PUT | `/{id}/update/` | `['role-management']` update | Update role |
| DELETE | `/{id}/delete/` | `['role-management']` delete | Delete role |
| GET | `/{id}/permissions/` | `['role-permissions']` | Get role permissions (optimized) |

**Notes:** System roles cannot be modified or deleted.

---

### 5. RolePermissionViewSet
**Base Path:** `/role-permission/`

**Purpose:** Link roles with permissions.

#### Endpoints

| Method | Endpoint | Permission | Description |
|--------|----------|------------|-------------|
| GET | `/fetch-all/` | `['restricted']` | Get all role permissions |
| POST | `/assign/` | `['role-permissions']` create | Assign permissions to role |
| POST | `/remove/` | `['role-permissions']` delete | Remove permissions from role |

**Assign Request:**
```json
{
  "role_id": "uuid",
  "permission_ids": ["uuid1", "uuid2"]
}
```

**Features:**
- Auto-assigns parent permissions for hierarchical features
- Removes child permissions when parent is removed
- Prevents modification of system roles

---

### 6. UserRoleViewSet
**Base Path:** `/user-role/`

**Purpose:** Assign roles to users.

#### Endpoints

| Method | Endpoint | Permission | Description |
|--------|----------|------------|-------------|
| GET | `/fetch-all/` | `['employee-role-assign']` | Get all user roles |
| GET | `/by-user/{user_id}/` | `['employee-role-assign']` | Get roles for user |
| POST | `/{id}/activate/` | `['employee-role-assign']` update | Activate user role |
| POST | `/{id}/deactivate/` | `['employee-role-assign']` update | Deactivate user role |
| POST | `/add-roles/` | `['employee-role-assign']` create | Add roles to user |
| POST | `/remove-roles/` | `['employee-role-assign']` delete | Remove roles from user |

**Add Roles Request:**
```json
{
  "user_id": "employee_id",
  "role_ids": ["uuid1", "uuid2"]
}
```

---

### 7. UserPermissionViewSet
**Base Path:** `/user-permission/`

**Purpose:** Direct permission assignments to users (overrides role permissions).

#### Endpoints

| Method | Endpoint | Permission | Description |
|--------|----------|------------|-------------|
| GET | `/fetch-all/` | `['restricted']` | Get all user permissions |
| POST | `/assign/` | `['employee-permissions']` create | Assign direct permission |
| POST | `/remove/` | `['employee-permissions']` delete | Remove permissions |
| GET | `/by-user/{user_id}/` | `['restricted']` | Get user permissions |

**Assign Request:**
```json
{
  "user_id": "employee_id",
  "permission_ids": ["uuid1", "uuid2"],
  "permission_type": "GRANT",
  "reason": "Special access",
  "effective_from": "2025-01-01T00:00:00Z",
  "effective_to": "2025-12-31T23:59:59Z"
}
```

**Permission Types:** `GRANT`, `DENY`

---

### 8. PermissionCheckViewSet
**Base Path:** `/permission-check/`

**Purpose:** Check user permissions.

#### Endpoints

| Method | Endpoint | Permission | Description |
|--------|----------|------------|-------------|
| POST | `/check-permission/` | `AllowAny` | Check if user has permission |
| GET | `/user-permissions/{user_id}/` | `['employee-permissions']` | Get all user permissions |
| POST | `/bulk-check/` | `['restricted']` | Check multiple permissions |
| GET | `/feature-permissions/` | None | Get feature hierarchy for user |

**Check Permission Request:**
```json
{
  "user_id": "employee_id",
  "feature_name": "feature_name",
  "action_name": "view",
  "company_id": "uuid"
}
```

**Check Permission Response:**
```json
{
  "user": "username",
  "feature": "feature_name",
  "action": "view",
  "has_permission": true,
  "details": {
    "source": "role",
    "reason": "Permission granted via role"
  }
}
```

---

### 9. RoleExtentededPermissionViewSet
**Base Path:** `/role-extended-permission/`

**Purpose:** Manage company and location access scope for roles.

#### Endpoints

| Method | Endpoint | Permission | Description |
|--------|----------|------------|-------------|
| GET | `/fetch-all/` | `['restricted']` | Get all role extended permissions |
| GET | `/{id}/fetch-role-extended-permission/` | `['restricted']` | Get single record |
| POST | `/create/` | `['restricted']` | Create extended permission |
| PUT | `/{id}/update/` | `['restricted']` | Update extended permission |
| DELETE | `/{id}/delete/` | `['restricted']` | Delete extended permission |
| GET | `/by-role/{role_id}/` | `['role-permissions']` | Get by role |
| POST | `/assign/` | `['role-permissions']` create | Assign companies/locations |
| POST | `/remove/` | `['role-permissions']` delete | Remove companies/locations |

**Assign Request:**
```json
{
  "role_id": "uuid",
  "company_ids": ["uuid1", "uuid2"],
  "location_ids": ["uuid1", "uuid2"]
}
```

---

### 10. UserExtentededPermissionViewSet
**Base Path:** `/user-extended-permission/`

**Purpose:** Manage company and location access scope for users.

#### Endpoints

| Method | Endpoint | Permission | Description |
|--------|----------|------------|-------------|
| GET | `/fetch-all/` | `['restricted']` | Get all user extended permissions |
| GET | `/{id}/fetch-user-extended-permission/` | `['restricted']` | Get single record |
| POST | `/create/` | `['restricted']` | Create extended permission |
| PUT | `/{id}/update/` | `['restricted']` | Update extended permission |
| DELETE | `/{id}/delete/` | `['restricted']` | Delete extended permission |
| GET | `/by-user/{user_id}/` | `['employee-permissions']` | Get by user |
| POST | `/assign/` | `['restricted']` | Assign companies/locations |
| POST | `/remove/` | `['restricted']` | Remove companies/locations |
| POST | `/assign-bulk/` | `['restricted']` | Bulk assign to multiple users |

---

## Common Features

### Audit Logging
All CRUD operations are logged via `AuditLogMixin`:
- User information
- IP address and user agent
- Timestamp
- Action type (CREATE, READ, UPDATE, DELETE)
- Changes made

### Transaction Management
All create, update, and delete operations use database transactions.

### Hierarchical Permissions
- Auto-assigns parent feature permissions when child is assigned
- Removes child permissions when parent is removed
- Supports feature hierarchy traversal

### Optimized Queries
- Uses `select_related()` and `prefetch_related()`
- Minimizes N+1 query problems
- Bulk operations where possible

---

## Usage Examples

### Assign Permission to Role
```python
POST /api/service_permission/role-permission/assign/
{
  "role_id": "role-uuid",
  "permission_ids": ["perm-uuid-1", "perm-uuid-2"]
}
```

### Check User Permission
```python
POST /api/service_permission/permission-check/check-permission/
{
  "user_id": "EMP001",
  "feature_name": "employee-management",
  "action_name": "view"
}
```

### Get User Feature Hierarchy
```python
GET /api/service_permission/permission-check/feature-permissions/?user_id=EMP001
```

---

## Error Responses

**400 Bad Request:** Validation errors, missing fields
**403 Forbidden:** System role modification attempted
**404 Not Found:** Resource not found
**500 Internal Server Error:** Server error with logging